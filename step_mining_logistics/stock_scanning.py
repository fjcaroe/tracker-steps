import hashlib
import json

from psycopg2.errors import LockNotAvailable

from odoo import _, api, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, float_compare


SCAN_STATES = ("confirmed", "partially_available", "assigned")


class StockPicking(models.Model):
    _inherit = "stock.picking"

    @api.model
    def mining_scan_queue(self):
        self._mining_check_scanner_role()
        queue = self.search([
            ("company_id", "in", self.env.companies.ids),
            ("state", "in", SCAN_STATES),
            "|", ("picking_type_code", "=", "incoming"), ("mining_maintenance_dispatch", "=", True),
        ], order="scheduled_date, id", limit=80)
        return [{
            "id": picking.id, "label": picking.name,
            "kind": picking.picking_type_id.display_name, "origin": picking.origin or "",
        } for picking in queue]

    def action_open_mining_scanner(self):
        self._mining_scannable()
        action = self.env["ir.actions.actions"]._for_xml_id("step_mining_logistics.action_mining_scanner")
        action["params"] = {"pickingId": self.id}
        return action

    def mining_scanner_details(self):
        self._mining_scannable()
        rows = []
        for move in self.move_ids.filtered(lambda record: record.state in SCAN_STATES).sorted("id"):
            product = move.product_id
            expected = move.product_uom_qty
            counted = move._get_picked_quantity() if move.picked else 0
            # A dispatch may only record the quantity reserved from its source bin.
            limit = min(expected, move.quantity) if self.mining_maintenance_dispatch else expected
            supported = (
                product.tracking == "none"
                and move.product_uom == product.uom_id
                and move.product_uom.rounding <= 1
                and not move.move_line_ids.package_level_id
            )
            rows.append({
                "id": move.id, "product": product.display_name, "barcode": product.barcode or "",
                "reference": product.default_code or "", "uom": move.product_uom.display_name,
                "expected": expected, "limit": max(0, int(limit)) if supported else 0,
                "counted": counted, "supported": supported and counted == int(counted),
            })
        lines = self.move_line_ids.sorted("id")
        changes = [
            self.id, self.state, str(self.write_date),
            [(row["id"], row["counted"], row["limit"]) for row in rows],
            [(line.id, str(line.write_date), line.quantity, line.picked) for line in lines],
        ]
        return {
            "id": self.id, "label": self.name, "kind": self.picking_type_id.display_name,
            "source": self.location_id.display_name, "destination": self.location_dest_id.display_name,
            "origin": self.origin or "", "rows": rows,
            "version": hashlib.sha256(json.dumps(changes).encode()).hexdigest(),
        }

    def mining_apply_scan(self, version, amounts):
        self._mining_scannable()
        self.check_access("write")
        if not isinstance(amounts, list) or not amounts:
            raise UserError(_("Escanee al menos un repuesto."))
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute(SQL("SELECT id FROM stock_picking WHERE id = %s FOR UPDATE NOWAIT", self.id))
                self.invalidate_recordset()
                moves = self.move_ids
                if moves:
                    self.env.cr.execute(SQL(
                        "SELECT id FROM stock_move WHERE id IN %s ORDER BY id FOR UPDATE NOWAIT",
                        tuple(moves.ids),
                    ))
                    moves.invalidate_recordset()
                lines = self.move_line_ids
                if lines:
                    self.env.cr.execute(SQL(
                        "SELECT id FROM stock_move_line WHERE id IN %s ORDER BY id FOR UPDATE NOWAIT",
                        tuple(lines.ids),
                    ))
                    lines.invalidate_recordset()
                return self._mining_apply_counts(version, amounts)
        except LockNotAvailable as error:
            raise UserError(_("La operación está en uso. Vuelva a abrirla y revise las cantidades.")) from error

    def _mining_apply_counts(self, version, amounts):
        details = self.mining_scanner_details()
        if version != details["version"]:
            raise UserError(_("La operación cambió. Vuelva a abrirla antes de guardar el conteo."))
        if self.mining_maintenance_dispatch:
            self._check_mining_dispatch()
        if self.mining_quarantine_receipt and not (self.mining_quarantine_reason or "").strip():
            raise UserError(_("Registre primero el motivo en el ingreso a cuarentena."))
        rows = {row["id"]: row for row in details["rows"]}
        seen = set()
        for entry in amounts:
            if not isinstance(entry, list) or len(entry) != 2:
                raise UserError(_("Conteo de repuestos inválido."))
            move_id, quantity = entry
            row = rows.get(move_id) if type(move_id) is int else None
            if (not row or move_id in seen or not row["supported"] or type(quantity) is not int
                    or not (0 < quantity <= row["limit"])):
                raise UserError(_("La cantidad escaneada supera lo previsto o reservado, o la línea requiere detalle."))
            move = self.env["stock.move"].browse(move_id)
            if float_compare(quantity, row["counted"], precision_rounding=move.product_uom.rounding) < 0:
                raise UserError(_("Corrija las cantidades ya registradas desde el formulario del traslado."))
            if self.mining_maintenance_dispatch:
                self._mining_mark_reserved_lines(move, quantity - row["counted"])
            else:
                move.write({"quantity": quantity, "picked": True})
            seen.add(move_id)
        return self.mining_scanner_details()

    def _mining_mark_reserved_lines(self, move, remaining):
        # Keep the unscanned reservation so a partial save can be resumed.
        rounding = move.product_uom.rounding
        for line in move.move_line_ids.filtered(lambda value: not value.picked and value.quantity > 0).sorted("id"):
            if float_compare(remaining, 0, precision_rounding=rounding) <= 0:
                break
            reserved = line.product_uom_id._compute_quantity(line.quantity, move.product_uom, round=False)
            if float_compare(reserved, remaining, precision_rounding=rounding) <= 0:
                line.picked = True
                remaining -= reserved
            else:
                scanned = move.product_uom._compute_quantity(remaining, line.product_uom_id, round=False)
                line.quantity -= scanned
                line.copy({
                    "quantity": scanned, "picked": True, "location_id": line.location_id.id,
                    "location_dest_id": line.location_dest_id.id, "product_uom_id": line.product_uom_id.id,
                    "move_id": move.id, "picking_id": self.id,
                })
                return
        if float_compare(remaining, 0, precision_rounding=rounding) > 0:
            raise UserError(_("Cambió la reserva. Revise la disponibilidad en el traslado."))

    def _mining_check_scanner_role(self):
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("Se requiere acceso a Inventario para usar el lector."))

    def _mining_scannable(self):
        self.ensure_one()
        self._mining_check_scanner_role()
        self.check_access("read")
        if (self.company_id not in self.env.companies or self.state not in SCAN_STATES
                or (self.picking_type_code != "incoming" and not self.mining_maintenance_dispatch)):
            raise UserError(_("Seleccione una recepción o salida a mantención pendiente de la compañía activa."))

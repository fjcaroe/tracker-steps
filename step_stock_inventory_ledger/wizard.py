import base64
from collections import defaultdict
from datetime import datetime, time, timedelta
from io import BytesIO

import pytz
import xlsxwriter

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.osv import expression
from odoo.tools import float_is_zero

from .ledger import InventoryLedger


HEADERS = (
    "Fecha", "Operación", "Referencia", "Ubicación origen", "Ubicación destino",
    "Contacto", "Cantidad entrada", "Cantidad salida", "Saldo cantidad",
    "Entrada valores", "Salida valores", "Precio compra / entrada", "Saldo valores",
    "Precio promedio",
)
QUANTITY_COLUMNS = ("qty_in", "qty_out", "qty")
PRICE_COLUMNS = ("unit", "average")
METHOD = (
    "Valorización histórica de Odoo: fecha de creación de cada capa de valoración. "
    "Los traslados internos usan la fecha del movimiento y el costo promedio histórico de la empresa. "
    "Los ajustes sin cantidad se distribuyen según existencias positivas a la fecha; "
    "si no tienen ubicación atribuible se muestran en el total de la empresa. "
    "El precio de entrada es el costo unitario de valoración. Los saldos por ubicación son una distribución del valor de la empresa."
)


class StockInventoryLedger(models.TransientModel):
    _name = "step.stock.inventory.ledger"
    _description = "Libro de Existencias"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company,
                                 readonly=True)
    contact_statement = fields.Boolean(string="Cartola por cliente", readonly=True)
    contact_id = fields.Many2one("res.partner", string="Contacto",
                                 domain="['|', ('company_id', '=', False), ('company_id', 'parent_of', company_id)]")
    date_from = fields.Date(string="Desde", required=True,
                            default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(string="Hasta", required=True, default=fields.Date.context_today)
    category_ids = fields.Many2many("product.category", string="Categorías")
    product_ids = fields.Many2many("product.product", string="Productos", context={"active_test": False})
    product_domain = fields.Binary(compute="_compute_product_domain")
    warehouse_ids = fields.Many2many("stock.warehouse", string="Bodegas",
                                    domain="[('company_id', '=', company_id)]")
    location_ids = fields.Many2many("stock.location", string="Ubicaciones")
    location_domain = fields.Binary(compute="_compute_location_domain")
    tray_only = fields.Boolean(string="Solo bandejas retornables", readonly=True)
    file_data = fields.Binary(attachment=False, readonly=True)
    file_name = fields.Char(readonly=True)

    @api.depends("category_ids", "tray_only", "company_id")
    def _compute_product_domain(self):
        for wizard in self:
            wizard.product_domain = expression.AND([
                wizard._product_filter(),
                ["|", ("is_storable", "=", True), ("stock_valuation_layer_ids", "!=", False)],
            ])

    def _product_filter(self):
        self.ensure_one()
        domain = ["|", ("company_id", "=", False), ("company_id", "parent_of", self.company_id.id)]
        if self.category_ids:
            domain.append(("categ_id", "child_of", self.category_ids.ids))
        if self.tray_only:
            if "step_nursery_returnable_tray" not in self.env["product.product"]._fields:
                raise UserError(_("El maestro de bandejas no está instalado."))
            domain.append(("step_nursery_returnable_tray", "=", True))
        return domain

    @api.depends("warehouse_ids", "company_id")
    def _compute_location_domain(self):
        for wizard in self:
            wizard.location_domain = wizard._location_filter()

    def _location_filter(self):
        self.ensure_one()
        domain = [
            ("company_id", "in", [False, self.company_id.id]),
            "|", ("usage", "in", ["internal", "view"]),
            "&", ("usage", "=", "transit"), ("company_id", "!=", False),
        ]
        if self.warehouse_ids:
            domain.append(("id", "child_of", self.warehouse_ids.view_location_id.ids))
        return domain

    @api.onchange("category_ids")
    def _onchange_categories(self):
        self.product_ids = self.product_ids.filtered_domain(self._product_filter())

    @api.onchange("warehouse_ids")
    def _onchange_warehouses(self):
        self.location_ids = self.location_ids.filtered_domain(self._location_filter())

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from and wizard.date_to and wizard.date_from > wizard.date_to:
                raise ValidationError(_("La fecha inicial debe ser anterior o igual a la final."))

    def _selection(self):
        self.ensure_one()
        if self.company_id != self.env.company:
            raise UserError(_("Seleccione la empresa activa antes de generar el informe."))
        if self.contact_statement:
            if not self.tray_only or not self.contact_id:
                raise UserError(_("Seleccione el contacto para la cartola de bandejas."))
            self.contact_id.check_access("read")
            if self.contact_id.company_id and self.contact_id.company_id not in self.company_id.parent_ids:
                raise UserError(_("Seleccione un contacto disponible para la empresa activa."))
        if self.warehouse_ids.filtered(lambda wh: wh.company_id != self.company_id):
            raise UserError(_("Las bodegas deben pertenecer a la empresa activa."))
        if self.location_ids - self.location_ids.filtered_domain(self._location_filter()):
            raise UserError(_("Las ubicaciones deben pertenecer al filtro de bodegas y a la empresa activa."))
        if not self.location_ids and not self.warehouse_ids:
            return None
        domain = self._location_filter()
        if self.location_ids:
            domain.append(("id", "child_of", self.location_ids.ids))
        locations = self.env["stock.location"].with_context(active_test=False).search(domain)
        return set(locations.filtered(lambda loc: loc._should_be_valued()).ids)

    def _boundaries(self):
        zone = pytz.timezone(self.env.user.tz or "UTC")

        def utc_midnight(date):
            return zone.localize(datetime.combine(date, time.min)).astimezone(pytz.UTC).replace(tzinfo=None)
        return utc_midnight(self.date_from), utc_midnight(self.date_to + timedelta(days=1))

    def _quantity(self, line):
        return line.product_uom_id._compute_quantity(
            line.quantity, line.product_id.uom_id, round=False)

    def _layer_locations(self, layer):
        move = layer.stock_move_id or layer.stock_valuation_layer_id.stock_move_id
        weights = defaultdict(float)
        if move:
            lines = move._get_in_move_lines() if layer.quantity > 0 else move._get_out_move_lines()
            if not layer.quantity:
                lines = move._get_in_move_lines() | move._get_out_move_lines()
            if layer.lot_id:
                lines = lines.filtered(lambda line: line.lot_id == layer.lot_id)
            for line in lines:
                loc = line.location_dest_id if line.location_dest_id._should_be_valued() else line.location_id
                quantity = self._quantity(line)
                if quantity:
                    weights[loc.id] += quantity
        return dict(weights)

    def _movement_contact(self, move):
        return (move.picking_id.partner_id or move.partner_id) if move else self.env["res.partner"]

    def _movement_labels(self, move):
        if not move:
            return "", "", "", ""
        return (
            move.picking_type_id.display_name or _("Movimiento"),
            move.reference or move.name,
            self._movement_contact(move).display_name or "",
            move.location_id.complete_name or "",
        )

    def _row(self, date, operation, reference, origin, destination, contact,
             qty_in, qty_out, val_in, val_out, qty, value, opening=False):
        return {
            "date": fields.Datetime.context_timestamp(self, date).strftime("%d/%m/%Y %H:%M") if date else "",
            "operation": operation, "reference": reference, "origin": origin,
            "destination": destination, "contact": contact, "qty_in": qty_in, "qty_out": qty_out,
            "qty": qty, "val_in": val_in, "val_out": val_out, "value": value,
            "unit": val_in / qty_in if qty_in else None,
            "average": value / qty if abs(qty) > 1e-7 else None, "opening": opening,
        }

    def _report_data(self):
        self.ensure_one()
        if not self.env.user.has_group("stock.group_stock_manager"):
            raise UserError(_("Se requieren permisos de responsable de inventario."))
        self._check_dates()
        selection = self._selection()
        start, end = self._boundaries()
        product_domain = self._product_filter()
        if self.product_ids:
            product_domain.append(("id", "in", self.product_ids.ids))
        products = self.env["product.product"].with_context(active_test=False).search(product_domain)
        if self.product_ids - products:
            raise UserError(_("Hay productos fuera de las categorías o del maestro seleccionado."))
        common = [("company_id", "=", self.company_id.id), ("product_id", "in", products.ids)]
        layers = self.env["stock.valuation.layer"].search(common + [("create_date", "<", end)],
                                                          order="create_date,id")
        lines = self.env["stock.move.line"].search(common + [
            ("state", "=", "done"), ("date", "<", end), ("picked", "=", True),
            ("location_id.usage", "in", ["internal", "transit"]),
            ("location_dest_id.usage", "in", ["internal", "transit"]),
        ], order="date,id")
        events = defaultdict(list)
        for layer in layers:
            events[layer.product_id.id].append((layer.create_date, 0, layer.id, layer))
        for line in lines:
            if (line.location_id != line.location_dest_id
                    and line.location_id._should_be_valued()
                    and line.location_dest_id._should_be_valued()
                    and not line._should_exclude_for_valuation()):
                events[line.product_id.id].append((line.date, 1, line.id, line))
        currency = self.company_id.currency_id
        contact = self.contact_id if self.contact_statement else self.env["res.partner"]
        report = []
        eligible = products if self.product_ids else products.filtered(lambda p: p.id in events)
        for product in eligible.sorted(lambda p: (p.categ_id.complete_name, p.display_name, p.id)):
            ledger = InventoryLedger(currency.round)
            rows = []
            opening = None
            contact_qty = contact_value = 0.0
            for date, kind, _id, record in sorted(events[product.id], key=lambda item: item[:3]):
                if opening is None and date >= start:
                    opening = (contact_qty, contact_value) if contact else ledger.balance(selection)
                # Replay the entire native ledger to keep the historical
                # company average for each transfer, even for other contacts.
                matches = self._event(ledger, kind, record, selection)
                if contact:
                    move = record.move_id if kind else (record.stock_move_id or record.stock_valuation_layer_id.stock_move_id)
                    if self._movement_contact(move) != contact:
                        continue
                for labels, amounts in matches:
                    if contact:
                        qty_in, qty_out, val_in, val_out = amounts
                        contact_qty += qty_in - qty_out
                        contact_value += val_in - val_out
                    if date >= start:
                        balance = (contact_qty, contact_value) if contact else ledger.balance(selection)
                        rows.append(self._row(date, *labels, *amounts, *balance))
            qty, value = (contact_qty, contact_value) if contact else ledger.balance(selection)
            if opening is None:
                opening = (qty, value)
            if (not rows and (contact or not self.product_ids)
                    and float_is_zero(qty, precision_rounding=product.uom_id.rounding) and currency.is_zero(value)):
                continue
            first = self._row(None, "", _("Inventario inicial"), "", "", "",
                              0, 0, 0, 0, *opening, opening=True)
            report.append({
                "product": product.display_name, "category": product.categ_id.complete_name,
                "uom": product.uom_id.name, "rows": [first] + rows,
                "qty": qty, "value": value,
                "totals": {key: sum(row[key] for row in rows) for key in ("qty_in", "qty_out", "val_in", "val_out")},
            })
        return report

    def _event(self, ledger, kind, record, selection):
        def selected(loc):
            return selection is None or loc in selection
        if kind:
            line = record
            source, dest = line.location_id.id, line.location_dest_id.id
            quantity = self._quantity(line)
            value = ledger.apply_transfer(source, dest, quantity)
            if not (selected(source) or selected(dest)):
                return []
            operation, reference, contact, origin = self._movement_labels(line.move_id)
            return [((
                _("Traslado interno"), reference, line.location_id.complete_name,
                line.location_dest_id.complete_name, contact,
            ), (quantity if selected(dest) else 0, quantity if selected(source) else 0,
                value if selected(dest) else 0, value if selected(source) else 0))]
        layer = record
        move = layer.stock_move_id or layer.stock_valuation_layer_id.stock_move_id
        operation, reference, contact, origin = self._movement_labels(move)
        if not layer.quantity:
            operation = _("Ajuste de valoración")
            reference = layer.description or reference
        postings = ledger.apply_layer(layer.quantity, layer.value, self._layer_locations(layer))
        selected_postings = [(loc, q, v) for loc, q, v in postings if selected(loc)]
        if not selected_postings:
            return []
        location_names = ", ".join(
            self.env["stock.location"].browse(loc).complete_name if loc else _("Sin ubicación")
            for loc, quantity, amount in selected_postings)
        quantity = sum(qty for location, qty, amount in selected_postings)
        value = sum(amount for location, qty, amount in selected_postings)
        destination = move.location_dest_id.complete_name if move else ""
        if layer.quantity > 0:
            destination = location_names
        elif layer.quantity < 0:
            origin = location_names
        else:
            origin, destination = location_names, ""
        if quantity > 0:
            value_in, value_out = value, 0
        elif quantity < 0:
            value_in, value_out = 0, -value
        else:
            value_in, value_out = max(value, 0), max(-value, 0)
        return [((operation or _("Valoración"), reference or layer.description, origin, destination, contact),
                 (max(quantity, 0), max(-quantity, 0), value_in, value_out))]

    def _format_report_number(self, column, value):
        self.ensure_one()
        precision = 4
        if self.contact_statement:
            precision = 2 if column in QUANTITY_COLUMNS else 3 if column in PRICE_COLUMNS else 0
        return f"{value:,.{precision}f}"

    def _report_title(self):
        self.ensure_one()
        return _("Cartola por cliente") if self.contact_statement else _("Libro de Existencias")

    def _report_method(self):
        self.ensure_one()
        if self.contact_statement:
            return METHOD + " " + _("Saldo de los movimientos del contacto: entradas menos salidas de la empresa.")
        return METHOD

    def _scope(self):
        self.ensure_one()
        scope = [_("Empresa: %s") % self.company_id.display_name]
        if self.contact_statement:
            scope.append(_("Contacto: %s") % self.contact_id.display_name)
        return scope + [
            _("Desde %s hasta %s") % (self.date_from, self.date_to),
            _("Categorías: %s") % (", ".join(self.category_ids.mapped("complete_name")) or _("Todas")),
            _("Bodegas: %s") % (", ".join(self.warehouse_ids.mapped("display_name")) or _("Todas")),
            _("Ubicaciones: %s") % (", ".join(self.location_ids.mapped("complete_name")) or _("Todas")),
            _("Moneda: %s") % self.company_id.currency_id.name,
        ]

    def action_pdf(self):
        self.ensure_one()
        self._selection()
        report = self.env.ref("step_stock_inventory_ledger.action_inventory_ledger_pdf")
        action = report.with_context(allowed_company_ids=self.env.company.ids).report_action(self)
        action["name"] = self._report_title()
        return action

    def _xlsx(self):
        self.ensure_one()
        output = BytesIO()
        with xlsxwriter.Workbook(output, {"in_memory": True, "strings_to_formulas": False,
                                          "strings_to_urls": False}) as book:
            sheet = book.add_worksheet("Cartola por cliente" if self.contact_statement else "Libro de existencias")
            title = book.add_format({"bold": True, "font_size": 15})
            head = book.add_format({"bold": True, "bg_color": "#DDE7E9", "text_wrap": True})
            bold = book.add_format({"bold": True})
            if self.contact_statement:
                number = book.add_format({"num_format": "#,##0.00;[Red](#,##0.00)", "align": "right"})
                money = book.add_format({"num_format": "#,##0;[Red](#,##0)", "align": "right"})
                unit = book.add_format({"num_format": "#,##0.000", "align": "right"})
            else:
                number = book.add_format({"num_format": "#,##0.0000;[Red](#,##0.0000)"})
                money = book.add_format({"num_format": "#,##0.00######;[Red](#,##0.00######)"})
                unit = book.add_format({"num_format": "#,##0.000000"})
            date_format = book.add_format({"num_format": "dd/mm/yyyy hh:mm"})
            wrap = book.add_format({"text_wrap": True})
            sheet.set_column(0, 0, 19)
            sheet.set_column(1, 5, 23)
            sheet.set_column(6, 13, 19)
            sheet.merge_range(0, 0, 0, 13, self._report_title().upper(), title)
            row = 1
            method = self._report_method()
            for line in self._scope() + [method]:
                sheet.merge_range(row, 0, row, 13, line, wrap)
                if line == method:
                    sheet.set_row(row, 34 if self.contact_statement else 30)
                row += 1
            sheet.freeze_panes(row, 6)
            for group in self._report_data():
                row += 1
                sheet.merge_range(row, 0, row, 13,
                                  f"{group['category']} / {group['product']} ({group['uom']})", bold)
                row += 1
                sheet.write_row(row, 0, HEADERS, head)
                row += 1
                for item in group["rows"]:
                    if item["date"]:
                        sheet.write_datetime(row, 0, datetime.strptime(item["date"], "%d/%m/%Y %H:%M"), date_format)
                    sheet.write_row(row, 1, [item[k] for k in
                                    ("operation", "reference", "origin", "destination", "contact")])
                    for col, key in enumerate(("qty_in", "qty_out", "qty", "val_in", "val_out",
                                               "unit", "value", "average"), 6):
                        val = item[key]
                        if val is not None:
                            sheet.write_number(row, col, val,
                                               number if col < 9 else unit if col in (11, 13) else money)
                    row += 1
                sheet.write(row, 2, "Totales / saldo final", bold)
                totals = group["totals"]
                for col, value in ((6, totals["qty_in"]), (7, totals["qty_out"]), (8, group["qty"]),
                                   (9, totals["val_in"]), (10, totals["val_out"]), (12, group["value"])):
                    sheet.write_number(row, col, value, number if col < 9 else money)
                row += 1
        return output.getvalue()

    def action_xlsx(self):
        self.ensure_one()
        filename = "Cartola_por_cliente.xlsx" if self.contact_statement else "Libro_de_existencias.xlsx"
        self.write({"file_data": base64.b64encode(self._xlsx()), "file_name": filename})
        return {"type": "ir.actions.act_url",
                "url": (f"/web/content/{self._name}/{self.id}/file_data/{self.file_name}"
                        "?download=true&mimetype=application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                "target": "self"}

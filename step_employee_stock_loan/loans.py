from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare


class StockLocation(models.Model):
    _inherit = "stock.location"

    employee_loan_custody = fields.Boolean(string="Custodia de préstamos")

    @api.constrains("employee_loan_custody", "usage", "company_id")
    def _check_employee_loan_custody(self):
        for location in self.filtered("employee_loan_custody"):
            if location.usage != "internal" or not location.company_id:
                raise ValidationError(_("La custodia de préstamos debe ser una ubicación interna de la empresa."))


class PickingType(models.Model):
    _inherit = "stock.picking.type"

    employee_loan = fields.Boolean(string="Salida a préstamo")

    @api.constrains("employee_loan", "code", "default_location_src_id", "default_location_dest_id")
    def _check_employee_loan_type(self):
        for kind in self.filtered("employee_loan"):
            source, custody = kind.default_location_src_id, kind.default_location_dest_id
            if (kind.code != "internal" or not source or not custody.employee_loan_custody
                    or custody.company_id != kind.company_id or source.usage != "internal"
                    or custody.parent_path.startswith(source.parent_path)):
                raise ValidationError(_("Seleccione un traslado interno a una custodia aparte del stock disponible."))


class StockPicking(models.Model):
    _inherit = "stock.picking"

    is_employee_loan = fields.Boolean(related="picking_type_id.employee_loan")
    employee_loan_mode = fields.Selection(
        [("individual", "Individual"), ("mass", "Masivo")],
        string="Modalidad de préstamo", default="individual",
    )
    employee_loan_worker_id = fields.Many2one(
        "hr.employee", string="Trabajador", check_company=True, ondelete="restrict",
    )
    employee_loan_delivery = fields.Date(string="Fecha de entrega")
    employee_loan_due = fields.Date(string="Fecha de devolución")

    def action_print_employee_loan(self):
        self.ensure_one()
        self.check_access("read")
        if not self.is_employee_loan or self.state != "done":
            raise UserError(_("Valide la salida antes de emitir el acta de préstamo."))
        return self.env.ref("step_employee_stock_loan.action_employee_loan_receipt").report_action(self, config=False)

    @api.model
    def action_employee_loan_operations(self):
        action = self.env["ir.actions.actions"]._for_xml_id("step_employee_stock_loan.action_loan_pickings")
        types = self.env["stock.picking.type"].search([
            ("employee_loan", "=", True), ("company_id", "=", self.env.company.id),
        ], limit=2)
        action["context"] = {"default_picking_type_id": types.id} if len(types) == 1 else {}
        return action

    def _prepare_employee_loan(self):
        for picking in self.filtered("is_employee_loan"):
            if (picking.location_dest_id != picking.picking_type_id.default_location_dest_id
                    or picking.location_id.usage != "internal"
                    or picking.location_dest_id.parent_path.startswith(picking.location_id.parent_path)):
                raise UserError(_("Mantenga la ubicación de custodia definida en Salida a préstamo."))
            original_moves = picking.move_ids.filtered(lambda move: move.state not in ("done", "cancel"))
            for move in original_moves:
                if picking.employee_loan_mode == "individual":
                    move.write({
                        "loan_worker_id": picking.employee_loan_worker_id.id,
                        "loan_delivery": picking.employee_loan_delivery,
                        "loan_due": picking.employee_loan_due,
                    })
                move._check_employee_loan_line()

    def action_confirm(self):
        self._prepare_employee_loan()
        return super().action_confirm()

    def button_validate(self):
        self._prepare_employee_loan()
        return super().button_validate()

    def _action_done(self):
        self._prepare_employee_loan()
        return super()._action_done()


class StockMove(models.Model):
    _inherit = "stock.move"

    is_employee_loan = fields.Boolean(related="picking_type_id.employee_loan", store=True, index=True)
    loan_worker_id = fields.Many2one("hr.employee", string="Trabajador", check_company=True, ondelete="restrict")
    loan_delivery = fields.Date(string="Fecha de entrega")
    loan_due = fields.Date(string="Devolución prevista", index=True)
    loan_pending = fields.Float(
        string="Cantidad pendiente", digits="Product Unit of Measure",
        compute="_compute_loan_pending", store=True,
    )
    loan_overdue = fields.Boolean(string="Atrasado", compute="_compute_loan_overdue")

    @api.depends("is_employee_loan", "state", "quantity", "product_uom",
                 "returned_move_ids.state", "returned_move_ids.quantity", "returned_move_ids.product_uom")
    def _compute_loan_pending(self):
        for move in self:
            returned = move.returned_move_ids.filtered(lambda item: item.state == "done")
            balance = move.quantity - sum(
                item.product_uom._compute_quantity(item.quantity, move.product_uom) for item in returned
            )
            move.loan_pending = max(0, balance) if move.is_employee_loan and move.state == "done" else 0

    @api.depends("loan_due", "loan_pending")
    def _compute_loan_overdue(self):
        today = fields.Date.context_today(self)
        for move in self:
            move.loan_overdue = bool(move.loan_due and move.loan_due < today and move.loan_pending > 0)

    @api.model
    def _prepare_merge_moves_distinct_fields(self):
        return super()._prepare_merge_moves_distinct_fields() + ["loan_worker_id", "loan_delivery", "loan_due"]

    def _check_employee_loan_line(self):
        for move in self:
            if (not move.loan_worker_id or move.loan_worker_id.company_id != move.company_id
                    or not move.loan_delivery or not move.loan_due or move.loan_due < move.loan_delivery):
                raise UserError(_("Indique trabajador de la empresa y fechas de entrega y devolución coherentes."))
            if move.product_id.type != "consu":
                raise UserError(_("Seleccione un bien del catálogo de productos."))

    def write(self, vals):
        if {"loan_worker_id", "loan_delivery", "loan_due"} & vals.keys():
            if any(m.is_employee_loan and m.state == "done" for m in self):
                raise UserError(_("Una entrega validada conserva su trabajador y fechas."))

        return super().write(vals)

    def _action_done(self, cancel_backorder=False):
        outgoing = self.filtered(lambda m: m.is_employee_loan and m.state not in ("done", "cancel"))
        outgoing._check_employee_loan_line()
        returns = self.filtered(lambda m: m.origin_returned_move_id.is_employee_loan
                                and m.state not in ("done", "cancel") and m.picked)
        sources = returns.origin_returned_move_id
        if sources:
            self.env.cr.execute(
                "SELECT id FROM stock_move WHERE id IN %s ORDER BY id FOR UPDATE", [tuple(sources.ids)],
            )
            sources.invalidate_recordset(["loan_pending"])
            for origin, transfers in returns.grouped("origin_returned_move_id").items():
                returned = sum(
                    move.product_uom._compute_quantity(move.quantity, origin.product_uom) for move in transfers
                )
                if (float_compare(returned, origin.loan_pending, precision_rounding=origin.product_uom.rounding) > 0
                        or any(move.product_id != origin.product_id
                               or not move.location_id.parent_path.startswith(origin.location_dest_id.parent_path)
                               for move in transfers)):
                    raise UserError(_("La devolución supera lo pendiente o usa un origen distinto de la custodia."))
        return super()._action_done(cancel_backorder=cancel_backorder)

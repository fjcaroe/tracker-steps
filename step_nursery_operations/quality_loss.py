from math import isfinite

from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class NurserySeedDeclaration(models.Model):
    _inherit = "stock.lot"

    step_nursery_declared_germination_known = fields.Boolean(string="Germinación informada por proveedor")
    step_nursery_declared_germination_pct = fields.Float(string="Germinación informada (%)", digits=(16, 2))

    @api.constrains("step_nursery_declared_germination_pct")
    def _check_declared_germination(self):
        if any(not isfinite(lot.step_nursery_declared_germination_pct)
               or not 0 <= lot.step_nursery_declared_germination_pct <= 100 for lot in self):
            raise ValidationError(_("El porcentaje de germinación informado debe estar entre 0 y 100."))


class NurseryLossProduction(models.Model):
    _inherit = "mrp.production"

    def _nursery_seed_lots(self):
        self.ensure_one()
        return self.move_raw_ids.filtered(lambda move: move.state != "cancel").move_line_ids.lot_id.filtered("step_nursery_seed")

    def _nursery_seed_reference(self, seed_lot=None):
        self.ensure_one()
        lots = self._nursery_seed_lots()
        selected = seed_lot if seed_lot and seed_lot in lots else lots if len(lots) == 1 else self.env["stock.lot"]
        return selected if selected and selected.step_nursery_declared_germination_known else self.env["stock.lot"]

    def _nursery_quality_alert(self, *, title, description, source, check=None):
        self.ensure_one()
        check = check or self.env["quality.check"]
        alert_model = self.env["quality.alert"].sudo().with_company(self.company_id)
        source_field = ("step_nursery_measurement_id" if source._name == "step.nursery.quality.measurement"
                        else "step_nursery_germination_event_id")
        alert = alert_model.search([(source_field, "=", source.id)], limit=1)
        if alert:
            alert.description = Markup("<p>{}</p>").format(description)
            return alert
        team = check.team_id or self.env["quality.alert.team"].sudo().search([
            ("company_id", "in", [False, self.company_id.id])], order="company_id desc, id", limit=1)
        responsible = (check.user_id or self.user_id or self.env.user).filtered(lambda user: user.active)
        workorder = check.workorder_id if check else source.workorder_id if source._name == "step.nursery.event" else self.env["mrp.workorder"]
        values = {
            "title": title, "description": Markup("<p>{}</p>").format(description),
            "company_id": self.company_id.id, "production_id": self.id,
            "workorder_id": workorder.id,
            "product_id": self.product_id.id, "lot_id": self.lot_producing_id.id,
            "check_id": check.id, source_field: source.id,
        }
        if team:
            values["team_id"] = team.id
        if responsible:
            values["user_id"] = responsible.id
        alert = alert_model.with_context(mail_notify_force_send=False).create(values)
        if responsible:
            alert.with_context(mail_notify_force_send=False).message_post(
                body=Markup("<p>{}</p>").format(description), partner_ids=responsible.partner_id.ids,
                message_type="notification", subtype_xmlid="mail.mt_note")
            self.env["bus.bus"]._sendone(responsible.partner_id, "simple_notification", {
                "title": title, "message": description, "type": "warning", "sticky": True,
            })
        return alert


class NurseryQualityAlert(models.Model):
    _inherit = "quality.alert"

    step_nursery_measurement_id = fields.Many2one("step.nursery.quality.measurement", readonly=True, copy=False, ondelete="set null")
    step_nursery_germination_event_id = fields.Many2one("step.nursery.event", readonly=True, copy=False, ondelete="set null")
    _sql_constraints = [
        ("nursery_measurement_alert_unique", "UNIQUE(step_nursery_measurement_id)", "La medición ya tiene una alerta."),
        ("nursery_germination_alert_unique", "UNIQUE(step_nursery_germination_event_id)", "El registro de germinación ya tiene una alerta."),
    ]


class NurseryLossPointVariable(models.Model):
    _inherit = "step.nursery.quality.point.variable"

    step_nursery_loss_count = fields.Boolean(string="Conteo principal de merma")

    @api.constrains("step_nursery_loss_count", "point_id")
    def _check_one_loss_count(self):
        for point in self.point_id:
            if len(point.step_nursery_variable_ids.filtered("step_nursery_loss_count")) > 1:
                raise ValidationError(_("Seleccione un único conteo principal de merma por punto de control."))


class NurseryQualityThreshold(models.Model):
    _inherit = "step.nursery.quality.measurement"

    step_nursery_acceptance_known = fields.Boolean(compute="_compute_nursery_threshold")
    step_nursery_expected_acceptance = fields.Float(string="Aceptación esperada", compute="_compute_nursery_threshold")
    step_nursery_sample_coverage = fields.Float(string="Cobertura de muestra", compute="_compute_nursery_threshold")
    step_nursery_expected_sample = fields.Float(string="Muestra mínima", compute="_compute_nursery_threshold")
    step_nursery_under_standard = fields.Boolean(string="Fuera de estándar", compute="_compute_nursery_threshold")

    def _nursery_point_variable(self):
        self.ensure_one()
        return self.check_id.point_id.step_nursery_variable_ids.filtered(lambda line: line.variable_id == self.variable_id)[:1]

    @api.depends("variable_id", "sample_plants", "sample_trays", "failure_rate", "has_failure_rate", "total_plants", "total_trays",
                 "measurement_uom_id.step_quality_basis", "check_id.point_id.step_nursery_variable_ids.acceptance_rate",
                 "check_id.point_id.step_nursery_variable_ids.lot_sample_rate", "check_id.workorder_id.step_nursery_kpi_stage",
                 "check_id.operation_id.step_nursery_kpi_stage", "production_id.move_raw_ids.move_line_ids.lot_id.step_nursery_declared_germination_pct",
                 "production_id.move_raw_ids.move_line_ids.lot_id.step_nursery_declared_germination_known")
    def _compute_nursery_threshold(self):
        for line in self:
            configuration = line._nursery_point_variable()
            stage = (line.check_id.workorder_id.operation_id or line.check_id.operation_id)._nursery_panel_stage()
            seed = line.production_id._nursery_seed_reference(line.check_id.lot_id) if line.production_id and stage == "germination" else self.env["stock.lot"]
            expected = seed.step_nursery_declared_germination_pct / 100 if seed else configuration.acceptance_rate
            line.step_nursery_acceptance_known = bool(seed or configuration.acceptance_rate)
            line.step_nursery_expected_acceptance = expected
            line.step_nursery_expected_sample = configuration.lot_sample_rate
            basis = line.measurement_uom_id.step_quality_basis
            sample, total = (line.sample_trays, line.total_trays) if basis == "tray" else (line.sample_plants, line.total_plants)
            line.step_nursery_sample_coverage = sample / total if total and basis in ("plant", "tray") else 0
            line.step_nursery_under_standard = bool(line.has_failure_rate and line.step_nursery_acceptance_known
                                                    and 1 - line.failure_rate < expected - 0.0000001)

    def _alert_outside_standard(self):
        for line in self.filtered(lambda line: line.step_nursery_under_standard and not line.check_id.step_nursery_quality_product_mismatch):
            self.env.cr.execute("SELECT id FROM step_nursery_quality_measurement WHERE id = %s FOR UPDATE", (line.id,))
            label = line.variable_id.name or line.check_id.title or _("Control de calidad")
            description = _("%(variable)s: aceptación observada %(observed).2f%%, estándar %(expected).2f%%, muestra %(sample).2f%%.",
                            variable=label, observed=100 * (1 - line.failure_rate),
                            expected=100 * line.step_nursery_expected_acceptance, sample=100 * line.step_nursery_sample_coverage)
            line.production_id._nursery_quality_alert(title=_("Vivero: calidad fuera de estándar"),
                                                     description=description, source=line, check=line.check_id)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._alert_outside_standard()
        return lines

    def write(self, vals):
        result = super().write(vals)
        if {"variable_id", "failure_qty", "sample_trays", "sample_plants", "measurement_uom_id"} & vals.keys():
            self._alert_outside_standard()
        return result


class NurseryGerminationAlert(models.Model):
    _inherit = "step.nursery.event"

    step_nursery_seed_lot_id = fields.Many2one("stock.lot", string="Lote de semilla evaluado", check_company=True)
    step_nursery_seed_lot_ids = fields.Many2many("stock.lot", compute="_compute_nursery_seed_reference")
    step_nursery_declared_known = fields.Boolean(compute="_compute_nursery_seed_reference")
    step_nursery_declared_pct = fields.Float(string="Germinación informada (%)", compute="_compute_nursery_seed_reference")

    @api.depends("production_id.move_raw_ids.move_line_ids.lot_id", "step_nursery_seed_lot_id",
                 "production_id.move_raw_ids.move_line_ids.lot_id.step_nursery_declared_germination_pct",
                 "production_id.move_raw_ids.move_line_ids.lot_id.step_nursery_declared_germination_known")
    def _compute_nursery_seed_reference(self):
        for event in self:
            production = event.production_id
            lots = production._nursery_seed_lots() if production else self.env["stock.lot"]
            reference = production._nursery_seed_reference(event.step_nursery_seed_lot_id) if production else self.env["stock.lot"]
            event.step_nursery_seed_lot_ids = lots
            event.step_nursery_declared_known = bool(reference)
            event.step_nursery_declared_pct = reference.step_nursery_declared_germination_pct if reference else 0

    @api.constrains("step_nursery_seed_lot_id", "production_id")
    def _check_evaluated_seed(self):
        if any(event.step_nursery_seed_lot_id and event.step_nursery_seed_lot_id not in event.step_nursery_seed_lot_ids for event in self):
            raise ValidationError(_("Seleccione un lote de semilla vinculado a los materiales de esta fabricación."))

    def _alert_germination(self):
        for event in self.filtered(lambda event: event.kind == "germination" and event.step_nursery_declared_known
                                   and event.germination_pct < event.step_nursery_declared_pct - 0.000001):
            self.env.cr.execute("SELECT id FROM step_nursery_event WHERE id = %s FOR UPDATE", (event.id,))
            reference = event.production_id._nursery_seed_reference(event.step_nursery_seed_lot_id)
            description = _("Lote %(lot)s: germinación %(observed).2f%% (muestra de %(sample)s semillas), proveedor %(expected).2f%%.",
                            lot=reference.name, observed=event.germination_pct, sample=event.sample_count,
                            expected=event.step_nursery_declared_pct)
            event.production_id._nursery_quality_alert(title=_("Vivero: germinación bajo el porcentaje informado"), description=description, source=event)

    @api.model_create_multi
    def create(self, vals_list):
        events = super().create(vals_list)
        events._alert_germination()
        return events

    def write(self, vals):
        result = super().write(vals)
        if {"kind", "sample_count", "germinated_count", "step_nursery_seed_lot_id"} & vals.keys():
            self._alert_germination()
        return result

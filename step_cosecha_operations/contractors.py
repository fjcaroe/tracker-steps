"""Preserve contractor worksheet entries and validate worker uniqueness."""
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class HarvestContractorWorksheet(models.Model):
    _inherit = 'step.cosecha.registry'

    @api.onchange('salary_id_contrac')
    def onchange_salary_id_contrac(self):
        crew = self.salary_id_contrac
        if not crew:
            return
        workers = crew.contract_line.employee_id
        existing = self.registry_tarja_line
        retained = existing.filtered(lambda line: line.employee_id in workers or not line.employee_id)
        if any(line.quantity or line.hrs or line.harvest_bonus for line in existing - retained):
            raise UserError(_('Revise las líneas con datos antes de cambiar la cuadrilla.'))
        self.fundo_id = crew.fundo_id
        self.partner_id = crew.partner_id
        new_lines = existing.browse()
        for worker in workers - retained.employee_id:
            new_lines += existing.new({'employee_id': worker.id, 'registry_id': self.id})
        self.registry_tarja_line = retained + new_lines

    def _check_harvest_contractor_workers(self):
        for registry in self.filtered(lambda row: row.type_tarea == 'contratista'):
            workers = registry.registry_tarja_line.filtered('employee_id')
            if len(workers) != len(workers.employee_id):
                raise ValidationError(_(
                    'La OT %s contiene trabajadores repetidos. Revise sus cantidades y horas.',
                    registry.display_name,
                ))

    def action_apro(self):
        self._check_harvest_contractor_workers()
        return super().action_apro()


class HarvestContractorWorksheetLine(models.Model):
    _inherit = 'step.cosecha.tarja.line'

    harvest_worker_nip = fields.Char('NIP', related='employee_id.pin')
    harvest_currency_id = fields.Many2one(related='registry_id.company_id.currency_id')
    harvest_bonus = fields.Monetary('Bonificación', currency_field='harvest_currency_id', copy=False)
    harvest_total_cost = fields.Monetary(
        'Costo Total', currency_field='harvest_currency_id', compute='_compute_harvest_total_cost',
    )

    @api.depends('trato_total', 'harvest_bonus')
    def _compute_harvest_total_cost(self):
        for line in self:
            line.harvest_total_cost = line.trato_total + line.harvest_bonus

    def _check_new_harvest_worker_identity(self):
        lines = self.filtered(lambda row: row.employee_id and row.registry_id.type_tarea == 'contratista')
        if not lines:
            return
        registry_ids = lines.registry_id.ids
        self.flush_model(['employee_id', 'registry_id'])
        # Serialize additions to the same worksheet even under a repeatable-read
        # snapshot. Concurrent requests retry after the worksheet row changes.
        self.env.cr.execute(
            'SELECT id FROM step_cosecha_registry WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE',
            [registry_ids],
        )
        self.env.cr.execute(
            'UPDATE step_cosecha_registry SET write_date = write_date WHERE id = ANY(%s)',
            [registry_ids],
        )
        self.env.cr.execute("""
            SELECT registry_id, employee_id FROM step_cosecha_tarja_line
             WHERE registry_id = ANY(%s) AND employee_id = ANY(%s)
             GROUP BY registry_id, employee_id HAVING count(*) > 1
        """, [registry_ids, lines.employee_id.ids])
        duplicates = set(self.env.cr.fetchall())
        if any((line.registry_id.id, line.employee_id.id) in duplicates for line in lines):
            raise ValidationError(_('Cada trabajador sólo puede aparecer una vez en una OT de contratista.'))

    @api.model_create_multi
    def create(self, values_list):
        lines = super().create(values_list)
        lines._check_new_harvest_worker_identity()
        return lines

    def write(self, values):
        identity = {'employee_id', 'registry_id'} & values.keys()
        moved = self.filtered(lambda line: any(line[name].id != values[name] for name in identity))
        result = super().write(values)
        moved._check_new_harvest_worker_identity()
        return result

import math

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class FruitColorGroup(models.Model):
    _name = 'step.fruit.color.group'
    _inherit = 'step.shared.agriculture.master'
    _description = 'Grupo de color de fruta'
    _order = 'sequence, code, name'

    name = fields.Char(string='Nombre', required=True)
    code = fields.Char(string='Código', required=True, index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', string='Empresa', required=True,
                                 default=lambda self: self.env.company)
    company_ids = fields.Many2many(
        'res.company', 'step_fruit_color_group_company_rel', 'group_id', 'company_id',
        string='Empresas y sucursales', required=True, default=lambda self: self.env.company)

    def write(self, vals):
        result = super().write(vals)
        if 'company_ids' in vals:
            self.env['step.fruit.color'].sudo().with_context(active_test=False).search([
                ('color_group_id', 'in', self.ids)])._check_color_group_companies()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        if self.env['step.fruit.color'].sudo().with_context(active_test=False).search_count([
                ('color_group_id', 'in', self.ids)]):
            raise UserError(_('El grupo está asociado a colores. Puede archivarlo para conservar sus relaciones.'))


class FruitColor(models.Model):
    _inherit = 'step.fruit.color'

    # Keep the original column, values and all references to this master.
    code = fields.Char(string='Código RGB')
    species_ids = fields.Many2many(
        'step.especie', 'step_fruit_color_species_rel', 'color_id', 'species_id',
        string='Especies')
    color_group_id = fields.Many2one(
        'step.fruit.color.group', string='Grupo de color', ondelete='restrict',
        domain="[('company_ids', 'in', company_ids)]")

    @api.constrains('color_group_id', 'company_ids')
    def _check_color_group_companies(self):
        for record in self:
            if record.color_group_id and record.company_ids - record.color_group_id.sudo().company_ids:
                raise ValidationError(_('El grupo de color debe estar disponible en todas las empresas y sucursales del color.'))


class FruitCaliber(models.Model):
    _inherit = 'step.management.fruit.caliber'

    species_ids = fields.Many2many(
        'step.especie', 'step_fruit_caliber_species_rel', 'caliber_id', 'species_id',
        string='Especies')
    measure_range = fields.Char(string='Rango medida', help='Por ejemplo: 22–23,9 mm.')
    weight_grams = fields.Float(string='Peso (g)', digits=(16, 3))

    @api.model
    def _validate_supplied_weight(self, vals):
        if 'weight_grams' in vals:
            try:
                value = float(vals['weight_grams'] or 0)
            except (TypeError, ValueError, OverflowError):
                raise ValidationError(_('El peso en gramos debe ser un número no negativo.'))
            if not math.isfinite(value) or value < 0:
                raise ValidationError(_('El peso en gramos debe ser un número no negativo.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._validate_supplied_weight(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._validate_supplied_weight(vals)
        return super().write(vals)

    @api.constrains('weight_grams')
    def _check_weight_grams(self):
        for record in self:
            if not math.isfinite(record.weight_grams) or record.weight_grams < 0:
                raise ValidationError(_('El peso en gramos debe ser un número no negativo.'))

"""Use the original company restrictions during the Community transition."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


OWNER = 'step_cerro_pricelist_scope'
SOURCE = 'step_producer_advances'
SCOPE = ('step_advance_price', 'step_advance_company_ids')


def adopt_scope(env):
    """Keep the existing XML IDs, storage and company rules. Never assign groups."""
    module = env['ir.module.module'].search([('name', '=', SOURCE)])
    if not module or module.state != 'uninstalled':
        raise ValidationError(_('Se requiere el histórico de anticipos con el proveedor original retirado.'))
    aliases = []
    for name, kind in zip(SCOPE, ('boolean', 'many2many')):
        key = 'field_product_pricelist__' + name
        field = env.ref(SOURCE + '.' + key)
        old = env.ref(OWNER + '.' + key, raise_if_not_found=False)
        if (field._name != 'ir.model.fields' or field.model != 'product.pricelist'
                or field.name != name or field.ttype != kind or not field.store or (old and old != field)):
            raise ValidationError(_('Se modificó el campo de alcance de anticipos.'))
        if kind == 'many2many' and (field.relation, field.relation_table, field.column1, field.column2) != (
                'res.company', 'step_advance_pricelist_company_rel', 'pricelist_id', 'company_id'):
            raise ValidationError(_('La relación con las compañías no coincide con el original.'))
        aliases.append(dict(xml_id=OWNER + '.' + key, record=field, noupdate=True))
    for key, model in [('rule_advance_prices_companies', 'product.pricelist'),
                       ('rule_advance_price_lines_companies', 'product.pricelist.item')]:
        rule = env.ref(SOURCE + '.' + key)
        if (rule._name != 'ir.rule' or not rule.active or rule.groups or not rule.perm_read
                or rule.model_id.model != model):
            raise ValidationError(_('Falta una regla global de compañía de anticipos.'))
    env['ir.model.data']._update_xmlids(aliases)


def deny_advance():
    raise UserError(_('Las tarifas de anticipos están disponibles solo para consulta en esta edición.'))


class Pricelist(models.Model):
    _inherit = 'product.pricelist'

    step_advance_price = fields.Boolean('Lista de anticipos productor', readonly=True, copy=False, index=True)
    step_advance_company_ids = fields.Many2many(
        'res.company', 'step_advance_pricelist_company_rel', 'pricelist_id', 'company_id',
        string='Compañías', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        if any(self.env.context.get('default_' + key) or any(vals.get(key) for vals in vals_list)
               for key in SCOPE):
            deny_advance()
        return super().create(vals_list)

    def write(self, vals):
        if set(SCOPE).intersection(vals) or self.filtered('step_advance_price'):
            deny_advance()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _protect_advance_prices(self):
        if self.filtered('step_advance_price'):
            deny_advance()


class PricelistItem(models.Model):
    _inherit = 'product.pricelist.item'

    # Global advance prices have no specific labor. Ordinary rates still require one.
    labor_id = fields.Many2one(required=False)

    @api.constrains('pricelist_id', 'labor_id', 'uom_id')
    def _check_ordinary_rate(self):
        for line in self:
            if not line.pricelist_id.step_advance_price and (not line.labor_id or not line.uom_id):
                raise ValidationError(_('La tarifa ordinaria requiere labor y unidad de medida.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            parent = vals.get('pricelist_id', self.env.context.get('default_pricelist_id'))
            if parent and self.env['product.pricelist'].browse(parent).step_advance_price:
                deny_advance()
        lines = super().create(vals_list)
        lines._protect_advance_lines()
        lines._check_ordinary_rate()
        return lines

    def write(self, vals):
        self._protect_advance_lines()
        if vals.get('pricelist_id') and self.env['product.pricelist'].browse(vals['pricelist_id']).step_advance_price:
            deny_advance()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _protect_advance_lines(self):
        if any(self.mapped('pricelist_id.step_advance_price')):
            deny_advance()

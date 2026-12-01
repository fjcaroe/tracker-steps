from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

import requests

from odoo import _, fields, models
from odoo.exceptions import UserError

from .publication import SERIES, published_rates


PUBLIC_CACHE = Path('/srv/odoo-data/bcch-public/rates.json')


def cached_rates(currencies, day):
    payload = json.loads(PUBLIC_CACHE.read_text(encoding='utf-8'))
    if payload['as_of'] != day.isoformat():
        raise ValueError('La publicación local no corresponde a la fecha solicitada.')
    result = {}
    for currency in SERIES:
        if currency not in currencies:
            continue
        row = payload['rates'].get(currency)
        if row is None and currency in ('USD', 'EUR'):
            continue
        effective = date.fromisoformat(row['date'])
        amount = Decimal(row['clp'])
        valid_date = (effective == day.replace(day=1) if currency == 'UTM'
                      else day - timedelta(days=6) <= effective <= day)
        if not valid_date or not amount.is_finite() or amount <= 0:
            raise ValueError('Observación local inválida para %s.' % currency)
        result[currency] = (effective, amount)
    return result


class ResCompany(models.Model):
    _inherit = 'res.company'

    def update_currency_rates(self):
        # Branches consume their legal company's rates. Keep the setting
        # button on the native path and let the regular rate ACLs apply.
        branches = self.filtered(lambda company: company.parent_id
            and company.currency_provider == 'mindicador'
            and company.root_id.currency_provider == 'mindicador'
            and company.root_id.currency_id.name == 'CLP')
        return super(ResCompany, (self - branches) | branches.root_id).update_currency_rates()

    def _parse_mindicador_data(self, available_currencies):
        # Keep the standard provider selection and the native manual/cron flow.
        if any(company.currency_id.name != 'CLP' for company in self):
            return super()._parse_mindicador_data(available_currencies)
        currencies = set(available_currencies.mapped('name'))
        day = fields.Date.context_today(self.with_context(tz='America/Santiago'))
        try:
            if self.env.cr.dbname == 'QA-CERROELPLOMO' or self.env.cr.dbname.startswith('MANAGEMENT_QA_'):
                values = cached_rates(currencies, day)
            else:
                values = published_rates(currencies, day)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError, requests.RequestException) as exc:
            raise UserError(_('No se pudo leer la publicación fechada del Banco Central de Chile.')) from exc
        rates = {'CLP': (1.0, day.isoformat())}
        rates.update({
            currency: (float(1 / clp), effective.isoformat())
            for currency, (effective, clp) in values.items()
        })
        return rates

    def _generate_currency_rates(self, parsed_data):
        bank_companies = self.filtered(lambda company:
            company.currency_provider == 'mindicador' and company.currency_id.name == 'CLP')
        other_companies = self - bank_companies
        if other_companies:
            super(ResCompany, other_companies)._generate_currency_rates(parsed_data)
        for company in bank_companies:
            # Preserve manual observations already recorded for a date, including
            # older dates returned when the Bank has no publication for today.
            saved = self.env['res.currency.rate'].search([
                ('company_id', '=', company.id), ('currency_id.name', 'in', list(parsed_data)),
                ('name', 'in', [rate[1] for rate in parsed_data.values()]),
            ])
            existing = {(row.currency_id.name, row.name.isoformat()) for row in saved}
            adjusted = {
                code: rate for code, rate in parsed_data.items()
                if code == 'CLP' or (code, rate[1]) not in existing
            }
            super(ResCompany, company)._generate_currency_rates(adjusted)

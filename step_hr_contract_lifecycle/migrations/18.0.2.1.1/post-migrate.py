"""Verify that the restored native commune relations preserve all contracts."""
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    model = env["hr.contract"]
    for field in ("commune_signature_id", "work_commune_id"):
        assert model._fields[field].comodel_name == "res.city"
        cr.execute(f"""
            SELECT count(*) FROM hr_contract contract
            LEFT JOIN res_city city ON city.id = contract.{field}
            WHERE contract.{field} IS NOT NULL AND city.id IS NULL
        """)
        assert cr.fetchone()[0] == 0, "Review orphaned contract commune references"
    assert env["res.city"].search_count([("country_id.code", "=", "CL"), ("code", "!=", False)])

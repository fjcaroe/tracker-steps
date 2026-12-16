"""Verify the native Programar tomas action with category and product selections."""
import json
from datetime import date, timedelta

from lxml import etree
from odoo import Command
from odoo.exceptions import UserError


is_mining = env.cr.dbname.startswith("MINERIA_")
company = env["res.company"].browse(1 if is_mining else 527)
context = dict(env.context, allowed_company_ids=company.ids, tracking_disable=True,
               no_mail_to_attendees=True, dont_notify=True)
group = env.ref("stock.group_stock_manager")
reviewer = (company.user_ids & group.users).filtered(lambda user: user.id > 1 and user.active and not user.share)[:1]
assert reviewer
user = env(user=reviewer.id, su=False, context=context)
planner = user["step.stock.count.planner"]
view = etree.fromstring(planner.get_view(view_type="form")["arch"])
assert view.xpath("//field[@name='category_id']/following-sibling::field[1][@name='product_ids']")
menu = env.ref("step_stock_count_policy.menu_count_schedule")
assert menu.id in user["ir.ui.menu"]._visible_menu_ids() and menu.action.res_model == planner._name
version = env["ir.module.module"].search([("name", "=", "step_stock_count_category"), ("state", "=", "installed")])
assert version.latest_version == "18.0.1.0.0"
result = {"exercised": EXERCISE, "native_menu": True}
if EXERCISE:
    assert env.cr.dbname.startswith(("ECOPLANTAS_DEV_QA_", "MINERIA_T340_QA_", "MINERIA_T340_NEXT_"))
    setup = env(context=context)
    first = setup["product.category"].create({"name": "QA T341 Categoría A", "step_count_frequency": "daily"})
    second = setup["product.category"].create({"name": "QA T341 Categoría B", "step_count_frequency": "daily"})
    product = setup["product.product"]
    product_values = {"type": "consu", "is_storable": True, "company_id": company.id}
    a, b, c = product.create([dict(product_values, name=f"QA T341 Producto {code}", categ_id=category.id)
                               for code, category in (("A", first), ("B", first), ("C", second))])
    product.create({"name": "QA T341 Servicio", "type": "service", "categ_id": first.id})
    warehouse = setup["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
    scope = {"company_id": company.id, "location_id": warehouse.lot_stock_id.id,
             "user_ids": [Command.set(reviewer.ids)]}
    today = date(2026, 12, 16)
    plan = user["step.stock.count.plan"]

    def schedule(day, **values):
        wizard = planner.create(dict(scope, beginning=day, ending=day, **values))
        return plan.search(wizard.action_schedule()["domain"])

    everything = schedule(today, category_id=first.id)
    assert len(everything) == 2 and everything.product_id.ids == [a.id, b.id]
    assert all(row.user_id == reviewer and row.event_id and row.activity_id for row in everything.assignment_ids)
    assert schedule(today, category_id=first.id) == everything
    subset = schedule(today + timedelta(days=1), category_id=first.id, product_ids=[Command.set(b.ids)])
    assert subset.product_id == b
    mixed = schedule(today + timedelta(days=2), product_ids=[Command.set((a | c).ids)])
    assert set(mixed.product_id.ids) == {a.id, c.id}
    legacy = schedule(today + timedelta(days=3), product_id=c.id)
    assert legacy.product_id == c
    try:
        with env.cr.savepoint():
            schedule(today, category_id=first.id, product_ids=[Command.set(c.ids)])
    except UserError:
        pass
    else:
        raise AssertionError("Accepted a product from a different category")
    result.update(all_category=2, category_subset=1, without_category=2, legacy=True, repeat=True)
env.cr.rollback()
print("STOCK_COUNT_CATEGORY_VERIFIED " + json.dumps(result), flush=True)

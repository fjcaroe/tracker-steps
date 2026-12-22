from lxml import etree

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryProgramMaterials(TransactionCase):
    def test_yearly_material_budget_keeps_units_and_missing_costs_separate(self):
        env = self.env
        env.company.step_nursery_company = True
        env.user.write({"groups_id": [
            Command.link(env.ref("step_nursery_operations.group_nursery_operator").id),
            Command.link(env.ref("account.group_account_user").id),
        ]})
        kg, litre = env.ref("uom.product_uom_kgm"), env.ref("uom.product_uom_litre")
        plant, tray, peat, perlite = env["product.product"].create([
            {"name": "QA Plantín anual", "is_storable": True},
            {"name": "QA Bandeja anual", "is_storable": True},
            {"name": "QA Turba", "uom_id": litre.id, "uom_po_id": litre.id,
             "step_export_budget_cost": 4, "standard_price": 99},
            {"name": "QA Perlita", "uom_id": kg.id, "uom_po_id": kg.id, "step_export_budget_cost": 0},
        ])
        env["mrp.bom"].create({
            "product_tmpl_id": plant.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [
                Command.create({"product_id": peat.id, "product_uom_id": litre.id, "product_qty": 10}),
                Command.create({"product_id": perlite.id, "product_uom_id": kg.id, "product_qty": 2}),
            ],
        })
        species = env["step.especie"].create({
            "name": "QA Especie anual", "type_especie": "frutal", "group_especie": "baya",
        })
        season = env["step.temporada"].create({"name": "QA Temporada de materiales"})
        cycle = env["step.nursery.cycle"].create({
            "name": "QA Ciclo anual", "species_id": species.id, "season_id": season.id,
            "cycle_days": 35, "extra_pct": 10, "tray_id": tray.id, "cells_per_tray": 128,
            "product_id": plant.id, "quantity_basis": "trays",
        })
        customer = env["res.partner"].create({"name": "QA Cliente presupuesto anual"})
        program = env["step.nursery.sales.program"].create({
            "name": "QA Dos entregas en años distintos", "partner_id": customer.id,
            "season_id": season.id, "species_id": species.id, "date_start": "2026-12-28", "date_end": "2027-01-04",
        })
        env["step.nursery.sales.program.generate"].create({
            "program_id": program.id, "product_id": plant.id, "cycle_id": cycle.id,
            "distribution_mode": "weekly", "tray_qty": 3, "price_tray": 500,
        }).action_generate()
        program.action_validate()
        report = env["step.nursery.budget.report"].create({"kind": "program_materials", "season_id": season.id})
        action = report.action_open()
        lines = report.line_ids
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines.filtered("missing_cost").material_id, perlite)
        domain = action["domain"]
        measures = ["quantity:sum", "amount:sum", "tray_qty:sum", "plant_qty:sum"]
        yearly = lines._read_group(domain, ["planned_date:year"], measures)
        self.assertEqual({day.year for day, *_ in yearly}, {2026, 2027})
        for day, quantity, amount, trays, plants in yearly:
            self.assertIs(quantity, False)
            self.assertEqual((amount, trays, plants), (120, 3, 384))
        grouped = lines._read_group(domain, ["uom_id"], measures)
        self.assertEqual({unit: totals for unit, *totals in grouped}, {litre: [60, 240, 6, 768], kg: [12, 0, 6, 768]})
        pending = lines._read_group(domain + [("missing_cost", "=", True)], [], measures)
        self.assertEqual(pending, [(12, 0, 6, 768)])

        perlite.step_export_budget_cost = 5
        report.action_open()
        self.assertFalse(report.line_ids.filtered("missing_cost"))
        totals, = report.line_ids._read_group(domain, [], ["amount:sum", "uom_id:count_distinct", "quantity:sum"])
        self.assertEqual(totals[:2], (300, 2))
        self.assertIs(totals[2], False)

    def test_program_materials_views_offer_year_quantity_cost_and_unit(self):
        prefix = "step_nursery_operations.view_nursery_program_materials_"
        search = etree.fromstring(self.env.ref(prefix + "search").arch_db)
        self.assertTrue(search.xpath("//filter[@name='by_year'][contains(@context, 'planned_date:year')]"))
        self.assertTrue(search.xpath("//filter[@name='missing_budget']"))
        pivot = etree.fromstring(self.env.ref(prefix + "pivot").arch_db)
        self.assertTrue(pivot.xpath("//field[@name='uom_id'][@type='row']"))
        self.assertEqual(set(pivot.xpath("//field[@type='measure']/@name")), {"quantity", "amount"})

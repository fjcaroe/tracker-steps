from datetime import datetime, timedelta
from uuid import uuid4
from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged("post_install", "-at_install")
class TestNursery(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.warehouse = env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.unit = env.ref("uom.product_uom_unit")
        cls.plant, cls.seed, cls.tray = env["product.product"].create([
            {"name": "QA Plantín", "is_storable": True, "tracking": "lot", "uom_id": cls.unit.id},
            {"name": "QA Semilla", "is_storable": True, "tracking": "lot", "uom_id": cls.unit.id},
            {"name": "QA Bandeja 128", "is_storable": True, "uom_id": cls.unit.id},
        ])
        cls.customer = env["res.partner"].create({"name": "QA Vivero"})
        cls.species = env["step.especie"].create({"name": "QA Especie de vivero", "type_especie": "frutal", "group_especie": "baya"})
        cls.season = env["step.temporada"].create({"name": "QA Temporada de vivero"})
        cls.cycle = env["step.nursery.cycle"].create({
            "name": "QA Ciclo 35 días", "species_id": cls.species.id, "season_id": cls.season.id,
            "cycle_days": 35, "extra_pct": 10, "tray_id": cls.tray.id, "cells_per_tray": 128,
        })
        cls.bom = env["mrp.bom"].create({
            "product_tmpl_id": cls.plant.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [Command.create({"product_id": cls.seed.id, "product_qty": 1})],
        })
        cls.delivery = datetime(2027, 1, 19, 13)
        cls.location = env["stock.location"].create({
            "name": "QA Mesón", "location_id": cls.warehouse.lot_stock_id.id,
            "company_id": cls.company.id, "usage": "internal", "step_nursery_tray_capacity": 10,
        })

    def _plan(self, quantity=1000, delivery=None):
        order = self.env["sale.order"].create({
            "partner_id": self.customer.id, "warehouse_id": self.warehouse.id,
            "commitment_date": delivery or self.delivery,
            "order_line": [Command.create({"product_id": self.plant.id,
                                           "product_uom_qty": quantity, "price_unit": 100})],
        })
        return self.env["step.nursery.plan"].create({
            "sale_line_id": order.order_line.id, "promised_at": order.commitment_date,
            "cycle_id": self.cycle.id, "bom_id": self.bom.id,
        })

    def test_home_uses_accessible_native_menu(self):
        home = self.env.ref("step_nursery_operations.action_nursery_home")
        root = self.env.ref("step_nursery_operations.menu_nursery_root")
        start = self.env.ref("step_nursery_operations.menu_nursery_home")
        self.assertEqual(home.tag, "step_nursery_home")
        self.assertEqual(root.action, home)
        self.assertEqual(start.action, home)
        self.assertEqual(start.parent_id, root)
        self.assertEqual(root.child_id.sorted("sequence")[:1], start)

    def test_executive_summary_includes_confirmed_sales_and_cost_coverage(self):
        self.company.step_nursery_company = True
        self.seed.standard_price = 2
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.order_id.date_order = datetime(2050, 1, 15, 15)
        plan.action_create_production()
        panel = self.env["step.nursery.operational.panel"]
        day = fields.Date.to_date("2050-01-15")
        expected_cost = sum(plan.production_id.move_raw_ids.mapped("step_nursery_standard_component_total"))
        summary = panel._executive_totals(day, day)["amounts"]
        self.assertEqual(summary["sales"], plan.sale_line_id.price_subtotal)
        self.assertEqual(summary["budget"], expected_cost)
        self.assertEqual(summary["unplanned"], 0)
        self.assertAlmostEqual(summary["margin"], summary["sales"] - expected_cost)
        other = self._plan(quantity=250)
        other.order_id.action_confirm()
        other.order_id.date_order = datetime(2050, 1, 15, 15)
        summary = panel._executive_totals(day, day)["amounts"]
        self.assertEqual(summary["sales"], sum((plan | other).sale_line_id.mapped("price_subtotal")))
        self.assertEqual(summary["unplanned"], 1)
        self.assertIsNone(summary["margin"])

    def test_home_species_filter_and_manufacturing_table_use_native_trays(self):
        self.company.step_nursery_company = True
        self.env.user.write({"groups_id": [
            Command.link(self.env.ref("step_nursery_operations.group_nursery_operator").id),
            Command.link(self.env.ref("account.group_account_user").id),
        ]})
        self.cycle.write({"product_id": self.plant.id, "quantity_basis": "trays"})
        self.seed.standard_price = 2
        plan = self._plan(quantity=10)
        plan.order_id.action_confirm()
        plan.order_id.date_order = datetime(2051, 1, 15, 15)
        plan.action_create_production()
        production = plan.production_id
        production.date_start = datetime(2051, 1, 15, 15)
        panel = self.env["step.nursery.operational.panel"]
        first = fields.Date.to_date("2051-01-15")
        overview = panel.get_executive_overview(first, first, self.species.id)["tables"]
        self.assertEqual(overview["total"]["confirmed_sales"], plan.sale_line_id.price_subtotal)
        self.assertEqual(overview["total"]["confirmed_plants"], 1280)
        operations = panel.get_home_operations(first, first, self.species.id)
        row = next(row for row in operations["rows"] if row["id"] == production.id)
        self.assertEqual(row["actual_trays"], 10)
        self.assertEqual(row["actual_plants"], 1280)
        self.assertEqual(row["standard_cost"], production.step_nursery_standard_total)
        self.assertEqual(row["actual_cost"], sum(wo._cal_cost() for wo in production.workorder_ids))
        self.assertEqual(row["variation"], row["actual_cost"] - row["standard_cost"])
        self.assertEqual(operations["total"]["actual_plants"], 1280)
        category = self.env["product.category"].create({
            "name": "QA Semilla en custodia", "step_nursery_consigned_seed": True,
        })
        self.seed.categ_id = category
        seed_mo = self.env["mrp.production"].create({
            "product_id": self.seed.id, "product_qty": 1, "product_uom_id": self.seed.uom_id.id,
            "company_id": self.company.id, "step_nursery_order": True,
            "date_start": datetime(2051, 1, 15, 15),
        })
        operations = panel.get_home_operations(first, first)
        seed_row = next(row for row in operations["rows"] if row["id"] == seed_mo.id)
        self.assertEqual(seed_row["actual_plants"], 0)
        self.assertEqual(operations["total"]["actual_plants"], 1280)
        self.assertFalse(panel.get_home_operations(first - timedelta(days=1), first - timedelta(days=1),
                                                   self.species.id)["rows"])
        with self.assertRaises(UserError):
            panel.get_home_operations(first + timedelta(days=1), first, self.species.id)

    def test_purchase_requirements_allocate_stock_once_by_customer(self):
        self.company.step_nursery_company = True
        earlier = self._plan(quantity=1000)
        later = self._plan(quantity=500, delivery=self.delivery + timedelta(days=7))
        later.order_id.partner_id = self.env["res.partner"].create({"name": "QA Cliente posterior"})
        for plan in (earlier, later):
            plan.order_id.action_confirm()
            plan.action_create_production()
        first, second = earlier.production_id, later.production_id
        self.assertEqual(first.location_src_id, second.location_src_id)
        lot = self.env["stock.lot"].create({"name": "QA-SUPPLY-LOT", "product_id": self.seed.id, "company_id": self.company.id})
        self.env["stock.quant"]._update_available_quantity(self.seed, first.location_src_id, 1200, lot_id=lot)
        reviewer = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Compras de vivero", "login": "nursery-purchase-qa", "company_id": self.company.id,
            "company_ids": [Command.set(self.company.ids)], "groups_id": [Command.set([
                self.env.ref("step_nursery_operations.group_nursery_operator").id,
                self.env.ref("purchase.group_purchase_manager").id, self.env.ref("stock.group_stock_manager").id,
                self.env.ref("sales_team.group_sale_salesman_all_leads").id,
            ])],
        })
        report = self.env["step.nursery.purchase.requirements"].with_user(reviewer).create({"date_to": later.promised_at.date()})
        rows = report._requirements()
        first_row = next(row for row in rows if row["production_id"] == first.id)
        second_row = next(row for row in rows if row["production_id"] == second.id)
        self.assertEqual(first_row["purchase_qty"], 0)
        self.assertEqual(first_row["reserved_qty"] + first_row["available_qty"], 1152)
        self.assertEqual(second_row["reserved_qty"] + second_row["available_qty"], 48)
        self.assertEqual(second_row["purchase_qty"], second_row["required_qty"] - 48)
        report.partner_id = later.partner_id
        self.assertEqual(report._requirements(), [second_row])
        report.action_open()
        action = report.line_ids.action_open_purchase()
        self.assertEqual(action["res_model"], "purchase.order")
        self.assertEqual(action["context"]["default_order_line"][0][2]["product_qty"], second_row["purchase_qty"])

    def test_generic_sale_validation_explains_conflicting_options(self):
        self.company.step_nursery_company = True
        order = self._plan().order_id
        line = order.order_line
        order.step_nursery_generic_order = True
        with self.assertRaisesRegex(ValidationError, "desmarque Abastecer desde producción genérica"), self.cr.savepoint():
            line.step_nursery_use_generic_stock = True
        with self.assertRaisesRegex(ValidationError, "desmarque Producción genérica en el pedido"), self.cr.savepoint():
            line.step_nursery_use_generic_stock = True
        order.step_nursery_generic_order = False
        line.step_nursery_use_generic_stock = True
        self.assertTrue(line.step_nursery_use_generic_stock)

    def test_generic_lot_proposes_partial_allocations_by_delivery_and_market(self):
        self.company.step_nursery_company = True
        market, other_market = self.env["step.fruit.market"].create([
            {"name": "QA Asia", "code": "QAMK1", "abbreviation": "QA1"},
            {"name": "QA Otro", "code": "QAMK2", "abbreviation": "QA2"},
        ])
        source = self._plan(quantity=1000)
        generic_customer = self.env["res.partner"].create({
            "name": "QA Pedido general", "step_export_generic_receiver": True, "step_export_market_id": market.id,
        })
        source.order_id.write({"partner_id": generic_customer.id, "step_nursery_generic_order": True,
                               "step_nursery_market_id": market.id})
        source.sale_line_id.price_unit = 0
        source.order_id.action_confirm()
        self.assertFalse(source.order_id.picking_ids)
        self.assertEqual(source.order_id.invoice_status, "no")
        source.action_create_production()
        targets = self.env["step.nursery.plan"]
        for customer_name, customer_market, delay in (("First", market, 0), ("Second", market, 7), ("Other", other_market, -1)):
            target = self._plan(quantity=700, delivery=self.delivery + timedelta(days=delay))
            target.order_id.partner_id = self.env["res.partner"].create({"name": customer_name, "step_export_market_id": customer_market.id})
            target.sale_line_id.step_nursery_use_generic_stock = True
            target.order_id.action_confirm()
            targets |= target
        first, second, incompatible = targets
        production = source.production_id
        seed_lot = self.env["stock.lot"].create({"name": "QA-GENERIC-SEED", "product_id": self.seed.id, "company_id": self.company.id})
        finished_lot = self.env["stock.lot"].create({"name": "QA-GENERIC-LOT", "product_id": self.plant.id, "company_id": self.company.id})
        self.env["stock.quant"]._update_available_quantity(self.seed, production.location_src_id, source.sowing_units, lot_id=seed_lot)
        production.action_confirm()
        production.action_assign()
        production.lot_producing_id = finished_lot
        production.qty_producing = source.sowing_units
        production.move_raw_ids.picked = True
        production.button_mark_done()
        self.assertEqual(production.state, "done")
        self.assertEqual(finished_lot.step_nursery_generic_production_id, production)
        moves = targets.sale_line_id.move_ids
        moves._action_assign()
        self.assertFalse(moves.move_line_ids.filtered(lambda item: item.lot_id == finished_lot))
        reviewer = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Asignaciones de vivero", "login": "nursery-generic-qa", "company_id": self.company.id,
            "company_ids": [Command.set(self.company.ids)], "groups_id": [Command.set([
                self.env.ref("step_nursery_operations.group_nursery_operator").id,
                self.env.ref("stock.group_stock_manager").id, self.env.ref("sales_team.group_sale_salesman_all_leads").id,
            ])],
        })
        wizard = self.env["step.nursery.generic.allocation"].with_user(reviewer).create({
            "production_id": production.id, "lot_id": finished_lot.id,
        })
        wizard.action_propose()
        self.assertEqual(wizard.available_qty, 1152)
        self.assertEqual(wizard.line_ids.mapped("sale_id"), (first | second).order_id)
        self.assertEqual(wizard.line_ids.mapped("proposed_qty"), [700, 452])
        wizard.action_confirm()
        self.assertEqual(first.sale_line_id.step_nursery_generic_allocated_qty, 700)
        self.assertEqual(second.sale_line_id.step_nursery_generic_allocated_qty, 452)
        self.assertEqual(incompatible.sale_line_id.step_nursery_generic_allocated_qty, 0)
        self.assertEqual(first.sowing_units, 0)
        self.assertEqual(second.sowing_units, 384)
        self.assertEqual(wizard._proposal(), (0, []))

    def test_sales_program_generates_weeks_and_sows_without_sale_order(self):
        self.company.step_nursery_company = True
        self.cycle.product_id = self.plant
        market = self.env["step.fruit.market"].create({"name": "QA Programa Asia", "code": "QAPROG", "abbreviation": "QAP"})
        program = self.env["step.nursery.sales.program"].create({
            "name": "QA Programa Generic", "generic": True, "market_id": market.id, "company_id": self.company.id,
            "warehouse_id": self.warehouse.id, "season_id": self.season.id, "species_id": self.species.id,
            "date_start": "2027-01-04", "date_end": "2027-01-17", "currency_id": self.company.currency_id.id,
        })
        self.assertIn(self.plant, program.allowed_product_ids)
        generator = self.env["step.nursery.sales.program.generate"].create({"program_id": program.id, "product_id": self.plant.id,
            "cycle_id": self.cycle.id, "tray_qty": 10, "price_tray": 1000})
        generator.action_generate()
        generator.action_generate()
        self.assertEqual(len(program.line_ids), 2)
        self.assertEqual(program.line_ids.mapped("week_start"), [fields.Date.to_date("2027-01-04"), fields.Date.to_date("2027-01-11")])
        self.assertEqual((program.tray_qty, program.plant_qty, program.amount_currency), (20, 2560, 20000))
        program.action_validate()
        program.action_current()
        line = program.line_ids[0]
        action = line.action_open_plan()
        self.assertEqual(action["context"]["default_program_line_id"], line.id)
        plan = self.env["step.nursery.plan"].create({"program_line_id": line.id, "bom_id": self.bom.id})
        self.assertFalse(plan.sale_line_id)
        self.assertFalse(plan.partner_id)
        self.assertEqual(plan.company_id, self.company)
        self.assertEqual(plan.product_id, self.plant)
        self.assertEqual(plan.promised_units, 1280)
        self.assertEqual(plan.order_state, "sale")
        plan.action_create_production()
        production = plan.production_id
        self.assertFalse(production.sale_line_id)
        self.assertTrue(production.step_nursery_generic_order)
        self.assertEqual(production.step_nursery_generic_market_id, market)
        self.assertEqual(plan.action_create_production()["res_id"], production.id)
        self.assertTrue(self.env["step.nursery.plan.report"].search([("plan_id", "=", plan.id)]))
        report = self.env.ref("step_nursery_operations.action_nursery_sales_program_report")
        self.assertEqual(report.view_mode, "gantt,pivot,list")
        seed_lot = self.env["stock.lot"].create({"name": "QA-PROGRAM-SEED", "product_id": self.seed.id, "company_id": self.company.id})
        finished_lot = self.env["stock.lot"].create({"name": "QA-PROGRAM-LOT", "product_id": self.plant.id, "company_id": self.company.id})
        self.env["stock.quant"]._update_available_quantity(self.seed, production.location_src_id, plan.sowing_units, lot_id=seed_lot)
        production.action_confirm()
        production.action_assign()
        production.lot_producing_id = finished_lot
        production.qty_producing = plan.sowing_units
        production.move_raw_ids.picked = True
        production.button_mark_done()
        self.assertEqual(finished_lot.step_nursery_generic_production_id, production)
        target = self._plan(quantity=500)
        customer = self.env["res.partner"].create({"name": "QA Cliente del programa", "step_export_market_id": market.id})
        target.order_id.partner_id = customer
        target.order_id.step_nursery_sales_program_id = program
        target.sale_line_id.step_nursery_use_generic_stock = True
        target.order_id.action_confirm()
        reviewer = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Programa", "login": "nursery-program-qa", "company_id": self.company.id,
            "company_ids": [Command.set(self.company.ids)], "groups_id": [Command.set([
                self.env.ref("step_nursery_operations.group_nursery_operator").id,
                self.env.ref("stock.group_stock_manager").id, self.env.ref("sales_team.group_sale_salesman_all_leads").id,
            ])],
        })
        allocation = self.env["step.nursery.generic.allocation"].with_user(reviewer).create({"production_id": production.id, "lot_id": finished_lot.id})
        allocation.action_propose()
        self.assertEqual(allocation.line_ids.sale_id, target.order_id)
        allocation.action_confirm()
        self.assertEqual(target.sale_line_id.step_nursery_generic_allocated_qty, 500)
        version = self.env["step.nursery.sales.program"].browse(program.action_new_version()["res_id"])
        self.assertEqual(version.version, 2)
        self.assertEqual(version.tray_qty, 20)
        version.action_validate()
        version.action_current()
        self.assertEqual(program.state, "replaced")
        self.assertEqual(plan.order_state, "sale")
        with self.assertRaises(UserError):
            self.env["step.nursery.plan"].create({"program_line_id": version.line_ids[0].id, "bom_id": self.bom.id})

    def test_sales_program_budget_uses_master_cost_and_distinct_week_volumes(self):
        self.company.step_nursery_company = True
        self.env.user.write({"groups_id": [
            Command.link(self.env.ref("step_nursery_operations.group_nursery_operator").id),
            Command.link(self.env.ref("account.group_account_user").id),
        ]})
        self.cycle.write({"product_id": self.plant.id, "quantity_basis": "trays"})
        self.seed.write({"step_export_budget_cost": 2.5, "standard_price": 99})
        self.tray.step_export_budget_cost = 3
        self.bom.bom_line_ids = [
            Command.update(self.bom.bom_line_ids.id, {"product_qty": 130}),
            Command.create({"product_id": self.tray.id, "product_qty": 1}),
        ]
        center = self.env["mrp.workcenter"].create({"name": "QA Presupuesto programa", "company_id": self.company.id})
        stage = self.env["mrp.routing.workcenter"].create({
            "name": "QA Siembra programa", "bom_id": self.bom.id, "workcenter_id": center.id,
            "step_nursery_days": 5, "step_nursery_standard_tray_cost": 40,
        })
        self.cycle.operation_ids = stage
        program = self.env["step.nursery.sales.program"].create({
            "name": "QA Programa presupuesto", "partner_id": self.customer.id, "season_id": self.season.id,
            "species_id": self.species.id, "date_start": "2027-01-04", "date_end": "2027-02-01",
        })
        self.env["step.nursery.sales.program.generate"].create({
            "program_id": program.id, "product_id": self.plant.id, "cycle_id": self.cycle.id,
            "distribution_mode": "monthly", "month_week": "1", "tray_qty": 10, "price_tray": 500,
        }).action_generate()
        program.action_validate()
        program.action_current()
        version = self.env[program._name].browse(program.action_new_version()["res_id"])
        version.line_ids.write({"price_tray": 600})
        version.action_validate()
        self.assertEqual(version.tray_qty, 20)
        materials, stages = version.line_ids[0]._budget_values()
        self.assertEqual({row[0]: (row[2], row[3], row[4]) for row in materials},
                         {self.seed: (1300, 2.5, 3250), self.tray: (10, 3, 30)})
        self.assertEqual(stages, [(stage, 400)])
        other_product = self.env["product.product"].create({"name": "QA Producto de otra receta"})
        other_bom = self.env["mrp.bom"].create({"product_tmpl_id": other_product.product_tmpl_id.id})
        other_stage = self.env["mrp.routing.workcenter"].create({
            "name": "QA Etapa de otra receta", "bom_id": other_bom.id, "workcenter_id": center.id,
        })
        self.cycle.operation_ids = other_stage
        self.assertEqual(version.line_ids[0]._budget_recipe(), self.bom)
        self.cycle.operation_ids = stage
        self.assertIn("Margen (%)", version.budget_result)
        self.assertIn("Costo estándar", version.budget_materials)
        reports = self.env["step.nursery.budget.report"]
        report = reports.create({"kind": "program_budget", "season_id": self.season.id})
        action = report.action_open()
        self.assertEqual(action["views"][0][1], "pivot")
        lines = report.line_ids
        self.assertEqual(lines.program_id, version)
        self.assertEqual(sum(lines.mapped("amount")), 12000 - 2 * (3250 + 30 + 400))
        self.assertEqual(lines._read_group([("id", "in", lines.ids)], [], ["tray_qty:sum", "plant_qty:sum"]), [(20, 2560)])
        material_report = reports.create({"kind": "program_materials", "season_id": self.season.id})
        material_report.action_open()
        lines = material_report.line_ids
        self.assertEqual(sum(lines.filtered(lambda row: row.material_id == self.seed).mapped("quantity")), 2600)
        self.assertEqual(sum(lines.mapped("amount")), 2 * (3250 + 30))
        self.assertEqual(lines._read_group([("id", "in", lines.ids)], [], ["tray_qty:sum", "plant_qty:sum"]), [(20, 2560)])
        self.assertFalse(lines.filtered("missing_cost"))
        material_report.current_only = True
        material_report.action_open()
        self.assertEqual(material_report.line_ids.program_id, program)
        panel = self.env["step.nursery.operational.panel"]
        first, last = fields.Date.to_date("2027-01-04"), fields.Date.to_date("2027-02-01")
        overview, _sales = panel._home_executive_tables(first, last, self.species.id)
        self.assertEqual(overview["total"]["planned_sales"], 10000)
        self.assertEqual(overview["total"]["planned_plants"], 2560)
        self.assertEqual(overview["total"]["planned_trays"], 20)
        self.assertEqual(overview["total"]["planned_cost"], 2 * (3250 + 30 + 400))
        partial, _sales = panel._home_executive_tables(first, first, self.species.id)
        self.assertEqual(partial["total"]["planned_plants"], 1280)
        self.seed.step_export_budget_cost = 0
        incomplete, _sales = panel._home_executive_tables(first, last, self.species.id)
        self.assertIsNone(incomplete["total"]["planned_cost"])
        self.assertEqual(incomplete["missing_budget"], 2)
        material_report.action_open()
        self.assertTrue(all(material_report.line_ids.filtered(lambda row: row.material_id == self.seed).mapped("missing_cost")))
        self.assertFalse(version.line_ids.plan_ids)

    def test_sales_program_monthly_distribution_uses_calendar_mondays(self):
        self.company.step_nursery_company = True
        self.cycle.product_id = self.plant
        program = self.env["step.nursery.sales.program"].create({
            "name": "QA Programa mensual", "partner_id": self.customer.id, "season_id": self.season.id,
            "species_id": self.species.id, "date_start": "2027-04-01", "date_end": "2027-06-30",
        })
        wizard = self.env["step.nursery.sales.program.generate"].create({
            "program_id": program.id, "product_id": self.plant.id, "cycle_id": self.cycle.id,
            "distribution_mode": "monthly", "month_week": "1", "tray_qty": 10000, "price_tray": 1400,
        })
        schedules = {
            "1": ["2027-04-05", "2027-05-03", "2027-06-07"],
            "2": ["2027-04-12", "2027-05-10", "2027-06-14"],
            "3": ["2027-04-19", "2027-05-17", "2027-06-21"],
            "4": ["2027-04-26", "2027-05-24", "2027-06-28"],
        }
        for month_week, expected in schedules.items():
            wizard.month_week = month_week
            self.assertEqual(wizard._generation_weeks(), [fields.Date.to_date(day) for day in expected])
        wizard.month_week = "1"
        wizard.action_generate()
        self.assertEqual(program.line_ids.mapped("week_start"), [fields.Date.to_date(day) for day in schedules["1"]])
        self.assertEqual(program.line_ids.mapped("tray_qty"), [10000, 10000, 10000])
        self.assertEqual((program.tray_qty, program.plant_qty, program.amount_currency), (30000, 3840000, 42000000))
        original = program.line_ids
        wizard.write({"tray_qty": 20000, "price_tray": 1500})
        wizard.action_generate()
        self.assertEqual(program.line_ids, original)
        self.assertEqual(program.line_ids.mapped("price_tray"), [1400, 1400, 1400])

        # The first Monday of December precedes a partial start date. January's
        # first Monday is within the new year's end date.
        partial = program.copy({"name": "QA Período parcial", "line_ids": [],
                                "date_start": "2027-12-10", "date_end": "2028-01-03"})
        wizard.program_id = partial
        self.assertEqual(wizard._generation_weeks(), [fields.Date.to_date("2028-01-03")])
        wizard.month_week = "4"
        self.assertEqual(wizard._generation_weeks(), [fields.Date.to_date("2027-12-27")])
        partial.write({"date_start": "2027-12-10", "date_end": "2027-12-12"})
        self.assertEqual(wizard._generation_weeks(), [])
        with self.assertRaises(UserError):
            wizard.action_generate()
        self.assertFalse(partial.line_ids)

    def test_sales_program_filters_species_and_type_across_seasons(self):
        self.company.step_nursery_company = True
        self.cycle.product_id = self.plant
        alias = self.env["step.especie"].create({
            "name": self.species.name, "type_especie": "frutal", "group_especie": "baya",
            "company_ids": [Command.set(self.species.company_ids.ids)],
            "step_nursery_equivalent_species_id": self.species.id,
        })
        season = self.env["step.temporada"].create({"name": "QA Temporada Comercial"})
        category = self.env["product.category"].create({"name": "QA Servicio maquila", "step_nursery_maquila": True})
        maquila = self.env["product.product"].create({
            "name": "QA Maquila", "categ_id": category.id, "uom_id": self.unit.id,
        })
        maquila_cycle = self.cycle.copy({"species_id": alias.id, "season_id": season.id, "product_id": maquila.id})
        master_product = self.env["product.product"].create({
            "name": "QA Almácigo sin ciclo", "step_export_species_id": self.species.id,
        })
        program = self.env["step.nursery.sales.program"].create({
            "name": "QA Programa Tipo", "partner_id": self.customer.id, "season_id": season.id,
            "species_id": alias.id, "date_start": "2027-01-04", "date_end": "2027-01-17",
        })
        self.assertEqual(program.program_type, "general")
        self.assertIn(self.plant, program.allowed_product_ids)
        self.assertIn(master_product, program.allowed_product_ids)
        self.assertNotIn(maquila, program.allowed_product_ids)
        self.assertNotIn(self.seed, program.allowed_product_ids)
        generator = self.env["step.nursery.sales.program.generate"].create({
            "program_id": program.id, "product_id": self.plant.id, "cycle_id": self.cycle.id, "tray_qty": 3,
        })
        self.assertEqual(generator.allowed_cycle_ids, self.cycle)
        generator.action_generate()
        self.assertEqual(program.plant_qty, 768)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            program.program_type = "maquila"
        wrong = self.env["step.nursery.sales.program.generate"].create({
            "program_id": program.id, "product_id": maquila.id, "cycle_id": maquila_cycle.id,
        })
        with self.assertRaises(UserError):
            wrong.action_generate()
        service_program = program.copy({"name": "QA Programa Maquila", "line_ids": [], "program_type": "maquila"})
        self.assertEqual(service_program.allowed_product_ids, maquila)
        service_generator = self.env["step.nursery.sales.program.generate"].create({
            "program_id": service_program.id, "product_id": maquila.id, "cycle_id": maquila_cycle.id,
            "tray_qty": 2,
        })
        service_generator.action_generate()
        self.assertEqual(service_program.line_ids.mapped("program_type"), ["maquila", "maquila"])
        self.assertEqual(service_program.plant_qty, 512)

    def test_direct_sale_mo_costs_use_program_trays_without_sowing_plan(self):
        self.company.step_nursery_company = True
        self.cycle.write({"product_id": self.plant.id, "quantity_basis": "trays"})
        program = self.env["step.nursery.sales.program"].create({
            "name": "QA Costos por bandeja", "partner_id": self.customer.id, "season_id": self.season.id,
            "species_id": self.species.id, "date_start": "2027-01-04", "date_end": "2027-01-10",
            "line_ids": [Command.create({"product_id": self.plant.id, "cycle_id": self.cycle.id,
                                         "week_start": "2027-01-04", "tray_qty": 80, "price_tray": 100})],
        })
        program.action_validate()
        sale = self.env["sale.order"].create({
            "partner_id": self.customer.id, "warehouse_id": self.warehouse.id,
            "step_nursery_sales_program_id": program.id,
            "order_line": [Command.create({"product_id": self.plant.id, "product_uom_qty": 80, "price_unit": 100})],
        })
        sale.action_confirm()
        mo = self.env["mrp.production"].create({
            "product_id": self.plant.id, "bom_id": self.bom.id, "product_uom_id": self.unit.id,
            "product_qty": 30, "picking_type_id": self.warehouse.manu_type_id.id,
        })
        self.assertEqual(mo.step_nursery_standard_trays, 0)
        mo.sale_line_id = sale.order_line
        self.assertEqual(mo.step_nursery_standard_trays, 30)
        mo.product_qty = 50
        self.assertEqual(mo.step_nursery_standard_trays, 50)
        mo.sale_line_id = False
        self.assertEqual(mo.step_nursery_standard_trays, 0)

    def test_sales_program_links_commercial_orders_and_counts_posted_quantities(self):
        self.company.step_nursery_company = True
        products = self.env["product.product"].create([
            {"name": "QA Programa producto A", "type": "service", "uom_id": self.unit.id, "invoice_policy": "order"},
            {"name": "QA Programa producto B", "type": "service", "uom_id": self.unit.id, "invoice_policy": "order"},
        ])
        first, second = products
        self.cycle.product_id = first
        second_tray = self.env["product.product"].create({
            "name": "QA Bandeja comercial de programa", "is_storable": True, "uom_id": self.unit.id,
        })
        second_cycle = self.cycle.copy({"product_id": second.id, "tray_id": second_tray.id, "quantity_basis": "trays"})
        program = self.env["step.nursery.sales.program"].create({
            "name": "QA Programa facturación", "partner_id": self.customer.id, "season_id": self.season.id,
            "species_id": self.species.id, "date_start": "2027-01-04", "date_end": "2027-01-10",
            "line_ids": [Command.create({"product_id": product.id, "cycle_id": cycle.id,
                                         "week_start": "2027-01-04", "tray_qty": 1 if product == first else 2, "price_tray": 1000})
                         for product, cycle in ((first, self.cycle), (second, second_cycle))],
        })
        program.action_validate()
        def make_order(customer, lines):
            return self.env["sale.order"].create({
                "partner_id": customer.id, "warehouse_id": self.warehouse.id,
                "order_line": [Command.create({"product_id": product.id, "product_uom_qty": qty, "price_unit": price})
                               for product, qty, price in lines],
            })
        sale_a = make_order(self.customer, [(first, 160, 12)])
        sale_b = make_order(self.customer, [(second, 2, 15)])
        self.assertIn(program, sale_a.step_nursery_allowed_program_ids)
        self.assertIn(program, sale_b.step_nursery_allowed_program_ids)
        outsider = make_order(self.env["res.partner"].create({"name": "QA Cliente ajeno"}), [(first, 128, 12)])
        self.assertNotIn(program, outsider.step_nursery_allowed_program_ids)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            outsider.step_nursery_sales_program_id = program
        with self.assertRaises(UserError), self.cr.savepoint():
            sale_a.action_confirm()
        (sale_a | sale_b).write({"step_nursery_sales_program_id": program.id})
        (sale_a | sale_b).action_confirm()
        self.assertEqual(sale_a.order_line.price_unit, 12)
        self.assertEqual(program.amount_currency, 3000)
        self.assertEqual(program.sale_order_count, 2)
        self.assertEqual(program.remaining_plant_qty, 384)
        self.assertFalse(program.fulfilled)

        income = self.env["account.account"].create({
            "name": "QA Ingreso programa", "code": "98765438", "account_type": "income",
            "company_ids": [Command.set(self.company.ids)]})
        receivable = self.env["account.account"].create({
            "name": "QA Cobro programa", "code": "98765439", "account_type": "asset_receivable", "reconcile": True,
            "company_ids": [Command.set(self.company.ids)]})
        self.customer.with_company(self.company).property_account_receivable_id = receivable
        journal = self.env["account.journal"].create({
            "name": "QA Diario Programa", "code": "QAPRG", "type": "sale", "company_id": self.company.id,
            "l10n_latam_use_documents": False})
        products.with_company(self.company).property_account_income_id = income
        products.taxes_id = False

        def invoice(order, quantity, move_type="out_invoice"):
            line = order.order_line
            return self.env["account.move"].create({
                "move_type": move_type, "partner_id": order.partner_id.id, "company_id": self.company.id,
                "journal_id": journal.id, "invoice_date": fields.Date.today(),
                "invoice_line_ids": [Command.create({"product_id": line.product_id.id, "quantity": quantity,
                    "product_uom_id": line.product_uom.id, "price_unit": line.price_unit, "account_id": income.id,
                    "sale_line_ids": [Command.link(line.id)], "tax_ids": [Command.clear()]})],
            })

        bill_a = invoice(sale_a, 160)
        self.assertEqual(program.invoiced_plant_qty, 0)
        bill_a.action_post()
        self.assertEqual(program.invoiced_plant_qty, 160)
        self.assertEqual(program.remaining_plant_qty, 256)
        self.assertAlmostEqual(program.fulfillment_pct, 100 / 3)
        self.assertFalse(program.fulfilled)
        bill_b = invoice(sale_b, 2)
        bill_b.action_post()
        self.assertEqual(program.invoiced_plant_qty, 416)
        self.assertEqual(program.remaining_plant_qty, 0)
        self.assertEqual(program.fulfillment_pct, 100)
        self.assertTrue(program.fulfilled)
        refund = invoice(sale_b, 1, "out_refund")
        refund.action_post()
        self.assertEqual(program.invoiced_plant_qty, 288)
        self.assertEqual(program.remaining_plant_qty, 128)
        self.assertAlmostEqual(program.fulfillment_pct, 200 / 3)
        self.assertFalse(program.fulfilled)
        self.assertIn(first.name, program.fulfillment_detail)
        self.assertIn(second.name, program.fulfillment_detail)

        program.action_current()
        version = self.env["step.nursery.sales.program"].browse(program.action_new_version()["res_id"])
        version.action_validate()
        version.action_current()
        self.assertEqual(sale_a.step_nursery_sales_program_id, program)
        self.assertEqual(version.remaining_plant_qty, 128)
        self.assertEqual(version.sale_order_count, 2)
        self.assertEqual(set(version.action_open_sale_orders()["domain"][0][2]), {sale_a.id, sale_b.id})

    def test_sales_program_generic_market_requires_customer_market(self):
        self.company.step_nursery_company = True
        self.cycle.product_id = self.plant
        market, other_market = self.env["step.fruit.market"].create([
            {"name": "QA Mercado programa", "code": "QAMP", "abbreviation": "QAMP"},
            {"name": "QA Mercado incompatible", "code": "QAMI", "abbreviation": "QAMI"},
        ])
        self.customer.step_export_market_id = market
        program = self.env["step.nursery.sales.program"].create({
            "name": "QA Programa mercado", "generic": True, "market_id": market.id,
            "season_id": self.season.id, "species_id": self.species.id,
            "date_start": "2027-01-04", "date_end": "2027-01-10",
            "line_ids": [Command.create({"product_id": self.plant.id, "cycle_id": self.cycle.id,
                                         "week_start": "2027-01-04", "tray_qty": 1})],
        })
        program.action_validate()
        plan = self._plan()
        self.assertIn(program, plan.order_id.step_nursery_allowed_program_ids)
        plan.order_id.step_nursery_sales_program_id = program
        seller = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Vendedor de programa", "login": "qa-nursery-program-sales",
            "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            "groups_id": [Command.set([self.env.ref("sales_team.group_sale_salesman").id])],
        })
        plan.order_id.user_id = seller
        self.assertIn(program.id, plan.order_id.with_user(seller).step_nursery_allowed_program_ids.ids)
        with self.assertRaises(AccessError):
            program.with_user(seller).check_access("write")
        with self.assertRaises(ValidationError), self.cr.savepoint():
            plan.order_id.step_nursery_market_id = other_market
        incompatible = self._plan()
        incompatible.order_id.partner_id = self.env["res.partner"].create({
            "name": "QA Cliente mercado ajeno", "step_export_market_id": other_market.id})
        self.assertNotIn(program, incompatible.order_id.step_nursery_allowed_program_ids)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            incompatible.order_id.step_nursery_sales_program_id = program

    def test_supplier_germination_alert_and_sample_loss(self):
        self.company.step_nursery_company = True
        plan = self._plan(quantity=100)
        plan.order_id.action_confirm()
        plan.action_create_production()
        production = plan.production_id
        lot = self.env["stock.lot"].create({"name": "QA-SUPPLIER-GERM", "product_id": self.seed.id, "company_id": self.company.id,
            "step_nursery_seed": True, "step_nursery_declared_germination_known": True, "step_nursery_declared_germination_pct": 85})
        self.seed.standard_price = 2
        self.env["stock.quant"]._update_available_quantity(self.seed, production.location_src_id, plan.sowing_units, lot_id=lot)
        production.action_confirm()
        production.action_assign()
        self.env["quality.alert.team"].create({"name": "QA Germinación", "company_id": self.company.id})
        event = self.env["step.nursery.event"].create({"production_id": production.id, "kind": "germination",
            "sample_count": 20, "germinated_count": 14, "step_nursery_seed_lot_id": lot.id})
        self.assertEqual(event.step_nursery_declared_pct, 85)
        alerts = self.env["quality.alert"].search([("step_nursery_germination_event_id", "=", event.id)])
        self.assertEqual(len(alerts), 1)
        event.germinated_count = 15
        self.assertEqual(self.env["quality.alert"].search_count([("step_nursery_germination_event_id", "=", event.id)]), 1)
        report = self.env["step.nursery.loss.report"].create({"production_id": production.id})
        row, = report._loss_rows(production)
        self.assertEqual(row["stage"], "germination")
        self.assertEqual(row["method"], "sample")
        self.assertEqual(row["failure_rate"], .25)
        self.assertAlmostEqual(row["estimated_loss_qty"], plan.sowing_units * .25)
        self.assertAlmostEqual(row["standard_loss_cost"], plan.sowing_units * 2 * .25)

    def test_workorder_authorization_and_native_predecessor(self):
        self.company.step_nursery_company = True
        center = self.env["mrp.workcenter"].create({"name": "QA Control de OT", "company_id": self.company.id})
        first, second = self.env["mrp.routing.workcenter"].create([
            {"name": "Primera", "workcenter_id": center.id, "bom_id": self.bom.id, "sequence": 10, "step_nursery_days": 2},
            {"name": "Segunda", "workcenter_id": center.id, "bom_id": self.bom.id, "sequence": 20, "step_nursery_days": 3,
             "step_nursery_requires_approval": True},
        ])
        manager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Administrador OT", "login": "nursery-approval-qa", "company_id": self.company.id,
            "company_ids": [Command.set(self.company.ids)], "groups_id": [Command.set([
                self.env.ref("step_nursery_operations.group_nursery_manager").id,
                self.env.ref("mrp.group_mrp_manager").id, self.env.ref("stock.group_stock_manager").id,
            ])],
        })
        self.cycle.operation_ids = first | second
        self.cycle.with_user(manager).action_nursery_sequence_recipe()
        self.assertEqual(second.blocked_by_operation_ids, first)
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        mo.action_confirm()
        predecessor, following = mo.workorder_ids.sorted("sequence")
        self.assertEqual(following.blocked_by_workorder_ids, predecessor)
        with self.assertRaises(UserError):
            following._check_nursery_approval()
        predecessor.state = "done"
        with self.assertRaises(UserError):
            following._check_nursery_approval()
        following.with_user(manager).action_nursery_approve()
        self.assertEqual(following.step_nursery_approved_by, manager)
        following._check_nursery_approval()

    def test_production_progress_follows_native_workorders(self):
        self.company.step_nursery_company = True
        center = self.env["mrp.workcenter"].create({"name": "QA Seguimiento", "company_id": self.company.id})
        prepare, grow = self.env["mrp.routing.workcenter"].create([
            {"name": "Preparar", "workcenter_id": center.id, "bom_id": self.bom.id,
             "sequence": 10, "step_nursery_days": 2},
            {"name": "Desarrollar", "workcenter_id": center.id, "bom_id": self.bom.id,
             "sequence": 20, "step_nursery_days": 3},
        ])
        self.cycle.operation_ids = prepare | grow
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        production = plan.production_id
        first = production.workorder_ids.filtered(lambda order: order.operation_id == prepare)
        second = production.workorder_ids.filtered(lambda order: order.operation_id == grow)
        self.assertEqual(production.step_nursery_current_workorder_id, first)
        self.assertEqual(production.step_nursery_workorders_total, 2)
        self.assertEqual(production.step_nursery_progress_partner_ids, self.customer)
        self.assertEqual(production.step_nursery_stage_end, plan.stage_ids[0].end_date)
        self.assertEqual(production.step_nursery_progress_pct, 0)
        first.state = "done"
        self.assertEqual(production.step_nursery_current_workorder_id, second)
        self.assertEqual(production.step_nursery_workorders_done, 1)
        self.assertEqual(production.step_nursery_progress_pct, 50)
        self.assertEqual(production.step_nursery_stage_end, plan.stage_ids[1].end_date)

    def test_sowing_from_order_without_increasing_commitment(self):
        plan = self._plan()
        plan.sale_line_id.order_id.action_confirm()
        plan.action_create_production()
        native = plan.production_id
        self.assertEqual(plan.sowing_at, self.delivery - timedelta(days=35))
        self.assertEqual((plan.promised_units, plan.tray_count, plan.sowing_units), (1000, 9, 1152))
        self.assertEqual(native.product_qty, 1152)
        self.assertEqual(native.date_start, plan.sowing_at)
        self.assertEqual(plan.sale_line_id.product_uom_qty, 1000)
        self.assertEqual(plan.action_create_production()["res_id"], native.id)
        self.assertEqual(plan.sale_line_id.order_id.picking_ids.move_ids.product_uom_qty, 1000)

    def test_standard_cost_uses_component_units_stage_rates_and_explicit_zero(self):
        dozen = self.env.ref("uom.product_uom_dozen")
        self.seed.standard_price = 2
        self.bom.bom_line_ids.product_uom_id = dozen
        workcenter = self.env["mrp.workcenter"].create({"name": "QA Costo estándar", "company_id": self.company.id})
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "Sembrar", "workcenter_id": workcenter.id, "bom_id": self.bom.id,
            "step_nursery_standard_tray_cost": 4,
        })
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        component = mo.move_raw_ids.filtered(lambda move: move.product_id == self.seed)
        workorder = mo.workorder_ids.filtered(lambda order: order.operation_id == operation)
        self.assertEqual(len(component), 1)
        self.assertEqual(len(workorder), 1)
        self.assertEqual(component.step_nursery_catalog_cost, 24)
        self.assertEqual(component.step_nursery_standard_unit_cost, 24)
        self.assertEqual(workorder.step_nursery_standard_stage_total, plan.tray_count * 4)
        component.step_nursery_standard_unit_cost = 3
        self.assertEqual(component.step_nursery_standard_component_total, component.product_uom_qty * 3)
        self.assertAlmostEqual(mo.step_nursery_standard_tray_cost, mo.step_nursery_standard_total / plan.tray_count)
        component.step_nursery_standard_unit_cost = 0
        self.assertEqual(component.step_nursery_standard_component_total, 0)
        self.assertEqual(mo.step_nursery_standard_tray_cost, 4)
        self.assertEqual(component.step_nursery_catalog_cost, 24)

    def test_panel_uses_recorded_tray_capacity_and_cavities(self):
        self.company.step_nursery_company = True
        panel = self.env["step.nursery.operational.panel"].create({})
        plan = self._plan()
        plan.greenhouse_id = self.location
        first = fields.Date.to_date("2027-01-01")
        last = first + timedelta(days=1)
        self.env["step.nursery.slot"].create({
            "plan_id": plan.id, "location_id": self.location.id,
            "start_date": first, "end_date": first, "trays": 6,
        })
        self.assertAlmostEqual(panel._location_rate(plan, first, last, "greenhouse_id"), 6 / 20)

        center = self.env["mrp.workcenter"].create({"name": "QA Siembra", "company_id": self.company.id})
        self.env["mrp.routing.workcenter"].create({
            "name": "Siembra", "workcenter_id": center.id, "bom_id": self.bom.id,
            "step_nursery_kpi_stage": "sow",
        })
        plan.order_id.action_confirm()
        plan.action_create_production()
        order = plan.production_id.workorder_ids
        start = datetime(2027, 1, 1, 9)
        end = start + timedelta(hours=1)
        order.step_nursery_seeds_used = 280
        self.tray.write({"step_nursery_returnable_tray": True, "step_nursery_tray_cells": 128})
        loss = self.env["mrp.workcenter.productivity.loss"].search([("loss_type", "=", "productive")], limit=1)
        self.env["mrp.workcenter.productivity"].create({
            "workorder_id": order.id, "workcenter_id": center.id, "loss_id": loss.id,
            "date_start": start, "date_end": end,
            "step_nursery_tray_product_id": self.tray.id, "step_nursery_tray_qty": 2,
        })
        self.assertEqual(panel._sowing_losses(plan.production_id, start, end + timedelta(seconds=1)), (24, 256))

    def test_stage_output_records_native_product_and_preserves_its_unit(self):
        center = self.env["mrp.workcenter"].create({"name": "QA Sustrato", "company_id": self.company.id})
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "Preparación de sustrato", "workcenter_id": center.id, "bom_id": self.bom.id,
            "step_nursery_days": 1,
        })
        self.cycle.operation_ids = operation
        with self.assertRaises(ValidationError), self.cr.savepoint():
            operation.step_nursery_output_product_id = self.seed
        kg = self.env.ref("uom.product_uom_kgm")
        substrate = self.env["product.product"].create({
            "name": "QA Sustrato obtenido", "is_storable": True, "uom_id": kg.id, "uom_po_id": kg.id,
            "step_nursery_raw_output": True, "step_nursery_output_species_ids": [Command.link(self.species.id)],
        })
        operation.step_nursery_output_product_id = substrate
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        order = plan.production_id.workorder_ids.filtered(lambda record: record.operation_id == operation)
        values = {"quantity": 500, "step_nursery_output_shift": 1, "step_nursery_output_hours": 4}
        order.with_context(default_kind="stage_output").write({
            "step_nursery_stage_output_ids": [Command.create(values)],
        })
        line = order.step_nursery_stage_output_ids
        self.assertEqual(line.production_id, plan.production_id)
        self.assertEqual(line.material_id, substrate)
        self.assertEqual(line.uom_id, kg)
        self.assertEqual(line.step_nursery_output_kind, "raw")
        self.assertEqual(line.quantity, 500)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            line.quantity = -1
        with self.assertRaises(ValidationError), self.cr.savepoint():
            line.material_id = self.seed
        self.seed.write({
            "step_nursery_wip_output": True, "step_nursery_output_species_ids": [Command.link(self.species.id)],
        })
        operation.step_nursery_output_product_id = self.seed
        line2 = self.env["step.nursery.event"].create(dict(values, kind="stage_output", workorder_id=order.id))
        self.assertEqual(line2.step_nursery_output_kind, "wip")
        self.assertEqual(line.material_id, substrate)
        self.assertEqual(line.uom_id, kg)
        self.assertFalse(plan.production_id.move_finished_ids.filtered(lambda move: move.product_id == substrate))
        with self.assertRaises(UserError), self.cr.savepoint():
            line.action_step_nursery_output_inventory()
        component = self.env["product.product"].create({
            "name": "QA Componente sustrato", "is_storable": True, "uom_id": kg.id,
            "uom_po_id": kg.id, "standard_price": 2,
        })
        substrate.standard_price = 2
        self.env["mrp.bom"].create({
            "product_tmpl_id": substrate.product_tmpl_id.id, "product_qty": 1,
            "product_uom_id": kg.id, "company_id": self.company.id,
            "bom_line_ids": [Command.create({"product_id": component.id, "product_qty": 1})],
        })
        action = line.action_step_nursery_output_inventory()
        generated = self.env["mrp.production"].browse(action["res_id"])
        self.assertEqual(line.action_step_nursery_output_inventory()["res_id"], generated.id)
        self.assertEqual(line.step_nursery_output_production_id, generated)
        self.assertEqual((generated.product_id, generated.product_qty, generated.product_uom_id), (substrate, 500, kg))
        self.assertEqual(generated.location_dest_id, plan.production_id.location_dest_id)
        self.env["stock.quant"]._update_available_quantity(component, generated.location_src_id, 500)
        generated.action_confirm()
        generated.action_assign()
        generated.qty_producing = 500
        generated.move_raw_ids.picked = True
        generated.button_mark_done()
        self.assertEqual(generated.state, "done")
        self.assertEqual(sum(generated.move_finished_ids.stock_valuation_layer_ids.mapped("quantity")), 500)
        self.assertEqual(sum(generated.move_raw_ids.stock_valuation_layer_ids.mapped("quantity")), -500)
        self.assertEqual(self.env["stock.quant"]._get_available_quantity(substrate, generated.location_dest_id), 500)
        self.assertFalse(plan.production_id.move_finished_ids.filtered(lambda move: move.product_id == substrate))
        with self.assertRaises(ValidationError), self.cr.savepoint():
            line.quantity = 501
        with self.assertRaises(ValidationError), self.cr.savepoint():
            line.step_nursery_output_production_id = False
        with self.assertRaises(UserError), self.cr.savepoint():
            line2.action_step_nursery_output_inventory()

    def test_workorder_registers_output_and_components_without_recipe_output(self):
        center = self.env["mrp.workcenter"].create({"name": "QA registro OT", "company_id": self.company.id})
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "QA registro", "workcenter_id": center.id, "bom_id": self.bom.id, "step_nursery_days": 1,
        })
        self.cycle.operation_ids = operation
        self.bom.bom_line_ids.write({"product_id": self.tray.id, "operation_id": operation.id})
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        mo.action_confirm()
        order = mo.workorder_ids
        output = self.env["product.product"].create({
            "name": "QA registro producto intermedio", "step_nursery_wip_output": True,
            "step_nursery_output_species_ids": [Command.link(self.species.id)],
        })
        self.assertFalse(order.step_nursery_output_product_id)
        order.step_nursery_stage_product_id = output
        self.assertEqual(order.step_nursery_output_product_id, output)
        order.with_context(default_kind="stage_output").write({
            "step_nursery_stage_output_ids": [Command.create({
                "quantity": 10, "step_nursery_output_shift": 1, "step_nursery_output_hours": 1,
            })],
        })
        self.assertEqual(order.step_nursery_stage_output_ids.material_id, output)
        wizard = self.env["step.nursery.component.register"]
        move = order.move_raw_ids
        existing = wizard.create({"workorder_id": order.id, "component_id": move.id,
                                  "product_id": move.product_id.id, "quantity": 4})
        existing.action_register()
        self.assertEqual(move.quantity, 4)
        self.assertTrue(move.picked and move.manual_consumption)
        extra = wizard.create({"workorder_id": order.id, "product_id": output.id, "quantity": 3})
        extra.action_register()
        created = extra.registered_move_id
        extra.action_register()
        self.assertEqual(created.raw_material_production_id, mo)
        self.assertEqual(created.workorder_id, order)
        self.assertEqual(created.quantity, 3)
        self.assertTrue(created.picked and created.manual_consumption)
        self.assertEqual(len(order.move_raw_ids.filtered(lambda m: m.product_id == output)), 1)
        action = mo.action_nursery_register_component()
        self.assertEqual(action["context"]["default_workorder_id"], order.id)
        self.assertEqual(action["context"]["default_parent_production_id"], mo.id)
        self.assertEqual(order.action_nursery_register_component()["context"], action["context"])
        kg = self.env.ref("uom.product_uom_kgm")
        chemical = self.env["product.product"].create({
            "name": "QA Insumo directo", "is_storable": True, "is_bpa": True,
            "uom_id": kg.id, "uom_po_id": kg.id, "standard_price": 1500,
        })
        room = self.env["stock.location"].create({
            "name": "QA Sala de aplicaciones", "company_id": self.company.id, "usage": "internal",
            "location_id": mo.location_src_id.location_id.id,
        })
        self.env["stock.quant"]._update_available_quantity(chemical, room, 4)
        values = {"product_id": chemical.id, "quantity": 1, "source_id": room.id}
        direct = wizard.with_context(**action["context"])
        for method in ("irrigation", "pump"):
            entry = direct.create(dict(values, method=method))
            entry.action_register()
            entry.action_register()
            used = entry.registered_move_id
            self.assertEqual(used.raw_material_production_id, mo)
            self.assertEqual(used.workorder_id, order)
            self.assertEqual(used.step_nursery_manual_method, method)
            self.assertTrue(used.step_nursery_manual_at)
            self.assertTrue(used.picked)
            self.assertEqual(used.move_line_ids.location_id, room)
            self.assertAlmostEqual(used.quantity, 1)
            self.assertAlmostEqual(used.step_nursery_actual_material_cost, 1500)
        self.assertEqual(len(order.move_raw_ids.filtered(lambda m: m.product_id == chemical)), 2)
        with self.assertRaises(UserError), self.cr.savepoint():
            direct.create(dict(values, method="pump", quantity=3)).action_register()
        self.assertAlmostEqual(self.env["stock.quant"]._get_available_quantity(chemical, room), 2)
        with self.assertRaises(ValidationError):
            direct.create(dict(values, method="irrigation", source_id=False)).action_register()
        # Using one of two planned kg leaves the other available for a second pass.
        pending_values = mo._get_move_raw_values(chemical, 2, kg, operation_id=operation.id)
        pending_values.update({"workorder_id": order.id, "manual_consumption": True})
        pending = self.env["stock.move"].create(pending_values)
        pending._action_confirm(merge=False)
        partial = direct.create(dict(values, method="irrigation", component_id=pending.id))
        partial.action_register()
        self.assertAlmostEqual(pending.product_uom_qty, 1)
        self.assertIn(pending, order._step_offline_components())
        self.assertAlmostEqual(sum((pending | partial.registered_move_id).mapped("product_uom_qty")), 2)

    def test_foliar_bpa_application_consumes_native_order_and_exports_book(self):
        import base64
        from io import BytesIO
        from zipfile import ZipFile

        self.company.step_nursery_company = True
        self.env.user.write({"groups_id": [Command.link(self.env.ref("step_nursery_operations.group_nursery_manager").id)]})
        center = self.env["mrp.workcenter"].create({"name": "QA Aplicaciones", "company_id": self.company.id})
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "QA Fitosanitario", "workcenter_id": center.id, "bom_id": self.bom.id,
            "step_nursery_days": 2, "step_nursery_foliar_stage": True,
        })
        self.cycle.operation_ids = operation
        bench = self.env["stock.location"].create({
            "name": "QA Mesón foliar", "location_id": self.location.id, "company_id": self.company.id,
            "usage": "internal", "step_nursery_area_m2": 100,
        })
        plan = self._plan(quantity=100)
        plan.write({"greenhouse_id": self.location.id, "bench_id": bench.id})
        plan.order_id.action_confirm()
        plan.action_create_production()
        plan.production_id.action_confirm()
        order = plan.production_id.workorder_ids.filtered("step_nursery_foliar_stage")
        self.assertEqual(len(order), 1)
        action = order.action_nursery_new_foliar()
        self.assertEqual(action["context"]["default_step_nursery_workorder_id"], order.id)
        self.assertTrue(action["context"]["default_step_nursery_foliar"])
        employee = self.env["hr.employee"].create({"name": "QA Aplicador", "company_id": self.company.id})
        method = self.env["step.agriculture.application.method"].create({"name": "QA Foliar"})
        app_type = self.env["step.agriculture.application.type"].create({"name": "QA Plagas"})
        pest = self.env["step.agriculture.pest"].create({"name": "QA Objetivo"})
        ingredient = self.env["step.agriculture.active.ingredient"].create({"name": "QA Ingrediente"})
        aptitude = self.env["step.agriculture.pesticide.aptitude"].create({"name": "QA Aptitud"})
        kg = self.env.ref("uom.product_uom_kgm")
        product = self.env["product.product"].create({
            "name": "QA Insumo fitosanitario", "is_storable": True, "is_bpa": True, "uom_id": kg.id,
            "uom_po_id": kg.id, "dia_carencia": 2, "hrs_reingreso": 4, "agriculture_us_withholding_days": 3,
            "agriculture_active_ingredient_id": ingredient.id, "registration_aptitude_id": aptitude.id,
        })
        start = fields.Datetime.now() - timedelta(days=1, hours=1)
        end = start + timedelta(hours=1)
        values = {
            "name": "QA Aplicación foliar", "step_nursery_foliar": True, "company_id": self.company.id,
            "step_nursery_workorder_id": order.id, "step_nursery_bench_id": bench.id,
            "especie_1_id": self.species.id, "step_nursery_season_id": self.season.id,
            "forma_de_aplicar_id": method.id, "tipo_de_aplicacin_id": app_type.id,
            "objetivo_aplicacin_id": pest.id, "step_nursery_recommended_by_id": employee.id,
            "step_nursery_recommended_on": start.date() - timedelta(days=1), "trabajador_id": employee.id,
            "step_nursery_started_at": start, "step_nursery_finished_at": end,
            "total_hectreas": .01, "step_nursery_water_liters": 100,
            "product_ids": [Command.create({"step_nursery_product_id": product.id, "dosis_100_lts": .25, "step_nursery_actual_qty": .3})],
        }
        self.env["stock.quant"]._update_available_quantity(product, order.production_id.location_src_id, 1)
        app = self.env["step.agriculture.application"].create(values)
        app.action_nursery_execute_foliar()
        app.action_nursery_execute_foliar()
        self.assertEqual(app.state, "status2")
        self.assertEqual(len(app.step_nursery_material_move_ids), 1)
        self.assertAlmostEqual(app.step_nursery_material_move_ids.quantity, .3)
        self.assertEqual(app.step_nursery_material_move_ids.workorder_id, order)
        self.assertEqual(app.product_ids.step_nursery_ingredient_id, ingredient)
        self.assertEqual(app.step_nursery_reentry_until, end + timedelta(hours=4))
        self.assertEqual(app.step_nursery_withholding_until, end + timedelta(days=3))
        self.assertEqual(plan.production_id.step_nursery_withholding_until, app.step_nursery_withholding_until)
        self.assertEqual(bench.step_nursery_reentry_until, app.step_nursery_reentry_until)
        with self.assertRaises(ValidationError):
            app.product_ids.step_nursery_actual_qty = .5
        with self.assertRaises(ValidationError):
            app.state = "status1"
        book = self.env["step.nursery.field.book"].create({
            "company_id": self.company.id, "date_from": app.date, "date_to": app.date, "book": "foliar",
        })
        headers, rows = book._foliar_data()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][headers.index("Orden de trabajo")], order.step_nursery_reference)
        self.assertEqual(rows[0][headers.index("Cantidad producto total")], .3)
        book.action_export()
        with ZipFile(BytesIO(base64.b64decode(book.file_data))) as archive:
            self.assertIn(b"QA Aplicador", archive.read("xl/sharedStrings.xml"))
        # The pump capacity is a reference. Coverage follows measured water,
        # and the selected dose can be replaced by the operator's actual total.
        room = self.env["stock.location"].create({
            "name": "QA Insumos bomba", "company_id": self.company.id, "usage": "internal",
            "location_id": order.production_id.location_src_id.location_id.id,
        })
        self.env["stock.quant"]._update_available_quantity(product, room, 2)
        spray = self.env["step.agriculture.application"].create({
            **values, "name": "QA Bomba 500", "step_nursery_spray_capacity": 500,
            "step_nursery_water_liters": 200, "step_nursery_sprayed_trays": 2500,
            "product_ids": [Command.create({"step_nursery_product_id": product.id, "dosis_100_lts": .25,
                                            "step_nursery_use_dose": True, "step_nursery_source_id": room.id})],
        })
        self.assertAlmostEqual(spray.step_nursery_liters_per_thousand, 80)
        self.assertAlmostEqual(spray.product_ids.step_nursery_dose_qty, .5)
        self.assertAlmostEqual(spray.product_ids.step_nursery_per_thousand, .2)
        spray.write({"step_nursery_water_liters": 100, "step_nursery_sprayed_trays": 1760})
        self.assertAlmostEqual(spray.product_ids.step_nursery_dose_qty, .25)
        self.assertAlmostEqual(spray.step_nursery_liters_per_thousand, 100000 / 1760, places=3)
        spray.step_nursery_sprayed_trays = -1
        with self.assertRaises(ValidationError):
            spray.action_nursery_execute_foliar()
        spray.write({"step_nursery_water_liters": 200, "step_nursery_sprayed_trays": 2500})
        spray.action_nursery_execute_foliar()
        spray.action_nursery_execute_foliar()
        self.assertEqual(len(spray.step_nursery_material_move_ids), 1)
        self.assertEqual(spray.step_nursery_material_move_ids.move_line_ids.location_id, room)
        self.assertAlmostEqual(spray.step_nursery_material_move_ids.quantity, .5)
        self.assertAlmostEqual(spray.product_ids.step_nursery_actual_qty, .5)
        headers, rows = book._foliar_data()
        record = next(dict(zip(headers, row)) for row in rows if row[headers.index("Referencia")] == spray.name)
        self.assertEqual(record["Bandejas cubiertas"], 2500)
        self.assertEqual(record["Capacidad del equipo (L)"], 500)
        self.assertEqual(record["Cantidad producto total"], .5)
        self.assertEqual(record["Base de consumo"], "Dosis confirmada")

    def test_fertigation_uses_native_ots_locations_and_proportional_consumption(self):
        center = self.env["mrp.workcenter"].create({"name": "QA Fertirriego", "company_id": self.company.id})
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "Riego y fertilización", "workcenter_id": center.id, "bom_id": self.bom.id,
            "step_nursery_days": 2, "step_nursery_fertigation_stage": True,
        })
        self.cycle.operation_ids = operation
        sector = self.env["step.agriculture.irrigation.sector"].create({
            "name": "QA Sector de riego 1", "company_id": self.company.id,
            "step_nursery_greenhouse_id": self.location.id,
        })
        benches = self.env["stock.location"].create([{
            "name": name, "location_id": self.location.id, "company_id": self.company.id,
            "usage": "internal", "step_nursery_irrigation_sector_id": sector.id,
        } for name in ("QA Mesón 1", "QA Mesón 2")])
        orders = self.env["mrp.workorder"]
        for bench in benches:
            plan = self._plan(quantity=100)
            plan.write({"greenhouse_id": self.location.id, "bench_id": bench.id})
            plan.order_id.action_confirm()
            plan.action_create_production()
            plan.production_id.action_confirm()
            orders |= plan.production_id.workorder_ids
        kg = self.env.ref("uom.product_uom_kgm")
        fertilizer = self.env["product.product"].create({
            "name": "QA Fertilizante", "is_storable": True, "uom_id": kg.id, "uom_po_id": kg.id,
            "is_bpa": True, "dia_carencia": 3, "hrs_reingreso": 6, "standard_price": 10,
        })
        recipe = self.env["step.agriculture.irrigation.recipe"].create({
            "name": "QA Receta lechuga", "step_nursery_recipe": True, "step_nursery_company_id": self.company.id,
            "step_nursery_species_id": self.species.id,
            "line_ids": [Command.create({"step_nursery_product_id": fertilizer.id, "step_nursery_dose_1000": 2.5})],
        })
        equipment = self.env["maintenance.equipment"].create({
            "name": "QA Equipo de riego", "company_id": self.company.id, "step_nursery_irrigation_equipment": True,
            "step_nursery_hourly_cost": 100,
        })
        # A late shift on Sunday in Chile is still part of the prior local week.
        self.company.resource_calendar_id.tz = "America/Santiago"
        applied = datetime(2026, 1, 12, 1, 0)
        irrigation = self.env["step.agriculture.irrigation"].create({
            "name": "QA Riego conjunto", "company_id": self.company.id, "step_nursery_fertigation": True,
            "step_nursery_recipe_id": recipe.id, "slo_riego": False, "step_nursery_applied_at": applied,
            "step_nursery_equipment_id": equipment.id, "step_nursery_equipment_hours": 2,
            "water_ids": [Command.create({"step_nursery_bench_id": bench.id, "step_nursery_workorder_id": order.id,
                                           "litros_de_agua": liters}) for bench, order, liters in zip(benches, orders, (400, 600))],
            "product_ids": [Command.create({"step_nursery_product_id": fertilizer.id, "dosis_x_1000_lt": 2.5})],
        })
        self.assertTrue(all(order.step_nursery_fertigation_stage for order in orders))
        self.assertEqual(irrigation.step_nursery_liters, 1000)
        self.env["stock.quant"]._update_available_quantity(fertilizer, orders[0].production_id.location_src_id, 2.5)
        irrigation.action_nursery_execute_irrigation()
        irrigation.action_nursery_execute_irrigation()
        self.assertEqual(irrigation.state, "status2")
        self.assertEqual(irrigation.fecha_aplicacin, applied.date() - timedelta(days=1))
        self.assertEqual(irrigation.product_ids.cantidad_producto, 2.5)
        self.company.step_nursery_company = True
        self.env.user.write({"groups_id": [Command.link(self.env.ref("step_nursery_operations.group_nursery_operator").id)]})
        book = self.env["step.nursery.field.book"].new({
            "company_id": self.company.id, "date_from": irrigation.fecha_aplicacin,
            "date_to": irrigation.fecha_aplicacin, "book": "fertigation",
        })
        headers, rows = book._fertigation_data()
        self.assertEqual(len(rows), 2)
        self.assertEqual(sorted(row[headers.index("Cantidad real aplicada")] for row in rows), [1, 1.5])
        self.assertEqual(len(irrigation.step_nursery_material_move_ids), 2)
        self.assertEqual(sorted(irrigation.step_nursery_material_move_ids.mapped("quantity")), [1, 1.5])
        self.assertTrue(all(irrigation.step_nursery_material_move_ids.mapped("picked")))
        self.assertEqual(sum(orders.mapped("step_nursery_irrigation_liters")), 1000)
        self.assertEqual(sum(orders.mapped("step_nursery_machine_cost")), 200)
        self.assertEqual(irrigation.step_nursery_withholding_until, applied + timedelta(days=3))
        self.assertEqual(irrigation.step_nursery_reentry_until, applied + timedelta(hours=6))
        events = self.env["step.nursery.event"].search([("step_nursery_irrigation_water_id", "in", irrigation.water_ids.ids)])
        self.assertEqual(len(events), 4)
        self.assertEqual(sum(events.filtered(lambda event: event.kind == "fertilizing").mapped("quantity")), 2.5)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            irrigation.water_ids[0].litros_de_agua = 50
        plain = self.env["step.agriculture.irrigation"].create({
            "name": "QA Solo agua", "company_id": self.company.id, "step_nursery_fertigation": True,
            "slo_riego": True, "step_nursery_applied_at": applied,
            "water_ids": [Command.create({"step_nursery_bench_id": benches[0].id,
                                            "step_nursery_workorder_id": orders[0].id, "litros_de_agua": 100})],
        })
        plain.action_nursery_execute_irrigation()
        self.assertFalse(plain.step_nursery_material_move_ids)
        self.assertEqual(orders[0].step_nursery_irrigation_liters, 500)

        # Variable injection is a single measured quantity at the irrigation room.
        # The 200/600 L split consumes 0.5/1.5 kg without modifying the recipe.
        room = self.env["stock.location"].create({
            "name": "QA Sala de riego", "location_id": self.location.id,
            "usage": "internal", "company_id": self.company.id,
        })
        self.env["stock.quant"]._update_available_quantity(fertilizer, room, 4)
        measured = self.env["step.agriculture.irrigation"].create({
            "name": "QA Inyección variable", "company_id": self.company.id, "slo_riego": False,
            "step_nursery_fertigation": True, "step_nursery_applied_at": applied,
            "water_ids": [Command.create({
                "step_nursery_bench_id": bench.id, "step_nursery_workorder_id": order.id,
                "litros_de_agua": liters,
            }) for bench, order, liters in zip(benches, orders, (200, 600))],
            "product_ids": [Command.create({
                "step_nursery_product_id": fertilizer.id, "step_nursery_source_id": room.id,
                "step_nursery_by_quantity": True, "step_nursery_measured_qty": 2,
            })],
        })
        product = measured.product_ids
        self.assertFalse(measured.step_nursery_recipe_id)
        self.assertEqual(product.step_nursery_total, 2)
        self.assertEqual(product.step_nursery_effective_dose, 2.5)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            product.step_nursery_measured_qty = 0
        with self.assertRaises(UserError), self.cr.savepoint():
            product.step_nursery_measured_qty = 8
            measured.action_nursery_execute_irrigation()
        self.assertFalse(measured.step_nursery_material_move_ids)
        measured.action_nursery_execute_irrigation()
        measured.action_nursery_execute_irrigation()
        self.assertEqual(product.cantidad_producto, 2)
        self.assertEqual(product.dosis_x_1000_lt, 2.5)
        self.assertEqual(recipe.line_ids.step_nursery_dose_1000, 2.5)
        moves = measured.step_nursery_material_move_ids
        self.assertEqual(moves.move_line_ids.location_id, room)
        self.assertEqual(sorted(moves.mapped("quantity")), [0.5, 1.5])
        self.assertEqual(sum(moves.mapped("step_nursery_actual_material_cost")), 20)
        # The failing transactions above clear the cache of the unsaved wizard.
        book = self.env["step.nursery.field.book"].new({
            "company_id": self.company.id, "date_from": irrigation.fecha_aplicacin,
            "date_to": irrigation.fecha_aplicacin, "book": "fertigation",
        })
        headers, rows = book._fertigation_data()
        quantities = [row[headers.index("Cantidad real aplicada")] for row in rows
                      if row[headers.index("Referencia")] == measured.name]
        self.assertEqual(sorted(quantities), [0.5, 1.5])
        with self.assertRaises(ValidationError), self.cr.savepoint():
            product.step_nursery_measured_qty = 1

    def _stage_output_consumption(self, demand=400):
        kg = self.env.ref("uom.product_uom_kgm")
        category = self.env["product.category"].create({"name": "QA FIFO intermedio", "property_cost_method": "fifo"})
        self.plant.write({"tracking": "none", "categ_id": category.id})
        self.seed.tracking = "none"
        substrate, component = self.env["product.product"].create([
            {"name": "QA Mezcla", "is_storable": True, "tracking": "lot", "categ_id": category.id,
             "uom_id": kg.id, "uom_po_id": kg.id, "step_nursery_raw_output": True,
             "step_nursery_output_species_ids": [Command.link(self.species.id)]},
            {"name": "QA Base mezcla", "is_storable": True, "standard_price": 2,
             "uom_id": kg.id, "uom_po_id": kg.id},
        ])
        center = self.env["mrp.workcenter"].create({"name": "QA Mezclado", "company_id": self.company.id})
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "Mezcla", "workcenter_id": center.id, "bom_id": self.bom.id,
            "step_nursery_days": 1,
        })
        self.cycle.operation_ids = operation
        operation.step_nursery_output_product_id = substrate
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        parent = plan.production_id
        parent.action_confirm()
        order = parent.workorder_ids.filtered(lambda row: row.operation_id == operation)
        event = self.env["step.nursery.event"].create({
            "kind": "stage_output", "workorder_id": order.id, "quantity": 500,
            "step_nursery_output_shift": 1, "step_nursery_output_hours": 4,
        })
        self.env["mrp.bom"].create({
            "product_tmpl_id": substrate.product_tmpl_id.id, "company_id": self.company.id,
            "product_qty": 1, "product_uom_id": kg.id,
            "bom_line_ids": [Command.create({"product_id": component.id, "product_qty": 1})],
        })
        event.action_step_nursery_output_inventory()
        native = event.step_nursery_output_production_id
        self.env["stock.quant"]._update_available_quantity(component, native.location_src_id, 500)
        native.action_confirm()
        native.action_assign()
        native.qty_producing = 500
        native.lot_producing_id = self.env["stock.lot"].create({
            "name": "QA Mezcla obtenida", "product_id": substrate.id, "company_id": self.company.id,
        })
        native.move_raw_ids.picked = True
        native.button_mark_done()
        self.assertEqual(native.state, "done")
        pending = self.env["stock.move"].create({
            "name": parent.name, "product_id": substrate.id, "product_uom": kg.id,
            "product_uom_qty": demand, "raw_material_production_id": parent.id,
            "company_id": self.company.id, "operation_id": operation.id, "workorder_id": order.id,
            "location_id": parent.location_src_id.id, "location_dest_id": parent.production_location_id.id,
        })
        pending._action_confirm(merge=False)
        return event, parent, pending

    def _finish_stage_output_parent(self, parent):
        self.env["stock.quant"]._update_available_quantity(self.seed, parent.location_src_id, parent.product_qty)
        parent.action_assign()
        parent.qty_producing = parent.product_qty
        parent.move_raw_ids.filtered(lambda move: move.state not in ("done", "cancel")).picked = True
        parent.with_context(skip_consumption=True).button_mark_done()
        self.assertEqual(parent.state, "done")

    def test_stage_output_partial_immediate_consumption_preserves_stock_and_final_cost(self):
        event, parent, pending = self._stage_output_consumption()
        action = event.action_step_nursery_output_consume()
        wizard = self.env[action["res_model"]].with_context(**action["context"]).create({"quantity": 400})
        self.assertEqual(wizard.component_id, pending)
        wizard.action_consume()
        movement = wizard.consumption_move_id
        self.assertEqual((movement.state, movement.quantity, movement.workorder_id), ("done", 400, event.workorder_id))
        self.assertEqual(event.step_nursery_output_consumed_qty, 400)
        self.assertEqual(movement.move_line_ids.lot_id, event.step_nursery_output_production_id.lot_producing_id)
        self.assertEqual(self.env["stock.quant"]._get_available_quantity(event.material_id, parent.location_src_id), 100)
        self.assertEqual(sum(movement.stock_valuation_layer_ids.mapped("value")), -800)
        wizard.action_consume()
        self.assertEqual(len(event.step_nursery_output_consumption_ids), 1)
        self._finish_stage_output_parent(parent)
        self.assertEqual(sum(parent.move_finished_ids.stock_valuation_layer_ids.mapped("value")), 800)
        self.assertEqual(sum(parent.move_raw_ids.filtered(lambda m: m.product_id == event.material_id).mapped("quantity")), 400)
        self.assertTrue(movement.move_line_ids.produce_line_ids)
        self.assertEqual(self.env["stock.quant"]._get_available_quantity(event.material_id, parent.location_src_id), 100)

    def test_stage_output_full_immediate_consumption_leaves_no_stock(self):
        event, parent, pending = self._stage_output_consumption(demand=500)
        wizard = self.env["step.nursery.output.consume"].create({"event_id": event.id, "quantity": 500,
                                                                "component_id": pending.id})
        wizard.action_consume()
        self.assertEqual(event.step_nursery_output_consumed_qty, 500)
        self.assertEqual(self.env["stock.quant"]._get_available_quantity(event.material_id, parent.location_src_id), 0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["step.nursery.output.consume"].create({"event_id": event.id, "quantity": 1}).action_consume()
        self._finish_stage_output_parent(parent)
        self.assertEqual(sum(parent.move_finished_ids.stock_valuation_layer_ids.mapped("value")), 1000)

    def test_stage_output_immediate_consumption_rejects_invalid_or_unavailable_quantities(self):
        event, parent, pending = self._stage_output_consumption()
        # Odoo's numeric field rejects NaN before model validation or SQL insert.
        for quantity, error in ((-1, ValidationError), (float("nan"), ValueError), (501, ValidationError)):
            with self.assertRaises(error), self.cr.savepoint():
                self.env["step.nursery.output.consume"].create({"event_id": event.id, "quantity": quantity}).action_consume()
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["step.nursery.output.consume"].create({"event_id": event.id, "quantity": 500,
                                                          "component_id": pending.id}).action_consume()
        self.env["stock.quant"]._update_available_quantity(event.material_id, parent.location_src_id, -500,
            lot_id=event.step_nursery_output_production_id.lot_producing_id)
        with self.assertRaises(UserError), self.cr.savepoint():
            self.env["step.nursery.output.consume"].create({"event_id": event.id, "quantity": 400,
                                                          "component_id": pending.id}).action_consume()
        self.assertEqual(pending.product_uom_qty, 400)
        self.assertFalse(event.step_nursery_output_consumption_ids)

    def test_panel_uses_weekly_greenhouse_capacity_component_loss_and_sale_returns(self):
        self.company.step_nursery_company = True
        panel = self.env["step.nursery.operational.panel"].create({})
        capacity = panel._weekly_capacity()
        center = self.env["mrp.workcenter"].create({"name": "QA Sustrato", "company_id": self.company.id})
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "Preparación de sustrato", "workcenter_id": center.id, "bom_id": self.bom.id,
        })
        plan = self._plan(1024)
        plan.greenhouse_id = self.location
        self.assertEqual(panel._weekly_capacity(), capacity + 70)
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        start = datetime(2027, 1, 1, 9)
        stop = start + timedelta(days=1)
        move = mo.move_raw_ids.filtered(lambda stock: stock.product_id == self.seed)
        move.write({"product_uom_qty": 8, "quantity": 10, "operation_id": operation.id})
        move.write({"state": "done", "date": start})
        self.assertEqual(move.step_nursery_component_consumed, 10)
        self.assertEqual(move.step_nursery_component_loss, 2)
        self.assertEqual(panel._component_losses(mo, start, stop)["substrate"][self.seed], [2, 10])
        self.assertEqual(panel._material_consumption(mo, start, stop)[self.seed], [10, 8])
        self.assertEqual(panel._material_consumption(mo, stop, stop + timedelta(days=1)), {})
        rows = panel._material_rows(mo, start, stop)
        self.assertEqual(rows[0]["label"], self.seed.display_name)
        self.assertIn("10", rows[0]["value"])
        self.assertIn("8", rows[0]["standard"])

        stock = self.warehouse.lot_stock_id
        customer = self.env.ref("stock.stock_location_customers")
        values = {"name": "QA Rechazo", "product_id": self.plant.id, "product_uom": self.unit.id,
                  "company_id": self.company.id, "sale_line_id": plan.sale_line_id.id}
        outgoing = self.env["stock.move"].create(dict(values, location_id=stock.id,
                                                       location_dest_id=customer.id, product_uom_qty=1024, quantity=1024))
        outgoing.write({"state": "done", "date": start})
        returned = self.env["stock.move"].create(dict(
            values, location_id=customer.id, location_dest_id=stock.id, product_uom_qty=256, quantity=256,
            origin_returned_move_id=outgoing.id,
        ))
        returned.write({"state": "done", "date": start})
        self.assertEqual(panel._return_rates(plan, start, stop)[self.customer], 0.25)

    def test_cycle_stages_schedule_backward_from_the_delivery_day(self):
        workcenter = self.env["mrp.workcenter"].create({"name": "QA Etapas vivero", "company_id": self.company.id})
        prepare, grow = self.env["mrp.routing.workcenter"].create([
            {"name": "Preparar", "workcenter_id": workcenter.id, "bom_id": self.bom.id,
             "sequence": 10, "step_nursery_days": 2},
            {"name": "Desarrollar", "workcenter_id": workcenter.id, "bom_id": self.bom.id,
             "sequence": 20, "step_nursery_days": 3},
        ])
        self.cycle.operation_ids = prepare | grow
        plan = self._plan()
        self.assertEqual(plan.stage_ids.operation_id, prepare | grow)
        first, last = plan.stage_ids
        self.assertEqual((first.days, last.days), (2, 3))
        self.assertEqual(last.end_date, self.delivery.date())
        self.assertEqual(first.end_date + timedelta(days=1), last.start_date)
        self.assertEqual(first.start_date, self.delivery.date() - timedelta(days=4))
        self.assertEqual(plan.sowing_at.date(), first.start_date)
        plan.promised_at = self.delivery + timedelta(days=1)
        self.assertEqual(plan.stage_ids[-1].end_date, self.delivery.date() + timedelta(days=1))
        cycle_arch = etree.fromstring(self.cycle.get_view(view_type="form")["arch"])
        operation_field, = cycle_arch.xpath("//field[@name='operation_ids']")
        form_view = safe_eval(operation_field.get("context"))["form_view_ref"]
        minutes = grow.time_cycle_manual
        with Form(grow, view=form_view) as stage_form:
            stage_form.step_nursery_days = 5
        self.assertEqual(grow.time_cycle_manual, minutes)
        self.assertEqual(plan.stage_ids[-1].days, 3)
        plan.action_schedule_stages()
        self.assertEqual(plan.stage_ids[-1].days, 5)
        self.assertEqual(len(plan.stage_ids), 2)
        plan.sale_line_id.order_id.action_confirm()
        plan.action_create_production()
        with self.assertRaises(UserError):
            plan.action_schedule_stages()

    def test_native_receipt_creates_seed_custody_and_inventory_trace(self):
        self.seed.categ_id = self.env.ref("step_nursery_operations.product_category_consigned_seed")
        destination = self.warehouse.lot_stock_id
        supplier = self.env.ref("stock.stock_location_suppliers")
        lot = self.env["stock.lot"].create({
            "name": "QA-SEM-OWNER", "product_id": self.seed.id, "company_id": self.company.id,
        })
        receipt = self.env["stock.picking"].create({
            "partner_id": self.customer.id, "owner_id": self.customer.id,
            "picking_type_id": self.warehouse.in_type_id.id,
            "location_id": supplier.id, "location_dest_id": destination.id,
            "move_ids": [Command.create({
                "name": self.seed.name, "product_id": self.seed.id, "product_uom_qty": 12,
                "product_uom": self.unit.id,
            })],
        })
        receipt.action_confirm()
        receipt.move_line_ids.unlink()
        line = self.env["stock.move.line"].create({
            "move_id": receipt.move_ids.id, "picking_id": receipt.id, "product_id": self.seed.id,
            "product_uom_id": self.unit.id, "quantity": 12, "lot_id": lot.id,
            "owner_id": self.customer.id, "location_id": supplier.id, "location_dest_id": destination.id,
            "company_id": self.company.id, "picked": True,
        })
        receipt.button_validate()
        custody = self.env["step.nursery.custody"].search([("receipt_line_id", "=", line.id)])
        self.assertEqual((custody.received, custody.available), (12, 12))
        self.assertFalse(receipt.move_ids.stock_valuation_layer_ids)
        receipt.move_ids._register_seed_receipts()
        self.assertEqual(self.env["step.nursery.custody"].search([("receipt_line_id", "=", line.id)]), custody)
        history = custody.action_view_stock_moves()
        self.assertEqual(self.env["stock.move.line"].search(history["domain"]), line)

    def test_outgoing_shipment_confirms_explicit_tray_loan_once(self):
        warehouse = self.warehouse
        self.tray.step_nursery_returnable_tray = True
        custody = self.env["stock.location"].create({
            "name": "QA Custodia cliente", "location_id": warehouse.view_location_id.id,
            "company_id": self.company.id, "usage": "internal",
            "step_nursery_tray_customer_id": self.customer.id,
        })
        self.env["stock.quant"]._update_available_quantity(self.tray, warehouse.lot_stock_id, 11)
        self.env["stock.quant"]._update_available_quantity(self.seed, warehouse.lot_stock_id, 1, lot_id=
            self.env["stock.lot"].create({"name": "QA Lote despacho", "product_id": self.seed.id,
                                          "company_id": self.company.id}))
        shipping = self.env["stock.picking"].create({
            "partner_id": self.customer.id, "picking_type_id": warehouse.out_type_id.id,
            "location_id": warehouse.lot_stock_id.id, "location_dest_id": self.customer.property_stock_customer.id,
            "move_ids": [Command.create({
                "name": self.seed.name, "product_id": self.seed.id, "product_uom_qty": 1, "product_uom": self.unit.id,
            })],
        })
        loan = self.env["step.nursery.tray.loan"].create({
            "partner_id": self.customer.id, "product_id": self.tray.id, "quantity": 10,
            "due_date": self.delivery.date(), "transfer_type_id": warehouse.int_type_id.id,
            "origin_id": warehouse.lot_stock_id.id, "custody_id": custody.id, "shipment_id": shipping.id,
        })
        shipping.action_confirm()
        shipping.action_assign()
        shipping.move_ids.picked = True
        shipping.button_validate()
        self.assertEqual(shipping.state, "done")
        transfer = loan.dispatch_id
        self.assertEqual(transfer.state, "done")
        self.assertEqual(loan.quantity_pending, 10)
        loan._validate_shipment_loan()
        self.assertEqual(loan.dispatch_id, transfer)
        self.assertEqual(self.env["stock.quant"]._get_available_quantity(self.tray, custody), 10)
        action = loan.action_open_tray_inventory()
        self.assertEqual(action["res_model"], "stock.quant")
        self.assertTrue(action["context"]["inventory_mode"])

    def test_forecast_budget_reports_use_planned_dates_and_source_totals(self):
        self.company.step_nursery_company = True
        self.env.user.write({'groups_id': [Command.link(self.env.ref('step_nursery_operations.group_nursery_operator').id),
                                           Command.link(self.env.ref('account.group_account_user').id)]})
        center = self.env['mrp.workcenter'].create({'name': 'QA Presupuesto', 'company_id': self.company.id})
        operation = self.env['mrp.routing.workcenter'].create({
            'name': 'QA Desarrollo', 'workcenter_id': center.id, 'bom_id': self.bom.id,
            'step_nursery_days': 40, 'step_nursery_standard_tray_cost': 50,
        })
        self.cycle.operation_ids = operation
        self.bom.bom_line_ids = [Command.create({'product_id': self.tray.id, 'product_qty': 1})]
        self.seed.standard_price = 2
        self.tray.standard_price = 3
        plan = self._plan(delivery=datetime(2027, 2, 3, 13))
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        mo.date_start = datetime(2027, 1, 10, 12)
        seed_move = mo.move_raw_ids.filtered(lambda move: move.product_id == self.seed)
        seed_move.operation_id = operation
        forecast = self.env['step.nursery.forecast'].create({'sale_id': plan.order_id.id})
        forecast.action_validate()
        forecast.action_value()
        wizard = self.env['step.nursery.budget.report'].create({'kind': 'budget', 'season_id': self.season.id})
        action = wizard.action_open()
        self.assertEqual(action['views'][0][1], 'pivot')
        lines = self.env[action['res_model']]
        domain = action['domain'] + [('forecast_id', '=', forecast.id)]
        budget = lines.search(domain)
        stage = budget.filtered(lambda row: row.concept == operation.name)
        stage_date = plan.stage_ids.start_date
        self.assertEqual(stage.planned_date, stage_date)
        self.assertEqual(stage.amount, mo.workorder_ids.step_nursery_standard_stage_total)
        self.assertEqual(sum(budget.mapped('amount')), forecast.result_ids.filtered(lambda row: row.sequence == 40).standard_amount)
        self.assertTrue(all(row.species_id == self.species and row.season_id == self.season for row in budget))
        grouped = lines.read_group(domain, ['amount:sum'], ['planned_date:month'], lazy=False)
        self.assertEqual(sum(row['amount'] for row in grouped), sum(budget.mapped('amount')))
        wizard.action_open()
        self.assertEqual(len(lines.search(domain)), len(budget))

        report = self.env['step.nursery.budget.report'].create({'kind': 'materials', 'season_id': self.season.id})
        materials = lines.search(report.action_open()['domain'] + [('forecast_id', '=', forecast.id)])
        self.assertEqual(materials.filtered(lambda row: row.material_id == self.seed).planned_date, stage_date)
        self.assertEqual(materials.filtered(lambda row: row.material_id == self.tray).planned_date,
                         fields.Date.context_today(report, mo.date_start))
        for source in forecast.material_ids:
            matching = materials.filtered(lambda row: row.material_id == source.product_id)
            self.assertEqual(sum(matching.mapped('quantity')), source.standard_qty)
            self.assertEqual(sum(matching.mapped('amount')), source.consumption_amount)
            self.assertEqual(matching.uom_id, source.uom_id)
        with self.assertRaises(AccessError):
            lines.create({'report_id': report.id})

    def test_nursery_location_sheet_creates_native_sectors(self):
        self.company.step_nursery_company = True
        parent = self.location
        parent.step_nursery_area_m2 = 20
        parent.write({"child_ids": [
            Command.create({"name": "QA Sector A", "barcode": "QA-SEC-A", "usage": "internal", "company_id": self.company.id,
                            "step_nursery_area_m2": 10, "step_nursery_tray_capacity": 6}),
            Command.create({"name": "QA Sector B", "barcode": "QA-SEC-B", "usage": "internal", "company_id": self.company.id,
                            "step_nursery_area_m2": 10, "step_nursery_tray_capacity": 4}),
        ]})
        children = parent.child_ids.sorted("step_nursery_sector_number")
        self.assertEqual(children.mapped("step_nursery_sector_number"), [1, 2])
        self.assertEqual(sum(children.mapped("step_nursery_tray_capacity")), parent.step_nursery_tray_capacity)
        self.assertEqual(sum(children.mapped("step_nursery_area_m2")), parent.step_nursery_area_m2)
        plan = self._plan()
        plan.write({"greenhouse_id": parent.id, "bench_id": children[0].id})
        self.assertEqual(plan.bench_id.location_id, parent)
        self.assertEqual(plan.available_bench_ids, children)
        manager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Ubicaciones de vivero", "login": "nursery-sectors-qa", "company_id": self.company.id,
            "company_ids": [Command.set(self.company.ids)], "groups_id": [Command.set([
                self.env.ref("step_nursery_operations.group_nursery_manager").id,
                self.env.ref("stock.group_stock_manager").id,
            ])],
        })
        arch = etree.fromstring(self.env["stock.location"].with_user(manager).get_view(view_type="form")["arch"])
        self.assertTrue(arch.xpath("//page[@name='nursery_sectors']//field[@name='child_ids']"))
        action = self.env.ref("step_nursery_operations.action_nursery_growing_locations")
        listed = self.env["stock.location"].search(safe_eval(action.domain))
        self.assertIn(parent, listed)
        self.assertFalse(children & listed)
        form = self.env.ref("step_nursery_operations.view_nursery_growing_location_form")
        master_arch = etree.fromstring(self.env["stock.location"].with_user(manager).get_view(
            view_id=form.id, view_type="form")["arch"])
        self.assertTrue(master_arch.xpath("//page[@name='nursery_sectors']//field[@name='child_ids']"))
        self.assertTrue(master_arch.xpath("//field[@name='location_id'][contains(@domain, 'step_nursery_tray_capacity')]"))
        plan_arch = etree.fromstring(plan.with_user(manager).get_view(view_type="form")["arch"])
        bench_fields = plan_arch.xpath("//field[@name='bench_id']")
        self.assertEqual(len(bench_fields), 2)
        self.assertTrue(all("available_bench_ids" in node.get("domain", "") and
                            safe_eval(node.get("options", "{}")).get("no_create") for node in bench_fields))

    def test_plan_bench_and_sector_traceability(self):
        Location = self.env["stock.location"]
        greenhouse = self.location.copy({"name": "QA Invernadero"})
        other_greenhouse = self.location.copy({"name": "QA Otro invernadero"})
        bench, foreign_bench = Location.create([
            {"name": "Sector 1", "location_id": greenhouse.id, "usage": "internal", "company_id": self.company.id,
             "step_nursery_tray_capacity": 5},
            {"name": "Sector 2", "location_id": other_greenhouse.id, "usage": "internal", "company_id": self.company.id},
        ])
        plan = self._plan()
        plan.write({"greenhouse_id": greenhouse.id, "bench_id": bench.id})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            plan.bench_id = foreign_bench
        plan.order_id.action_confirm()
        plan.action_create_production()
        slot = self.env["step.nursery.slot"].create({
            "plan_id": plan.id, "location_id": greenhouse.id, "trays": 5,
            "start_date": self.delivery.date(), "end_date": self.delivery.date() + timedelta(days=2),
        })
        self.assertEqual(slot.bench_id, bench)
        self.assertEqual(slot.available_bench_ids, bench)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            slot.bench_id = foreign_bench
        event = self.env["step.nursery.event"].create({
            "production_id": plan.production_id.id, "kind": "fertilizing", "bench_id": bench.id,
            "material_id": self.seed.id, "quantity": 1, "uom_id": self.unit.id,
        })
        self.assertEqual(event.bench_id, bench)
        self.assertIn(bench, event.available_bench_ids)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            event.bench_id = foreign_bench
        self.assertEqual(slot.location_id, greenhouse)

    def test_occupancy_uses_native_sheet_location_without_changing_nave_totals(self):
        self.company.step_nursery_company = True
        self.location.step_nursery_capacity_stage = "grow"
        self.cycle.write({"chamber_days": 3, "growing_days": 30})
        self.location.write({"child_ids": [
            Command.create({"name": "QA Ubicación de informe", "usage": "internal", "company_id": self.company.id,
                            "step_nursery_tray_capacity": 4}),
            Command.create({"name": "QA Otra ubicación de informe", "usage": "internal", "company_id": self.company.id,
                            "step_nursery_tray_capacity": 6}),
        ]})
        first, second = self.location.child_ids
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        plan.write({"greenhouse_id": self.location.id, "bench_id": first.id})
        slots = self.env["step.nursery.slot"].create([
            {"plan_id": plan.id, "location_id": self.location.id, "bench_id": first.id, "trays": 4,
             "start_date": "2027-01-02", "end_date": "2027-01-03"},
            {"plan_id": plan.id, "location_id": self.location.id, "bench_id": second.id, "trays": 6,
             "start_date": "2027-01-02", "end_date": "2027-01-03"},
        ])
        wizard = self.env["step.nursery.occupancy"].create({
            "location_id": self.location.id, "period": "month", "season_id": self.season.id,
            "date_from": "2027-01-01", "date_to": "2027-01-31",
        })
        self.assertEqual(wizard.available_bench_ids, first | second)
        action = wizard.with_context(nursery_comparative=True).action_open()
        report = self.env[action["res_model"]]
        summary = report.search([("wizard_id", "=", wizard.id), ("line_kind", "=", "summary")])
        self.assertEqual(summary.planned_tray_qty, 10)
        details = report.search(action["domain"] + [("line_kind", "=", "detail")])
        self.assertEqual(details.filtered(lambda line: line.bench_id == first).planned_tray_qty, 4)
        self.assertEqual(details.filtered(lambda line: line.bench_id == second).planned_tray_qty, 6)
        parent_capacity = summary.capacity_qty
        wizard.bench_id = first
        action = wizard.action_open()
        summary = report.search(action["domain"])
        self.assertEqual(summary.bench_id, first)
        self.assertEqual(summary.planned_tray_qty, 4)
        self.assertAlmostEqual(summary.capacity_qty, parent_capacity * 4 / 10)
        self.assertEqual(slots.mapped("bench_id"), first | second)

    def test_occupancy_planned_trays_from_manufacturing_slots(self):
        self.company.step_nursery_company = True
        self.location.step_nursery_capacity_stage = "grow"
        self.cycle.write({"chamber_days": 3, "growing_days": 30})
        plan, other, unlinked = [self._plan() for _ in range(3)]
        old_season = self.env["step.temporada"].create({"name": "QA Temporada anterior"})
        old_cycle = self.env["step.nursery.cycle"].create({
            "name": "QA Ciclo anterior", "species_id": self.species.id, "season_id": old_season.id,
            "cycle_days": 35, "extra_pct": 10, "tray_id": self.tray.id, "cells_per_tray": 128,
            "chamber_days": 5, "growing_days": 20,
        })
        other.cycle_id = old_cycle
        other.order_id.partner_id = self.env['res.partner'].create({'name': 'QA Cliente de otra siembra'})
        (plan.order_id | other.order_id | unlinked.order_id).action_confirm()
        plan.action_create_production()
        other.action_create_production()
        self.env['step.nursery.slot'].create([
            {'plan_id': plan.id, 'location_id': self.location.id, 'trays': 5,
             'start_date': '2026-12-30', 'end_date': '2027-01-02'},
            {'plan_id': other.id, 'location_id': self.location.id, 'trays': 3,
             'start_date': '2027-01-02', 'end_date': '2027-01-04'},
            {'plan_id': unlinked.id, 'location_id': self.location.id, 'trays': 7,
             'start_date': '2027-01-03', 'end_date': '2027-01-05'},
        ])
        wizard = self.env['step.nursery.occupancy'].create({
            'location_id': self.location.id, 'period': 'month', 'season_id': self.season.id,
            'date_from': '2026-12-01', 'date_to': '2027-01-31',
        })
        action = wizard.with_context(nursery_comparative=True).action_open()
        lines = self.env[action['res_model']]
        measures = ['tray_qty:sum', 'planned_tray_qty:sum', 'capacity_qty:sum']
        total, = lines.read_group(action['domain'], measures, [], lazy=False)
        self.assertEqual((total['tray_qty'], total['planned_tray_qty'], total['capacity_qty']), (0, 8, 20))
        summary = wizard.action_open()
        self.assertEqual(lines.search(summary['domain'], order='period_date').mapped('planned_tray_qty'), [2.5, 5.5])
        wizard.write({'period': 'week', 'date_from': '2026-12-28', 'date_to': '2027-01-10'})
        weekly = wizard.action_open()
        self.assertEqual(lines.search(weekly['domain'], order='period_date').mapped('planned_tray_qty'), [7, 1])
        wizard.partner_id = self.customer
        filtered = wizard.action_open()
        self.assertEqual(lines.search(filtered['domain'], order='period_date').mapped('planned_tray_qty'), [5, 0])
        wizard.partner_id = False
        wizard.species_id = self.species
        self.assertEqual(sum(lines.search(wizard.action_open()['domain']).mapped('planned_tray_qty')), 8)
        other.production_id.action_cancel()
        self.assertEqual(sum(lines.search(wizard.action_open()['domain']).mapped('planned_tray_qty')), 5)

    def test_comparative_occupancy_public_read_group(self):
        self.company.step_nursery_company = True
        self.location.step_nursery_capacity_stage = "germination"
        self.cycle.write({"chamber_days": 3, "growing_days": 30})
        wizard = self.env['step.nursery.occupancy'].create({
            'location_id': self.location.id, 'period': 'month', 'season_id': self.season.id,
            'date_from': self.delivery.date(), 'date_to': self.delivery.date(),
        })
        action = wizard.with_context(nursery_comparative=True).action_open()
        lines = self.env[action['res_model']]
        measures = ['tray_qty:sum', 'capacity_qty:sum']
        total, = lines.read_group(action['domain'], measures, [], lazy=False)
        self.assertEqual((total['tray_qty'], total['capacity_qty']), (0, 100))
        grouped, = lines.read_group(action['domain'], measures, ['location_id', 'period_date:day'], lazy=False)
        self.assertEqual(grouped['location_id'][0], self.location.id)
        self.assertEqual((grouped['tray_qty'], grouped['capacity_qty']), (0, 100))

    def test_occupancy_capacity_equivalent_and_custom_mix(self):
        self.company.step_nursery_company = True
        self.location.write({"step_nursery_capacity_stage": "germination", "step_nursery_tray_capacity": 20000})
        greenhouse = self.location.copy({"name": "QA Invernadero", "step_nursery_capacity_stage": "grow",
                                        "step_nursery_tray_capacity": 250000})
        self.cycle.write({"chamber_days": 3, "growing_days": 25})
        species = self.env["step.especie"].create({
            "name": "QA Brócoli", "type_especie": "frutal", "group_especie": "baya",
        })
        second_tray = self.env["product.product"].create({
            "name": "QA Bandeja 200", "is_storable": True, "uom_id": self.unit.id,
        })
        self.env["step.nursery.cycle"].create([
            {"name": "QA Ciclo alternativo", "species_id": species.id, "season_id": self.season.id,
             "cycle_days": 30, "extra_pct": 10, "tray_id": self.tray.id, "cells_per_tray": 128,
             "chamber_days": 4, "growing_days": 26},
            {"name": "QA Ciclo bandeja 200", "species_id": self.species.id, "season_id": self.season.id,
             "cycle_days": 31, "extra_pct": 10, "tray_id": second_tray.id, "cells_per_tray": 200,
             "chamber_days": 3, "growing_days": 28},
        ])
        wizard = self.env["step.nursery.occupancy"].create({
            "season_id": self.season.id, "period": "month",
            "date_from": self.delivery.date(), "date_to": self.delivery.date(),
        })
        action = wizard.with_context(nursery_comparative=True).action_open()
        lines = self.env[action["res_model"]]
        for location, expected in (
            (self.location, 20000 * 30 * (1 / 3 + 1 / 4) / 2),
            (greenhouse, 250000 * 30 * (1 / 25 + 1 / 26 + 1 / 28) / 3),
        ):
            result, = lines.read_group(action["domain"] + [("location_id", "=", location.id)],
                                       ["capacity_qty:sum"], [], lazy=False)
            self.assertAlmostEqual(result["capacity_qty"], expected, places=5)
        wizard.mix_mode = "custom"
        wizard._onchange_mix()
        for line in wizard.mix_line_ids:
            line.percentage = 100 if line.species_id == self.species and (
                line.stage == "germination" or line.tray_id == self.tray) else 0
        action = wizard.with_context(nursery_comparative=True).action_open()
        for location, expected in ((self.location, 200000), (greenhouse, 300000)):
            result, = lines.read_group(action["domain"] + [("location_id", "=", location.id)],
                                       ["capacity_qty:sum"], [], lazy=False)
            self.assertAlmostEqual(result["capacity_qty"], expected, places=5)
        wizard.mix_line_ids[0].percentage = 50
        with self.assertRaises(UserError):
            wizard.action_open()

    def test_capacity_uses_daily_peak_and_inclusive_end(self):
        plans = self._plan() | self._plan(750) | self._plan(500)
        slots = self.env["step.nursery.slot"]
        for plan, start, end, trays in zip(plans, [0, 4, 7], [9, 6, 8], [5, 4, 7]):
            slots |= slots.create({
                "plan_id": plan.id, "location_id": self.location.id, "trays": trays,
                "start_date": self.delivery.date() + timedelta(days=start),
                "end_date": self.delivery.date() + timedelta(days=end),
            })
        self.assertEqual(slots.mapped("peak_trays"), [12, 9, 12])
        self.assertEqual(slots.mapped("over_capacity"), [True, False, True])

    def test_reuses_procurement_with_stock_link_and_no_sale_line(self):
        plan = self._plan()
        line = plan.sale_line_id
        line.order_id.action_confirm()
        outgoing = line.move_ids
        production = self.env["mrp.production"].create({
            "product_id": self.plant.id, "bom_id": self.bom.id, "product_uom_id": self.unit.id,
            "product_qty": plan.sowing_units, "picking_type_id": self.warehouse.manu_type_id.id,
            "move_dest_ids": [Command.link(outgoing.id)],
        })
        self.assertFalse(production.sale_line_id)
        self.assertEqual(plan.action_create_production()["res_id"], production.id)
        self.assertEqual(production.sale_line_id, line)
        self.assertEqual(outgoing.move_orig_ids.production_id, production)

    def test_seed_sample_and_production_log(self):
        plan = self._plan()
        plan.sale_line_id.order_id.action_confirm()
        plan.action_create_production()
        seed_lot = self.env["stock.lot"].create({
            "name": "QA-SEM-01", "product_id": self.seed.id, "company_id": self.company.id,
            "step_nursery_seed": True, "step_nursery_sample": 50,
            "step_nursery_germinated": 41, "step_nursery_weight_g": 12.5,
        })
        self.assertEqual(seed_lot.step_nursery_germination_pct, 82)
        self.assertEqual(seed_lot.step_nursery_seeds_per_g, 4)
        event = self.env["step.nursery.event"].create({
            "production_id": plan.production_id.id, "kind": "germination",
            "sample_count": 40, "germinated_count": 33,
        })
        self.assertEqual(event.germination_pct, 82.5)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            event.germinated_count = 41

    def test_views_and_company_boundary(self):
        plan = self._plan()
        company = self.env["res.company"].create({"name": "QA Vivero separado"})
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Operador", "login": "nursery-isolation-qa",
            "company_id": company.id, "company_ids": [Command.set(company.ids)],
            "groups_id": [Command.set(self.env.ref("step_nursery_operations.group_nursery_operator").ids)],
        })
        foreign = plan.with_user(user).with_company(company)
        self.assertFalse(foreign.search([("id", "=", plan.id)]))
        with self.assertRaises(AccessError):
            foreign.action_create_production()
        for model in ("step.nursery.plan", "step.nursery.cycle", "stock.lot", "mrp.production"):
            self.assertTrue(self.env[model].get_view(view_type="form")["arch"])
        self.assertTrue(self.env.ref("step_nursery_operations.menu_nursery_plan").action)

    def test_manufacturing_menu_includes_orders_without_a_sale(self):
        menu = self.env.ref("step_nursery_operations.menu_nursery_manufacturing")
        action = menu.action
        orders = self.env["mrp.production"]
        order = orders.with_context(**safe_eval(action.context)).create({
            "product_id": self.plant.id, "bom_id": self.bom.id, "product_uom_id": self.unit.id,
            "product_qty": 1, "picking_type_id": self.warehouse.manu_type_id.id,
        })
        self.assertFalse(order.sale_line_id)
        self.assertTrue(order.step_nursery_order)
        self.assertFalse(order.step_nursery_output_move_ids)
        self.assertEqual(order.step_nursery_produced_qty, 0)
        plan = self._plan()
        plan.sale_line_id.order_id.action_confirm()
        plan.action_create_production()
        self.assertIn(order, orders.search(safe_eval(action.domain)))
        self.assertIn(plan.production_id, orders.search(safe_eval(action.domain)))
        group = self.env.ref("step_nursery_operations.group_nursery_operator")
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Órdenes de vivero", "login": "nursery-manufacturing-qa",
            "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            "groups_id": [Command.set(group.ids)],
        })
        arch = etree.fromstring(orders.with_user(user).get_view(view_type="form")["arch"])
        first = arch.xpath("//sheet/notebook/page[1]")[0]
        self.assertEqual(first.get("name"), "step_nursery")
        self.assertTrue(arch.xpath("//page[@name='step_nursery_output']"))

    def test_workorders_keep_their_native_identity_and_duration(self):
        calendar = self.company.resource_calendar_id
        center = self.env["mrp.workcenter"].create({
            "name": "QA Operación", "company_id": self.company.id, "resource_calendar_id": calendar.id,
        })
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "Siembra", "workcenter_id": center.id, "bom_id": self.bom.id,
        })
        native = self.env["mrp.production"].create({
            "product_id": self.plant.id, "bom_id": self.bom.id, "product_uom_id": self.unit.id,
            "product_qty": 1, "picking_type_id": self.warehouse.manu_type_id.id,
        })
        order = native.workorder_ids
        self.assertEqual(order.operation_id, operation)
        order.duration_expected = 2160
        self.assertFalse(order.step_nursery_reference)
        native.step_nursery_order = True
        original_reference = order.step_nursery_reference
        self.assertEqual(original_reference, f"{native.name}-{order.id:04d}")
        self.assertEqual(order.step_nursery_expected_hours, 36)
        self.assertAlmostEqual(order.step_nursery_expected_days, 36 / calendar.hours_per_day, places=4)
        self.assertEqual(order.duration_expected, 2160)
        self.assertAlmostEqual(order.step_nursery_actual_days, order.duration / 60 / calendar.hours_per_day, places=4)
        order.write({"step_nursery_shift_count": 2, "step_nursery_shift_hours": 7.5})
        self.assertEqual(order.step_nursery_expected_hours, 15)
        self.assertAlmostEqual(order.step_nursery_expected_days, 15 / calendar.hours_per_day, places=4)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            order.step_nursery_shift_hours = -1
        order.name = "Siembra en bandejas"
        self.assertEqual(order.step_nursery_reference, original_reference)
        reviewer = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Turnos de vivero", "login": "nursery-shifts-qa", "company_id": self.company.id,
            "company_ids": [Command.set(self.company.ids)], "groups_id": [Command.set([
                self.env.ref("step_nursery_operations.group_nursery_operator").id,
                self.env.ref("mrp.group_mrp_manager").id,
            ])],
        })
        form = order.with_user(reviewer).get_view(
            view_id=self.env.ref("mrp.mrp_production_workorder_form_view_inherit").id, view_type="form",
        )["arch"]
        self.assertIn('name="step_nursery_reference"', form)
        self.assertIn('name="step_nursery_expected_days"', form)
        self.assertIn('name="step_nursery_tray_product_id"', form)

    def test_weekly_costs_choose_an_explicit_labor_product_or_nearest_category_driver(self):
        env = self.env
        plan = env.ref("analytic.analytic_plan_projects")
        accounts = env["account.analytic.account"]
        center_values = {"plan_id": plan.id, "company_id": self.company.id}
        parent = accounts.create(dict(center_values, name="QA Centro padre", step_cost_pool=True))
        north, south = accounts.create([
            dict(center_values, name=name, step_cost_parent_id=parent.id)
            for name in ("QA Norte", "QA Sur")
        ])
        labor = env["product.product"].create({"name": "Riego QA", "type": "service"})
        other_labor = env["product.product"].create({"name": "Labor sin driver QA", "type": "service"})
        root_category = env["product.category"].create({"name": "Insumos QA"})
        category = env["product.category"].create({"name": "Semillas QA", "parent_id": root_category.id})
        self.seed.categ_id = category
        self.tray.categ_id = category
        hours, volume, percent = env["step.sawmill.costing.driver"].create([
            {"name": name, "company_id": self.company.id}
            for name in ("QA Horas", "QA Volumen", "QA Porcentaje")
        ])
        env["step.nursery.cost.rule"].create([
            {"parent_id": parent.id, "labor_id": labor.product_tmpl_id.id, "driver_id": hours.id},
            {"parent_id": parent.id, "labor_id": self.seed.product_tmpl_id.id, "driver_id": percent.id},
            {"parent_id": parent.id, "category_id": category.id, "driver_id": volume.id},
            {"parent_id": parent.id, "category_id": root_category.id, "driver_id": hours.id},
        ])
        week = "2026-11-02"
        env["step.nursery.cost.measure"].create([
            {"week_start": week, "company_id": self.company.id, "center_id": center.id,
             "driver_id": driver.id, "quantity": quantity}
            for driver, quantities in ((hours, (1, 4)), (percent, (2, 3)), (volume, (4, 1)))
            for center, quantity in zip((north, south), quantities)
        ])
        common = {plan._column_name(): parent.id, "date": week, "company_id": self.company.id, "amount": -100}
        explicit, product, most_specific = env["account.analytic.line"].create([
            dict(common, name="Labor del cargo", product_id=self.seed.id, step_cost_labor_id=labor.product_tmpl_id.id),
            dict(common, name="Producto del cargo", product_id=self.seed.id),
            dict(common, name="Categoría del cargo", product_id=self.tray.id),
        ])
        run = env["step.nursery.cost.run"].create({"parent_id": parent.id, "week_start": week})
        run.action_preview()
        self.assertEqual(run.cost_total, 300)
        self.assertEqual(
            [(row.source_id, row.driver_id, row.category_id.id, row.amount)
             for row in run.line_ids if row.center_id == north],
            [(explicit, hours, False, 20), (product, percent, False, 40), (most_specific, volume, category.id, 80)],
        )
        explicit.step_cost_labor_id = other_labor.product_tmpl_id
        with self.assertRaisesRegex(UserError, "Configure un driver"):
            run.action_preview()
        explicit.step_cost_labor_id = labor.product_tmpl_id
        run.action_confirm()
        self.assertEqual(run.state, "done")
        self.assertEqual(len(run.item_ids), 9)
        self.assertEqual(sum(run.item_ids.mapped("amount")), 0)
        run.action_reverse()
        self.assertEqual(run.state, "reversed")
        self.assertEqual(len(run.item_ids.filtered("step_cost_is_reversal")), 9)

    def test_sales_schedule_uses_four_native_pickings(self):
        plan = self._plan(quantity=100000)
        line = plan.sale_line_id
        for day in range(4):
            self.env["step.nursery.delivery"].create({
                "line_id": line.id, "quantity": 25000, "delivery_at": self.delivery + timedelta(weeks=day),
            })
        line.order_id.action_confirm()
        moves = line.move_ids.filtered(lambda m: m.location_dest_id.usage == "customer")
        self.assertEqual(len(moves.picking_id), 4)
        self.assertEqual(moves.picking_id, line.order_id.picking_ids)
        self.assertEqual(sorted(moves.mapped("date_deadline")),
                         [self.delivery + timedelta(weeks=day) for day in range(4)])
        self.assertEqual(sum(moves.mapped("product_uom_qty")), 100000)

    def test_partial_return_reduces_tray_loan_from_native_moves(self):
        custody = self.env["stock.location"].create({
            "name": "QA Custodia fuera del origen", "company_id": self.company.id,
            "location_id": self.warehouse.view_location_id.id, "usage": "internal",
        })
        self.env["stock.quant"]._update_available_quantity(self.tray, self.warehouse.lot_stock_id, 10)
        loan = self.env["step.nursery.tray.loan"].create({
            "partner_id": self.customer.id, "product_id": self.tray.id, "quantity": 10,
            "due_date": self.delivery.date(), "transfer_type_id": self.warehouse.int_type_id.id,
            "origin_id": self.warehouse.lot_stock_id.id, "custody_id": custody.id,
        })
        loan.action_create_dispatch()
        picking = loan.dispatch_id
        picking.action_assign()
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual((loan.quantity_out, loan.quantity_pending), (10, 10))
        self.assertEqual(loan.action_create_dispatch()["res_id"], picking.id)
        form = loan.action_return_trays()
        wizard = self.env["stock.return.picking"].with_context(**form["context"]).create({})
        wizard.product_return_moves.quantity = 3
        returned = self.env["stock.picking"].browse(wizard.action_create_returns()["res_id"])
        returned.action_assign()
        returned.move_ids.picked = True
        returned.button_validate()
        self.assertEqual((loan.quantity_returned, loan.quantity_pending), (3, 7))

    def test_offline_events_replay_without_duplicate(self):
        plan = self._plan()
        plan.sale_line_id.order_id.action_confirm()
        plan.action_create_production()
        payload = {"id": str(uuid4()), "order_id": plan.production_id.id,
                   "performed_at": "2026-11-12 15:40:00", "kind": "germination",
                   "sample": 80, "germinated": 70}
        model = self.env["step.nursery.event"]
        first = model._ingest_offline_event(payload)
        self.assertEqual(model._ingest_offline_event(payload), first)
        self.assertEqual(first.germination_pct, 87.5)
        self.assertEqual(model.search_count([("offline_key", "=", payload["id"])]), 1)
        with self.assertRaises(ValidationError):
            model._ingest_offline_event(dict(payload, germinated=71))
        with self.assertRaises(ValidationError):
            model._ingest_offline_event(dict(payload, order_id=0))

    def test_offline_workorder_updates_the_native_records_once(self):
        center = self.env["mrp.workcenter"].create({"name": "QA OT móvil", "company_id": self.company.id})
        output = self.env["product.product"].create({
            "name": "Sustrato temporal", "step_nursery_wip_output": True,
            "step_nursery_output_species_ids": [Command.set(self.species.ids)],
        })
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "Sustrato", "workcenter_id": center.id, "bom_id": self.bom.id,
            "step_nursery_cycle_ids": [Command.set(self.cycle.ids)], "step_nursery_days": 1,
            "step_nursery_output_product_id": output.id,
        })
        self.bom.bom_line_ids.write({"product_id": self.tray.id, "operation_id": operation.id})
        plan = self._plan()
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        mo.action_confirm()
        wo = mo.workorder_ids
        move = wo.move_raw_ids
        group = self.env.ref("step_nursery_operations.group_nursery_operator")
        operator = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Operador móvil de prueba", "login": "qa-native-nursery-workorder",
            "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            "groups_id": [Command.set(group.ids)],
        })
        candidate = wo.with_user(operator)._step_offline_data()["components"][0]
        model = self.env["step.nursery.event"].with_user(operator)
        common = {"order_id": mo.id, "workorder_id": wo.id, "performed_at": "2026-12-17 12:00:00"}
        employee = self.env["hr.employee"].create({"name": "Operario de prueba", "company_id": self.company.id})
        if "employee_id" in self.env["mrp.workcenter.productivity"]._fields:
            loss = self.env["mrp.workcenter.productivity.loss"].search([("loss_type", "=", "productive")], limit=1)
            time = dict(common, id=str(uuid4()), kind="workorder_time", detail={
                "employee": employee.id, "loss": loss.id, "shift": 2,
                "start": "2026-12-17 11:00:00", "end": "2026-12-17 12:00:00",
            })
            result = model._ingest_offline_event(time)
            self.assertEqual(model._ingest_offline_event(time), result)
            self.assertIn(result.offline_time_id, wo.time_ids)
            self.assertEqual(result.offline_time_id.employee_id, employee)
            self.assertEqual(result.offline_time_id.duration, 60)
        production = dict(common, id=str(uuid4()), kind="workorder_output", detail={
            "product": output.id, "quantity": 12, "hours": 1, "shift": 2,
        })
        with self.assertRaises(ValidationError):
            model._ingest_offline_event(dict(production, order_id=0))
        produced = model._ingest_offline_event(production)
        self.assertEqual(model._ingest_offline_event(production), produced)
        self.assertEqual(wo.step_nursery_stage_output_ids, produced)
        self.assertEqual((produced.material_id, produced.quantity), (output, 12))
        consumed = dict(common, id=str(uuid4()), kind="workorder_component", detail={
            "move": move.id, "quantity": 4, "revision": candidate["revision"], "previous": candidate["quantity"],
        })
        receipt = model._ingest_offline_event(consumed)
        self.assertEqual(model._ingest_offline_event(consumed), receipt)
        self.assertEqual(receipt.offline_component_id, move)
        self.assertEqual(move.quantity, 4)
        self.assertTrue(move.picked)
        with self.assertRaises(ValidationError):
            model._ingest_offline_event(dict(consumed, id=str(uuid4())))
        self.assertNotIn(wo.state, ("done", "cancel"))

    def test_workorder_weekly_allocation_is_proportional_to_planned_days(self):
        env = self.env
        calendar = env.ref("analytic.analytic_plan_projects")
        account_vals = {"plan_id": calendar.id, "company_id": self.company.id}
        parent = env["account.analytic.account"].create(dict(account_vals, name="QA Padre OT", step_cost_pool=True))
        child = env["account.analytic.account"].create(dict(account_vals, name="QA Hijo OT", step_cost_parent_id=parent.id))
        driver = env["step.sawmill.costing.driver"].create({"name": "QA Días OT", "company_id": self.company.id})
        env["step.nursery.cost.rule"].create({
            "parent_id": parent.id, "labor_id": self.seed.product_tmpl_id.id, "driver_id": driver.id,
        })
        week = "2026-11-02"
        env["step.nursery.cost.measure"].create({
            "week_start": week, "company_id": self.company.id, "center_id": child.id, "driver_id": driver.id, "quantity": 1,
        })
        env["account.analytic.line"].create({
            calendar._column_name(): parent.id, "date": week, "company_id": self.company.id,
            "amount": -70, "name": "QA Reparto OT", "product_id": self.seed.id,
        })
        run = env["step.nursery.cost.run"].create({"parent_id": parent.id, "week_start": week})
        run.action_preview()
        run.action_confirm()
        centers = env["mrp.workcenter"].create([
            {"name": "QA reparto etapa %s" % index, "company_id": self.company.id}
            for index in (1, 2)
        ])
        steps = env["mrp.routing.workcenter"].create([
            {"name": center.name, "workcenter_id": center.id, "bom_id": self.bom.id,
             "step_nursery_days": days, "sequence": sequence}
            for center, days, sequence in zip(centers, (3, 4), (10, 20))
        ])
        self.cycle.write({"operation_ids": [Command.set(steps.ids)], "cycle_days": 7})
        plan = self._plan(delivery=datetime(2026, 11, 8, 15))
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        allocation = env["step.nursery.batch.allocation"].create({
            "run_id": run.id, "center_id": child.id, "company_id": self.company.id,
            "line_ids": [Command.create({"production_id": mo.id, "weight": 1})],
        })
        orders = mo.workorder_ids.sorted(lambda order: order.operation_id.sequence)
        self.assertEqual(orders.mapped("step_nursery_allocated_cost"), [30, 40])
        self.assertEqual(mo.step_nursery_unassigned_overhead, 0)
        self.assertEqual(allocation.line_ids.with_context(nursery_workorder_id=orders[0].id).step_nursery_ot_share, 30)
        run.action_reverse()
        self.assertEqual(orders.mapped("step_nursery_allocated_cost"), [0, 0])

    def test_registered_workorder_costs_and_finished_stock(self):
        center = self.env["mrp.workcenter"].create({"name": "QA Costeo vivero", "company_id": self.company.id})
        intermediate = self.env["product.product"].create({
            "name": "QA Producto en proceso", "step_nursery_wip_output": True,
            "step_nursery_output_species_ids": [Command.set(self.species.ids)],
        })
        operation = self.env["mrp.routing.workcenter"].create({
            "name": "QA Última etapa", "workcenter_id": center.id, "bom_id": self.bom.id,
            "step_nursery_days": 35, "step_nursery_cycle_ids": [Command.set(self.cycle.ids)],
            "step_nursery_output_product_id": intermediate.id,
        })
        self.cycle.operation_ids = operation
        self.bom.bom_line_ids.operation_id = operation
        self.seed.standard_price = 2
        self.plant.categ_id.with_company(self.company).property_cost_method = "average"
        plan = self._plan(quantity=100)
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        mo.action_confirm()
        order = mo.workorder_ids
        self.assertEqual(order.step_nursery_planned_start, plan.stage_ids.start_date)
        self.assertEqual(order.step_nursery_planned_end, plan.stage_ids.end_date)
        self.assertEqual(order.step_nursery_expected_days, 35)
        employee = self.env["hr.employee"].create({"name": "QA Operario costeo", "company_id": self.company.id})
        contract = self.env["hr.contract"].create({
            "name": "QA Contrato costeo", "employee_id": employee.id, "company_id": self.company.id,
            "date_start": "2026-01-01", "state": "open", "resource_calendar_id": self.company.resource_calendar_id.id,
            "wage": 1000000,
        })
        time = self.env["mrp.workcenter.productivity"].create({
            "workorder_id": order.id, "workcenter_id": center.id, "employee_id": employee.id,
            "user_id": self.env.uid, "date_start": "2026-12-20 12:00:00", "date_end": "2026-12-20 14:00:00",
            "loss_id": self.env["mrp.workcenter.productivity.loss"].search([("loss_type", "=", "productive")], limit=1).id,
        })
        self.assertTrue(time.step_nursery_contract_found)
        self.assertAlmostEqual(time.step_nursery_contract_rate, contract.cost_hora, places=5)
        self.assertAlmostEqual(time.step_nursery_employee_cost, contract.cost_hora * 2, delta=self.company.currency_id.rounding)
        equipment = self.env["maintenance.equipment"].create({
            "name": "QA Máquina costeo", "company_id": self.company.id, "step_nursery_hourly_cost": 100,
        })
        event = self.env["step.nursery.event"].create({
            "workorder_id": order.id, "kind": "stage_output", "quantity": 12, "step_nursery_output_shift": 1,
            "step_nursery_output_hours": 2, "step_nursery_equipment_id": equipment.id,
        })
        self.assertEqual(event.step_nursery_equipment_total, 200)
        self.assertEqual(event.step_nursery_actual_rate, 6)
        expense = self.env["step.nursery.workorder.expense"].create({
            "workorder_id": order.id, "product_id": intermediate.id, "quantity": 2, "price_unit": 50,
            "partner_id": self.customer.id, "reference": "QA-T374-FACTURA",
        })
        self.assertEqual(expense.amount, 100)
        draft = self.env["account.move"].browse(expense.action_open_vendor_bill()["res_id"])
        self.assertEqual(expense.action_open_vendor_bill()["res_id"], draft.id)
        self.assertEqual(draft.state, "draft")
        self.assertEqual(draft.amount_untaxed, 100)
        seed_lot = self.env["stock.lot"].create({"name": "QA-SEM-REGISTERED", "product_id": self.seed.id, "company_id": self.company.id})
        finished_lot = self.env["stock.lot"].create({"name": "QA-PLT-REGISTERED", "product_id": self.plant.id, "company_id": self.company.id})
        self.env["stock.quant"]._update_available_quantity(self.seed, mo.location_src_id, mo.product_qty, lot_id=seed_lot)
        mo.action_assign()
        mo.lot_producing_id = finished_lot
        mo.move_raw_ids.picked = True
        event_model = self.env["step.nursery.event"]
        first = event_model.create({"production_id": mo.id, "kind": "finished_output", "quantity": 60})
        second = event_model.create({"workorder_id": order.id, "kind": "finished_output", "quantity": mo.product_qty - 60})
        self.assertEqual(set(mo.step_nursery_finished_output_ids.ids), {first.id, second.id})
        self.assertEqual(mo.step_nursery_finished_recorded_qty, mo.product_qty)
        self.assertAlmostEqual(order.step_nursery_total_cost, 2 * mo.product_qty + time.step_nursery_employee_cost + 300)
        mo.action_nursery_register_finished()
        self.assertEqual(mo.state, "done")
        self.assertEqual(mo.step_nursery_produced_qty, mo.product_qty)
        self.assertTrue(order.step_nursery_valuation_ready)
        self.assertAlmostEqual(order.step_nursery_valuation_conversion_cost, time.step_nursery_employee_cost + 300)
        self.assertAlmostEqual(sum(mo.move_finished_ids.stock_valuation_layer_ids.mapped("value")),
                               2 * mo.product_qty + order.step_nursery_valuation_conversion_cost, delta=1)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            first.quantity = 1

    def test_batch_cost_absorbs_normal_waste_after_native_production(self):
        plan = self._plan(quantity=100)
        plan.sale_line_id.order_id.action_confirm()
        plan.action_create_production()
        native = plan.production_id
        self.seed.standard_price = 2
        seed_lot = self.env["stock.lot"].create({
            "name": "QA-SEM-COST", "product_id": self.seed.id, "company_id": self.company.id,
        })
        finished_lot = self.env["stock.lot"].create({
            "name": "QA-PLT-COST", "product_id": self.plant.id, "company_id": self.company.id,
        })
        self.env["stock.quant"]._update_available_quantity(
            self.seed, native.location_src_id, plan.sowing_units, lot_id=seed_lot)
        native.action_confirm()
        native.action_assign()
        native.lot_producing_id = finished_lot
        native.qty_producing = plan.sowing_units
        native.move_raw_ids.picked = True
        native.button_mark_done()
        self.assertEqual(native.state, "done")
        self.assertEqual(native.step_nursery_output_move_ids, native.move_finished_ids)
        self.assertEqual(native.step_nursery_produced_qty, plan.sowing_units)
        scrap = self.env["stock.scrap"].create({
            "product_id": self.plant.id, "product_uom_id": self.unit.id, "lot_id": finished_lot.id,
            "scrap_qty": 8, "location_id": native.location_dest_id.id,
            "company_id": self.company.id, "step_nursery_waste_kind": "normal",
        })
        scrap.action_validate()
        report = self.env["step.nursery.batch.cost.report"].browse(native.action_step_nursery_batch_cost()["res_id"])
        self.assertEqual((report.produced, report.normal_waste, report.useful), (128, 8, 120))
        self.assertAlmostEqual(report.unit_cost, 256 / 120, places=4)
        self.assertEqual(report.balance_cost, 256)

    def test_maquila_reserves_only_requested_owner_and_lot(self):
        plan = self._plan(quantity=100)
        plan.sale_line_id.order_id.action_confirm()
        plan.action_create_production()
        native = plan.production_id
        menu = self.env.ref("step_nursery_operations.menu_nursery_maquila")
        custody_menu = self.env.ref("step_nursery_operations.menu_nursery_custody")
        orders_menu = self.env.ref("step_nursery_operations.menu_nursery_maquila_manufacturing")
        billing_menu = self.env.ref("step_nursery_operations.menu_nursery_service_bill")
        self.assertEqual((custody_menu | orders_menu | billing_menu).parent_id, menu)
        self.assertIn(self.env.ref("account.group_account_invoice"), billing_menu.groups_id)
        domain = safe_eval(orders_menu.action.domain)
        self.assertEqual(orders_menu.action.res_model, native._name)
        self.assertFalse(native.filtered_domain(domain))
        owner2 = self.env["res.partner"].create({"name": "QA Segundo cliente de semilla"})
        custody_location = self.env["stock.location"].create({
            "name": "QA Semilla ajena", "company_id": self.company.id,
            "location_id": self.warehouse.view_location_id.id, "usage": "internal",
        })
        seed_lot = self.env["stock.lot"].create({
            "name": "QA-SEM-CUST", "product_id": self.seed.id, "company_id": self.company.id,
        })
        receipt = self.env["stock.picking"].create({
            "partner_id": self.customer.id, "picking_type_id": self.warehouse.in_type_id.id,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": custody_location.id,
            "move_ids": [Command.create({
                "name": self.seed.name, "product_id": self.seed.id, "product_uom_qty": 60,
                "product_uom": self.unit.id,
            })],
        })
        receipt.action_confirm()
        receipt.move_line_ids.unlink()
        received = self.env["stock.move.line"].create({
            "move_id": receipt.move_ids.id, "picking_id": receipt.id, "product_id": self.seed.id,
            "product_uom_id": self.unit.id, "quantity": 60, "lot_id": seed_lot.id, "owner_id": self.customer.id,
            "location_id": receipt.location_id.id, "location_dest_id": custody_location.id,
            "company_id": self.company.id, "picked": True,
        })
        receipt.button_validate()
        custody = self.env["step.nursery.custody"].create({"receipt_line_id": received.id})
        own_action = self.env.ref("step_nursery_operations.action_nursery_manufacturing")
        own_domain = safe_eval(own_action.domain) + [("id", "=", native.id)]
        maquila_domain = domain + [("id", "=", native.id)]
        self.assertEqual(native.search(own_domain), native)
        self.assertFalse(native.search(maquila_domain))
        self.company.step_nursery_company = True
        native.product_id.categ_id = self.env["product.category"].create({
            "name": "QA Categoría de maquila", "step_nursery_maquila": True,
        })
        self.assertEqual(native.search(maquila_domain), native)
        self.assertFalse(native.search(own_domain))
        with self.assertRaises(UserError):
            native.action_confirm()
        self.assertEqual(native.state, "draft")

        self.env["stock.quant"]._update_available_quantity(
            self.seed, custody_location, 200, lot_id=seed_lot, owner_id=owner2)
        native.step_nursery_custody_id = custody
        self.assertEqual(native.filtered_domain(domain), native)
        native.action_confirm()
        native.action_assign()
        self.assertEqual(native.move_raw_ids.location_id, custody_location)
        self.assertEqual(native.move_raw_ids.move_line_ids.owner_id, self.customer)
        self.assertEqual(native.move_raw_ids.move_line_ids.lot_id, seed_lot)
        self.assertEqual(native.move_raw_ids.quantity, 60)
        self.assertEqual(custody.available, 60)
        self.assertFalse(receipt.move_ids.stock_valuation_layer_ids)
        self.env["stock.quant"]._update_available_quantity(
            self.seed, custody_location, 68, lot_id=seed_lot, owner_id=self.customer)
        native.action_assign()
        self.assertEqual(native.move_raw_ids.quantity, 128)
        native.lot_producing_id = self.env["stock.lot"].create({
            "name": "QA-PLT-CUST", "product_id": self.plant.id, "company_id": self.company.id,
        })
        native.qty_producing = 128
        native.move_raw_ids.picked = True
        native.button_mark_done()
        self.assertEqual(native.state, "done")
        self.assertEqual(native.move_raw_ids.move_line_ids.owner_id, self.customer)
        self.assertEqual(native.move_raw_ids.move_line_ids.lot_id, seed_lot)
        self.assertEqual(custody.consumed, 128)
        self.assertEqual(custody.available, 0)
        self.assertFalse(native.move_raw_ids.stock_valuation_layer_ids)
        package = self.env["stock.quant.package"].create({"step_nursery_production_id": native.id})
        self.assertEqual(package.step_nursery_package_customer_id, self.customer)
        package.action_step_nursery_mark_sown()
        self.assertTrue(package.step_nursery_sown_at)
        html, _ = self.env["ir.actions.report"]._render_qweb_html(
            "step_nursery_operations.action_nursery_package_label", package.ids)
        self.assertIn(b"QA-PLT-CUST", html)
        self.assertIn(b"MAQUILA", html)
        service = self.env["product.product"].create({"name": "QA Servicio de siembra", "type": "service"})
        bill = self.env["step.nursery.service.bill"].create({
            "production_id": native.id, "basis": "trays", "service_id": service.id, "price": 1000,
        })
        bill.action_create_invoice()
        self.assertEqual(bill.invoice_id.state, "draft")
        self.assertEqual(bill.invoice_id.partner_id, self.customer)
        self.assertEqual(bill.invoice_id.invoice_line_ids.quantity, 1)
        self.assertEqual(bill.action_create_invoice()["res_id"], bill.invoice_id.id)

    def test_maquila_mixed_seed_stage_invoice_and_sales_margin(self):
        center = self.env["mrp.workcenter"].create({"name": "QA Etapa maquila", "company_id": self.company.id})
        self.env["mrp.routing.workcenter"].create({
            "name": "QA Siembra maquila", "workcenter_id": center.id, "bom_id": self.bom.id,
        })
        self.env["mrp.routing.workcenter"].create({
            "name": "QA Desarrollo maquila", "workcenter_id": center.id, "bom_id": self.bom.id, "sequence": 20,
        })
        plan = self._plan(quantity=100)
        plan.order_id.action_confirm()
        plan.action_create_production()
        mo = plan.production_id
        lot = self.env["stock.lot"].create({
            "name": "QA-MIX-SEED", "product_id": self.seed.id, "company_id": self.company.id,
        })
        receipt = self.env["stock.move"].create({
            "name": "QA Semilla cliente", "product_id": self.seed.id, "product_uom": self.unit.id,
            "product_uom_qty": 96, "company_id": self.company.id,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": mo.location_src_id.id,
        })
        receipt._action_confirm()
        receipt.move_line_ids.unlink()
        line = self.env["stock.move.line"].create({
            "move_id": receipt.id, "product_id": self.seed.id, "product_uom_id": self.unit.id,
            "quantity": 96, "lot_id": lot.id, "owner_id": self.customer.id,
            "location_id": receipt.location_id.id, "location_dest_id": receipt.location_dest_id.id, "picked": True,
        })
        receipt.picked = True
        receipt._action_done()
        custody = self.env["step.nursery.custody"].create({"receipt_line_id": line.id})
        mo.write({"step_nursery_custody_id": custody.id, "step_nursery_maquila_sale_id": plan.order_id.id})
        client = mo.move_raw_ids
        client.product_uom_qty = 96
        own = client.copy({"product_uom_qty": 32, "step_nursery_use_own_seed": True,
                           "raw_material_production_id": mo.id})
        self.seed.standard_price = 2
        self.env["stock.quant"]._update_available_quantity(self.seed, mo.location_src_id, 32, lot_id=lot)
        other = self.env["res.partner"].create({"name": "QA Otro propietario"})
        self.env["stock.quant"]._update_available_quantity(self.seed, mo.location_src_id, 200, lot_id=lot, owner_id=other)
        mo.action_confirm()
        mo.action_assign()
        self.assertEqual(client.move_line_ids.owner_id, self.customer)
        self.assertFalse(own.move_line_ids.owner_id)
        self.assertEqual((client.quantity, own.quantity), (96, 32))
        wo = mo.workorder_ids[:1]
        wo.button_start()
        wo.button_finish()
        service = self.env["product.product"].create({"name": "QA Etapa vendida", "type": "service"})
        sale_line = self.env["sale.order.line"].create({
            "order_id": plan.order_id.id, "product_id": service.id, "product_uom_qty": 2,
            "price_unit": 1000, "discount": 10,
        })
        bill = self.env["step.nursery.service.bill"].create({
            "production_id": mo.id, "basis": "stage", "workorder_id": wo.id,
            "sale_line_id": sale_line.id, "stage_quantity": 1,
        })
        bill.action_create_invoice()
        self.assertEqual(bill.invoice_id.state, "draft")
        self.assertEqual(bill.invoice_id.invoice_line_ids.sale_line_ids, sale_line)
        self.assertEqual(bill.invoice_id.invoice_line_ids.price_subtotal, 900)
        self.assertEqual(bill.action_create_invoice()["res_id"], bill.invoice_id.id)
        self.assertNotEqual(mo.state, "done")
        second_stage = mo.workorder_ids - wo
        second_stage.button_start()
        second_stage.button_finish()
        mo.lot_producing_id = self.env["stock.lot"].create({
            "name": "QA-MIX-PLANT", "product_id": self.plant.id, "company_id": self.company.id,
        })
        mo.qty_producing = 128
        mo.move_raw_ids.picked = True
        mo.button_mark_done()
        self.assertEqual(mo.state, "done")
        self.assertFalse(client.stock_valuation_layer_ids)
        self.assertEqual(-sum(own.stock_valuation_layer_ids.mapped("value")), 64)
        self.assertEqual(plan.order_id.step_nursery_maquila_cost, 64)
        self.assertEqual(plan.order_id.step_nursery_maquila_margin, plan.order_id.amount_untaxed - 64)
        self.assertEqual(custody.available, 0)
        self.assertEqual(self.env["stock.quant"]._get_available_quantity(
            self.seed, mo.location_src_id, lot_id=lot, owner_id=other, strict=True), 200)
        second_bill = self.env["step.nursery.service.bill"].create({
            "production_id": mo.id, "basis": "stage", "workorder_id": second_stage.id,
            "sale_line_id": sale_line.id, "stage_quantity": 1, "material_ids": [Command.set(client.ids)],
        })
        with self.assertRaises(UserError), self.cr.savepoint():
            second_bill.action_create_invoice()
        self.seed.list_price = 3
        second_bill.material_ids = own
        second_bill.action_create_invoice()
        material_line = second_bill.invoice_id.invoice_line_ids.filtered(lambda row: row.product_id == self.seed)
        self.assertEqual((material_line.quantity, material_line.price_unit), (32, 3))
        self.assertEqual(material_line.sale_line_ids.order_id, plan.order_id)
        self.assertFalse(material_line.sale_line_ids.move_ids)
        self.assertEqual(sale_line.qty_invoiced, 2)
        self.assertEqual(second_bill.action_create_invoice()["res_id"], second_bill.invoice_id.id)

    def test_maquila_sale_menu_accepts_deliverable_products(self):
        self.company.step_nursery_company = True
        category = self.env['product.category'].create({
            'name': 'QA Maquila comercial', 'step_nursery_maquila': True,
        })
        goods, service = self.env['product.product'].create([
            {'name': 'QA Maquila entregable', 'type': 'consu', 'is_storable': False, 'categ_id': category.id},
            {'name': 'QA Servicio de maquila', 'type': 'service', 'categ_id': category.id},
        ])
        orders = self.env['sale.order']
        def sale(product):
            return orders.create({'partner_id': self.customer.id, 'warehouse_id': self.warehouse.id,
                'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 10, 'price_unit': 100})]})

        delivery, service_order, ordinary, draft = [sale(product) for product in (goods, service, self.plant, goods)]
        (delivery | service_order | ordinary).action_confirm()
        domain = safe_eval(self.env.ref('step_nursery_operations.action_nursery_maquila_sales').domain)
        candidates = delivery | service_order | ordinary | draft
        self.assertEqual(set(orders.search(domain + [('id', 'in', candidates.ids)]).ids),
                         set((delivery | service_order).ids))
        self.assertEqual(delivery.picking_ids.move_ids.product_id, goods)
        self.assertFalse(service_order.picking_ids)

    def test_contracted_maquila_uses_native_sale_delivery_and_owned_material(self):
        plan = self._plan(quantity=25)
        order = plan.order_id
        category = self.env['product.category'].create({'name': 'QA352 Maquila', 'step_nursery_maquila': True})
        service = self.env['product.product'].create({'name': 'QA352 Servicio', 'type': 'service', 'categ_id': category.id})
        line = self.env['sale.order.line'].create({'order_id': order.id, 'product_id': service.id,
            'product_uom_qty': 25, 'price_unit': 100, 'discount': 10})
        order.action_confirm()
        plan.action_create_production()
        production = plan.production_id
        seed_lot = self.env['stock.lot'].create({'name': 'QA352 semilla', 'product_id': self.seed.id,
                                                'company_id': self.company.id})
        receipt = self.env['stock.move'].create({'name': 'QA352 custodia', 'product_id': self.seed.id,
            'product_uom': self.unit.id, 'product_uom_qty': 128, 'company_id': self.company.id,
            'location_id': self.env.ref('stock.stock_location_suppliers').id,
            'location_dest_id': production.location_src_id.id})
        seed_move_line = self.env['stock.move.line'].create({'move_id': receipt.id, 'product_id': self.seed.id,
            'product_uom_id': self.unit.id, 'quantity': 128, 'lot_id': seed_lot.id, 'owner_id': self.customer.id,
            'location_id': receipt.location_id.id, 'location_dest_id': receipt.location_dest_id.id, 'picked': True})
        receipt._action_confirm(merge=False)
        receipt.picked = True
        receipt._action_done()
        custody = self.env['step.nursery.custody'].create({'receipt_line_id': seed_move_line.id})
        production.write({'step_nursery_custody_id': custody.id, 'step_nursery_maquila_sale_id': order.id})
        client = production.move_raw_ids
        client.product_uom_qty = 120
        own = client.copy({'product_uom_qty': 8, 'step_nursery_use_own_seed': True,
                           'raw_material_production_id': production.id})
        self.seed.standard_price = 2
        self.env['stock.quant']._update_available_quantity(self.seed, production.location_src_id, 8, lot_id=seed_lot)
        production.action_confirm()
        production.action_assign()
        production.lot_producing_id = self.env['stock.lot'].create({'name': 'QA352 plantines',
            'product_id': self.plant.id, 'company_id': self.company.id})
        production.qty_producing = 128
        production.move_raw_ids.picked = True
        production.button_mark_done()
        self.assertEqual(production.state, 'done')
        picking = order.picking_ids.filtered(lambda item: item.picking_type_code == 'outgoing')
        picking.ensure_one()
        picking.action_assign()
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        bills = self.env['step.nursery.service.bill']
        values = {'production_id': production.id, 'basis': 'plants', 'sale_service_line_id': line.id,
                  'shipment_ids': [Command.set(picking.ids)]}
        with self.assertRaises(UserError), self.cr.savepoint():
            separate = bills.create(dict(values, material_billing='separate'))
            sale = self.env['sale.order'].browse(separate.action_create_material_sale()['res_id'])
            self.assertEqual(sale.order_line.product_id, self.seed)
            self.assertEqual(sale.order_line.product_uom_qty, 8)
            sale.action_confirm()
            self.assertFalse(sale.picking_ids)
            self.assertEqual(sale.order_line.qty_to_invoice, 8)
            raise UserError('Rollback separate material sale')
        bill = bills.create(dict(values, material_billing='included'))
        self.assertEqual(bill.own_material_ids, own)
        self.assertEqual(own.step_nursery_material_cost, 16)
        bill.action_create_invoice()
        invoice_line = bill.invoice_id.invoice_line_ids
        self.assertEqual(invoice_line.sale_line_ids, line)
        self.assertEqual(invoice_line.quantity, 25)
        self.assertEqual(invoice_line.price_subtotal, 2250)
        self.assertEqual(bill.billing_state, 'issued')
        self.assertEqual(bill.action_create_invoice()['res_id'], bill.invoice_id.id)
        self.assertEqual(bill.action_view_statement()['domain'][0][2], bill.invoice_id.ids)
        self.assertEqual(bill.action_view_trays()['res_model'], 'step.nursery.tray.loan')

    def test_combined_dispatch_uses_actual_plant_and_tray_movements(self):
        plan = self._plan(quantity=25)
        plan.sale_line_id.order_id.action_confirm()
        picking = plan.sale_line_id.order_id.picking_ids
        lot = self.env["stock.lot"].create({
            "name": "QA-SAL-LOT", "product_id": self.plant.id, "company_id": self.company.id,
        })
        self.env["stock.quant"]._update_available_quantity(self.plant, picking.location_id, 25, lot_id=lot)
        picking.action_assign()
        picking.move_ids.picked = True
        picking.button_validate()
        custody = self.env["stock.location"].create({
            "name": "QA Bandejas en cliente", "company_id": self.company.id,
            "location_id": self.warehouse.view_location_id.id, "usage": "internal",
        })
        self.env["stock.quant"]._update_available_quantity(self.tray, self.warehouse.lot_stock_id, 2)
        loan = self.env["step.nursery.tray.loan"].create({
            "partner_id": self.customer.id, "product_id": self.tray.id, "quantity": 2,
            "due_date": self.delivery.date(), "transfer_type_id": self.warehouse.int_type_id.id,
            "origin_id": self.warehouse.lot_stock_id.id, "custody_id": custody.id, "shipment_id": picking.id,
        })
        loan.action_create_dispatch()
        loan.dispatch_id.action_assign()
        loan.dispatch_id.move_ids.picked = True
        loan.dispatch_id.button_validate()
        action = picking.action_step_nursery_dispatch_summary()
        self.assertEqual(action["report_name"], "step_nursery_operations.nursery_dispatch_summary")
        html, _ = self.env["ir.actions.report"]._render_qweb_html(
            "step_nursery_operations.action_nursery_dispatch_summary", picking.ids)
        self.assertIn(b"QA-SAL-LOT", html)
        self.assertIn(b"QA Bandeja 128", html)

    def test_overdue_loan_creates_one_draft_for_remaining_quantity(self):
        custody = self.env["stock.location"].create({
            "name": "QA Vencidos en cliente", "company_id": self.company.id,
            "location_id": self.warehouse.view_location_id.id, "usage": "internal",
        })
        if not self.env["account.journal"].search_count([
            ("company_id", "=", self.company.id), ("type", "=", "sale"),
        ]):
            self.env["account.journal"].create({
                "name": "QA Diario de ventas", "code": "QASAL", "type": "sale", "company_id": self.company.id,
            })
        income = self.env["account.account"].create({
            "name": "QA Recuperación de bandejas", "code": "98765123", "account_type": "income",
            "company_ids": [Command.set(self.company.ids)],
        })
        charge = self.env["product.product"].create({
            "name": "QA Cargo por bandeja", "type": "service", "property_account_income_id": income.id,
        })
        self.env["stock.quant"]._update_available_quantity(self.tray, self.warehouse.lot_stock_id, 3)
        loan = self.env["step.nursery.tray.loan"].create({
            "partner_id": self.customer.id, "product_id": self.tray.id, "quantity": 3,
            "due_date": "2020-01-01", "transfer_type_id": self.warehouse.int_type_id.id,
            "origin_id": self.warehouse.lot_stock_id.id, "custody_id": custody.id,
            "charge_product_id": charge.id, "charge_price": 20,
        })
        loan.action_create_dispatch()
        loan.dispatch_id.action_assign()
        loan.dispatch_id.move_ids.picked = True
        loan.dispatch_id.button_validate()
        action = loan.action_draft_charge()
        self.assertEqual(action["res_id"], loan.invoice_id.id)
        self.assertEqual(loan.action_draft_charge()["res_id"], action["res_id"])
        self.assertEqual(loan.invoice_id.state, "draft")
        self.assertEqual(loan.invoice_id.invoice_line_ids.quantity, 3)
        self.assertEqual(loan.invoice_id.invoice_line_ids.price_unit, 20)

    def test_seed_weight_converts_at_lot_rate_without_overstating_units(self):
        lot = self.env["stock.lot"].create({
            "name": "QA-SEM-PESO", "product_id": self.seed.id, "company_id": self.company.id,
            "step_nursery_seed": True, "step_nursery_sample": 50, "step_nursery_weight_g": 12.5,
        })
        receipt = self.env["stock.picking"].create({
            "partner_id": self.customer.id, "picking_type_id": self.warehouse.in_type_id.id,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": self.warehouse.lot_stock_id.id,
            "move_ids": [Command.create({
                "name": self.seed.name, "product_id": self.seed.id, "product_uom_qty": 40,
                "product_uom": self.unit.id,
            })],
        })
        receipt.action_confirm()
        receipt.move_line_ids.unlink()
        line = self.env["stock.move.line"].create({
            "move_id": receipt.move_ids.id, "picking_id": receipt.id, "product_id": self.seed.id,
            "product_uom_id": self.unit.id, "lot_id": lot.id,
            "location_id": receipt.location_id.id, "location_dest_id": receipt.location_dest_id.id,
            "step_nursery_net_seed_g": 10.24, "company_id": self.company.id, "picked": True,
        })
        line.action_step_nursery_apply_seed_weight()
        self.assertEqual((line.quantity, line.step_nursery_seed_rate_used), (40, 4))
        receipt.button_validate()
        self.assertEqual(line.state, "done")
        self.assertEqual(line.quantity, 40)
        with self.assertRaises(ValidationError):
            line.action_step_nursery_apply_seed_weight()

import json
from uuid import uuid4

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestStepsMaq(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.step_maq_enabled = True
        group = env.ref("step_maquinaria_movil.group_maq_operator")
        cls.user = env["res.users"].with_context(no_reset_password=True).create({
            "name": "Steps MAQ QA",
            "login": "steps-maq-test-operator",
            "password": "steps-maq-test-operator",
            "company_id": cls.company.id,
            "company_ids": [Command.set(cls.company.ids)],
            "groups_id": [Command.set([env.ref("base.group_user").id, group.id])],
        })
        cls.entries = env["step.hrs.machinery"].with_user(cls.user).with_company(cls.company)
        category = env["fleet.vehicle.model.category"].create({"name": "Steps MAQ QA"})
        category.with_company(cls.company).step_fuel_liters_per_hour = 2
        brand = env["fleet.vehicle.model.brand"].create({"name": "Steps MAQ QA"})
        model = env["fleet.vehicle.model"].create({
            "name": "Equipo Steps MAQ", "brand_id": brand.id, "category_id": category.id,
        })
        cls.vehicle = env["fleet.vehicle"].create({
            "model_id": model.id, "category_id": category.id, "company_id": cls.company.id, "es_maquina": True,
            "driver_id": cls.user.partner_id.id,
        })
        cls.operator = env["hr.employee"].create({
            "name": "Operador Steps MAQ", "company_id": cls.company.id, "is_tractorista": True,
        })
        unit = env.ref("uom.product_uom_unit")
        activity = env["step.actividad"].create({"name": "Actividad Steps MAQ", "company_id": cls.company.id})
        cls.labor = env["step.labor"].create({
            "name": "Labor de prueba Steps MAQ", "es_maquina": True, "company_id": cls.company.id,
            "uom_id": unit.id, "uom_trato": unit.id, "actividad_id": activity.id,
            "grupo_labor": "manten", "met_costeo": "udm",
        })
        product = env["product.product"].create({"name": "Almácigo Steps MAQ"})
        workcenter = env["mrp.workcenter"].create({"name": "Preparación Steps MAQ"})
        warehouse = env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.production = env["mrp.production"].create({
            "product_id": product.id, "product_qty": 1, "product_uom_id": unit.id,
            "picking_type_id": warehouse.manu_type_id.id, "company_id": cls.company.id,
        })
        cls.workorder = env["mrp.workorder"].create({
            "name": "Preparación", "production_id": cls.production.id, "workcenter_id": workcenter.id,
            "product_uom_id": product.uom_id.id,
        })

    def payload(self):
        return {
            "id": str(uuid4()), "company_id": self.company.id, "user_id": self.user.id,
            "date": str(fields.Date.today()), "vehicle_id": self.vehicle.id,
            "operator_id": self.operator.id, "labor_id": self.labor.id,
            "production_id": self.production.id, "workorder_id": self.workorder.id,
            "odometer_start": 120, "odometer_end": 123, "hours": 3, "fuel_open": 24,
            "fuel_fill": 12, "fuel_close": 28,
        }

    def test_synchronizes_a_native_draft_and_retries_once(self):
        payload = self.payload()
        order = self.entries._step_maq_create_entry(payload)
        self.assertEqual(order, self.entries._step_maq_create_entry(payload))
        self.assertEqual(order.state, "draft")
        line = order.hrs_machinery_line
        self.assertEqual(line.step_maq_production_id, self.production)
        self.assertEqual(line.step_maq_workorder_id, self.workorder)
        self.assertEqual(line.employee_id, self.operator)
        self.assertEqual(self.vehicle.driver_id, self.user.partner_id)
        odometers = self.env["fleet.vehicle.odometer"].search([("vehicle_id", "=", self.vehicle.id)])
        self.assertEqual(odometers.mapped("value"), [payload["odometer_end"]])
        self.assertEqual(line.step_maq_fuel_expected, 6)
        self.assertEqual(line.lrts_combustible, 8)
        self.assertEqual(line.step_maq_fuel_close, 28)

    def test_estimate_and_validation_of_capture(self):
        payload = self.payload()
        line = self.entries._step_maq_create_entry(dict(payload, fuel_close=None)).hrs_machinery_line
        self.assertEqual((line.lrts_combustible, line.step_maq_fuel_close), (6, 30))
        for invalid in (dict(user_id=0), dict(fuel_close=40), dict(odometer_end=119)):
            with self.assertRaises(ValidationError):
                self.entries._step_maq_create_entry(dict(self.payload(), **invalid))
        self.vehicle.step_litros_hrmq = 4
        measured = self.entries._step_maq_create_entry(self.payload()).hrs_machinery_line
        self.assertEqual(measured.step_maq_fuel_expected, 12)
        self.company.step_maq_enabled = False
        with self.assertRaises(AccessError):
            self.entries._step_maq_create_entry(self.payload())

    def test_tank_closing_is_native_and_rejects_stale_opening(self):
        first = self.entries._step_maq_create_entry(self.payload())
        first.action_progress()
        first.action_listo()
        self.assertEqual(first.state, "done")
        self.assertEqual(self.vehicle.step_maq_tank_litres, 28)
        first.action_listo()
        self.assertEqual(self.vehicle.step_maq_last_tank_line_id, first.hrs_machinery_line)
        later = self.entries._step_maq_create_entry(self.payload())
        later.action_progress()
        with self.assertRaisesRegex(ValidationError, "último cierre"), self.cr.savepoint():
            later.action_listo()
        later.hrs_machinery_line.write({"step_maq_fuel_open": 28, "step_maq_fuel_close": 34})
        later.action_listo()
        self.assertEqual(self.vehicle.step_maq_tank_litres, 34)
        self.assertEqual(later.hrs_machinery_line.lrts_combustible, 6)

    def test_authenticated_mobile_submission(self):
        self.authenticate(self.user.login, self.user.login)
        masters = self.url_open("/steps-maq/masters", timeout=150)
        self.assertEqual(masters.status_code, 200)
        self.assertIn("no-store", masters.headers["Cache-Control"])
        snapshot = masters.json()
        self.assertEqual(snapshot["company_id"], self.company.id)
        self.assertIn(self.vehicle.id, [item["id"] for item in snapshot["machines"]])
        self.assertIn(self.operator.id, [item["id"] for item in snapshot["operators"]])
        self.assertIn(self.workorder.id, [item["id"] for item in snapshot["workorders"]])
        form = {"csrf_token": snapshot["csrf_token"], "payload": json.dumps(self.payload())}
        first = self.url_open("/steps-maq/sync", data=form, timeout=45)
        self.assertEqual(first.status_code, 200, first.text[:500])
        retry = self.url_open("/steps-maq/sync", data=form, timeout=45)
        self.assertEqual(retry.status_code, 200, retry.text[:500])
        self.assertEqual(first.json()["id"], retry.json()["id"])

    def test_http_access_when_main_company_is_not_enabled(self):
        other = self.env['res.company'].create({'name': 'QA MAQ principal sin habilitar'})
        self.user.write({'company_ids': [Command.link(other.id)], 'company_id': other.id})
        self.authenticate(self.user.login, self.user.login)
        app = self.url_open('/steps-maq', timeout=150)
        self.assertEqual(app.status_code, 200)
        self.assertIn('index.html?company_id=%s' % self.company.id, app.url)
        snapshot = self.url_open('/steps-maq/masters', timeout=150).json()
        self.assertEqual(snapshot['company_id'], self.company.id)
        self.assertIn(self.vehicle.id, [machine['id'] for machine in snapshot['machines']])
        form = {'csrf_token': snapshot['csrf_token'], 'payload': json.dumps(self.payload())}
        first = self.url_open('/steps-maq/sync', data=form, timeout=45)
        retry = self.url_open('/steps-maq/sync', data=form, timeout=45)
        self.assertEqual(first.status_code, 200, first.text[:500])
        self.assertEqual(first.json()['id'], retry.json()['id'])
        self.assertEqual(self.user.company_id, other)
        self.assertFalse(other.step_maq_enabled)

    def test_http_rejects_unassigned_or_disabled_company(self):
        foreign = self.env['res.company'].create({'name': 'QA MAQ ajena', 'step_maq_enabled': True})
        self.authenticate(self.user.login, self.user.login)
        snapshot = self.url_open('/steps-maq/masters', timeout=150).json()
        for company_id in (foreign.id, 0, 'invalid'):
            response = self.url_open('/steps-maq/masters?company_id=%s' % company_id, timeout=45)
            self.assertEqual(response.status_code, 403)
        form = {'csrf_token': snapshot['csrf_token'],
                'payload': json.dumps(dict(self.payload(), company_id=foreign.id))}
        self.assertEqual(self.url_open('/steps-maq/sync', data=form, timeout=45).status_code, 403)
        self.company.step_maq_enabled = False
        self.assertEqual(self.url_open('/steps-maq/masters', timeout=45).status_code, 403)
        self.company.step_maq_enabled = True
        self.user.write({'groups_id': [Command.unlink(self.env.ref('step_maquinaria_movil.group_maq_operator').id)]})
        self.assertEqual(self.url_open('/steps-maq/masters', timeout=45).status_code, 403)

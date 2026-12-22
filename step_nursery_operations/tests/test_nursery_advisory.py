from contextlib import contextmanager

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryAdvisory(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, company = cls.env, cls.env.company
        company.step_nursery_company = True
        cls.operator_group = env.ref("step_nursery_operations.group_nursery_operator")
        manager = env.ref("step_nursery_operations.group_nursery_manager")
        users = env["res.users"].with_context(no_reset_password=True, tracking_disable=True)

        def user(role, group):
            return users.create({
                "name": "QA Asesoría %s" % role, "login": "qa-advisory-%s" % role,
                "company_id": company.id, "company_ids": [Command.set(company.ids)],
                "groups_id": [Command.set(group.ids)],
            })

        cls.issuer = user("emision", cls.operator_group)
        cls.worker = user("ejecucion", cls.operator_group)
        cls.approver = user("aprobacion", manager)
        cls.other_manager = user("otra-jefatura", manager)
        cls.outsider = user("agricultura", env.ref("base.group_user"))

        def employee(person):
            return person.employee_id or env["hr.employee"].create({
                "name": person.name, "company_id": company.id, "user_id": person.id,
            })

        cls.responsible, cls.validator = employee(cls.worker), employee(cls.approver)
        cls.advisor = env["res.partner"].create({"name": "QA Asesor externo"})
        cls.product = env["product.product"].create({
            "name": "QA Insumo recomendado", "is_storable": True, "is_bpa": True,
        })
        cls.documents = env["step.agriculture.advisory"].with_context(
            mail_notify_force_send=False, mail_create_nosubscribe=True,
        )
        # The native model resolves the advisory folio by company. Use a transactional test counter.
        env["ir.sequence"].create({
            "name": "QA Asesoría de vivero", "code": cls.documents._folio_sequence,
            "company_id": company.id, "prefix": "QA-ASE-", "implementation": "no_gap",
        })

    def _draft(self, **values):
        today = fields.Date.today()
        return self.documents.with_user(self.issuer).create({
            "step_nursery_company_id": self.env.company.id, "date": today, "fecha_a_ejecutar": today,
            "nombre_asesor_id": self.advisor.id, "responsable_de_ejecutar_id": self.responsible.id,
            "aprobador_id": self.validator.id, "descripcin": "Revisar riego de plantines",
            "instructions_html": "<p>Comprobar la humedad de los mesones y registrar el resultado.</p>",
            "line_ids": [Command.create({
                "name": "Humedad uniforme", "producto_agrcola_id": self.product.product_tmpl_id.id,
                "dosis_por_ha": "1 kg/ha",
            })],
            **values,
        })

    def _workorder(self):
        product, material = self.env["product.product"].create([
            {"name": name, "is_storable": True} for name in ("QA Plantín asesoría", "QA Semilla asesoría")
        ])
        center = self.env["mrp.workcenter"].create({"name": "QA Centro de asesoría", "company_id": self.env.company.id})
        bom = self.env["mrp.bom"].create({
            "product_tmpl_id": product.product_tmpl_id.id, "product_qty": 1,
            "bom_line_ids": [Command.create({"product_id": material.id, "product_qty": 1})],
            "operation_ids": [Command.create({"name": "Crecimiento", "workcenter_id": center.id})],
        })
        production = self.env["mrp.production"].create({
            "step_nursery_order": True, "product_id": product.id, "product_uom_id": product.uom_id.id,
            "product_qty": 10, "bom_id": bom.id, "company_id": self.env.company.id,
        })
        production.action_confirm()
        return production.workorder_ids.ensure_one()

    @contextmanager
    def _expect_rejection(self):
        with self.assertRaises(UserError) as caught, self.cr.savepoint():
            yield
        self.assertIsInstance(caught.exception, (AccessError, ValidationError))

    def _reject(self, operation, *args, **kwargs):
        with self._expect_rejection():
            operation(*args, **kwargs)

    def _assert_no_consumption(self):
        self.assertFalse(self.env["stock.move"].search_count([("product_id", "=", self.product.id)]))
        self.assertFalse(self.env["stock.move.line"].search_count([("product_id", "=", self.product.id)]))

    def test_done_with_evidence_workorder_and_report_without_consumption(self):
        order = self._workorder()
        components = order.production_id.move_raw_ids
        action = order.with_user(self.issuer).action_nursery_advisories()
        self.assertEqual(action["context"]["default_step_nursery_workorder_id"], order.id)
        self.assertEqual(action["context"]["default_step_nursery_company_id"], self.env.company.id)
        document = self._draft(step_nursery_workorder_id=order.id)
        self.assertEqual(document.state, "status1")
        self.assertNotIn(document.name, (False, "Nuevo", "/"))
        self.assertEqual(document.step_nursery_workorder_id, order)
        document.action_nursery_issue()
        self.assertEqual(document.state, "nursery_issued")
        self.assertEqual(document.step_nursery_issued_by, self.issuer)
        self.assertTrue(document.step_nursery_issued_at)
        self._assert_no_consumption()
        evidence = (b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42"
                    b"mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        execution = document.with_user(self.worker)
        execution.write({
            "step_nursery_result": "done", "step_nursery_feedback": "Humedad revisada, sin diferencias.",
            "step_nursery_evidence": evidence, "step_nursery_evidence_name": "revision.png",
        })
        execution.action_nursery_report()
        self.assertEqual(document.state, "status2")
        self.assertEqual(document.step_nursery_reported_by, self.worker)
        self.assertTrue(document.step_nursery_reported_at)
        self.assertGreaterEqual(document.step_nursery_reported_at, document.step_nursery_issued_at)
        review = document.with_user(self.approver)
        self.assertEqual(review.step_nursery_evidence, evidence)
        self.assertEqual(review.step_nursery_evidence_name, "revision.png")
        review.write({"step_nursery_validation_note": "Se confirma la revisión en terreno."})
        review.action_nursery_validate()
        self.assertEqual(document.state, "status3")
        self.assertEqual(document.step_nursery_validated_by, self.approver)
        self.assertTrue(document.step_nursery_validated_at)
        self.assertGreaterEqual(document.step_nursery_validated_at, document.step_nursery_reported_at)
        action = review.action_nursery_print()
        self.assertEqual(action["type"], "ir.actions.report")
        html, _ = review.env["ir.actions.report"]._render_qweb_html(action["report_name"], document.ids)
        self.assertIn(document.name.encode(), html)
        self.assertEqual(order.production_id.move_raw_ids, components)
        self._assert_no_consumption()
        self._reject(review.write, {"step_nursery_validation_note": "Cambiar el acta"})
        self._reject(execution.write, {"step_nursery_evidence": False})

    def test_not_done_needs_feedback_and_independent_validation_without_attachment(self):
        document = self._draft()
        self.assertFalse(document.step_nursery_workorder_id)
        document.action_nursery_issue()
        execution = document.with_user(self.worker)
        review = document.with_user(self.approver)
        self._reject(execution.action_nursery_report)
        self._reject(review.action_nursery_validate)
        self._reject(document.write, {"step_nursery_feedback": "No soy el responsable"})
        self._reject(review.write, {"step_nursery_result": "done"})
        self._reject(document.write, {"step_nursery_evidence_name": "archivo.png"})
        with self._expect_rejection():
            execution.write({"step_nursery_result": "not_done", "step_nursery_feedback": ""})
            execution.action_nursery_report()
        execution.write({"step_nursery_result": "not_done", "step_nursery_feedback": "Acceso al sector cerrado."})
        self._reject(document.action_nursery_report)
        execution.action_nursery_report()
        self.assertEqual(document.state, "nursery_not_done")
        self.assertFalse(execution.step_nursery_evidence)
        self._reject(execution.write, {"step_nursery_result": "done"})
        self._reject(execution.write, {"step_nursery_validation_note": "Autovalidación"})
        self._reject(review.action_nursery_validate)
        other = document.with_user(self.other_manager)
        self._reject(other.write, {"step_nursery_validation_note": "Validación ajena"})
        review.write({"step_nursery_validation_note": "Verificado el impedimento."})
        self._reject(other.action_nursery_validate)
        review.action_nursery_validate()
        self.assertEqual(document.state, "nursery_validated_no")
        self.assertEqual(document.step_nursery_result, "not_done")
        self.assertEqual(document.step_nursery_validated_by, self.approver)
        self._assert_no_consumption()

    def test_forged_states_and_line_edits_are_rejected(self):
        self._reject(self._draft, state="status3")
        self._reject(self._draft, step_nursery_issued_by=self.issuer.id)
        document = self._draft()
        self._reject(document.write, {"state": "nursery_issued"})
        self._reject(document.write, {"step_nursery_issued_at": fields.Datetime.now()})
        self._reject(document.line_ids.with_user(self.outsider).write, {"name": "Sin permisos de vivero"})
        self._reject(document.with_user(self.outsider).write, {"descripcin": "Cambio sin acceso"})
        self._reject(document.with_user(self.outsider).action_nursery_issue)
        document.line_ids.write({"name": "Revisión acordada"})
        document.action_nursery_issue()
        self._reject(document.write, {"state": "status2"})
        self._reject(document.write, {"step_nursery_company_id": False})
        self._reject(document.write, {"responsable_de_ejecutar_id": self.validator.id})
        self._reject(document.write, {"line_ids": [Command.create({"name": "Indicación posterior"})]})
        self._reject(document.line_ids.write, {"name": "Resultado cambiado"})
        self._reject(document.line_ids.write, {"advisory_id": False})
        self._reject(document.line_ids.unlink)
        self._reject(document.env["step.agriculture.advisory.line"].create,
                     {"advisory_id": document.id, "name": "Línea adjuntada por otra vía"})
        self.assertEqual(document.line_ids.name, "Revisión acordada")
        self.assertEqual(document.state, "nursery_issued")

    def test_roles_require_distinct_linked_employees_and_manager_permission(self):
        unlinked = self.env["hr.employee"].create({"name": "QA Sin usuario", "company_id": self.env.company.id})
        for person in (self.validator, unlinked):
            with self.subTest(person=person.id), self._expect_rejection():
                self._draft(responsable_de_ejecutar_id=person.id).action_nursery_issue()
        document = self._draft()
        document.action_nursery_issue()
        execution = document.with_user(self.worker)
        execution.write({"step_nursery_result": "done", "step_nursery_feedback": "Comprobado."})
        execution.action_nursery_report()
        review = document.with_user(self.approver)
        review.write({"step_nursery_validation_note": "Revisado antes del cambio de permisos."})
        self.approver.write({"groups_id": [Command.set(self.operator_group.ids)]})
        self._reject(review.action_nursery_validate)
        self.assertEqual(document.state, "status2")
        self.assertFalse(document.step_nursery_validated_at)

    def test_inactive_or_foreign_assignees_cannot_receive_an_advisory(self):
        other = self.env["res.company"].create({"name": "QA Otra empresa de asesoría"})
        foreign = self.env["res.users"].with_context(no_reset_password=True, tracking_disable=True).create({
            "name": "QA Responsable externo", "login": "qa-advisory-other-company",
            "company_id": other.id, "company_ids": [Command.set(other.ids)],
            "groups_id": [Command.set(self.operator_group.ids)],
        })
        employee = foreign.with_company(other).employee_id or self.env["hr.employee"].create({
            "name": foreign.name, "user_id": foreign.id, "company_id": other.id,
        })
        with self._expect_rejection():
            self._draft(responsable_de_ejecutar_id=employee.id).action_nursery_issue()
        document = self._draft()
        self.worker.active = False
        self._reject(document.action_nursery_issue)
        self.assertEqual(document.state, "status1")

    def test_agricultural_advisory_keeps_its_original_workflow(self):
        ordinary = self.documents.with_user(self.outsider).create({
            "step_nursery_company_id": False,
            "descripcin": "Asesoría agrícola sin vínculo de vivero",
            "line_ids": [Command.create({"name": "Indicación agrícola"})],
        })
        self.assertFalse(ordinary.step_nursery_company_id)
        ordinary.write({"state": "status2"})
        ordinary.line_ids.write({"name": "Indicación agrícola actualizada"})
        self.assertEqual(ordinary.state, "status2")
        self.assertEqual(ordinary.line_ids.name, "Indicación agrícola actualizada")

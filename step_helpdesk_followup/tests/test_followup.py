from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestHelpdeskFollowup(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, company = cls.env, cls.env.company

        def user(login, role="user"):
            return new_test_user(
                env, login="qa-followup-" + login, groups="base.group_user,helpdesk.group_helpdesk_" + role,
                company_id=company.id, company_ids=[Command.set(company.ids)],
            )

        cls.agent = user("agent")
        cls.colleague = user("colleague")
        cls.manager = user("manager", "manager")
        cls.team = env["helpdesk.team"].with_context(tracking_disable=True).create({
            "name": "QA Seguimiento de soporte", "company_id": company.id,
            "member_ids": [Command.set((cls.agent | cls.colleague | cls.manager).ids)],
        })
        cls.open_stage, cls.closed_stage = env["helpdesk.stage"].create([
            {"name": name, "fold": closed, "team_ids": [Command.link(cls.team.id)]}
            for name, closed in [("QA En atención", False), ("QA Cerrado", True)]
        ])
        cls.tickets = env["helpdesk.ticket"].with_user(cls.manager).with_context(
            mail_create_nosubscribe=True, mail_notify_force_send=False, mail_auto_subscribe_no_notify=True,
        )

    def _values(self, **values):
        return {
            "name": "QA Seguimiento de incidencia", "team_id": self.team.id, "stage_id": self.open_stage.id,
            "user_id": self.agent.id, "steps_intake": "portal", "steps_impact": "other", **values,
        }

    def _ticket(self, **values):
        return self.tickets.create(self._values(**values))

    def _wizard(self, ticket, user, kind="response", **values):
        return self.env["steps.helpdesk.confirm"].with_user(user).with_context(mail_notify_force_send=False).create({
            "ticket_id": ticket.id, "kind": kind, "channel": "phone",
            "evidence": "El solicitante confirmó la recepción de la llamada.", **values,
        })

    def _confirm(self, *args, **kwargs):
        self._wizard(*args, **kwargs).action_confirm()

    def _reject(self, operation, *args, **kwargs):
        with self.assertRaises(UserError), self.cr.savepoint():
            operation(*args, **kwargs)

    def test_intake_impact_and_review_on_batch_creation_and_changes(self):
        cases = [("phone", "billing"), ("portal", "outage"), ("whatsapp", "other"), ("email", "improvement")]
        tickets = self.tickets.create([
            self._values(steps_intake=channel, steps_impact=impact, priority="1") for channel, impact in cases
        ])
        for ticket, (channel, impact) in zip(tickets, cases):
            self.assertEqual((ticket.steps_intake, ticket.steps_impact), (channel, impact))
            self.assertEqual(ticket.priority, "3" if impact in ("billing", "outage") else "1")
        for ticket, impact in zip(tickets[2:], ("billing", "outage")):
            ticket.write({"steps_impact": impact, "steps_review_requested": True})
            self.assertEqual(ticket.priority, "3")
            self._reject(ticket.write, {"priority": "1"})
            self.assertTrue(ticket.steps_review_requested)
            self.assertFalse(ticket.steps_response_at)
            self.assertFalse(ticket.steps_resolution_at)

    def test_chatter_and_automatic_acknowledgment_do_not_confirm_response(self):
        ticket = self._ticket(steps_intake="email")
        ticket.message_post(body="Acuse automático de recepción.", message_type="notification", subtype_xmlid="mail.mt_note")
        # A public comment can also be posted via automation under an agent's account.
        ticket.with_user(self.agent).message_post(
            body="Su caso ha ingresado a soporte.", message_type="comment", subtype_xmlid="mail.mt_comment",
        )
        self.assertFalse(ticket.steps_response_at)
        self.assertFalse(ticket.steps_response_user_id)
        self.assertFalse(ticket.steps_response_channel)
        self.assertFalse(ticket.steps_response_evidence)
        self.assertFalse(ticket.steps_resolution_at)
        before = fields.Datetime.now()
        wizard = self._wizard(ticket, self.agent)
        self.assertGreaterEqual(wizard.occurred_at, before)
        self.assertLessEqual(wizard.occurred_at, fields.Datetime.now())
        self.assertFalse(ticket.steps_response_at)

    def test_responsibility_checked_at_confirmation_and_manager_requires_assignment(self):
        ticket = self._ticket(user_id=False)
        self.assertFalse(ticket.user_id)
        at = ticket.create_date + timedelta(minutes=5)
        with patch.object(fields.Datetime, "now", return_value=at + timedelta(minutes=10)):
            for user in (self.agent, self.manager):
                self._reject(self._confirm, ticket, user, occurred_at=at)
            ticket.write({"user_id": self.agent.id})
            self._reject(self._confirm, ticket, self.colleague, occurred_at=at)
            pending = self._wizard(ticket, self.agent, occurred_at=at)
            ticket.write({"user_id": self.colleague.id})
            self._reject(pending.action_confirm)
            self.assertFalse(ticket.steps_response_user_id)
            self._confirm(ticket, self.manager, channel="whatsapp", occurred_at=at)
            self.assertEqual(ticket.steps_response_user_id, self.manager)
            self.assertEqual(ticket.steps_response_channel, "whatsapp")
            self.assertEqual(ticket.user_id, self.colleague)
            self._reject(self._confirm, ticket, self.agent, "resolution", occurred_at=at + timedelta(minutes=2))
            self.assertFalse(ticket.steps_resolution_at)

    def test_evidence_and_chronology_for_both_milestones(self):
        ticket = self._ticket()
        created = ticket.create_date.replace(microsecond=0)
        response, now = created + timedelta(minutes=20), created + timedelta(hours=1)
        with patch.object(fields.Datetime, "now", return_value=now):
            self._reject(self._confirm, ticket, self.agent, "resolution", occurred_at=response)
            for instant in (created - timedelta(seconds=1), now + timedelta(seconds=1)):
                self._reject(self._confirm, ticket, self.agent, occurred_at=instant)
            self._reject(self._confirm, ticket, self.agent, evidence="  \n\t ", occurred_at=response)
            self.assertFalse(ticket.steps_response_at)
            self._confirm(ticket, self.agent, occurred_at=response, channel="email")
            for instant in (response - timedelta(seconds=1), now + timedelta(seconds=1)):
                self._reject(self._confirm, ticket, self.agent, "resolution", occurred_at=instant)
            self._reject(self._confirm, ticket, self.agent, "resolution", evidence="  ", occurred_at=now)
            self.assertFalse(ticket.steps_resolution_at)
            self.assertEqual(ticket.steps_response_at, response)
            self.assertEqual(ticket.stage_id, self.open_stage)

    def test_close_and_reopen_retains_original_response_and_requires_new_resolution(self):
        ticket = self._ticket(steps_intake="whatsapp")
        created = ticket.create_date.replace(microsecond=0)
        response = created + timedelta(minutes=5)
        resolution = created + timedelta(minutes=45)
        later = created + timedelta(hours=2)
        answer = "Confirmación telefónica de los pasos a seguir."
        fix = "El solicitante comprobó la corrección."
        with patch.object(fields.Datetime, "now", return_value=later):
            self._confirm(ticket, self.agent, occurred_at=response, evidence=answer, channel="phone")
            self.assertEqual(ticket.stage_id, self.open_stage)
            self._reject(self._confirm, ticket, self.manager, occurred_at=resolution, channel="email")
            self._confirm(ticket, self.manager, "resolution", occurred_at=resolution, evidence=fix, channel="portal")
            self._reject(self._confirm, ticket, self.agent, "resolution", occurred_at=later)
            self.assertEqual(ticket.steps_resolution_at, resolution)
            self.assertEqual(ticket.steps_resolution_user_id, self.manager)
            self.assertEqual(ticket.steps_resolution_evidence, fix)
            self.assertEqual(ticket.stage_id, self.open_stage)
            self.assertFalse(ticket.close_date)
            ticket.write({"stage_id": self.closed_stage.id})
            self.assertTrue(ticket.stage_id.fold)
            self.assertEqual(ticket.steps_resolution_at, resolution)
            ticket.write({"stage_id": self.open_stage.id})
            self.assertFalse(ticket.steps_resolution_at)
            self.assertFalse(ticket.steps_resolution_user_id)
            self.assertFalse(ticket.steps_resolution_evidence)
            self.assertEqual(ticket.steps_intake, "whatsapp")
            self.assertEqual(ticket.steps_response_at, response)
            self.assertEqual(ticket.steps_response_user_id, self.agent)
            self.assertEqual(ticket.steps_response_channel, "phone")
            self.assertEqual(ticket.steps_response_evidence, answer)
            self.assertTrue(ticket.steps_review_requested)
            self.assertFalse(ticket.steps_resolution_delay)
            self.assertEqual(ticket.steps_response_delay, "5 min")
            history = ticket.message_ids.filtered(lambda msg: fix in (msg.body or ""))
            self.assertTrue(history)
            self.assertTrue(all(msg.subtype_id.internal for msg in history))
            self._reject(self._confirm, ticket, self.agent, "resolution", occurred_at=later)
            ticket.write({"steps_review_requested": False})
            self.assertEqual(ticket.steps_reopened_at, later)
            self._reject(self._confirm, ticket, self.agent, "resolution", occurred_at=resolution)
            self._reject(self._confirm, ticket, self.agent, occurred_at=later)
            self._confirm(ticket, self.agent, "resolution", occurred_at=later, evidence="Retest aprobado.")
            self.assertEqual(ticket.steps_resolution_user_id, self.agent)
            self.assertEqual(ticket.steps_resolution_delay, "2 h 00 min")
            self.assertEqual(ticket.steps_response_at, response)
            self.assertEqual(ticket.stage_id, self.open_stage)

    def test_altering_audit_fields_directly_is_rejected_even_for_manager(self):
        ticket = self._ticket()
        stamp = ticket.create_date.replace(microsecond=0) + timedelta(minutes=1)
        protected = {
            "steps_reopened_at": stamp,
            "steps_response_at": stamp, "steps_response_user_id": self.manager.id,
            "steps_response_channel": "portal", "steps_response_evidence": "Respuesta manual",
            "steps_resolution_at": stamp, "steps_resolution_user_id": self.manager.id,
            "steps_resolution_evidence": "Resolución manual",
        }
        with patch.object(fields.Datetime, "now", return_value=stamp + timedelta(hours=1)):
            for field, value in protected.items():
                with self.subTest(field=field):
                    self._reject(self._ticket, **{field: value})
                    self._reject(ticket.write, {field: value})
                    self.assertFalse(ticket[field])
            self._confirm(ticket, self.agent, occurred_at=stamp)
            self._confirm(ticket, self.agent, "resolution", occurred_at=stamp + timedelta(minutes=10))
            self._reject(ticket.write, {key: False for key in protected})
            self.assertEqual(ticket.steps_response_user_id, self.agent)
            self.assertEqual(ticket.steps_resolution_user_id, self.agent)

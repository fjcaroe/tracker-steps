from odoo import Command
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestNurseryOfflineHttp(HttpCase):
    def test_shell_and_authenticated_session(self):
        shell = self.url_open("/nursery-offline/")
        self.assertEqual(shell.status_code, 200)
        self.assertIn("Bitácora de vivero", shell.text)
        self.assertIn('id="seeds-used"', shell.text)
        worker = self.url_open("/nursery-offline/sw.js")
        self.assertEqual(worker.status_code, 200)
        self.assertIn("steps-nursery-shell-v4", worker.text)
        manifest = self.url_open("/nursery-offline/assets/manifest.webmanifest", timeout=90)
        self.assertEqual(manifest.status_code, 200)
        self.assertEqual(manifest.headers["Content-Type"], "application/manifest+json")
        self.assertEqual(manifest.json()["display"], "standalone")
        for item in manifest.json()["icons"]:
            icon = self.url_open(item["src"], timeout=90)
            self.assertEqual(icon.status_code, 200)
            self.assertTrue(icon.content.startswith(b"\x89PNG"))
        app = self.url_open("/nursery-offline/assets/app.js", timeout=90)
        self.assertEqual(app.status_code, 200)
        self.assertIn("workorder_component", app.text)
        self.assertIn("seeds_used", app.text)
        login = "qa-nursery-offline-http"
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "QA Bitácora", "login": login, "password": login,
            "company_id": self.env.company.id, "company_ids": [Command.set(self.env.company.ids)],
            "groups_id": [Command.set(self.env.ref("step_nursery_operations.group_nursery_operator").ids)],
        })
        self.authenticate(login, login)
        session = self.url_open("/nursery-offline/session")
        self.assertEqual(session.status_code, 200)
        profile = session.json()
        self.assertEqual(profile["uid"], user.id)
        self.assertEqual(profile["companies"][0]["id"], self.env.company.id)
        self.assertIn("no-store", session.headers["Cache-Control"])
        catalog = self.url_open(f"/nursery-offline/catalog/{self.env.company.id}", timeout=90)
        self.assertEqual(catalog.status_code, 200, catalog.text[:500])
        self.assertIn("no-store", catalog.headers["Cache-Control"])
        self.assertEqual(set(catalog.json()), {"orders", "employees", "trays", "losses"})
        foreign = self.url_open("/nursery-offline/orders/2147483647", timeout=90)
        self.assertEqual(foreign.status_code, 403)
        wrong_actor = self.url_open("/nursery-offline/sync", timeout=40, data={
            "csrf_token": profile["csrf"], "uid": user.id + 1, "company": self.env.company.id, "batch": "[]",
        })
        self.assertEqual(wrong_actor.status_code, 403)

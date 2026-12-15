import json

from psycopg2 import errors

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request


class StepsMaq(http.Controller):
    @http.route("/steps-maq", type="http", auth="user", methods=["GET"])
    def app(self, company_id=None):
        company = self._require_operator(company_id)
        return request.redirect("/step_maquinaria_movil/static/app/index.html?company_id=%s" % company.id)

    @http.route("/steps-maq/masters", type="http", auth="user", methods=["GET"])
    def masters(self, company_id=None):
        self._require_operator(company_id)
        env = request.env
        company = env.company
        orders = env["mrp.production"].search([
            ("company_id", "=", company.id), ("state", "not in", ["done", "cancel"]),
        ], order="date_start desc, id desc")
        workorders = env["mrp.workorder"].search([
            ("production_id", "in", orders.ids), ("state", "!=", "cancel"),
        ])
        vehicles = env["fleet.vehicle"].search([
            ("company_id", "=", company.id), ("es_maquina", "=", True),
        ])
        rates = {vehicle: vehicle._step_maq_hourly_fuel() for vehicle in vehicles}
        return self._json({
            "user_id": env.user.id, "company_id": company.id, "company_name": company.name,
            "csrf_token": request.csrf_token(),
            "today": str(fields.Date.context_today(env["step.hrs.machinery"])),
            "machines": [{"id": vehicle.id, "name": vehicle.display_name,
                          "tankLitres": vehicle.step_maq_tank_litres if vehicle.step_maq_last_tank_line_id else None,
                          "litresPerHour": rate} for vehicle, rate in rates.items() if rate > 0],
            "operators": self._items(env["step.hrs.machinery"]._step_maq_operators()),
            "labors": self._items(env["step.labor"].search([
                ("company_id", "=", company.id), ("es_maquina", "=", True),
            ])),
            "productions": self._items(orders),
            "workorders": [{"id": work.id, "name": work.display_name, "productionId": work.production_id.id}
                           for work in workorders],
        })

    @http.route("/steps-maq/sync", type="http", auth="user", methods=["POST"])
    def sync(self, payload=""):
        if len(payload) > 4096:
            return self._json({"error": "El registro supera el tamaño permitido."}, 400)
        try:
            data = json.loads(payload)
            self._require_operator(data.get("company_id") if isinstance(data, dict) else None)
            with request.env.cr.savepoint():
                order = request.env["step.hrs.machinery"]._step_maq_create_entry(data)
        except AccessError as exc:
            return self._json({"error": str(exc)}, 403)
        except (UserError, ValueError) as exc:
            return self._json({"error": str(exc)}, 422)
        except errors.UniqueViolation as exc:
            if exc.diag.constraint_name != "step_hrs_machinery_step_maq_uuid_unique":
                raise
            return self._json({"error": "El registro se está recibiendo. Vuelva a sincronizar."}, 409)
        return self._json({"id": order.id, "name": order.display_name})

    @staticmethod
    def _items(records):
        return [{"id": record.id, "name": record.display_name} for record in records]

    @staticmethod
    def _json(payload, status=200):
        return request.make_json_response(payload, status=status, headers=[("Cache-Control", "no-store")])

    @staticmethod
    def _require_operator(company_id=None):
        user = request.env.user
        if not user.has_group("step_maquinaria_movil.group_maq_operator"):
            raise AccessError("Steps MAQ no está habilitado para este usuario y empresa.")
        # A website request starts in the user's main company, which can differ
        # from the company already authorized for the machinery application.
        companies = user.company_ids.filtered("step_maq_enabled")
        if company_id is not None:
            try:
                ident = int(company_id)
                if isinstance(company_id, bool) or str(ident) != str(company_id):
                    raise ValueError()
            except (TypeError, ValueError):
                raise AccessError("Seleccione una compañía habilitada para Steps MAQ.") from None
            company = companies.filtered(lambda candidate: candidate.id == ident)
        elif request.env.company in companies:
            company = request.env.company
        elif len(companies) == 1:
            company = companies
        else:
            raise AccessError("Seleccione una compañía habilitada para Steps MAQ desde su enlace de acceso.")
        if not company:
            raise AccessError("Steps MAQ no está habilitado para este usuario y empresa.")
        request.update_context(allowed_company_ids=company.ids)
        return company

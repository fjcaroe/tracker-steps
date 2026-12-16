from odoo import SUPERUSER_ID, api


CONTROL_VARIABLES = (
    ("receipt", "Recepción de semillas: germinación y pureza", ("Germinación", "Pureza varietal")),
    ("production", "Emergencia, uniformidad y vigor", ("Emergencia", "Uniformidad", "Vigor")),
    ("dispatch", "Liberación para despacho: viabilidad, altura y sanidad",
     ("Altura", "Sanidad", "Plantas viables")),
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    variables = env["step.nursery.quality.variable"].with_context(active_test=False)
    assignments = env["step.nursery.quality.point.variable"]
    for company in env["res.company"].search([("step_nursery_company", "=", True)]):
        for stage, title, names in CONTROL_VARIABLES:
            point = env["quality.point"].search([("company_id", "=", company.id), ("title", "=", title)])
            for name in names:
                identity = {"name": name, "company_id": company.id, "control_stage": stage}
                domain = [(field, "=", value) for field, value in identity.items()]
                variable = variables.search(domain) or variables.create(identity)
                if len(point) == 1 and variable.active and not assignments.search_count([
                        ("point_id", "=", point.id), ("variable_id", "=", variable.id)], limit=1):
                    assignments.create({"point_id": point.id, "variable_id": variable.id})

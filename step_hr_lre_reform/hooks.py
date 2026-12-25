from odoo import Command


def post_init_hook(env):
    """Keep both ordinary menu entries on the certified official download."""
    menu = env.ref("l10n_cl_simpledigital_payroll.menu_hr_payroll_libro_remuneraciones")
    steps = env.ref("step_hr_remuneration_book.menu_hr_payroll_libro_remuneraciones_steps")
    menu.write({"action": f"{steps.action._name},{steps.action.id}", "groups_id": [Command.set(steps.groups_id.ids)]})

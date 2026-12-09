from odoo import _
from odoo.exceptions import UserError

from . import parameters


def pre_init_hook(env):
    env.cr.execute("SELECT to_regclass('public.previred_indicator')")
    if env.cr.fetchone()[0]:
        raise UserError(_("Conserva el maestro Previred existente de esta base."))

from .hooks import migrate_contractor_form
from . import models
from . import dashboard
from . import costing
from . import contractors
from . import usd_costing


def post_init_hook(env):
    migrate_contractor_form(env)

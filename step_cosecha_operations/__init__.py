from .hooks import migrate_contractor_form
from . import models
from . import dashboard
from . import costing
from . import contractors
from . import usd_costing
from . import activity_costs
from . import machinery_costs
from . import harvest_report


def post_init_hook(env):
    migrate_contractor_form(env)

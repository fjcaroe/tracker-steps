from . import project


def post_init_hook(env):
    mining = env.ref("step_mining_logistics.menu_mining_root", raise_if_not_found=False)
    if mining:
        env.ref("step_mining_project_budget.menu_mining").active = False
        env.ref("step_mining_project_budget.menu_projects").parent_id = mining
        env.ref("step_mining_project_budget.menu_configuration").parent_id = mining

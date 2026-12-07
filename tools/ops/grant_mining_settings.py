#!/usr/bin/env python3
"""Grant native Settings access to a 2FA-enrolled user of MINERIA_T288."""

import configparser
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from migrate_mining_to_community import COMMUNITY, LIVE, LIVE_CONFIG, config, dump, installed, isolated
from provision_mining_logistics import LOCK, ODOO_USER, ROOT, pg, run


CHECK = '''
from odoo import Command
from lxml import etree

assert env.cr.dbname == database
assert not env['ir.module.module'].search_count([('license', '=', 'OEEL-1'), ('state', 'in', ('installed', 'to install', 'to upgrade', 'to remove'))])
company = env.ref('base.main_company')
assert company.name == 'Prototipo minero T288'
users = env['res.users'].with_context(active_test=False, tracking_disable=True, no_reset_password=True)
reviewer = users.search([('login', '=ilike', login)])
reviewer.ensure_one()
assert reviewer.active and reviewer.company_ids == company and not reviewer.share
assert reviewer.totp_enabled, 'The requested account needs an enrolled authenticator'
permission = env.ref('base.group_system')

def other_rights():
    env.flush_all()
    env.cr.execute('SELECT uid, gid FROM res_groups_users_rel WHERE uid <> %s ORDER BY uid, gid', [reviewer.id])
    return env.cr.fetchall()

def identity():
    env.flush_all()
    env.cr.execute('SELECT password, totp_secret, company_id, login FROM res_users WHERE id=%s', [reviewer.id])
    return env.cr.fetchone()

def deliveries():
    env.flush_all()
    env.cr.execute('SELECT (SELECT count(*) FROM mail_mail), (SELECT count(*) FROM mail_notification)')
    return env.cr.fetchone()

assert not env['ir.cron'].search_count([('active', '=', True)])
assert not env['ir.mail_server'].search_count([('active', '=', True)])
original_groups = set(reviewer.groups_id.ids)
original_rights = other_rights()
original_identity = identity()
original_deliveries = deliveries()
before = reviewer.has_group('base.group_system')
reviewer.write({'groups_id': [Command.link(permission.id)]})
assert reviewer.has_group('base.group_system')
assert original_groups <= set(reviewer.groups_id.ids)
assert original_rights == other_rights() and original_identity == identity()
ops = env(user=reviewer, su=False, context=dict(env.context, allowed_company_ids=company.ids))
action = env.ref('base_setup.action_general_configuration')
settings_view = env.ref('base_setup.res_config_settings_view_form')
menus = ops['ir.ui.menu'].search([('action', '=', 'ir.actions.act_window,%s' % action.id)])
assert any(m.id in ops['ir.ui.menu']._visible_menu_ids() for m in menus)
settings = ops['res.config.settings']
form = settings.get_view(view_id=settings_view.id, view_type='form')
assert etree.fromstring(form['arch'].encode()).xpath('//app')
# Open the native settings action and initialize its form only in the restored copy.
if exercise:
    with env.cr.savepoint():
        # Odoo's configuration values can depend on every installed application.
        wizard = settings.create({})
        wizard.get_values()
        assert wizard.exists()
    env.cr.rollback()
else:
    assert original_deliveries == deliveries()
    env.cr.commit()
    env.registry.signal_changes()
print('SETTINGS_OK ' + json.dumps({'user_id': reviewer.id, 'view': settings_view.id,
      'action': action.id, 'already_admin': before, 'totp': True}))
'''


def verify(stage, cfg, database, login, exercise):
    mode = "copy" if exercise else "live"
    payload = f"import json\ndatabase={database!r}\nlogin={login!r}\nexercise={exercise!r}\n" + CHECK
    log = stage / f"{mode}.log"
    isolated(COMMUNITY, cfg, f"t291-settings-{mode}-{stage.name}", log, "shell",
             "-d", database, "--no-http", "--log-level=error", payload=payload)
    lines = [line.removeprefix("SETTINGS_OK ") for line in log.read_text().splitlines()
             if line.startswith("SETTINGS_OK ")]
    result, = map(json.loads, lines)
    return result


def main():
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    request = json.load(sys.stdin)
    assert set(request) == {"login"} and "@" in request["login"]
    os.umask(0o077)
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stage = ROOT / f"settings-t291-{suffix}"
        stage.mkdir(mode=0o711)
        stage.chmod(0o711)
        settings = configparser.ConfigParser(interpolation=None)
        settings.read(LIVE_CONFIG)
        options = settings["options"]
        assert options["db_name"] == LIVE and options["dbfilter"] == f"^{LIVE}$"
        versions = installed(LIVE)
        assert versions["base_setup"] and all(v[1] != "OEEL-1" for v in versions.values())
        shutil.copy2(LIVE_CONFIG, stage / "before.conf")
        (stage / "before.conf").chmod(0o600)
        backup = stage / "before.dump"
        dump(LIVE, backup)
        backup_files = stage / "filestore"
        shutil.copytree(Path(options["data_dir"]) / "filestore" / LIVE, backup_files)
        database = f"MINERIA_SETTINGS_{suffix.upper()}"
        pg("createdb", "-O", ODOO_USER, database)
        try:
            with backup.open("rb") as stream:
                pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
            assert installed(database) == versions
            directory = stage / "qa"
            files = directory / "filestore" / database
            shutil.copytree(backup_files, files)
            run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", directory)
            cfg = directory / "odoo.conf"
            config(cfg, directory, database, 8136, options["addons_path"])
            copy = verify(stage, cfg, database, request["login"], True)
        finally:
            pg("dropdb", database)
        live = verify(stage, LIVE_CONFIG, LIVE, request["login"], False)
        assert copy == live and installed(LIVE) == versions
        record = {"copy": copy, "live": live, "base_setup": versions["base_setup"][0],
                  "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        (stage / "verified.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        print("T291_SETTINGS_GRANTED", stage, json.dumps(record), flush=True)


if __name__ == "__main__":
    main()

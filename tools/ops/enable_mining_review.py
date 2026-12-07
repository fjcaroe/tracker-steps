"""Enable authenticated HTTPS review of the isolated T288 Development prototype."""

import configparser
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import urlopen

from provision_mining_logistics import (
    DATABASES, LOCK, ODOO_USER, PG, ROOT, odoo_command, owned_dir, pg, run,
)


HOST = "mineria-dev.stepsapp.cl"
URL = f"https://{HOST}"
LIVE_DB = DATABASES["publish"]
CONFIG = ROOT / "publish" / "odoo.conf"
SITE = Path("/etc/nginx/sites-enabled") / HOST
CERT = Path("/etc/letsencrypt/live") / HOST
LANDING = Path("/etc/nginx/snippets/mineria-dev-landing.conf")
DATABASE_LOCATION = "    location ^~ /web/database { return 404; }"
HTTP = f"""
server {{
    listen 80;
    listen [::]:80;
    server_name {HOST};
    location ^~ /.well-known/acme-challenge/ {{
        root /var/www/letsencrypt;
        try_files $uri =404;
    }}
    location / {{ return 308 {URL}$request_uri; }}
}}
"""
HTTPS = f"""
server {{
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name {HOST};
    ssl_certificate {CERT}/fullchain.pem;
    ssl_certificate_key {CERT}/privkey.pem;
    include /etc/letsencrypt/options-ssl-nginx.conf;
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;
    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Robots-Tag "noindex, nofollow" always;
    location ^~ /web/database {{ return 404; }}
    location ^~ /xmlrpc {{ return 404; }}
    location = /jsonrpc {{ return 404; }}
    location / {{
        proxy_pass http://127.0.0.1:8108;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_cookie_path / "/; Secure; SameSite=Lax";
        proxy_read_timeout 120s;
    }}
}}
"""

ACCOUNT = """
from odoo import Command
from odoo.exceptions import UserError

company = env.ref('base.main_company')
assert company.name == 'Prototipo minero T288'
assert not env['ir.cron'].search_count([('active', '=', True)])
assert not env['ir.mail_server'].search_count([('active', '=', True)])
version = env['ir.module.module'].search([('name', '=', 'step_mining_logistics'),
                                          ('state', '=', 'installed')]).latest_version
assert version in ('18.0.1.0.0', '18.0.1.1.0', '18.0.1.2.0', '18.0.1.3.0')
def deliveries():
    env.cr.execute('SELECT (SELECT count(*) FROM mail_mail), (SELECT count(*) FROM mail_notification)')
    return env.cr.fetchone()
before = deliveries()
users = env['res.users'].with_context(active_test=False, no_reset_password=True, tracking_disable=True,
    mail_create_nosubscribe=True, mail_auto_subscribe_no_notify=True, mail_notify_force_send=False)
reviewer = users.search([('login', '=ilike', request['login'])])
assert len(reviewer) <= 1
groups = ('base.group_user', 'purchase.group_purchase_user', 'stock.group_stock_user',
          'stock.group_stock_multi_locations')
if not reviewer:
    reviewer = users.create({
        'name': request['name'], 'login': request['login'], 'email': request['login'],
        'password': request['password'], 'lang': 'es_CL', 'tz': 'America/Santiago',
        'company_id': company.id, 'company_ids': [Command.set(company.ids)],
        'groups_id': [Command.set([env.ref(group).id for group in groups])],
    })
assert reviewer.active and reviewer.company_ids == company
assert all(reviewer.has_group(group) for group in groups)
assert not reviewer.has_group('base.group_system') and not reviewer.has_group('base.group_erp_manager')
assert reviewer.with_user(reviewer)._check_credentials(
    {'type': 'password', 'password': request['password']}, {'interactive': True}
)['uid'] == reviewer.id
business = env(user=reviewer, su=False, context=dict(env.context, allowed_company_ids=company.ids))
menu = env.ref('stock.menu_stock_root')
assert menu.id in business['ir.ui.menu']._visible_menu_ids()
kind = business['stock.picking.type'].search([('mining_maintenance_dispatch', '=', True)])
assert len(kind) == 1
picking = business['stock.picking'].with_context(default_picking_type_id=kind.id)
form_id = env.ref('stock.view_picking_form').id
assert 'mining_maintenance_request_id' in picking.get_views([(form_id, 'form')])['views']['form']['arch']
equipment = env['maintenance.equipment'].search([
    ('name', '=', 'Equipo piloto DEMO-01'), ('company_id', '=', company.id),
])
assert len(equipment) == 1
if reviewer.partner_id not in equipment.message_partner_ids:
    equipment.with_context(mail_auto_subscribe_no_notify=True, mail_notify_force_send=False).message_subscribe(
        partner_ids=reviewer.partner_id.ids,
    )
equipment = equipment.with_env(business)
assert equipment.read(['name'])[0]['name'] == 'Equipo piloto DEMO-01'
assert deliveries() == before
if exercise:
    from runpy import run_path
    functions = run_path(sample_path)
    product = business['product.product'].search([('default_code', '=', '000-T288-01')])
    quant = business['stock.quant']
    previous = quant._get_available_quantity(product, kind.default_location_dest_id)
    order_line = {'product_id': product.id, 'product_qty': 3, 'price_unit': 100}
    vendor = business['res.partner'].search([('name', '=', 'Proveedor ficticio T288')])
    order = business['purchase.order'].create({'partner_id': vendor.id, 'order_line': [Command.create(order_line)]})
    order.button_confirm()
    functions['complete'](order.picking_ids, 3)
    issue = functions['transfer'](picking, kind, product, 1)
    try:
        with env.cr.savepoint():
            functions['complete'](issue, 1)
    except UserError as error:
        assert 'misma compañía' in str(error)
    else:
        raise AssertionError('Salida sin solicitud')
    issue.mining_maintenance_request_id = business['maintenance.request'].create({
        'name': 'Revisión T288 en copia', 'equipment_id': equipment.id, 'company_id': company.id,
    })
    functions['complete'](issue, 1)
    assert issue.state == 'done'
    assert quant._get_available_quantity(product, kind.default_location_dest_id) == previous + 1
    env.cr.rollback()
else:
    parameters = env['ir.config_parameter']
    parameters.set_param('web.base.url', review_url)
    parameters.set_param('web.base.url.freeze', 'True')
    env.cr.commit()
    env.registry.signal_changes()
print('REVIEW ' + json.dumps({
    'uid': reviewer.id, 'version': version, 'form': form_id, 'operation': kind.id,
    'action': env.ref('stock.action_picking_tree_all').id, 'company': company.id,
}))
"""


def reload_nginx(contents):
    previous = SITE.read_text() if SITE.exists() else None
    SITE.write_text(contents)
    try:
        run("nginx", "-t")
        run("systemctl", "reload", "nginx")
    except subprocess.CalledProcessError:
        if previous is None:
            SITE.unlink()
        else:
            SITE.write_text(previous)
        raise


def enable_https():
    vhost = HTTP + HTTPS
    with_landing = vhost.replace(DATABASE_LOCATION, f"    include {LANDING};\n{DATABASE_LOCATION}")
    previous = SITE.read_text() if SITE.exists() else None
    if previous is not None and previous not in (HTTP, vhost, with_landing):
        raise RuntimeError("Ya hay una configuración ajena para el dominio")
    if previous == with_landing and not LANDING.is_file():
        raise RuntimeError("Falta el archivo activo de la portada")
    if not (CERT / "fullchain.pem").is_file():
        reload_nginx(HTTP)
        run("certbot", "certonly", "--non-interactive", "--agree-tos",
            "--register-unsafely-without-email", "--webroot", "-w", "/var/www/letsencrypt",
            "--deploy-hook", "/usr/bin/systemctl reload nginx", "--cert-name", HOST, "-d", HOST)
    reload_nginx(with_landing if previous == with_landing else vhost)
    with urlopen(URL + "/web/login", timeout=15) as response:
        assert response.geturl().startswith(URL) and b'name="password"' in response.read()


def configure_account(config_path, database, request, exercise):
    command = odoo_command(config_path)
    shell = command[:2] + ["shell"] + command[2:]
    payload = (
        f"import json\nrequest={request!r}\nexercise={exercise!r}\n"
        f"sample_path={str(Path(__file__).with_name('mining_logistics_sample.py'))!r}\n"
        f"review_url={URL!r}\n" + ACCOUNT
    )
    result = subprocess.run(
        ["runuser", "-u", ODOO_USER, "--", *shell, "--no-http", "-d", database,
         "--log-level=error"], input=payload, capture_output=True, text=True,
    )
    proof = [line for line in result.stdout.splitlines() if line.startswith("REVIEW ")]
    if result.returncode or len(proof) != 1:
        # Error output may include interpolated input. Report only the failing frame and exception class.
        frames = [line.strip() for line in result.stderr.splitlines() if 'File "<string>", line ' in line]
        exceptions = [line.split(":", 1)[0] for line in result.stderr.splitlines()
                      if line and not line[0].isspace() and "Error:" in line]
        raise RuntimeError(f"Revisión fallida ({database}): {frames[-1:]}, {exceptions[-1:]}")
    return json.loads(proof[0].removeprefix("REVIEW "))


def certify(backup, stage, request, suffix):
    database = f"MINERIA_T288_ACCESS_{suffix}"
    pg("createdb", "-O", ODOO_USER, database)
    try:
        with backup.open("rb") as stream:
            pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
        directory = stage / "copy"
        owned_dir(directory, ODOO_USER)
        filestore = directory / "filestore" / database
        shutil.copytree(ROOT / "publish" / "filestore" / LIVE_DB, filestore)
        run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", directory)
        config = configparser.ConfigParser(interpolation=None)
        config.read(CONFIG)
        config["options"].update(db_name=database, dbfilter=f"^{database}$",
                                 data_dir=str(directory), http_enable="False")
        config_path = directory / "odoo.conf"
        with config_path.open("x") as stream:
            config.write(stream)
        shutil.chown(config_path, ODOO_USER, ODOO_USER)
        return configure_account(config_path, database, request, exercise=True)
    finally:
        pg("dropdb", database)


def main():
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    request = json.load(sys.stdin)
    assert set(request) == {"login", "name", "password"}
    assert "@" in request["login"] and request["name"] and len(request["password"]) >= 24
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stage = ROOT / f"review-{suffix}"
        stage.mkdir(mode=0o711)
        stage.chmod(0o711)
        backup = stage / "before.dump"
        with backup.open("xb") as stream:
            pg("pg_dump", "-Fc", LIVE_DB, stdout=stream)
        with backup.open("rb") as stream:
            run(PG / "pg_restore", "-f", "/dev/null", stdin=stream)
        copy = certify(backup, stage, request, suffix)
        print("T288_COPY_REVIEW_OK", flush=True)
        enable_https()
        live = configure_account(CONFIG, LIVE_DB, request, exercise=False)
        assert copy["version"] == live["version"] and copy["operation"] == live["operation"]
        with (stage / "verified.json").open("x") as output:
            json.dump({"copy": copy, "live": live, "url": URL}, output, indent=2)
        print("T288_REVIEW_READY", stage, json.dumps(live))


if __name__ == "__main__":
    main()

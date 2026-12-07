"""Test and publish the versioned landing only on the T288 Development vhost."""

from contextlib import contextmanager
import configparser
from datetime import datetime, timezone
import fcntl
import hashlib
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from enable_mining_review import CONFIG, DATABASE_LOCATION, HOST, HTTP, HTTPS, LANDING, LIVE_DB, SITE, URL
from provision_mining_logistics import LOCK, ODOO_USER, PG, ROOT, odoo_command, owned_dir, pg, run


SOURCE = Path(__file__).resolve().parents[2] / "step_mining_logistics/static/landing"
ASSETS = ("index.html", "steps-mineria.css", "faena-minera.webp", "faena-minera-768.webp")
QA_EDGE = "http://127.0.0.1:8118"


def landing_locations(directory):
    return f"""
    location = / {{
        root {directory};
        try_files /index.html =404;
        expires -1;
    }}
    location ^~ /mineria-assets/ {{
        alias {directory}/;
        expires 5m;
    }}
"""


@contextmanager
def process(command, log):
    with log.open("xb") as output:
        child = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def verify_pages(origin, assets):
    for name in ASSETS:
        route = "/" if name == "index.html" else "/mineria-assets/" + name
        with urlopen(origin + route, timeout=15) as response:
            assert response.geturl() == origin + route and response.read() == (assets / name).read_bytes()
    with urlopen(origin + "/web/login", timeout=15) as response:
        assert response.geturl() == origin + "/web/login" and b'name="password"' in response.read()
    try:
        urlopen(origin + "/web/database/manager", timeout=15).close()
    except HTTPError as error:
        assert error.code == 404
    else:
        raise RuntimeError("El gestor de bases quedó disponible")


def verify_profile(origin, database, access):
    session = build_opener(HTTPCookieProcessor(CookieJar()))

    def rpc(route, params):
        request = Request(origin + route, data=json.dumps(
            {"jsonrpc": "2.0", "method": "call", "id": 1, "params": params}
        ).encode(), headers={"Content-Type": "application/json"})
        with session.open(request, timeout=100) as response:
            reply = json.load(response)
        assert "error" not in reply, f"Respuesta de Odoo falló en {route}"
        return reply["result"]

    identity = rpc("/web/session/authenticate", {"db": database, **access})
    assert identity["db"] == database and identity["uid"] == 6 and not identity["is_system"]
    with session.open(origin + "/web/webclient/load_menus/t288-landing", timeout=100) as response:
        menus = {row.get("xmlid") or "" for row in json.load(response).values()}
    assert {"stock.menu_stock_root", "maintenance.menu_maintenance_title"}.issubset(menus)
    assert any(name.startswith("purchase.") for name in menus)
    views = rpc("/web/dataset/call_kw", {
        "model": "stock.picking", "method": "get_views", "args": [[[False, "form"]]], "kwargs": {},
    })
    assert "mining_maintenance_request_id" in views["views"]["form"]["arch"]


def check_copy(stage, database, assets, access):
    work = stage / "validation"
    work.mkdir()
    work.chmod(0o711)
    data = work / "odoo-data"
    owned_dir(data, ODOO_USER)
    config = configparser.ConfigParser(interpolation=None)
    config.read(CONFIG)
    live_filestore = Path(config["options"]["data_dir"]) / "filestore" / LIVE_DB
    shutil.copytree(live_filestore, data / "filestore" / database)
    run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", data)
    config["options"].update(db_name=database, dbfilter=f"^{database}$",
                             data_dir=str(data), http_port="8117")
    config_path = data / "odoo.conf"
    with config_path.open("x") as stream:
        config.write(stream)
    shutil.chown(config_path, ODOO_USER, ODOO_USER)
    edge = work / "nginx.conf"
    edge.write_text(f"""
events {{}}
http {{
    include /etc/nginx/mime.types;
    access_log off;
    server {{
        listen 127.0.0.1:8118;
        server_name localhost;
        {landing_locations(assets)}
        {DATABASE_LOCATION}
        location / {{
            proxy_pass http://127.0.0.1:8117;
            proxy_set_header Host $host;
            proxy_set_header X-Forwarded-Proto https;
            proxy_read_timeout 120s;
        }}
    }}
}}
pid {work}/nginx.pid;
""")
    command = ["runuser", "-u", ODOO_USER, "--", *odoo_command(config_path)]
    with process(command, work / "odoo.log") as odoo:
        with process(["nginx", "-c", str(edge), "-g", "daemon off;"], work / "nginx.log") as nginx:
            for _ in range(45):
                assert odoo.poll() is None and nginx.poll() is None, "La copia privada no inició"
                try:
                    with urlopen(QA_EDGE + "/web/login", timeout=25) as response:
                        if response.status == 200:
                            break
                except (URLError, TimeoutError):
                    time.sleep(1)
            else:
                raise RuntimeError("La copia privada no respondió")
            verify_pages(QA_EDGE, assets)
            verify_profile(QA_EDGE, database, access)


def activate(stage, assets, access):
    baseline = HTTP + HTTPS
    updated = baseline.replace(DATABASE_LOCATION, f"    include {LANDING};\n{DATABASE_LOCATION}")
    site_before = SITE.read_text()
    assert site_before in (baseline, updated), "El vhost contiene cambios ajenos"
    landing_before = LANDING.read_bytes() if LANDING.exists() else None
    (stage / "nginx.before").write_text(site_before)
    if landing_before is not None:
        (stage / "landing.before").write_bytes(landing_before)
    try:
        LANDING.write_text(landing_locations(assets))
        if site_before != updated:
            SITE.write_text(updated)
        run("nginx", "-t")
        run("systemctl", "reload", "nginx")
        verify_pages(URL, assets)
        verify_profile(URL, LIVE_DB, access)
    except Exception:
        SITE.write_text(site_before)
        if landing_before is None:
            LANDING.unlink(missing_ok=True)
        else:
            LANDING.write_bytes(landing_before)
        run("nginx", "-t")
        run("systemctl", "reload", "nginx")
        raise


def main():
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    commit, = sys.argv[1:]
    assert re.fullmatch("[0-9a-f]{40}", commit)
    access = json.load(sys.stdin)
    assert set(access) == {"login", "password"}
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stage = ROOT / f"landing-{stamp}-{commit[:8]}"
        stage.mkdir()
        stage.chmod(0o711)
        assets = stage / "public"
        assets.mkdir()
        assets.chmod(0o755)
        hashes = {}
        for name in ASSETS:
            dest = assets / name
            shutil.copyfile(SOURCE / name, dest)
            dest.chmod(0o644)
            hashes[name] = hashlib.sha256(dest.read_bytes()).hexdigest()
        backup = stage / "before.dump"
        with backup.open("xb") as stream:
            pg("pg_dump", "-Fc", LIVE_DB, stdout=stream)
        with backup.open("rb") as stream:
            run(PG / "pg_restore", "-f", "/dev/null", stdin=stream)
        database = f"MINERIA_T288_LANDING_{stamp}"
        pg("createdb", "-O", ODOO_USER, database)
        try:
            with backup.open("rb") as stream:
                pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
            check_copy(stage, database, assets, access)
        finally:
            pg("dropdb", database)
        (stage / "certified.json").write_text(json.dumps({"commit": commit, "assets": hashes}, indent=2))
        print("T288_LANDING_COPY_OK", stage, flush=True)
        assert all(hashlib.sha256((assets / name).read_bytes()).hexdigest() == digest
                   for name, digest in hashes.items())
        activate(stage, assets, access)
        (stage / "published.json").write_text(json.dumps({"commit": commit, "assets": hashes, "host": HOST}, indent=2))
        print("T288_LANDING_PUBLISHED", stage, flush=True)


if __name__ == "__main__":
    main()

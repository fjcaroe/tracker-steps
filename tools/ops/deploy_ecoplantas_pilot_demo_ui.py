"""Certify and install the UI overlay on the independent EcoPlantas pilot."""
import configparser
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import subprocess
import sys
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener

from provision_ecoplantas_pilot_access import CONFIG, DB, ROLE, ROOT, isolated_pilot_copy
from promote_ecoplantas_pilot_admin import command, copy_server, promote


MODULE = "step_ecoplantas_pilot_demo"
SERVICE = "odoo18-ecoplantas-piloto.service"
VERSION = "18.0.1.0.0"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def query(sql):
    return run("sudo", "-n", "-u", "postgres", "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
               "-d", DB, "-c", sql, text=True, capture_output=True).stdout


def tree_hash(root):
    digest = sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def overlay(path, release):
    cfg = configparser.ConfigParser(interpolation=None)
    assert cfg.read(path)
    options = cfg["options"]
    assert options["db_name"] == DB and options.getint("max_cron_threads") == 0
    options["addons_path"] = f"{release},{options['addons_path']}"
    temporary = path.with_suffix(".new")
    with temporary.open("x", encoding="utf-8") as output:
        cfg.write(output)
    os.chown(temporary, 0, pwd.getpwnam(ROLE).pw_gid)
    temporary.chmod(0o640)
    temporary.replace(path)


def install(config, logfile):
    with logfile.open("wb") as output:
        run(*command(config, "--no-http", "--stop-after-init", "-i", MODULE),
            stdout=output, stderr=subprocess.STDOUT, cwd="/tmp")


def verify(origin, login, key, uid):
    client = build_opener(HTTPCookieProcessor(CookieJar()))

    def call(route, params):
        request = Request(origin + route, data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "id": 1, "params": params,
        }).encode(), headers={"Content-Type": "application/json"})
        with client.open(request, timeout=90) as response:
            result = json.load(response)
        if "error" in result:
            error = result["error"].get("data", {}).get("name", "server error")
            raise RuntimeError(f"Copy failed {route}: {error}")
        return result.get("result")

    def model(model_name, method, *args):
        return call("/web/dataset/call_kw", dict(model=model_name, method=method, args=args, kwargs={}))

    session = call("/web/session/authenticate", {"db": DB, "login": login, "password": key})
    assert session["uid"] == uid and session["is_system"]
    assert session["steps_ecoplantas_pilot_demo"] is True
    assert session["steps_greenhouse_company"] == session["user_companies"]["current_company"]
    assert "expiration_date" in session, "Keep the native subscription field in the session"
    action = call("/web/action/load", {"action_id": "step_ecoplantas_greenhouse.action_greenhouse"})
    assert action["tag"] == "step_ecoplantas_greenhouse.dashboard"
    data = model("res.company", "get_steps_greenhouse_dashboard")
    assert data["can_open_nursery"] and data["planned"] and data["operations"]
    plan = model("step.nursery.plan", "search_read", [], ["tray_count", "sowing_units"])
    assert any(row["sowing_units"] == data["planned"] and row["tray_count"] for row in plan)
    assert "arch" in model("step.nursery.plan", "get_view", False, "form")
    with client.open(origin + "/odoo", timeout=90) as response:
        html = response.read()
    candidates = re.findall(rb'(?:src|href)="([^"]+web\.assets_web[^"]+\.js)"', html)
    assert candidates, "The authenticated home must serve its main bundle"
    with client.open(origin + candidates[-1].decode(), timeout=180) as response:
        assets = response.read()
    assert b"isEcoPlantasPilotDemo" in assets and b"DatabaseExpirationPanel" in assets
    call("/web/session/destroy", {})
    return {"greenhouse_action": action["id"], "plan_count": len(plan), "planned": data["planned"],
            "bundle_includes_demo_template": True, "subscription_metadata_available": True}


def main():
    assert os.geteuid() == 0 and (ROOT / "https.json").is_file()
    request = json.load(sys.stdin)
    source = Path(request["source"])
    assert source.name == MODULE and tree_hash(source) == request["sha256"]
    assert re.fullmatch("[0-9a-f]{40}", request["commit"])
    os.umask(0o077)
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        proof = ROOT / f"demo-ui-{stamp}"
        proof.mkdir()
        initial_config = CONFIG.read_bytes()
        (proof / "before.conf").write_bytes(initial_config)
        backup = proof / "before.dump"
        assert not query(f"SELECT name FROM ir_module_module WHERE name='{MODULE}' OR state IN "
                         "('to install','to upgrade','to remove')")
        license_query = "SELECT md5(string_agg(key || value, ',' ORDER BY key)) FROM ir_config_parameter WHERE key LIKE 'database.%'"
        license_before = query(license_query)
        with backup.open("xb") as output:
            run("sudo", "-n", "-u", "postgres", "pg_dump", "-Fc", DB, stdout=output)
        release = ROOT / f"demo-overlay-{request['commit'][:12]}"
        release.mkdir(mode=0o750)
        shutil.copytree(source, release / MODULE, ignore=shutil.ignore_patterns("__pycache__"))
        os.chown(release, 0, pwd.getpwnam(ROLE).pw_gid)
        release.chmod(0o750)
        for entry in (release / MODULE, *(release / MODULE).rglob("*")):
            os.chown(entry, 0, pwd.getpwnam(ROLE).pw_gid)
            entry.chmod(0o750 if entry.is_dir() else 0o640)
        assert tree_hash(release / MODULE) == request["sha256"]
        with isolated_pilot_copy(backup) as config:
            overlay(config, release)
            install(config, proof / "copy-install.log")
            key = secrets.token_urlsafe(32)
            promote(config, request["login"], request["uid"], key)
            with copy_server(config) as origin:
                result = verify(origin, request["login"], key, request["uid"])
        (proof / "copy.json").write_text(json.dumps(result, indent=2))
        print(f"T281_DEMO_UI_COPY_OK {proof} {result}", flush=True)
        assert CONFIG.read_bytes() == initial_config and tree_hash(release / MODULE) == request["sha256"]
        run("systemctl", "stop", SERVICE)
        try:
            overlay(CONFIG, release)
            install(CONFIG, proof / "live-install.log")
            assert query(f"SELECT latest_version FROM ir_module_module WHERE name='{MODULE}' AND state='installed'").strip() == VERSION
            assert query(license_query) == license_before
        finally:
            if not query(f"SELECT name FROM ir_module_module WHERE name='{MODULE}' AND state='installed'"):
                CONFIG.write_bytes(initial_config)
            run("systemctl", "start", SERVICE)
        for _ in range(12):
            if subprocess.run(["systemctl", "is-active", "--quiet", SERVICE]).returncode == 0:
                break
            time.sleep(2)
        else:
            raise RuntimeError("Pilot service did not restart")
        (proof / "live.json").write_text(json.dumps({"version": VERSION, "commit": request["commit"],
            "sha256": request["sha256"], "subscription_metadata_preserved": True}, indent=2))
        print(f"T281_DEMO_UI_UPDATED {proof} {VERSION}", flush=True)


if __name__ == "__main__":
    main()

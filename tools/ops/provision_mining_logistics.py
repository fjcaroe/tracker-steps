"""Provision and certify the T288 prototype on the canonical Development host."""
import ast
import configparser
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request


ROOT = Path("/opt/steps-validation/t288-mining")
LOCK = "/run/lock/steps-environments.lock"
SERVICE = "odoo18-mineria-dev.service"
PG_SERVICE = "odoo18-mineria-postgres.service"
SYSTEMD = Path("/etc/systemd/system")
ODOO_USER = "odoo_mineria"
PG = Path("/usr/lib/postgresql/12/bin")
PG_PORT = "55488"
COMMUNITY_RUNTIME = Path("/opt/steps-validation/community-foundation-final-20261027/community-runtime")
PORTS = {"certify": 8107, "publish": 8108}
DATABASES = {"certify": "MINERIA_T288_QA", "publish": "MINERIA_T288"}
HERE = Path(__file__).resolve().parent
MODULE = "step_mining_logistics"


def run(*args, **kwargs):
    return subprocess.run(tuple(map(str, args)), check=True, **kwargs)


def owned_dir(path, user, mode=0o700):
    identity = pwd.getpwnam(user)
    path.mkdir(mode=mode)
    path.chmod(mode)
    shutil.chown(path, identity.pw_uid, identity.pw_gid)


def package_hash():
    sources = [HERE / name for name in ("provision_mining_logistics.py", "mining_logistics_sample.py")]
    sources += sorted(path for path in (HERE.parents[1] / MODULE).rglob("*")
                      if path.is_file() and path.suffix in (".py", ".xml"))
    package = hashlib.sha256()
    for path in sources:
        package.update(str(path.relative_to(HERE.parents[1])).encode() + b"\0")
        package.update(hashlib.sha256(path.read_bytes()).digest())
    return package.hexdigest()


def setup_postgres():
    ROOT.mkdir(mode=0o755)
    ROOT.chmod(0o755)
    run("useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", ODOO_USER)
    owned_dir(ROOT / "pg", "postgres")
    owned_dir(ROOT / "socket", "postgres", 0o755)
    run("runuser", "-u", "postgres", "--", PG / "initdb", "-D", ROOT / "pg",
        "--auth-local=peer", "--auth-host=reject", "--no-locale", "-E", "UTF8",
        stdout=subprocess.DEVNULL)
    with (ROOT / "pg/postgresql.conf").open("a") as options:
        options.write(
            f"\nlisten_addresses = ''\nport = {PG_PORT}\n"
            f"unix_socket_directories = '{ROOT / 'socket'}'\nmax_connections = 20\n"
        )
    (SYSTEMD / PG_SERVICE).write_text(f"""[Unit]
Description=PostgreSQL privado para prototipo minero T288
[Service]
User=postgres
ExecStart={PG / 'postgres'} -D {ROOT / 'pg'}
NoNewPrivileges=true
ProtectSystem=full
PrivateTmp=true
[Install]
WantedBy=multi-user.target
""")
    run("systemctl", "daemon-reload")
    run("systemctl", "start", PG_SERVICE)
    for _ in range(20):
        ready = subprocess.run([PG / "pg_isready", "-h", ROOT / "socket", "-p", PG_PORT],
                               stdout=subprocess.DEVNULL)
        if ready.returncode == 0:
            break
        time.sleep(1)
    else:
        raise RuntimeError("PostgreSQL privado no inició")
    pg("createuser", "--no-superuser", "--no-createdb", "--no-createrole", ODOO_USER)


def pg(command, *args, **kwargs):
    return run("runuser", "-u", "postgres", "--", PG / command,
               "-h", ROOT / "socket", "-p", PG_PORT, *args, **kwargs)


def config(mode):
    data = ROOT / mode
    owned_dir(data, ODOO_USER)
    config_path = data / "odoo.conf"
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["options"] = {
        "admin_passwd": secrets.token_urlsafe(40), "addons_path": str(ROOT / "addons") + ",/opt/odoo18/addons",
        "data_dir": str(data), "db_name": DATABASES[mode], "dbfilter": "^" + DATABASES[mode] + "$",
        "db_host": str(ROOT / "socket"), "db_port": PG_PORT, "db_user": ODOO_USER,
        "db_maxconn": "12", "db_template": "template0", "list_db": "False",
        "http_interface": "127.0.0.1", "http_port": str(PORTS[mode]), "max_cron_threads": "0",
        "workers": "0", "smtp_server": "127.0.0.1", "smtp_port": "1025",
    }
    with config_path.open("w") as stream:
        cfg.write(stream)
    config_path.chmod(0o600)
    shutil.chown(config_path, ODOO_USER)
    return config_path


def odoo_command(path):
    settings = configparser.ConfigParser(interpolation=None)
    settings.read(path)
    roots = settings["options"].get("addons_path", "").split(",")
    runtime = COMMUNITY_RUNTIME if str(COMMUNITY_RUNTIME / "addons") in roots else Path("/opt/odoo18")
    return ["/usr/bin/python3.10", str(runtime / "odoo-bin"), "-c", str(path)]


def initialize(mode, digest, resume=False):
    cfg = ROOT / mode / "odoo.conf" if resume else config(mode)
    database = DATABASES[mode]
    if not resume:
        pg("createdb", "-O", ODOO_USER, database)
        pg("psql", "-X", "-v", "ON_ERROR_STOP=1", database, "-qc",
           "CREATE EXTENSION unaccent; CREATE EXTENSION pg_trgm;")
    command = odoo_command(cfg)
    logs = ROOT / f"{mode}.log"
    password = secrets.token_urlsafe(24)
    origin = f"http://127.0.0.1:{PORTS[mode]}"
    with logs.open("a", encoding="utf-8") as output:
        if not resume:
            run("runuser", "-u", ODOO_USER, "--", *command, "--no-http", "--stop-after-init",
                "--load-language=es_CL", "--without-demo=all", "-i", MODULE,
                stdout=output, stderr=output)
        shell = command[:2] + ["shell"] + command[2:]
        script = (HERE / "mining_logistics_sample.py").read_text(encoding="utf-8")
        version = ast.literal_eval((HERE.parents[1] / MODULE / "__manifest__.py").read_text())["version"]
        script += (
            "\nassert env['ir.module.module'].search([('name', '=', 'step_mining_logistics')]).latest_version == "
            f"{version!r}\n"
            "if not env['product.product'].search_count([('default_code', '=', '000-T288-01')]):\n"
            f"    seed(env, {origin!r})\n"
            f"verify(env, exercise={mode == 'certify'})\n"
            "env.ref('base.user_admin').write({'login': 'mineria-piloto'})\n"
            f"env.ref('base.user_admin').write({{'password': {password!r}}})\n"
            "env.cr.commit()\n"
        )
        check = run("runuser", "-u", ODOO_USER, "--", *shell, "--no-http",
                    input=script, text=True, stdout=subprocess.PIPE, stderr=output)
        result = next(line.removeprefix("T288_VERIFIED ") for line in check.stdout.splitlines()
                      if line.startswith("T288_VERIFIED "))
    report = json.loads(result)
    report["package_sha256"] = digest
    report["database"] = database
    return cfg, password, report


def start_odoo(mode, config_path):
    command = " ".join(odoo_command(config_path))
    service = SERVICE if mode == "publish" else "odoo18-mineria-qa.service"
    unit = SYSTEMD / service
    with unit.open("x") as stream:
        stream.write(f"""[Unit]
Description=Odoo prototipo minero T288 ({mode})
Requires={PG_SERVICE}
After={PG_SERVICE}
[Service]
User={ODOO_USER}
ExecStart={command}
UMask=0077
NoNewPrivileges=true
ProtectSystem=full
PrivateTmp=true
IPAddressDeny=any
IPAddressAllow=localhost
[Install]
WantedBy=multi-user.target
""")
    run("systemctl", "daemon-reload")
    run("systemctl", "start", service)
    origin = f"http://127.0.0.1:{PORTS[mode]}"
    for _ in range(30):
        try:
            with urllib.request.urlopen(origin + "/web/login", timeout=5) as response:
                assert b"password" in response.read()
            return
        except OSError:
            time.sleep(1)
    raise RuntimeError("Odoo no respondió en la interfaz local")


def private_json(path, value):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
        json.dump(value, output)


def main():
    mode, *flags = sys.argv[1:]
    assert mode in PORTS and os.geteuid() == 0
    assert not flags or (mode == "certify" and flags == ["--resume"])
    resume = bool(flags)
    assert os.uname().nodename == "odoo-new"
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        digest = package_hash()
        if resume:
            assert not (ROOT / "certify.json").exists()
            assert not (SYSTEMD / "odoo18-mineria-qa.service").exists()
            assert not (ROOT / "certify-login.json").exists()
        elif mode == "certify":
            setup_postgres()
            ROOT.chmod(0o755)
            (ROOT / "socket").chmod(0o755)
            addons = ROOT / "addons"
            addons.mkdir(mode=0o755)
            addons.chmod(0o755)
            shutil.copytree(HERE.parents[1] / MODULE, addons / MODULE)
        else:
            approved = json.loads((ROOT / "certify.json").read_text())
            assert approved["package_sha256"] == digest and approved["copy_flow"]
            assert (ROOT / "browser-certified.json").read_text().strip() == digest
        for source in (HERE.parents[1] / MODULE).rglob("*"):
            if source.is_file() and source.suffix in (".xml", ".py"):
                target = ROOT / "addons" / MODULE / source.relative_to(HERE.parents[1] / MODULE)
                assert source.read_bytes() == target.read_bytes()
        cfg, password, proof = initialize(mode, digest, resume)
        if mode == "publish":
            backup = ROOT / "pre-publication.dump"
            with backup.open("xb") as output:
                pg("pg_dump", "-Fc", DATABASES[mode], stdout=output)
            with backup.open("rb") as source:
                run(PG / "pg_restore", "-f", "/dev/null", stdin=source)
        start_odoo(mode, cfg)
        private_json(ROOT / f"{mode}-login.json", {"login": "mineria-piloto", "password": password})
        private_json(ROOT / f"{mode}.json", proof)
        print(json.dumps(proof))


if __name__ == "__main__":
    main()

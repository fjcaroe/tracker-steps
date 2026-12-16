"""Serve the reverified 194-module Cerro Community snapshot through SSH only."""

import argparse
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from prepare_cerro_community_source import ATTACHMENTS, LOCK, postgres


ROOT = Path("/srv/odoo-data/cerro-community-qa/historical-20261127-u46e")
RUNTIME = Path("/opt/steps-validation/community-foundation-final-20261027/community-runtime")
CORE = "4b4efe68291d6def5bb7d2e1f2b829e0cda577d4"
BASE_SHA = "f7d04b1ee1e832c6840fbb346d1829ad64416c1fc213cd43a50347c84c242864"
CONCEPT_SHA = "cdba41119f13f2d01457b5e92c2d8ad92b7aa10bab9e5544d658822d351b6d1c"
PROFILE_SHA = "120f6c137023604d673fa635e0c1bafb92e85e66f789d27df50bc9aa41e966cc"
APP = "cerroqa"
DB_ROLE = "dev_odoo18"
DATABASE = "cerro_community_preview"
PORT = "8156"
PG_PORT = "55462"
PREFIX = "steps-cerro-community-preview"
LICENSES = {"AGPL-3", "GPL-3", "LGPL-3"}


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def digest(path, algorithm="sha256"):
    result = hashlib.new(algorithm)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def ensure(path, contents, mode=0o644):
    if path.is_symlink() or (path.exists() and path.read_text() != contents):
        raise ValueError(f"Unexpected existing file: {path}")
    if not path.exists():
        path.write_text(contents)
    path.chmod(mode)


def extract(archive, target):
    target.mkdir()
    with tarfile.open(archive, "r:*") as bundle:
        for member in bundle:
            path = target / member.name
            if not path.resolve().is_relative_to(target) or not (member.isdir() or member.isfile()):
                raise ValueError("Unexpected entry in the historical preview package")
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.extractfile(member) as source, path.open("xb") as output:
                shutil.copyfileobj(source, output)


def query(socket, db, statement):
    return postgres("psql", "-h", socket, "-p", PG_PORT, "-XAt", "-v", "ON_ERROR_STOP=1",
                    "-d", db, "-c", statement, text=True, capture_output=True).stdout.splitlines()


def verify_core():
    git = ["git", "-c", f"safe.directory={RUNTIME}", "-C", str(RUNTIME)]
    head = run(*git, "rev-parse", "HEAD", capture_output=True, text=True).stdout.strip()
    status = run(*git, "status", "--porcelain", capture_output=True, text=True).stdout.strip()
    if head != CORE or status:
        raise ValueError("Expected the clean Community core certified for Cerro")


def install_units(socket, cluster, config):
    units = {
        f"{PREFIX}-db.service": f"""[Unit]
Description=PostgreSQL for the Cerro Community preview
[Service]
Type=forking
User=postgres
Group=postgres
PIDFile={cluster}/postmaster.pid
ExecStart=/usr/lib/postgresql/12/bin/pg_ctl start -D {cluster} -l {cluster}/server.log -w
ExecStop=/usr/lib/postgresql/12/bin/pg_ctl stop -D {cluster} -m fast -w
PrivateNetwork=yes
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths={cluster} {socket}
""",
        f"{PREFIX}.service": f"""[Unit]
Description=Cerro El Plomo Community preview
Requires={PREFIX}-db.service
After={PREFIX}-db.service
[Service]
User={APP}
Group={APP}
ExecStartPre=/usr/lib/postgresql/12/bin/pg_isready -t 5 -h {socket} -p {PG_PORT} -d {DATABASE} -U {DB_ROLE}
ExecStart=/usr/bin/python3.10 {RUNTIME}/odoo-bin -c {config}
Environment=PYTHONDONTWRITEBYTECODE=1
PrivateNetwork=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
InaccessiblePaths=-/run/postgresql
ReadWritePaths={ROOT}/data
""",
        f"{PREFIX}-review.socket": f"""[Unit]
Description=SSH-only listener for the Cerro Community preview
[Socket]
ListenStream=127.0.0.1:{PORT}
""",
        f"{PREFIX}-review.service": f"""[Unit]
Description=Forward the SSH-only Cerro preview listener into its network namespace
Requires={PREFIX}.service
After={PREFIX}.service
JoinsNamespaceOf={PREFIX}.service
[Service]
PrivateNetwork=yes
ExecStart=/lib/systemd/systemd-socket-proxyd 127.0.0.1:{PORT}
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
""",
    }
    for name, contents in units.items():
        ensure(Path("/etc/systemd/system") / name, contents)
    run("systemctl", "daemon-reload")
    run("systemctl", "start", f"{PREFIX}-db.service")


def verify_registry(socket, addons):
    rows = query(socket, DATABASE, "SELECT name || '|' || COALESCE(license, '') FROM ir_module_module "
                 "WHERE state = 'installed' ORDER BY name")
    if len(rows) != 194 or any(row.split("|")[1] not in LICENSES for row in rows):
        raise RuntimeError("Expected exactly 194 free modules in the historical preview")
    for row in rows:
        module = row.split("|")[0]
        providers = (root / module / "__manifest__.py" for root in addons)
        manifest = next((path for path in providers if path.is_file()), None)
        if manifest is None or ast.literal_eval(manifest.read_text(encoding="utf-8")).get("license", "LGPL-3") not in LICENSES:
            raise RuntimeError(f"No free addon source for installed module {module}")
    addon = query(socket, DATABASE,
                  "SELECT latest_version FROM ir_module_module WHERE name = 'step_cerro_receipt_form' "
                  "AND state = 'installed'")
    if len(addon) != 1:
        raise RuntimeError("Receipt form provider is missing from the historical profile")
    return addon[0]


def wait_for_login():
    deadline = monotonic() + 50
    while True:
        try:
            with urlopen(f"http://127.0.0.1:{PORT}/web/login", timeout=5) as response:
                if response.status == 200:
                    return
        except (URLError, OSError):
            if monotonic() >= deadline:
                raise
        sleep(2)


def launch(hashes):
    if ROOT.resolve(strict=True) != ROOT or ROOT.stat().st_uid != 0:
        raise ValueError("Unexpected preview directory")
    verify_core()
    incoming = ROOT / "incoming"
    archives = {
        "u44m-runtime.tar.gz": BASE_SHA,
        "concepts.tar": CONCEPT_SHA,
        "receipt-form.tar": PROFILE_SHA,
        **hashes,
    }
    for name, expected in archives.items():
        artifact = incoming / name
        if artifact.resolve(strict=True) != artifact or digest(artifact) != expected:
            raise ValueError(f"Incorrect preview archive: {name}")
    claim = ROOT / "qualified-input-sha256.json"
    ensure(claim, json.dumps(archives, sort_keys=True) + "\n", 0o600)
    ROOT.chmod(0o711)
    if not shutil.which("runuser"):
        raise RuntimeError("The system account runner is required")
    account = subprocess.run(["getent", "passwd", APP], stdout=subprocess.DEVNULL)
    if account.returncode == 2:
        run("useradd", "--system", "--user-group", "--no-create-home", "--shell", "/usr/sbin/nologin", APP)
    else:
        account.check_returncode()
    addons = [ROOT / "form", ROOT / "overlay", ROOT / "concepts", ROOT / "base" / "addons",
              RUNTIME / "odoo" / "addons"]
    for name, archive in (("base", "u44m-runtime.tar.gz"), ("concepts", "concepts.tar"), ("overlay", "overlay.tar.gz"),
                          ("form", "receipt-form.tar")):
        destination = ROOT / name
        if not destination.exists():
            staging = ROOT / (name + ".unpack")
            extract(incoming / archive, staging)
            for path in (staging, *staging.rglob("*")):
                path.chmod(0o755 if path.is_dir() else 0o644)
            staging.rename(destination)
    cluster = ROOT / "pg"
    socket = ROOT / "socket"
    data = ROOT / "data"
    for directory, user in ((cluster, "postgres"), (socket, "postgres"), (data, APP)):
        directory.mkdir(exist_ok=True)
        if directory.resolve() != directory:
            raise ValueError("Unexpected directory in historical preview")
        shutil.chown(directory, user, user)
        directory.chmod(0o711 if directory == socket else 0o700)
    hba = cluster / "pg_hba.conf"
    original_hba = f"local all postgres peer\nlocal {DATABASE} {DB_ROLE} peer map=preview\nlocal all all reject\n"
    preview_hba = original_hba.replace(f"local {DATABASE} ", f"local postgres,{DATABASE} ")
    reload_hba = False
    if not (cluster / "PG_VERSION").exists():
        postgres("initdb", "-D", cluster, "--encoding=UTF8", "--locale=C.UTF-8",
                 "--auth-local=peer", "--auth-host=reject", stdout=subprocess.DEVNULL)
        with (cluster / "postgresql.conf").open("a") as pgconf:
            pgconf.write(f"\nlisten_addresses = ''\nport = {PG_PORT}\nunix_socket_directories = '{socket}'\n"
                         "unix_socket_permissions = 0777\nshared_buffers = '64MB'\n")
        hba.write_text(preview_hba)
        (cluster / "pg_ident.conf").write_text(f"preview {APP} {DB_ROLE}\n")
    elif hba.read_text() == original_hba:
        hba.write_text(preview_hba)
        reload_hba = True
    elif hba.read_text() != preview_hba:
        raise ValueError("Unexpected database access configuration")
    config = ROOT / "odoo.conf"
    settings = {
        "db_host": socket, "db_port": PG_PORT, "db_user": DB_ROLE, "db_name": DATABASE,
        "dbfilter": f"^{DATABASE}$", "list_db": "False", "data_dir": data,
        "addons_path": ",".join(map(str, addons)), "http_interface": "127.0.0.1", "http_port": PORT,
        "workers": 0, "max_cron_threads": 0, "server_wide_modules": "base,web",
        "proxy_mode": "False", "without_demo": "all", "db_maxconn": 12,
    }
    contents = "[options]\n" + "".join(f"{key} = {value}\n" for key, value in settings.items())
    previous_contents = contents.replace(str(ROOT / "concepts") + ",", "")
    if config.is_file() and not config.is_symlink() and config.read_text() == previous_contents:
        config.write_text(contents)
    ensure(config, contents, 0o640)
    shutil.chown(config, "root", APP)
    install_units(socket, cluster, config)
    if query(socket, "postgres", "SELECT current_setting('data_directory') || ':' || "
             "current_setting('listen_addresses')") != [str(cluster) + ":"]:
        raise RuntimeError("Unexpected PostgreSQL cluster or TCP listener")
    if reload_hba:
        query(socket, "postgres", "SELECT pg_reload_conf()")
    if not query(socket, "postgres", f"SELECT 1 FROM pg_roles WHERE rolname = '{DB_ROLE}'"):
        query(socket, "postgres", f"CREATE ROLE {DB_ROLE} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
    if not query(socket, "postgres", f"SELECT 1 FROM pg_database WHERE datname = '{DATABASE}'"):
        postgres("createdb", "-h", socket, "-p", PG_PORT, "--template=template0", "--owner", DB_ROLE, DATABASE)
    if query(socket, DATABASE, "SELECT to_regclass('public.ir_module_module')") != ["ir_module_module"]:
        with (incoming / "historical.dump").open("rb") as dump:
            postgres("pg_restore", "-h", socket, "-p", PG_PORT, "--single-transaction", "--exit-on-error",
                     "--no-tablespaces", "--no-privileges", "-d", DATABASE, stdin=dump)
    version = verify_registry(socket, addons)
    store = data / "filestore" / DATABASE
    if not store.exists():
        staging = ROOT / "store.unpack"
        extract(incoming / "filestore.tar.gz", staging)
        store.parent.mkdir()
        for path in (store.parent, staging, *staging.rglob("*")):
            shutil.chown(path, APP, APP)
            path.chmod(0o700 if path.is_dir() else 0o600)
        staging.rename(store)
    objects = query(socket, DATABASE, f"SELECT store_fname || '|' || checksum FROM ({ATTACHMENTS}) files")
    if len(objects) != 677:
        raise RuntimeError("Unexpected file count in the historical preview")
    for row in objects:
        name, checksum = row.split("|")
        if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{40}", name) or digest(store / name, "sha1") != checksum:
            raise RuntimeError("The historical preview filestore differs from the backup")
    neutral = ROOT / "neutralized"
    if not neutral.exists():
        run("unshare", "--net", "--", "runuser", "-u", APP, "--", "/usr/bin/python3.10",
            RUNTIME / "odoo-bin", "neutralize", "-c", config, "-d", DATABASE)
        query(socket, DATABASE, "UPDATE ir_cron SET active = false WHERE active")
        ensure(neutral, "Odoo neutralize applied to the historical preview\n", 0o600)
    blocked = query(socket, DATABASE, "SELECT (SELECT count(*) FROM ir_cron WHERE active) || '|' || "
                    "(SELECT count(*) FROM ir_mail_server WHERE active AND "
                    "(smtp_host IS DISTINCT FROM 'invalid' OR smtp_user IS NOT NULL OR smtp_pass IS NOT NULL))")
    flag = query(socket, DATABASE, "SELECT lower(value) FROM ir_config_parameter "
                 "WHERE key = 'database.is_neutralized'")
    if blocked != ["0|0"] or flag != ["true"]:
        raise RuntimeError("The historical preview is not neutralized")
    active = subprocess.run(["systemctl", "is-active", "--quiet", f"{PREFIX}.service"])
    if active.returncode:
        run("systemctl", "stop", f"{PREFIX}-review.socket", f"{PREFIX}-review.service")
        run("systemctl", "start", f"{PREFIX}.service")
    run("systemctl", "start", f"{PREFIX}-review.socket")
    wait_for_login()
    print(json.dumps({"database": DATABASE, "installed": 194, "receipt_form_version": version,
                      "verified_filestore_objects": len(objects), "loopback_port": int(PORT),
                      "cron": 0, "mail_servers": 0, "core": CORE}, sort_keys=True), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("historical.dump", "filestore.tar.gz", "overlay.tar.gz"):
        cli.add_argument(name)
    expected = vars(cli.parse_args())
    if os.geteuid() != 0 or any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in expected.values()):
        cli.error("Run as root with the three SHA-256 digests of the reverified preview")
    os.umask(0o077)
    with LOCK.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        launch(expected)

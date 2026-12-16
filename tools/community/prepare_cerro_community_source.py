"""Restore a verified Cerro backup for migration analysis in an offline PG12 cluster."""

import argparse
from collections import Counter
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile


BACKUPS = Path("/opt/steps_backups")
ROOT = Path("/srv/odoo-data/cerro-community-qa")
LOCK = Path("/run/lock/steps-environments.lock")
PG = Path("/usr/lib/postgresql/12/bin")
SOURCE = "CERRO_EL_PLOMO"
REFERENCE = "COMMUNITY_CERRO_BOM_CONTRACTS_20261127U44M"
TARGET = "cerro_migration_source"
PORT = "55461"
MODULES = """SELECT name, license, latest_version
             FROM ir_module_module WHERE state = 'installed' ORDER BY name"""
ATTACHMENTS = """SELECT DISTINCT store_fname, checksum, file_size
                 FROM ir_attachment WHERE store_fname IS NOT NULL ORDER BY store_fname"""
ENTERPRISE_CONSUMERS = """
WITH RECURSIVE installed AS (
    SELECT id, name, license FROM ir_module_module WHERE state = 'installed'
), affected(name) AS (
    SELECT name FROM installed WHERE license IN ('OEEL-1', 'OPL-1')
    UNION
    SELECT module.name
      FROM affected
      JOIN ir_module_module_dependency dependency ON dependency.name = affected.name
      JOIN installed module ON module.id = dependency.module_id
)
SELECT installed.name FROM installed JOIN affected USING (name)
 WHERE installed.name LIKE 'step%' AND installed.license NOT IN ('OEEL-1', 'OPL-1')
 ORDER BY installed.name
"""


def postgres(program, *args, **kwargs):
    return subprocess.run(["runuser", "-u", "postgres", "--", str(PG / program), *map(str, args)],
                          check=True, **kwargs)


def query(database, statement, *, socket=None):
    command = ["-XAt", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", statement]
    if socket is not None:
        command[:0] = ["-h", socket, "-p", PORT]
    env = dict(os.environ, PGOPTIONS="-c default_transaction_read_only=on")
    result = postgres("psql", *command, capture_output=True, text=True, env=env).stdout
    return [line.split("\t") for line in result.splitlines()]


def verify_backup(backup):
    if (backup.resolve(strict=True) != backup or backup.parent != BACKUPS
            or not re.fullmatch(r"cerro-community-source-\d{8}T\d{6}Z", backup.name)):
        raise ValueError("Expected a sealed Cerro backup under /opt/steps_backups")
    proof = json.loads((backup / "backup-proof.json").read_bytes())
    if proof["database"] != SOURCE or proof["path"] != str(backup) or not proof["sql_archive_readable"]:
        raise ValueError("Backup identity or verification does not match")
    for filename, prefix in (("cerro-productive.dump", "sql"), ("cerro-filestore.tar", "filestore")):
        path = backup / filename
        if path.resolve(strict=True) != path or path.stat().st_size != proof[prefix + "_bytes"]:
            raise ValueError("Backup size or path differs from its receipt")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != proof[prefix + "_sha256"]:
            raise ValueError("Backup hash differs from its receipt")
    return proof


def restore(stage, backup):
    cluster = stage / "pg"
    socket = stage / "socket"
    for directory in (cluster, socket):
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.resolve() != directory:
            raise ValueError("Unexpected PostgreSQL directory")
        shutil.chown(directory, "postgres", "postgres")
    if not (cluster / "PG_VERSION").is_file():
        postgres("initdb", "-D", cluster, "--encoding=UTF8", "--locale=C.UTF-8",
                 "--auth-local=peer", "--auth-host=reject", stdout=subprocess.DEVNULL)
        with (cluster / "postgresql.conf").open("a") as config:
            config.write(f"\nlisten_addresses = ''\nport = {PORT}\n"
                         f"unix_socket_directories = '{socket}'\n"
                         "unix_socket_permissions = 0700\nshared_buffers = '32MB'\n")
    with (stage / "pg.log").open("ab") as log:
        status = subprocess.run(["runuser", "-u", "postgres", "--", str(PG / "pg_ctl"),
                                 "status", "-D", cluster], stdout=subprocess.DEVNULL)
        if status.returncode == 3:
            postgres("pg_ctl", "start", "-D", cluster, "-w", stdout=log, stderr=log)
        else:
            status.check_returncode()
    facts = query("postgres", "SELECT current_setting('data_directory'), current_setting('listen_addresses')",
                  socket=socket)
    if facts != [[str(cluster), ""]]:
        raise RuntimeError("PostgreSQL must use the private cluster without TCP access")
    exists = query("postgres", f"SELECT 1 FROM pg_database WHERE datname = '{TARGET}'", socket=socket)
    if not exists:
        postgres("createdb", "-h", socket, "-p", PORT, "--template=template0", TARGET)
    loaded = query(TARGET, "SELECT to_regclass('public.ir_module_module')", socket=socket) == [["ir_module_module"]]
    if not loaded:
        with (backup / "cerro-productive.dump").open("rb") as source, (stage / "restore.log").open("ab") as log:
            postgres("pg_restore", "-h", socket, "-p", PORT, "--single-transaction",
                     "--exit-on-error", "--no-owner", "--no-privileges", "--no-tablespaces", "-d", TARGET,
                     stdin=source, stdout=log, stderr=log)
    return socket


def recover_objects(stage, backup, objects):
    expected = {}
    for name, checksum, size in objects:
        if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{40}", name) or name != f"{checksum[:2]}/{checksum}":
            raise ValueError("Invalid filestore path in restored database")
        if expected.setdefault(name, int(size)) != int(size):
            raise ValueError("Conflicting sizes for a filestore object")
    store = stage / "filestore" / TARGET
    store.mkdir(parents=True, exist_ok=True)
    checked = set()
    with tarfile.open(backup / "cerro-filestore.tar", "r|") as archive:
        for entry in archive:
            if not entry.isfile() or expected.get(entry.name) != entry.size or entry.name in checked:
                raise ValueError("Unexpected object in Cerro filestore archive")
            data = archive.extractfile(entry).read()
            if hashlib.sha1(data).hexdigest() != entry.name.split("/")[1]:
                raise ValueError("Cerro filestore object checksum differs")
            output = store / entry.name
            output.parent.mkdir(exist_ok=True)
            if output.resolve() != output or (output.exists() and output.read_bytes() != data):
                raise ValueError("Unexpected file in private restored filestore")
            if not output.exists():
                output.write_bytes(data)
            checked.add(entry.name)
    if checked != expected.keys():
        raise ValueError("Cerro filestore is incomplete")
    return len(checked)


def census(rows):
    return dict(sorted(Counter(license_name for _, license_name, _ in rows).items()))


def prepare(backup):
    proof = verify_backup(backup)
    if ROOT.resolve() != ROOT or not ROOT.parent.is_mount():
        raise ValueError("The private QA root must be on the mounted data disk")
    ROOT.mkdir(mode=0o711, exist_ok=True)
    if ROOT.stat().st_uid != 0:
        raise ValueError("Unexpected owner of the private QA root")
    ROOT.chmod(0o711)
    stage = ROOT / backup.name
    stage.mkdir(mode=0o710, exist_ok=True)
    if stage.resolve() != stage or stage.stat().st_uid != 0:
        raise ValueError("Unexpected restore directory")
    shutil.chown(stage, "root", "postgres")
    stage.chmod(0o710)
    claim = stage / "source.json"
    if claim.exists() and json.loads(claim.read_bytes()) != proof:
        raise ValueError("Existing restore uses another backup")
    if not claim.exists():
        if any(stage.iterdir()):
            raise ValueError("Unclaimed directory is not empty")
        claim.write_text(json.dumps(proof, sort_keys=True))
    socket = restore(stage, backup)
    objects = recover_objects(stage, backup, query(TARGET, ATTACHMENTS, socket=socket))
    fresh = query(TARGET, MODULES, socket=socket)
    reference = query(REFERENCE, MODULES)
    attachments = int(query(TARGET, "SELECT count(*) FROM ir_attachment", socket=socket)[0][0])
    if (len(fresh), attachments, objects) != (proof["installed"], proof["attachments"],
                                              proof["filestore_verified_objects"]):
        raise RuntimeError("Restored counts differ from the source backup")
    reference_rows = {name: [license_name, version] for name, license_name, version in reference}
    only_source = [row for row in fresh if row[0] not in reference_rows]
    version_delta = [row for row in fresh if row[0] in reference_rows and row[1:] != reference_rows[row[0]]]
    consumers = [name for name, in query(TARGET, ENTERPRISE_CONSUMERS, socket=socket)]
    summary = {
        "source_backup": backup.name, "stage": str(stage), "database": TARGET,
        "source_modules": len(fresh), "source_licenses": census(fresh),
        "reference": REFERENCE, "reference_modules": len(reference), "reference_licenses": census(reference),
        "fresh_modules_without_reference_provider": len(only_source),
        "steps_modules_with_proprietary_dependencies": len(consumers),
        "provider_versions_to_compare": len(version_delta),
        "attachments": attachments, "verified_objects": objects,
    }
    details = dict(summary, differences={"source_only": only_source, "common_version_or_license_delta": version_delta,
                                         "steps_consumers_of_proprietary_addons": consumers},
                   source_inventory=fresh, reference_inventory=reference)
    (stage / "migration-preflight.json").write_text(json.dumps(details, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run on the QA host as root")
    os.umask(0o077)
    with LOCK.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prepare(args.backup)

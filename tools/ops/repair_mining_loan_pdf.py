"""Certify and apply the Mining pilot's private PDF render URL (T297)."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil

from migrate_mining_to_community import COMMUNITY, LIVE, LIVE_CONFIG, config, installed, isolated
from provision_mining_logistics import LOCK, ODOO_USER, ROOT, pg, run
from release_mining_operations import data_digest
from release_mining_policy import backup, cfg_digest, live_options
from release_mining_workspace import wait_for_login


SERVICE = "odoo18-mineria-dev.service"
LIVE_PORT = 8108
QA_PORT = 8140
URL_KEY = "report.url"
HERE = Path(__file__).resolve().parent


def query(database, statement):
    return pg("psql", "-XAtq", "-v", "ON_ERROR_STOP=1", database, "-c", statement,
              text=True, capture_output=True).stdout.strip()


def report_origin(database):
    return query(database, "SELECT value FROM ir_config_parameter WHERE key='report.url'")


def add_origin(database, port):
    assert not report_origin(database), "An existing report origin needs review"
    url = f"http://127.0.0.1:{port}"
    assert query(database, "INSERT INTO ir_config_parameter(key,value) "
                 f"VALUES ('{URL_KEY}','{url}') RETURNING value") == url


def verify_report(work, cfg, database, label):
    output = work / "report.pdf"
    script = (HERE / "verify_mining_loan_pdf.py").read_text(encoding="utf-8")
    isolated(COMMUNITY, cfg, label, work / "pdf.log", "shell", "-d", database, "--no-http",
             "--log-level=warn", payload=f"OUTPUT={str(output)!r}\n" + script)
    log = (work / "pdf.log").read_text(encoding="utf-8")
    assert "T297_PDF_OK " in log and "TimeoutError" not in log and "network error" not in log
    text = run("gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=txtwrite",
               "-sOutputFile=-", str(output), text=True, capture_output=True).stdout
    assert all(token in text for token in ("WH/LOAN/00003", "Acta de préstamo y devolución",
                                           "Devolución", "prevista", "Trabajador", "Producto"))
    assert text.count("conforme") == 2
    return next(line for line in log.splitlines() if line.startswith("T297_PDF_OK "))


def package_hash():
    return {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest()
            for name in ("repair_mining_loan_pdf.py", "verify_mining_loan_pdf.py")}


def certify(stage):
    stage.mkdir(mode=0o711)
    stage.chmod(0o711)
    settings = cfg_digest()
    modules = installed(LIVE)
    assert modules["step_employee_stock_loan"] == ["18.0.1.0.0", "LGPL-3"]
    assert not report_origin(LIVE)
    database = "MINERIA_T297_PDF_QA"
    snapshot = backup(stage)
    pg("createdb", "-O", ODOO_USER, database)
    try:
        with (stage / "source.dump").open("rb") as stream:
            pg("pg_restore", "--exit-on-error", "-d", database, stdin=stream)
        assert data_digest(database) == snapshot
        data = stage / "runtime"
        data.mkdir()
        target = data / "filestore" / database
        shutil.copytree(stage / "source-files", target)
        run("chown", "-R", f"{ODOO_USER}:{ODOO_USER}", data)
        cfg = data / "odoo.conf"
        config(cfg, data, database, QA_PORT, live_options()["addons_path"])
        add_origin(database, QA_PORT)
        run("systemd-run", "--quiet", "--collect", "--unit=t297-report-qa", "--uid", ODOO_USER,
            "--property", "IPAddressDeny=any", "--property", "IPAddressAllow=localhost",
            "/usr/bin/python3.10", COMMUNITY / "odoo-bin", "-c", cfg)
        try:
            wait_for_login(QA_PORT)
            event = verify_report(data, cfg, database, "t297-report-qa-flow")
        finally:
            run("systemctl", "stop", "t297-report-qa")
    finally:
        pg("dropdb", "--if-exists", database)
    (stage / "certificate.json").write_text(
        json.dumps({"config": settings, "modules": modules, "event": event, "package": package_hash()}), encoding="utf-8",
    )
    print(event, flush=True)


def publish(stage):
    proof = json.loads((stage / "certificate.json").read_text(encoding="utf-8"))
    assert proof["package"] == package_hash()
    assert proof["config"] == cfg_digest() and proof["modules"] == installed(LIVE)
    assert not report_origin(LIVE)
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    work = stage / ("published-" + suffix)
    work.mkdir(mode=0o711)
    work.chmod(0o711)
    snapshot = backup(work)
    assert snapshot == data_digest(LIVE) and not report_origin(LIVE)
    output = work / "verification"
    output.mkdir(mode=0o700)
    run("chown", f"{ODOO_USER}:{ODOO_USER}", output)
    add_origin(LIVE, LIVE_PORT)
    try:
        run("systemctl", "restart", SERVICE)
        wait_for_login(LIVE_PORT)
        event = verify_report(output, LIVE_CONFIG, LIVE, "t297-report-live-flow")
        assert cfg_digest() == proof["config"] and report_origin(LIVE) == f"http://127.0.0.1:{LIVE_PORT}"
    except Exception:
        query(LIVE, "DELETE FROM ir_config_parameter WHERE key='report.url' "
              f"AND value='http://127.0.0.1:{LIVE_PORT}'")
        run("systemctl", "restart", SERVICE)
        raise
    (work / "verified.json").write_text(json.dumps({"event": event, "report": report_origin(LIVE)}),
                                        encoding="utf-8")
    print(event, work, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("certify", "publish"))
    parser.add_argument("revision")
    opts = parser.parse_args()
    assert os.geteuid() == 0 and os.uname().nodename == "odoo-new"
    if len(opts.revision) != 12 or any(c not in "0123456789abcdef" for c in opts.revision):
        parser.error("provide the first 12 hexadecimal characters of the approved commit")
    os.umask(0o077)
    with open(LOCK, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        operation = certify if opts.mode == "certify" else publish
        operation(ROOT / ("t297-" + opts.revision))


if __name__ == "__main__":
    main()

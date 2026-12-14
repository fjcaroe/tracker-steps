"""Release a certified Task addon and immutable PWA to Desarrollo only."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
from urllib.request import urlopen

from deploy_ecoplantas_pilot import assert_idle
from move_ecoplantas_to_development import TARGET, file_hash, get_user, modules, odoo, run
from publish_harvest_web import end_block
from release_ecoplantas_ui import DATABASE, PORTAL, assert_versions, deploy
from test_nursery_development import HERE, ODOO, TABLES, check


MODULE = "step_task"
CHECKS = {"task_form", "task_menu", "company_setting", "pwa_build"}
PROTECTED_TABLES = TABLES + ("step_tarja", "step_tarja_registry")
BACKUPS = Path("/srv/odoo-data/managed-ticket-artifacts/task-review")
VHOST = Path("/etc/nginx/sites-enabled/stepsapp").resolve()
SHARED_WEB = Path("/var/www/task")
TASK_BEGIN = "# BEGIN STEPS TASK /task"
TASK_END = "# END STEPS TASK /task"


def inspect(config, database, user, stage, company_id, *, apply=False):
    source = f"""
company = env['res.company'].browse({company_id}).exists()
assert company and company.active and company.user_ids.filtered(lambda u: u.active and not u.share)
menu = env.ref('step_task.menu_step_task_ot_states')
assert menu.id in env['ir.ui.menu']._visible_menu_ids() and menu.action.res_model == 'step.tarja'
form = env['step.tarja'].get_view(view_id=env.ref('step_task.view_step_tarja_task_form').id, view_type='form')
assert all(button in form['arch'] for button in ('action_task_review', 'action_task_transmit'))
settings = env['res.company'].get_view(view_type='form')['arch']
assert 'step_task_hide_mobile_reports' in settings
if {apply!r}:
    other = env['res.company'].search([('id', '!=', company.id)], order='id')
    existing = other.mapped('step_task_hide_mobile_reports')
    company.step_task_hide_mobile_reports = True
    assert other.mapped('step_task_hide_mobile_reports') == existing
    env.cr.commit()
assert company.step_task_hide_mobile_reports
print('TASK_REVIEW_OK')
env.cr.rollback()
"""
    log = stage / "task-review.log"
    odoo(config, database, user, ODOO, log, source)
    assert "TASK_REVIEW_OK" in log.read_text()


def web_fingerprints(root):
    fixed = {"index.html", "manifest.webmanifest", "sw.js"}
    assets = {str(path.relative_to(root)) for path in (root / "assets").glob("index-*")}
    assert len(assets) == 2 and any(path.endswith(".css") for path in assets) and any(path.endswith(".js") for path in assets)
    fingerprints = {name: file_hash(root / name) for name in fixed | assets}
    shell = (root / "index.html").read_text()
    worker = (root / "sw.js").read_text()
    assert all("/task/" + name in shell and json.dumps(name) in worker for name in assets)
    return fingerprints


def task_vhost(source, web_root):
    matches = []
    for start in re.finditer(r"(?m)^\s*server\s*\{", source):
        stop = end_block(source, source.index("{", start.start()))
        block = source[start.start():stop]
        names = re.search(r"\bserver_name\s+([^;]+);", block)
        if names and "desarrollo.stepsapp.cl" in names[1].split() and re.search(r"\blisten\s+[^;]*\b443\b", block):
            matches.append((start.start(), stop, block))
    assert len(matches) == 1
    left, right, block = matches[0]
    start = block.index(TASK_BEGIN)
    stop = block.index(TASK_END, start)
    task = block[start:stop]
    assert task.count("alias /var/www/task/") == 4
    task = task.replace("alias /var/www/task/", f"alias {web_root}/")
    task = task.replace('add_header Cache-Control "no-cache";',
                        'etag off;\n        if_modified_since off;\n        add_header Cache-Control "no-store";')
    return source[:left] + block[:start] + task + block[stop:] + source[right:]


def verify_web(expected):
    for attempt in range(10):
        try:
            for name, digest in expected.items():
                with urlopen(f"{PORTAL}/task/{name}", timeout=12) as response:
                    assert hashlib.sha256(response.read()).hexdigest() == digest, name
                    if not name.startswith("assets/"):
                        assert "no-store" in response.headers.get("Cache-Control", ""), name
            return
        except (OSError, AssertionError):
            if attempt == 9:
                raise
            time.sleep(3)


def publish_web(source, expected, release, backup):
    assert not release.exists() and web_fingerprints(source) == expected
    previous = VHOST.read_text()
    replacement = task_vhost(previous, release)
    shutil.copytree(source, release)
    for old_asset in (SHARED_WEB / "assets").iterdir():
        staged = release / "assets" / old_asset.name
        if staged.exists():
            assert file_hash(staged) == file_hash(old_asset)
        elif old_asset.is_file():
            shutil.copy2(old_asset, staged)
    copied = {name: file_hash(release / name) for name in expected}
    assert copied == expected
    shutil.copy2(VHOST, backup / "nginx-development.conf")
    assert VHOST.read_text() == previous
    try:
        VHOST.write_text(replacement)
        run("nginx", "-t")
        run("systemctl", "reload", "nginx")
        verify_web(expected)
    except BaseException:
        VHOST.write_text(previous)
        run("nginx", "-t")
        run("systemctl", "reload", "nginx")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("qa", "deploy", "verify"))
    parser.add_argument("commit")
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--backend-commit", required=True)
    parser.add_argument("--web-commit", required=True)
    args = parser.parse_args()
    revisions = (args.commit, args.backend_commit, args.web_commit)
    assert os.geteuid() == 0 and all(re.fullmatch(r"[a-f0-9]{40}", revision) for revision in revisions)
    assert (TARGET["database"], TARGET["role"], TARGET["url"]) == (DATABASE, "qa", PORTAL)
    run_id = "tk" + args.commit[:8]
    stage = Path("/opt/steps-validation/nursery-dev_" + run_id)
    web = HERE.parents[1] / "task-web"
    release = Path("/var/www/task-development") / args.web_commit
    tool = file_hash(Path(__file__))
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert_idle()
        if args.action == "qa":
            installed, _ = assert_versions(DATABASE, HERE.parents[1], (MODULE,))
            web_proof = web_fingerprints(web)

            def review(config, database, user, folder, _port):
                inspect(config, database, user, folder, args.company_id, apply=True)
                assert modules(DATABASE) == installed
                return {"passed": sorted(CHECKS), "source_modules": installed, "web": web_proof,
                        "web_commit": args.web_commit, "backend_commit": args.backend_commit,
                        "tool": tool, "company_id": args.company_id,
                        "nginx_sha256": file_hash(VHOST)}

            check(run_id, commit=args.commit, upgrade_modules=(MODULE,), review=review,
                  protected_tables=PROTECTED_TABLES, test_module=MODULE)
        else:
            proof = json.loads((stage / "result.json").read_text())["browser"]
            assert proof["tool"] == tool and proof["company_id"] == args.company_id
            assert (proof["backend_commit"], proof["web_commit"]) == (args.backend_commit, args.web_commit)
            if args.action == "deploy":
                assert not release.exists() and file_hash(VHOST) == proof["nginx_sha256"]
                assert web_fingerprints(web) == proof["web"]
                task_vhost(VHOST.read_text(), release)
                BACKUPS.mkdir(mode=0o700, exist_ok=True)

                def settings(config, database, user, backup):
                    inspect(config, database, user, backup, args.company_id, apply=True)

                deploy(stage, args.commit, (MODULE,), PROTECTED_TABLES, review_checks=CHECKS,
                       backup_root=BACKUPS, minimum_tests=1, after_upgrade=settings)
                receipt = json.loads((stage / "deployed.json").read_text())
                publish_web(web, proof["web"], release, Path(receipt["backup"]))
            receipt = json.loads((stage / "deployed.json").read_text())
            assert modules(DATABASE)[MODULE] == receipt["versions"][MODULE]
            verify_web(proof["web"])
            inspect(Path(TARGET["config"]), DATABASE, get_user(TARGET["service"]), stage, args.company_id)
            print("TASK_REVIEW_OK", receipt["versions"], args.web_commit, flush=True)


if __name__ == "__main__":
    main()

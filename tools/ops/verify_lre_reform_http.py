"""Exercise the real LRE download route using a temporary isolated-copy session."""
import csv
import io
import json
import os
from pathlib import Path
import pwd
import signal
import subprocess
import time
import urllib.error
import urllib.request

from move_ecoplantas_to_development import odoo
import test_nursery_development as qa


SETUP = r'''
import json
from datetime import date
from pathlib import Path
from odoo import http
from odoo.exceptions import UserError
from odoo.addons.step_hr_lre_reform.tools.lre import RULE_CODES

# Prefer a payable recent period containing medical leave, then any payable period.
env.cr.execute("""
    SELECT p.company_id, date_trunc('month', p.date_from)::date,
           count(*) FILTER (WHERE EXISTS (
               SELECT 1 FROM hr_payslip_worked_days w JOIN hr_work_entry_type t ON t.id=w.work_entry_type_id
               WHERE w.payslip_id=p.id AND w.number_of_days>0 AND t.code IN ('LIC','ACCTR'))), count(*)
    FROM hr_payslip p WHERE p.state IN ('done','paid') AND p.date_from >= date '2025-08-01'
    GROUP BY 1,2 ORDER BY 3 DESC, 4 ASC, 2 DESC
""")
candidates = sorted(env.cr.fetchall(), key=lambda item: (not bool(item[2]), item[3], -item[1].toordinal()))
users = env['res.users'].search([('active','=',True),('share','=',False),('id','!=',1)])
for company_id, period, license_count, _ in candidates:
    company = env['res.company'].browse(company_id)
    for manager in users:
        if company not in manager.company_ids or not manager.has_group('step_hr_remuneration_book.group_remuneration_book_full'):
            continue
        context = dict(env.context, allowed_company_ids=[company_id], tracking_disable=True, mail_create_nosubscribe=True)
        business = env(user=manager, su=False, context=context)
        wizard = business['step.hr.remuneration.book.wizard'].create({
            'company_id': company_id, 'month': str(period.month), 'year': period.year, 'mode':'full',
        })
        try:
            slips = wizard._payslips()
            action = wizard.action_download_official_csv()
        except UserError:
            continue
        break
    else:
        continue
    break
else:
    raise AssertionError('No authorized completed payroll period in the isolated copy')
# Fixture only: assume incorporation for these contracts so the revised route can run.
# No actual original contract fields, amounts, audit stamps, or affiliation records are altered.
assert env.cr.dbname.startswith('ECOPLANTAS_DEV_QA_')
env.cr.execute("UPDATE hr_contract SET step_ssp='yes', step_ssp_date=GREATEST(date_start,date '2025-08-01') WHERE id=ANY(%s)", (slips.contract_id.ids,))
assert env.cr.rowcount == len(slips.contract_id)
current = http.root.session_store.new()
current.update({'db':env.cr.dbname, 'uid':manager.id, 'login':manager.login,
                'context':dict(manager.with_user(manager).context_get(), allowed_company_ids=[company_id]),
                'session_token':manager._compute_session_token(current.sid)})
http.root.session_store.save(current)
secret = Path(SECRET)
secret.write_text(json.dumps({'session_id':current.sid,'target':env.cr.dbname,'url':action['url'],
                              'company_id':company_id,'rows':len(slips),'license_count':license_count}))
env.cr.commit()
'''


def exercise(conf, db, user, stage, port):
    secret = stage / "lre-session.json"
    account = pwd.getpwnam(user)
    with secret.open("x"):
        secret.chmod(0o600)
    os.chown(secret, account.pw_uid, account.pw_gid)
    odoo(conf, db, user, qa.ODOO, stage / "lre-session-create.log",
         "SECRET = " + repr(str(secret)) + "\n" + SETUP)
    session = json.loads(secret.read_text())
    origin = "http://127.0.0.1:" + str(port)
    assert session["target"] == db and session["url"].startswith("/step/payroll/remuneration-book/official-csv?")
    with (stage / "lre-http-server.log").open("w") as log:
        server = subprocess.Popen(["sudo", "-u", user, "/usr/bin/python3.10", qa.ODOO,
                                   "-c", str(conf), "-d", db], stdout=log, stderr=subprocess.STDOUT,
                                  cwd="/tmp", start_new_session=True)
        try:
            cookie = f"session_id={session['session_id']}; cids={session['company_id']}"
            for _ in range(90):
                assert server.poll() is None, "Isolated HTTP server stopped"
                try:
                    with urllib.request.urlopen(origin + "/web/login", timeout=5) as response:
                        if response.status == 200:
                            break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(2)
            else:
                raise TimeoutError("Isolated HTTP server did not become ready")
            request = urllib.request.Request(origin + session["url"], headers={"Cookie":cookie})
            with urllib.request.urlopen(request, timeout=120) as response:
                assert response.status == 200 and response.headers.get("Content-Type", "").startswith("text/csv"), "LRE download did not return a CSV"
                assert response.headers.get("Cache-Control") == "no-store"
                rows = list(csv.reader(io.StringIO(response.read().decode("cp1252")), delimiter=";"))
            header_path = qa.HERE.parents[1] / "step_hr_lre_reform/tools/official_header.csv"
            with header_path.open(encoding="utf-8", newline="") as stream:
                expected = next(csv.reader(stream, delimiter=";"))
            assert rows[0] == expected and len(rows) == session["rows"] + 1
            assert all(len(row) == 153 for row in rows[1:])
            assert all(row[42] == "Si" and row[43] for row in rows[1:])
            medical = sum(int(row[41]) > 0 for row in rows[1:])
            if session["license_count"]:
                assert medical, "No medical base was produced for the certified period"
            result = {"rows": len(rows) - 1, "columns": len(expected), "medical_rows": medical,
                      "download_verified": True}
            (stage / "lre-http-proof.json").write_text(json.dumps(result))
            return result
        finally:
            if server.poll() is None:
                os.killpg(server.pid, signal.SIGTERM)
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(server.pid, signal.SIGKILL)
                    server.wait(timeout=10)
            revoke = f"""
import json
from pathlib import Path
from odoo import http
file = Path({str(secret)!r})
if file.stat().st_size:
    session = http.root.session_store.get(json.loads(file.read_text())['session_id'])
    if session.get('db') == env.cr.dbname:
        http.root.session_store.delete(session)
env.cr.rollback()
"""
            odoo(conf, db, user, qa.ODOO, stage / "lre-session-revoke.log", revoke)
            secret.unlink()

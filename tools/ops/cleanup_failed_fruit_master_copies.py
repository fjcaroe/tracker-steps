"""Retire only this task's failed private copies, retaining their source dumps and logs."""
import argparse
import fcntl
import json
from pathlib import Path
import shutil
import subprocess

RUNS = {'t247_7a4fe83a': '7a4fe83a3943a98ed1d76b3ba7d233b44ffaa4d0',
        't247_v2': '94297b605c41f843754ade709a4cd949dd232ee2',
        't247_v3': '2612f3b45fcd22e9f3c2a79614e04bc14a179650'}
ROOT = Path('/opt/steps-validation')


def query(statement):
    return subprocess.check_output(['sudo', '-u', 'postgres', 'psql', '-XAt', '-d', 'postgres',
                                    '-v', 'ON_ERROR_STOP=1', '-c', statement], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    results = []
    with open('/run/lock/steps-environments.lock', 'a') as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        for run_id, commit in RUNS.items():
            stage = ROOT / ('management_development_' + run_id)
            assert stage.resolve() == stage and stage.parent == ROOT and not stage.is_symlink()
            assert not (stage / 'qa_passed.json').exists(), 'Never remove an accepted copy'
            assert json.loads((stage / 'addons/release.json').read_text())['commit'] == commit
            database = 'MANAGEMENT_QA_DEVELOPMENT_' + run_id
            assert query("SELECT count(*) FROM pg_stat_activity WHERE datname='%s'" % database) == '0'
            exists = query("SELECT count(*) FROM pg_database WHERE datname='%s'" % database) == '1'
            data = stage / 'data'
            assert data.resolve() == data and data.parent == stage and not data.is_symlink()
            assert (stage / 'source.dump').is_file() and (stage / 'baseline.json').is_file()
            row = {'database': database, 'existed': exists, 'applied': args.apply,
                   'source_dump_and_logs_retained': True}
            if args.apply:
                subprocess.run(['pg_restore', '--file=/dev/null', str(stage / 'source.dump')], check=True)
                if exists:
                    subprocess.run(['sudo', '-u', 'postgres', 'dropdb', '--', database], check=True)
                if data.exists():
                    shutil.rmtree(data)
                (stage / 'failed_copy_retired.json').write_text(json.dumps(row, indent=2))
            results.append(row)
    print('FRUIT_MASTER_FAILED_COPIES ' + json.dumps(results))


if __name__ == '__main__':
    main()

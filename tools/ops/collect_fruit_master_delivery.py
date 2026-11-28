"""Collect the immutable fruit master delivery proofs without copying secrets."""
import argparse
import configparser
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('release_root', type=Path)
parser.add_argument('run_id')
args = parser.parse_args()
base = args.release_root.resolve()
assert base.parent == Path('/opt/steps-validation') and base.name.startswith('t247-release-')
assert re.fullmatch(r't247_[a-z0-9_]+', args.run_id)
with tarfile.open(base / 'release.tar.gz') as archive:
    proof = json.load(archive.extractfile('release.json'))
assert proof['versions'] == {'step_packing_fruit_masters': '18.0.1.0.0'}
sha = hashlib.sha256((base / 'release.tar.gz').read_bytes()).hexdigest()
output = base / 'delivery'
assert not output.is_symlink()
output.mkdir(mode=0o700, exist_ok=True)
(output / 'release.json').write_text(json.dumps(proof, indent=2))
registry = json.loads(Path(__file__).with_name('environments.json').read_text())
results = {}
native_groups = {}
for target in ('development', 'cerro', 'qa-cerro'):
    stage = base.parent / ('management_' + target + '_' + args.run_id)
    passed = json.loads((stage / 'qa_passed.json').read_text())
    assert passed['commit'] == proof['commit'] and passed['release_sha256'] == sha and passed['business_preserved']
    backups = []
    for candidate in Path('/opt/steps_backups').glob('management_' + target + '_*/deployment.json'):
        deployment = json.loads(candidate.read_text())
        if deployment['commit'] == proof['commit'] and deployment['sha256'] == sha:
            backups.append(candidate)
    assert len(backups) == 1
    # Decode every object in the final recovery dump, without exposing its data.
    subprocess.run(['pg_restore', '--file=/dev/null',
                    str(backups[0].parent / 'database.dump')], check=True)
    files = {'qa.json': stage / 'qa_passed.json', 'qa.log': Path(passed['log']),
             'deployment.json': backups[0],
             'live-verification.log': stage / ('verify-' + registry['environments'][target]['database'] + '.log')}
    for suffix, source in files.items():
        assert source.is_file()
        shutil.copyfile(source, output / (target + '-' + suffix))
    results[target] = {'backup': str(backups[0].parent), 'copy': passed['database'],
                       'stage': str(stage), 'dump_fully_decoded': True}
    entry = registry['environments'][target]
    config = configparser.ConfigParser(interpolation=None)
    config.read(entry['config'])
    assert config['options']['db_name'] == entry['database']
    roots = [Path(p.strip()) for p in config['options']['addons_path'].split(',')]
    native = next(p / 'step_packing' for p in roots if (p / 'step_packing/__manifest__.py').exists())
    version = subprocess.check_output(['sudo', '-u', 'postgres', 'psql', '-XAt', '-d', entry['database'], '-c',
        "SELECT latest_version FROM ir_module_module WHERE name='step_packing' AND state='installed'"], text=True).strip()
    native_groups[target] = {'version': version, 'files': {name: hashlib.sha256(
        (native / name).read_bytes().replace(b'\r\n', b'\n')).hexdigest() for name in (
            'models/step_packing_caliber_group.py', 'views/step_packing_caliber_group_views.xml')}}
assert {p['version'] for p in native_groups.values()} == {'18.0.1.1.0'}
assert len({json.dumps(p['files'], sort_keys=True) for p in native_groups.values()}) == 1
(output / 'native-groups.json').write_text(json.dumps(native_groups, indent=2))
pair = subprocess.run(['python3', str(Path(__file__).with_name('verify_cerro_release_pair.py')),
    '--module', 'step_packing_fruit_masters', '--output', str(output / 'pair.json')], check=True, capture_output=True, text=True)
isolation = subprocess.run(['python3', str(Path(__file__).with_name('provision_cerro_qa.py')), 'verify'],
                           check=True, capture_output=True, text=True)
(output / 'isolation.log').write_text(isolation.stdout + isolation.stderr)
assert all(marker in isolation.stdout for marker in (
    'CUSTOMER_QA_VERIFY_OK', 'CUSTOMER_QA_EGRESS_BLOCKED', 'CUSTOMER_QA_SOURCE_DB_DENIED'))
(output / 'operations.json').write_text(json.dumps({'commit': proof['commit'], 'sha256': sha,
    'environments': results, 'helpers': {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
       for name in ('manage_management.py', 'verify_packing_fruit_masters.py', 'fruit_master_review_session.py')}}, indent=2))
print('FRUIT_MASTER_EVIDENCE_COLLECTED ' + str(output))

"""Remove explicit discarded QA filestore copies, retaining dumps and evidence."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import shutil

from move_ecoplantas_to_development import TARGET, config, query


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--nursery-sha', action='append', default=[])
    parser.add_argument('--product-token', action='append', default=[])
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    assert os.geteuid() == 0
    root = Path('/srv/odoo-data/managed-ticket-artifacts').resolve()
    targets = []
    for sha in args.nursery_sha:
        assert re.fullmatch(r'[a-f0-9]{8}', sha)
        targets.append((root / 'nursery-pending-validation' / ('nursery-dev_pt' + sha) / 'data',
                        'ECOPLANTAS_DEV_QA_pt' + sha))
    for token in args.product_token:
        assert re.fullmatch(r'pc[a-f0-9]{12}', token)
        targets.append((root / 't336-product-scope' / token / 'data', 'ECOPLANTAS_DEV_QA_' + token))
    with open('/run/lock/steps-environments.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        live_data = Path(config(TARGET['config'])['options']['data_dir']).resolve()
        for target, database in targets:
            assert target.name == 'data' and target.resolve() == target and target.is_relative_to(root)
            assert not live_data.is_relative_to(target), 'The live filestore must remain untouched'
            assert not query('postgres', "SELECT 1 FROM pg_database WHERE datname='" + database + "'"), database
            if not target.exists():
                continue
            size = sum(path.stat().st_size for path in target.rglob('*') if path.is_file())
            if args.apply:
                shutil.rmtree(target)
            print('QA_COPY_FILESTORE_REMOVED' if args.apply else 'QA_COPY_FILESTORE_CHECKED', database, size, flush=True)


if __name__ == '__main__':
    main()

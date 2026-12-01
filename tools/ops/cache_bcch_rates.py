"""Cache official public observations for the isolated Cerro review system."""
import argparse
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publication', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('bcch_publication', args.publication)
    publication = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publication)
    today = datetime.now(ZoneInfo('America/Santiago')).date()
    rates = publication.published_rates(publication.SERIES, today)
    document = {
        'source': publication.INDEX,
        'as_of': today.isoformat(),
        'rates': {code: {'date': day.isoformat(), 'clp': str(clp)} for code, (day, clp) in rates.items()},
    }
    args.output.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', dir=args.output.parent, encoding='utf-8', delete=False) as temp:
        path = Path(temp.name)
        json.dump(document, temp, ensure_ascii=False)
        temp.write('\n')
    try:
        path.chmod(0o644)
        os.replace(path, args.output)
    finally:
        path.unlink(missing_ok=True)
    print('BCCH_CACHE_READY date=%s series=%s' % (today, ','.join(rates)))


if __name__ == '__main__':
    main()

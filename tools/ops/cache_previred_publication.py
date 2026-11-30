"""Refresh the public-only Previred publication used by isolated Odoo."""

import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile


URL = "https://www.previred.com/indicadores-previsionales/"
ROOT = Path("/srv/odoo-data/previred-public")
DESTINATION = ROOT / "indicadores.html"


def main():
    assert os.geteuid() == 0 and ROOT.parent.is_mount()
    data = subprocess.check_output([
        "sudo", "-u", "odoo", "curl", "--fail", "--silent", "--show-error",
        "--max-time", "20", "--max-filesize", "2500000", "--proto", "=https", URL,
    ])
    assert b"journal-content-article" in data and b"Previred" in data
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ROOT.mkdir(mode=0o755, exist_ok=True)
        assert ROOT.resolve() == ROOT and ROOT.stat().st_uid == 0
        assert not ROOT.stat().st_mode & 0o022 and not DESTINATION.is_symlink()
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as file:
            path = Path(file.name)
            try:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
                path.chmod(0o444)
                path.replace(DESTINATION)
            finally:
                path.unlink(missing_ok=True)
    print("PREVIRED_PUBLIC_CACHE_OK " + hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()

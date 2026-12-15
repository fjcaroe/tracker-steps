"""Enable the existing, human-confirmed machine in Desarrollo without moving employees."""
import argparse
import fcntl
import os
from pathlib import Path
import pwd

from move_ecoplantas_to_development import TARGET, get_user, odoo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vehicle-id", type=int, required=True)
    parser.add_argument("--company-id", type=int, required=True)
    parser.add_argument("--expected-liters", type=float, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    assert TARGET["database"] == "LAB_TAREAS" and TARGET["role"] == "qa"
    assert args.vehicle_id > 0 and args.company_id > 0 and 0 < args.expected_liters < 1000
    assert args.artifacts.is_absolute() and args.artifacts.resolve().is_relative_to(Path("/srv/odoo-data/managed-ticket-artifacts"))
    args.artifacts.mkdir(mode=0o711, parents=True, exist_ok=True)
    backup = args.artifacts / ("machine-%s-before.json" % args.vehicle_id)
    os_user = get_user(TARGET["service"])
    if args.apply and not backup.exists():
        backup.touch(mode=0o600)
        owner = pwd.getpwnam(os_user)
        os.chown(backup, owner.pw_uid, owner.pw_gid)
    source = f"""
import json
from pathlib import Path
vehicle = env['fleet.vehicle'].browse({args.vehicle_id}).exists()
assert vehicle and vehicle.active and vehicle.company_id.id == {args.company_id}
assert vehicle.step_litros_hrmq == {args.expected_liters!r}, 'Confirmed consumption changed; review the human response'
fields = ['company_id', 'model_id', 'category_id', 'driver_id', 'step_litros_hrmq', 'es_maquina', 'write_date']
before = vehicle.read(fields)[0]
if {args.apply!r}:
    backup = Path({str(backup)!r})
    if not backup.stat().st_size:
        backup.write_text(json.dumps(before, default=str))
        backup.chmod(0o600)
    if not vehicle.es_maquina:
        vehicle.write({{'es_maquina': True}})
    after = vehicle.read(fields)[0]
    assert all(after[key] == value for key, value in before.items() if key not in ('es_maquina', 'write_date'))
    assert env['fleet.vehicle'].search_count([('id', '=', vehicle.id), ('company_id', '=', {args.company_id}), ('es_maquina', '=', True)]) == 1
    env.cr.commit()
    print('CONFIRMED_MACHINE_ENABLED', vehicle.id)
else:
    env.cr.rollback()
    print('CONFIRMED_MACHINE_CHECKED', vehicle.id, bool(vehicle.es_maquina))
"""
    with open("/run/lock/steps-environments.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        output = odoo(Path(TARGET["config"]), TARGET["database"], os_user,
                      "/opt/odoo18/odoo-bin", args.artifacts / ("apply.log" if args.apply else "check.log"), source)
        for line in output.splitlines():
            if line.startswith("CONFIRMED_MACHINE_"):
                print(line, flush=True)


if __name__ == "__main__":
    main()

"""Expected data corrections for the sales program upgrade, shared by copy and deployment."""
from pathlib import Path

from move_ecoplantas_to_development import query


def expected_cycle_product_links(database, rows):
    """Project only the product links the versioned migration will repair."""
    table = "step_nursery_cycle"
    info = rows.get(table)
    if not info or "product_id" not in info["columns"]:
        return rows
    version = query(database, "SELECT latest_version FROM ir_module_module WHERE name='step_nursery_operations'")
    if version != "18.0.1.38.0":
        return rows
    migration = Path(__file__).resolve().parents[2] / "step_nursery_operations/migrations/18.0.1.39.0/repair_cycle_product_links.sql"
    repairs = migration.read_text(encoding="utf-8")
    columns = ",".join(
        'coalesce(repairs.product_id, cycle.product_id) AS product_id' if column == "product_id" else f'cycle."{column}"'
        for column in info["columns"]
    )
    expected = query(database, f"""
        WITH repairs AS ({repairs})
        SELECT count(*)::text || ':' || md5(coalesce(string_agg(to_jsonb(t)::text, '' ORDER BY t.id), ''))
        FROM (SELECT {columns} FROM step_nursery_cycle cycle LEFT JOIN repairs ON repairs.id = cycle.id
              WHERE cycle.id <= {info['max_id']}) t
    """)
    return dict(rows, **{table: dict(info, rows=expected)})

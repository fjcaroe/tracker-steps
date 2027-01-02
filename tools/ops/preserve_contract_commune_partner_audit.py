"""Preserve contact audit metadata across native commune dependency installation."""
import json


def business_hash(query, database, original_columns):
    current_columns = set(query(database, """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema='public' AND table_name='res_partner'
    """).splitlines())
    assert set(original_columns) <= current_columns
    removed = sorted((current_columns - set(original_columns)) | {"write_uid", "write_date"})
    assert all(name.replace("_", "").isalnum() for name in removed)
    fields = ",".join("'" + name + "'" for name in removed)
    return query(database, f"""
        SELECT md5(COALESCE(string_agg((to_jsonb(p)-ARRAY[{fields}])::text, '|' ORDER BY id), ''))
        FROM res_partner p
    """)


def capture(query, database, output):
    columns = query(database, """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema='public' AND table_name='res_partner'
        ORDER BY column_name
    """).splitlines()
    metadata = json.loads(query(database, """
        SELECT COALESCE(jsonb_agg(jsonb_build_object('id', id, 'write_uid', write_uid,
                                'write_date', write_date) ORDER BY id), '[]')
        FROM res_partner
    """))
    state = {"columns": columns, "business_hash": business_hash(query, database, columns),
             "metadata": metadata}
    output.touch(mode=0o600, exist_ok=False)
    output.write_text(json.dumps(state))
    return state


def restore(query, database, state):
    assert business_hash(query, database, state["columns"]) == state["business_hash"], (
        "Native commune installation changed contact business data")
    metadata = json.dumps(state["metadata"])
    assert "$t402$" not in metadata
    literal = "$t402$" + metadata + "$t402$"
    # Odoo's native dependency installation recomputes address fields and stamps
    # existing contacts. Restore only audit values, after proving originals match.
    result = query(database, f"""
        WITH prior AS (
            SELECT * FROM jsonb_to_recordset({literal}::jsonb)
            AS t(id integer, write_uid integer, write_date timestamp)
        ), restored AS (
            UPDATE res_partner p SET write_uid=prior.write_uid, write_date=prior.write_date
            FROM prior WHERE p.id=prior.id
              AND (p.write_uid, p.write_date) IS DISTINCT FROM (prior.write_uid, prior.write_date)
            RETURNING p.id
        ) SELECT count(*) FROM restored
    """)
    print("T402_PARTNER_AUDIT_PRESERVED", int(result), flush=True)

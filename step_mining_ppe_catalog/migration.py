"""Adopt the original Studio catalog in place before loading the native module."""

from argparse import ArgumentParser
import json

from lxml import etree
from psycopg2 import connect, sql


OLD = "x_grupo_epp"
NEW = "step.ppe.group"
TABLE = "step_ppe_group"
OLD_LINK = "x_studio_grupo_epp"
LINK = "step_ppe_group_id"
FIELDS = {
    "x_name": "name",
    "x_active": "active",
    "x_studio_que_protege": "protection",
    "x_studio_sequence": "sequence",
}


def pre_init_hook(env):
    env.cr.execute("SELECT to_regclass(%s)", (OLD,))
    if env.cr.fetchone()[0]:
        raise RuntimeError("Run the versioned in-place EPP catalog migration before installation.")


def rename_column(cr, table, old, new):
    cr.execute(sql.SQL("ALTER TABLE {} RENAME COLUMN {} TO {}").format(
        sql.Identifier(table), sql.Identifier(old), sql.Identifier(new),
    ))


def prepare(cr):
    cr.execute("SELECT to_regclass(%s), to_regclass(%s)", (OLD, TABLE))
    legacy, native = cr.fetchone()
    if not legacy:
        return
    assert not native, "Reconcile parallel EPP catalogs before migrating"
    cr.execute("SELECT id FROM ir_model WHERE model=%s AND state='manual'", (OLD,))
    model_id, = cr.fetchone()
    cr.execute("SELECT name FROM ir_model_fields WHERE model_id=%s AND state='manual'", (model_id,))
    assert {row[0] for row in cr.fetchall()} == FIELDS.keys(), "Unknown attributes on the original EPP catalog"
    cr.execute("SELECT count(*) FROM base_automation WHERE model_id=%s AND active", (model_id,))
    assert cr.fetchone()[0] == 0, "Migrate active EPP automations first"

    # The table, sequence, primary key and inbound foreign keys retain their identities.
    cr.execute(sql.SQL("ALTER TABLE {} RENAME TO {}").format(sql.Identifier(OLD), sql.Identifier(TABLE)))
    cr.execute(sql.SQL("ALTER SEQUENCE {} RENAME TO {}").format(
        sql.Identifier(OLD + "_id_seq"), sql.Identifier(TABLE + "_id_seq"),
    ))
    for old, new in FIELDS.items():
        rename_column(cr, TABLE, old, new)
        cr.execute(
            "UPDATE ir_model_fields SET name=%s, state='base' WHERE model_id=%s AND name=%s",
            (new, model_id, old),
        )
    rename_column(cr, "product_template", OLD_LINK, LINK)
    cr.execute(
        "UPDATE ir_model_fields SET name=%s, state='base', related=replace(related,%s,%s) "
        "WHERE model IN ('product.template','product.product') AND name=%s",
        (LINK, OLD_LINK, LINK, OLD_LINK),
    )
    cr.execute("UPDATE ir_model SET state='base' WHERE id=%s", (model_id,))
    cr.execute("UPDATE ir_model_fields SET state='base' WHERE model_id=%s", (model_id,))
    cr.execute("UPDATE ir_model_fields SET relation=%s WHERE relation=%s", (NEW, OLD))

    # Retire this catalog's Studio views and entries while keeping historical actions and links.
    cr.execute("UPDATE ir_ui_view SET active=FALSE WHERE model=%s", (OLD,))
    cr.execute("SELECT id FROM ir_act_window WHERE res_model=%s", (OLD,))
    actions = [row[0] for row in cr.fetchall()]
    if actions:
        cr.execute(
            "UPDATE ir_ui_menu SET active=FALSE WHERE action=ANY(%s)",
            ([f"ir.actions.act_window,{ident}" for ident in actions],),
        )
        cr.execute("UPDATE ir_act_window SET view_id=NULL, search_view_id=NULL WHERE id=ANY(%s)", (actions,))
        cr.execute("DELETE FROM ir_act_window_view WHERE act_window_id=ANY(%s)", (actions,))

    cr.execute(
        "SELECT id, arch_db FROM ir_ui_view WHERE model IN ('product.template','product.product') "
        "AND arch_db::text LIKE %s",
        (f"%{OLD_LINK}%",),
    )
    for view_id, translations in cr.fetchall():
        arches = {}
        for lang, arch in translations.items():
            tree = etree.fromstring(arch)
            for node in tree.xpath("./xpath/field[@name=$field]", field=OLD_LINK):
                insertion = node.getparent()
                assert insertion.get("position") in ("before", "after", "inside")
                insertion.remove(node)
                if len(insertion) == 0 and not (insertion.text or "").strip():
                    insertion.getparent().remove(insertion)
            arches[lang] = etree.tostring(tree, encoding="unicode")
            assert OLD_LINK not in arches[lang], f"Unconverted EPP view {view_id}"
        cr.execute("UPDATE ir_ui_view SET arch_db=%s::jsonb WHERE id=%s", (json.dumps(arches), view_id))

    # Generic references include chatter, activities, attachments and external identifiers.
    cr.execute(
        "SELECT table_name,column_name FROM information_schema.columns WHERE table_schema='public' "
        "AND data_type IN ('text','character varying') "
        "AND column_name IN ('model','model_name','res_model','res_model_name','model_id','application_model')"
    )
    for table, column in cr.fetchall():
        cr.execute(sql.SQL("UPDATE {} SET {}=%s WHERE {}=%s").format(
            sql.Identifier(table), sql.Identifier(column), sql.Identifier(column),
        ), (NEW, OLD))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("database")
    args = parser.parse_args()
    with connect(dbname=args.database) as connection, connection.cursor() as cr:
        prepare(cr)


if __name__ == "__main__":
    main()

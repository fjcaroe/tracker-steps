"""Compare the original EPP group, product links and business data across the migration."""


def snapshot_catalog(query, database, business):
    legacy = query(database, "SELECT to_regclass('public.x_grupo_epp') IS NOT NULL") == "t"
    names = ("x_name", "x_active", "x_studio_sequence", "x_studio_que_protege") if legacy else (
        "name", "active", "sequence", "protection",
    )
    table = "x_grupo_epp" if legacy else "step_ppe_group"
    link = "x_studio_grupo_epp" if legacy else "step_ppe_group_id"
    model = "x_grupo_epp" if legacy else "step.ppe.group"
    group_row = f"jsonb_build_array(id,{','.join(names)},create_uid,write_uid,create_date,write_date)"

    def digest(table_name, row="to_jsonb(t)", condition="true"):
        return query(database, "SELECT md5(coalesce(jsonb_agg(" + row + " ORDER BY id)::text,'[]')) "
                     "FROM " + table_name + " t WHERE " + condition)

    result = {
        name: digest(name, "to_jsonb(t)-ARRAY['x_studio_grupo_epp','step_ppe_group_id','step_mining_task']"
                     if name == "product_template" else "to_jsonb(t)")
        for name in business
    }
    result["ppe_groups"] = digest(table, group_row)
    result["ppe_links"] = digest("product_template", f"jsonb_build_array(id,{link})", f"{link} IS NOT NULL")
    result["ppe_chatter"] = digest("mail_message", "to_jsonb(t)-'model'", f"model='{model}'")
    return result

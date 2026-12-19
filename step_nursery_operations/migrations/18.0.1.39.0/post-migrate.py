from pathlib import Path


def migrate(cr, version):
    # Preserve both historical species records. The coded master supplies the
    # commercial identity when two records of one company already share a name.
    cr.execute("""
        WITH candidates AS (
            SELECT duplicate.id, min(principal.id) AS principal_id
            FROM step_especie duplicate
            JOIN step_especie principal ON principal.id <> duplicate.id
                AND principal.company_id = duplicate.company_id
                AND principal.type_especie = duplicate.type_especie
                AND lower(trim(principal.name)) = lower(trim(duplicate.name))
            WHERE coalesce(trim(duplicate.cod_especie), '') = ''
              AND coalesce(trim(principal.cod_especie), '') <> ''
              AND duplicate.step_nursery_equivalent_species_id IS NULL
              AND principal.step_nursery_equivalent_species_id IS NULL
              AND EXISTS (SELECT 1 FROM step_nursery_cycle WHERE species_id = duplicate.id)
              AND EXISTS (SELECT 1 FROM step_nursery_cycle WHERE species_id = principal.id)
            GROUP BY duplicate.id HAVING count(*) = 1
        )
        UPDATE step_especie AS species
        SET step_nursery_equivalent_species_id = candidates.principal_id
        FROM candidates WHERE species.id = candidates.id
    """)
    repair = Path(__file__).with_name("repair_cycle_product_links.sql").read_text(encoding="utf-8")
    cr.execute("""
        WITH repairs AS (%s)
        UPDATE step_nursery_cycle AS cycle SET product_id = repairs.product_id
        FROM repairs WHERE cycle.id = repairs.id
    """ % repair)
    # Preserve the existing version history. A pre-existing program containing
    # only maquila items is classified as such; empty drafts default to General.
    cr.execute("""
        UPDATE step_nursery_sales_program AS program SET program_type = 'maquila'
        WHERE EXISTS (SELECT 1 FROM step_nursery_sales_program_line WHERE program_id = program.id)
          AND NOT EXISTS (
            SELECT 1 FROM step_nursery_sales_program_line line
            JOIN product_product product ON product.id = line.product_id
            JOIN product_template template ON template.id = product.product_tmpl_id
            JOIN product_category category ON category.id = template.categ_id
            WHERE line.program_id = program.id AND NOT coalesce(category.step_nursery_maquila, false)
          )
    """)
    cr.execute("""
        UPDATE step_nursery_sales_program_line AS line
        SET program_type = program.program_type
        FROM step_nursery_sales_program AS program WHERE line.program_id = program.id
          AND line.program_type IS DISTINCT FROM program.program_type
    """)

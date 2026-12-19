SELECT cycle.id, min(product.id) AS product_id
FROM step_nursery_cycle cycle
JOIN product_product previous ON previous.id = cycle.product_id
JOIN product_template previous_template ON previous_template.id = previous.product_tmpl_id
JOIN step_nursery_cycle other ON other.id <> cycle.id AND other.product_id = previous.id
    AND other.company_id = cycle.company_id AND other.species_id = cycle.species_id
    AND other.season_id = cycle.season_id
    AND lower(trim(other.name)) IN (lower(trim(previous_template.name->>'en_US')), lower(trim(previous_template.name->>'es_CL')))
JOIN product_template candidate ON candidate.company_id = cycle.company_id AND candidate.sale_ok
    AND candidate.categ_id = previous_template.categ_id
    AND lower(trim(cycle.name)) IN (lower(trim(candidate.name->>'en_US')), lower(trim(candidate.name->>'es_CL')))
JOIN product_product product ON product.product_tmpl_id = candidate.id AND product.active AND product.id <> previous.id
WHERE NOT EXISTS (SELECT 1 FROM step_nursery_sales_program_line line WHERE line.cycle_id = cycle.id)
  AND NOT EXISTS (SELECT 1 FROM step_nursery_cycle used WHERE used.product_id = product.id
    AND used.company_id = cycle.company_id AND used.species_id = cycle.species_id AND used.season_id = cycle.season_id)
GROUP BY cycle.id
HAVING count(DISTINCT product.id) = 1

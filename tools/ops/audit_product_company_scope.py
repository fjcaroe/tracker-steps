"""Audit an explicit private product/company list without changing master records."""
import argparse
import json
from pathlib import Path

from move_ecoplantas_to_development import TARGET, get_user, odoo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    assert TARGET['database'] == 'LAB_TAREAS' and TARGET['role'] == 'qa'
    source = "PLAN = " + repr(plan) + "\n" + r'''
import json
from collections import defaultdict
company = env['res.company'].browse(PLAN['company_id']).exists()
assert company and company.name == PLAN['company_name']
products = env['product.template'].with_context(active_test=False)
matched, missing, ambiguous = [], [], []
for row in PLAN['products']:
    candidates = products.search([('default_code', '=', row['code'])]) if row['code'] else products.search([('name', '=', row['name'])])
    exact = candidates.filtered(lambda product: product.name.strip() == row['name'].strip())
    if len(exact) > 1 and row.get('category'):
        exact = exact.filtered(lambda product: product.categ_id.complete_name == row['category'])
    if len(exact) == 1:
        product = exact
        matched.append(dict(row, template_id=product.id, variant_ids=product.with_context(active_test=False).product_variant_ids.ids,
                            current_company_id=product.company_id.id))
    elif not exact:
        missing.append(dict(row, candidates=[dict(id=p.id, name=p.name, company_id=p.company_id.id) for p in candidates]))
    else:
        ambiguous.append(dict(row, template_ids=exact.ids))
template_ids = [row['template_id'] for row in matched]
variant_ids = [variant for row in matched for variant in row['variant_ids']]
foreign = []
# Stored many-to-one references cover native transactional, stock and master
# records; related company domains let Odoo resolve companies through parents.
fields = env['ir.model.fields'].search([('relation', 'in', ['product.product', 'product.template']), ('ttype', '=', 'many2one'), ('store', '=', True)])
for field in fields:
    if field.model not in env:
        continue
    model = env[field.model].with_context(active_test=False)
    if model._transient or not model._auto or 'company_id' not in model._fields or field.name not in model._fields:
        continue
    ids = variant_ids if field.relation == 'product.product' else template_ids
    records = model.search([(field.name, 'in', ids), ('company_id', '!=', False), ('company_id', '!=', company.id)])
    if records:
        foreign.append({'model': field.model, 'field': field.name, 'count': len(records),
            'company_ids': records.company_id.ids,
            'template_ids': (records[field.name].product_tmpl_id if field.relation == 'product.product' else records[field.name]).ids})
report = {'company_id': company.id, 'company_name': company.name, 'requested': len(PLAN['products']),
          'matched': matched, 'missing': missing, 'ambiguous': ambiguous, 'foreign_references': foreign}
print('PRODUCT_COMPANY_AUDIT ' + json.dumps(report, ensure_ascii=False))
env.cr.rollback()
'''
    args.log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = odoo(Path(TARGET['config']), TARGET['database'], get_user(TARGET['service']),
                  '/opt/odoo18/odoo-bin', args.log, source)
    report = json.loads(next(line.split(' ', 1)[1] for line in output.splitlines() if line.startswith('PRODUCT_COMPANY_AUDIT ')))
    result = args.log.with_suffix('.json')
    result.write_text(json.dumps(report, ensure_ascii=False))
    result.chmod(0o600)
    print('PRODUCT_COMPANY_AUDITED', report['requested'], len(report['matched']),
          len(report['missing']), len(report['ambiguous']), len(report['foreign_references']), str(result))


if __name__ == '__main__':
    main()

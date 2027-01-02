"""Test and promote the same agricultural management package without downgrades.

Private overlays avoid replacing addon roots shared with production. A passed
clone, unchanged source/config baseline, lease and backup are required to promote.
"""
import argparse
import ast
import configparser
from contextlib import nullcontext
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import subprocess
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent
MODULES = ('step_management_costs', 'step_management_costs_agriculture', 'step_management_costs_machinery',
           'step_management_costs_tracker', 'step_agriculture_catalogs', 'step_management_costs_producers')
BUSINESS = ('step_management_operational_budget', 'step_management_budget_line', 'step_management_budget_center',
            'step_management_estimation', 'step_management_estimation_line', 'step_management_historical_cost',
            'step_management_plan', 'step_management_production_order', 'step_management_crop_program')
PAYROLL_CASE = None
PAYROLL_COMPANY_KEY = None
MONTHLY_FRUIT_PLAN = None
PROFORMA_POLICY_PLAN = None
SHARED_PRODUCER_RECEPTION = None
PREVIRED_CASES = []
PREVIRED_RULE_PLAN = []
SETTINGS = False
PRODUCERS = False
PACKING_INITIAL_MIGRATION = False
EXPORT_SALE_ADDITION = False
EXPORT_PORT_ADDITIONS = False
TICKET_REVISION = ''
SALE_FORMAT_INITIAL = False
CLIENT_REVISION_INITIAL = False
CONTRACT_REPORT_INITIAL = False
FRUIT_REPORTS_INITIAL = False
ESTIMATE_REVISION_INITIAL = False
DAILY_ESTIMATE_INITIAL = False
SHIPMENT_PROVISION_INITIAL = False
BUDGET_DESIGN_INITIAL = False
DOCUMENT_DESIGN_INITIAL = False
SHIPPING_DESIGN_INITIAL = False
SHIPPING_ANALYTIC_BASELINE = None
SAG_PROTOTYPE_INITIAL = False
TRACEABILITY_INITIAL = False
PROMOTION_COLUMNS = {}
BPA_INVENTORY_INITIAL = False
AGRICULTURE_SOURCE = None
AGRICULTURE_COLUMNS = None
MATERIAL_HIERARCHY_PLAN = {}
PACKING_CONFIG_LIMITS = {}
PACKING_INACTIVE_TYPES = {}
PACKING_TICKET_SCHEMA = None
PACKING_TICKET_SOURCE = None
PACKING_ANALYTIC_PLAN_MAX = 0


def run(*command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def query(database, sql):
    # stdin also supports the large preservation query without argv limits.
    return subprocess.run(['sudo', '-u', 'postgres', 'psql', '-v', 'ON_ERROR_STOP=1', '-d', database, '-At'],
                          input=sql, text=True, check=True, stdout=subprocess.PIPE).stdout.strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_hash(path):
    digestor = hashlib.sha256()
    for file in sorted(path.rglob('*')):
        if file.is_file() and file.suffix in {'.py', '.xml', '.csv', '.js', '.scss', '.css'} and '__pycache__' not in file.parts:
            digestor.update(str(file.relative_to(path)).encode())
            digestor.update(file.read_bytes().replace(b'\r\n', b'\n'))
    return digestor.hexdigest()


def verify_development_budget_source(registry, staged, proof):
    """Promote the budget module already running in Development."""
    development = registry['environments'][registry['policy']['qa']]
    config = configparser.ConfigParser(interpolation=None)
    config.read(development['config'])
    assert config['options']['db_name'] == development['database']
    module = 'step_budget_design'
    version = query(development['database'],
                    "SELECT latest_version FROM ir_module_module WHERE name='step_budget_design' AND state='installed'")
    assert version == proof['versions'][module], 'Budget version differs from Development'
    roots = [Path(item.strip()) for item in config['options']['addons_path'].split(',')]
    source = next(root / module for root in roots if (root / module / '__manifest__.py').is_file())
    assert tree_hash(source) == tree_hash(staged / module), 'Budget source differs from Development'
    for file, expected in proof['files'].items():
        assert digest(source.parent / file) == expected, file + ' differs from Development'


def agriculture_migrate(action, database, source):
    return run('/usr/bin/python3.10', str(source / 'migrate_schema.py'), action, database)

def repair_receipt_lots(base, options, database, source, opts, stage, plan, output=False):
    helper = 'repair_packing_output_lots.py' if output else 'repair_reception_lots.py'
    marker = 'PACKING_OUTPUT_LOT_REPAIR_OK ' if output else 'RECEPTION_LOT_REPAIR_OK '
    script = (HERE / helper).read_text()
    header = "import json,sys\nsys.path.insert(0,%r)\nplan=json.loads(%r)\n" % (str(HERE), plan.read_text())
    footer = "\nresult=repair(env,plan)\nenv.cr.commit()\nprint(%r+json.dumps(result))\n" % marker
    result = run(*(base + ['shell'] + options + ['-d', database, '--db-filter=^' + database + '$',
        '--addons-path=' + str(source) + ',' + opts['addons_path'], '--log-level=error']),
        input=header + script + footer, text=True, capture_output=True)
    (stage / ('lot-repair-' + database + '.log')).write_text(result.stdout + result.stderr)
    assert marker in result.stdout, 'Approved lot repair failed'
    print(next(line for line in result.stdout.splitlines() if line.startswith(marker)), flush=True)


def run_receipt_product_case(base, options, database, source, opts, stage, plan, phase):
    helper = HERE / 'receipt_product_case.py'
    header = 'import json,sys\nsys.path.insert(0,%r)\nCASE=json.loads(%r)\nPHASE=%r\n' % (
        str(HERE), plan.read_text(), phase)
    data = ['--data-dir=' + str(stage / 'data')] if phase == 'rehearse' else []
    command = base + ['shell'] + options + data + [
        '-d', database, '--db-filter=^' + database + '$',
        '--addons-path=' + str(source) + ',' + opts['addons_path'], '--log-level=error',
    ]
    result = subprocess.run(command, input=header + helper.read_text(), text=True, capture_output=True)
    (stage / ('t196-' + phase + '.log')).write_text(result.stdout + result.stderr)
    marker = next((line for line in result.stdout.splitlines() if line.startswith('T196_CASE_OK ')), None)
    assert result.returncode == 0 and marker, result.stderr[-4000:]
    print(marker, flush=True)


def agriculture_snapshot(database):
    command = ['/usr/bin/python3.10', str(AGRICULTURE_SOURCE / 'migrate_schema.py'), 'snapshot', database]
    if AGRICULTURE_COLUMNS.exists():
        command += ['--baseline', str(AGRICULTURE_COLUMNS)]
    result = run(*command, text=True, capture_output=True)
    proof = json.loads(result.stdout)
    if not AGRICULTURE_COLUMNS.exists():
        AGRICULTURE_COLUMNS.write_text(json.dumps(proof))
    return proof


def shipping_analytic_baseline(database):
    return json.loads(query(database, """
        WITH eligible AS (
            SELECT o.id, o.company_id, o.export_folio
              FROM sale_order o JOIN res_company c ON c.id=o.company_id
             WHERE c.export_folio_mode='shared' AND o.export_folio>0 AND o.state<>'cancel'
               AND (o.step_export_sale OR o.step_export_sales_program_id IS NOT NULL
                    OR o.step_export_shipment_id IS NOT NULL)
        ), shipments AS (
            SELECT s.id, s.folio_sale_order_id, s.provision_analytic_account_id
              FROM step_export_export s JOIN eligible o
                ON s.folio_sale_order_id=o.id AND s.company_id=o.company_id
        )
        SELECT json_build_object(
            'account_max', (SELECT coalesce(max(id), 0) FROM account_analytic_account),
            'orders', ARRAY(SELECT id FROM eligible ORDER BY id),
            'shipments', ARRAY(SELECT id FROM shipments
                              WHERE provision_analytic_account_id IS NULL ORDER BY id),
            'source', (SELECT md5(coalesce(string_agg(e::text, '|' ORDER BY e.id), '')) FROM eligible e),
            'existing', (SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t.id), '')) FROM shipments t),
            'accounts', (SELECT md5(coalesce(string_agg(a::text, '|' ORDER BY a.id), ''))
                           FROM account_analytic_account a)
        )
    """))


def run_ppe_catalog_migration(source, database):
    script = source / 'step_mining_ppe_catalog' / 'migration.py'
    run('sudo', '-u', 'postgres', '/usr/bin/python3.10', '-', database, input=script.read_bytes())


def snapshot(database):
    if TICKET_REVISION == 'mining-ppe-catalog':
        from ppe_catalog_snapshot import snapshot_catalog
        return snapshot_catalog(query, database, BUSINESS)
    if TICKET_REVISION == 'product-bpa':
        result = run('sudo', '-u', 'postgres', '/usr/bin/python3.10', str(BPA_SOURCE / 'migrate_schema.py'), 'snapshot', database, '--baseline', str(BPA_BASELINE), text=True, capture_output=True)
        return json.loads(result.stdout)
    if TICKET_REVISION == "agriculture-records":
        return agriculture_snapshot(database)
    existing = set(query(database, "SELECT tablename FROM pg_tables WHERE schemaname='public'").splitlines())
    current_columns = {}
    if TICKET_REVISION in ('budget-design', 'weekly-planning', 'contract-communes') or TICKET_REVISION in ('sag-traceability', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency'):
        current_columns = json.loads(query(database, "SELECT json_object_agg(table_name,cols) FROM (SELECT table_name,json_agg(column_name) cols FROM information_schema.columns WHERE table_schema='public' GROUP BY table_name) s"))
    statements = []
    for table in BUSINESS:
        assert re.fullmatch('[a-z_][a-z0-9_]*', table), 'Invalid preservation table'
        if table in existing:
            row = 'jsonb_strip_nulls(to_jsonb(t))' if PRODUCERS else 'to_jsonb(t)' if SETTINGS else "(to_jsonb(t)-ARRAY['center_id','cost_center_id','write_date'])"
            if TICKET_REVISION == 'stock-count-policy':
                if table in ('product_template', 'product_category'):
                    row = "(to_jsonb(t)-ARRAY['step_count_frequency','step_count_weekday','step_count_week','step_count_month','step_count_override'])"
                elif table in ('stock_move', 'stock_quant'):
                    row = "(to_jsonb(t)-'step_count_plan_id')"
            if TICKET_REVISION == 'weekly-planning':
                row = "jsonb_strip_nulls(to_jsonb(t))"
            if TICKET_REVISION == 'weekly-planning' and table == 'step_management_plan_line':
                row = "(to_jsonb(t)-ARRAY['activity','product_id','season','species','variety','amount_clp','amount_usd','missing_conversion','calendar_mismatch','activity_id','season_id','species_id','variety_id'])"
            if TICKET_REVISION == 'mining-project-budget' and table == 'project_project':
                row = "(to_jsonb(t)-ARRAY['mining_project','mining_contract_id','mining_rate_id','mining_budget_date'])"
            if TICKET_REVISION == 'mining-machinery':
                row = "(to_jsonb(t)-ARRAY['step_mining_work','step_mining_project_id','step_mining_category_id','step_mining_vehicle_kind','step_mining_task_id','step_mining_activity_id','step_mining_product_id','step_mining_quantity'])"
            if TICKET_REVISION == 'mining-personnel':
                row = "(to_jsonb(t)-ARRAY['step_mining_company','step_mining_license_class','step_mining_license_number','step_mining_license_expiry','step_mining_operator','step_mining_driver'])"
            if TICKET_REVISION == 'job-company-cost' and table == 'hr_job':
                row = ("(to_jsonb(t)-ARRAY['step_cost_period','step_cost_calendar_id','step_cost_scheme',"
                       "'step_cost_wage','step_cost_gratuity','step_cost_other_taxable','step_cost_other_nontaxable',"
                       "'step_cost_overtime_rate','step_cost_overtime_limit'])")
            if TICKET_REVISION == 'machinery-category-cost' and table == 'fleet_vehicle_model_category':
                row = ("(to_jsonb(t)-ARRAY['step_fuel_product_id','step_fuel_liters_per_hour','step_fuel_unit_cost',"
                       "'step_standard_monthly_hours','step_fuel_kilometers_per_liter','step_standard_monthly_kilometers'])")
            if TICKET_REVISION in ('previred-simpledigital', 'previred-revision') and table == 'hr_salary_rule':
                row = "(to_jsonb(t)-'step_previred_family_retroactive')"
            if TICKET_REVISION == 'payroll-contract-cause' and table == 'hr_contract':
                row = ("(CASE WHEN to_jsonb(t)->>'termination_cause_id' IS NULL "
                       "THEN to_jsonb(t)-'termination_cause_id' ELSE to_jsonb(t) END)")
            if TICKET_REVISION in ('budget-design', 'weekly-planning', 'contract-communes') or TICKET_REVISION in ('sag-traceability', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency'):
                added = sorted(set(current_columns[table]) - set(PROMOTION_COLUMNS[table]))
                if added:
                    # Keep the original row projection when excluding only newly added columns.
                    # Rebuilding it from the full row reintroduces baseline-excluded technical fields.
                    source_row = row if TICKET_REVISION in ('harvest-container-control', 'harvest-operations', 'weekly-planning') else 'to_jsonb(t)'
                    row = "(%s-ARRAY[%s])" % (source_row, ','.join("'%s'" % c for c in added))
            if TICKET_REVISION == 'payroll-days' and table in ('res_company', 'hr_salary_rule'):
                if table == 'res_company':
                    row = "(to_jsonb(t)-ARRAY['payroll_whole_days_meal','payroll_whole_days_transport'])"
                else:
                    row = "(to_jsonb(t)-CASE WHEN id IN (SELECT res_id FROM ir_model_data WHERE module='l10n_cl_simpledigital_payroll' AND name IN ('hr_rule_colocation','hr_rule_movility')) THEN ARRAY['amount_python_compute','write_uid','write_date'] ELSE ARRAY[]::text[] END)"
            if TICKET_REVISION == 'packing-company' and table == 'stock_quant_package':
                # Only a missing native company for an E/N fruit output may be filled.
                # Keep non-null conflicts and every other value in the preservation hash.
                row = "(" + row + " || jsonb_build_object('company_id', CASE WHEN t.company_id IS NULL AND t.is_fruit_tag AND t.step_tag_kind IN ('E','N') THEN (SELECT company_id FROM step_packing_production WHERE id=t.step_packing_production_id) ELSE t.company_id END))"
            if 'step_packing_interplant' in MODULES and table == 'stock_quant_package':
                # T209 preserves the existing company in its native persistent field.
                # Normalize only NULL -> existing company on fruit tags; preserve
                # every non-null conflict, all other columns and every stock row.
                row = "(" + row + " || jsonb_build_object('step_packing_company_id', CASE WHEN t.is_fruit_tag AND t.step_packing_company_id IS NULL AND t.company_id IS NOT NULL THEN t.company_id ELSE t.step_packing_company_id END))"
            if ('step_packing_interplant' in MODULES and table == 'stock_quant_package'
                    and (database == 'CERRO_EL_PLOMO' or database.startswith('MANAGEMENT_QA_CERRO_'))):
                # T384: normalize just the authorized missing-to-T2627 backfill.
                row = ("(" + row + " || jsonb_build_object('step_export_season_id', "
                       "CASE WHEN t.is_fruit_tag AND t.step_export_season_id IS NULL "
                       "THEN (SELECT id FROM step_temporada WHERE name='T2627' AND code='2627') "
                       "ELSE t.step_export_season_id END))")
            if TICKET_REVISION == 'packaging-master' and table == 'product_category':
                from packing_material_hierarchy_setup import snapshot_row
                row = snapshot_row(row, MATERIAL_HIERARCHY_PLAN)
            if TICKET_REVISION == 'traceability' and TRACEABILITY_INITIAL and table == 'step_export_export':
                row = "(to_jsonb(t)-'arrival_quality_id')"
            if TICKET_REVISION == 'sag-lot':
                additions = {
                    'step_packing_inspection': ['sag_species_id','sag_packing_id','sag_service_id','sag_fruit_type','sag_receiver_id','sag_instruction_id','sag_multi_ot','sag_scan','sag_dispatch_sheet_reference','sag_export_sequence','sag_dispatch_date','sag_repack_operation','sag_manual_dispatch','sag_product_condition'],
                    'res_partner':['step_sag_plant_number'], 'res_country':['step_sag_code'],
                    'res_city':['step_sag_province_name'], 'step_fundo':['step_sag_city_id'],
                    'stock_quant_package':['step_sag_folio'],
                }
                columns = additions.get(table, [])
                if columns: row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % c for c in columns)
            if TICKET_REVISION == 'sag-prototype' and SAG_PROTOTYPE_INITIAL and table == 'step_packing_inspection':
                columns = ['sag_prototype', 'sag_phase', 'sag_country_id', 'sag_counterpart_id', 'sag_requirements', 'sag_request_reference', 'sag_scheduled_at', 'sag_sif_reference', 'sag_initial', 'sag_documents', 'sag_traceability', 'sag_presentation', 'sag_packaging', 'sag_sampling_basis', 'sag_sample_count', 'sag_sample_findings', 'sag_laboratory_reference', 'sag_laboratory_received', 'sag_treatment', 'sag_treatment_detail']
                row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % c for c in columns)
            if TICKET_REVISION == 'dispatch-design':
                additions={'step_export_dispatch_order':['shipment_id','date','pallets_per_truck'],
                    'step_dispatch_guide':['dispatch_instruction_id','scan_code']}
                columns=additions.get(table,[])
                if columns:row="(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % c for c in columns)
            if TICKET_REVISION == 'export-control':
                # Only fields introduced by this addon are excluded; every
                # pre-existing value, document, master and relation is preserved.
                additions = {
                    'step_export_export':['sea_route_id'],
                    'step_export_shipping_document':['document_created_on','sent_on','received_on','manual_reference','sent_message_id'],
                    'step_export_vessel':['mmsi','ais_latitude','ais_longitude','ais_reported_at','ais_received_at','ais_speed','ais_course'],
                    'l10n_cl_customs_port':['control_coordinates_set','control_latitude','control_longitude'],
                }
                columns=additions.get(table,[])
                if columns:
                    row="(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % column for column in columns)
            if TICKET_REVISION == 'producer-change' and table == 'stock_move':
                row = "(to_jsonb(t)-ARRAY['step_producer_receipt_id','step_producer_tag_id','step_producer_change_direction','step_producer_change_reason'])"
                # T393 adds a nullable trace link. Preserve any nonempty
                # value and all previously installed columns in the digest.
                conversion = 'step_packed_conversion_receipt_id'
                if conversion in current_columns[table] and conversion not in PROMOTION_COLUMNS[table]:
                    row = (f"(CASE WHEN to_jsonb(t)->>'{conversion}' IS NULL "
                           f"THEN {row}-'{conversion}' ELSE {row} END)")
            if TICKET_REVISION == 'producer-change' and table in ('stock_quant_package','step_packing_process_type'):
                row = "jsonb_strip_nulls(to_jsonb(t)-'changes_commercial_producer')"
            if TICKET_REVISION == 'purchase-mode' and table in ('step_producer_purchase_contract','step_export_estimate'):
                row = "jsonb_strip_nulls(to_jsonb(t))"
            if TICKET_REVISION == 'contract-report' and CONTRACT_REPORT_INITIAL and table == 'step_producer_purchase_contract':
                row = "(to_jsonb(t)-'season_id')"
            if TICKET_REVISION == 'fruit-categories':
                relations = {'stock_picking': {'fruit_category_id':'step_packing_fruit_category','fruit_class_id':'step_packing_fruit_class'},
                    'step_packing_picking_tag_line': {'category_id':'step_packing_fruit_category'},
                    'step_producer_purchase_contract_product': {'category_id':'step_packing_fruit_category'}}
                for column, source in relations.get(table, {}).items():
                    old_fk = query(database, "SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid JOIN pg_class r ON r.oid=c.confrelid JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=ANY(c.conkey) WHERE c.contype='f' AND t.relname='%s' AND r.relname='%s' AND a.attname='%s'" % (table,source,column))
                    if old_fk and source == 'step_packing_fruit_category':
                        mapped = "COALESCE((SELECT to_jsonb(cat.id) FROM step_management_fruit_category cat JOIN step_packing_fruit_category old ON old.id=cat.step_contract_category_id WHERE old.id=t.%s AND cat.company_id IS NOT DISTINCT FROM old.company_id),to_jsonb(t.%s),'null'::jsonb)" % (column,column)
                        row = "jsonb_set(%s,'{%s}',%s)" % (row,column,mapped)
            if TICKET_REVISION == 'estimate-revision':
                additions = {'stock_package_type':['fruit_package_group','pallets_per_aircraft'],
                             'step_export_estimate_line':['bin_qty','process_pallet_qty','export_box_qty','export_pallet_qty']}
                if table == 'stock_package_type' and not ESTIMATE_REVISION_INITIAL:
                    additions.pop('stock_package_type')
                if table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if TICKET_REVISION == 'budget-design' and BUDGET_DESIGN_INITIAL:
                additions = {'step_management_budget_template':['season_id','budget_version_id','species_id','variety_id','base_plants','base_kg'],
                    'step_management_budget_template_line':['origin_id','activity_id','calculation_uom_id','yield_quantity','fruit_category_id','calculation_quantity','calculation_amount','calculation_unit_price','machinery_budget_id'],
                    'step_management_budget_group':['origin_id','phenology_id'],
                    'step_management_operational_budget':['season_id','budget_version_id'],
                    'step_management_budget_line':['origin_id','activity_id','calculation_uom_id','expected_kg'],
                    'step_management_budget_month':['period_date'], 'step_management_budget_import':['season_master_id','version_master_id','target_budget_type']}
                if table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if TICKET_REVISION == 'document-design' and DOCUMENT_DESIGN_INITIAL:
                additions = {'res_partner':['step_packing_csp'], 'stock_quant_package':['step_export_gross_kg','step_export_thermos'],
                    'sale_order':['step_price_kg','step_box_pricing'], 'sale_order_line':['step_document_kg_per_box']}
                if table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if TICKET_REVISION == 'document-design' and table == 'sale_order':
                # T317 adds an optional issue date. Preserve every populated date.
                row = ("(CASE WHEN to_jsonb(t)->>'step_export_issue_date_value' IS NULL "
                       f"THEN {row}-'step_export_issue_date_value' ELSE {row} END)")
            if TICKET_REVISION == 'document-design' and table == 'sale_order_line':
                # T273 adds an optional relation. Any populated caliber still
                # participates in the row hash, including on later upgrades.
                row = ("(CASE WHEN to_jsonb(t)->>'step_export_caliber_id' IS NULL "
                       f"THEN {row}-'step_export_caliber_id' ELSE {row} END)")
            if TICKET_REVISION == 'agriculture-multicompany' and table == 'res_partner':
                # A new empty field is equivalent to an absent column. Keep
                # any actual group assignments in the preservation check.
                row = "(CASE WHEN to_jsonb(t)->>'step_contact_group_id' IS NULL THEN to_jsonb(t)-'step_contact_group_id' ELSE to_jsonb(t) END)"
            if TICKET_REVISION == 'shipping-design' and SHIPPING_DESIGN_INITIAL:
                additions = {'res_company':['export_folio_mode','export_folio_initial'], 'sale_order':['export_folio'],
                    'account_move':['export_folio_sale_order_id'], 'step_export_shipment_line':['quality_id'],
                    'step_export_export':['freight_payment','booking','folio_sale_order_id','temperature','ventilation',
                        'controlled_atmosphere','filters','thermograph_qty','port_transport_id','packing_partner_id',
                        'consolidation','staking','logistics_operator_id','loading_datetime','counterpart_id',
                        'container_reference','container_qty','gross_kg']}
                if table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if TICKET_REVISION == 'shipping-design' and table == 'res_company':
                # T295 initializes the option to True. Keep any other value
                # in the comparison, including a previously disabled option.
                row = ("(CASE WHEN to_jsonb(t)->>'export_auto_analytic' = 'true' "
                       f"THEN {row}-'export_auto_analytic' ELSE {row} END)")
            if TICKET_REVISION == 'shipping-design' and table == 'sale_order':
                row = ("(CASE WHEN to_jsonb(t)->>'export_analytic_season_id' IS NULL "
                       f"THEN {row}-'export_analytic_season_id' ELSE {row} END)")
            if TICKET_REVISION == 'shipment-provision' and SHIPMENT_PROVISION_INITIAL:
                additions = {'step_export_export':['provision_analytic_account_id'], 'account_move':['shipment_provision_id']}
                if table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if TICKET_REVISION == 'daily-estimate' and DAILY_ESTIMATE_INITIAL:
                additions = {'step_export_estimate':['fruit_type'], 'step_export_estimate_line':['market_id']}
                if table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if TICKET_REVISION == 'fruit-reports' and FRUIT_REPORTS_INITIAL and table == 'step_especie':
                row = "(to_jsonb(t)-ARRAY['sag_code','base_boxes_per_pallet'])"
            if TICKET_REVISION == 'sale-format':
                row = 'to_jsonb(t)'
                additions = {'sale_order_line': ['step_export_kg', 'step_export_boxes', 'step_export_charge'],
                             'res_company': ['step_export_sale_format', 'step_export_bank_id'], 'res_bank': ['step_aba_routing']}
                if SALE_FORMAT_INITIAL and table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if TICKET_REVISION == 'client-revision':
                row = 'to_jsonb(t)'
                additions = {'res_partner': ['step_export_carrier','step_export_consignee','step_export_notify','step_export_forwarder','step_export_customs_agent'],
                    'step_export_sales_program': ['transport_type'],
                    'step_export_sales_program_line': ['week_end','company_id','species_id','season_id','transport_type','program_state'],
                    'sale_order': ['step_export_sale_mode_id']}
                if CLIENT_REVISION_INITIAL and table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if MODULES == ('step_packing_operations',) and PACKING_INITIAL_MIGRATION:
                # Only the versioned migration's added fields are excluded;
                # preserve every pre-existing row, ID, quantity and value.
                additions = {
                    'step_packing_production': ['raw_product_id', 'instruction_id', 'sale_order_id'],
                    'stock_quant_package': ['step_packing_production_id', 'step_packaging_id', 'step_packing_line_id'],
                    'step_fruit_package_line': ['source_package_id'],
                    'step_export_stock_reservation': ['destination_country_id', 'sales_program_id', 'species_id', 'variety_id', 'producer_id', 'caliber_id', 'category_id', 'tag_kind'],
                    'step_packing_repack': ['date', 'process_type_id', 'packing_partner_id', 'packing_line_id'],
                }
                if table in additions:
                    row = "(to_jsonb(t)-ARRAY[%s])" % ','.join("'%s'" % name for name in additions[table])
            if MODULES == ('step_export',) and EXPORT_SALE_ADDITION and table == 'sale_order':
                row = "(to_jsonb(t)-'step_export_sale')"
            if MODULES == ('step_export',) and EXPORT_PORT_ADDITIONS and table == 'step_export_export':
                row = "(to_jsonb(t)-ARRAY['origin_port_id','destination_port_id'])"
            condition = " WHERE key <> 'web.base.url'" if (SETTINGS or PRODUCERS) and table == 'ir_config_parameter' else ''
            if SHIPPING_ANALYTIC_BASELINE is not None:
                if table == 'account_analytic_account':
                    condition = " WHERE id <= %d" % SHIPPING_ANALYTIC_BASELINE['account_max']
                if table in ('sale_order', 'step_export_export'):
                    key = 'orders' if table == 'sale_order' else 'shipments'
                    column = 'export_analytic_account_id' if table == 'sale_order' else 'provision_analytic_account_id'
                    if table == 'sale_order':
                        row = "(%s-'export_analytic_account_id')" % row
                    ids = ','.join(map(str, SHIPPING_ANALYTIC_BASELINE[key]))
                    if ids:
                        row = "(CASE WHEN id IN (%s) THEN %s-ARRAY['%s','write_date','write_uid'] ELSE %s END)" % (
                            ids, row, column, row)
            if TICKET_REVISION == 'bpa-inventory' and BPA_INVENTORY_INITIAL:
                new_records = {
                    'stock_location': ('stock_location_bpa', 'stock_location_bpa_production'),
                    'stock_picking_type': ('picking_type_bpa_consumption',),
                    'ir_sequence': ('sequence_picking_type_bpa_consumption',),
                }.get(table)
                if new_records:
                    ids = ','.join("'%s'" % name for name in new_records)
                    condition = (" WHERE t.id NOT IN (SELECT res_id FROM ir_model_data "
                                 "WHERE module='step_bpa_inventory' AND name IN (%s))") % ids
            if 'step_packing_interplant' in MODULES and table in (
                    'step_freight_dispatch_type', 'step_freight_dispatch_type_company_rel'):
                from shipment_dispatch_snapshot import snapshot_dispatch_type
                row, condition = snapshot_dispatch_type(table, row)
            if TICKET_REVISION == 'reception-excel' and table == 'step_external_packing_process_import':
                # T267 removes the product selector for waste from the transient wizard.
                # Keep the attachment, mappings and all other columns in the digest.
                row = "(%s-ARRAY['has_waste','waste_product_id'])" % row
            if TICKET_REVISION == 'reception-excel' and table == 'stock_quant_package':
                # T397 adds the parent link for validated historical C divisions.
                # Every other existing stock package field remains in the digest.
                row = "(%s-'step_stock_split_parent_id')" % row
            if TICKET_REVISION == 'reception-excel':
                # An absent confirmation and a false default describe the
                # same record. Keep any accepted confirmations in the hash.
                confirmation = {
                    'step_packing_production': 'step_mixed_raw_material',
                    'step_external_packing_process_import': 'allow_mixed_raw_material',
                }.get(table)
                if confirmation:
                    row = (f"(CASE WHEN to_jsonb(t)->>'{confirmation}' = 'true' "
                           f"THEN {row} ELSE {row}-'{confirmation}' END)")
            if TICKET_REVISION == 'packing-stock':
                from packing_stock_setup import snapshot_filter
                row, condition = snapshot_filter(table, row, PACKING_CONFIG_LIMITS, PACKING_INACTIVE_TYPES)
            if TICKET_REVISION == 'packing-controls' and table == 'account_analytic_plan':
                condition=' WHERE id <= %s'%PACKING_ANALYTIC_PLAN_MAX
            if TICKET_REVISION == 'reception-revision' and PACKING_TICKET_SCHEMA:
                row = PACKING_TICKET_SCHEMA.snapshot_row(table, PROMOTION_COLUMNS[table], current_columns[table])
            statements.append("SELECT '%s',json_build_object('count',count(*),'digest',md5(COALESCE(string_agg(%s::text,'|' ORDER BY %s::text),'')))::text FROM %s t%s" % (table, row, row, table, condition))
    # One SQL statement sees a consistent MVCC snapshot across every table.
    # It preserves the same row normalization and hashes as the former loop.
    return dict(line.split('|', 1) for line in query(database, ' UNION ALL '.join(statements)).splitlines()) if statements else {}


def packing_schema(action, database, root, stage):
    target = stage / ('packing-schema-' + database + '.json')
    if not target.exists():
        target.touch(mode=0o666)
    os.chown(target, pwd.getpwnam('postgres').pw_uid, pwd.getpwnam('postgres').pw_gid)
    run('sudo','-u','postgres','/usr/bin/python3.10',str(root/'step_packing_ticket_revision/migrate_schema.py'),action,database,str(target))


def extract(release, target):
    with tarfile.open(release) as archive:
        proof = json.loads(archive.extractfile('release.json').read())
        assert re.fullmatch('[0-9a-f]{40}', proof['commit'])
        assert set(proof['versions']) == set(MODULES)
        found = set()
        for member in archive.getmembers():
            path = Path(member.name)
            assert member.isfile() and not path.is_absolute() and '..' not in path.parts
            assert member.name == 'release.json' or path.parts[0] in MODULES
            assert member.name not in found
            found.add(member.name)
            if member.name != 'release.json':
                assert hashlib.sha256(archive.extractfile(member).read()).hexdigest() == proof['files'][member.name]
        assert found == set(proof['files']) | {'release.json'}
        archive.extractall(target)
    return proof


def errors(text, allowed_missing=('steps_api',)):
    found = []
    marker = 'Some modules are not loaded, some dependencies or manifest may be missing: '
    for line in text.splitlines():
        if ' ERROR ' not in line and ' CRITICAL ' not in line:
            continue
        if marker in line:
            missing = ast.literal_eval(line.split(marker, 1)[1].strip())
            if set(missing) <= set(allowed_missing):
                continue
        found.append(line)
    return found


def verify_caliber_menu_baseline(reference, stage, baseline, log, database, allowed_missing):
    """Certify the isolated menu redirect against the installed Packing suite."""
    from xml.etree import ElementTree as ET

    reference = reference.resolve()
    assert reference.parent == stage.parent and reference != stage
    assert re.fullmatch(r'management_development_[a-z0-9_]+', reference.name)
    assert json.loads((reference / 'baseline.json').read_text()) == baseline
    module = 'step_packing_operations'
    old = reference / 'addons' / module
    new = stage / 'addons' / module
    installed = baseline['modules'][module]
    assert tree_hash(old) == installed['sha256'] and installed['version'] == '18.0.2.12.0'
    manifest = '__manifest__.py'
    menu = 'views/packing_menu.xml'
    old_manifest = ast.literal_eval((old / manifest).read_text())
    new_manifest = ast.literal_eval((new / manifest).read_text())
    assert old_manifest.pop('version') == installed['version']
    assert new_manifest.pop('version') == '18.0.2.12.1'
    assert old_manifest == new_manifest
    old_proof = json.loads((old.parent / 'release.json').read_text())
    new_proof = json.loads((new.parent / 'release.json').read_text())
    assert old_proof['files'].keys() == new_proof['files'].keys()
    assert {name for name in old_proof['files'] if old_proof['files'][name] != new_proof['files'][name]} == {
        module + '/' + manifest, module + '/' + menu,
    }
    old_menu = ET.parse(old / menu).getroot()
    new_menu = ET.parse(new / menu).getroot()
    item = old_menu.find(".//menuitem[@id='menu_packing_config_fruit_caliber']")
    assert item.attrib['action'] == 'step_packing.action_step_packing_fruit_caliber'
    item.set('action', 'step_management_costs.action_fruit_caliber')
    assert ET.tostring(old_menu) == ET.tostring(new_menu)

    reference_log, = reference.glob('qa-*.log')
    reference_db = 'MANAGEMENT_QA_DEVELOPMENT_' + reference.name.removeprefix('management_development_')
    reports = []
    for path, db in ((reference_log, reference_db), (log, database)):
        text = path.read_text(errors='replace')
        assert 'Modules loaded.' in text
        assert "1 failed, 5 error(s) of 39 tests when loading database '%s'" % db in text
        failures = [re.split(r' (?:ERROR|CRITICAL) ', line, maxsplit=1)[1].replace(db, 'DATABASE').strip()
                    for line in errors(text, allowed_missing)]
        assert len(failures) == 7 and sum('TestMonthlyFruitAccounting.' in line for line in failures) == 5
        assert sum('TestPackingOperations.test_contract_value_monthly_bill_and_national_return'
                   in line for line in failures) == 1
        reports.append(sorted(failures))
    assert reports[0] == reports[1], 'The menu change must not introduce a new failure'
    assert snapshot(reference_db) == json.loads((reference / 'business_before.json').read_text())
    return {'reference_log': str(reference_log), 'reference_sha256': digest(reference_log),
            'identical_accounting_failures': 6, 'tests': 39}


def normalize_approved_account(base, options, database, args, commit):
    header = ('APPROVED_USER_ID=' + repr(args.normalize_user_id) + '\nEXPECTED_USER_LOGIN=' + repr(args.expected_user_login)
        + '\nEXPECTED_DATABASE=' + repr(database) + '\nNORMALIZE_COMMIT=' + repr(commit) + '\n')
    result = run(*(base[:4] + [base[4], 'shell'] + options + ['-d', database, '--log-level=error']),
        input=header + (HERE/'normalize_email_account.py').read_text(), text=True, capture_output=True)
    expected = 'EMAIL_ACCOUNT_NORMALIZED_OK ' if commit else 'EMAIL_ACCOUNT_NORMALIZATION_TESTED_OK '
    assert expected in result.stdout
    print('\n'.join(line for line in result.stdout.splitlines() if line.startswith(expected)), flush=True)


def main():
    global BPA_INVENTORY_INITIAL
    global SHARED_PRODUCER_RECEPTION
    global PROFORMA_POLICY_PLAN, PREVIRED_RULE_PLAN, PREVIRED_CASES, MONTHLY_FRUIT_PLAN, PACKING_ANALYTIC_PLAN_MAX, PACKING_INACTIVE_TYPES, PACKING_CONFIG_LIMITS, PROMOTION_COLUMNS, TRACEABILITY_INITIAL, SAG_PROTOTYPE_INITIAL, DOCUMENT_DESIGN_INITIAL, SHIPPING_DESIGN_INITIAL, BUDGET_DESIGN_INITIAL, SHIPMENT_PROVISION_INITIAL, DAILY_ESTIMATE_INITIAL, ESTIMATE_REVISION_INITIAL, FRUIT_REPORTS_INITIAL, CONTRACT_REPORT_INITIAL, MODULES, BUSINESS, SETTINGS, PRODUCERS, PACKING_INITIAL_MIGRATION, EXPORT_SALE_ADDITION, EXPORT_PORT_ADDITIONS, TICKET_REVISION, SALE_FORMAT_INITIAL, CLIENT_REVISION_INITIAL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qa', 'compatibility', 'certify', 'deploy', 'verify'))
    parser.add_argument('environment', choices=('development', 'cerro', 'steps', 'sys', 'qa-cerro', 'demo-sys'))
    parser.add_argument('release', type=Path)
    parser.add_argument('run_id')
    parser.add_argument('--kind', choices=('management', 'contract-communes', 'weekly-planning', 'export', 'homepage', 'settings', 'producers', 'fruit-reception', 'packing', 'payroll-attendance', 'payroll-days', 'payroll-review', 'payroll-parameters', 'payroll-rounding', 'payroll-fixes', 'payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'previred-fix', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision', 'tarja', 'sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'machinery-category-cost', 'job-company-cost', 'mining-project-budget', 'mining-machinery', 'mining-personnel', 'mining-ppe-catalog', 'stock-count-policy', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'payroll-steps-layout', 'payroll-simpledigital-base', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'), default='management')
    parser.add_argument('--monthly-fruit-plan', type=Path, help='Private unchanged customer case; required for Cerro T170 accounting validation')
    parser.add_argument('--with-packed-receipt-correction', action='store_true')
    parser.add_argument('--external-purchase-dte', action='store_true')
    parser.add_argument('--attendance-refresh', action='store_true')
    parser.add_argument('--with-mixed-pallet-settlement', action='store_true',
                        help='Include Exportaciones in the mixed-pallet reception-excel release')
    parser.add_argument('--with-master-access', action='store_true', help='Include Steps application profiles with reception-excel')
    parser.add_argument('--with-mixed-raw-material', action='store_true',
                        help='Include Packing Operations in the mixed raw material Excel release')
    parser.add_argument('--with-receipt-dispatch', action='store_true', help='Include receipt correction and dispatch catalog modules with reception-excel')
    parser.add_argument('--with-fruit-report-date', action='store_true', help='Include the fruit reception pivot date update')
    parser.add_argument('--with-interplant', action='store_true', help='Include native interplant dispatch and pending receipt')
    parser.add_argument('--interplant-recipient-only', action='store_true',
                        help='Verify and update only the installed interplant add-on for the dispatch recipient correction')
    parser.add_argument('--with-activity-costs', action='store_true', help='Include Activities in the harvest cost release')
    parser.add_argument('--with-machinery-order-costs', action='store_true', help='Include the T278 native OT destinations')
    parser.add_argument('--with-inventory-order-costs', action='store_true', help='Include T279 valued consumption by OT')
    parser.add_argument('--with-monthly-product-exclusions', action='store_true',
                        help='Include the contract valuation change for T311 monthly exclusions')
    parser.add_argument('--partner-sales-profile', action='store_true',
                        help='Certify or publish the T342 contact profile package')
    parser.add_argument('--backup-root', type=Path, default=Path('/opt/steps_backups'),
                        help='Existing private volume directory for deployment backups')
    parser.add_argument('--wait-for-lease', action='store_true', help='Queue this authorized ticket operation before reading its source baseline')
    parser.add_argument('--normalize-user-id', type=int)
    parser.add_argument('--expected-user-login')
    parser.add_argument('--pdf-review', type=Path, help='T141 native PDF visual review for this exact destination proof')
    parser.add_argument('--approval-dir', type=Path)
    parser.add_argument('--development-proof', type=Path)
    parser.add_argument('--t267-cerro-first', action='store_true',
                        help='Use the certified Development copy for the explicitly authorized T267 Cerro-first release')
    parser.add_argument('--reception-lot-plan', type=Path, help='T165 approved private receipt/lot mapping, Cerro only')
    parser.add_argument('--reception-product-plan', type=Path, help='T196 approved private product and receipt correction, Cerro only')
    parser.add_argument('--packing-output-lot-plan', type=Path, help='T166 approved private OT/output-lot mapping, Cerro only')
    parser.add_argument('--packing-caliber-baseline', type=Path,
                        help='T199 Development copy run with the installed Packing version')
    parser.add_argument('--resume-packing-split', action='store_true',
                        help='Reuse the verified Cerro overlay from the interrupted T154 deployment')
    parser.add_argument('--previred-cases', type=Path, help='Private immutable reported payroll cases; read-only verification')
    parser.add_argument('--previred-retroactive-rules', type=Path, help='Private reviewed native salary rule identities for field 23')
    parser.add_argument('--payroll-case', '--payroll-layout-case', type=Path, help='Private company and batch approved for the payroll ticket')
    parser.add_argument('--proforma-policy-plan', type=Path, help='Private reviewed draft and unchanged configured taxes; Cerro review 1')
    parser.add_argument('--shared-producer-reception', type=Path, help='Private T194 Cerro receipt and existing operator identities')
    args = parser.parse_args()
    if args.with_packed_receipt_correction and (args.kind != 'producer-change' or
            args.environment not in ('development', 'cerro')):
        parser.error('--with-packed-receipt-correction requires producer-change in Desarrollo or Cerro')
    if args.external_purchase_dte and (args.kind != 'company-form' or args.environment not in ('development', 'cerro')):
        parser.error('--external-purchase-dte requires company-form in Desarrollo or Cerro')
    if args.partner_sales_profile and args.kind != 'manual-contact':
        parser.error('--partner-sales-profile requires --kind manual-contact')
    if args.t267_cerro_first:
        assert (args.action, args.environment, args.kind) == ('deploy', 'cerro', 'reception-excel')
        assert args.development_proof
    if args.with_master_access and args.kind != 'reception-excel':
        parser.error('--with-master-access requires --kind reception-excel')
    if args.with_fruit_report_date and args.kind != 'reception-excel':
        parser.error('--with-fruit-report-date requires --kind reception-excel')
    if args.with_interplant and args.kind != 'reception-excel':
        parser.error('--with-interplant requires --kind reception-excel')
    if args.interplant_recipient_only and (
            args.kind != 'reception-excel' or args.with_interplant or args.with_fruit_report_date
            or args.with_master_access or args.with_receipt_dispatch or args.with_mixed_pallet_settlement
            or args.with_mixed_raw_material):
        parser.error('--interplant-recipient-only requires reception-excel without other module options')
    if args.with_inventory_order_costs and (args.kind != 'harvest-operations' or
            args.environment not in ('development', 'cerro', 'qa-cerro')):
        parser.error('--with-inventory-order-costs requires harvest-operations in Desarrollo, Cerro or QA-Cerro')
    if args.with_machinery_order_costs and (args.kind != 'harvest-operations' or
            args.environment not in ('development', 'cerro', 'qa-cerro')):
        parser.error('--with-machinery-order-costs requires harvest-operations in Desarrollo, Cerro or QA-Cerro')
    if args.with_activity_costs and args.kind != 'harvest-operations':
        parser.error('--with-activity-costs requires --kind harvest-operations')
    if args.with_mixed_pallet_settlement and args.kind != 'reception-excel':
        parser.error('--with-mixed-pallet-settlement requires --kind reception-excel')
    if args.with_mixed_raw_material and args.kind != 'reception-excel':
        parser.error('--with-mixed-raw-material requires --kind reception-excel')
    if args.with_receipt_dispatch and args.kind != 'reception-excel':
        parser.error('--with-receipt-dispatch requires --kind reception-excel')
    if args.packing_caliber_baseline:
        assert (args.action, args.environment, args.kind) == ('certify', 'development', 'packing-output-lots')
    if args.shared_producer_reception:
        assert args.kind == 'agriculture-multicompany' and args.environment == 'cerro'
        SHARED_PRODUCER_RECEPTION = json.loads(args.shared_producer_reception.read_text())
        assert set(SHARED_PRODUCER_RECEPTION) == {'receipt_id', 'company_id', 'farm_id', 'producer_id', 'user_id'}
        assert all(type(value) is int and value > 0 for value in SHARED_PRODUCER_RECEPTION.values())
    if args.proforma_policy_plan:
        assert args.kind == 'packing-proforma-policy' and args.environment == 'cerro'
        PROFORMA_POLICY_PLAN = json.loads(args.proforma_policy_plan.read_text())
    if args.kind == 'packing-proforma-policy' and args.environment == 'cerro':
        assert PROFORMA_POLICY_PLAN, 'Verify the reported draft against its existing species policy'
    if args.previred_retroactive_rules:
        assert args.kind in ('previred-simpledigital', 'previred-revision') and args.environment in ('development', 'sys')
        PREVIRED_RULE_PLAN = json.loads(args.previred_retroactive_rules.read_text())
    if args.previred_cases:
        assert args.kind in ('previred-simpledigital', 'previred-movement-dates', 'previred-revision', 'previred-fix')
        PREVIRED_CASES = json.loads(args.previred_cases.read_text())
    if args.kind in ('previred-simpledigital', 'previred-movement-dates', 'previred-revision') and args.environment == 'sys':
        assert PREVIRED_CASES, 'Verify the reported customer case before publication'
    if args.monthly_fruit_plan:
        assert args.kind in ('packing-holding-contract', 'packing-fruit-proforma', 'packing-proforma-policy') and args.environment == 'cerro'
        MONTHLY_FRUIT_PLAN = json.loads(args.monthly_fruit_plan.read_text())
    if args.packing_output_lot_plan:
        assert args.kind == 'packing-output-lots' and args.environment == 'cerro'
        assert args.action in ('compatibility', 'deploy') and args.packing_output_lot_plan.is_file()
    if args.reception_lot_plan:
        assert args.kind == 'reception-lots' and args.environment == 'cerro'
        assert args.action in ('compatibility', 'deploy') and args.reception_lot_plan.is_file()
    if args.reception_product_plan:
        assert args.kind == 'reception-lots' and args.environment == 'cerro'
        assert args.action in ('compatibility', 'deploy', 'verify') and args.reception_product_plan.is_file()
        assert not args.reception_lot_plan
    assert args.environment != 'demo-sys' or args.kind in ('payroll-days', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision'), 'Demo-SYS only for explicitly scoped payroll corrections'
    if args.kind == 'previred-movement-dates':
        assert args.environment in ('development', 'sys')
    settings_lease = None
    if args.wait_for_lease:
        assert (args.action in ('qa', 'compatibility', 'deploy') or
                args.action == 'certify' and args.kind == 'harvest-container-control') and args.kind in ('machinery-dashboard', 'machinery-category-cost', 'job-company-cost', 'mining-project-budget', 'mining-machinery', 'mining-personnel', 'mining-ppe-catalog', 'stock-count-policy', 'payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'previred-fix', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'harvest-operations', 'harvest-app', 'budget-design', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'payroll-steps-layout', 'payroll-simpledigital-base', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'payroll-attendance', 'payroll-days', 'payroll-review', 'payroll-parameters', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision', 'reception-revision', 'packing-stock', 'document-design')
        assert os.geteuid() == 0
        settings_lease = open('/run/lock/steps-environments.lock', 'a')
        print('MANAGEMENT_WAITING_FOR_SHARED_LEASE', flush=True)
        fcntl.flock(settings_lease, fcntl.LOCK_EX)
        print('MANAGEMENT_SHARED_LEASE_ACQUIRED', flush=True)
    if args.kind in ('packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'harvest-operations', 'harvest-app', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments'):
        assert args.environment in ('development', 'cerro', 'qa-cerro'), 'T123: explicitly confirmed Development, Cerro and customer QA only'
    if args.normalize_user_id is not None or args.expected_user_login is not None:
        assert args.normalize_user_id and args.expected_user_login and '@' in args.expected_user_login
        assert args.kind == 'email-login' and args.environment == 'cerro' and args.action in ('deploy','compatibility')

    SETTINGS = args.kind in ('settings', 'fruit-reception', 'packing')
    PRODUCERS = args.kind == 'producers'
    if PRODUCERS:
        assert args.environment == 'development', 'Producer revisions are QA-only'
        MODULES = ('step_producers', 'step_producer_fruit_flow', 'step_export', 'step_producers_integrations')
        BUSINESS = tuple(query('LAB_TAREAS', "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'step_%' OR tablename LIKE 'account_%' OR tablename LIKE 'stock_%' OR tablename LIKE 'product_%' OR tablename IN ('res_company','res_partner','res_partner_bank','mrp_bom','mrp_bom_line','ir_config_parameter')) ORDER BY tablename").splitlines())
    if SETTINGS:
        assert args.environment == 'development', 'Settings repair is QA-only'
        MODULES = ('step_packing_operations',) if args.kind == 'packing' else ('step_inventory_packing',) if args.kind == 'fruit-reception' else ('step_account_treasury_batch', 'step_dispatch_guide')
        BUSINESS = tuple(query('LAB_TAREAS', "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'step_%' OR tablename LIKE 'account_%' OR tablename LIKE 'stock_%' OR tablename LIKE 'product_%' OR tablename IN ('res_company','res_partner','res_partner_bank','fleet_vehicle','ir_config_parameter')) ORDER BY tablename").splitlines())
    assert args.environment != 'steps' or args.kind in ('homepage', 'contract-communes')
    if args.kind == 'homepage':
        MODULES = ('step_demo_homepage',)
        BUSINESS = ('account_move', 'account_move_line')
    if args.kind == 'export':
        MODULES = ('step_export',)
        BUSINESS = tuple(query('LAB_TAREAS', "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'step_%' OR tablename LIKE 'account_%' OR tablename LIKE 'stock_%' OR tablename LIKE 'product_%' OR tablename IN ('res_company','res_partner','sale_order','sale_order_line')) ORDER BY tablename").splitlines())
    if args.kind == 'harvest-container-control':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        TICKET_REVISION = args.kind
        MODULES = ('step_dispatch_guide', 'step_packing_interplant', 'step_harvest_container_control')
        BUSINESS = ('stock_location', 'stock_quant', 'stock_move', 'stock_move_line', 'stock_picking',
                    'stock_valuation_layer', 'stock_quant_package', 'stock_lot', 'step_fruit_package_line',
                    'step_packing_picking_tag_line', 'product_template', 'product_packaging', 'account_move',
                    'account_move_line', 'account_analytic_line', 'account_analytic_account',
                    'step_dispatch_guide', 'step_dispatch_guide_line', 'step_harvest_container_transfer',
                    'step_harvest_container_transfer_line',
                    'step_tarja', 'step_hrs_machinery')
    if args.kind == 'monthly-accounting-books':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys')
        TICKET_REVISION = args.kind
        MODULES = ('step_account_monthly_books',)
        BUSINESS = ('account_move', 'account_move_line', 'account_tax', 'res_partner')
    if args.kind == 'sale-format':
        TICKET_REVISION = args.kind
        assert args.environment in ('development', 'cerro')
        MODULES = ('step_sale_export_report',)
        registry = json.loads((HERE / 'environments.json').read_text())
        target_db = registry['environments'][args.environment]['database']
        SALE_FORMAT_INITIAL = not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_sale_export_report' AND state='installed'")
        assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_export','sale_stock') AND state='installed'") == '2'
        BUSINESS = tuple(query(target_db, "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'step_%' OR tablename LIKE 'account_%' OR tablename LIKE 'stock_%' OR tablename LIKE 'product_%' OR tablename LIKE 'sale_%' OR tablename LIKE 'hr_%' OR tablename IN ('res_company','res_partner','res_partner_bank','res_bank','l10n_cl_customs_port')) ORDER BY tablename").splitlines())
    if args.kind == 'client-revision':
        TICKET_REVISION = args.kind
        assert args.environment in ('development', 'cerro')
        MODULES = ('step_sale_export_report', 'step_export_client_revision')
        registry = json.loads((HERE / 'environments.json').read_text())
        target_db = registry['environments'][args.environment]['database']
        CLIENT_REVISION_INITIAL = not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_export_client_revision' AND state='installed'")
        required = ('step_export', 'step_packing_operations', 'step_inventory_fruit_tag', 'step_sale_export_report', 'web_gantt')
        assert int(query(target_db, "SELECT count(*) FROM ir_module_module WHERE state='installed' AND name IN (%s)" % ','.join("'%s'" % n for n in required))) == len(required)
        BUSINESS = tuple(query(target_db, "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'step_%' OR tablename LIKE 'account_%' OR tablename LIKE 'stock_%' OR tablename LIKE 'product_%' OR tablename LIKE 'sale_%' OR tablename LIKE 'hr_%' OR tablename IN ('res_company','res_partner','res_partner_bank','res_bank','l10n_cl_customs_port')) ORDER BY tablename").splitlines())
    if args.kind in ('estimate-report','contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
        TICKET_REVISION = args.kind
        if args.kind in ('sag-prototype', 'sag-lot', 'traceability'):
            assert args.environment == 'development', 'T92 solo autoriza Desarrollo'
        SETTINGS = True
        assert args.environment in (('development', 'cerro', 'qa-cerro') if args.kind in ('packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'harvest-operations', 'harvest-app', 'budget-design', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'document-design', 'shipping-design', 'machinery-dashboard') else ('development', 'cerro'))
        MODULES = ({'bcch-rates': ('step_account_bcch_rates',), 'producer-advances':('step_packing_fruit_proforma','step_producer_advances'),'advance-price-validation':('step_producer_advances',),'packing-proforma-policy':('step_packing_fruit_proforma',),'packing-fruit-proforma':('step_packing_fruit_proforma',),'packing-holding-contract':('step_packing_operations','step_packing_holding_contract'),'journal-branches':('step_account_journal_branches',),'packing-material-rules':('step_packing_operations','step_packing_stock_flow','step_packing_analytics'),'packing-output-lots':('step_packing_operations',),'reception-lots':('step_packing_reception_revision',),'reception-excel':('step_packing_ticket_revision',),'packing-tag-folio':('step_packing_operations', 'step_packing_tag_folio'),'packing-material-consumption':('step_packing_operations',),'packing-document-corrections':('step_packing_producer_documents',),'packing-producer-documents':('step_packing_bom_scope', 'step_packing_producer_documents'),'packing-process-report':('step_packing_process_report',),'packing-tag-split':('step_packing_operations', 'step_packing_tag_split'),'packing-fruit-masters':('step_packing_fruit_masters',),'reception-packaging-match':('step_packing_reception_revision',),'reception-variety':('step_inventory_packing', 'step_packing_reception_revision', 'step_producer_fruit_flow', 'step_producer_fruit_reports', 'step_agro_analytics', 'step_packing_reception_report'),'agriculture-holding':('step_packing_holding', 'step_producer_holding', 'step_export_receiver_profile', 'step_packing_overweight'),'reception-report':('step_packing_reception_report',),'bpa-masters':('step_bpa_master_import',),'bpa-inventory':('step_bpa_inventory',),'export-branches':('step_export_branch_consolidation',),'holding-purchase':('step_purchase_holding',),'packing-dashboard':('step_packing_dashboard',),'packing-company':('step_packing_tag_company',),'agriculture-multicompany':('step_agriculture_multicompany',),'product-bpa':('step_product_bpa','step_product_bpa_agriculture'),'manual-contact':('step_partner_manual_entry',),'company-form':('step_company_form_restore','step_company_form_restore_payroll','step_company_edi_readiness'),'species-tariff':('step_species_tariff',),'packaging-master':('step_packing_packaging_master',),'invoice-payments':('step_treasury_invoice_payment',),'packing-controls':('step_packing_analytics','step_application_profiles'),'packing-stock':('step_packing_operations','step_packing_stock_flow'),'reception-revision':('step_packing_reception_revision','step_packing_ticket_revision'),'packing-tare':('step_packing_tare',),'sag-traceability':('step_inventory_packing','step_packing_operations','step_packing_dispatch','step_packing_sag','step_export_traceability'),'traceability':('step_export_traceability',),'sag-lot':('step_packing_operations','step_packing_dispatch','step_packing_sag'),'sag-prototype':('step_packing_sag',),'email-login':('step_auth_email_casefold',),'dispatch-improvements':('step_packing_dispatch_improvements',),'treasury-seasons':('step_bank_security','step_season_navigation'),'estimate-cancel-folios':('step_producer_estimate_cancel','step_export_folio_settings'),'supply-comparison':('step_export_supply_comparison',),'packing-ot-layout':('step_packing_ot_layout',),'export-catalog-currency':('step_export_catalog_currency',),'agriculture-records':('step_agriculture_records','step_bpa_irrigation','step_bpa_inventory','step_qa','step_agro_traceability','step_budget_design','step_cosecha','step_cosecha_operations'),'harvest-operations':('step_cosecha_operations',),'harvest-app':('step_cosecha_operations','step_harvest_launcher'),'harvest-planning':('step_cosecha_planning',),'agro-analytics':('step_agro_analytics',),'export-dashboard':('step_export_dashboard',),'dispatch-design':('step_packing_dispatch',),'export-control':('step_export_control',),'balance-analytic':('step_account_balance_analytic',),'producer-change':('step_packing_producer_change',),'purchase-mode':('step_producer_purchase_mode',),'estimate-report':('step_producer_estimate_report',),'contract-report':('step_producer_contract_report',),'fruit-reports':('step_producer_fruit_reports',),'estimate-revision':('step_producer_estimate_revision',),'fruit-categories':('step_fruit_category_unification',),'daily-estimate':('step_producer_daily_estimate',),'shipment-provision':('step_export_shipment_provision',),'budget-design':('step_budget_design','step_management_estimation_entry'),'shipping-design':('step_export_shipping_design',),'machinery-dashboard':('step_machinery_dashboard',),'document-design':('step_export_document_revision',)})[args.kind]
        registry = json.loads((HERE / 'environments.json').read_text())
        target_db = registry['environments'][args.environment]['database']
        SAG_PROTOTYPE_INITIAL = args.kind == 'sag-prototype' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_packing_sag' AND state='installed'")
        if args.with_packed_receipt_correction:
            MODULES += ('step_producer_advances',)
            assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN "
                         "('step_packing_producer_change','step_producer_advances') AND state='installed'") == '2'
        if args.external_purchase_dte:
            MODULES = ('step_company_edi_readiness',)
            assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE "
                         "name='step_company_edi_readiness' AND state='installed'") == '1'
        TRACEABILITY_INITIAL = args.kind == 'traceability' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_export_traceability' AND state='installed'")
        assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_producers','web_gantt','step_agriculture_catalogs') AND state='installed'") == '3'
        DOCUMENT_DESIGN_INITIAL = args.kind == 'document-design' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_export_document_revision' AND state='installed'")
        SHIPPING_DESIGN_INITIAL = args.kind == 'shipping-design' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_export_shipping_design' AND state='installed'")
        BUDGET_DESIGN_INITIAL = args.kind == 'budget-design' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_budget_design' AND state='installed'")
        if args.kind == 'bpa-inventory':
            BPA_INVENTORY_INITIAL = not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_bpa_inventory' AND state='installed'")
        if args.kind == 'budget-design':
            assert args.environment in ('development', 'cerro', 'qa-cerro'), 'T220 budget destinations only'
        SHIPMENT_PROVISION_INITIAL = args.kind == 'shipment-provision' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_export_shipment_provision' AND state='installed'")
        DAILY_ESTIMATE_INITIAL = args.kind == 'daily-estimate' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_producer_daily_estimate' AND state='installed'")
        CONTRACT_REPORT_INITIAL = args.kind == 'contract-report' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_producer_contract_report' AND state='installed'")
        ESTIMATE_REVISION_INITIAL = args.kind == 'estimate-revision' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_producer_estimate_revision' AND state='installed'")
        if args.kind == 'estimate-revision':
            assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_producer_fruit_reports','step_producer_estimate_report') AND state='installed'") == '2'
        FRUIT_REPORTS_INITIAL = args.kind == 'fruit-reports' and not query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_producer_fruit_reports' AND state='installed'")
        if args.kind == 'reception-revision':
            required = ('step_packing_operations','step_inventory_packing','step_producer_fruit_reports','step_export_document_revision','step_packing_ot_layout')
            assert int(query(target_db, "SELECT count(*) FROM ir_module_module WHERE state='installed' AND name IN (%s)" % ','.join("'%s'" % name for name in required))) == len(required), 'Packing/report parents must already be installed'
        if args.kind in ('packing-producer-documents', 'packing-document-corrections'):
            assert query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_packing_process_report' AND state='installed'") == '1'
        if args.kind == 'bcch-rates':
            assert args.environment in ('development', 'cerro', 'qa-cerro')
            assert query(target_db, "SELECT 1 FROM ir_module_module WHERE name='currency_rate_live' AND state='installed'") == '1'
        if args.kind == 'advance-price-validation':
            assert args.environment in ('development', 'cerro', 'qa-cerro'), 'T305 advance destinations only'
        if args.kind in ('producer-advances', 'advance-price-validation'):
            required = ('step_packing_fruit_proforma','step_producer_daily_estimate','step_hr')
            assert int(query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN (%s) AND state='installed'" % ','.join("'%s'" % name for name in required))) == len(required)
        if args.kind == 'producer-advances' and args.with_monthly_product_exclusions:
            MODULES = ('step_packing_operations', *MODULES)
        if args.kind == 'packing-process-report':
            assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_packing_overweight','step_packing_ticket_revision') AND state='installed'") == '2'
        if args.kind == 'reception-report':
            assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_packing_reception_revision','step_packing_ticket_revision') AND state='installed'") == '2'
        if args.kind == 'agriculture-multicompany':
            required = ('step_fruit_category_unification','step_producer_fruit_reports','step_packing_operations','step_packing_ticket_revision','step_export_shipping_design')
            assert int(query(target_db, "SELECT count(*) FROM ir_module_module WHERE state='installed' AND name IN (%s)" % ','.join("'%s'" % name for name in required))) == len(required), 'T139/T140 extend installed masters and flows only'
        if args.kind == 'fruit-reports':
            assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_producer_fruit_flow','step_export_client_revision') AND state='installed'") == '2'
        BUSINESS = tuple(query(target_db, "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'step_%' OR tablename LIKE 'account_%' OR tablename LIKE 'stock_%' OR tablename LIKE 'product_%' OR tablename LIKE 'sale_%' OR tablename LIKE 'hr_%' OR tablename IN ('res_company','res_partner','res_partner_bank','res_bank','l10n_cl_customs_port')) ORDER BY tablename").splitlines())
        if args.kind == 'bpa-inventory':
            BUSINESS += ('ir_sequence',)
        if args.kind in ('sag-lot', 'sag-traceability', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'harvest-operations', 'harvest-app', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency'):
            BUSINESS = tuple(sorted(set(BUSINESS) | {'res_country', 'res_city'}))
    if args.kind in ('payroll-attendance', 'payroll-days', 'payroll-review', 'payroll-parameters', 'payroll-rounding', 'payroll-fixes', 'previred-fix', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision', 'tarja'):
        TICKET_REVISION = args.kind
        allowed = {
            'payroll-attendance': ('development', 'sys', 'cerro', 'qa-cerro'),
            'payroll-days': ('development', 'sys', 'demo-sys', 'cerro', 'qa-cerro'),
            'payroll-rounding': ('development', 'sys', 'cerro'),
            'payroll-review': ('development', 'sys'),
            'payroll-parameters': ('development',),
            'payroll-fixes': ('development', 'sys'),
            'previred-fix': ('development', 'sys'),
            'previred-simpledigital': ('development', 'sys', 'demo-sys'),
            'previred-movement-dates': ('development', 'sys'),
            'previred-revision': ('development', 'sys'),
        }.get(args.kind, ('development',))
        assert args.environment in allowed, 'Ticket destination outside approved scope'
        SETTINGS = True
        MODULES = ('step_hr_previred', 'step_hr_previred_simpledigital', 'step_hr_contract_lifecycle_simpledigital') if args.kind == 'payroll-fixes' else ('step_inventory_packing', 'step_packing_operations')
        if args.kind == 'payroll-attendance':
            MODULES = ('step_payroll_attendance_correction',)
            registry = json.loads((HERE / 'environments.json').read_text())
            target_db = registry['environments'][args.environment]['database']
            assert query(target_db, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_hr_contract_days','l10n_cl_simpledigital_payroll') AND state='installed'") == '2', 'Extend the existing payroll stack only'
        if args.kind == 'payroll-days':
            MODULES = ('step_hr_contract_days',)
        if args.kind == 'payroll-review':
            MODULES = ('step_payroll_engine_transition','step_payroll_batch_period')
        if args.kind == 'payroll-parameters':
            MODULES = ('step_payroll_engine_transition',)
        if args.kind == 'payroll-rounding':
            MODULES = ('step_hr_payroll_rounding',)
        if args.kind == 'previred-fix':
            MODULES = ('step_hr_previred',)
        if args.kind == 'previred-revision':
            MODULES = ('step_hr_previred_corrections', 'step_hr_previred_movement_dates')
        if args.kind == 'previred-movement-dates':
            MODULES = ('step_hr_previred_movement_dates',)
        if args.kind == 'previred-simpledigital':
            assert args.environment in ('development', 'sys', 'demo-sys')
            MODULES = ('step_hr_previred_corrections',)
        registry = json.loads((HERE / 'environments.json').read_text())
        target_db = registry['environments'][args.environment]['database']
        BUSINESS = tuple(query(target_db, "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'step_%' OR tablename LIKE 'hr_%' OR tablename LIKE 'account_%' OR tablename LIKE 'stock_%' OR tablename LIKE 'product_%' OR tablename LIKE 'sale_%' OR tablename LIKE 'purchase_%' OR tablename IN ('res_company','res_partner','res_partner_bank','ir_config_parameter')) ORDER BY tablename").splitlines())
    if args.kind in ('activities-company', 'activities-dashboard', 'activities-accounting-list'):
        assert args.environment in ('development', 'cerro', 'qa-cerro'), 'T179 destinations only'
        TICKET_REVISION = args.kind
        SETTINGS = True
        MODULES = ({
            'activities-company': 'step_activities_company',
            'activities-dashboard': 'step_activities_dashboard_periods',
            'activities-accounting-list': 'step_activities_accounting_company',
        }[args.kind],)
        BUSINESS = (
            'hr_salary_custom', 'hr_salary_custom_line', 'hr_salary_contract_line',
            'step_tarja', 'step_tarja_line', 'step_tarja_registry',
            'step_tarja_cost', 'step_tarja_cost_line', 'res_company_users_rel',
        )
    if args.kind == 'activities-accounting-list':
        BUSINESS += ('account_move', 'account_move_line')
    if args.attendance_refresh:
        assert args.kind == 'payroll-attendance'
        MODULES = ('step_payroll_attendance_refresh',)
        BUSINESS = ('hr_employee', 'hr_contract', 'hr_leave', 'hr_work_entry',
                    'hr_payslip', 'hr_payslip_line', 'hr_payslip_worked_days',
                    'hr_payslip_input', 'account_move', 'account_move_line')
    if args.kind == 'payroll-personal-time':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T252 destinations only'
        TICKET_REVISION = args.kind
        SETTINGS = True
        MODULES = ('step_payroll_personal_time',)
        BUSINESS = ('hr_employee', 'hr_contract', 'hr_leave', 'hr_work_entry', 'hr_payslip', 'hr_payslip_line')
    if args.kind == 'payroll-movement-hours':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T254 destinations only'
        TICKET_REVISION = args.kind
        SETTINGS = True
        MODULES = ('step_payroll_movement_hours',)
        BUSINESS = ('hr_employee_movement', 'hr_employee_movement_line', 'hr_employee_movement_type',
                    'hr_contract', 'hr_salary_rule', 'hr_payslip', 'hr_payslip_line')
    if args.kind == 'contract-communes':
        assert args.environment in ('development', 'steps'), 'T402 destinations only'
        TICKET_REVISION = args.kind
        SETTINGS = True
        MODULES = ('step_hr_contract_lifecycle',)
        BUSINESS = ('hr_contract', 'hr_employee', 'hr_leave', 'hr_work_entry',
                    'hr_payslip', 'hr_payslip_line', 'hr_payslip_worked_days',
                    'hr_payslip_input', 'hr_labor_document', 'hr_severance',
                    'account_move', 'account_move_line', 'res_partner')
    if args.kind == 'payroll-contract-cause':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T253 destinations only'
        TICKET_REVISION = args.kind
        SETTINGS = True
        MODULES = ('step_payroll_contract_cause',)
        BUSINESS = ('hr_contract', 'hr_employee', 'hr_severance', 'step_hr_termination_cause',
                    'hr_leave', 'hr_work_entry', 'hr_payslip', 'hr_payslip_line')
    if args.kind == 'previred-indicators':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T251 destinations only'
        TICKET_REVISION = args.kind
        SETTINGS = True
        MODULES = ('step_payroll_previred_indicators',)
        target_db = json.loads((HERE / 'environments.json').read_text())['environments'][args.environment]['database']
        BUSINESS = tuple(query(target_db, "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                               "AND (tablename LIKE 'hr_%' OR tablename LIKE 'account_%' "
                               "OR tablename='previred_indicator') ORDER BY tablename").splitlines())
    if args.kind == 'weekly-planning':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        TICKET_REVISION = args.kind
        MODULES = ('step_management_costs', 'step_budget_design', 'step_weekly_production_orders')
        BUSINESS = BUSINESS + ('step_management_plan_line', 'step_management_production_order_line', 'step_management_budget_month', 'step_tarja', 'stock_picking', 'stock_move', 'stock_quant', 'account_move', 'account_move_line', 'step_agriculture_application', 'step_agriculture_irrigation', 'step_hrs_machinery', 'res_users', 'res_company_users_rel', 'res_groups_users_rel')
    if args.kind == 'stock-count-policy':
        assert args.environment in ('development', 'cerro'), 'T303 standard rollout destinations only'
        TICKET_REVISION = args.kind
        MODULES = ('step_stock_count_policy',)
        BUSINESS = ('product_category', 'product_template', 'product_product', 'stock_quant',
                    'stock_move', 'stock_move_line', 'stock_location', 'calendar_event', 'mail_activity')
    if args.kind == 'mining-project-budget':
        assert args.environment == 'development', 'T302 standard rollout is Development only'
        TICKET_REVISION = args.kind
        MODULES = ('step_mining_project_budget',)
        BUSINESS = ('project_project', 'project_task', 'sale_order', 'sale_order_line',
                    'product_product', 'product_template', 'res_currency_rate', 'step_management_exchange_rate',
                    'step_mining_project_budget_line')
    if args.kind == 'mining-machinery':
        assert args.environment == 'development', 'T310 standard rollout is Development only'
        TICKET_REVISION = args.kind
        MODULES = ('step_mining_machinery',)
        BUSINESS = ('fleet_vehicle', 'fleet_vehicle_model_category', 'fleet_vehicle_odometer',
                    'step_hrs_machinery', 'step_hrs_machinery_line', 'project_project', 'account_move', 'account_move_line')
    if args.kind == 'mining-personnel':
        assert args.environment == 'development', 'T309 standard rollout is Development only'
        TICKET_REVISION = args.kind
        MODULES = ('step_mining_personnel',)
        BUSINESS = ('hr_employee', 'res_company', 'hr_contract')
    if args.kind == 'mining-ppe-catalog':
        assert args.environment == 'development', 'T306 and T307 authorize Development and the isolated mining pilot'
        TICKET_REVISION = args.kind
        MODULES = ('step_mining_ppe_catalog',)
        BUSINESS = ('hr_job', 'hr_employee', 'product_template', 'product_product',
                    'product_category', 'stock_move', 'stock_quant')
    if args.kind == 'job-company-cost':
        assert args.environment == 'development', 'T301 standard rollout is Development only'
        TICKET_REVISION = args.kind
        MODULES = ('step_hr_job_company_cost',)
        BUSINESS = ('hr_job', 'hr_employee', 'hr_contract', 'res_company', 'previred_indicator',
                    'hr_payslip', 'hr_payslip_line', 'resource_calendar', 'resource_calendar_attendance')
    if args.kind == 'machinery-category-cost':
        assert args.environment == 'development', 'T300 authorizes the general Development database only'
        TICKET_REVISION = args.kind
        MODULES = ('step_machinery_category_cost',)
        BUSINESS = ('fleet_vehicle_model_category', 'fleet_vehicle', 'type_service_machinery',
                    'monthly_consumption_line', 'monthly_radio_line', 'step_hrs_machinery',
                    'step_hrs_machinery_line', 'real_cost_machinery', 'account_move', 'account_move_line')
    if args.kind in ('payroll-steps-layout', 'payroll-simpledigital-base'):
        assert args.environment == 'development' and args.payroll_case
        global PAYROLL_CASE, PAYROLL_COMPANY_KEY
        PAYROLL_CASE = json.loads(args.payroll_case.read_text())
        assert set(PAYROLL_CASE) == {'company_id', 'batch_id'}
        assert all(type(value) is int and value > 0 for value in PAYROLL_CASE.values())
        TICKET_REVISION = args.kind
        SETTINGS = True
        module = 'step_payroll_steps_report' if args.kind == 'payroll-steps-layout' else 'step_payroll_simpledigital_base'
        MODULES = (module,)
        PAYROLL_COMPANY_KEY = module + '.company_id'
        BUSINESS = ('hr_payslip', 'hr_payslip_line', 'hr_payslip_run', 'hr_salary_rule',
                    'hr_contract', 'account_move', 'account_move_line')
    assert args.environment != 'sys' or args.kind in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'payroll-attendance', 'monthly-accounting-books', 'payroll-days', 'payroll-review', 'payroll-rounding', 'payroll-fixes', 'previred-fix', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision')
    if args.with_fruit_report_date:
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        MODULES = ('step_producer_fruit_reports', *MODULES)
    if args.with_interplant:
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        MODULES += ('step_packing_interplant',)
        BUSINESS += ('step_dispatch_guide', 'stock_picking', 'stock_move_line', 'stock_quant')
        BUSINESS += ('step_export_export', 'step_dispatch_guide_step_export_export_rel')
    if args.interplant_recipient_only:
        assert query(target_db, "SELECT 1 FROM ir_module_module WHERE name='step_packing_interplant' "
                                "AND state='installed'") == '1', 'Update the existing dispatch add-on only'
        MODULES = ('step_packing_interplant',)
    if args.with_activity_costs:
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        MODULES += ('step_activities_company',)
    if args.with_inventory_order_costs:
        MODULES += ('stock_analytic', 'step_order_inventory_costs')
        BUSINESS = tuple(dict.fromkeys((*BUSINESS, 'stock_picking', 'stock_move', 'stock_move_line',
                                       'stock_valuation_layer', 'stock_quant', 'account_move', 'account_move_line')))
    if args.with_machinery_order_costs:
        MODULES += ('step_machinery_order_costs',)
        BUSINESS = tuple(dict.fromkeys((*BUSINESS, 'step_hrs_machinery', 'step_packing_production',
                                       'step_tarja', 'step_agriculture_application')))
    if args.with_master_access:
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        MODULES += ('step_application_profiles',)
        BUSINESS += ('res_users', 'res_groups_users_rel', 'res_company_users_rel')
    if args.with_receipt_dispatch:
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        MODULES += ('step_packing_reception_revision',)
        BUSINESS += ('step_freight_dispatch_type', 'step_dispatch_guide')
    if args.with_mixed_raw_material:
        MODULES += ('step_packing_operations',)
    if args.with_mixed_pallet_settlement:
        MODULES += ('step_export',)
        BUSINESS += ('step_export_export', 'step_export_receiver_settlement',
                     'step_export_receiver_settlement_line', 'step_export_receiver_settlement_grade',
                     'step_export_producer_settlement', 'step_export_producer_settlement_line',
                     'account_move', 'account_move_line')
    assert os.geteuid() == 0 and re.fullmatch('[a-z0-9_]{1,24}', args.run_id)
    registry = json.loads((HERE / 'environments.json').read_text())
    assert args.action != 'qa' or args.environment == registry['policy']['qa'], 'Only Desarrollo is QA'
    assert args.environment != 'qa-cerro' or args.kind in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'payroll-attendance', 'payroll-days', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'harvest-operations', 'harvest-app', 'budget-design', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision','packing-tare', 'document-design', 'shipping-design', 'machinery-dashboard'), 'Only explicitly authorized T117/T118/T119/T120/T121/T114/T122 customer-QA packages'
    assert not (args.environment == 'qa-cerro' and args.action == 'certify'), 'Customer QA requires a fresh compatibility run; clone access is removed after each run'
    assert args.action != 'compatibility' or args.environment in registry['policy']['production'] or (args.environment == 'demo-sys' and args.kind in ('payroll-days', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision')) or (args.environment == 'qa-cerro' and args.kind in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'payroll-attendance', 'payroll-days', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'harvest-operations', 'harvest-app', 'budget-design', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision','packing-tare', 'document-design', 'shipping-design', 'machinery-dashboard'))
    if args.environment == 'demo-sys':
        from demo_sys_scope import check_release
        print('DEMO_SYS_SCOPE_OK '+json.dumps(check_release(args.release,registry)),flush=True)
    target = registry['environments'][args.environment]
    database, service = target['database'], target['service']
    if args.partner_sales_profile:
        MODULES = ('step_partner_sales_profile',)
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE state='installed' "
                               "AND name IN ('sale', 'purchase')") == '2'
        BUSINESS = tuple(sorted(set(BUSINESS) | {'purchase_order', 'purchase_order_line'}))
    allowed_missing = ['steps_api']
    conf = Path(target['config'])
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(conf)
    opts = cfg['options']
    assert opts.get('db_name') == database
    if args.kind in ('homepage', 'contract-communes') and args.environment == 'steps':
        legacy = query(database, "SELECT latest_version FROM ir_module_module WHERE name='steps_transport' AND state='installed'")
        paths = [Path(item.strip()) for item in opts['addons_path'].split(',')]
        if legacy == '18.0.1.5' and not any((item / 'steps_transport' / '__manifest__.py').exists() for item in paths):
            # Audited pre-existing missing addon in Steps, unrelated to the scoped release.
            # The target clone must retain the exact same legacy registration.
            allowed_missing.append('steps_transport')
    user = subprocess.check_output(['systemctl', 'show', '--value', '--property=User', service], text=True).strip()
    identity = pwd.getpwnam(user)
    stage = Path('/opt/steps-validation') / ('management_' + args.environment + '_' + args.run_id)
    stage.mkdir(parents=True, exist_ok=True, mode=0o750)
    os.chown(stage, identity.pw_uid, identity.pw_gid)
    staged = stage / 'addons'
    staged.mkdir(exist_ok=True)
    proof = extract(args.release, staged)
    if args.partner_sales_profile and args.environment != 'development':
        from move_ecoplantas_to_development import package_hash
        dev_stage = Path('/srv/odoo-data/managed-ticket-artifacts/t342-t343-partner-profile') / (
            'ps' + proof['commit'][:10])
        certified = json.loads((dev_stage / 'qa.json').read_text())
        assert certified['commit'] == proof['commit'] and certified['report']['exercised']
        assert certified['package_sha256'] == package_hash(staged / MODULES[0])
        if args.action == 'deploy':
            assert (dev_stage / 'published.json').is_file()
            assert 'PARTNER_SALES_PROFILE_OK' in (dev_stage / 'live.log').read_text(encoding='utf8')
    if args.kind in ('budget-design', 'weekly-planning', 'contract-communes'):
        PROMOTION_COLUMNS = json.loads(query(database, "SELECT json_object_agg(table_name,cols) FROM (SELECT table_name,json_agg(column_name) cols FROM information_schema.columns WHERE table_schema='public' GROUP BY table_name) s"))
    if args.kind == 'budget-design' and args.environment != registry['policy']['qa']:
        verify_development_budget_source(registry, staged, proof)
    if args.kind in ('previred-simpledigital', 'previred-revision') and tuple(map(int, proof['versions']['step_hr_previred_corrections'].split('.'))) >= (18, 0, 1, 1, 0):
        assert args.environment in ('development', 'sys'), 'T173 destinations only'
        assert args.environment != 'sys' or PREVIRED_RULE_PLAN, 'Classify the reviewed retroactive rule'
    native_agriculture_versions = {
        'step_bpa_irrigation': (18, 0, 3, 0, 0),
        'step_bpa_inventory': (18, 0, 1, 0, 1),
        'step_qa': (18, 0, 1, 1, 0),
        'step_agro_traceability': (18, 0, 1, 1, 0),
        'step_budget_design': (18, 0, 1, 1, 0),
    }
    requires_native_schema = any(
        name in proof['versions'] and tuple(map(int, proof['versions'][name].split('.'))) >= version
        for name, version in native_agriculture_versions.items())
    if requires_native_schema and not query(database,
            "SELECT 1 FROM ir_module_module WHERE name='step_agriculture_records' AND state='installed'"):
        assert args.kind == 'agriculture-records', 'The agricultural native schema requires its complete in-place migration package'
    if args.kind == 'reception-revision':
        import importlib.util
        global PACKING_TICKET_SCHEMA, PACKING_TICKET_SOURCE
        PACKING_TICKET_SOURCE = staged / 'step_packing_ticket_revision'
        specification = importlib.util.spec_from_file_location('packing_ticket_schema', PACKING_TICKET_SOURCE / 'migrate_schema.py')
        PACKING_TICKET_SCHEMA = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(PACKING_TICKET_SCHEMA)
        run('setfacl','-m','u:postgres:x',str(stage))
        for directory in (staged, PACKING_TICKET_SOURCE):
            run('setfacl','-m','u:postgres:rx',str(directory))
    if args.kind == 'product-bpa':
        global BPA_SOURCE, BPA_BASELINE
        BPA_SOURCE = staged / 'step_product_bpa'
        BPA_BASELINE = stage / 'bpa-baseline.json'
        run('setfacl','-m','u:postgres:x',str(stage))
        for directory in (staged, BPA_SOURCE):
            run('setfacl','-m','u:postgres:rx',str(directory))
        if not BPA_BASELINE.exists():
            BPA_BASELINE.touch(mode=0o666)
            BPA_BASELINE.write_text('{}')
        os.chown(BPA_BASELINE, pwd.getpwnam('postgres').pw_uid, pwd.getpwnam('postgres').pw_gid)
    if args.kind == 'agriculture-records':
        assert args.environment in ('development', 'cerro'), 'T103 reply 9598 authorizes Cerro; no other production'
        global AGRICULTURE_SOURCE, AGRICULTURE_COLUMNS
        AGRICULTURE_SOURCE = staged / 'step_agriculture_records'
        AGRICULTURE_COLUMNS = stage / 'agriculture-columns.json'
    for path in [staged, *staged.rglob('*')]:
        os.chown(path, identity.pw_uid, identity.pw_gid)
    if args.kind == 'harvest-container-control':
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN "
                     "('step_packing_operations','step_packing_interplant','step_dispatch_guide',"
                     "'step_cosecha_planning','step_packing_analytics','step_packing_reception_revision',"
                     "'step_machinery','step_hr','step_task') "
                     "AND state='installed'") == '9', 'T219 native dependencies must already be installed'
    release_sha = digest(args.release)
    if args.kind == 'sag-traceability':
        from approved_sag_traceability import verify_content, verify_authorization
        verify_content(proof)
        if args.environment == 'cerro':
            verify_authorization(args.approval_dir,args.development_proof,proof,release_sha)
        assert args.environment in ('development','cerro')
        PROMOTION_COLUMNS = json.loads(query(database, "SELECT json_object_agg(table_name,cols) FROM (SELECT table_name,json_agg(column_name) cols FROM information_schema.columns WHERE table_schema='public' GROUP BY table_name) s"))
    if args.kind == 'bpa-masters':
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN ('base_import','step_bpa_irrigation','step_product_bpa_agriculture') AND state='installed'") == '3', 'T146 extends existing native masters only'
        assert query(database, "SELECT count(*) FROM ir_model_fields WHERE model='product.template' AND name='is_bpa' AND ttype='boolean' AND state='base'") == '1', 'Use the installed native BPA flag without changing master ownership'
    if args.kind == 'bcch-rates':
        BUSINESS = tuple(sorted(set(BUSINESS) | {'res_currency', 'res_currency_rate'}))
    if args.kind in ('holding-purchase', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'packing-proforma-policy'):
        BUSINESS = tuple(sorted(set(BUSINESS) | set(query(database, "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'purchase_%'").splitlines())))
    if args.kind == 'email-login':
        BUSINESS = tuple(sorted(set(BUSINESS) | set(query(database, "SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'res_users%' OR tablename IN ('res_groups_users_rel','res_company_users_rel'))").splitlines())))
    if args.kind in ('harvest-container-control', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency'):
        PROMOTION_COLUMNS = json.loads(query(database, "SELECT json_object_agg(table_name,cols) FROM (SELECT table_name,json_agg(column_name) cols FROM information_schema.columns WHERE table_schema='public' GROUP BY table_name) s"))
        if args.kind in ('harvest-operations', 'harvest-app'):
            assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_cosecha_planning','step_packing') AND state='installed'") == '2'
        if args.kind == 'harvest-planning':
            assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_cosecha','step_management_costs','step_export') AND state='installed'") == '3', 'Harvest planning parents must already be installed'
        if args.kind == 'agro-analytics':
            assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_export_dashboard','step_packing_operations','step_inventory_packing','step_export_shipping_design') AND state='installed'") == '4', 'Analytics parents must already be installed'
        if args.kind == 'dispatch-improvements':
            assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_packing_dispatch','step_export_client_revision') AND state='installed'") == '2'
    if args.kind in ('packing-fruit-proforma', 'packing-proforma-policy'):
        required = ('step_packing_operations', 'step_packing_holding_contract', 'purchase_stock', 'l10n_cl')
        assert int(query(database, "SELECT count(*) FROM ir_module_module WHERE state='installed' AND name IN (%s)" % ','.join("'%s'" % name for name in required))) == len(required), 'T171 requires installed native packing, holding, purchase and Chile accounting'
        packing_version = query(database, "SELECT latest_version FROM ir_module_module WHERE state='installed' AND name='step_packing_operations'")
        assert tuple(map(int, packing_version.split('.'))) >= (18,0,2,12,0), 'T171 requires the T170 native expense/tax fix'
    if args.kind == 'packing-stock':
        from packing_stock_setup import capture, capture_inactive_types
        PACKING_CONFIG_LIMITS = capture(query, database)
        PACKING_INACTIVE_TYPES = capture_inactive_types(query, database)
    if args.kind == 'packing-controls':
        PACKING_ANALYTIC_PLAN_MAX=int(query(database,'SELECT COALESCE(max(id),0) FROM account_analytic_plan'))
        BUSINESS=tuple(sorted(set(BUSINESS)|set(query(database,"SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'res_users%' OR tablename IN ('res_groups_users_rel','res_company_users_rel'))").splitlines())))
    if args.kind in ('payroll-steps-layout', 'payroll-simpledigital-base', 'payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators'):
        assert query(database, "SELECT 1 FROM ir_module_module WHERE name='l10n_cl_simpledigital_payroll' AND state='installed'")
    if args.kind == 'payroll-contract-cause':
        assert query(database, "SELECT 1 FROM ir_module_module WHERE name='step_hr_contract_lifecycle' AND state='installed'")
    if args.kind == 'payroll-personal-time':
        assert query(database, "SELECT 1 FROM ir_module_module WHERE name='hr_payroll_holidays' AND state='installed'")
    if args.kind in ('activities-company', 'activities-dashboard', 'activities-accounting-list'):
        assert query(database, "SELECT 1 FROM ir_module_module WHERE name='step_hr' AND state='installed'"), 'Use the installed Activities app'
    installed = json.loads(query(database, "SELECT COALESCE(json_object_agg(name,latest_version),'{}'::json) FROM ir_module_module WHERE state='installed' AND name IN (%s)" % ','.join("'%s'" % name for name in MODULES)))
    if args.with_machinery_order_costs:
        required = ('step_bpa_irrigation', 'step_cosecha_operations', 'step_activities_company',
                    'step_packing_operations', 'step_harvest_container_control')
        count = query(database, "SELECT count(*) FROM ir_module_module WHERE state='installed' AND name IN (%s)"
                      % ','.join(repr(name) for name in required))
        assert int(count) == len(required), 'T278 requires the installed native order models'
    if args.with_inventory_order_costs:
        required = ('step_cosecha_operations', 'step_activities_company', 'step_bpa_inventory', 'stock_account')
        count = query(database, "SELECT count(*) FROM ir_module_module WHERE state='installed' AND name IN (%s)"
                      % ','.join(repr(name) for name in required))
        assert int(count) == len(required), 'T279 requires the installed native agricultural and valuation modules'
    if args.with_activity_costs:
        assert {'step_cosecha_operations', 'step_activities_company'} <= set(installed), (
            'T274 updates the installed Activities and Harvest modules'
        )
    if args.kind == 'packing':
        PACKING_INITIAL_MIGRATION = tuple(map(int, installed['step_packing_operations'].split('.'))) < (18, 0, 2, 8, 0)
    if args.kind == 'export':
        old_export = tuple(map(int, installed['step_export'].split('.')))
        EXPORT_SALE_ADDITION = old_export < (18, 0, 2, 9, 5)
        EXPORT_PORT_ADDITIONS = old_export < (18, 0, 2, 9, 6)
    if PRODUCERS:
        assert set(installed) >= set(MODULES) - {'step_producers_integrations'}, 'Revise only installed agricultural apps'
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN ('step_account_treasury','step_packing_operations') AND state='installed'") == '2', 'Bridge dependencies must already be installed'
    if SETTINGS and args.kind not in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision', 'payroll-attendance', 'payroll-review', 'payroll-rounding', 'estimate-report','contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'payroll-steps-layout', 'payroll-simpledigital-base', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
        assert set(installed) == set(MODULES), 'Repair only existing modules'
    if SETTINGS or PRODUCERS or TICKET_REVISION in ('sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
        assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to upgrade','to install','to remove')"), 'Pending upgrades'
    for name, old in installed.items():
        assert tuple(map(int, proof['versions'][name].split('.'))) >= tuple(map(int, old.split('.'))), 'Downgrade refused: ' + name
    if args.kind == 'weekly-planning':
        assert set(installed) >= {'step_management_costs', 'step_budget_design'}, 'Update installed planning modules and install the native OP bridge'
        assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to upgrade','to install','to remove')")
    if args.kind == 'job-company-cost':
        assert query(database, "SELECT 1 FROM ir_module_module WHERE name='l10n_cl_simpledigital_payroll' AND state='installed'")
        assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to upgrade','to install','to remove')")
    if args.kind == 'machinery-category-cost':
        assert query(database, "SELECT 1 FROM ir_module_module WHERE name='step_machinery' AND state='installed'")
        assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to upgrade','to install','to remove')")
    update = [name for name in MODULES if name in installed]
    install = ['step_agriculture_catalogs'] if args.kind == 'management' else ['step_producers_integrations'] if PRODUCERS and 'step_producers_integrations' not in installed else []
    if args.kind == 'weekly-planning':
        install = [name for name in MODULES if name not in installed]
    if args.kind in ('estimate-report','contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
        install = [name for name in MODULES if name not in installed]
    if args.kind in ('activities-company', 'activities-dashboard', 'activities-accounting-list', 'payroll-steps-layout', 'payroll-simpledigital-base', 'payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'payroll-attendance','payroll-review', 'payroll-parameters','payroll-rounding','previred-simpledigital', 'previred-movement-dates', 'previred-revision'):
        install = [name for name in MODULES if name not in installed]
    if args.kind == 'mining-project-budget':
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN "
                               "('project','sale_project','fleet','hr','step_management_costs') AND state='installed'") == '5'
        assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to upgrade','to install','to remove')")
    if args.kind == 'mining-ppe-catalog':
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN "
                               "('step_hr','step_labor_protection','step_machinery','stock') AND state='installed'") == '4'
        assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to upgrade','to install','to remove')")
    if args.kind == 'stock-count-policy':
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN ('stock','calendar') AND state='installed'") == '2'
        assert not query(database, "SELECT name FROM ir_module_module WHERE state IN ('to upgrade','to install','to remove')")
    if args.kind in ('machinery-category-cost', 'job-company-cost', 'mining-project-budget', 'mining-machinery', 'mining-personnel', 'mining-ppe-catalog', 'stock-count-policy'):
        install = [name for name in MODULES if name not in installed]
    if args.kind == 'agriculture-records' and args.environment == 'cerro':
        # Preserve Cerro's installed scope: no inventory bridge or budget app
        # merely because their sources share the immutable release.
        install = [name for name in install if name == 'step_agriculture_records']
    if args.kind == 'sale-format' and SALE_FORMAT_INITIAL:
        install = ['step_sale_export_report']
    if args.kind == 'client-revision' and CLIENT_REVISION_INITIAL:
        install = ['step_export_client_revision']
    if args.kind == 'management' and query(database, "SELECT 1 FROM ir_module_module WHERE name='step_producers' AND state='installed'"):
        install.append('step_management_costs_producers')
    addon_paths = opts['addons_path'].split(',')
    baseline = {'config_sha256': digest(conf), 'modules': {}}
    global SHIPPING_ANALYTIC_BASELINE
    if args.kind == 'contract-communes':
        baseline['commune_audit_helper'] = digest(HERE / 'preserve_contract_commune_partner_audit.py')
        baseline['commune_dependencies'] = {}
        for name in ('base_address_extended', 'l10n_cl_communes'):
            source = next(Path(path.strip()) / name for path in addon_paths
                          if (Path(path.strip()) / name / '__manifest__.py').exists())
            baseline['commune_dependencies'][name] = tree_hash(source)
    if args.kind == 'shipping-design' and tuple(map(int, proof['versions']['step_export_shipping_design'].split('.'))) >= (18, 0, 1, 0, 3):
        assert query(database, "SELECT count(*) FROM ir_module_module WHERE name IN "
                     "('step_export_shipping_design','step_export_shipment_provision') AND state='installed'") == '2'
        SHIPPING_ANALYTIC_BASELINE = shipping_analytic_baseline(database)
        baseline['shipping_analytic'] = SHIPPING_ANALYTIC_BASELINE
    if args.kind == 'packaging-master':
        from packing_material_hierarchy_setup import capture
        global MATERIAL_HIERARCHY_PLAN
        MATERIAL_HIERARCHY_PLAN = capture(query, database, args.environment)
        baseline['material_hierarchy'] = MATERIAL_HIERARCHY_PLAN
        baseline['material_hierarchy_adapter'] = digest(HERE / 'packing_material_hierarchy_setup.py')
    for name in installed:
        source = next(Path(path.strip()) / name for path in addon_paths if (Path(path.strip()) / name / '__manifest__.py').exists())
        baseline['modules'][name] = {'source': str(source), 'sha256': tree_hash(source), 'version': installed[name]}
    if args.with_mixed_pallet_settlement and args.action in ('qa', 'compatibility', 'certify', 'deploy'):
        approved = proof['export_base']
        current = baseline['modules']['step_export']
        assert current['version'] == approved['version'] and current['sha256'] == approved['sha256'], (
            'The installed Export code differs from the base of the mixed-pallet release', current)
        # Export changes Python allocation only. Its installed views and
        # relations belong to other modules and must not be initialized again.
        update.remove('step_export')
    if SETTINGS or PRODUCERS or TICKET_REVISION in ('sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
        condition = "" if TICKET_REVISION in ('payroll-review', 'payroll-parameters', 'payroll-rounding', 'sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability') else " AND name LIKE 'step%'"
        shared = json.loads(query(database, "SELECT json_object_agg(name,latest_version) FROM ir_module_module WHERE state='installed'" + condition))
        baseline['shared_modules'] = {}
        for name, version in shared.items():
            source = next((Path(path.strip()) / name for path in addon_paths if (Path(path.strip()) / name / '__manifest__.py').exists()), None)
            baseline['shared_modules'][name] = {'version': version, 'sha256': tree_hash(source) if source else None}
        if TICKET_REVISION in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'payroll-attendance', 'payroll-days', 'payroll-review', 'payroll-parameters', 'payroll-rounding', 'payroll-fixes', 'previred-fix', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision'):
            payroll_dependencies = ('hr_payroll', 'l10n_cl_simpledigital_payroll')
            if TICKET_REVISION == 'payroll-parameters':
                payroll_dependencies += ('step_payroll_batch_period',)
            for name in payroll_dependencies:
                version = query(database, "SELECT latest_version FROM ir_module_module WHERE name='%s' AND state='installed'" % name)
                source = next(Path(path.strip()) / name for path in addon_paths if (Path(path.strip()) / name / '__manifest__.py').exists())
                assert version, 'Payroll provider must already be installed'
                baseline['shared_modules'][name] = {'version': version, 'sha256': tree_hash(source)}
    if TICKET_REVISION == 'payroll-days':
        baseline['allowance_rules'] = query(database, "SELECT md5(string_agg(to_jsonb(r)::text, '' ORDER BY r.id)) FROM hr_salary_rule r JOIN ir_model_data d ON d.res_id=r.id WHERE d.model='hr.salary.rule' AND d.module='l10n_cl_simpledigital_payroll' AND d.name IN ('hr_rule_colocation','hr_rule_movility')")
    if args.kind in ('previred-simpledigital', 'previred-movement-dates', 'previred-revision', 'previred-fix'):
        baseline['previred_cases'] = PREVIRED_CASES
        baseline['previred_retroactive_rules'] = PREVIRED_RULE_PLAN
    if args.kind == 'packing-proforma-policy':
        baseline['proforma_policy_plan'] = PROFORMA_POLICY_PLAN
        baseline['proforma_policy_helper'] = digest(HERE / 'proforma_policy_case.py')
    if PAYROLL_CASE:
        baseline['payroll_case'] = PAYROLL_CASE
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    base = ['sudo', '-u', user, '/usr/bin/python3.10', '/opt/odoo18/odoo-bin']
    if args.kind == 'sag-traceability' and args.environment == 'cerro':
        base[-1] = str(HERE / 'run_sag_cerro_upgrade.py')
    if args.kind in ('reception-variety', 'reception-packaging-match', 'harvest-container-control', 'weekly-planning'):
        base[-1] = str(HERE / 'run_canonical_fruit_upgrade.py')
    options = ['-c', str(conf), '--no-http', '--http-interface=127.0.0.1', '--http-port=0', '--gevent-port=0', '--workers=0', '--max-cron-threads=0', '--without-demo=all']
    qa_db = 'MANAGEMENT_QA_' + args.environment.upper() + '_' + args.run_id
    if args.action == 'certify':
        if args.kind == 'homepage' and 'steps_transport' in allowed_missing:
            assert query(qa_db, "SELECT latest_version FROM ir_module_module WHERE name='steps_transport' AND state='installed'") == '18.0.1.5'
        # Retry read-only post-test checks without repeating an unchanged suite.
        assert json.loads((stage / 'baseline.json').read_text()) == baseline
        logs=sorted(stage.glob('qa-*.log'))
        assert len(logs)==1
        text=logs[0].read_text(errors='replace')
        successful = 'Modules loaded.' in text if args.kind == 'homepage' else re.search(r"0 failed, 0 error\(s\) of [1-9][0-9]* tests when loading database '"+re.escape(qa_db)+"'",text)
        comparison = None
        if args.packing_caliber_baseline:
            comparison = verify_caliber_menu_baseline(
                args.packing_caliber_baseline, stage, baseline, logs[0], qa_db, allowed_missing)
            print('MANAGEMENT_PACKING_BASELINE_OK ' + json.dumps(comparison), flush=True)
        else:
            assert successful and not errors(text, allowed_missing)
        assert snapshot(qa_db) == json.loads((stage / 'business_before.json').read_text())
        verify(base,options,qa_db,staged,opts,proof,stage,{*installed,*install})
        (stage/'qa_passed.json').write_text(json.dumps({
            'commit': proof['commit'], 'release_sha256': release_sha, 'database': qa_db, 'log': str(logs[0]),
            **({'backend_versions': proof['versions'], 'environment': args.environment,
                'feature': args.kind, 'business_preserved': True} if args.kind in ('harvest-app', 'reception-excel') else {}),
            **({'packing_caliber_baseline': comparison} if comparison else {}),
        }))
        print('MANAGEMENT_CERTIFY_OK '+args.environment,flush=True)
        return
    if args.action in ('qa', 'compatibility'):
        if SETTINGS or PRODUCERS or TICKET_REVISION in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
            if settings_lease is None:
                settings_lease = open('/run/lock/steps-environments.lock', 'a')
                fcntl.flock(settings_lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for command in Path('/proc').glob('[0-9]*/cmdline'):
                try:
                    argv = command.read_bytes().decode(errors='replace').split('\x00')
                except OSError:
                    continue
                for index, arg in enumerate(argv):
                    if Path(arg).name in ('odoo-bin','run_sag_cerro_upgrade.py','run_canonical_fruit_upgrade.py'):
                        assert not any(option in ('-u', '-i', '--update', '--init') or option.startswith(('--update=', '--init=')) for option in argv[index + 1:]), 'Concurrent Odoo upgrade'
        if args.kind == 'homepage':
            from verify_home_heading_http import capture_before
            capture_before(target['url'], stage)
        from customer_qa_clone_access import clone_database_access
        clone_access = clone_database_access(query, qa_db, stage) if args.environment == 'qa-cerro' else nullcontext()
        with clone_access:
            # Catch import/API compatibility errors before restoring a whole clone.
            import_probe = "import sys,importlib.util\nsys.path.insert(0,'/opt/odoo18')\nspec=importlib.util.spec_from_file_location('odoo.addons.step_agriculture_catalogs.models.catalogs',%r)\nmodule=importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\nprint('CATALOG_IMPORT_OK')\n" % str(staged / 'step_agriculture_catalogs/models/catalogs.py')
            if args.kind == 'management':
                run('/usr/bin/python3.10', '-c', import_probe)
            assert not query('postgres', "SELECT 1 FROM pg_database WHERE datname='%s'" % qa_db), 'Use a fresh run_id'
            data_directory = Path(query('postgres', 'SHOW data_directory'))
            storage = os.statvfs(data_directory)
            available = storage.f_bavail * storage.f_frsize
            source_bytes = int(query(database, 'SELECT pg_database_size(current_database())'))
            required = max(1024**3, 2 * source_bytes + 512 * 1024**2)
            assert available >= required, (
                'Insufficient PostgreSQL data space for a private clone; retire superseded '
                'copies with retained snapshots before retrying', available, required)
            print('MANAGEMENT_DATA_SPACE_OK '+json.dumps({'available_bytes': available,
                'required_bytes': required, 'database': database}), flush=True)
            (stage / 'baseline.json').write_text(json.dumps(baseline, indent=2))
            with (stage / 'source.dump').open('wb') as stream:
                run('sudo', '-u', 'postgres', 'pg_dump', '-Fc', database, stdout=stream)
            run('sudo', '-u', 'postgres', 'createdb', '-O', opts['db_user'], qa_db)
            query(qa_db, 'CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;')
            with (stage / 'source.dump').open('rb') as stream:
                run('sudo', '-u', 'postgres', 'pg_restore', '--no-owner', '--no-acl', '--no-comments', '--role', opts['db_user'], '-d', qa_db, stdin=stream)
            # Compare the exact immutable dump restored for this run. The live QA
            # service can legitimately receive edits while pg_dump is running.
            before = snapshot(qa_db)
            if args.kind == 'contract-communes':
                from preserve_contract_commune_partner_audit import capture as capture_partner_audit
                partner_audit = capture_partner_audit(query, qa_db, stage / 'partner-audit.json')
            (stage / 'business_before.json').write_text(json.dumps(before, indent=2))
            query(qa_db, 'UPDATE ir_cron SET active=false; UPDATE ir_mail_server SET active=false;')
            data = stage / 'data'
            source_store = Path(opts['data_dir']) / 'filestore' / database
            if source_store.exists():
                destination = data / 'filestore' / qa_db
                destination.mkdir(parents=True, exist_ok=True)
                run('rsync', '-a', str(source_store) + '/', str(destination) + '/')
            for path in [data, *data.rglob('*')] if data.exists() else []:
                os.chown(path, identity.pw_uid, identity.pw_gid)
            log = stage / ('qa-' + stamp + '.log')
            # HTTP tests must use a real private port and must never select the
            # source service's database through its inherited dbfilter.
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                private_port = listener.getsockname()[1]
            qa_options = [option for option in options if not option.startswith('--http-port=')]
            qa_options += ['--http-port=' + str(private_port), '--db-filter=^' + qa_db + '$']
            query(qa_db, "UPDATE ir_config_parameter SET value='http://127.0.0.1:%s' WHERE key='web.base.url'" % private_port)
            print('MANAGEMENT_QA_BEGIN ' + json.dumps({'database': qa_db, 'log': str(log), 'commit': proof['commit']}), flush=True)
            test_modules = [*update, *install]
            if args.with_inventory_order_costs:
                # The integration test exercises the native analytic widget data
                # and valuation without relying on OCA's demo-only fixtures.
                test_modules.remove('stock_analytic')
            if args.kind == 'agriculture-records':
                # Always exercise the complete 33-model migration/form suite.
                # Other module suites need repeating when their actual source
                # changes from the destination, not just its overlay directory.
                test_modules = [name for name in test_modules if name == 'step_agriculture_records'
                    or name in install or tree_hash(staged / name) != baseline['modules'][name]['sha256']]
            if args.kind == 'harvest-container-control' and args.action == 'compatibility':
                # The complete dispatch and interplant regression suite runs in Development.
                test_modules = ['step_harvest_container_control']
            tags = ','.join('/' + name for name in test_modules)
            if args.interplant_recipient_only:
                tags = ','.join('/step_packing_interplant:InterplantCase.' + case for case in (
                    'test_recipient_domains_and_native_views',
                    'test_select_recipient_in_untyped_dispatch',
                ))
                tags += ',/step_packing_interplant:DispatchExcelCase.test_excel_new_matrix_shipment_branch_dispatch_and_retry'
                tags += ',/step_packing_interplant:DispatchExcelCase.test_excel_checks_rows_before_moving_stock'
                tags += ',/step_packing_interplant:DispatchExcelCase.test_excel_reports_all_existing_shipment_differences'
            if args.kind == 'producer-advances' and args.with_monthly_product_exclusions:
                # These tests assert direct invoice creation in a stack without
                # proformas. Here that entry point prepares proformas instead.
                tags += ',-/step_packing_operations:TestMonthlyFruitAccounting'
                tags += ',-/step_packing_operations:TestPackingOperations.test_contract_value_monthly_bill_and_national_return'
            if args.with_mixed_raw_material:
                tags = ','.join((
                    '/step_packing_ticket_revision',
                    '/step_packing_operations:TestPackingOperations.test_packing_close_moves_real_stock_without_manufacturing',
                    '/step_packing_operations:TestPackingOperations.test_reverse_packing_close_restores_stock_and_allows_reclose',
                ))
            if args.kind == 'packing-output-lots' and args.action == 'compatibility':
                cases = (
                    'test_ot_lot_defaults_and_changes_validated_export_and_national_tags',
                    'test_ot_lot_fills_new_detail_and_is_scoped_to_product_company',
                    'test_packing_close_moves_real_stock_without_manufacturing',
                    'test_reverse_packing_close_restores_stock_and_allows_reclose',
                )
                tags = ','.join('/step_packing_operations:TestPackingOperations.' + name for name in cases)
            if args.kind in ('packing-material-consumption', 'packing-tag-folio') and args.action == 'compatibility':
                # Development runs the full suite. Destination copies exercise
                # preparation, stock consumption and the independent order probe.
                material_cases = (
                    'test_materials_include_legacy_export_with_raw_product',
                    'test_material_review_detects_changed_pallet_and_requires_reason',
                    'test_packing_close_moves_real_stock_without_manufacturing',
                    'test_packing_close_without_stock_fails',
                )
                tags = ','.join('/step_packing_operations:TestPackingOperations.' + name
                                for name in material_cases)
                if args.kind == 'packing-tag-folio':
                    tags += ',/step_packing_tag_folio,/step_packing_operations:TestPackingOperations.test_reverse_packing_close_restores_stock_and_allows_reclose'
            if args.kind == 'agriculture-holding':
                tags += ',/step_agro_analytics:ProducerCase,/step_packing_stock_flow:PackingStockFlowCase'
            print('MANAGEMENT_TEST_SCOPE ' + json.dumps(test_modules), flush=True)
            init_options = ['-i', ','.join(install)] if install else []
            update_options = ['-u', ','.join(update)] if update else []
            if args.kind == 'reception-revision':
                packing_schema('prepare',qa_db,staged,stage)
            if args.kind == 'mining-ppe-catalog':
                run_ppe_catalog_migration(staged, qa_db)
            if args.kind == 'product-bpa':
                run('sudo','-u','postgres','/usr/bin/python3.10',str(BPA_SOURCE/'migrate_schema.py'),'prepare',qa_db)
            if args.kind == 'agriculture-records':
                agriculture_migrate('prepare', qa_db, AGRICULTURE_SOURCE)
            from private_report_http import customer_qa_test_loopback
            test_loopback = customer_qa_test_loopback(qa_db, private_port, opts) if args.kind == 'harvest-app' and args.environment == 'qa-cerro' else nullcontext()
            test_environment = dict(os.environ)
            if args.kind == 'harvest-app':
                # HttpCase creates several short-lived request threads. Limit
                # glibc's retained per-thread virtual arenas instead of raising
                # the destination's address-space or isolation limits.
                test_environment['MALLOC_ARENA_MAX'] = '2'
                print('HARVEST_HTTP_ALLOCATOR_ARENAS 2 destination_memory_limits_unchanged', flush=True)
            with test_loopback:
                result = subprocess.run(base + qa_options + ['-d', qa_db, '--addons-path=' + str(staged) + ',' + opts['addons_path'], '--data-dir=' + str(data)] + init_options + update_options + ['--test-enable', '--test-tags', tags, '--stop-after-init', '--logfile=' + str(log)], env=test_environment)
            text = log.read_text(errors='replace')
            print('\n'.join(line for line in text.splitlines() if 'tests.result' in line or ' ERROR ' in line or ' FAIL' in line)[-7000:], flush=True)
            results = re.findall(r'0 failed, 0 error\(s\) of ([1-9][0-9]*) tests when loading database ' + re.escape("'" + qa_db + "'"), text)
            functional_probe = args.kind == 'homepage' or args.partner_sales_profile
            assert result.returncode == 0 and (results or (functional_probe and 'Modules loaded.' in text)) and not errors(text, allowed_missing), 'QA failed: ' + str(log)
            if args.kind == 'reception-revision':
                packing_schema('finalize',qa_db,staged,stage)
            if args.kind == 'product-bpa':
                run('sudo','-u','postgres','/usr/bin/python3.10',str(BPA_SOURCE/'migrate_schema.py'),'finalize',qa_db)
            if args.kind == 'agriculture-records':
                agriculture_migrate('finalize', qa_db, AGRICULTURE_SOURCE)
            if args.kind == 'packing-stock':
                from packing_stock_setup import configure
                configure(base, options, qa_db, staged, opts, stage, query, PACKING_CONFIG_LIMITS, PACKING_INACTIVE_TYPES)
            if args.kind == 'packing-controls':
                from packing_controls_setup import configure
                configure(base,options,qa_db,staged,opts,stage)
            if args.kind == 'packaging-master':
                from packing_material_hierarchy_setup import configure
                configure(base, options, qa_db, staged, opts, stage, MATERIAL_HIERARCHY_PLAN)
            if PREVIRED_RULE_PLAN:
                configure_retroactive(base, options, qa_db, staged, opts, stage)
            if args.kind == 'contract-communes':
                from preserve_contract_commune_partner_audit import restore as restore_partner_audit
                restore_partner_audit(query, qa_db, partner_audit)
            assert snapshot(qa_db) == before, 'Business amounts/rows changed during migration'
            if args.with_inventory_order_costs:
                from configure_inventory_order_costs import configure
                configure(base, options, qa_db, staged, opts, stage, new_stock_analytic='stock_analytic' in install)
            if args.reception_lot_plan:
                repair_receipt_lots(base, options, qa_db, staged, opts, stage, args.reception_lot_plan)
            if args.reception_product_plan:
                run_receipt_product_case(base, options, qa_db, staged, opts, stage, args.reception_product_plan, 'rehearse')
            if args.packing_output_lot_plan:
                repair_receipt_lots(base, options, qa_db, staged, opts, stage, args.packing_output_lot_plan, output=True)
            if PAYROLL_CASE:
                configure_payroll_company(base, options, qa_db, staged, opts, stage)
            verify(base, options, qa_db, staged, opts, proof, stage, {*installed, *install})
            if args.kind in ('reception-report', 'packing-process-report', 'packing-producer-documents', 'packing-document-corrections'):
                assert snapshot(qa_db) == before, 'Report verification must preserve every original business row'
            if args.kind == 'email-login':
                from verify_email_http import verify_http
                verify_http(base, options, qa_db, staged, opts, stage)
                assert snapshot(qa_db) == before, 'HTTP fixture cleanup changed original business/account records'
                if args.normalize_user_id:
                    clone_options = options + ['--addons-path=' + str(staged) + ',' + opts['addons_path'], '--data-dir=' + str(data)]
                    normalize_approved_account(base, clone_options, qa_db, args, False)
                    assert snapshot(qa_db) == before, 'Normalization dry run changed the clone'
            (stage / 'qa_passed.json').write_text(json.dumps({'commit': proof['commit'], 'release_sha256': release_sha, 'database': qa_db, 'log': str(log), 'monthly_fruit_plan': MONTHLY_FRUIT_PLAN,
                'feature': args.kind, 'environment': args.environment, 'business_preserved': True,
                **({'backend_versions': proof['versions']} if args.kind == 'harvest-app' else {}),
                'proforma_policy_plan': PROFORMA_POLICY_PLAN, 'shared_producer_reception': SHARED_PRODUCER_RECEPTION,
                'proforma_policy_helper': digest(HERE / 'proforma_policy_case.py') if args.kind == 'packing-proforma-policy' else None,
                'reception_lot_plan': digest(args.reception_lot_plan) if args.reception_lot_plan else None,
                'reception_product_plan': digest(args.reception_product_plan) if args.reception_product_plan else None,
                'reception_product_helper': digest(HERE / 'receipt_product_case.py') if args.reception_product_plan else None,
                'packing_output_lot_plan': digest(args.packing_output_lot_plan) if args.packing_output_lot_plan else None,
                'packing_output_lot_repair': {name: digest(HERE / name) for name in ('repair_packing_output_lots.py', 'repair_reception_lots.py')} if args.packing_output_lot_plan else None,
                'reception_lot_repair': digest(HERE / 'repair_reception_lots.py') if args.reception_lot_plan else None}))
            print('MANAGEMENT_QA_OK ' + args.environment, flush=True)
            return
    passed = json.loads((stage / 'qa_passed.json').read_text())
    if args.kind == 'packing-holding-contract' and args.environment == 'cerro' and tuple(map(int, proof['versions']['step_packing_operations'].split('.'))) >= (18,0,2,12,0):
        assert MONTHLY_FRUIT_PLAN and passed.get('monthly_fruit_plan') == MONTHLY_FRUIT_PLAN, 'Deploy requires the same unchanged customer case proof'
    if args.kind == 'packing-fruit-proforma' and args.environment == 'cerro':
        assert MONTHLY_FRUIT_PLAN and passed.get('monthly_fruit_plan') == MONTHLY_FRUIT_PLAN, 'Deploy requires the same reviewed T171 draft/proforma case proof'
    if args.packing_output_lot_plan:
        assert passed['packing_output_lot_plan'] == digest(args.packing_output_lot_plan)
        assert passed['packing_output_lot_repair'] == {name: digest(HERE / name) for name in ('repair_packing_output_lots.py', 'repair_reception_lots.py')}
    else:
        assert not passed.get('packing_output_lot_plan'), 'Deploy the same approved OT lot repair tested in the clone'
    if args.reception_lot_plan:
        assert passed['reception_lot_plan'] == digest(args.reception_lot_plan)
        assert passed['reception_lot_repair'] == digest(HERE / 'repair_reception_lots.py')
    else:
        assert not passed.get('reception_lot_plan'), 'Deploy the same approved lot repair tested in the clone'
    if args.reception_product_plan:
        assert passed['reception_product_plan'] == digest(args.reception_product_plan)
        assert passed['reception_product_helper'] == digest(HERE / 'receipt_product_case.py')
    else:
        assert not passed.get('reception_product_plan'), 'Deploy the same receipt product correction tested in the clone'
    if args.kind == 'packing-proforma-policy':
        assert passed.get('proforma_policy_plan') == PROFORMA_POLICY_PLAN
        assert passed.get('proforma_policy_helper') == digest(HERE / 'proforma_policy_case.py')
    if (args.kind == 'agriculture-multicompany' and args.environment == 'cerro'
            and proof['versions']['step_agriculture_multicompany'] == '18.0.1.0.4'):
        assert SHARED_PRODUCER_RECEPTION and passed.get('shared_producer_reception') == SHARED_PRODUCER_RECEPTION, (
            'Certify the reported reception in a fresh Cerro copy before deployment')
    assert passed['commit'] == proof['commit'] and passed['release_sha256'] == release_sha
    release_root = Path('/opt/steps-managed/releases') / args.environment / proof['commit']
    if args.action == 'deploy':
        assert args.backup_root.is_absolute() and args.backup_root.is_dir(), 'Select an existing backup directory'
        args.backup_root = args.backup_root.resolve()
        if args.kind == 'producer-advances':
            assert args.pdf_review and args.pdf_review.is_file(), 'Review the T175 summary and large annex PDF pages before publication'
            review = json.loads(args.pdf_review.read_text(encoding='utf-8-sig'))
            assert review['reviewed'] is True
            expected = {'t175-smoke-advances.pdf', 't175-large-advance.pdf'}
            if tuple(map(int, proof['versions']['step_producer_advances'].split('.'))) >= (18, 0, 1, 2, 0):
                expected.add('t195-received-advance.pdf')
            if tuple(map(int, proof['versions']['step_producer_advances'].split('.'))) >= (18, 0, 1, 2, 2):
                expected.add('t258-packed-advance.pdf')
            if tuple(map(int, proof['versions']['step_packing_fruit_proforma'].split('.'))) >= (18, 0, 1, 2, 4):
                expected.update(('t171-smoke-proformas.pdf', 't171-large-proforma.pdf'))
            assert set(review['files']) == expected
            for filename, item in review['files'].items():
                assert item['sha256'] == digest(stage / filename)
                assert item['pages']
        if args.kind == 'packing-proforma-policy' and args.environment == 'cerro':
            assert args.pdf_review and args.pdf_review.is_file(), 'Review the corrected 46 proforma PDF before publication'
            review = json.loads(args.pdf_review.read_text())
            assert review['reviewed'] is True and review['sha256'] == digest(stage / 't171-review-proforma.pdf')
        if args.kind == 'packing-fruit-proforma':
            assert args.pdf_review and args.pdf_review.is_file(), 'Inspect the T171 summary and thousand-row annex PDFs before publication'
            review = json.loads(args.pdf_review.read_text(encoding='utf-8-sig'))
            assert review['reviewed'] is True
            expected = {'t171-smoke-proformas.pdf', 't171-large-proforma.pdf'}
            if args.environment == 'cerro':
                expected.add('t171-actual-proforma.pdf')
            assert set(review['files']) == expected
            for filename, item in review['files'].items():
                assert item['sha256'] == digest(stage / filename), 'T171 visual review belongs to another PDF/package'
                assert item['pages']
        if args.kind == 'payroll-steps-layout':
            assert args.pdf_review and args.pdf_review.is_file(), 'Review the rendered T180 PDF'
            review = json.loads(args.pdf_review.read_text(encoding='utf-8-sig'))
            assert review == {'reviewed': True, 'sha256': digest(stage / 't180-receipt.pdf')}
        if args.kind == 'reception-report':
            assert args.pdf_review and args.pdf_review.is_file(), 'Inspect every native PDF page before publication'
            review = json.loads(args.pdf_review.read_text(encoding='utf-8-sig'))
            assert review['reviewed'] is True
            expected_pdfs = {'receipt-short.pdf','receipt-long.pdf'} | ({'receipt-reported.pdf'} if args.environment == 'qa-cerro' else set())
            assert expected_pdfs == set(review['files'])
            for filename, item in review['files'].items():
                assert item['sha256'] == digest(stage/'data'/filename), 'Visual review belongs to another PDF/package'
                assert item['pages']
        if args.environment != registry['policy']['qa']:
            if args.kind == 'budget-design':
                assert args.development_proof, 'T220 requires certification in Development'
                certified = json.loads((args.development_proof / 'qa_passed.json').read_text())
                assert certified['commit'] == proof['commit'] and certified['release_sha256'] == release_sha
                assert certified['database'].startswith('MANAGEMENT_QA_DEVELOPMENT_')
            elif args.kind == 'harvest-container-control':
                assert args.development_proof, 'T219 requires certification in Development'
                certified = json.loads((args.development_proof / 'qa_passed.json').read_text())
                assert certified['commit'] == proof['commit'] and certified['release_sha256'] == release_sha
                assert certified['database'].startswith('MANAGEMENT_QA_DEVELOPMENT_')
                live_dev = Path('/opt/steps-managed/releases/development') / proof['commit'] / 'release.json'
                assert live_dev.is_file() and json.loads(live_dev.read_text()) == proof, 'Publish T219 in Development first'
            elif args.kind == 'reception-variety' and args.environment == 'cerro':
                assert args.development_proof, 'T152 requires Development clone certification'
                certified = json.loads((args.development_proof / 'qa_passed.json').read_text())
                assert certified['commit'] == proof['commit'] and certified['release_sha256'] == release_sha
                assert certified['database'].startswith('MANAGEMENT_QA_DEVELOPMENT_')
            elif (args.attendance_refresh and args.environment == 'sys'
                  and proof['versions'] == {'step_payroll_attendance_refresh': '18.0.1.0.0'}):
                assert args.development_proof, 'Certify the emergency package in a Development copy first'
                certified = json.loads((args.development_proof / 'qa_passed.json').read_text())
                assert certified['commit'] == proof['commit'] and certified['release_sha256'] == release_sha
                assert certified['database'].startswith('MANAGEMENT_QA_DEVELOPMENT_')
            elif (args.kind == 'advance-price-validation' and args.environment == 'cerro'
                  and proof['versions'] == {'step_producer_advances': '18.0.1.2.8'}):
                # T379 is urgent: certify in Development, deliver to Cerro first.
                assert args.development_proof, 'T379 requires Development clone certification'
                certified = json.loads((args.development_proof / 'qa_passed.json').read_text())
                assert certified['commit'] == proof['commit'] and certified['release_sha256'] == release_sha
                assert certified['database'].startswith('MANAGEMENT_QA_DEVELOPMENT_')
                print('T379_CERRO_FIRST_CERTIFIED', flush=True)
            elif args.t267_cerro_first:
                assert proof['versions'] == {'step_packing_ticket_revision': '18.0.1.2.14'}
                development_run = 't267_' + proof['commit'][:8]
                assert args.run_id in (development_run, development_run + '_r2')
                expected = stage.parent / ('management_development_' + development_run)
                assert args.development_proof.resolve() == expected.resolve()
                certified = json.loads((expected / 'qa_passed.json').read_text())
                assert certified['commit'] == proof['commit'] and certified['release_sha256'] == release_sha
                assert certified['database'] == 'MANAGEMENT_QA_DEVELOPMENT_' + development_run
                assert passed['environment'] == 'cerro' and passed['business_preserved']
                print('T267_CERRO_FIRST_CERTIFIED', flush=True)
            elif args.kind == 'sag-traceability':
                # Every byte already reviewed in the two original Development
                # releases; the combined package also passed Development tests.
                verify_authorization(args.approval_dir,args.development_proof,proof,release_sha)
            elif args.kind == 'contract-communes':
                assert args.development_proof, 'T402 requires the Development certificate'
                certified = json.loads((args.development_proof / 'qa_passed.json').read_text())
                assert certified['commit'] == proof['commit'] and certified['release_sha256'] == release_sha
                assert certified['database'].startswith('MANAGEMENT_QA_DEVELOPMENT_')
                development_baseline = json.loads((args.development_proof / 'baseline.json').read_text())
                assert development_baseline['commune_dependencies'] == baseline['commune_dependencies']
                assert development_baseline['commune_audit_helper'] == baseline['commune_audit_helper']
                qa_root = Path('/opt/steps-managed/releases/development') / proof['commit']
                assert json.loads((qa_root / 'release.json').read_text()) == proof
            else:
                qa_root = Path('/opt/steps-managed/releases/development') / proof['commit']
                assert (qa_root / 'release.json').exists(), 'First deliver this package to Desarrollo for review'
                assert json.loads((qa_root / 'release.json').read_text()) == proof
        assert json.loads((stage / 'baseline.json').read_text()) == baseline, 'Concurrent source/config change; repeat QA from current baseline'
        with (nullcontext(settings_lease) if settings_lease else open('/run/lock/steps-environments.lock', 'a')) as lock:
            if settings_lease is None:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for command in Path('/proc').glob('[0-9]*/cmdline'):
                try:
                    argv = command.read_bytes().decode(errors='replace').split('\x00')
                except OSError:
                    continue
                for index, arg in enumerate(argv):
                    if Path(arg).name in ('odoo-bin','run_sag_cerro_upgrade.py','run_canonical_fruit_upgrade.py'):
                        assert not any(option in ('-u', '-i', '--update', '--init') or option.startswith(('--update=', '--init=')) for option in argv[index + 1:]), 'Concurrent upgrade PID ' + command.parent.name
            if args.resume_packing_split:
                assert args.kind == 'packing-tag-split' and args.environment == 'cerro'
                assert opts['addons_path'].split(',')[0] == str(release_root)
                assert installed == {'step_packing_operations': proof['versions']['step_packing_operations']}
                assert install == ['step_packing_tag_split']
                assert json.loads((release_root / 'release.json').read_text()) == proof
                for name, expected in proof['files'].items():
                    assert digest(release_root / name) == expected, name
            else:
                assert not release_root.exists(), 'Release already exists'
                release_root.mkdir(parents=True)
                extract(args.release, release_root)
                for path in [release_root, *release_root.rglob('*')]:
                    os.chown(path, identity.pw_uid, identity.pw_gid)
            backup = args.backup_root / ('management_' + args.environment + '_' + stamp)
            backup.mkdir(mode=0o700)
            shutil.copy2(conf, backup / 'odoo.conf')
            run('systemctl', 'stop', service)
            try:
                with (backup / 'database.dump').open('wb') as stream:
                    run('sudo', '-u', 'postgres', 'pg_dump', '-Fc', database, stdout=stream)
                if SHIPPING_ANALYTIC_BASELINE is not None:
                    assert shipping_analytic_baseline(database) == SHIPPING_ANALYTIC_BASELINE, (
                        'Concurrent change to eligible export notes, shipments or analytic accounts')
                if args.attendance_refresh or SHIPPING_ANALYTIC_BASELINE is not None or args.kind in ('weekly-planning', 'previred-fix', 'machinery-category-cost', 'job-company-cost', 'mining-project-budget', 'mining-machinery', 'mining-personnel', 'mining-ppe-catalog', 'stock-count-policy', 'advance-price-validation'):
                    with (backup / 'database.dump').open('rb') as stream:
                        run('pg_restore', '--file=/dev/null', stdin=stream)
                if args.kind == 'reception-excel' and installed.get('step_packing_ticket_revision') == '18.0.1.2.13':
                    if proof['versions'].get('step_packing_ticket_revision') == '18.0.1.2.14':
                        assert query(database, """SELECT count(*) FROM stock_quant_package
                            WHERE step_packing_result='waste' AND step_external_pallet_gross_kg>0""") == '0', (
                            'An imported waste tag already exists. Preserve it and review its inventory before upgrading.')
                if TICKET_REVISION in ('contract-communes', 'mining-machinery', 'sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
                    store = Path(opts['data_dir']) / 'filestore' / database
                    if store.exists():
                        run('rsync', '-a', str(store) + '/', str(backup / 'filestore') + '/')
                before = snapshot(database)
                if args.kind == 'contract-communes':
                    from preserve_contract_commune_partner_audit import capture as capture_partner_audit
                    partner_audit = capture_partner_audit(query, database, backup / 'partner-audit.json')
                (backup / 'business_before.json').write_text(json.dumps(before, indent=2))
                if args.kind == 'reception-revision':
                    packing_schema('prepare',database,release_root,stage)
                if args.kind == 'mining-ppe-catalog':
                    run_ppe_catalog_migration(release_root, database)
                if args.kind == 'product-bpa':
                    run('sudo','-u','postgres','/usr/bin/python3.10',str(BPA_SOURCE/'migrate_schema.py'),'prepare',database)
                if args.kind == 'agriculture-records':
                    agriculture_migrate('prepare', database, release_root / 'step_agriculture_records')
                if args.resume_packing_split:
                    assert query(database, "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()").strip() == '0', 'Concurrent Cerro database sessions'
                new_paths = opts['addons_path'] if args.resume_packing_split else str(release_root) + ',' + opts['addons_path']
                changed, count = re.subn(r'(?m)^\s*addons_path\s*=.*$', 'addons_path = ' + new_paths, conf.read_text())
                assert count == 1
                conf.write_text(changed)
                log = stage / ('deploy-' + stamp + '.log')
                init_options = ['-i', ','.join(install)] if install else []
                update_options = ['-u', ','.join(update)] if update else []
                result = subprocess.run(base + options + ['-d', database] + init_options + update_options + ['--stop-after-init', '--logfile=' + str(log)])
                text = log.read_text(errors='replace')
                assert result.returncode == 0 and 'Modules loaded.' in text and not errors(text, allowed_missing), str(log)
                if args.environment == 'qa-cerro':
                    from provision_cerro_qa import restore_cron_neutralization
                    restore_cron_neutralization(database, backup, backup_root=args.backup_root)
                if args.kind == 'reception-revision':
                    packing_schema('finalize',database,release_root,stage)
                if args.kind == 'product-bpa':
                    run('sudo','-u','postgres','/usr/bin/python3.10',str(BPA_SOURCE/'migrate_schema.py'),'finalize',database)
                if args.kind == 'agriculture-records':
                    agriculture_migrate('finalize', database, release_root / 'step_agriculture_records')
                if args.kind == 'packing-stock':
                    from packing_stock_setup import configure
                    configure(base, options, database, release_root, opts, stage, query, PACKING_CONFIG_LIMITS, PACKING_INACTIVE_TYPES)
                if args.kind == 'packing-controls':
                    from packing_controls_setup import configure
                    configure(base,options,database,release_root,opts,stage)
                if args.kind == 'packaging-master':
                    from packing_material_hierarchy_setup import configure
                    configure(base, options, database, release_root, opts, stage, MATERIAL_HIERARCHY_PLAN)
                if args.kind == 'contract-communes':
                    from preserve_contract_commune_partner_audit import restore as restore_partner_audit
                    restore_partner_audit(query, database, partner_audit)
                assert snapshot(database) == before, 'Business migration check failed'
                if args.with_inventory_order_costs:
                    from configure_inventory_order_costs import configure
                    configure(base, options, database, release_root, opts, stage,
                              new_stock_analytic='stock_analytic' in install)
                if args.reception_lot_plan:
                    repair_receipt_lots(base, options, database, release_root, opts, stage, args.reception_lot_plan)
                if args.reception_product_plan:
                    run_receipt_product_case(base, options, database, release_root, opts, stage, args.reception_product_plan, 'apply')
                if args.packing_output_lot_plan:
                    repair_receipt_lots(base, options, database, release_root, opts, stage, args.packing_output_lot_plan, output=True)
                if TICKET_REVISION == 'sale-format':
                    # Explicit per-company configuration; never copy banking values.
                    selection = "env.ref('base.main_company')" if args.environment == 'development' else "env['res.company'].search([('vat','=','76943293-0')])"
                    script = "company=" + selection + "\nassert len(company)==1\ncompany.step_export_sale_format=True\nenv.cr.commit()\nprint('SALE_FORMAT_COMPANY_CONFIGURED_OK')\n"
                    result = run(*(base[:4] + [base[4], 'shell'] + options + ['-d', database, '--log-level=error']), input=script, text=True, capture_output=True)
                    assert 'SALE_FORMAT_COMPANY_CONFIGURED_OK' in result.stdout
                # T52 explicitly asks that current Cerro catalog entries be shared.
                if args.environment == 'cerro' and args.kind == 'management':
                    script = "from odoo import Command\nmodels=('step.temporada','step.especie','step.grupo.variedad','step.variedad')\nfor name in models:\n    records=env[name].search([])\n    records.with_context(_install_scope=__import__('odoo.addons.step_agriculture_catalogs.models.catalogs',fromlist=['_INSTALL_SCOPE'])._INSTALL_SCOPE).write({'company_ids':[Command.clear()]})\nfor name in models:\n    env[name].search([])._check_catalog_scope()\nenv.cr.commit()\nprint('CERRO_CATALOGS_SHARED_OK')\n"
                    result = run(*(base[:4] + [base[4], 'shell'] + options + ['-d', database, '--log-level=error']), input=script, text=True, capture_output=True)
                    assert 'CERRO_CATALOGS_SHARED_OK' in result.stdout
                if args.kind == 'email-login' and args.normalize_user_id:
                    normalize_approved_account(base, options, database, args, True)
                if PROFORMA_POLICY_PLAN:
                    apply_proforma_policy(base, options, database, release_root, opts, stage)
                if PREVIRED_RULE_PLAN:
                    configure_retroactive(base, options, database, release_root, opts, stage)
                if PAYROLL_CASE:
                    configure_payroll_company(base, options, database, release_root, opts, stage)
                (backup / 'deployment.json').write_text(json.dumps({'commit': proof['commit'], 'sha256': release_sha, 'overlay': str(release_root), 'log': str(log)}))
            except Exception:
                # Keep the upgraded DB and recovery dump; never silently discard business data.
                print('MANAGEMENT_DEPLOY_FAILED backup=' + str(backup), flush=True)
                raise
            finally:
                run('systemctl', 'start', service)
            print('MANAGEMENT_DEPLOY_OK backup=' + str(backup), flush=True)
    verify(base, options, database, release_root, opts, proof, stage, {*installed, *install},
           apply_bcch_rates=args.kind == 'bcch-rates' and args.action == 'deploy')
    if args.reception_product_plan:
        run_receipt_product_case(base, options, database, release_root, opts, stage, args.reception_product_plan, 'verify')
    run('systemctl', 'is-active', '--quiet', service)
    with urllib.request.urlopen(target['url'] + '/web/login?db=' + database, timeout=30) as response:
        assert response.status == 200 and b'password' in response.read()
    print('MANAGEMENT_VERIFY_OK ' + json.dumps({'environment': args.environment, 'commit': proof['commit'], 'url': target['url']}), flush=True)


def apply_proforma_policy(base, options, database, source, opts, stage):
    assert database == 'CERRO_EL_PLOMO'
    script = 'import sys,json\nsys.path.insert(0,' + repr(str(HERE)) + ')\n'
    script += 'from proforma_policy_case import refresh\nPLAN=' + repr(PROFORMA_POLICY_PLAN) + '\n'
    script += "print('PROFORMA_POLICY_APPLIED ' + json.dumps(refresh(env, PLAN, apply=True)))\n"
    result = run(*(base + ['shell'] + options + ['-d', database,
        '--db-filter=^' + database + '$', '--addons-path=' + str(source) + ',' + opts['addons_path'],
        '--log-level=error']), input=script, text=True, capture_output=True)
    (stage / ('policy-refresh-' + database + '.log')).write_text(result.stdout + result.stderr)
    assert 'PROFORMA_POLICY_APPLIED ' in result.stdout


def configure_payroll_company(base, options, database, source, opts, stage):
    assert database == 'LAB_TAREAS' or database.startswith('MANAGEMENT_QA_DEVELOPMENT_')
    script = 'CASE=' + repr(PAYROLL_CASE) + '\nKEY=' + repr(PAYROLL_COMPANY_KEY) + '\n' + """
company = env['res.company'].browse(CASE['company_id']).exists()
batch = env['hr.payslip.run'].browse(CASE['batch_id']).exists()
assert company and batch.company_id == company and batch.slip_ids
settings = env['ir.config_parameter']
assert settings.get_param(KEY) in (False, str(company.id))
settings.set_param(KEY, str(company.id))
env.cr.commit()
print('PAYROLL_COMPANY_CONFIGURED_OK')
"""
    data_options = ['--data-dir=' + str(stage / 'data')] if database.startswith('MANAGEMENT_QA_') else []
    result = subprocess.run(base + ['shell'] + options + data_options + ['-d', database,
        '--db-filter=^' + database + '$', '--addons-path=' + str(source) + ',' + opts['addons_path'],
        '--log-level=error'], input=script, text=True, capture_output=True)
    (stage / ('payroll-layout-' + database + '.log')).write_text(result.stdout + result.stderr)
    assert result.returncode == 0 and 'PAYROLL_COMPANY_CONFIGURED_OK' in result.stdout, result.stderr[-2200:]


def configure_retroactive(base, options, database, source, opts, stage):
    header = 'PLAN=' + repr(PREVIRED_RULE_PLAN) + '\n'
    script = (HERE / 'configure_previred_retroactive.py').read_text()
    script += "\nprint('PREVIRED_RULE_CLASSIFIED ' + str(configure(env, PLAN, apply=True)))\nenv.cr.commit()\n"
    result = run(*(base + ['shell'] + options + ['-d', database,
        '--db-filter=^' + database + '$', '--addons-path=' + str(source) + ',' + opts['addons_path'],
        '--log-level=error']), input=header + script, text=True, capture_output=True)
    (stage / ('retroactive-rule-' + database + '.log')).write_text(result.stdout + result.stderr)
    assert 'PREVIRED_RULE_CLASSIFIED ' in result.stdout


def verify(base, options, database, source, opts, proof, stage, installed, *, apply_bcch_rates=False):
    export = MODULES == ('step_export',)
    homepage = MODULES == ('step_demo_homepage',)
    probe = (HERE / ('verify_payroll_attendance_refresh.py' if MODULES == ('step_payroll_attendance_refresh',) else 'verify_mining_machinery.py' if TICKET_REVISION == 'mining-machinery' else 'verify_mining_personnel.py' if TICKET_REVISION == 'mining-personnel' else 'verify_mining_ppe_catalog.py' if TICKET_REVISION == 'mining-ppe-catalog' else 'verify_stock_count_policy.py' if TICKET_REVISION == 'stock-count-policy' else 'verify_mining_project_budget.py' if TICKET_REVISION == 'mining-project-budget' else 'verify_payroll_personal_time.py' if TICKET_REVISION == 'payroll-personal-time' else 'verify_payroll_movement_hours.py' if TICKET_REVISION == 'payroll-movement-hours' else 'verify_payroll_contract_cause.py' if TICKET_REVISION == 'payroll-contract-cause' else 'verify_previred_indicators.py' if TICKET_REVISION == 'previred-indicators' else 'verify_packing_fruit_masters.py' if TICKET_REVISION == 'packing-fruit-masters' else 'verify_harvest_container_control.py' if TICKET_REVISION == 'harvest-container-control' else 'verify_monthly_accounting_books.py' if TICKET_REVISION == 'monthly-accounting-books' else 'verify_payroll_simpledigital_base.py' if TICKET_REVISION == 'payroll-simpledigital-base' else 'verify_payroll_steps_layout.py' if TICKET_REVISION == 'payroll-steps-layout' else 'verify_activities_company.py' if TICKET_REVISION == 'activities-company' else 'verify_activities_dashboard.py' if TICKET_REVISION == 'activities-dashboard' else 'verify_activities_accounting_list.py' if TICKET_REVISION == 'activities-accounting-list' else 'verify_bcch_rates.py' if TICKET_REVISION == 'bcch-rates' else 'verify_advance_price_validation.py' if TICKET_REVISION == 'advance-price-validation' else 'verify_producer_advances.py' if TICKET_REVISION == 'producer-advances' else 'verify_proforma_policy.py' if TICKET_REVISION == 'packing-proforma-policy' else 'verify_previred_revision.py' if TICKET_REVISION == 'previred-revision' else 'verify_previred_movement_dates.py' if TICKET_REVISION == 'previred-movement-dates' else 'verify_previred_contributions.py' if TICKET_REVISION == 'previred-simpledigital' else 'verify_fruit_proforma.py' if TICKET_REVISION == 'packing-fruit-proforma' else 'verify_holding_contract.py' if TICKET_REVISION == 'packing-holding-contract' else 'verify_journal_branches.py' if TICKET_REVISION == 'journal-branches' else 'verify_packing_material_rules.py' if TICKET_REVISION == 'packing-material-rules' else 'verify_packing_output_lots.py' if TICKET_REVISION == 'packing-output-lots' else 'verify_reception_lots.py' if TICKET_REVISION == 'reception-lots' else 'verify_reception_excel.py' if TICKET_REVISION == 'reception-excel' else 'verify_packing_tag_folio.py' if TICKET_REVISION == 'packing-tag-folio' else 'verify_packing_material_consumption.py' if TICKET_REVISION == 'packing-material-consumption' else 'verify_packing_producer_documents.py' if TICKET_REVISION in ('packing-producer-documents', 'packing-document-corrections') else 'verify_packing_process_report.py' if TICKET_REVISION == 'packing-process-report' else 'verify_packing_tag_split.py' if TICKET_REVISION == 'packing-tag-split' else 'verify_reception_variety.py' if TICKET_REVISION in ('reception-variety', 'reception-packaging-match') else 'verify_agriculture_holding.py' if TICKET_REVISION == 'agriculture-holding' else 'verify_reception_report.py' if TICKET_REVISION == 'reception-report' else 'verify_bpa_inventory.py' if TICKET_REVISION == 'bpa-inventory' else 'verify_bpa_masters.py' if TICKET_REVISION == 'bpa-masters' else 'verify_export_branches.py' if TICKET_REVISION == 'export-branches' else 'verify_holding_purchase.py' if TICKET_REVISION == 'holding-purchase' else 'verify_packing_dashboard.py' if TICKET_REVISION == 'packing-dashboard' else 'verify_packing_company.py' if TICKET_REVISION == 'packing-company' else 'verify_agriculture_multicompany.py' if TICKET_REVISION == 'agriculture-multicompany' else 'verify_payroll_attendance.py' if TICKET_REVISION == 'payroll-attendance' else 'verify_payroll_days.py' if TICKET_REVISION == 'payroll-days' else 'verify_payroll_review.py' if TICKET_REVISION in ('payroll-review', 'payroll-parameters') else 'verify_payroll_rounding.py' if TICKET_REVISION == 'payroll-rounding' else 'verify_sag_traceability.py' if TICKET_REVISION == 'sag-traceability' else 'verify_traceability.py' if TICKET_REVISION == 'traceability' else 'verify_sag_lot.py' if TICKET_REVISION == 'sag-lot' else 'verify_sag_prototype.py' if TICKET_REVISION == 'sag-prototype' else 'verify_email_login.py' if TICKET_REVISION == 'email-login' else 'verify_dispatch_improvements.py' if TICKET_REVISION == 'dispatch-improvements' else 'verify_product_bpa.py' if TICKET_REVISION == 'product-bpa' else 'verify_manual_contact.py' if TICKET_REVISION == 'manual-contact' else 'verify_company_form.py' if TICKET_REVISION == 'company-form' else 'verify_species_tariff.py' if TICKET_REVISION == 'species-tariff' else 'verify_packaging_master.py' if TICKET_REVISION == 'packaging-master' else 'verify_invoice_payments.py' if TICKET_REVISION == 'invoice-payments' else 'verify_packing_controls.py' if TICKET_REVISION == 'packing-controls' else 'verify_packing_stock_flow.py' if TICKET_REVISION == 'packing-stock' else 'verify_reception_revision.py' if TICKET_REVISION == 'reception-revision' else 'verify_packing_tare.py' if TICKET_REVISION == 'packing-tare' else 'verify_packing_ot_layout.py' if TICKET_REVISION == 'packing-ot-layout' else 'verify_export_catalog_currency.py' if TICKET_REVISION == 'export-catalog-currency' else 'verify_supply_comparison.py' if TICKET_REVISION == 'supply-comparison' else 'verify_estimate_cancel_folios.py' if TICKET_REVISION == 'estimate-cancel-folios' else 'verify_treasury_seasons.py' if TICKET_REVISION == 'treasury-seasons' else 'verify_agriculture_records.py' if TICKET_REVISION == 'agriculture-records' else 'verify_harvest_operations.py' if TICKET_REVISION in ('harvest-operations', 'harvest-app') else 'verify_harvest_planning.py' if TICKET_REVISION == 'harvest-planning' else 'verify_agro_analytics.py' if TICKET_REVISION == 'agro-analytics' else 'verify_export_dashboard.py' if TICKET_REVISION == 'export-dashboard' else 'verify_dispatch_design.py' if TICKET_REVISION == 'dispatch-design' else 'verify_export_control.py' if TICKET_REVISION == 'export-control' else 'verify_balance_analytic.py' if TICKET_REVISION == 'balance-analytic' else 'verify_producer_change.py' if TICKET_REVISION == 'producer-change' else 'verify_purchase_mode.py' if TICKET_REVISION == 'purchase-mode' else 'verify_document_design.py' if TICKET_REVISION == 'document-design' else 'verify_shipping_design.py' if TICKET_REVISION == 'shipping-design' else 'verify_job_company_cost.py' if TICKET_REVISION == 'job-company-cost' else 'verify_machinery_category_cost.py' if TICKET_REVISION == 'machinery-category-cost' else 'verify_machinery_dashboard.py' if TICKET_REVISION == 'machinery-dashboard' else 'verify_budget_design.py' if TICKET_REVISION == 'budget-design' else 'verify_shipment_provision.py' if TICKET_REVISION == 'shipment-provision' else 'verify_daily_estimate.py' if TICKET_REVISION == 'daily-estimate' else 'verify_fruit_categories.py' if TICKET_REVISION == 'fruit-categories' else 'verify_estimate_revision.py' if TICKET_REVISION == 'estimate-revision' else 'verify_fruit_reports.py' if TICKET_REVISION == 'fruit-reports' else 'verify_contract_report.py' if TICKET_REVISION == 'contract-report' else 'verify_estimate_report.py' if TICKET_REVISION == 'estimate-report' else 'verify_client_revision.py' if TICKET_REVISION == 'client-revision' else 'verify_sale_format.py' if TICKET_REVISION == 'sale-format' else 'verify_ticket_revision.py' if TICKET_REVISION else 'verify_packing_revision.py' if MODULES == ('step_packing_operations',) else 'verify_fruit_reception.py' if MODULES == ('step_inventory_packing',) else 'verify_producer_revision.py' if PRODUCERS else 'verify_settings_navigation.py' if SETTINGS else 'verify_home_heading.py' if homepage else 'verify_export_navigation.py' if export else 'verify_management.py')).read_text()
    names = installed if SETTINGS or PRODUCERS or export or homepage or TICKET_REVISION in ('sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability') else {*installed, 'step_agriculture_catalogs'}
    if TICKET_REVISION in ('machinery-category-cost', 'job-company-cost', 'mining-project-budget', 'mining-machinery', 'mining-personnel', 'mining-ppe-catalog', 'stock-count-policy', 'advance-price-validation'):
        names = installed
    if TICKET_REVISION == 'contract-communes':
        probe = (HERE / 'verify_contract_communes.py').read_text(encoding='utf8')
        names = MODULES
    if TICKET_REVISION == 'weekly-planning':
        probe = (HERE / 'verify_weekly_planning.py').read_text(encoding='utf8')
        names = MODULES
    if MODULES == ('step_packing_interplant',):
        probe = (HERE / 'verify_dispatch_recipient.py').read_text()
    if MODULES == ('step_partner_sales_profile',):
        exercise = database.startswith('MANAGEMENT_QA_')
        probe = (f"EXERCISE = {exercise!r}\n" +
                 (HERE / 'verify_partner_sales_profile.py').read_text(encoding='utf8') +
                 "\nprint('MANAGEMENT_REGISTRY_OK PARTNER_SALES_PROFILE')\n")
    header = 'PROBE_TOOLS=' + repr(str(HERE)) + '\nimport sys\nsys.path.insert(0,' + repr(str(HERE)) + ')\nROOT=' + repr(str(source)) + '\nEXPECTED=' + repr({name: proof['versions'][name] for name in names}) + '\n'
    native_flow = TICKET_REVISION in ('treasury-seasons', 'agriculture-records')
    if native_flow:
        tickets = [103] if TICKET_REVISION == 'agriculture-records' else [104, 105]
        probe += '\nTICKETS=' + repr(tickets) + '\n' + (HERE / 'verify_ticket_native_flow.py').read_text()
    if TICKET_REVISION in ('sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'):
        header += 'OUTPUT=' + repr(str(stage)) + '\n'
    header += 'RETROACTIVE_RULE_PLAN=' + repr(PREVIRED_RULE_PLAN) + '\n'
    header += 'CASES=' + repr(PREVIRED_CASES) + '\n'
    header += 'PROFORMA_POLICY_PLAN=' + repr(PROFORMA_POLICY_PLAN) + '\n'
    header += 'SHARED_PRODUCER_RECEPTION=' + repr(SHARED_PRODUCER_RECEPTION) + '\n'
    if PAYROLL_CASE:
        header += 'PAYROLL_CASE=' + repr(PAYROLL_CASE) + '\n'
        header += 'PAYROLL_COMPANY_KEY=' + repr(PAYROLL_COMPANY_KEY) + '\n'
        header += 'OUTPUT=' + repr(str(stage)) + '\n'
    header += 'MONTHLY_FRUIT_PLAN=' + repr(MONTHLY_FRUIT_PLAN) + '\n'
    header += 'APPLY_BCCH_RATES=' + repr(apply_bcch_rates) + '\n'
    header += 'SHIPPING_ANALYTIC_BASELINE=' + repr(SHIPPING_ANALYTIC_BASELINE) + '\n'
    data_options = ['--data-dir=' + str(stage/'data')] if TICKET_REVISION in ('payroll-attendance', 'payroll-days', 'payroll-review', 'payroll-parameters', 'sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'weekly-planning', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'payroll-steps-layout', 'payroll-simpledigital-base', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability') and database.startswith('MANAGEMENT_QA_') else []
    from contextlib import nullcontext
    report_server = nullcontext()
    if TICKET_REVISION in ('payroll-steps-layout', 'packing-fruit-proforma', 'producer-advances', 'packing-proforma-policy', 'packing-holding-contract', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report','dispatch-improvements') and database.startswith('MANAGEMENT_QA_'):
        from private_report_http import report_assets_http
        report_server = report_assets_http(base, options, database, source, opts, stage, query)
    if TICKET_REVISION in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'contract-communes') and database.startswith('MANAGEMENT_QA_'):
        data_options = ['--data-dir=' + str(stage / 'data')]
    if TICKET_REVISION in ('mining-machinery', 'mining-personnel', 'mining-ppe-catalog') and database.startswith('MANAGEMENT_QA_'):
        data_options = ['--data-dir=' + str(stage / 'data')]
    with report_server:
        result = subprocess.run(base + ['shell'] + options + data_options + ['-d', database, '--db-filter=^' + database + '$', '--addons-path=' + str(source) + ',' + opts['addons_path'], '--log-level=error'], input=header + probe, text=True, capture_output=True)
    (stage / ('verify-' + database + '.log')).write_text(result.stdout + result.stderr)
    assert result.returncode==0 and 'MANAGEMENT_REGISTRY_OK' in result.stdout, result.stderr[-2500:]
    if native_flow:
        assert 'TICKET_NATIVE_FLOW_OK' in result.stdout
    if TICKET_REVISION == 'sag-traceability':
        assert 'MANAGEMENT_CANONICAL_FRUIT_FKS_OK' in result.stdout
    print('\n'.join(line for line in result.stdout.splitlines() if line.startswith(('MANAGEMENT_REGISTRY_OK','MANAGEMENT_CANONICAL_FRUIT_FKS_OK','TICKET_NATIVE_FLOW_OK','ACTUAL_COSTS_BOOKED_USD_AUDIT'))), flush=True)
    if homepage:
        from verify_home_heading_http import verify_http
        verify_http(base, options, database, source, opts, stage)


if __name__ == '__main__':
    main()

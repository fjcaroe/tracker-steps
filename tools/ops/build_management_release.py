"""Build an immutable management release directly from committed Git blobs."""
import argparse
import ast
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import xml.etree.ElementTree as ET

MODULES = ('step_management_costs', 'step_management_costs_agriculture',
           'step_management_costs_machinery', 'step_management_costs_tracker',
           'step_agriculture_catalogs', 'step_management_costs_producers')
SUFFIXES = {'.py', '.xml', '.csv', '.js', '.scss', '.css', '.svg', '.png', '.jpg', '.webp', '.avif', '.md', '.rst', '.po', '.pot'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--commit', default='HEAD')
    parser.add_argument('--kind', choices=('management', 'contract-communes', 'weekly-planning', 'payroll', 'freight', 'export', 'homepage', 'settings', 'producers', 'fruit-reception', 'packing', 'cerro-stack', 'payroll-attendance', 'payroll-days', 'payroll-review', 'payroll-parameters', 'payroll-rounding', 'payroll-fixes', 'payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'previred-fix', 'previred-simpledigital', 'previred-movement-dates', 'previred-revision', 'tarja', 'sale-format', 'client-revision', 'estimate-report', 'contract-report', 'fruit-reports', 'estimate-revision', 'fruit-categories', 'daily-estimate', 'shipment-provision', 'budget-design', 'shipping-design', 'machinery-dashboard', 'machinery-category-cost', 'job-company-cost', 'mining-project-budget', 'mining-budget-rate-provider', 'mining-machinery', 'mining-personnel', 'mining-ppe-catalog', 'stock-count-policy', 'job-cost-community-parameters', 'document-design', 'purchase-mode', 'producer-change', 'balance-analytic', 'export-control', 'email-login', 'dispatch-improvements', 'export-dashboard', 'agro-analytics', 'harvest-planning', 'harvest-operations', 'harvest-app', 'agriculture-records', 'treasury-seasons', 'estimate-cancel-folios', 'supply-comparison', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'payroll-steps-layout', 'payroll-simpledigital-base', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision', 'packing-tare', 'export-catalog-currency', 'packing-ot-layout', 'dispatch-design', 'sag-prototype', 'sag-lot', 'traceability', 'sag-traceability'), default='management')
    parser.add_argument('--environment', choices=('development', 'demo-sys', 'sys', 'steps', 'cerro', 'qa-cerro'))
    parser.add_argument('--with-mixed-pallet-settlement', action='store_true',
                        help='Include Exportaciones in the mixed-pallet reception-excel release')
    parser.add_argument('--with-master-access', action='store_true', help='Include the installed Steps application profiles')
    parser.add_argument('--with-mixed-raw-material', action='store_true',
                        help='Include Packing Operations in the mixed raw material Excel release')
    parser.add_argument('--with-receipt-dispatch', action='store_true', help='Include the receipt correction and dispatch catalog modules')
    parser.add_argument('--with-fruit-report-date', action='store_true', help='Include the fruit reception pivot date update')
    parser.add_argument('--with-interplant', action='store_true', help='Include native interplant dispatch and pending receipt')
    parser.add_argument('--interplant-recipient-only', action='store_true',
                        help='Build only the existing interplant add-on for the dispatch recipient correction')
    parser.add_argument('--with-activity-costs', action='store_true', help='Include Activities in the harvest cost release')
    parser.add_argument('--with-machinery-order-costs', action='store_true', help='Include the T278 native OT destinations')
    parser.add_argument('--with-inventory-order-costs', action='store_true', help='Include T279 valued consumption by OT')
    parser.add_argument('--with-monthly-product-exclusions', action='store_true',
                        help='Include the contract valuation change for T311 monthly exclusions')
    parser.add_argument('--partner-sales-profile', action='store_true',
                        help='Build the T342 contact profile package')
    parser.add_argument('--with-packed-receipt-correction', action='store_true')
    parser.add_argument('--external-purchase-dte', action='store_true')
    parser.add_argument('--attendance-refresh', action='store_true')
    args = parser.parse_args()
    if args.with_packed_receipt_correction and (args.kind != 'producer-change' or
            args.environment not in ('development', 'cerro')):
        parser.error('--with-packed-receipt-correction requires producer-change in Desarrollo or Cerro')
    if args.external_purchase_dte and (args.kind != 'company-form' or args.environment not in ('development', 'cerro')):
        parser.error('--external-purchase-dte requires company-form in Desarrollo or Cerro')
    if args.partner_sales_profile and args.kind != 'manual-contact':
        parser.error('--partner-sales-profile requires --kind manual-contact')
    if args.with_inventory_order_costs and (args.kind != 'harvest-operations' or
            args.environment not in ('development', 'cerro', 'qa-cerro')):
        parser.error('--with-inventory-order-costs requires harvest-operations in Desarrollo, Cerro or QA-Cerro')
    if args.with_machinery_order_costs and (args.kind != 'harvest-operations' or
            args.environment not in ('development', 'cerro', 'qa-cerro')):
        parser.error('--with-machinery-order-costs requires harvest-operations in Desarrollo, Cerro or QA-Cerro')
    if args.with_activity_costs and args.kind != 'harvest-operations':
        parser.error('--with-activity-costs requires --kind harvest-operations')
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
    if args.with_mixed_pallet_settlement and args.kind != 'reception-excel':
        parser.error('--with-mixed-pallet-settlement requires --kind reception-excel')
    if args.with_mixed_raw_material and args.kind != 'reception-excel':
        parser.error('--with-mixed-raw-material requires --kind reception-excel')
    if args.with_receipt_dispatch and args.kind != 'reception-excel':
        parser.error('--with-receipt-dispatch requires --kind reception-excel')
    if args.kind == 'invoice-payments':
        assert args.environment in ('development', 'cerro', 'qa-cerro'), 'T123 is authorized only for Development, Cerro and customer QA'
    assert args.environment != 'qa-cerro' or args.kind in ('payroll-personal-time', 'payroll-movement-hours', 'payroll-contract-cause', 'previred-indicators', 'payroll-attendance', 'payroll-days', 'packing-fruit-proforma', 'producer-advances', 'advance-price-validation', 'bcch-rates', 'packing-proforma-policy', 'packing-holding-contract', 'journal-branches', 'packing-material-rules', 'packing-output-lots', 'producer-change', 'reception-lots', 'reception-excel', 'monthly-accounting-books', 'harvest-container-control', 'packing-tag-folio', 'packing-material-consumption', 'packing-document-corrections', 'packing-producer-documents', 'packing-process-report', 'packing-tag-split', 'packing-fruit-masters', 'reception-packaging-match', 'reception-variety', 'agriculture-holding', 'reception-report', 'bpa-masters', 'bpa-inventory', 'harvest-operations', 'harvest-app', 'budget-design', 'export-branches', 'activities-company', 'activities-dashboard', 'activities-accounting-list', 'holding-purchase', 'packing-company', 'packing-dashboard', 'agriculture-multicompany', 'product-bpa', 'manual-contact', 'company-form', 'species-tariff', 'packaging-master', 'invoice-payments', 'packing-controls', 'packing-stock', 'reception-revision','packing-tare', 'document-design', 'shipping-design'), 'Only explicit T117/T118/T119/T120/T121/T114/T122 packages are authorized for customer QA'
    root = Path(__file__).resolve().parents[2]
    assert not args.output.resolve().is_relative_to(root)
    commit = subprocess.check_output(['git', 'rev-parse', args.commit + '^{commit}'], cwd=root, text=True).strip()
    commit_time = int(subprocess.check_output(['git','show','-s','--format=%ct',commit],cwd=root,text=True).strip())
    modules = MODULES if args.kind == 'management' else ('step_environment_policy', 'step_payroll_engine_transition', 'step_hr_contract_days', 'step_hr_previred', 'step_hr_previred_simpledigital', 'step_hr_contract_lifecycle', 'step_hr_contract_lifecycle_simpledigital', 'step_hr_remuneration_book', 'step_inventory_packing', 'step_packing_operations', 'step_producer_fruit_flow')
    if args.kind == 'export':
        modules = ('step_export',)
    if args.kind == 'sale-format':
        modules = ('step_sale_export_report',)
    if args.kind == 'client-revision':
        modules = ('step_sale_export_report', 'step_export_client_revision')
    if args.kind in ('estimate-report', 'contract-report'):
        modules = ('step_producer_estimate_report',) if args.kind == 'estimate-report' else ('step_producer_contract_report',)
    if args.kind == 'sag-traceability':
        assert args.environment == 'development', 'Build approved content for Development validation first'
        modules = ('step_inventory_packing','step_packing_operations','step_packing_dispatch','step_packing_sag','step_export_traceability')
    if args.kind == 'traceability':
        assert args.environment == 'development', 'T94 QA en Desarrollo'
        modules = ('step_export_traceability',)
    if args.kind == 'sag-lot':
        assert args.environment == 'development', 'T93 solo Desarrollo para QA'
        modules = ('step_packing_operations', 'step_packing_dispatch', 'step_packing_sag')
    if args.kind == 'sag-prototype':
        assert args.environment == 'development', 'T92 solo autoriza Desarrollo'
        modules = ('step_packing_sag',)
    if args.kind == 'email-login':
        modules = ('step_auth_email_casefold',)
    if args.kind == 'bcch-rates':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_account_bcch_rates',)
    if args.kind == 'advance-price-validation':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_producer_advances',)
    if args.kind == 'producer-advances':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_fruit_proforma', 'step_producer_advances')
        if args.with_monthly_product_exclusions:
            modules = ('step_packing_operations', *modules)
    if args.kind == 'packing-proforma-policy':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_fruit_proforma',)
    if args.kind == 'packing-fruit-proforma':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_fruit_proforma',)
    if args.kind == 'packing-holding-contract':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_operations', 'step_packing_holding_contract')
    if args.kind == 'journal-branches':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_account_journal_branches',)
    if args.kind == 'packing-material-rules':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_operations', 'step_packing_stock_flow', 'step_packing_analytics')
    if args.kind == 'packing-output-lots':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_operations',)
    if args.kind == 'reception-excel':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_ticket_revision',)
        if args.interplant_recipient_only:
            modules = ('step_packing_interplant',)
        if args.with_fruit_report_date:
            modules = ('step_producer_fruit_reports', *modules)
        if args.with_interplant:
            modules += ('step_packing_interplant',)
        if args.with_master_access:
            modules += ('step_application_profiles',)
        if args.with_receipt_dispatch:
            modules += ('step_packing_reception_revision',)
        if args.with_mixed_pallet_settlement:
            modules += ('step_export',)
        if args.with_mixed_raw_material:
            modules += ('step_packing_operations',)
    if args.kind == 'reception-lots':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_reception_revision',)
    if args.kind == 'packing-tag-folio':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_operations', 'step_packing_tag_folio')
    if args.kind == 'packing-material-consumption':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_operations',)
    if args.kind == 'packing-document-corrections':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_producer_documents',)
    if args.kind == 'packing-producer-documents':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_bom_scope', 'step_packing_producer_documents')
    if args.kind == 'packing-process-report':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_process_report',)
    if args.kind == 'packing-fruit-masters':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_fruit_masters',)
    if args.kind == 'packing-tag-split':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_operations', 'step_packing_tag_split')
    if args.kind == 'reception-packaging-match':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_reception_revision',)
    if args.kind == 'reception-variety':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_inventory_packing', 'step_packing_reception_revision', 'step_producer_fruit_flow', 'step_producer_fruit_reports', 'step_agro_analytics', 'step_packing_reception_report')
    if args.kind == 'agriculture-holding':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_packing_holding', 'step_producer_holding', 'step_export_receiver_profile', 'step_packing_overweight')
    if args.kind == 'reception-report':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_packing_reception_report',)
    if args.kind == 'bpa-masters':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_bpa_master_import',)
    if args.kind == 'export-branches':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_export_branch_consolidation',)
    if args.kind == 'holding-purchase':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_purchase_holding',)
    if args.kind == 'packing-dashboard':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_packing_dashboard',)
    if args.kind == 'packing-company':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_packing_tag_company',)
    if args.kind == 'agriculture-multicompany':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_agriculture_multicompany',)
    if args.kind == 'product-bpa':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_product_bpa', 'step_product_bpa_agriculture')
    if args.kind == 'manual-contact':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_partner_sales_profile',) if args.partner_sales_profile else ('step_partner_manual_entry',)
    if args.kind == 'company-form':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_company_edi_readiness',) if args.external_purchase_dte else (
            'step_company_form_restore', 'step_company_form_restore_payroll', 'step_company_edi_readiness')
    if args.kind == 'species-tariff':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules=('step_species_tariff',)
    if args.kind == 'packaging-master':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules=('step_packing_packaging_master',)
    if args.kind == 'invoice-payments':
        modules=('step_treasury_invoice_payment',)
    if args.kind == 'packing-controls':
        assert args.environment in ('development','cerro','qa-cerro')
        modules=('step_packing_analytics','step_application_profiles')
    if args.kind == 'packing-stock':
        assert args.environment in ('development','cerro','qa-cerro')
        modules = ('step_packing_operations','step_packing_stock_flow')
    if args.kind == 'reception-revision':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_reception_revision', 'step_packing_ticket_revision')
    if args.kind == 'packing-tare':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_packing_tare',)
    if args.kind == 'packing-ot-layout':
        assert args.environment in ('development', 'cerro')
        modules = ('step_packing_ot_layout',)
    if args.kind == 'export-catalog-currency':
        assert args.environment in ('development', 'cerro')
        modules = ('step_export_catalog_currency',)
    if args.kind == 'supply-comparison':
        assert args.environment in ('development', 'cerro')
        modules = ('step_export_supply_comparison',)
    if args.kind == 'estimate-cancel-folios':
        assert args.environment in ('development', 'cerro')
        modules = ('step_producer_estimate_cancel', 'step_export_folio_settings')
    if args.kind == 'treasury-seasons':
        modules = ('step_bank_security', 'step_season_navigation')
    if args.kind == 'agriculture-records':
        assert args.environment in ('development', 'cerro'), 'T103 authorizes Desarrollo and Cerro only (reply 9598)'
        modules = ('step_agriculture_records','step_bpa_irrigation','step_bpa_inventory','step_qa','step_agro_traceability','step_budget_design','step_cosecha','step_cosecha_operations')
    if args.kind == 'harvest-operations':
        modules = ('step_cosecha_operations',)
        if args.with_activity_costs:
            assert args.environment in ('development', 'cerro', 'qa-cerro')
            modules += ('step_activities_company',)
        if args.with_machinery_order_costs:
            modules += ('step_machinery_order_costs',)
        if args.with_inventory_order_costs:
            modules += ('stock_analytic', 'step_order_inventory_costs')
    if args.kind == 'harvest-app':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_cosecha_operations', 'step_harvest_launcher')
    if args.kind == 'harvest-planning':
        modules = ('step_cosecha_planning',)
    if args.kind == 'agro-analytics':
        modules = ('step_agro_analytics',)
    if args.kind == 'export-dashboard':
        modules = ('step_export_dashboard',)
    if args.kind == 'dispatch-improvements':
        modules = ('step_packing_dispatch_improvements',)
    if args.kind == 'dispatch-design':
        modules = ('step_packing_dispatch',)
    if args.kind == 'export-control':
        modules = ('step_export_control',)
    if args.kind == 'balance-analytic':
        modules = ('step_account_balance_analytic',)
    if args.kind == 'producer-change':
        modules = ('step_packing_producer_change',)
        if args.with_packed_receipt_correction:
            modules += ('step_producer_advances',)
    if args.kind == 'purchase-mode':
        modules = ('step_producer_purchase_mode',)
    if args.kind == 'document-design':
        modules = ('step_export_document_revision',)
    if args.kind == 'shipping-design':
        modules = ('step_export_shipping_design',)
    if args.kind == 'bpa-inventory':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_bpa_inventory',)
    if args.kind == 'budget-design':
        modules = ('step_budget_design', 'step_management_estimation_entry')
    if args.kind == 'weekly-planning':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_management_costs', 'step_budget_design', 'step_weekly_production_orders')
    if args.kind == 'shipment-provision':
        modules = ('step_export_shipment_provision',)
    if args.kind == 'daily-estimate':
        modules = ('step_producer_daily_estimate',)
    if args.kind == 'fruit-categories':
        modules = ('step_fruit_category_unification',)
    if args.kind == 'estimate-revision':
        modules = ('step_producer_estimate_revision',)
    if args.kind == 'harvest-container-control':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_dispatch_guide', 'step_packing_interplant', 'step_harvest_container_control')
    if args.kind == 'monthly-accounting-books':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys')
        modules = ('step_account_monthly_books',)
    if args.kind == 'fruit-reports':
        modules = ('step_producer_fruit_reports',)
    if args.kind == 'job-cost-community-parameters':
        assert args.environment == 'development', 'T301 Community companion is restricted to the mining pilot'
        modules = ('step_previred_indicators_community',)
    if args.kind == 'mining-machinery':
        assert args.environment == 'development', 'T310 standard rollout is Development only'
        modules = ('step_mining_machinery',)
    if args.kind == 'mining-personnel':
        assert args.environment == 'development', 'T309 standard rollout is Development only'
        modules = ('step_mining_personnel',)
    if args.kind == 'mining-ppe-catalog':
        assert args.environment == 'development', 'T306 and T307 authorize Development and the isolated mining pilot'
        modules = ('step_mining_ppe_catalog',)
    if args.kind == 'stock-count-policy':
        assert args.environment in ('development', 'cerro'), 'T303 standard rollout destinations only'
        modules = ('step_stock_count_policy',)
    if args.kind in ('mining-project-budget', 'mining-budget-rate-provider'):
        assert args.environment == 'development', 'T302 is limited to Development and the isolated mining pilot'
        modules = ('step_mining_project_budget',) if args.kind == 'mining-project-budget' else ('step_management_costs',)
    if args.kind == 'job-company-cost':
        assert args.environment == 'development', 'T301 certifies the package in Development'
        modules = ('step_hr_job_company_cost',)
    if args.kind == 'machinery-category-cost':
        assert args.environment == 'development', 'T300 authorizes Development and the isolated mining pilot'
        modules = ('step_machinery_category_cost',)
    if args.kind == 'machinery-dashboard':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_machinery_dashboard',)
    if args.kind == 'freight':
        modules = ('step_operations_ui', 'step_dispatch_guide')
    if args.kind == 'homepage':
        modules = ('step_demo_homepage',)
    if args.kind == 'producers':
        modules = ('step_producers', 'step_producer_fruit_flow', 'step_export', 'step_producers_integrations')
    if args.kind == 'settings':
        modules = ('step_account_treasury_batch', 'step_dispatch_guide')
    if args.kind == 'fruit-reception':
        modules = ('step_inventory_packing',)
    if args.kind == 'packing':
        modules = ('step_packing_operations',)
    if args.kind == 'payroll-attendance':
        assert args.environment in ('development','sys','cerro','qa-cerro')
        modules = ('step_payroll_attendance_correction',)
    if args.kind == 'payroll-days':
        assert args.environment in ('development','sys','demo-sys','cerro','qa-cerro')
        modules=('step_hr_contract_days',)
    if args.kind == 'payroll-review':
        assert args.environment in ('development','sys')
        modules = ('step_payroll_engine_transition','step_payroll_batch_period')
    if args.kind == 'payroll-simpledigital-base':
        assert args.environment == 'development'
        modules = ('step_payroll_simpledigital_base',)
    if args.kind == 'payroll-steps-layout':
        assert args.environment == 'development'
        modules = ('step_payroll_steps_report',)
    if args.kind == 'activities-dashboard':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_activities_dashboard_periods',)
    if args.kind == 'activities-accounting-list':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_activities_accounting_company',)
    if args.kind == 'activities-company':
        assert args.environment in ('development', 'cerro', 'qa-cerro')
        modules = ('step_activities_company',)
    if args.kind == 'payroll-parameters':
        assert args.environment == 'development'
        modules = ('step_payroll_engine_transition',)
    if args.kind == 'payroll-rounding':
        assert args.environment in ('development', 'sys', 'cerro')
        modules = ('step_hr_payroll_rounding',)
    if args.kind == 'payroll-fixes':
        modules = ('step_hr_previred', 'step_hr_previred_simpledigital', 'step_hr_contract_lifecycle_simpledigital')
    if args.attendance_refresh:
        assert args.kind == 'payroll-attendance'
        assert args.environment in ('development', 'sys', 'cerro', 'qa-cerro')
        modules = ('step_payroll_attendance_refresh',)
    if args.kind == 'payroll-personal-time':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T252 destinations only'
        modules = ('step_payroll_personal_time',)
    if args.kind == 'payroll-movement-hours':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T254 destinations only'
        modules = ('step_payroll_movement_hours',)
    if args.kind == 'contract-communes':
        assert args.environment in ('development', 'steps'), 'T402 destinations only'
        modules = ('step_hr_contract_lifecycle',)
    if args.kind == 'payroll-contract-cause':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T253 destinations only'
        modules = ('step_payroll_contract_cause',)
    if args.kind == 'previred-indicators':
        assert args.environment in ('development', 'cerro', 'qa-cerro', 'sys'), 'T251 destinations only'
        modules = ('step_payroll_previred_indicators',)
    if args.kind == 'previred-fix':
        modules = ('step_hr_previred',)
    if args.kind == 'previred-revision':
        assert args.environment in ('development', 'sys')
        modules = ('step_hr_previred_corrections', 'step_hr_previred_movement_dates')
    if args.kind == 'previred-movement-dates':
        assert args.environment in ('development', 'sys')
        modules = ('step_hr_previred_movement_dates',)
    if args.kind == 'previred-simpledigital':
        assert args.environment in ('development', 'sys', 'demo-sys')
        modules = ('step_hr_previred_corrections',)
    if args.kind == 'tarja':
        modules = ('step_inventory_packing', 'step_packing_operations')
    if args.kind == 'cerro-stack':
        from stack_scope import MODULES as modules
    if args.environment == 'demo-sys':
        if args.kind not in ('payroll','payroll-days','previred-simpledigital'):
            parser.error('Demo-SYS replica SyS; este publicador solo prepara NÃ³mina para ese destino')
        modules = tuple(name for name in modules if name not in (
            'step_inventory_packing', 'step_packing_operations', 'step_producer_fruit_flow'))
    def source_files(revision, names):
        git = ['git']
        if args.partner_sales_profile:
            # Match the bytes certified from the server checkout.
            git += ['-c', 'core.autocrlf=false', '-c', 'core.eol=lf']
        raw = subprocess.check_output([*git, 'archive', '--format=tar', revision, *names], cwd=root)
        files = {}
        suffixes = SUFFIXES | ({'.xlsx'} if args.kind == 'bpa-masters' else set())
        with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
            for member in archive.getmembers():
                if member.isfile() and Path(member.name).suffix in suffixes:
                    files[member.name] = archive.extractfile(member).read()
        return files

    entries = source_files(commit, modules)
    export_base = None
    if args.with_mixed_pallet_settlement:
        # The release targets still use the original pallet-format master XML
        # IDs. Apply only the settlement change to their installed Export code.
        base_commit = '890f4e570d85ccd077c29057e701ab652aa99093'
        export_files = source_files(base_commit, ('step_export',))
        manifest = 'step_export/__manifest__.py'
        settlement = 'step_export/models/step_export_settlement.py'
        base_version = ast.literal_eval(export_files[manifest].decode())['version']
        base_hash = hashlib.sha256()
        for name in sorted(export_files, key=PurePosixPath):
            if PurePosixPath(name).suffix in {'.py', '.xml', '.csv', '.js', '.scss', '.css'}:
                base_hash.update(name.removeprefix('step_export/').encode())
                base_hash.update(export_files[name].replace(b'\r\n', b'\n'))
        export_base = {'commit': base_commit, 'version': base_version, 'sha256': base_hash.hexdigest()}
        export_files[settlement] = entries[settlement]
        entries = {name: data for name, data in entries.items() if not name.startswith('step_export/')}
        entries.update(export_files)

    for name, data in entries.items():
        if name.endswith('.py'):
            ast.parse(data.decode('utf-8'), name)
        elif name.endswith(('.xml', '.svg')):
            ET.fromstring(data)
    versions = {name: ast.literal_eval(entries[name + '/__manifest__.py'].decode())['version'] for name in modules}
    proof = {'commit': commit, 'versions': versions, 'files': {name: hashlib.sha256(data).hexdigest() for name, data in entries.items()}}
    if export_base:
        proof['export_base'] = export_base
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.output, 'w:gz') as archive:
        for name, data in [*sorted(entries.items()), ('release.json', json.dumps(proof, indent=2).encode())]:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.mode = 0o644
            # Odoo versions asset URLs from file mtimes. Epoch-zero mtimes can
            # keep an earlier JS/template bundle cached after a real update.
            member.mtime = commit_time
            archive.addfile(member, io.BytesIO(data))
    print('MANAGEMENT_RELEASE_OK ' + json.dumps({'commit': commit, 'sha256': hashlib.sha256(args.output.read_bytes()).hexdigest(), 'files': len(entries), 'versions': versions}))


if __name__ == '__main__':
    main()

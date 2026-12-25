/** @odoo-module **/

// Root menu XML IDs are stable across databases and languages. Only menus that
// Odoo has already made visible to the current user can enter these groups.
const agricultural = [
    ["Gestión y costos", ["step_management_costs.menu_management_root"]],
    ["Actividades", ["step_hr.menu_step_hr_root", "step_task.menu_step_task_root"]],
    ["Cosecha", ["step_cosecha.menu_step_cosecha_root", "step_harvest_launcher.menu_harvest_root"]],
    ["BPA y riego", ["step_bpa_irrigation.menu_bpa_root"]],
    ["Inventario", ["stock.menu_stock_root", "stock_barcode.stock_barcode_menu"]],
    ["Maquinarias", ["step_machinery.menu_step_machinery_root", "step_tracker_odoo.menu_step_tracker_gps_root"]],
];
const greenhouse = [
    ["Invernadero", ["step_ecoplantas_greenhouse.menu_greenhouse", "step_nursery_operations.menu_nursery_root", "step_nursery_operations.menu_nursery_offline"]],
    agricultural[1], agricultural[4],
];
const exportsGroup = [
    ["Exportaciones", ["step_export.menu_step_export_root"]],
    ["Packing", ["step_packing_operations.menu_packing_operations_root"]],
    ["Productores", ["step_producers.menu_step_producers_root"]],
];
const auxiliary = [
    ["Fletes", ["step_operations_ui.fletes_7a210622-1359-4a28-a824-530c3f9e78a7"]],
    ["Movilización", ["step_mobilization.menu_step_mobilization_root"]],
    ["Colación", ["step_colaciones.menu_colaciones_root"]],
    ["Inspecciones y QA", ["step_qa.menu_step_qa_root", "quality_control.menu_quality_root"]],
    ["Mantención", ["maintenance.menu_maintenance_title"]],
    ["Guía de despacho", ["step_dispatch_guide.menu_dispatch_root"]],
    ["Flota", ["fleet.menu_root"]],
];
const administration = [
    ["Contabilidad", ["accountant.menu_accounting", "account.menu_finance"]],
    ["Tesorería", ["step_account_treasury.menu_treasury_root"]],
    ["Compras", ["purchase.menu_purchase_root"]],
    ["Ventas", ["sale.sale_menu_root"]],
    ["Rendiciones", ["hr_expense.menu_hr_expense_root"]],
    ["Contactos", ["contacts.menu_contacts"]],
    ["Tableros", ["spreadsheet_dashboard.spreadsheet_dashboard_menu_root"]],
    ["Aplicaciones", ["base.menu_management"]],
    ["Ajustes", ["base.menu_administration"]],
];
const people = [
    ["Personal", ["hr.menu_hr_root"]],
    ["Nómina", ["hr_work_entry_contract_enterprise.menu_hr_payroll_root", "hr_payroll.menu_hr_payroll_root"]],
    ["Asistencia", ["hr_attendance.menu_hr_attendance_root"]],
    ["Ausentismo", ["hr_holidays.menu_hr_holidays_root"]],
    ["Protección laboral", ["step_labor_protection.menu_labor_root"]],
];
const general = [
    ["Calendario", ["calendar.mail_menu_calendar"]],
    ["Documentos", ["documents.menu_root"]],
    ["Web", ["website.menu_website_configuration"]],
    ["Ayuda Steps", ["step_support_assistant.menu_assistant_root", "helpdesk.menu_helpdesk_root"]],
];

export const PROFILES = {
    agriculture: { label: "Gestión agrícola", image: "agriculture.webp", groups: [["Operación agrícola", agricultural]] },
    greenhouse: { label: "Gestión de invernadero", image: "greenhouse.jpg", groups: [["Operación", greenhouse]] },
    export: { label: "Exportación y gestión agrícola", image: "agriculture.webp", groups: [["Exportación agrícola", exportsGroup], ["Operación agrícola", agricultural]] },
};

export function groupApps(profile, apps) {
    const selected = PROFILES[profile];
    if (!selected) {
        return [];
    }
    const byXmlid = new Map(apps.map(app => [app.xmlid, app]));
    const remaining = new Set(apps);
    const groups = [
        ...selected.groups,
        ["Auxiliar de operación", profile === "greenhouse" ? auxiliary.map(([name, ids]) => [name === "Inspecciones y QA" ? "Calidad" : name, ids]) : auxiliary],
        ["Administración", administration],
        ["RRHH", people],
        ["Generales", general],
    ].map(([label, definitions]) => ({
        label,
        modules: definitions.map(([name, ids]) => ({
            name,
            apps: ids.map(id => byXmlid.get(id)).filter(app => app && remaining.delete(app)),
        })).filter(module => module.apps.length),
    })).filter(group => group.modules.length);
    if (remaining.size) {
        groups.push({
            label: "Otras aplicaciones",
            modules: [...remaining].map(app => ({name: app.label, apps: [app]})),
        });
    }
    return groups;
}

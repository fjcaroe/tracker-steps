/** @odoo-module **/

import { Component, reactive, useState } from "@odoo/owl";
import { router } from "@web/core/browser/router";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { session } from "@web/session";
import { useBookAccess } from "./book_access";

export const stages = [
    { key: "receipt", number: "01", short: _t("Insumos"), icon: "fa-inbox", area: _t("Inventario"),
        title: _t("Recibir insumos"), detail: _t("Registra las semillas por lote y recibe el sustrato."), button: _t("Abrir recepción") },
    { key: "batch", number: "02", short: _t("Siembra"), icon: "fa-leaf", area: _t("Manufactura"),
        title: _t("Producir plantines"), detail: _t("Sigue la siembra y el trasplante en la orden del lote."), button: _t("Abrir orden") },
    { key: "inspection", number: "03", short: _t("Calidad"), icon: "fa-check-square-o", area: _t("Calidad"),
        title: _t("Revisar el lote"), detail: _t("Comprueba la identificación, la sanidad y la uniformidad."), button: _t("Abrir control") },
    { key: "dispatch", number: "04", short: _t("Despacho"), icon: "fa-truck", area: _t("Inventario"),
        title: _t("Preparar despacho"), detail: _t("Selecciona el lote de plantines y prepara su salida."), button: _t("Abrir despacho") },
];

const support = [
    { key: "project", short: _t("Labores"), icon: "fa-calendar-check-o", area: _t("Proyecto"),
        title: _t("Labores de cultivo"), detail: _t("Revisa las tareas del lote y organiza el riego, la sanidad y el despacho.") },
    { key: "maintenance", short: _t("Riego"), icon: "fa-wrench", area: _t("Mantenimiento"),
        title: _t("Mantenimiento de riego"), detail: _t("Consulta la solicitud preventiva para la bomba y los goteros.") },
    { key: "lots", short: _t("Lotes"), icon: "fa-barcode", area: _t("Trazabilidad"),
        title: _t("Lotes de plantines"), detail: _t("Abre un lote para consultar sus existencias y movimientos.") },
    { key: "costs", short: _t("Costos"), icon: "fa-sitemap", area: _t("Contabilidad analítica"),
        title: _t("Repartos semanales"), detail: _t("Revisa la vista previa antes de distribuir los costos compartidos."),
        action: "step_nursery_shared_costs.action_cost_run" },
    { key: "centers", short: _t("Centros"), icon: "fa-sitemap", area: _t("Costos compartidos"),
        title: _t("Centros de costo"), detail: _t("Vincula los centros hijos a su centro padre y define el driver de cada labor."),
        action: "step_nursery_shared_costs.action_cost_center" },
    { key: "drivers", short: _t("Drivers"), icon: "fa-sliders", area: _t("Costos compartidos"),
        title: _t("Drivers de costeo"), detail: _t("Consulta la unidad que se usa para distribuir cada costo."),
        action: "step_nursery_shared_costs.action_cost_driver" },
    { key: "measures", short: _t("Carga semanal"), icon: "fa-table", area: _t("Costos compartidos"),
        title: _t("Carga semanal"), detail: _t("Registra las cantidades por semana, centro hijo y driver."),
        action: "step_nursery_shared_costs.action_cost_measure" },
];

const sections = Object.fromEntries([...stages, ...support].map(entry => [entry.key, entry]));

function isGreenhouseRoute({ resModel, resId }) {
    const route = router.current;
    return route.actionStack?.[0]?.action === "invernadero" &&
        !route.action && route.model === resModel && route.resId === resId;
}

function matchingStage(data, { resModel, resId }) {
    const matches = record => record && record.model === resModel && record.id === resId;
    // An inspection opens a quality check once one exists. Its point remains a valid bookmark.
    if (matches(data.inspection_point)) {
        return "inspection";
    }
    return stages.find(stage => matches(data[stage.key]))?.key;
}

const purchaseMenus = {
    "purchase.menu_purchase_rfq": "purchase",
    "purchase.menu_purchase_form_action": "purchase-orders",
};

registry.category("services").add("steps_greenhouse_workspace", {
    dependencies: ["action", "company", "menu", "orm"],
    start(env, { action, company, menu, orm }) {
        const state = reactive({ key: null, recordModel: null, data: {}, refreshing: false, purchaseView: null });
        const enabled = company.currentCompany.id === session.steps_greenhouse_company;
        let pending;
        async function refresh() {
            if (!pending) {
                state.refreshing = true;
                pending = orm.call("res.company", "get_steps_greenhouse_dashboard", []).then(data => {
                    state.data = data;
                    return data;
                }).finally(() => {
                    state.refreshing = false;
                    pending = null;
                });
            }
            return pending;
        }
        function select(key, model) {
            state.key = key || null;
            state.recordModel = model;
            document.body.classList.toggle("o_ecoplantas_workspace", Boolean(state.key));
        }
        let navigation = 0;
        env.bus.addEventListener("ACTION_MANAGER:UPDATE", async ({ detail }) => {
            const current = ++navigation;
            const props = detail.componentProps || {};
            const key = props.context?.steps_greenhouse_stage;
            select(null);
            state.purchaseView = null;
            if (!enabled) {
                return;
            }
            if (props.resModel === "purchase.order" && ["list", "kanban"].includes(props.type)) {
                // Proformas and advances use the same model under different actions.
                const actionId = props.actionId || detail.action?.id || router.current.action;
                const activeMenu = menu.getAll().find(item => purchaseMenus[item.xmlid] && item.actionID &&
                    (String(item.actionID) === String(actionId) || purchaseMenus[item.xmlid] === actionId));
                if (activeMenu) {
                    state.purchaseView = { action: activeMenu.actionID };
                }
                return;
            }
            if (support.some(entry => entry.key === key)) {
                select(key, props.resModel);
                if (!Object.keys(state.data).length) {
                    refresh().catch(() => {});
                }
                return;
            }
            // Direct form URLs do not carry the context of the original window action.
            if (props.type !== "form" || !props.resId || (!key && !isGreenhouseRoute(props))) {
                return;
            }
            const data = key && Object.keys(state.data).length ? state.data : await refresh().catch(() => null);
            if (current !== navigation || !data) {
                return;
            }
            const stage = matchingStage(data, props);
            if (stage && (!key || key === stage)) {
                select(stage, props.resModel);
            }
        });
        function available(key) {
            if (sections[key]?.action) {
                return Boolean(state.data.shared_costs);
            }
            return Boolean(state.data[key === "lots" ? "plant" : key]);
        }
        async function open(key) {
            const data = await refresh();
            if (!available(key)) {
                return;
            }
            const context = { steps_greenhouse_stage: key };
            if (sections[key].action) {
                return action.doAction(sections[key].action, { additionalContext: context });
            }
            if (key === "project") {
                return action.doAction({
                    type: "ir.actions.act_window", name: data.project.name, res_model: "project.task",
                    domain: [["project_id", "=", data.project.id]],
                    context: { ...context, default_project_id: data.project.id },
                    views: [[false, "kanban"], [false, "list"], [false, "form"]], target: "current",
                });
            }
            if (key === "lots") {
                return action.doAction({
                    type: "ir.actions.act_window", name: sections[key].title, res_model: "stock.lot",
                    domain: [["product_id", "=", data.plant.id], ["company_id", "=", company.currentCompany.id]],
                    context: { ...context, default_product_id: data.plant.id },
                    views: [[false, "list"], [false, "form"]], target: "current",
                });
            }
            const record = data[key];
            return action.doAction({
                type: "ir.actions.act_window", name: record.name, res_model: record.model, res_id: record.id,
                context, views: [[false, "form"]], target: "current",
            });
        }
        return {
            state, available, open, refresh,
            home: () => action.doAction("step_ecoplantas_greenhouse.action_greenhouse", { clearBreadcrumbs: true }),
        };
    },
});

class PurchaseNavigation extends Component {
    static template = "step_ecoplantas_greenhouse.PurchaseNavigation";
    static props = ["current"];

    setup() {
        this.menu = useService("menu");
        this.action = useService("action");
        this.books = useBookAccess();
    }

    get links() {
        const menus = this.menu.getAll();
        const entries = [
            ["purchase.menu_purchase_rfq", "purchase", _t("Cotizaciones"), "fa-file-text-o"],
            ["purchase.menu_purchase_form_action", "purchase-orders", _t("Pedidos"), "fa-shopping-basket"],
            ["stock.menu_stock_root", "receipts", _t("Recepciones"), "fa-inbox"],
            ["account.menu_action_move_in_invoice_type", "bills", _t("Facturas"), "fa-file-o"],
        ];
        return entries.flatMap(([xmlid, path, title, icon]) => {
            const menu = menus.find(entry => entry.xmlid === xmlid);
            if (!menu || (!menu.actionID && path !== "receipts")) {
                return [];
            }
            const active = menu.actionID === this.props.current.action;
            return [{ path, title, icon, active, menuId: menu.id }];
        });
    }

    open(link) {
        if (link.path === "receipts") {
            return this.action.doAction({
                type: "ir.actions.act_window",
                name: _t("Recepciones de compras"),
                res_model: "stock.picking",
                domain: [
                    ["company_id", "=", session.steps_greenhouse_company],
                    ["picking_type_code", "=", "incoming"],
                    ["move_ids.purchase_line_id", "!=", false],
                ],
                views: [[false, "list"], [false, "form"]],
                target: "current",
            });
        }
        if (this.menu.getCurrentApp?.()?.xmlid === "step_ecoplantas_greenhouse.menu_greenhouse") {
            const source = this.menu.getAll().find(item => item.id === link.menuId);
            const shortcut = this.menu.getAll().find(item =>
                item.xmlid?.startsWith("step_nursery_operations.menu_eco_") && item.actionID === source?.actionID
            );
            if (source?.actionID && shortcut) {
                return this.menu.selectMenu(shortcut.id);
            }
        }
        return this.menu.selectMenu(link.menuId);
    }
}

class GreenhouseSubnav extends Component {
    static template = "step_ecoplantas_greenhouse.Subnav";
    static props = {};

    setup() {
        this.workspace = useService("steps_greenhouse_workspace");
        this.state = useState(this.workspace.state);
    }

    get section() {
        return sections[this.state.key];
    }

    get metrics() {
        return this.state.data.subpage_metrics?.[this.state.key] || [];
    }

    get status() {
        if (this.state.key === "inspection" && this.state.recordModel === "quality.point") {
            return _t("Punto de control");
        }
        return this.state.data[this.state.key]?.status;
    }

    get next() {
        const index = stages.findIndex(section => section.key === this.state.key);
        const entry = index >= 0 && stages[index + 1];
        return entry && this.workspace.available(entry.key) ? entry : null;
    }

    get tabs() {
        if (this.section?.action) {
            return support.filter(section => section.action && this.workspace.available(section.key));
        }
        return stages.filter(section => this.workspace.available(section.key));
    }
}

patch(Layout.prototype, {
    setup() {
        super.setup();
        this.greenhouseWorkspace = useState(useService("steps_greenhouse_workspace").state);
        this.components.GreenhouseSubnav = GreenhouseSubnav;
        this.components.PurchaseNavigation = PurchaseNavigation;
    },
});

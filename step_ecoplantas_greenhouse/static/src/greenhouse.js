/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { useBookAccess } from "./book_access";
import { stages } from "./workspace";

const nursery = "step_nursery_operations.menu_nursery_";
const shortcut = "step_nursery_operations.menu_eco_";
const counts = new Intl.NumberFormat("es-CL", { maximumFractionDigits: 2 });

function normalize(text) {
    return text.trim().normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function firstAction(menu) {
    if (menu.actionID) {
        return menu;
    }
    for (const child of menu.childrenTree || []) {
        const target = firstAction(child);
        if (target) {
            return target;
        }
    }
    return null;
}

function appIcon({ xmlid, webIconData, webIconDataMimetype }) {
    if (xmlid === "purchase.menu_purchase_root") {
        return "/step_ecoplantas_greenhouse/static/src/purchase_brand.svg";
    }
    const icon = webIconData && webIconData.trim();
    if (!icon || icon.startsWith("data:image/") || icon.startsWith("/web/")) {
        return icon;
    }
    return /^[A-Za-z0-9+/=\s]+$/.test(icon)
        ? `data:${webIconDataMimetype || 'image/png'};base64,${icon}`
        : null;
}

class Greenhouse extends Component {
    static template = "step_ecoplantas_greenhouse.Dashboard";
    static props = ["*"];

    setup() {
        this.workspace = useService("steps_greenhouse_workspace");
        this.action = useService("action");
        this.menu = useService("menu");
        this.company = useService("company").currentCompany;
        this.books = useBookAccess();
        this.state = useState(this.workspace.state);
        this.ui = useState({ modules: false, query: "" });
        const orm = useService("orm");
        onWillStart(async () => {
            const [, stock] = await Promise.all([this.workspace.refresh(), user.hasGroup("stock.group_stock_user")]);
            this.canUseStock = stock && this.menu.getAll().some(m => m.xmlid === "stock.menu_stock_root");
            if (this.data.can_open_nursery && this.menuLink(nursery + "plan")) {
                // The plan count is optional. A failed refresh must not block navigation.
                this.overview = await orm.call("step.nursery.plan", "get_nursery_overview", []).catch(() => null);
            }
        });
    }

    get data() {
        return this.state.data;
    }

    get stages() {
        return stages;
    }

    get menus() {
        return new Map(this.menu.getAll().filter(m => m.xmlid && m.actionID).map(m => [m.xmlid, m]));
    }

    // A local shortcut keeps Invernadero's navigation only if the native
    // menu is visible and both entries point to the same authorized action.
    menuLink(xmlid, label, local, menus = this.menus) {
        const source = menus.get(xmlid);
        if (!source) {
            return null;
        }
        const alias = local && menus.get(shortcut + local);
        const menu = alias?.actionID === source.actionID ? alias : source;
        return { key: xmlid, title: label || source.name, name: source.name,
            open: () => this.menu.selectMenu(menu.id) };
    }

    get indicatorsMenu() {
        return this.menuLink(nursery + "home", _t("Ver indicadores"), "home");
    }

    openPicking(incoming) {
        const domain = [
            ["company_id", "=", this.company.id],
            ["picking_type_code", "=", incoming ? "incoming" : "outgoing"],
        ];
        if (incoming) {
            domain.push(["move_ids.purchase_line_id", "!=", false]);
        }
        return this.action.doAction({
            type: "ir.actions.act_window", res_model: "stock.picking",
            name: incoming ? _t("Recepciones de compras") : _t("Despachos"),
            domain, views: [[false, "list"], [false, "form"]], target: "current",
        });
    }

    get search() {
        return normalize(this.ui.query);
    }

    get apps() {
        const words = this.search.split(/\s+/);
        const apps = [];
        for (const app of this.menu.getApps()) {
            const name = normalize(app.name);
            if (!words.every(word => name.includes(word))) {
                continue;
            }
            const target = app.actionID ? app : firstAction(this.menu.getMenuAsTree(app.id));
            if (target) {
                apps.push({
                    id: app.id, menuId: target.id, name: app.name, icon: appIcon(app),
                    initials: app.name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join("").toUpperCase(),
                });
            }
        }
        return apps;
    }

    get processes() {
        const menus = this.menus;
        const link = (id, label, local) => this.menuLink(id, label, local, menus);
        const task = (id, label, local) => link(nursery + id, label, local);
        const purchases = link("purchase.menu_purchase_form_action", _t("Pedidos de compra"), "purchases");
        const receipts = this.canUseStock && purchases && {
            key: "incoming", title: _t("Recepciones de compras"), open: () => this.openPicking(true),
        };
        const deliveries = this.canUseStock && {
            key: "outgoing", title: _t("Despachos"), open: () => this.openPicking(false),
        };
        const operational = this.data.operational_links.map(item => ({
            key: item.action, title: item.title, name: item.detail,
            open: () => this.action.doAction(item.action),
        }));
        const groups = [
            { key: "buy", title: _t("Compras y abastecimiento"), icon: "fa-shopping-cart", links: [
                link("purchase.menu_purchase_rfq", _t("Cotizaciones de compra"), "rfq"),
                purchases, receipts, task("purchase_requirements"),
                link("account.menu_action_move_in_invoice_type", _t("Facturas de proveedor"), "bills"),
            ] },
            { key: "sell", title: _t("Ventas y planificación"), icon: "fa-calendar", links: [
                task("sale_orders", _t("Notas de venta"), "sales"), task("sales_program"),
                task("plan", _t("Planes de siembra"), "plan"), task("forecast"),
                link("account.menu_action_move_out_invoice_type", _t("Facturas de clientes"), "invoices"),
            ] },
            { key: "grow", title: _t("Producción y calidad"), icon: "fa-leaf", links: [
                task("manufacturing", _t("Órdenes de fabricación"), "production"),
                task("consumption", _t("Consumos de bodega"), "consumption"), task("progress"),
                link("quality_control.menu_quality_checks", _t("Control de calidad")),
                task("loss_report"), task("materials_report"),
            ] },
            { key: "stock", title: _t("Inventario y despacho"), icon: "fa-truck", links: [
                deliveries, link("stock.menu_stock_root", _t("Inventario"), "stock"),
                task("tray_stock"), task("customer_trays"), task("slot"),
            ] },
            { key: "care", title: _t("Manejo del cultivo"), icon: "fa-tint", links: [
                task("advisory", _t("Recomendaciones del asesor"), "advisory"),
                task("fertigation", _t("Fertirriego"), "irrigation"),
                this.canUseStock && task("tanks", _t("Estanques de riego"), "tanks"),
                this.canUseStock && task("irrigation_balance", _t("Conciliar sala de riego"), "irrigation_balance"),
                task("foliar", _t("Aplicaciones fitosanitarias"), "foliar"), task("field_book"), task("growing_locations"),
            ] },
            { key: "cost", title: _t("Materiales y costos"), icon: "fa-cubes", links: [
                task("crew_time", _t("Registrar cuadrilla"), "crew_time"),
                task("cycle", _t("Ciclos y sustrato")), task("bags"), task("returnable_trays"),
                task("labor", _t("Mano de obra por OT"), "labor"), ...operational,
            ] },
            { key: "reports", title: _t("Informes"), icon: "fa-bar-chart", links: [
                task("invoice_margin", _t("Margen por factura"), "invoice_margin"),
                task("application_average", _t("Costo de aplicaciones por temporada"), "application_average"),
                task("program_materials", _t("Presupuesto de materiales")),
                task("operational_panel"), task("sales_program_report"), task("program_budget"), task("occupancy"),
            ] },
            { key: "books", title: _t("Contabilidad"), icon: "fa-book", links: this.books.visible ? [
                { key: "books", title: _t("Libros e informes"), open: () => this.books.open() },
                link("step_account_monthly_books.menu_purchases"), link("step_account_monthly_books.menu_sales"),
                link("step_account_monthly_books.menu_fees"),
            ] : [] },
        ];
        const words = this.search.split(/\s+/);
        return groups.map(group => ({
            ...group,
            links: group.links.filter(item => {
                if (!item) {
                    return false;
                }
                const text = normalize([group.title, item.title, item.name].join(" "));
                return words.every(word => text.includes(word));
            }),
        })).filter(group => group.links.length);
    }

    get planMetrics() {
        if (!this.overview) {
            return [];
        }
        const { plans, trays, without_production: pending } = this.overview;
        return [
            { label: _t("Planes abiertos"), value: counts.format(plans) },
            { label: _t("Bandejas previstas"), value: counts.format(trays) },
            { label: _t("Planes con fabricación"), value: counts.format(plans - pending) },
            { label: _t("Planes sin orden"), value: counts.format(pending), warning: pending > 0 },
        ];
    }

    openRecord(key) {
        return this.workspace.open(key);
    }
}

registry.category("actions").add("step_ecoplantas_greenhouse.dashboard", Greenhouse);

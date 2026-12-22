/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { session } from "@web/session";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const ICONS = {
    menu_nursery_planning: "fa-calendar",
    menu_nursery_operations: "fa-leaf",
    menu_nursery_maquila: "fa-handshake-o",
    menu_nursery_trays: "fa-th",
    menu_nursery_costs: "fa-calculator",
    menu_nursery_masters: "fa-book",
    menu_nursery_configuration: "fa-cog",
    menu_nursery_quality: "fa-check-circle",
    menu_nursery_dispatch: "fa-truck",
    menu_nursery_maintenance: "fa-wrench",
};

function actionLinks(menu, prefix = "") {
    const name = prefix ? `${prefix} / ${menu.name}` : menu.name;
    if (menu.childrenTree.length) {
        return menu.childrenTree.flatMap(child => actionLinks(child, name));
    }
    return menu.actionID ? [{ id: menu.id, name }] : [];
}

const palette = ["#107e61", "#e9a436", "#6489c3", "#80bd91", "#976ea6", "#84948e"];
const decimal = new Intl.NumberFormat("es-CL", { maximumFractionDigits: 2 });

function formatVolume(amount) {
    return amount >= 1e6 ? decimal.format(amount / 1e6) + " M" : decimal.format(amount);
}

class NurseryHome extends Component {
    static template = "step_nursery_operations.Home";

    static props = ["*"];

    setup() {
        this.menu = useService("menu");
        this.company = useService("company").currentCompany;
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            salesMeasure: "confirmed_sales", costMeasure: "actual_cost", volumeMeasure: "actual_plants",
            data: null, error: false, mode: "operation", result: null,
            panelError: false, loading: false, first: "", last: "", species: "", speciesOptions: [],
        });
        onWillStart(() => this.loadOverview());
    }

    async loadOverview() {
        this.state.error = false;
        try {
            this.state.data = await this.orm.call("step.nursery.operational.panel", "get_home_overview", []);
            if (this.state.data.executive_allowed) {
                this.state.mode = "executive";
            }
            await this.loadPanel();
        } catch {
            this.state.error = true;
        }
    }

    async loadPanel() {
        if (this.state.loading) {
            return;
        }
        this.state.loading = true;
        this.state.panelError = false;
        this.state.result = null;
        try {
            const method = this.executiveMode ? "get_executive_overview" : "get_home_operations";
            const result = await this.orm.call("step.nursery.operational.panel", method, [
                this.state.first || false, this.state.last || false, this.state.species || false,
            ]);
            if (!this.executiveMode && !this.costViewInitialized) {
                this.state.costMeasure = result.rows.some(row => row.actual_cost) ? "actual_cost" : "standard_cost";
                this.costViewInitialized = true;
            }
            this.appliedSpecies = String(this.state.species);
            this.state.result = result;
            this.state.first = result.date_from;
            this.state.last = result.date_to;
            this.state.speciesOptions = (result.tables || result).species_options;
        } catch {
            this.state.panelError = true;
        } finally {
            this.state.loading = false;
        }
    }

    get executiveMode() {
        return this.state.mode === "executive" && this.state.data?.executive_allowed;
    }

    toggleMode() {
        this.state.mode = this.executiveMode ? "operation" : "executive";
        return this.loadPanel();
    }

    get greenhouse() {
        return this.menu.getAll().find(menu =>
            menu.xmlid === "step_ecoplantas_greenhouse.menu_greenhouse" && menu.actionID &&
            this.company.id === session.steps_greenhouse_company);
    }

    get appliedFilter() {
        return this.state.result && this.state.result.date_from === this.state.first &&
            this.state.result.date_to === this.state.last && this.appliedSpecies === String(this.state.species);
    }

    filterSpecies(id) {
        this.state.species = String(id || "");
        return this.loadPanel();
    }

    get chartData() {
        return this.state.result.tables || this.state.result;
    }

    get ranking() {
        const executive = this.executiveMode;
        const data = this.chartData;
        const key = executive ? this.state.salesMeasure : this.state.costMeasure;
        const money = new Intl.NumberFormat("es-CL", {
            style: "currency", currency: data.currency, maximumFractionDigits: data.currency === "CLP" ? 0 : 2,
        });
        const entries = data.rows.filter(row => Number.isFinite(row[key]) && row[key] !== 0)
            .sort((a, b) => Math.abs(b[key]) - Math.abs(a[key]));
        // A shared zero keeps credit notes on the left of the axis.
        const min = entries.reduce((v, r) => Math.min(v, r[key]), 0);
        const max = entries.reduce((v, r) => Math.max(v, r[key]), 0);
        const scale = 100 / (max - min || 1);
        return {
            count: entries.length,
            rows: entries.slice(0, 5).map(row => {
                const value = row[key];
                const id = executive ? row.species_id : row.id;
                return {
                    id, label: executive ? row.species : row.name,
                    detail: executive ? row.species : row.product,
                    amount: money.format(value), negative: value < 0,
                    style: `left:${(Math.min(0, value) - min) * scale}%;width:${Math.abs(value) * scale}%`,
                };
            }),
        };
    }

    get distribution() {
        const data = this.chartData;
        const key = this.state.volumeMeasure;
        const total = data.total[key];
        // Never infer a full distribution from partially convertible quantities.
        if (!Number.isFinite(total) || data.rows.some(r => !Number.isFinite(r[key]) || r[key] < 0)) {
            return { missing: true };
        }
        if (total <= 0) {
            return { empty: true };
        }
        const groups = new Map();
        for (const row of data.rows) {
            if (!row[key]) {
                continue;
            }
            const id = row.species_id;
            const group = groups.get(id) || { id, name: row.species, value: 0 };
            group.value += row[key];
            groups.set(id, group);
        }
        const parts = [...groups.values()].sort((a, b) => b.value - a.value);
        if (parts.length > palette.length) {
            const rest = parts.splice(palette.length - 1);
            parts.push({ id: null, name: "Otras especies", value: rest.reduce((sum, r) => sum + r.value, 0) });
        }
        let end = 0;
        const stops = parts.map((part, index) => {
            const start = end;
            const percentage = 100 * part.value / total;
            end += percentage;
            part.color = palette[index];
            part.share = percentage < 0.1 ? "< 0,1 %" : decimal.format(Math.round(percentage * 10) / 10) + " %";
            part.amount = decimal.format(part.value);
            return `${part.color} ${start}% ${end}%`;
        });
        return {
            parts, style: "background-image:conic-gradient(" + stops.join(",") + ")",
            total: formatVolume(total), exact: decimal.format(total),
            unit: key === "actual_plants" ? "plantas" : "bandejas",
        };
    }

    get executiveLinks() {
        const names = new Set([
            "step_nursery_operations.menu_nursery_forecast",
            "step_nursery_operations.menu_nursery_budget_report",
            "step_nursery_operations.menu_nursery_operational_panel",
        ]);
        return this.menu.getAll().filter(menu => names.has(menu.xmlid) && menu.actionID);
    }

    get app() {
        return this.menu.getApps().find(app => app.xmlid === "step_nursery_operations.menu_nursery_root");
    }

    get sections() {
        if (!this.app) {
            return [];
        }
        return this.menu.getMenuAsTree(this.app.id).childrenTree
            .filter(menu => menu.xmlid !== "step_nursery_operations.menu_nursery_home")
            .map(menu => ({
                id: menu.id,
                name: menu.name,
                icon: ICONS[menu.xmlid?.split(".").pop()] || "fa-folder-open-o",
                links: menu.childrenTree.length
                    ? menu.childrenTree.flatMap(child => actionLinks(child))
                    : actionLinks(menu),
            }))
            .filter(section => section.links.length);
    }

    openMenu(id) {
        return this.menu.selectMenu(id);
    }

    openManufacturing(id) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: "Orden de fabricación",
            res_model: "mrp.production",
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    variationClass(value) {
        return value < 0 ? "o_step_nursery_below" : value > 0 ? "o_step_nursery_above" : "";
    }
}

registry.category("actions").add("step_nursery_home", NurseryHome);

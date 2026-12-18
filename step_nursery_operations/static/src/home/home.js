/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { formatInteger } from "@web/views/fields/formatters";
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

class NurseryHome extends Component {
    static template = "step_nursery_operations.Home";

    setup() {
        this.menu = useService("menu");
        this.company = useService("company").currentCompany;
        this.orm = useService("orm");
        this.state = useState({
            data: null, error: false, mode: "operation", executive: null,
            executiveError: false, loading: false, first: "", last: "",
        });
        onWillStart(() => this.loadOverview());
    }

    async loadOverview() {
        this.state.error = false;
        try {
            this.state.data = await this.orm.call("step.nursery.operational.panel", "get_home_overview", []);
            if (this.state.data.executive_allowed) {
                this.state.mode = "executive";
                await this.loadExecutive();
            }
        } catch {
            this.state.error = true;
        }
    }

    async loadExecutive() {
        this.state.loading = true;
        this.state.executiveError = false;
        try {
            const result = await this.orm.call("step.nursery.operational.panel", "get_executive_overview", [
                this.state.first || false, this.state.last || false,
            ]);
            this.state.executive = result;
            this.state.first = result.date_from;
            this.state.last = result.date_to;
        } catch {
            this.state.executiveError = true;
        } finally {
            this.state.loading = false;
        }
    }

    get executiveMode() {
        return this.state.mode === "executive" && this.state.data?.executive_allowed;
    }

    toggleMode() {
        this.state.mode = this.executiveMode ? "operation" : "executive";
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

    formatCount(value) {
        return formatInteger(value);
    }
}

registry.category("actions").add("step_nursery_home", NurseryHome);

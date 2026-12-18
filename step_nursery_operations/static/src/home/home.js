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
        this.state = useState({ data: null, error: false });
        onWillStart(() => this.loadOverview());
    }

    async loadOverview() {
        this.state.error = false;
        try {
            this.state.data = await this.orm.call("step.nursery.operational.panel", "get_home_overview", []);
        } catch {
            this.state.error = true;
        }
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

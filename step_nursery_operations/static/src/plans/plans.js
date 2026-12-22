/** @odoo-module **/

import { onWillStart, useState } from "@odoo/owl";
import { formatInteger } from "@web/views/fields/formatters";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { ListController } from "@web/views/list/list_controller";
import { listView } from "@web/views/list/list_view";
import { session } from "@web/session";

class NurseryPlansController extends ListController {
    static template = "step_nursery_operations.Plans";

    setup() {
        super.setup();
        this.action = useService("action");
        this.company = useService("company").currentCompany;
        this.menu = useService("menu");
        this.overview = useState({ data: null });
        const orm = useService("orm");
        onWillStart(async () => {
            this.overview.data = await orm.call("step.nursery.plan", "get_nursery_overview", []);
        });
    }

    get className() {
        return `${super.className} o_step_nursery_plans`;
    }

    get canOpenGreenhouse() {
        return this.company.id === session.steps_greenhouse_company;
    }

    get nurseryIcon() {
        return this.menu.getApps().find(app => app.xmlid === "step_nursery_operations.menu_nursery_root")?.webIconData;
    }

    formatCount(value) {
        return formatInteger(value);
    }

    get orderCoverage() {
        const { plans, without_production } = this.overview.data;
        const assigned = plans - without_production;
        const percent = plans ? (assigned / plans) * 100 : 0;
        let label = plans ? `${Math.round(percent)}%` : "—";
        if (percent > 0 && percent < 1) {
            label = "<1%";
        } else if (percent > 99 && percent < 100) {
            label = ">99%";
        }
        return { assigned, percent, label };
    }

    get needsOrderFilter() {
        return this.env.searchModel?.getSearchItems(item => item.name === "needs_order")[0];
    }

    toggleNeedsOrder() {
        const filter = this.needsOrderFilter;
        const search = this.env.searchModel;
        // These two filters share an OR group in the native search view.
        if (!filter.isActive) {
            const [opposite] = search.getSearchItems(item => item.name === "has_order" && item.isActive);
            if (opposite) {
                search.toggleSearchItem(opposite.id);
            }
        }
        search.toggleSearchItem(filter.id);
    }

    openOccupancy() {
        return this.action.doAction("step_nursery_operations.action_nursery_slot");
    }

    openLoans() {
        return this.action.doAction("step_nursery_operations.action_nursery_tray_loans");
    }

    openStock() {
        return this.action.doAction("step_nursery_operations.action_nursery_tray_stock");
    }

    openGreenhouse() {
        return this.action.doAction("step_ecoplantas_greenhouse.action_greenhouse");
    }
}

registry.category("views").add("step_nursery_plans", { ...listView, Controller: NurseryPlansController });

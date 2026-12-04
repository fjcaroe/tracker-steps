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

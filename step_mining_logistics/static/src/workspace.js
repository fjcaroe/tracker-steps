/** @odoo-module **/

import { Component, onWillStart } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";

class MiningWorkspace extends Component {
    static template = "step_mining_logistics.Workspace";
    static props = ["*"];

    setup() {
        this.action = useService("action");
        const orm = useService("orm");
        onWillStart(async () => {
            [this.canPurchase, this.canManageStock, this.overview] = await Promise.all([
                user.hasGroup("purchase.group_purchase_user"),
                user.hasGroup("stock.group_stock_user"),
                orm.call("step.mining.workspace", "load_overview", []),
            ]);
        });
    }

    open(action) {
        return this.action.doAction(action);
    }
}

registry.category("actions").add("step_mining_logistics.workspace", MiningWorkspace);

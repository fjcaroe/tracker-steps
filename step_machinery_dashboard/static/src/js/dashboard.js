/** @odoo-module **/

import { useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { MachineryDashboard } from "@step_operations_ui/js/operations_dashboards";

class MachineryDashboardDetails extends MachineryDashboard {
    static template = "step_machinery_dashboard.Dashboard";

    setup() {
        super.setup();
        this.filters = useState({ period: "all", category_id: false, currency: "company" });
    }

    async loadDashboard() {
        this.state.loading = true;
        this.state.error = null;
        try {
            this.state.data = await this.orm.call("step.hrs.machinery", "get_machinery_dashboard", [], {
                period: this.filters.period,
                category_id: this.filters.category_id,
                currency: this.filters.currency,
            });
        } catch {
            this.state.error = "No fue posible cargar el resumen de Maquinaria.";
        } finally {
            this.state.loading = false;
        }
    }

    changeFilter(event) {
        const { name, value } = event.currentTarget;
        this.filters[name] = name === "category_id" ? Number(value) || false : value;
        return this.loadDashboard();
    }

    formatValue(value, monetary = false, perHour = false) {
        if (value == null) {
            return "—";
        }
        const options = { maximumFractionDigits: 2 };
        if (monetary) {
            options.style = "currency";
            options.currency = this.state.data.currency_name;
            if (!perHour) {
                delete options.maximumFractionDigits;
            }
        }
        return new Intl.NumberFormat("es-CL", options).format(value);
    }
}
registry.category("actions").add(
    "step_operations_ui.machinery_dashboard", MachineryDashboardDetails, { force: true }
);

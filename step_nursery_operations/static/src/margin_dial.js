/** @odoo-module **/

import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const percent = new Intl.NumberFormat("es-CL", { maximumFractionDigits: 2, minimumFractionDigits: 1 });
const angle = value => Math.max(0, Math.min(value, 100)) * 1.8 - 90;

export class NurseryMarginDial extends Component {
    static props = { ...standardFieldProps };
    static template = "step_nursery_operations.MarginDial";

    get info() {
        const data = this.props.record.data;
        const margin = data[this.props.name] || 0;
        const target = data.target_margin || 0;
        const gap = Math.round((margin - target) * 100) / 100;
        return {
            value: percent.format(margin) + " %",
            target: percent.format(target) + " %",
            baseline: percent.format(data.standard_margin || 0) + " %",
            pointer: `rotate(${angle(margin)} 100 100)`,
            marker: `rotate(${angle(target)} 100 100)`,
            arc: `${Math.max(0, Math.min(margin, 100))} 100`,
            state: margin < 0 ? "loss" : gap < 0 ? "below" : "met",
            status: margin < 0 ? _t("Venta con pérdida") : gap < 0 ? _t("Bajo la meta") : _t("Meta alcanzada"),
            difference: gap === 0 ? _t("En la meta") : (gap > 0 ? "+" : "") + percent.format(gap) + " pp",
            simulated: Boolean(data.material_id),
        };
    }
}

registry.category("fields").add("nursery_margin_dial", {
    component: NurseryMarginDial,
    supportedTypes: ["float"],
});

/** @odoo-module **/

import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { GraphModel } from "@web/views/graph/graph_model";
import { graphView } from "@web/views/graph/graph_view";

class HarvestGraphModel extends GraphModel {
    _getLineOverlayDataset() {
        const { domains, groupBy, measure } = this.metaData;
        if (domains.length !== 1 || groupBy.length !== 1
            || groupBy[0].fieldName !== "employee_id" || measure !== "kilos") {
            return super._getLineOverlayDataset();
        }
        const points = this._getProcessedDataPoints().filter(
            (point) => point.rawValues[0].employee_id
        );
        if (!points.length) {
            return null;
        }
        // Use all filtered workers, including those beyond the chart display limit.
        const mean = points.reduce((total, point) => total + point.value, 0) / points.length;
        const { labels, datasets } = this.data;
        return {
            label: _t("Promedio del período"),
            data: labels.map(() => mean),
            trueLabels: datasets[0].trueLabels,
        };
    }
}

registry.category("views").add("harvest_report_graph", {
    ...graphView,
    Model: HarvestGraphModel,
});

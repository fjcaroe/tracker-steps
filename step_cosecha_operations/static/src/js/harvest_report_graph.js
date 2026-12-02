/** @odoo-module **/

import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { GraphModel } from "@web/views/graph/graph_model";
import { GraphRenderer } from "@web/views/graph/graph_renderer";
import { graphView } from "@web/views/graph/graph_view";

class HarvestGraphModel extends GraphModel {
    getWorkerAverageDataset() {
        const { domains, groupBy, measure } = this.metaData;
        if (domains.length !== 1 || groupBy.length !== 1
            || groupBy[0].fieldName !== "employee_id" || measure !== "kilos") {
            return null;
        }
        const points = this._getProcessedDataPoints().filter(
            (point) => JSON.parse(point.identifier)[0].employee_id
        );
        const { labels, datasets } = this.data;
        if (!points.length || !datasets.length) {
            return null;
        }
        // Include all filtered workers, even if the chart only displays a subset.
        const mean = points.reduce((total, point) => total + point.value, 0) / points.length;
        return {
            label: _t("Promedio del período"),
            data: labels.map(() => mean),
            trueLabels: datasets[0].trueLabels,
        };
    }

    _getLineOverlayDataset() {
        return this.getWorkerAverageDataset() || super._getLineOverlayDataset();
    }
}

class HarvestGraphRenderer extends GraphRenderer {
    getLineChartData() {
        const data = super.getLineChartData();
        const average = this.model.getWorkerAverageDataset();
        if (!average) {
            return data;
        }
        return {
            ...data,
            datasets: [...data.datasets, {
                ...average,
                fill: false,
                borderDash: [6, 3],
                backgroundColor: "#737373",
                borderColor: "#737373",
                borderWidth: 2,
                pointRadius: 0,
            }],
        };
    }
}

registry.category("views").add("harvest_report_graph", {
    ...graphView,
    Model: HarvestGraphModel,
    Renderer: HarvestGraphRenderer,
});

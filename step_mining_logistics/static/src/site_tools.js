/** @odoo-module **/

import { Component, onWillStart, useRef, useState } from "@odoo/owl";
import { BarcodeDialog } from "@web/core/barcode/barcode_dialog";
import { isBarcodeScannerSupported } from "@web/core/barcode/barcode_video_scanner";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

class MiningSiteMap extends Component {
    static template = "step_mining_logistics.SiteMap";
    static props = ["*"];

    setup() {
        this.action = useService("action");
        const orm = useService("orm");
        onWillStart(async () => {
            this.site = await orm.call("step.mining.workspace", "load_site_map", []);
        });
    }

    open(zone) {
        return this.action.doAction(zone.action);
    }
}

class MiningScanner extends Component {
    static template = "step_mining_logistics.Scanner";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.input = useRef("barcode");
        this.hasCamera = isBarcodeScannerSupported();
        this.state = useState({ queue: [], picking: null, counts: {}, code: "", feedback: "", error: false, busy: false });
        onWillStart(async () => {
            this.state.queue = await this.orm.call("stock.picking", "mining_scan_queue", []);
            const pickingId = this.props.action.params?.pickingId;
            if (pickingId) {
                await this.load(pickingId);
            }
        });
    }

    get pending() {
        return this.state.picking?.rows.filter(row => this.state.counts[row.id] > row.counted) || [];
    }

    async select(event) {
        await this.load(Number(event.target.value));
    }

    async load(pickingId) {
        this.state.busy = true;
        this.state.feedback = "";
        this.state.picking = null;
        try {
            if (pickingId) {
                this.receive(await this.orm.call("stock.picking", "mining_scanner_details", [[pickingId]]));
            }
        } catch (error) {
            this.feedback(error.data?.message || _t("No se pudo abrir el traslado."), true);
        } finally {
            this.state.busy = false;
            requestAnimationFrame(() => this.input.el?.focus());
        }
    }

    receive(picking) {
        this.state.picking = picking;
        this.state.counts = Object.fromEntries(picking.rows.map(row => [row.id, row.counted]));
        this.state.code = "";
    }

    feedback(message, error = false) {
        this.state.feedback = message;
        this.state.error = error;
    }

    addCode(raw) {
        const code = raw.trim();
        this.state.code = "";
        if (!code || this.state.busy || !this.state.picking) {
            return;
        }
        const matching = this.state.picking.rows.filter(row => code === row.barcode || code === row.reference);
        const next = matching.find(row => row.supported && this.state.counts[row.id] < row.limit);
        if (next) {
            this.state.counts[next.id] += 1;
            this.feedback(_t("%s · %s escaneados", next.product, this.state.counts[next.id]));
        } else if (matching.some(row => !row.supported)) {
            this.feedback(_t("Use el traslado para registrar lotes, series, paquetes completos o unidades distintas."), true);
        } else {
            this.feedback(matching.length ? _t("Se alcanzó lo previsto o reservado.") : _t("El código no pertenece a este traslado."), true);
        }
        this.input.el?.focus();
    }

    submit() {
        this.addCode(this.state.code);
    }

    camera() {
        this.dialog.add(BarcodeDialog, {
            facingMode: "environment",
            onResult: code => this.addCode(code),
            onError: () => this.feedback(_t("No se pudo iniciar la cámara. Puedes escribir el código o usar un lector USB/Bluetooth."), true),
        });
    }

    undo(row) {
        this.state.counts[row.id] = Math.max(row.counted, this.state.counts[row.id] - 1);
    }

    discard() {
        this.receive(this.state.picking);
        this.feedback(_t("Se descartaron las lecturas sin guardar."));
    }

    async save() {
        if (!this.pending.length || this.state.busy) {
            return;
        }
        const { id, version } = this.state.picking;
        const rows = this.pending.map(row => [row.id, this.state.counts[row.id]]);
        this.state.busy = true;
        try {
            this.receive(await this.orm.call("stock.picking", "mining_apply_scan", [[id], version, rows]));
            this.feedback(_t("Conteo guardado. Abra el traslado para revisar y validar."));
        } catch (error) {
            this.feedback(error.data?.message || _t("No se pudo guardar el conteo."), true);
        } finally {
            this.state.busy = false;
        }
    }

    openPicking() {
        if (!this.pending.length) {
            return this.action.doAction({
                type: "ir.actions.act_window", res_model: "stock.picking",
                res_id: this.state.picking.id, views: [[false, "form"]],
            });
        }
    }
}

registry.category("actions").add("step_mining_logistics.site_map", MiningSiteMap);
registry.category("actions").add("step_mining_logistics.scanner", MiningScanner);

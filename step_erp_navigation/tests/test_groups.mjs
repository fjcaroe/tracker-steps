import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { test } from "node:test";

const code = readFileSync(new URL("../static/src/navigation/groups.js", import.meta.url), "utf8");
const {groupApps} = await import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);

const app = (id, xmlid) => ({id, xmlid, label: xmlid});
const apps = [
    app(1, "step_management_costs.menu_management_root"),
    app(2, "step_nursery_operations.menu_nursery_root"),
    app(3, "step_export.menu_step_export_root"),
    app(4, "stock.menu_stock_root"),
    app(5, "residual.menu_root"),
    app(6, "base.menu_administration"),
    app(7, "stock_barcode.stock_barcode_menu"),
];
const entries = groups => groups.flatMap(group => group.modules.flatMap(module => module.apps));

test("all user-visible applications remain reachable exactly once", () => {
    for (const profile of ["agriculture", "greenhouse", "export"]) {
        const found = entries(groupApps(profile, apps));
        assert.deepEqual(found.map(x => x.id).sort(), apps.map(x => x.id).sort());
    }
});
test("industry-specific group order and fallback", () => {
    assert.equal(groupApps("agriculture", apps)[0].label, "Operación agrícola");
    assert.equal(groupApps("greenhouse", apps)[0].label, "Operación");
    assert.deepEqual(groupApps("export", apps).slice(0, 2).map(g => g.label), ["Exportación agrícola", "Operación agrícola"]);
    assert.equal(groupApps("export", apps).at(-1).label, "Otras aplicaciones");
    assert.deepEqual(groupApps(undefined, apps), []);
});
test("missing and restricted apps are not recreated from configuration", () => {
    const groups = groupApps("export", [apps[3]]);
    assert.deepEqual(entries(groups), [apps[3]]);
    assert.equal(groups[0].label, "Operación agrícola");
    assert.deepEqual(groupApps("greenhouse", []), []);
});

/** Check the installed EcoPlantas views as its reviewer. The session is passed on stdin. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

async function main() {
    const request = JSON.parse(fs.readFileSync(0, "utf8"));
    const [executablePath, output] = process.argv.slice(2);
    assert(path.isAbsolute(output));
    assert(/^(?:LAB_TAREAS|ECOPLANTAS_DEV_QA_ui[a-f0-9]{8})$/.test(request.database));
    assert(/^\/odoo\/action-\d+\?cids=\d+$/.test(request.path));
    const origin = new URL(request.origin);
    assert(origin.hostname === "127.0.0.1" || origin.hostname === "desarrollo.stepsapp.cl");
    fs.mkdirSync(output, { recursive: true });
    const browser = await chromium.launch({ executablePath, headless: true });
    const page = await browser.newPage({ viewport: { width: 1366, height: 930 } });
    page.setDefaultTimeout(65000);
    await page.context().addCookies([{ name: "session_id", value: request.session_id, url: origin.href, httpOnly: true }]);
    const errors = [];
    const passed = [];
    page.on("pageerror", error => errors.push(error.message));
    const overview = page.locator(".o_step_nursery_overview");
    const rows = () => page.locator(".o_list_view .o_data_row");
    const open = async () => {
        await page.goto(new URL(request.path, origin).href, { waitUntil: "domcontentloaded", timeout: 120000 });
        await overview.waitFor({ timeout: 120000 });
        await rows().first().waitFor();
    };
    const save = name => page.screenshot({ path: path.join(output, name + ".png") });
    const shortcut = name => overview.getByRole("button", { name, exact: true });
    const proof = path.join(output, "browser-proof.json");
    try {
        if (request.cycle_path) {
            assert(/^\/odoo\/action-\d+\?cids=\d+$/.test(request.cycle_path));
            await page.goto(new URL(request.cycle_path, origin).href,
                { waitUntil: "domcontentloaded", timeout: 120000 });
            const info = await page.request.post(new URL("/web/session/get_session_info", origin).href,
                { data: { jsonrpc: "2.0", method: "call", params: {}, id: 1 } });
            assert.equal((await info.json()).result.db, request.database);
            await rows().filter({ hasText: "Almácigo Lechuga 128" }).click();
            await page.getByRole("tab", { name: "Etapas de la receta" }).click();
            const stages = page.locator('.o_field_widget[name="operation_ids"]');
            const daysHeader = stages.locator('th[data-name="step_nursery_days"]');
            await daysHeader.waitFor();
            assert.match(await daysHeader.innerText(), /Días/);
            await stages.locator(".o_data_row").filter({ hasText: "Preparación de sustrato" }).click();
            const dialog = page.getByRole("dialog").last();
            const days = dialog.locator('.o_field_widget[name="step_nursery_days"] input');
            await days.waitFor();
            assert(await days.isEditable());
            await dialog.locator('.o_field_widget[name="time_cycle_manual"]').waitFor();
            await save("dias-de-la-etapa");
            await dialog.getByRole("button", { name: "Descartar", exact: true }).click();
            passed.push("cycle_stage");
            assert.deepEqual(errors, []);
            fs.writeFileSync(proof, JSON.stringify({ target: request.database, route: request.cycle_path, passed }, null, 2));
            console.log("ECOPLANTAS_NURSERY_BROWSER_OK", passed.join(", "));
            return;
        }

        await open();
        const info = await page.request.post(new URL("/web/session/get_session_info", origin).href,
            { data: { jsonrpc: "2.0", method: "call", params: {}, id: 1 } });
        assert.equal((await info.json()).result.db, request.database);
        assert.equal(await overview.locator("h1").innerText(), "Planes de siembra");
        assert.match(await overview.locator(".o_step_nursery_heading_copy").innerText(), /EcoPlantas/);
        assert.equal(await overview.locator(".o_step_nursery_numbers dd").count(), 3);
        assert.equal(await overview.locator("img").evaluate(img => img.complete && img.naturalWidth === 128), true);
        assert.equal(await overview.locator(".o_step_nursery_heading").evaluate(node => getComputedStyle(node).backgroundColor),
            "rgb(23, 63, 51)");
        passed.push("overview");
        await save("planes-de-siembra");

        const response = await page.request.get(new URL("/web/webclient/load_menus/ecoplantas-review", origin).href);
        const menus = Object.values(await response.json());
        const icons = ["step_nursery_operations.menu_nursery_root", "step_ecoplantas_greenhouse.menu_greenhouse"].map(xmlid => {
            const menu = menus.find(item => item.xmlid === xmlid);
            const data = menu?.webIconData || menu?.web_icon_data;
            assert(data && data.replace(/^data:image\/png;base64,/, "").startsWith("iVBOR"), xmlid);
            return data;
        });
        assert.notEqual(icons[0], icons[1]);
        passed.push("icons");

        const input = page.locator(".o_searchview_input");
        await input.fill("MRP10000");
        await page.locator(".o_searchview_autocomplete .o_menu_item").filter({ hasText: /Pedido/ }).first().click();
        await page.waitForFunction(() => document.querySelectorAll(".o_list_view .o_data_row").length === 1);
        passed.push("search");
        await rows().first().click();
        const form = page.locator(".o_step_nursery_plan_form");
        await form.locator(".o_step_nursery_form_metrics").waitFor();
        assert.match(await form.locator(".o_step_nursery_draft_hint").innerText(), /Confirma el pedido/);
        assert.match(await form.locator('.o_field_widget[name="tray_count"]').innerText(), /10[.\s,]?000/);
        await form.getByRole("tab", { name: "Ocupación" }).click();
        await form.locator('.o_field_widget[name="chamber_id"]').waitFor();
        passed.push("form");
        await save("detalle-de-siembra");

        for (const [name, model, key] of [
            ["Ocupación", "step.nursery.slot", "occupancy"],
            ["Bandejas prestadas", "step.nursery.tray.loan", "loans"],
            ["Existencias de bandejas", "stock.quant", "stock"],
        ]) {
            await open();
            const [view] = await Promise.all([
                page.waitForResponse(response => response.url().endsWith(`/${model}/get_views`)),
                shortcut(name).click(),
            ]);
            assert((await view.json()).result.views.list.arch.startsWith("<list"));
            await overview.waitFor({ state: "hidden" });
            await page.locator(".o_list_view").waitFor();
            passed.push(key);
        }
        await open();
        await shortcut("Invernadero").click();
        const greenhouse = page.locator(".o_ecoplantas_dashboard");
        await greenhouse.waitFor();
        await save("invernadero");
        await greenhouse.getByRole("button", { name: "Planes de siembra" }).click();
        await overview.waitFor();
        passed.push("greenhouse");

        await page.setViewportSize({ width: 390, height: 844 });
        await open();
        assert(await overview.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
        await shortcut("Bandejas prestadas").waitFor();
        await save("planes-de-siembra-movil");
        passed.push("mobile");
        assert.deepEqual(errors, []);
        fs.writeFileSync(proof, JSON.stringify({ target: request.database, route: request.path, passed }, null, 2));
        console.log("ECOPLANTAS_NURSERY_BROWSER_OK", passed.join(", "));
    } catch (error) {
        await save("diagnostic").catch(() => {});
        console.error(JSON.stringify({ passed, message: error.message, errors, url: page.url() }));
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const { chromium } = require(process.env.STEPS_PLAYWRIGHT || "playwright");
const access = JSON.parse(fs.readFileSync(0, "utf8").replace(/^\uFEFF/, ""));
const [origin, scenarioPath, commit, mode, output] = process.argv.slice(2);
const scenario = JSON.parse(fs.readFileSync(scenarioPath, "utf8").replace(/^\uFEFF/, ""));
const database = mode === "qa" ? scenario.database : "MINERIA_T288";
const widths = [1440, 390];

async function readField(page, name) {
    const field = page.locator(`.o_field_widget[name=${name}]`).first();
    await field.waitFor();
    return field.evaluate(widget => widget.querySelector("input")?.value || widget.innerText.trim());
}

async function verify() {
    const browser = await chromium.launch({ executablePath: process.env.STEPS_CHROME || undefined });
    const pageErrors = [];
    try {
        for (const width of widths) {
            const page = await browser.newPage({ viewport: { width, height: 900 } });
            page.setDefaultTimeout(35000);
            page.setDefaultNavigationTimeout(90000);
            page.on("pageerror", error => pageErrors.push(error.message));
            const visit = route => page.goto(origin + route, { waitUntil: "domcontentloaded" });
            const capture = section => page.screenshot({ path: path.join(output, `${mode}-${width}-${section}.png`) });

            await visit("/web/login");
            await page.locator("input[name=login]").fill(access.login);
            await page.locator("input[name=password]").fill(access.password);
            await page.locator("button[type=submit]").first().click({ noWaitAfter: true });
            await page.locator(".o_main_navbar").waitFor({ timeout: 90000 });
            const session = await page.evaluate(async () => {
                const response = await fetch("/web/session/get_session_info", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: {}, id: 1 }),
                });
                return (await response.json()).result;
            });
            assert.equal(session.db, database);
            assert.notEqual(session.server_version_info[5], "e");

            const menus = await page.evaluate(async () =>
                Object.values(await (await fetch("/web/webclient/load_menus/t290")).json()));
            const miningMenu = menus.find(menu => menu.xmlid === "step_mining_inventory_policy.menu_mining_inventory_policy");
            const stockMenu = menus.find(menu => menu.xmlid === "step_inventory_policy.menu_inventory_policy");
            assert(miningMenu?.actionID && miningMenu.actionID === stockMenu?.actionID);
            assert.equal(miningMenu.actionPath, "politica-inventario");

            await visit("/odoo/operacion-minera");
            await page.getByRole("heading", { name: "Operación minera", exact: true }).waitFor();
            if (width === 1440) {
                await page.locator('[data-menu-xmlid="step_mining_inventory_policy.menu_mining_inventory_policy"]').waitFor();
            }
            await page.getByRole("button", { name: "Política de inventario", exact: true }).click();
            const filter = scenario.examples["000-T288-01"];
            const helmet = scenario.examples["EPP-DEMO-T289"];
            const records = width === 1440 ? page.getByRole("row") : page.locator(".o_kanban_record");
            const filterRow = records.filter({ hasText: filter.name });
            const helmetRow = records.filter({ hasText: helmet.name });
            await filterRow.waitFor();
            await helmetRow.waitFor();
            assert.match(await filterRow.innerText(), /Crítica/);
            assert.match(await helmetRow.innerText(), /Esencial/);
            await capture("lista");

            if (width === 1440) {
                await page.locator(".o_searchview_dropdown_toggler").click();
                await page.locator(".o_filter_menu").getByText("Por reponer", { exact: true }).click();
                await helmetRow.waitFor({ state: "detached" });
                await page.keyboard.press("Escape");
            }
            await filterRow.getByText(filter.name, { exact: false }).click();
            await page.getByText("Producto y bodega", { exact: true }).waitFor();
            await page.getByText("Umbrales y cantidades", { exact: true }).waitFor();
            assert.match(await readField(page, "product_id"), /Filtro piloto/);
            assert.equal(Number((await readField(page, "product_min_qty")).replace(",", ".")), filter.minimum);
            assert.equal(Number((await readField(page, "product_max_qty")).replace(",", ".")), filter.maximum);
            assert.match(await readField(page, "trigger"), /Manual/);
            assert.equal(await page.getByRole("button", { name: "Solicitar reposición" }).count(), 0);
            assert.equal(await page.getByRole("button", { name: "Ver informe de pronóstico" }).count(), 1);
            await capture("formulario");
            await page.close();
        }
        assert.deepEqual(pageErrors, []);
        console.log(JSON.stringify({ commit, database, passed: true, widths }));
    } finally {
        await browser.close();
    }
}

verify().catch(error => {
    console.error(error.message.replaceAll(access.login, "[oculto]").replaceAll(access.password, "[oculto]"));
    process.exitCode = 1;
});

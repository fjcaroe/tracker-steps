const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const { chromium } = require(process.env.STEPS_PLAYWRIGHT || "playwright");
const access = JSON.parse(fs.readFileSync(0, "utf8").replace(/^\uFEFF/, ""));
const [origin, scenarioPath, commit, mode, output] = process.argv.slice(2);
const scenario = JSON.parse(fs.readFileSync(scenarioPath, "utf8").replace(/^\uFEFF/, ""));
const database = mode === "qa" ? scenario.database : "MINERIA_T288";
const forms = {
    empleados: ".o_field_widget[name=name]",
    flota: ".o_field_widget[name=es_maquina]",
    guia: ".o_field_widget[name=external_folio]",
    epp: ".o_field_widget[name=mining_ppe_employee_id]",
};

async function field(page, name) {
    const widget = page.locator(forms[name]).first();
    try {
        await widget.waitFor();
    } catch (error) {
        await page.screenshot({ path: path.join(output, mode + "-diagnostico-" + name + ".png") });
        console.error(page.url(), await page.getByRole("tab").allTextContents());
        throw error;
    }
    return widget;
}

async function verify() {
    const browser = await chromium.launch({
        executablePath: process.env.STEPS_CHROME || undefined,
    });
    const errors = [];
    let siteTools = false;
    try {
        for (const width of [1440, 390]) {
            const page = await browser.newPage({ viewport: { width, height: 900 } });
            page.setDefaultTimeout(35000);
            page.setDefaultNavigationTimeout(90000);
            page.on("pageerror", error => errors.push(error.message));
            const visit = route => page.goto(origin + route, { waitUntil: "domcontentloaded" });
            const capture = key => page.screenshot({ path: path.join(output, `${mode}-${width}-${key}.png`) });
            await visit("/web/login");
            await page.locator("input[name=login]").fill(access.login);
            await page.locator("input[name=password]").fill(access.password);
            await page.locator("button[type=submit]").first().click({ noWaitAfter: true });
            await page.locator(".o_main_navbar").waitFor({ timeout: 90000 });
            await visit("/odoo/operacion-minera");
            await page.getByRole("heading", { name: "Operación minera", exact: true }).waitFor();
            const site = page.locator(".o_steps_mining_site_links");
            if (await site.count()) {
                for (const tool of ["Mapa de faena", "Lector de repuestos"]) {
                    await site.locator("button").filter({ hasText: tool }).click();
                    await page.getByRole("heading", { name: tool, exact: true }).waitFor();
                    await visit("/odoo/operacion-minera");
                    await page.getByRole("heading", { name: "Operación minera", exact: true }).waitFor();
                }
                siteTools = true;
            }
            const info = await page.evaluate(async () => {
                const response = await fetch("/web/session/get_session_info", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: {}, id: 1 }),
                });
                return (await response.json()).result;
            });
            assert.equal(info.db, database);
            assert.notEqual(info.server_version_info[5], "e");
            const menu = await page.evaluate(async () =>
                Object.values(await (await fetch("/web/webclient/load_menus/t289")).json()));
            const findMenu = name => {
                const result = menu.find(item => item.xmlid === scenario.menus[name]);
                assert(result && result.actionID, "Menu is missing: " + name);
                return result.actionPath || "action-" + result.actionID;
            };
            Object.keys(scenario.menus).forEach(findMenu);
            for (const name of ["empleados", "flota", "guia"]) {
                await visit("/odoo/" + findMenu(name) + "/" + scenario.records[name]);
                if (name === "flota") {
                    const vehicleTab = page.getByRole("tab", { name: /^(Veh.culo|Vehicle)$/i });
                    if (await vehicleTab.count()) await vehicleTab.first().click();
                }
                await field(page, name);
                if (name === "empleados") {
                    await page.getByText(/Agr[ií]cola/).first().click();
                    await page.locator(".o_field_widget[name=is_propio]").waitFor();
                }
                if (name === "guia") {
                    const plate = page.locator(".o_field_widget[name=truck_plate]").first();
                    assert.match(await plate.evaluate(widget =>
                        widget.querySelector("input")?.value || widget.innerText), /PILOTO-T289/);
                }
                await capture(name);
            }
            await visit("/odoo/" + findMenu("proteccion"));
            await page.getByRole("heading", { name: "Centro de Protección Laboral" }).waitFor();
            assert.equal(await page.getByRole("button", { name: /Registrar accidente|Gestión Ley Karin/ }).count(), 0);
            await capture("proteccion");
            await page.locator(".o_step_labor_actions button").filter({ hasText: "Entrega EPP" }).click();
            const row = page.locator(".o_data_row").first();
            await row.waitFor();
            await row.click();
            const employee = await field(page, "epp");
            const employeeName = await employee.evaluate(widget =>
                widget.querySelector("input")?.value || widget.innerText);
            assert.match(employeeName, /Trabajadora piloto T289/);
            await page.locator(".o_field_widget[name=mining_ppe_reason]").waitFor();
            await capture("epp");
            await page.close();
        }
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({ commit, database, screens: Object.keys(scenario.menus), siteTools, viewports: [1440, 390] }));
    } finally {
        await browser.close();
    }
}

verify().catch(error => {
    console.error(error.message.replaceAll(access.login, "[oculto]").replaceAll(access.password, "[oculto]"));
    process.exitCode = 1;
});

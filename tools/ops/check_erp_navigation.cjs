/** Browser certification of T382 in a private copy and in Desarrollo. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright");

async function main() {
    const request = JSON.parse(fs.readFileSync(0, "utf8"));
    const [executablePath, output, port, mode] = process.argv.slice(2);
    const origin = port ? `http://127.0.0.1:${port}` : request.origin;
    assert(port ? request.target.startsWith("ECOPLANTAS_DEV_QA_er") : request.target === "LAB_TAREAS");
    assert(port || origin === "https://desarrollo.stepsapp.cl");
    fs.mkdirSync(output, {recursive: true});
    const browser = await chromium.launch({executablePath, headless: true});
    const context = await browser.newContext({viewport: {width: 1440, height: 940}, serviceWorkers: "block"});
    const page = await context.newPage();
    page.setDefaultTimeout(180000);
    const errors = [];
    const passed = [];
    page.on("pageerror", err => errors.push(err.message));
    const home = page.locator(".o_steps_erp_home");
    await context.addCookies([{name: "session_id", value: request.session_id, url: origin, httpOnly: true}]);

    const open = async (company, label) => {
        await context.addCookies([{name: "cids", value: String(company), url: origin}]);
        await page.goto(`${origin}/odoo?cids=${company}`, {waitUntil: "domcontentloaded", timeout: 240000});
        await home.getByRole("heading", {name: label, exact: true}).waitFor({timeout: 180000});
        await home.locator(".o_steps_erp_photo").evaluate(img => img.decode());
        assert.equal(await home.evaluate(el => getComputedStyle(el).display), "grid", "ERP stylesheet did not compile");
        assert(!(await page.getByText("Error de estilo", {exact: true}).isVisible()));
        assert(await home.locator("summary").count() >= 2);
    };
    const shot = async name => page.screenshot({path: path.join(output, name + ".png")});
    const openModule = async (name, selector) => {
        await home.getByRole("link", {name, exact: true}).click();
        await home.waitFor({state: "hidden"});
        await page.locator(".o_main_navbar").waitFor();
        await page.locator(selector).waitFor({timeout: 90000});
        assert.equal(await page.locator(".o_error_dialog").count(), 0);
    };
    const switchModule = async (name, selector) => {
        await page.getByRole("button", {name: "Menú ERP", exact: true}).click();
        const menu = page.locator(".o_steps_erp_navbar_list");
        await menu.waitFor();
        assert(await menu.locator(".o_steps_erp_navbar_group").count() >= 2);
        await menu.getByText(name, {exact: true}).click();
        await page.locator(selector).waitFor({timeout: 90000});
        await menu.waitFor({state: "hidden"});
        assert.equal(await page.locator(".o_error_dialog").count(), 0);
    };
    const rpc = (model, method, args, kwargs) => page.evaluate(async ({model, method, args, kwargs}) => {
        const response = await fetch(`/web/dataset/call_kw/${model}/${method}`, {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({jsonrpc: "2.0", method: "call", id: 1, params: {model, method, args, kwargs}}),
        });
        const result = await response.json();
        if (result.error) throw Error(result.error.message);
        return result.result;
    }, {model, method, args, kwargs});
    const companyForm = async () => {
        const refs = await rpc("ir.model.data", "search_read", [[
            ["module", "=", "base"], ["name", "=", "action_res_company_form"],
        ]], {fields: ["res_id"]});
        assert.equal(refs.length, 1);
        await page.goto(`${origin}/odoo/action-${refs[0].res_id}/1?cids=1`, {waitUntil: "domcontentloaded"});
        const field = page.locator(".o_form_view [name='steps_erp_profile'] select");
        await field.waitFor();
        return field;
    };
    const changeProfile = async profile => {
        const field = await companyForm();
        await field.selectOption(JSON.stringify(profile));
        const save = page.waitForResponse(response => response.url().includes("/web/dataset/call_kw/res.company/web_save"));
        await page.locator(".o_form_button_save").click();
        const result = await (await save).json();
        assert(!result.error);
    };
    try {
        await open(1, "Gestión agrícola");
        await shot("agriculture");
        await openModule("Gestión y costos", ".o_mgmt_hero");
        passed.push("agriculture", "native_menu");
        await switchModule("Inventario", ".o_stock_kanban");
        await page.getByRole("button", {name: "Menú ERP", exact: true}).click();
        await page.locator(".o_steps_erp_navbar_list").waitFor();
        await shot("navbar-switcher");
        await page.locator(".o_steps_erp_navbar_list").getByText("Gestión y costos", {exact: true}).click();
        await page.locator(".o_mgmt_hero").waitFor({timeout: 90000});
        passed.push("persistent_switcher");
        if (mode === "switcher") {
            await page.setViewportSize({width: 390, height: 844});
            await page.getByRole("button", {name: "Menú ERP", exact: true}).click();
            const mobile = page.locator(".o_steps_erp_navbar_list");
            await mobile.waitFor();
            assert(await mobile.evaluate(el => el.getBoundingClientRect().right <= window.innerWidth + 2));
            await shot("navbar-mobile");
            await mobile.getByText("Inicio ERP", {exact: true}).click();
            await home.getByRole("heading", {name: "Gestión agrícola", exact: true}).waitFor();
            assert(await home.evaluate(el => el.scrollWidth <= el.clientWidth + 2));
            await shot("mobile-home");
            passed.push("responsive", "home_return");
            assert.deepEqual(errors, []);
            const proof = {target: request.target, passed, mode};
            fs.writeFileSync(path.join(output, "browser-proof.json"), JSON.stringify(proof));
            console.log(JSON.stringify(proof));
            return;
        }
        await open(527, "Gestión de invernadero");
        await shot("greenhouse");
        await openModule("Invernadero", ".o_ecoplantas_dashboard");
        passed.push("greenhouse");
        await open(1, "Gestión agrícola");
        const field = await companyForm();
        assert.equal(JSON.parse(await field.inputValue()), "agriculture");
        passed.push("company_form");
        if (port) {
            await changeProfile("export");
            await open(1, "Exportación y gestión agrícola");
            await shot("export");
            await openModule("Exportaciones", ".o_steps_export_dashboard");
            await changeProfile("agriculture");
            passed.push("export");
        }
        await open(1, "Gestión agrícola");
        await page.setViewportSize({width: 390, height: 844});
        assert(await home.evaluate(el => el.scrollWidth <= el.clientWidth + 2));
        await shot("mobile");
        await page.getByRole("button", {name: "Menú ERP", exact: true}).click();
        const mobileMenu = page.locator(".o_steps_erp_navbar_list");
        await mobileMenu.waitFor();
        assert(await mobileMenu.evaluate(el => el.getBoundingClientRect().right <= window.innerWidth + 2));
        await shot("navbar-mobile");
        passed.push("responsive");
        assert.deepEqual(errors, []);
        const proof = {target: request.target, passed};
        fs.writeFileSync(path.join(output, "browser-proof.json"), JSON.stringify(proof));
        console.log(JSON.stringify(proof));
    } catch (error) {
        await shot("failure").catch(() => {});
        console.error("Page errors:", JSON.stringify(errors));
        throw error;
    } finally {
        await browser.close();
    }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });

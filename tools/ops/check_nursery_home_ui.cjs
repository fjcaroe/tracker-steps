/** Browser verification through a temporary existing reviewer session. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

async function main() {
    const request = JSON.parse(fs.readFileSync(0, "utf8"));
    const [executablePath, output, localPort] = process.argv.slice(2);
    assert(path.isAbsolute(output));
    const origin = localPort ? `http://127.0.0.1:${localPort}` : request.origin;
    assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) || origin === "https://desarrollo.stepsapp.cl");
    fs.mkdirSync(output, { recursive: true });
    const browser = await chromium.launch({ executablePath, headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 940 } });
    page.setDefaultTimeout(65000);
    await page.context().addCookies([{ name: "session_id", value: request.session_id, url: origin, httpOnly: true }]);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    const home = page.locator(".o_step_nursery_home");
    const open = async () => {
        await page.goto(new URL(request.path, origin).href, { waitUntil: "domcontentloaded", timeout: 120000 });
        await home.waitFor({ timeout: 120000 });
    };
    const showOperations = async () => {
        await home.getByRole("button", { name: "Vista operacional", exact: true }).click();
        await home.getByRole("heading", { name: "Órdenes de fabricación", exact: true }).waitFor();
    };
    try {
        await open();
        assert.equal(await home.getByRole("heading", { level: 1 }).innerText(), "Operación de vivero");
        await home.locator(".o_step_nursery_exec_metrics article").first().waitFor();
        assert.equal(await home.locator(".o_step_nursery_exec_metrics article").count(), 4);
        assert(await home.getByRole("heading", { name: "Ventas presupuestadas", exact: true }).isVisible());
        assert(await home.getByRole("heading", { name: "Ventas", exact: true }).isVisible());
        assert(await home.getByRole("heading", { name: "Costos", exact: true }).isVisible());
        const filter = home.locator(".o_step_nursery_exec_filters");
        assert.equal(await filter.locator("select").count(), 1);
        const options = await filter.locator("select option").allTextContents();
        assert(options.length > 1);
        await filter.locator("select").selectOption({ index: 1 });
        await Promise.all([
            page.waitForResponse(response => response.url().includes("/get_executive_overview") && response.ok()),
            filter.getByRole("button", { name: "Aplicar", exact: true }).click(),
        ]);
        await home.getByRole("heading", { name: "Ventas", exact: true }).waitFor();
        await page.waitForFunction(() => !document.querySelector(".o_step_nursery_exec_filters button")?.disabled);
        const selectedRows = home.locator(".o_step_nursery_dashboard_table").first().locator("tbody tr th");
        for (const name of await selectedRows.allTextContents()) {
            assert.equal(name, options[1]);
        }
        await filter.locator("select").selectOption("");
        await Promise.all([
            page.waitForResponse(response => response.url().includes("/get_executive_overview") && response.ok()),
            filter.getByRole("button", { name: "Aplicar", exact: true }).click(),
        ]);
        await home.getByRole("heading", { name: "Costos", exact: true }).waitFor();
        await page.waitForFunction(() => !document.querySelector(".o_step_nursery_exec_filters button")?.disabled);
        await page.screenshot({ path: path.join(output, "resumen-ejecutivo.png") });
        await showOperations();
        assert(await filter.locator("select").isVisible());
        assert.equal(await filter.locator('input[type="date"]').count(), 2);
        const moTable = home.locator(".o_step_nursery_dashboard_table");
        assert(await moTable.getByText("% variación", { exact: true }).isVisible());
        assert(await moTable.getByText("Costo St MO", { exact: true }).isVisible());
        const moLink = moTable.locator("tbody button").first();
        if (await moLink.count()) {
            const reference = await moLink.innerText();
            await moLink.click();
            await page.locator(".o_form_view").waitFor();
            assert((await page.locator(".o_form_view").innerText()).includes(reference));
            await open();
            await showOperations();
        }
        assert.equal(await home.locator(".o_step_nursery_home_hero").evaluate(el => getComputedStyle(el).backgroundColor), "rgb(23, 63, 51)");
        assert.equal(await home.locator(".o_step_nursery_home_grid").evaluate(el => getComputedStyle(el).display), "grid");
        assert.equal(await page.locator("css_error_message").count(), 0);
        assert(await home.getByRole("heading", { name: "Planificación", exact: true }).isVisible());
        assert(await home.getByRole("heading", { name: "Operaciones", exact: true }).isVisible());
        assert(await home.getByRole("button", { name: /Planes de siembra$/ }).isVisible());
        await page.screenshot({ path: path.join(output, "inicio-vivero.png") });
        await home.getByRole("button", { name: "Seguimiento de producción", exact: true }).click();
        await page.locator('.o_list_view th[data-name="step_nursery_current_workorder_id"]').waitFor();
        await page.screenshot({ path: path.join(output, "seguimiento-produccion.png") });
        await open();
        await showOperations();
        await home.getByRole("button", { name: /Necesidades de compra$/ }).click();
        await page.getByRole("button", { name: "Calcular", exact: true }).click();
        await page.locator('.o_list_view th[data-name="purchase_qty"]').waitFor();
        await page.screenshot({ path: path.join(output, "necesidades-compra.png") });
        await open();
        await showOperations();
        await home.getByRole("button", { name: "Mermas por etapa", exact: true }).click();
        await page.getByRole("button", { name: "Consultar", exact: true }).click();
        await page.locator('.o_list_view th[data-name="standard_loss_cost"]').waitFor();
        await page.screenshot({ path: path.join(output, "mermas-por-etapa.png") });
        await open();
        await showOperations();
        await home.getByRole("button", { name: /Programa de ventas$/ }).click();
        await page.locator('.o_list_view th[data-name="series_code"]').waitFor();
        await page.locator(".o_list_view .o_list_button_add, .o_control_panel .o_list_button_add").first().click();
        await page.locator('.o_form_view .o_field_widget[name="generic"]').waitFor();
        assert(await page.locator('.o_form_view .o_field_widget[name="species_id"]').isVisible());
        assert(await page.locator('.o_form_view .o_field_widget[name="program_type"]').isVisible());
        assert(await page.getByRole("button", { name: "Agregar producto y semanas", exact: true }).isVisible());
        await page.screenshot({path: path.join(output, "programa-ventas.png")});
        await open();
        await showOperations();
        await home.getByRole("button", { name: /Informe programa de ventas$/ }).click();
        await page.locator('.o_gantt_view, .o_gantt_renderer').first().waitFor();
        await page.screenshot({path: path.join(output, "informe-programa-ventas.png")});
        await open();
        await showOperations();
        await home.getByRole("button", { name: "Naves o mesones", exact: true }).click();
        await page.locator(".o_list_view .o_data_row").filter({hasText: "Invernadero 1"}).first().click();
        await page.getByRole("tab", { name: "Ubicaciones", exact: true }).click();
        const sectorGrid = page.locator('.o_field_widget[name="child_ids"]');
        await sectorGrid.locator('th[data-name="step_nursery_sector_number"]').waitFor();
        for (const field of ["barcode", "name", "step_nursery_area_m2", "step_nursery_tray_capacity"]) {
            assert(await sectorGrid.locator(`th[data-name="${field}"]`).isVisible());
        }
        await page.screenshot({path: path.join(output, "ubicaciones-naves.png")});
        await open();
        await showOperations();
        await home.getByRole("button", { name: /Planes de siembra$/ }).click();
        await page.locator(".o_step_nursery_overview").waitFor();
        await page.locator(".o_list_view .o_data_row").first().waitFor();
        await page.locator(".o_list_view .o_data_row").first().click();
        await page.getByRole("tab", { name: "Ocupación", exact: true }).click();
        await page.locator('.o_field_widget[name="bench_id"]').first().waitFor({state: "attached"});
        assert(await page.locator('.o_field_widget[name="slot_ids"] th[data-name="bench_id"]').isVisible());
        await page.screenshot({ path: path.join(output, "mesones-vivero.png") });
        await page.setViewportSize({ width: 390, height: 844 });
        await open();
        await home.getByRole("heading", { name: "Costos", exact: true }).waitFor();
        assert(await home.evaluate(el => el.scrollWidth <= el.clientWidth + 2));
        await page.screenshot({ path: path.join(output, "inicio-vivero-movil.png"), fullPage: true });
        assert.deepEqual(errors, []);
        fs.writeFileSync(path.join(output, "home-browser-proof.json"), JSON.stringify({
            target: request.database,
            passed: ["home_menu", "bench_form", "home_browser", "home_navigation", "home_mobile", "executive_home", "production_progress", "purchase_requirements", "loss_report", "location_sectors", "sales_program", "home_dashboard"],
        }));
        console.log("NURSERY_HOME_BROWSER_OK");
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });

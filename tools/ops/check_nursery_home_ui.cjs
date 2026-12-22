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
        await page.goto(new URL(request.path, origin).href, { waitUntil: "domcontentloaded", timeout: 180000 });
        await home.waitFor({ timeout: 180000 });
    };
    const showOperations = async () => {
        await home.getByRole("button", { name: "Vista operacional", exact: true }).click();
        await home.getByRole("heading", { name: "Órdenes de fabricación", exact: true }).waitFor();
    };
    const passed = [];
    const press = (parent, name) => parent.getByRole("button", { name, exact: true }).click();
    const checkWidth = async target => assert(await target.evaluate(el => el.scrollWidth <= el.clientWidth + 2));
    const shot = async name => {
        await page.evaluate(() => document.fonts.ready);
        await page.screenshot({ path: path.join(output, name + ".png") });
    };
    const checkGreenhouseNavigation = async guide => {
        const mode = guide.locator(".eco-switch");
        const active = name => mode.getByRole("button", { name, exact: true, pressed: true }).waitFor();
        const checkSupport = async () => {
            const links = guide.locator(".eco-support a");
            assert.equal(await links.count(), 2);
            for (const [label, route] of [["Solicitar soporte", "/soporte/nueva-solicitud"], ["Mis tickets", "/my/tickets"]]) {
                const link = links.filter({ hasText: label });
                assert(await link.isVisible());
                assert.equal(await link.getAttribute("href"), "https://soporte.stepsapp.cl" + route);
                assert.equal(await link.getAttribute("target"), "_blank");
                const rel = (await link.getAttribute("rel") || "").split(/\s+/);
                assert(rel.includes("noopener") && rel.includes("noreferrer"));
            }
        };
        await active("Por proceso");
        await guide.locator(".eco-identity img").evaluate(async img => {
            await img.decode();
            if (img.naturalWidth < 32) throw new Error("Missing greenhouse mark");
        });
        assert((await guide.locator(".eco-identity").innerText()).includes("Steps"));
        await guide.locator(".eco-processes button").first().waitFor();
        await checkSupport();
        await press(mode, "Por módulos");
        await active("Por módulos");
        const apps = guide.locator(".eco-apps button > span:last-child");
        await apps.first().waitFor();
        const names = await apps.allTextContents();
        await guide.locator('.eco-apps img[src$=".image_purchase_mark"]').evaluate(async img => {
            img.loading = "eager";
            await img.decode();
            if (!img.naturalWidth) throw new Error("Missing purchase mark");
        });
        await checkSupport();
        await checkWidth(guide);
        await shot("invernadero-modulos");
        const search = guide.locator(".eco-search input");
        await search.fill("invernadero");
        await page.waitForFunction(() => {
            const titles = [...document.querySelectorAll(".eco-apps button > span:last-child")];
            return titles.length && titles.every(el => /invernadero/i.test(el.textContent));
        });
        await search.fill("");
        await page.waitForFunction(count => document.querySelectorAll(".eco-apps button").length === count, names.length);
        await press(mode, "Por proceso");
        await active("Por proceso");
        await guide.locator(".eco-more summary").click();
        const directory = guide.locator(".eco-directory button > span");
        await directory.first().waitFor();
        assert.deepEqual(await directory.allTextContents(), names);
        await guide.locator(".eco-more summary").click();
        await guide.locator(".eco-processes button").first().waitFor();
        await guide.evaluate(el => { el.scrollTop = 0; });
    };
    const checkGreenhouseForms = async dashboard => {
        const stages = [
            ["receipt", "stock.picking", "o_eco_picking"],
            ["batch", "mrp.production", "o_eco_production"],
            ["inspection", "quality.point", "o_eco_quality"],
            ["dispatch", "stock.picking", "o_eco_picking"],
        ];
        const workspace = stage => page.locator(`.eco-workspace[data-section="${stage}"]`);
        for (const [stage, model, formClass] of stages) {
            const record = stage === "inspection" ? dashboard.inspection_point || dashboard.inspection : dashboard[stage];
            assert.equal(record?.model, model, stage);
            assert(Number.isInteger(record.id) && record.id > 0, stage);
            const target = new URL(`/odoo/invernadero/${model}/${record.id}`, origin);
            target.searchParams.set("cids", request.company);
            await page.goto(target.href, { waitUntil: "domcontentloaded" });
            const nav = workspace(stage);
            const form = page.locator(`.o_eco_document.${formClass}`);
            await Promise.all([
                nav.locator('.eco-sub-tabs [aria-current="step"]').waitFor(),
                nav.locator(".eco-sub-state").waitFor(),
                form.locator(".o_form_sheet").first().waitFor(),
            ]);
            await checkWidth(nav);
            assert.equal(await form.locator(".o_eco_section_heading:visible").count(), 2);
            assert(await form.evaluate(el => Boolean(getComputedStyle(el).getPropertyValue("--eco-form-jade").trim())), stage);
            await nav.locator(".eco-sub-image").evaluate(async img => {
                await img.decode();
                await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            });
            await shot(`direct-${stage}`);
            if (stage === "receipt") {
                await nav.locator(".eco-sub-next").click();
                await workspace("batch").waitFor();
                await page.locator(".o_eco_document.o_eco_production .o_form_sheet").first().waitFor();
            }
        }
        await press(workspace("dispatch"), "Panel");
    };
    const checkPurchase = async ({billed, bill, pending, receipt}) => {
        const header = page.locator(".o_form_statusbar").first();
        const create = header.locator('button[name="action_create_invoice"]:visible');
        const view = header.locator('button[name="action_view_nursery_bill"]:visible');
        const openPurchase = async id => {
            const target = new URL(`/odoo/purchase-orders/${id}?cids=${request.company}`, origin);
            await page.goto(target.href, {waitUntil: "domcontentloaded", timeout: 180000});
            await page.locator('.o_form_sheet .o_field_widget[name="order_line"]').first().waitFor({timeout: 180000});
        };
        const opened = async id => {
            await page.waitForURL(url => url.pathname.endsWith("/" + id));
            await page.locator(".o_form_sheet").first().waitFor();
            await page.waitForTimeout(450);
        };
        await openPurchase(billed);
        await view.waitFor();
        assert.equal(await create.count(), 0);
        await shot("compra-facturada");
        await view.click();
        await opened(bill);
        await page.locator('.o_form_sheet .o_field_widget[name="invoice_line_ids"]').first().waitFor();
        await shot("factura-proveedor");
        await openPurchase(pending);
        await create.waitFor();
        assert.equal(await create.count(), 1);
        assert.equal(await view.count(), 0);
        await shot("compra-pendiente");
        await page.locator('button[name="action_view_picking"]:visible').first().click();
        await opened(receipt);
        await page.locator('.o_field_widget[name="move_ids_without_package"]').first().waitFor();
        await shot("recepcion-compra");
        passed.push("purchase_bills", "purchase_receipt");
    };
    try {
        if (request.purchase) {
            await checkPurchase(request.purchase);
        }
        await open();
        const route = home.locator(".nh-heading button");
        if (await route.count()) {
            const [dashboard] = await Promise.all([
                page.waitForResponse(r => r.url().includes("/get_steps_greenhouse_dashboard") && r.ok()),
                route.click(),
            ]);
            const guide = page.locator(".o_ecoplantas_dashboard");
            await guide.waitFor();
            assert.equal(await guide.locator(".eco-stage").count(), 4);
            assert(await guide.locator(".eco-hero-visual img").first().evaluate(async img => {
                await img.decode();
                return img.naturalWidth > 1100;
            }));
            await checkWidth(guide);
            await shot("invernadero");
            await checkGreenhouseNavigation(guide);
            await page.setViewportSize({ width: 390, height: 844 });
            await checkWidth(guide);
            await shot("invernadero-movil");
            await page.setViewportSize({ width: 1440, height: 940 });
            await checkGreenhouseForms((await dashboard.json()).result);
            await guide.waitFor();
            passed.push("greenhouse_forms");
            await press(guide, "Ver indicadores");
            await home.waitFor();
            passed.push("greenhouse_route");
        }
        await home.locator(".o_step_nursery_home_hero").evaluate(async el => {
            const image = new Image();
            image.src = getComputedStyle(el).backgroundImage.match(/url\(["']?([^"')]+)/)[1];
            await image.decode();
            if (image.naturalWidth < 1100) throw new Error("Missing nursery image");
        });
        await checkWidth(home);
        assert.equal(await page.locator("css_error_message").count(), 0);
        assert.equal(await home.getByRole("heading", { level: 1 }).innerText(), "Operación de vivero");
        await home.locator(".o_step_nursery_exec_metrics article").first().waitFor();
        assert.equal(await home.locator(".o_step_nursery_exec_metrics article").count(), 4);
        assert(await home.getByRole("heading", { name: "Ventas presupuestadas", exact: true }).isVisible());
        assert(await home.getByRole("heading", { name: "Ventas", exact: true }).isVisible());
        assert(await home.getByRole("heading", { name: "Costos", exact: true }).isVisible());
        const filter = home.locator(".o_step_nursery_exec_filters");
        assert.equal(await filter.locator("select").count(), 1);
        const chart = home.locator(".nh-ranking");
        const volume = home.locator(".nh-volume");
        await press(chart, "Facturadas");
        await chart.locator('button[aria-pressed="true"]').filter({ hasText: "Facturadas" }).waitFor();
        await press(chart, "Presupuesto");
        await press(chart, "Confirmadas");
        await press(volume, "Bandejas");
        await volume.locator('button[aria-pressed="true"]').filter({ hasText: "Bandejas" }).waitFor();
        await press(volume, "Plantas");
        if (await volume.locator(".nh-ring").count()) {
            assert(await volume.locator(".nh-ring").evaluate(el => getComputedStyle(el).backgroundImage.includes("conic-gradient")));
        }
        const firstBar = chart.locator(".nh-bars button:enabled").first();
        if (await firstBar.count()) {
            const species = await firstBar.locator(".nh-name").innerText();
            await firstBar.click();
            await home.locator(".nh-reset button").waitFor();
            assert.equal(await filter.locator("option:checked").innerText(), species);
            await press(home, "Ver todas las especies");
            await home.locator(".nh-reset").waitFor({state: "hidden"});
            await home.locator(".nh-ranking").waitFor();
        }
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
        await home.evaluate(el => el.scrollTop = 0);
        await shot("resumen-ejecutivo");
        await page.setViewportSize({ width: 1366, height: 768 });
        await checkWidth(home);
        await shot("resumen-proyector");
        await page.setViewportSize({ width: 1440, height: 940 });
        await showOperations();
        assert(await filter.locator("select").isVisible());
        assert.equal(await filter.locator('input[type="date"]').count(), 2);
        const originalCost = await chart.locator('button[aria-pressed="true"]').innerText();
        await press(chart, "Estándar");
        await chart.locator('button[aria-pressed="true"]').filter({ hasText: "Estándar" }).waitFor();
        await press(chart, "Real");
        await chart.locator('button[aria-pressed="true"]').filter({ hasText: "Real" }).waitFor();
        await press(chart, originalCost);
        passed.push("nursery_charts");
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
        await press(home, "Panel operacional");
        const panel = page.locator(".o_step_nursery_panel");
        await panel.locator(".o_step_nursery_report").first().waitFor();
        assert.equal(await panel.locator(".o_step_nursery_report table").count(), 5);
        await shot("panel-operacional");
        await Promise.all([
            page.waitForResponse(r => r.url().includes("action_refresh") && r.ok()),
            panel.locator("button[name='action_refresh']").first().click(),
        ]);
        await panel.locator(".o_step_nursery_report table").first().waitFor();
        passed.push("operational_panel");
        await open();
        await showOperations();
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
        await shot("planes-siembra");
        const plans = page.locator(".o_step_nursery_overview");
        const pending = plans.getByRole("button", {name: "Filtrar sin orden", exact: true});
        if (await pending.count()) {
            await pending.click();
            await press(plans, "Quitar filtro sin orden");
            await pending.waitFor();
        }
        await page.locator(".o_list_view .o_data_row").first().click();
        await page.getByRole("tab", { name: "Ocupación", exact: true }).click();
        await page.locator('.o_field_widget[name="bench_id"]').first().waitFor({state: "attached"});
        assert(await page.locator('.o_field_widget[name="slot_ids"] th[data-name="bench_id"]').isVisible());
        await page.screenshot({ path: path.join(output, "mesones-vivero.png") });
        await page.goto(new URL(`/odoo/mrp.production/${request.cost_mo_id}?cids=${request.company}`, origin).href, {waitUntil: "domcontentloaded"});
        await page.getByRole("tab", {name: "Resumen costos", exact: true}).click();
        const costSummary = page.locator('.o_field_widget[name="workorder_ids"]:visible');
        for (const name of ["step_nursery_personnel_cost", "step_nursery_machine_cost", "step_nursery_allocated_cost", "step_nursery_total_cost"]) {
            assert(await costSummary.locator(`th[data-name="${name}"]`).isVisible());
        }
        await page.screenshot({path: path.join(output, "resumen-costos-mo.png")});
        await page.getByRole("tab", {name: "Producción", exact: true}).click();
        await page.locator('.o_field_widget[name="step_nursery_finished_output_ids"]').waitFor();
        await page.screenshot({path: path.join(output, "produccion-registrada-mo.png")});
        await page.getByRole("tab", {name: "Órdenes de trabajo", exact: true}).click();
        await page.locator('.o_field_widget[name="workorder_ids"]:visible button[name="action_open_wizard"]').first().click();
        const dialog = page.locator(".modal-dialog").last();
        await dialog.locator('.o_field_widget[name="step_nursery_planned_start"]').waitFor();
        assert(await dialog.evaluate(el => el.getBoundingClientRect().width >= window.innerWidth * 0.85));
        await dialog.getByRole("tab", {name: "Seguimiento de tiempo", exact: true}).click();
        assert(await dialog.locator('th[data-name="step_nursery_contract_rate"]').isVisible());
        assert(await dialog.locator('th[data-name="step_nursery_employee_cost"]').isVisible());
        await page.screenshot({path: path.join(output, "seguimiento-tiempo-ot.png")});
        await dialog.getByRole("tab", {name: "Producción", exact: true}).click();
        assert(await dialog.locator('th[data-name="step_nursery_equipment_id"]').first().isVisible());
        assert(await dialog.locator('th[data-name="step_nursery_actual_rate"]').first().isVisible());
        await page.screenshot({path: path.join(output, "produccion-ot.png")});
        await dialog.getByRole("tab", {name: "Componentes", exact: true}).click();
        assert(await dialog.locator('th[data-name="step_nursery_actual_material_cost"]').isVisible());
        await page.screenshot({path: path.join(output, "componentes-ot.png")});
        await dialog.getByRole("tab", {name: "Otros costos", exact: true}).click();
        assert(await dialog.locator('.o_field_widget[name="step_nursery_other_cost_ids"]').isVisible());
        await page.screenshot({path: path.join(output, "otros-costos-ot.png")});
        await dialog.getByRole("tab", {name: "Costos asignados", exact: true}).click();
        assert(await dialog.locator('.o_field_widget[name="step_nursery_allocated_cost_ids"]').isVisible());
        await page.screenshot({path: path.join(output, "costos-asignados-ot.png")});
        await dialog.locator("button.btn-close").first().click();
        if (request.replacement) {
            const { production, proof, name } = request.replacement;
            await page.goto(new URL(`/odoo/mrp.production/${production}?cids=${request.company}`, origin).href,
                { waitUntil: "domcontentloaded" });
            const sheet = page.locator(".o_form_sheet").first();
            await sheet.waitFor();
            assert(await sheet.evaluate((el, ref) => el.innerText.includes(ref)
                || [...el.querySelectorAll("input")].some(input => input.value === ref), name));
            assert.equal(await page.locator(".eco-workspace").count(), 0);
            await shot("fabricacion-vinculada");
            await open();
            await home.locator(".o_step_nursery_exec_metrics").waitFor();
            const dates = filter.locator("input[type=date]");
            await dates.first().fill(proof.date_from);
            await dates.last().fill(proof.date_to);
            const [overview] = await Promise.all([
                page.waitForResponse(r => r.url().includes("/get_executive_overview") && r.ok()),
                press(filter, "Aplicar"),
            ]);
            const totals = (await overview.json()).result;
            assert.equal(totals.unplanned, 0);
            assert.equal(totals.ambiguous, 0);
            assert.equal(totals.amounts.margin, proof.amounts.margin);
            const metric = home.locator(".o_step_nursery_exec_metrics article").filter({hasText: "Margen previsto"});
            await metric.getByText(totals.margin, {exact: true}).waitFor();
            assert((await metric.innerText()).replace(/\s/g, "").includes(totals.margin_pct.replace(/\s/g, "")));
            await shot("margen-general");
            passed.push("replacement_form");
        }
        await page.setViewportSize({ width: 390, height: 844 });
        await open();
        await home.getByRole("heading", { name: "Costos", exact: true }).waitFor();
        assert(await home.evaluate(el => el.scrollWidth <= el.clientWidth + 2));
        await page.screenshot({ path: path.join(output, "inicio-vivero-movil.png"), fullPage: true });
        await home.locator(".nh-volume").scrollIntoViewIfNeeded();
        await shot("graficos-movil");
        await showOperations();
        await checkWidth(home);
        assert.deepEqual(errors, []);
        fs.writeFileSync(path.join(output, "home-browser-proof.json"), JSON.stringify({
            target: request.database,
            passed: [...passed, "home_menu", "bench_form", "home_browser", "home_navigation", "home_mobile", "executive_home", "production_progress", "purchase_requirements", "loss_report", "location_sectors", "sales_program", "home_dashboard", "workorder_cost_form", "finished_production_form"],
        }));
        console.log("NURSERY_HOME_BROWSER_OK");
    } catch (error) {
        console.error("Browser errors", errors);
        await shot("diagnostico").catch(() => {});
        throw error;
    } finally {
        await browser.close();
    }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });

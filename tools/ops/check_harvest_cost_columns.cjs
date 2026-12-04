const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const expectedColumns = ["Costo cosechero", "Otros costos y gastos", "Costo total", "Costo kilo"];

async function verify() {
    const session = JSON.parse(fs.readFileSync(0, "utf8"));
    const output = process.argv[2];
    assert(output, "Provide a private evidence directory");
    const route = new URL(session.route);
    assert(["desarrollo.stepsapp.cl", "cerroelplomo.stepsapp.cl", "qa-cerroelplomo.stepsapp.cl"].includes(route.host));
    assert.equal(route.protocol, "https:");
    assert.match(route.pathname, /^\/odoo\/action-\d+$/);
    fs.mkdirSync(output, { recursive: true });

    const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
    try {
        const page = await browser.newPage({ viewport: { width: 1540, height: 960 } });
        page.setDefaultTimeout(65000);
        await page.context().addCookies([{
            name: "session_id", value: session.session_id, url: route.origin, secure: true, httpOnly: true,
        }]);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(route.href, { waitUntil: "domcontentloaded", timeout: 120000 });
        const panel = page.locator(".o_harvest_table");
        await panel.waitFor();
        const columns = (await panel.locator("thead th").allTextContents()).slice(-4).map(value => value.trim());
        assert.deepEqual(columns, expectedColumns);
        await page.getByRole("combobox", { name: "Fecha de cosecha" }).selectOption("all");
        const rows = panel.locator("tbody tr").filter({ has: page.locator("button.btn-link") });
        const row = session.worksheet ? rows.filter({ hasText: session.worksheet }).first() : rows.first();
        try {
            await row.waitFor();
        } catch (error) {
            const details = await panel.locator("tbody").innerText();
            await panel.screenshot({ path: path.join(output, "panel-diagnostic.png") });
            throw new Error(route.href + " [" + columns.join(", ") + "] " + details, { cause: error });
        }
        assert.equal(await row.locator("td").count(), 13);
        assert(await panel.locator("tfoot").getByText("Total del período").isVisible());
        const costs = (await row.locator("td").allTextContents()).slice(-4).map(value => value.trim());
        await panel.screenshot({ path: path.join(output, "registros-cosecha-clp.png") });
        await page.getByRole("combobox", { name: "Moneda de costos" }).selectOption("usd");
        await panel.getByText(/Importes en USD/).waitFor();
        await panel.screenshot({ path: path.join(output, "registros-cosecha-usd.png") });
        await row.locator("button.btn-link").click();
        await page.locator(".o_form_view").first().waitFor();
        assert.deepEqual(errors, []);

        const proof = { route: route.href, columns, costs, worksheet: session.worksheet, usd: true, nativeForm: true };
        fs.writeFileSync(path.join(output, "browser-proof.json"), JSON.stringify(proof, null, 2));
        console.log(JSON.stringify(proof));
    } finally {
        await browser.close();
    }
}

verify().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
});

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

async function verifyTable(table) {
    await table.waitFor();
    await table.scrollIntoViewIfNeeded();
    await table.focus();
    return table.evaluate(async region => {
        const key = region.querySelector("thead tr:first-child > th:first-child");
        const last = region.querySelector("thead tr:last-child > th:last-child");
        region.scrollLeft = 0;
        const before = [key.getBoundingClientRect().left, last.getBoundingClientRect().left];
        region.scrollLeft = Math.min(160, region.scrollWidth - region.clientWidth);
        await new Promise(requestAnimationFrame);
        return {
            width: region.clientWidth,
            contentWidth: region.scrollWidth,
            scroll: region.scrollLeft,
            keyWidth: key.getBoundingClientRect().width,
            keyShift: Math.abs(key.getBoundingClientRect().left - before[0]),
            lastShift: Math.abs(last.getBoundingClientRect().left - before[1]),
            focused: document.activeElement === region,
        };
    });
}

async function main() {
    const state = JSON.parse(fs.readFileSync(0, "utf8"));
    const [packingAction, exportAction, output] = process.argv.slice(2);
    assert.match(packingAction, /^\d+$/);
    assert.match(exportAction, /^\d+$/);
    assert(output, "Provide a private evidence directory");
    const route = new URL(state.route);
    assert.equal(route.origin, "https://desarrollo.stepsapp.cl");
    fs.mkdirSync(output, { recursive: true });

    const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
    try {
        const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
        page.setDefaultTimeout(65000);
        await page.context().addCookies([{
            name: "session_id", value: state.session_id, url: route.origin, secure: true, httpOnly: true,
        }]);
        const results = [];
        for (const [label, action, tableSelector] of [
            ["packing", packingAction, ".o_packing_recent_table"],
            ["exportaciones", exportAction, ".o_export_table_scroll"],
        ]) {
            route.pathname = "/odoo/action-" + action;
            await page.goto(route.href, { waitUntil: "domcontentloaded", timeout: 120000 });
            if (label === "packing") {
                await page.getByRole("button", { name: "Temporada", exact: true }).click();
            }
            const tables = page.locator(tableSelector);
            await tables.first().waitFor();
            assert.equal(await tables.count(), label === "packing" ? 1 : 2);
            for (const table of await tables.all()) {
                const observed = await verifyTable(table);
                assert(observed.width >= 270 && observed.width <= 390 && observed.contentWidth > observed.width);
                assert(observed.focused && observed.keyWidth >= 95 && observed.keyShift < 2 && observed.lastShift > 0);
                assert(observed.scroll > 0);
                results.push({ label, ...observed });
            }
            await tables.first().screenshot({ path: path.join(output, label + "-390px.png") });
        }
        fs.writeFileSync(path.join(output, "responsive-proof.json"), JSON.stringify(results, null, 2));
        console.log(JSON.stringify(results));
    } finally {
        await browser.close();
    }
}

main().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
});

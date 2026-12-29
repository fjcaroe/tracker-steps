/* Verify the Packing summary cards and their native OT drilldowns as an existing user. */
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

(async () => {
    const proof = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
    const output = process.argv[3];
    const from = process.argv[4], to = process.argv[5];
    fs.mkdirSync(output, { recursive: true });
    const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH });
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'es-CL' });
    await context.addCookies([
        { name: 'session_id', value: proof.session_id, domain: proof.host, path: '/', httpOnly: true, secure: true },
        { name: 'cids', value: String(proof.company_id), domain: proof.host, path: '/', secure: true },
    ]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const dashboardResponse = () => page.waitForResponse(
        res => res.url().includes('/call_kw/step.packing.order/get_dashboard_data'), { timeout: 150000 });
    const cards = page.locator('.o_packing_kpis_panel > button');
    const url = `https://${proof.host}/web#action=${proof.actions.dashboard}&cids=${proof.company_id}`;
    async function loadDashboard() {
        const [response] = await Promise.all([
            dashboardResponse(), page.goto(url, { waitUntil: 'domcontentloaded', timeout: 180000 }),
        ]);
        const initial = await response.json();
        assert.ok(!initial.error);
        await cards.first().waitFor({ timeout: 150000 });
        if (initial.result.filters.date_from === from && initial.result.filters.date_to === to) {
            return initial.result;
        }
        await page.getByLabel('Desde', { exact: true }).fill(from);
        await page.getByLabel('Hasta', { exact: true }).fill(to);
        const [filtered] = await Promise.all([
            dashboardResponse(), page.getByRole('button', { name: 'Aplicar', exact: true }).click(),
        ]);
        const body = await filtered.json();
        assert.ok(!body.error);
        await page.waitForFunction(() => !document.querySelector('.o_packing_loading'));
        assert.equal(body.result.filters.date_from, from);
        assert.equal(body.result.filters.date_to, to);
        return body.result;
    }
    const result = {};
    try {
        for (const [key, label, field] of [
            ['processed_kg', 'Kilos procesados', 'step_packing_input_kg'],
            ['packing_export_kg', 'Kilos exportación packing', 'step_packing_export_kg'],
        ]) {
            const data = await loadDashboard();
            assert.equal(await cards.count(), 8);
            const card = cards.filter({ hasText: label });
            const format = new Intl.NumberFormat('es-CL', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
            assert.equal(await card.locator('strong').textContent(), format.format(data.kpis[key]));
            assert.equal(data.actions[key].res_model, 'step.packing.production');
            const ids = data.actions[key].domain[0][2];
            assert.ok(ids.length > 0, 'Real closed orders are required');
            await page.screenshot({ path: path.join(output, key + '-panel.png'), fullPage: true });
            await card.click();
            const list = page.locator('.o_list_view');
            await list.waitFor({ timeout: 60000 });
            await list.locator(`th[data-name="${field}"]`).waitFor({ timeout: 30000 });
            await page.screenshot({ path: path.join(output, key + '-list.png'), fullPage: true });
            let row = list.locator('.o_data_row').first();
            if (!await row.count()) {
                await list.locator('.o_group_header').first().click();
                await row.waitFor({ timeout: 30000 });
            }
            await row.locator('.o_data_cell').first().click();
            await page.locator('.o_form_view').waitFor({ timeout: 60000 });
            assert.equal(await page.locator('.o_error_dialog').count(), 0);
            result[key] = { displayed: data.kpis[key], orders: ids.length, list: true, form: true };
        }
        assert.equal(errors.length, 0, errors.join('; '));
        const report = { host: proof.host, company: proof.company_id, from, to, values: result, passed: true };
        fs.writeFileSync(path.join(output, 'ui-result.json'), JSON.stringify(report, null, 2));
        console.log('PACKING_SUMMARY_UI_OK ' + JSON.stringify(report));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error.message); process.exitCode = 1; });

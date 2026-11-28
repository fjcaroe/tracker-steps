/* Open the existing master actions and unsaved forms, blocking business writes. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright');

(async () => {
    const proof = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
    const output = process.argv[3];
    assert.equal(proof.version, '18.0.1.0.0');
    assert.ok(proof.user_id > 1);
    const url = new URL(proof.url);
    assert.ok(['https://desarrollo.stepsapp.cl', 'https://cerroelplomo.stepsapp.cl',
        'https://qa-cerroelplomo.stepsapp.cl'].includes(url.origin));
    const browser = await chromium.launch({headless: true, executablePath: process.env.CHROME_PATH});
    const context = await browser.newContext({locale: 'es-CL', viewport: {width: 1440, height: 1000}});
    const errors = [], blocked = [], forms = [];
    try {
        await context.addCookies([
            {name: 'session_id', value: proof.session_id, url: url.origin, httpOnly: true, secure: true},
            {name: 'cids', value: String(proof.company_id), url: url.origin, secure: true},
        ]);
        const page = await context.newPage();
        page.on('pageerror', error => errors.push(error.message));
        await page.route('**/web/dataset/**', async route => {
            const method = route.request().postDataJSON()?.params?.method || '';
            if (['create','write','unlink','web_save'].includes(method) ||
                (method.startsWith('action_') && method !== 'action_get_attachment_view')) {
                blocked.push(method);
                return route.abort();
            }
            return route.continue();
        });
        const required = {color: ['species_ids', 'color_group_id'],
            caliber: ['species_ids','measure_range','weight_grams'],
            group: ['name','species_id','caliber_range','weight_range'],
            'color-group': ['name','company_ids']};
        for (const action of proof.actions) {
            await page.goto(`${url.origin}/web#action=${action.action}&model=${action.model}&view_type=list&cids=${proof.company_id}`,
                {waitUntil: 'domcontentloaded', timeout: 120000});
            await page.locator('.o_list_view').waitFor({timeout: 120000});
            await page.screenshot({path: `${output}.${action.kind}.list.png`, fullPage: true});
            // Existing lists may be editable: select a row and use its open-form button.
            const row = page.locator('.o_data_row').first();
            if (await row.count()) {
                const open = row.locator('.o_list_record_open_form_view');
                if (await open.count()) await open.click();
                else await row.locator('.o_data_cell').first().click();
            } else {
                await page.locator('.o_list_button_add').click();
            }
            // Editable lists need their dedicated open-form control on the selected row.
            if (!await page.locator('.o_form_view:visible').count()) {
                const open = page.locator('.o_selected_row .o_list_record_open_form_view');
                if (await open.count()) await open.click();
                else {
                    // Open an unsaved native form through the same action, without creating a row.
                    await page.goto(`${url.origin}/web#action=${action.action}&model=${action.model}&view_type=form&cids=${proof.company_id}`,
                        {waitUntil: 'domcontentloaded', timeout: 120000});
                }
            }
            const form = page.locator('.o_form_view:visible').last();
            await form.waitFor({timeout: 60000});
            for (const field of required[action.kind]) {
                await form.locator(`.o_field_widget[name="${field}"]`).waitFor({timeout: 30000});
            }
            assert.equal(await page.locator('.o_error_dialog').count(), 0);
            await page.screenshot({path: `${output}.${action.kind}.form.png`, fullPage: true});
            forms.push({...action, checked: true});
        }
        assert.deepEqual(errors, []);
        assert.deepEqual(blocked, []);
        fs.writeFileSync(output, JSON.stringify({tickets: [247,248,249], version: proof.version,
            backend_commit: proof.backend_commit, url: url.origin, user: proof.user_id,
            company: proof.company_id, forms, errors, no_business_writes: true}, null, 2));
        console.log('FRUIT_MASTER_BROWSER_OK ' + url.origin);
    } finally {await context.close(); await browser.close();}
})().catch(error => {console.error(error); process.exit(1);});

/** @odoo-module **/

import { expect, test } from "@odoo/hoot";
import { bookSections } from "@step_ecoplantas_greenhouse/book_access";

test("Only existing, actionable menus are shown in the books dialog", () => {
    const menu = [
        { xmlid: "step_account_monthly_books.menu_purchases", actionID: false },
        { xmlid: "step_hr_remuneration_book.menu_hr_payroll_reporte_parcial_steps", actionID: 15 },
        { xmlid: "other.private_report", name: "Libro mayor", actionID: 16 },
        { xmlid: "account_reports.menu_partner_ledger", name: "Libro mayor de empresas", actionID: 17 },
    ];
    expect(bookSections(menu)).toEqual([]);
});

test("Accounting, payroll and CAF keep the user's actual menu destinations", () => {
    const menu = [
        { xmlid: "step_account_monthly_books.menu_fees", id: 1, actionID: 91 },
        { xmlid: "step_account_monthly_books.menu_purchases", id: 2, actionID: 92 },
        { xmlid: "account_reports.menu_general_ledger", name: "Grand livre", id: 3, actionID: 93 },
        { xmlid: "l10n_cl_reports.example", name: "Libro diario", id: 4, actionID: 94 },
        { xmlid: "step_hr_remuneration_book.menu_hr_payroll_libro_remuneraciones_steps", id: 5, actionID: 95 },
        { xmlid: "step_l10n_cl_caf_storage.menu_caf_custody", id: 6, actionID: 96 },
    ];
    expect(bookSections(menu).map(section => [section.key, section.items.map(item => item.id)])).toEqual([
        ["books", [2, 1]], ["reports", [3, 4]], ["payroll", [5]], ["caf", [6]],
    ]);
    expect(bookSections([menu[1]]).map(section => section.key)).toEqual(["books"]);
});

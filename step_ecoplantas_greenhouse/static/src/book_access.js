/** @odoo-module **/

import { Component } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";

// Only offer actions returned by the current user's menu service. The names of
// native reports can vary with the Chilean localization and the edition.
const monthly = [
    "step_account_monthly_books.menu_purchases",
    "step_account_monthly_books.menu_sales",
    "step_account_monthly_books.menu_fees",
];
const payroll = [
    "step_hr_remuneration_book.menu_hr_payroll_libro_remuneraciones_steps",
    "l10n_cl_simpledigital_payroll.menu_hr_payroll_libro_remuneraciones",
];
const accounting = /^(account(_reports)?|l10n_cl(_reports)?)\./;
const reportId = /_(general_ledger|journal_report|journals_audit|balance_sheet|trial_balance)$/;
const ledger = /^(libro mayor( general)?|general ledger|libro diario|journals audit|auditoría de diarios|libro de inventarios? y balances?|balance( general| de situación| de comprobación| tributario( de 8 columnas)?)?|balance sheet|trial balance)$/i;

export function bookSections(menus) {
    const available = menus.filter(item => item.actionID && item.xmlid);
    const byId = ids => ids.map(id => available.find(item => item.xmlid === id)).filter(Boolean);
    const reports = available.filter(item => accounting.test(item.xmlid) &&
        (reportId.test(item.xmlid) || ledger.test(item.name)));
    const inventory = available.filter(item => item.xmlid.startsWith("stock_account.") &&
        /^(valoración (de(l)? )?inventario|valoración de existencias|stock valuation|inventory valuation)$/i.test(item.name));
    const caf = available.filter(item => item.xmlid === "step_l10n_cl_caf_storage.menu_caf_custody" ||
        (item.xmlid.startsWith("l10n_cl_edi.") && /\bCAF\b/i.test(item.name)));
    return [
        { key: "books", name: _t("Libros mensuales"), icon: "fa-book", items: byId(monthly) },
        { key: "reports", name: _t("Contabilidad e inventario"), icon: "fa-balance-scale",
            items: [...new Set([...reports, ...inventory, ...byId(["account.menu_action_move_journal_line_form"])])] },
        { key: "payroll", name: _t("Remuneraciones"), icon: "fa-users", items: byId(payroll) },
        { key: "caf", name: _t("Folios electrónicos"), icon: "fa-file-code-o", items: caf },
    ].filter(section => section.items.length);
}

class BooksDialog extends Component {
    static template = "step_ecoplantas_greenhouse.BooksDialog";
    static components = { Dialog };
    static props = ["close", "sections", "company"];

    setup() {
        this.menu = useService("menu");
        this.title = _t("Libros e informes");
    }

    open(item) {
        this.props.close();
        return this.menu.selectMenu(item.id);
    }
}

export function useBookAccess() {
    const menu = useService("menu");
    const company = useService("company");
    const dialog = useService("dialog");
    const sections = () => company.currentCompany.id === session.steps_greenhouse_company
        ? bookSections(menu.getAll()) : [];
    return {
        get visible() {
            return sections().length > 0;
        },
        open() {
            const available = sections();
            if (available.length) {
                dialog.add(BooksDialog, { sections: available, company: company.currentCompany.name });
            }
        },
    };
}

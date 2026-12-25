from dateutil.relativedelta import relativedelta

from odoo import _, models
from odoo.exceptions import UserError
from odoo.addons.step_hr_previred.models.previred_adapter import get_adapter
from odoo.addons.step_hr_previred.tools import previred

from .hr_contract import FIRST_SSP_DATE
from ..tools.lre import RULE_CODES, proportional_medical_base, translate_csv


class RemunerationBookExtractor(models.AbstractModel):
    _inherit = "step.remuneration.book.extractor"

    def _official_csv_simpledigital(self, wizard):
        payslips = wizard._payslips()
        stored = self._step_lre_rule_totals(payslips, RULE_CODES)
        license_bases = self._step_lre_license_bases(wizard, payslips)
        inputs = []
        for slip in payslips:
            contract = slip.contract_id
            if wizard.date_to < FIRST_SSP_DATE:
                affiliation = "No"
            elif not contract.step_ssp:
                raise UserError(_("Complete la hoja SSP del contrato antes de generar el LRE."))
            else:
                affiliation = "Si" if (contract.step_ssp == "yes" and
                    contract.step_ssp_date and contract.step_ssp_date <= wizard.date_to) else "No"
            inputs.append({
                "rules": stored[slip.id],
                "affiliation": affiliation,
                "affiliation_date": contract.step_ssp_date.strftime("%d/%m/%Y")
                    if affiliation == "Si" else "",
                "medical_base": license_bases.get(slip.id, 0),
            })
        content = super()._official_csv_simpledigital(wizard)
        try:
            return translate_csv(content, inputs)
        except ValueError as error:
            raise UserError(_("No se pudo validar el LRE: %s", str(error))) from error

    def _step_lre_rule_totals(self, payslips, codes):
        """Read the same salary rule totals as the active Simple Digital source."""
        result = {slip.id: {} for slip in payslips}
        for line in payslips.line_ids.read(["slip_id", "code", "total"]):
            if line["code"] in codes:
                totals = result[line["slip_id"][0]]
                totals[line["code"]] = totals.get(line["code"], 0) + line["total"]
        return result

    def _step_lre_license_bases(self, wizard, payslips):
        extractor = self.env["step.previred.extractor"]
        affected = payslips.filtered(lambda slip: slip.contract_id.step_ssp == "yes"
            and any(line.number_of_days > 0 and extractor._is_medical_leave_entry(
                line.work_entry_type_id) for line in slip.worked_days_line_ids))
        if not affected or wizard.date_to < FIRST_SSP_DATE:
            return {}
        adapter = get_adapter("simpledigital")
        if not adapter:
            raise UserError(_("No está disponible la fuente previsional RIMA."))
        dataset = extractor.build_dataset(
            wizard.company_id, wizard.date_from, wizard.date_to, adapter,
            states=tuple(set(payslips.mapped("state"))), allow_without_department=True)
        indicator_model = self.env["previred.indicator"].sudo()
        domain = [("date", ">=", wizard.date_from),
                  ("date", "<", wizard.date_from + relativedelta(months=1))]
        if "company_id" in indicator_model._fields:
            domain.append(("company_id", "in", [False, wizard.company_id.id]))
        indicator = indicator_model.search(domain, order="date desc, id desc", limit=1)
        if not indicator or not indicator.tope_afiliados_afp:
            raise UserError(_("Falta el tope imponible Previred del mes."))
        gross = self._step_lre_rule_totals(affected, ["GROSS"])
        bases = {}
        for record in dataset.records:
            if record.payslip_id not in affected.ids:
                continue
            if record.payslip_id in bases:
                raise UserError(_("La fuente previsional devolvió una base duplicada."))
            value = record.principal[previred.F_RIMA - 1]
            if not str(value).isdigit() or int(value) <= 0:
                raise UserError(_("La licencia médica requiere una base RIMA válida."))
            taxable = gross[record.payslip_id].get("GROSS")
            if taxable is None:
                raise UserError(_("Falta la renta imponible de la liquidación."))
            try:
                bases[record.payslip_id] = proportional_medical_base(
                    int(value), taxable, indicator.tope_afiliados_afp)
            except ValueError as error:
                raise UserError(str(error)) from error
        if set(bases) != set(affected.ids):
            raise UserError(_("Falta correlacionar una base RIMA con su liquidación."))
        return bases

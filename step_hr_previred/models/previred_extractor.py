"""Constructor del dataset canónico Previred.

Hay **una sola** función que construye el lote: `build_dataset`. El TXT
consolidado, cada TXT por departamento, el Excel consolidado y el Excel por
departamento son particiones de su resultado. Ninguna salida vuelve a
consultar la base ni recalcula un importe, que es lo que garantiza que todas
cuadren entre sí.

Correcciones que el dataset aplica sobre los generadores vigentes
-----------------------------------------------------------------
El generador de Blueminds busca `hr.payslip` por `date_from` **sin filtrar
compañía ni estado**: exporta liquidaciones de otras empresas y liquidaciones
en borrador. El core no hereda ese comportamiento: selecciona él mismo las
liquidaciones elegibles y **descarta toda fila que no corresponda a una de
ellas**, aunque el motor la haya emitido. La divergencia es deliberada y está
cubierta por pruebas.
"""

import logging
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from dateutil.relativedelta import relativedelta

from odoo import _, api, models

from ..tools import previred

_logger = logging.getLogger(__name__)

#: Estados que NUNCA pueden exportarse, sea cual sea el motor: una liquidación
#: en borrador no está calculada y una cancelada fue rechazada.
FORBIDDEN_STATES = ("draft", "cancel")
MINIMUM_WAGE_FIELDS = ("ingreso_minimo_mensual", "sueldo_minimo",
                       "ingreso_minimo", "trab_dependiente_independiente")


class PreviredExtractor(models.AbstractModel):
    """Extractor del lote Previred."""

    _name = "step.previred.extractor"
    _description = "Extractor del dataset Previred"

    # -- API pública --------------------------------------------------------

    @api.model
    def eligible_payslips(self, company, date_from, date_to, states):
        """Liquidaciones elegibles. **Este** es el dominio correcto.

        Se acota por compañía, por período completo y por los estados que el
        motor declara como validados, excluyendo siempre borradores y
        canceladas.
        """
        states = tuple(state for state in states
                       if state not in FORBIDDEN_STATES)
        return self.env["hr.payslip"].search([
            ("company_id", "=", company.id),
            ("date_from", "=", date_from),
            ("date_to", "=", date_to),
            ("state", "in", list(states)),
        ], order="employee_id, id")

    @api.model
    def build_dataset(self, company, date_from, date_to, adapter,
                      states=None, departments=None,
                      allow_without_department=False, profile_name="",
                      spec_version=previred.SPEC_VERSION,
                      spec_url=previred.SPEC_URL,
                      spec_effective_from=previred.SPEC_EFFECTIVE_FROM):
        """Construye el lote completo. Es el único punto de entrada."""
        states = tuple(states or adapter.eligible_states)
        dataset = previred.Dataset(
            company_name=company.name,
            company_vat=self._company_vat(company),
            period=date_from.strftime("%Y%m"),
            profile_name=profile_name,
            engine=adapter.label,
            spec_version=spec_version,
            spec_url=spec_url,
            spec_effective_from=spec_effective_from,
        )
        dataset.eligible_states = states

        payslips = self.eligible_payslips(company, date_from, date_to, states)
        dataset.eligible_payslip_count = len(payslips)
        if not payslips:
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING, "no_eligible_payslips",
                _("No hay liquidaciones en estado %(states)s para «%(company)s» "
                  "en el período.", states=", ".join(states),
                  company=company.display_name)))

        result = adapter.generate_rows(
            self.env, company, date_from, date_to, payslips)
        # El contrato del adaptador admite `(rows, issues)` o, cuando el motor
        # puede correlacionar cada línea principal con su contrato de forma
        # determinística, `(rows, issues, row_meta)`. `row_meta` es una lista
        # paralela a las líneas **principales** en su orden de aparición; cada
        # entrada lleva `contract_id` y, opcionalmente, `payslip_id`. Ese dato
        # no toca ninguna de las 105 posiciones del TXT.
        if len(result) == 3:
            rows, issues, row_meta = result
        else:
            rows, issues = result
            row_meta = None
        dataset.issues.extend(issues)
        if not rows:
            return dataset

        for index, row in enumerate(rows, start=1):
            if len(row) != previred.FIELD_COUNT:
                dataset.issues.append(previred.Issue(
                    previred.SEVERITY_ERROR, "field_count",
                    _("La línea %(line)s que entregó el motor tiene "
                      "%(found)s campos y la especificación exige "
                      "%(expected)s.",
                      line=index, found=len(row),
                      expected=previred.FIELD_COUNT)))

        records, group_issues = self._group_rows(rows, adapter)
        dataset.issues.extend(group_issues)
        self._attach_contract_meta(records, row_meta, dataset)

        index = self._payslip_index(payslips)
        records = self._enforce_eligibility(records, index, dataset)
        self._match_contracts(records, index, dataset)

        dataset.records = records
        dataset.issues.extend(previred.validate_dataset(dataset))
        self._apply_scope(dataset, departments, allow_without_department)
        return dataset

    # -- agrupación de filas en trabajadores --------------------------------

    def _group_rows(self, rows, adapter):
        """Convierte filas planas en trabajadores con sus anexas.

        La especificación garantiza que una línea anexa va inmediatamente
        después de su principal, así que el agrupamiento es posicional: se
        abre un registro con cada línea principal y las siguientes se le
        adjuntan hasta la próxima. **No** se agrupa por RUT: un trabajador con
        dos contratos elegibles en el mismo período tiene dos líneas
        principales (código `00`) y forma dos registros, cada uno con sus
        propias anexas. Las líneas 01/02/03 son anexas de su principal y no
        cuentan como contratos adicionales.
        """
        records = []
        issues = []
        current = None
        for index, row in enumerate(rows, start=1):
            if len(row) != previred.FIELD_COUNT:
                continue
            line_type = previred.normalize_line_type(
                row[previred.F_LINE_TYPE - 1])
            rut = (row[previred.F_RUT - 1] or "").strip()
            dv = (row[previred.F_DV - 1] or "").strip()

            if line_type == previred.LINE_PRINCIPAL or current is None:
                if line_type != previred.LINE_PRINCIPAL:
                    issues.append(previred.Issue(
                        previred.SEVERITY_ERROR, "orphan_annex",
                        _("La línea %(line)s es anexa (tipo %(type)s) pero no "
                          "hay ninguna línea principal antes; Previred no la "
                          "contabilizaría.", line=index, type=line_type)))
                current = previred.PreviredRecord(
                    rut=rut, dv=dv, principal=row)
                records.append(current)
                continue

            if not adapter.supports_annexes:
                issues.append(previred.Issue(
                    previred.SEVERITY_WARNING, "unexpected_annex",
                    _("El motor «%(engine)s» entregó una línea anexa en la "
                      "posición %(line)s pero no declara soportarlas.",
                      engine=adapter.label, line=index)))
            if previred.rut_key(rut + dv) != previred.rut_key(
                    current.rut + current.dv):
                issues.append(previred.Issue(
                    previred.SEVERITY_ERROR, "annex_rut_mismatch",
                    _("La línea anexa %(line)s pertenece a un RUT distinto "
                      "del de su línea principal.", line=index)))
            current.annexes.append(row)
        return records, issues

    # -- elegibilidad --------------------------------------------------------

    def _payslip_index(self, payslips):
        """`{clave RUT: datos}` de las liquidaciones elegibles.

        Se indexa por RUT porque es lo único que el archivo oficial lleva para
        identificar a la persona.
        """
        payslips.mapped("employee_id.identification_id")
        payslips.mapped("contract_id.department_id.name")
        payslips.mapped("employee_id.department_id.name")

        index = defaultdict(list)
        for payslip in payslips:
            identification = payslip.employee_id.identification_id
            if not identification:
                continue
            key = previred.rut_key(identification)
            department, origin = self._resolve_department(payslip)
            index[key].append({
                "department": department,
                "origin": origin,
                "employee_id": payslip.employee_id.id,
                "payslip_id": payslip.id,
                "company_id": payslip.company_id.id,
                "state": payslip.state,
                "payslip": payslip,
            })
        return dict(index)

    def _enforce_eligibility(self, records, index, dataset):
        """Descarta las filas que el motor emitió pero NO son exportables.

        Es la corrección de fondo sobre el generador de Blueminds, que no
        filtra por compañía ni por estado: aquí se comprueba que cada línea
        principal corresponda a una liquidación realmente elegible.

        La cantidad admitida de líneas principales por RUT es el número de
        **contratos** elegibles distintos de esa persona en la compañía y el
        período, no el de liquidaciones. Si el motor entrega más líneas
        principales que contratos elegibles, se bloquea la generación.
        """
        kept = []
        dropped_other = 0
        generated = Counter(previred.rut_key(r.rut + r.dv) for r in records)
        eligible_contracts = {
            key: {entry["payslip"].contract_id.id for entry in entries
                  if entry["payslip"].contract_id}
            for key, entries in index.items()
        }
        for key, count in generated.items():
            if key not in eligible_contracts:
                continue
            allowed = len(eligible_contracts[key]) or len(index[key])
            if count > allowed:
                dataset.issues.append(previred.Issue(
                    previred.SEVERITY_ERROR, "too_many_principal_lines",
                    _("El motor generó %(generated)s línea(s) principal(es) "
                      "para un RUT con sólo %(allowed)s contrato(s) "
                      "elegible(s) en la compañía y el período. Revise "
                      "duplicados, reliquidaciones o estados.",
                      generated=count, allowed=allowed)))
        for record in records:
            if previred.rut_key(record.rut + record.dv) in index:
                kept.append(record)
            else:
                dropped_other += 1
        if dropped_other:
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING, "dropped_not_eligible",
                _("Se descartaron %(count)s trabajador(es) que el motor "
                  "entregó pero que no corresponden a una liquidación de esta "
                  "compañía en estado %(states)s.",
                  count=dropped_other,
                  states=", ".join(dataset.eligible_states))))
            dataset.dropped_count = dropped_other
        return kept

    # -- correlación línea principal ↔ contrato -----------------------------

    def _attach_contract_meta(self, records, row_meta, dataset):
        """Adjunta a cada registro el `contract_id` que declaró el motor.

        `row_meta` viene del bridge y es paralelo a las líneas **principales**
        en su orden de aparición. Si el motor no lo entrega, no se hace nada:
        la unicidad caerá al respaldo por compañía + período + RUT.
        """
        if not row_meta:
            return
        if len(row_meta) != len(records):
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_ERROR, "engine_meta_mismatch",
                _("El motor entregó %(meta)s descriptor(es) de contrato para "
                  "%(rows)s línea(s) principal(es). No es seguro asociarlos.",
                  meta=len(row_meta), rows=len(records))))
            return
        for record, meta in zip(records, row_meta):
            contract_id = (meta or {}).get("contract_id")
            record.contract_id = contract_id or None

    def _match_contracts(self, records, index, dataset):
        """Empareja cada línea principal con una liquidación elegible.

        Cuando el motor entregó `contract_id`, el emparejamiento es por
        contrato y es determinístico. Sin esa metadata se mantiene el
        emparejamiento posicional anterior, **pero sólo si no es ambiguo**:
        si un RUT tiene varias líneas principales y varias liquidaciones
        elegibles y no hay forma segura de aparearlas, se bloquea con un
        error explícito en vez de asignar por posición en silencio.
        """
        grouped = defaultdict(list)
        for record in records:
            grouped[previred.rut_key(record.rut + record.dv)].append(record)

        for key, group in grouped.items():
            entries = list(index.get(key) or [])
            if not entries:
                continue
            used = set()
            for record in group:
                entry = None
                if record.contract_id is not None:
                    for position, candidate in enumerate(entries):
                        if position in used:
                            continue
                        contract = candidate["payslip"].contract_id
                        if contract and contract.id == record.contract_id:
                            entry = candidate
                            used.add(position)
                            break
                if entry is None:
                    free = [p for p in range(len(entries)) if p not in used]
                    ambiguous = len(group) > 1 and len(free) > 1
                    if ambiguous:
                        dataset.issues.append(previred.Issue(
                            previred.SEVERITY_ERROR,
                            "ambiguous_contract_correlation",
                            _("RUT %(rut)s-%(dv)s: hay varias líneas "
                              "principales y varias liquidaciones elegibles y "
                              "el motor no entregó el contrato de cada línea. "
                              "No se asigna por posición; corrija el motor o "
                              "los datos del período.",
                              rut=record.rut, dv=record.dv)))
                        continue
                    position = free[0] if free else len(entries) - 1
                    entry = entries[position]
                    used.add(position)
                if record.contract_id is None and entry["payslip"].contract_id:
                    record.contract_id = entry["payslip"].contract_id.id
                self._assign_department(record, entry, dataset)
                self._enrich_official_fields(record, entry["payslip"], dataset)

    # -- departamento --------------------------------------------------------

    def _resolve_department(self, payslip):
        """Precedencia documentada: contrato → liquidación → trabajador.

        Es la misma precedencia que usa el Libro de Remuneraciones, para que
        ambos informes agrupen exactamente igual. Se devuelve también el
        origen para poder advertir cuando no vino del contrato, que es la
        fuente que manda.
        """
        contract_department = payslip.contract_id.department_id
        if contract_department:
            return contract_department, "contract"
        payslip_department = getattr(payslip, "department_id", False)
        if payslip_department:
            return payslip_department, "payslip"
        employee_department = payslip.employee_id.department_id
        if employee_department:
            return employee_department, "employee"
        return self.env["hr.department"], "none"

    def _assign_department(self, record, entry, dataset):
        department = entry["department"]
        record.employee_id = entry["employee_id"]
        record.payslip_id = entry["payslip_id"]
        record.company_id = entry["company_id"]
        if department:
            record.department = department.name
            record.department_id = department.id
            # El código lleva el id de la compañía: dos departamentos con el
            # mismo nombre en compañías distintas no pueden colisionar en un
            # nombre de archivo.
            record.department_code = "%s_%s" % (
                previred.slugify_code(department.name, "DEPTO", 32),
                department.id,
            )
        else:
            record.department_code = previred.NO_DEPARTMENT_CODE

        if entry["origin"] == "payslip":
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING, "department_from_payslip",
                _("RUT %(rut)s-%(dv)s: el contrato no tiene departamento; se "
                  "usó el de la liquidación.", rut=record.rut, dv=record.dv),
                  record.department_label))
        elif entry["origin"] == "employee":
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING, "department_from_employee",
                _("RUT %(rut)s-%(dv)s: ni el contrato ni la liquidación "
                  "tienen departamento; se usó el del trabajador.",
                  rut=record.rut, dv=record.dv),
                record.department_label))

    def _enrich_official_fields(self, record, payslip, dataset):
        """Normaliza los campos que los motores antiguos no emiten en v98.

        Los montos usan la misma renta imponible AFP ya conciliada en el
        archivo del motor. No se recalcula la nómina ni se inventa una base.
        """
        for row in record.rows:
            if len(row) == previred.FIELD_COUNT:
                row[previred.F_LINE_TYPE - 1] = previred.normalize_line_type(
                    row[previred.F_LINE_TYPE - 1])
        if len(record.principal) != previred.FIELD_COUNT:
            return

        row = record.principal
        calendar = payslip.contract_id.resource_calendar_id
        # «Horas de la semana» = campo «Tiempo completo de la empresa» del
        # horario (`full_time_required_hours`). Previred valida el sueldo
        # mínimo del campo 27 contra el tipo de jornada del campo 93: una
        # jornada semanal **inferior a 40 h** es parcial (tipo 2) y admite
        # una renta imponible bajo el mínimo legal; 40 h o más es completa
        # (tipo 1) y exige el mínimo. Ticket EMCA agosto 2026, RUT
        # 12588103-3: calendario «Jornada parcial 24 horas» (24 h en «Tiempo
        # completo de la empresa»), rechazado porque salía como tipo 1.
        weekly_values = [
            float(value) for value in (
                getattr(calendar, "full_time_required_hours", 0.0),
                getattr(calendar, "hours_per_week", 0.0),
            ) if value
        ]
        # Las horas contractuales prevalecen cuando cualquiera de las dos
        # métricas del horario prueba que la jornada es parcial. En SyS el
        # calendario real de Karen tiene 24 h efectivas, pero conserva 40 en
        # «Tiempo completo de la empresa» y una marca histórica tipo 1.
        configured_type = getattr(calendar, "previred_workday_type", False)
        workday_type = (
            "2" if any(weekly < 40 for weekly in weekly_values)
            else (configured_type or "1")
        )
        # Previred exige que el campo 93 de cada línea anexa 01/02/03 sea
        # idéntico al de la línea principal 00 del trabajador. Algunos
        # motores recalculan este valor por línea y pueden entregar, por
        # ejemplo, 00=1 y 01=2. La jornada pertenece al contrato, por lo que
        # se normaliza una vez y se propaga al bloque completo.
        for record_row in record.rows:
            if len(record_row) == previred.FIELD_COUNT:
                record_row[previred.F_WORKDAY_TYPE - 1] = workday_type

        self._set_worked_days(record, payslip, dataset)

        # Campo 105: centro de costo del contrato. En SimpleDigital el campo
        # visible como Centro de Costos es analytic_account_id; algunas bases
        # Blueminds usan cost_center_id. Se conserva esa precedencia y se usa
        # el nombre si el maestro no tiene código, evitando exportar vacío.
        # Se translitera a ASCII (ver `previred.strip_accents`): un nombre con
        # tilde («Administración») se codifica en UTF-8 y Previred lo relee
        # como Latin-1, mostrando «AdministraciÃ³n» y rechazando la línea por
        # «Error de formato en el campo Centro de Costos» (ticket PreviRed
        # 2026-08, Agrícola Los Lingues y Megafrut).
        contract = payslip.contract_id
        cost_center = getattr(contract, "analytic_account_id", False) or \
            getattr(contract, "cost_center_id", False)
        cost_center_value = ""
        if cost_center:
            cost_center_value = (getattr(cost_center, "code", False)
                                 or cost_center.name or "")
        cost_center_value = previred.strip_accents(
            str(cost_center_value).strip())
        row[previred.F_COST_CENTER - 1] = cost_center_value[:20]

        # Both layouts use the same family allowance and IPS credit fields.
        self._normalize_family_refund(record, dataset)
        self._sync_family_allowance_ips_credit(record, dataset)

        # The pension reform fields below belong to the v98 layout.
        if dataset.spec_version != "98":
            return

        # Ticket #18, revisión 2 (Servicio de Bienestar / Valentina Parada):
        # en una licencia médica la línea adicional 01 no repite días
        # trabajados, cotización ISL ni RIMA de la principal. Se normaliza
        # después de `_set_worked_days`, que por regla general propaga el
        # campo 13 al bloque completo.
        self._normalize_medical_leave_annexes(record, payslip, dataset)
        self._normalize_mutual_contribution(record, payslip, dataset)

        afp_code = str(row[previred.F_AFP_CODE - 1] or "").strip()
        regime = str(row[previred.F_PENSION_REGIME - 1] or "").strip().upper()
        worker_type = str(row[previred.F_WORKER_TYPE - 1] or "").strip()
        taxable = str(row[previred.F_AFP_TAXABLE - 1] or "0").strip()
        taxable_amount = Decimal(taxable) if taxable.isdigit() else Decimal(0)
        if (regime != "AFP" or worker_type != "0" or not afp_code
                or afp_code in ("0", "00")):
            row[previred.F_LIFE_EXPECTANCY - 1] = "0"
            row[previred.F_PROTECTED_RETURN - 1] = "0"
            return

        def contribution(rate):
            return str(int((taxable_amount * Decimal(str(rate)) / 100)
                           .quantize(Decimal("1"), rounding=ROUND_HALF_UP)))

        # El monto CEV calculado por nómina tiene precedencia porque puede
        # incorporar RIMA en licencias. Blueminds lo guarda como CEV y
        # SimpleDigital como EXP_VIDA. Sólo se usa la tasa legal de respaldo
        # si el motor antiguo no lo dejó ni en el archivo ni en la liquidación.
        current_life = str(row[previred.F_LIFE_EXPECTANCY - 1] or "").strip()
        if not current_life.isdigit() or int(current_life) == 0:
            lines = payslip.line_ids.filtered(
                lambda line: line.code in ("CEV", "EXP_VIDA"))
            payroll_life = sum(lines.mapped("total")) if lines else 0
            if payroll_life:
                row[previred.F_LIFE_EXPECTANCY - 1] = str(int(Decimal(
                    str(payroll_life)).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP)))
            else:
                row[previred.F_LIFE_EXPECTANCY - 1] = contribution(
                    previred.life_expectancy_rate(dataset.period))

        row[previred.F_PROTECTED_RETURN - 1] = contribution(
            previred.protected_return_rate(dataset.period))

        self._set_medical_leave_bases(record, payslip, dataset)

    def _normalize_mutual_contribution(self, record, payslip, dataset):
        """Concilia el aporte Mutual con la renta imponible del campo 97.

        La cotización de accidentes se calcula sobre la renta imponible Mutual
        ya emitida por el motor, sin agregar RIMA: campo 98 = campo 97 por la
        tasa base más la tasa adicional configuradas en la empresa.
        """
        if dataset.spec_version != "98":
            return
        row = record.principal
        if len(row) != previred.FIELD_COUNT:
            return
        mutual_code = str(row[previred.F_MUTUAL_CODE - 1] or "").strip()
        if mutual_code in ("", "0", "00"):
            return
        company = payslip.company_id
        if "rate_base" not in company._fields:
            return
        taxable_raw = str(row[previred.F_MUTUAL_TAXABLE - 1] or "0").strip()
        if not taxable_raw.lstrip("-").isdigit():
            return
        taxable = int(taxable_raw)
        rate = Decimal(str(company.rate_base or 0))
        if "rate_additional" in company._fields:
            rate += Decimal(str(company.rate_additional or 0))
        expected = int((Decimal(taxable) * rate / 100).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP))
        old = str(row[previred.F_MUTUAL_CONTRIBUTION - 1] or "0").strip()
        current = int(old) if old.lstrip("-").isdigit() else 0
        if current == expected:
            return
        row[previred.F_MUTUAL_CONTRIBUTION - 1] = str(expected)
        dataset.issues.append(previred.Issue(
            previred.SEVERITY_WARNING, "mutual_contribution_normalized",
            _("RUT %(rut)s-%(dv)s: cotización Mutual (campo 98) corregida "
              "desde %(old)s a %(new)s = renta imponible Mutual %(taxable)s "
              "× tasa empresa %(rate)s%%. MUEVE MONTOS DECLARADOS: validar "
              "antes de SyS.", rut=record.rut, dv=record.dv, old=current,
              new=expected, taxable=taxable, rate=rate),
            record.department_label))

    def _normalize_family_refund(self, record, dataset):
        """A negative allowance is a CCAF refund (field 24), not a signed 22."""
        for row in record.rows:
            if len(row) != previred.FIELD_COUNT:
                continue
            raw = str(row[previred.F_FAMILY_ALLOWANCE - 1] or "0").strip()
            if not raw.startswith("-") or not raw[1:].isdigit() or int(raw) >= 0:
                continue
            ccaf = str(row[previred.F_CCAF_CODE - 1] or "0").strip()
            existing = str(row[23] or "0").strip()
            if ccaf in ("", "0", "00") or not existing.isdigit():
                dataset.issues.append(previred.Issue(
                    previred.SEVERITY_ERROR, "family_refund_without_ccaf",
                    _("El reintegro de asignación familiar de %(rut)s-%(dv)s "
                      "requiere una CCAF y un monto válido en el campo 24; "
                      "no se descarta el descuento de la liquidación.",
                      rut=record.rut, dv=record.dv), record.department_label))
                continue
            row[23] = str(int(existing) - int(raw))
            row[previred.F_FAMILY_ALLOWANCE - 1] = "0"
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING, "family_allowance_refund",
                _("RUT %(rut)s-%(dv)s: asignación familiar %(amount)s "
                  "informada como reintegro de cargas familiares (campo 24).",
                  rut=record.rut, dv=record.dv, amount=raw), record.department_label))

    # -- asignación familiar por IPS/ex-INP ------------------------------

    def _sync_family_allowance_ips_credit(self, record, dataset):
        """Mirror the declared allowance in the IPS credit for employers without CCAF."""
        for row in record.rows:
            if len(row) != previred.FIELD_COUNT:
                continue
            ccaf_code = str(row[previred.F_CCAF_CODE - 1] or "").strip()
            if ccaf_code not in ("", "0", "00"):
                continue
            allowance = str(row[previred.F_FAMILY_ALLOWANCE - 1] or "").strip()
            if not allowance.isdigit() or int(allowance) == 0:
                continue
            credit_index = previred.F_FAMILY_ALLOWANCE_IPS - 1
            credit = str(int(allowance))
            if row[credit_index] == credit:
                continue
            row[credit_index] = credit
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING, "family_allowance_ips_credit_synced",
                _("RUT %(rut)s-%(dv)s: el descuento por cargas familiares IPS "
                  "(campo 73) se igualó a la asignación familiar (campo 22): %(amount)s.",
                  rut=record.rut, dv=record.dv, amount=credit),
                record.department_label))

    # -- licencia médica: base imponible + RIMA --------------------------

    def _normalize_medical_leave_annexes(self, record, payslip, dataset):
        """Deja en cero 13, 71 y 92 en anexas 01 de licencia médica.

        PreviRed usa esos valores sólo en la línea principal 00. La revisión
        2 del ticket #18 confirmó que copiarlos en la línea adicional 01
        produce un archivo incorrecto, aunque el resto de la anexa esté bien.
        """
        has_medical_leave = any(
            (wd.number_of_days or 0) > 0
            and self._is_medical_leave_entry(wd.work_entry_type_id)
            for wd in payslip.worked_days_line_ids)
        if not has_medical_leave:
            return

        changes = []
        positions = (
            previred.F_WORKED_DAYS,
            previred.F_ISL_ACCIDENT,
            previred.F_RIMA,
        )
        for annex in record.annexes:
            if len(annex) != previred.FIELD_COUNT:
                continue
            line_type = previred.normalize_line_type(
                annex[previred.F_LINE_TYPE - 1])
            if line_type != previred.LINE_ADDITIONAL:
                continue
            for position in positions:
                old = str(annex[position - 1] or "").strip()
                if old not in ("", "0"):
                    changes.append("%s: %s → 0" % (
                        previred.field_label(position), old))
                annex[position - 1] = "0"

        if changes:
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING,
                "medical_leave_annex_zeroed",
                _("RUT %(rut)s-%(dv)s: línea adicional 01 de licencia "
                  "médica normalizada según revisión 2 del ticket #18. "
                  "%(detail)s.", rut=record.rut, dv=record.dv,
                  detail="; ".join(changes)),
                record.department_label))

    def _set_medical_leave_bases(self, record, payslip, dataset):
        """Rebasa las cotizaciones de cargo del empleador sobre imponible + RIMA.

        Regla funcional (tickets S&S 2026-09, Somed / Carolina Medel y
        Servicio de Bienestar / Valentina Parada; valores confirmados por el
        cliente en las respuestas del 2026-09-08):

        * En licencia médica la base de las cotizaciones de cargo del
          empleador es **Renta Imponible AFP del mes (campo 27) + RIMA
          (campo 92)**. Sobre esa base se recalculan con la tasa estatutaria:
          SIS (29), Acc. Trabajo ISL (71, sólo si la línea usa ISL y no
          mutual), Expectativa de Vida (94),
          Renta Imponible Seguro Cesantía (100) y Aporte Empleador Seguro
          Cesantía (102).
        * Ticket #59 (2026-10-07): Rentabilidad Protegida (95) usa sólo el
          imponible del mes, sin RIMA. Conserva el cálculo que ya efectuó
          `_set_reform_fields`, incluso en licencia de mes completo.
        * **No** se tocan la cotización adicional AFP del campo 28 (va sólo
          sobre el imponible del mes) ni la mutualidad (campos 97 / 98), que
          no suma RIMA (usuario, 2026-09-08, conflicto tickets #13 vs #15).
        * Si el motor ya informó la RIMA en el campo 92, se usa ese valor. Si
          no, se calcula en la extracción: `(sueldo base del contrato +
          gratificación legal) / 30 × días de licencia médica del mes`, con
          `gratificación = min(25 % del sueldo base, 4,75 × IMM ÷ 12)`.
          Verificado 2026-09 contra las liquidaciones reales de SyS: Carolina
          Medel (Somed, `986.646 + 219.115` tope IMM = `1.205.761`, 30 días) y
          Valentina Parada (Serv. Bienestar, `(420.000 + 105.000) / 30 × 20 =
          350.000`). Si falta el IMM del período o el sueldo base, no
          recalcula y deja un aviso.

        MUEVE MONTOS DECLARADOS A PREVIRED. Cada override deja un hallazgo
        auditable; requiere validación funcional contra datos reales antes de
        aplicarse en SyS.
        """
        if dataset.spec_version != "98":
            return
        row = record.principal
        if len(row) != previred.FIELD_COUNT:
            return

        regime = str(row[previred.F_PENSION_REGIME - 1] or "").strip().upper()
        worker_type = str(row[previred.F_WORKER_TYPE - 1] or "").strip()
        afp_code = str(row[previred.F_AFP_CODE - 1] or "").strip()
        if (regime != "AFP" or worker_type != "0" or not afp_code
                or afp_code in ("0", "00")):
            return

        def _int(position):
            raw = str(row[position - 1] or "0").strip()
            return int(raw) if raw.lstrip("-").isdigit() else 0

        worked = str(row[previred.F_WORKED_DAYS - 1] or "").strip()
        full_month_leave = worked.isdigit() and int(worked) == 0
        rima = _int(previred.F_RIMA)
        rima_source = "motor (campo 92)"
        if rima <= 0:
            rima, why = self._compute_medical_leave_rima(
                payslip, dataset, full_month_leave=full_month_leave)
            if rima > 0:
                # La RIMA pertenece a la principal 00. En particular, la
                # línea adicional 01 debe llevar campo 92 = 0 (ticket #18,
                # revisión 2).
                row[previred.F_RIMA - 1] = str(rima)
                rima_source = "calculada en la extracción — %s" % why
            else:
                leave_evident = (
                    full_month_leave
                    or "sin línea de licencia médica" not in why)
                if leave_evident:
                    dataset.issues.append(previred.Issue(
                        previred.SEVERITY_WARNING, "medical_leave_rima_missing",
                        _("RUT %(rut)s-%(dv)s: licencia médica y no hay RIMA "
                          "utilizable (el motor no informó el campo 92; "
                          "%(why)s). Los campos 29, 71, 94, 100 y 102 no "
                          "se recalcularon.",
                          rut=record.rut, dv=record.dv, why=why),
                        record.department_label))
                return

        taxable = _int(previred.F_AFP_TAXABLE)
        base = taxable + rima
        fixed_term = bool(getattr(payslip.contract_id, "date_end", False))

        def _contribution(rate):
            return str(int((Decimal(base) * Decimal(str(rate)) / 100)
                           .quantize(Decimal("1"), rounding=ROUND_HALF_UP)))

        changes = []

        def _set(position, value):
            value = str(value)
            old = str(row[position - 1] or "").strip()
            if old != value:
                changes.append("%s: %s → %s" % (
                    previred.field_label(position), old or "0", value))
            row[position - 1] = value

        indicators = self._monthly_previred_indicators(payslip, dataset)
        for position, field, fallback in (
                (previred.F_SIS_CONTRIBUTION, "tasa_sis", previred.sis_rate),
                (previred.F_LIFE_EXPECTANCY, "expectativa_vida",
                 previred.life_expectancy_rate)):
            rate = indicators.get(field) or fallback(dataset.period)
            _set(position, _contribution(rate))
        _set(previred.F_UNEMPLOYMENT_TAXABLE, base)
        _set(previred.F_UNEMPLOYMENT_EMPLOYER,
             _contribution(previred.unemployment_employer_rate(
                 dataset.period, fixed_term)))

        # Cuando el empleador cotiza en el ISL (no en una mutualidad), el
        # accidente del trabajo va en el campo 71 sobre imponible + RIMA, y
        # la mutualidad (97/98) no aplica. El motor a veces deja el campo 71
        # en 0 en licencia de mes completo (caso Somed / Carolina Medel), así
        # que se recalcula siempre que el empleador sea ISL.
        mutual_code = str(row[previred.F_MUTUAL_CODE - 1] or "").strip()
        uses_mutual = mutual_code not in ("", "0", "00")
        if not uses_mutual:
            _set(previred.F_ISL_ACCIDENT,
                 _contribution(previred.isl_accident_rate(dataset.period)))
            if _int(previred.F_MUTUAL_TAXABLE) or _int(
                    previred.F_MUTUAL_CONTRIBUTION):
                _set(previred.F_MUTUAL_TAXABLE, 0)
                _set(previred.F_MUTUAL_CONTRIBUTION, 0)

        if changes:
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_WARNING, "medical_leave_bases_rebased",
                _("RUT %(rut)s-%(dv)s: licencia médica; cotizaciones de cargo "
                  "del empleador recalculadas sobre imponible %(taxable)s + "
                  "RIMA %(rima)s [%(origen)s] = %(base)s. %(detail)s. MUEVE "
                  "MONTOS DECLARADOS: validar antes de SyS.",
                  rut=record.rut, dv=record.dv, taxable=taxable, rima=rima,
                  origen=rima_source, base=base, detail="; ".join(changes)),
                record.department_label))

    #: Tipos de entrada de trabajo que son licencia médica (tabla real de
    #: SyS: `LIC` = «Licencia Médica», `ACCTR` = «Licencia accidente trabajo»).
    MEDICAL_LEAVE_ENTRY_CODES = ("LIC", "ACCTR")

    def _is_medical_leave_entry(self, entry_type):
        code = str(getattr(entry_type, "code", "") or "").strip().upper()
        if code in self.MEDICAL_LEAVE_ENTRY_CODES:
            return True
        name = str(getattr(entry_type, "name", "") or "").strip().lower()
        return bool(getattr(entry_type, "is_leave", False)) and (
            "licencia" in name)

    def _monthly_previred_indicators(self, payslip, dataset):
        """Usa el indicador nativo del período que se declara."""
        if dataset.monthly_indicators is not None:
            return dataset.monthly_indicators
        dataset.monthly_indicators = {}
        if "previred.indicator" not in self.env:
            return dataset.monthly_indicators
        model = self.env["previred.indicator"].sudo()
        start = datetime.strptime(dataset.period, "%Y%m").date()
        domain = [("date", ">=", start),
                  ("date", "<", start + relativedelta(months=1))]
        if "company_id" in model._fields:
            domain.append(("company_id", "in", [False, payslip.company_id.id]))
        indicator = model.search(domain, order="date desc, id desc", limit=1)
        if indicator:
            for name in (*MINIMUM_WAGE_FIELDS, "tasa_sis", "expectativa_vida"):
                if name in model._fields and indicator[name] > 0:
                    dataset.monthly_indicators[name] = Decimal(str(indicator[name]))
        return dataset.monthly_indicators

    def _medical_leave_minimum_wage(self, payslip, dataset):
        """Lee el indicador mensual existente; conserva el respaldo histórico."""
        indicators = self._monthly_previred_indicators(payslip, dataset)
        for name in MINIMUM_WAGE_FIELDS:
            if name in indicators:
                return indicators[name]
        return previred.minimum_wage(dataset.period)

    def _medical_leave_previous_taxable(self, payslip, dataset):
        """T60: última renta con asistencia dentro de los tres meses anteriores.

        GROSS es la renta imponible que declara el motor. Un mes sin días
        trabajados no sirve como renta de referencia aunque tenga algún haber
        residual. Se respeta trabajador, empresa, contrato y estado calculado.
        """
        start = datetime.strptime(dataset.period, "%Y%m").date()
        previous = self.env["hr.payslip"].search([
            ("employee_id", "=", payslip.employee_id.id),
            ("company_id", "=", payslip.company_id.id),
            ("contract_id", "=", payslip.contract_id.id),
            ("date_from", ">=", start - relativedelta(months=3)),
            ("date_to", "<", start),
            ("state", "in", ["verify", "done", "paid"]),
        ], order="date_to desc, id desc")
        for slip in previous:
            attendance = slip.worked_days_line_ids.filtered(
                lambda wd: (wd.number_of_days or 0) > 0 and (
                    wd.work_entry_type_id.code in previred.ATTENDANCE_CODES
                    or previred.is_attendance_label(
                        wd.work_entry_type_id.name, wd.name)))
            if not attendance:
                continue
            taxable = sum(slip.line_ids.filtered(
                lambda line: line.code == "GROSS").mapped("total"))
            if taxable > 0:
                return Decimal(str(taxable)), self._payslip_ref(slip)
        return Decimal(0), ""

    def _compute_medical_leave_rima(self, payslip, dataset,
                                    full_month_leave=False):
        """RIMA cuando el motor no la informó en el campo 92.

        En mes completo, busca renta imponible con asistencia hasta tres meses
        atrás; si no existe, usa sueldo base más gratificación del contrato.
        Los importes informados por el motor conservan precedencia. Devuelve
        `(monto, detalle)`; si falta una fuente necesaria, avisa sin inventarla.

        Fórmula (verificada contra liquidaciones reales de SyS, agosto 2026):
        `(sueldo base contrato + gratificación) / 30 × días de licencia médica
        del mes`, con `gratificación = min(25 % del sueldo base,
        4,75 × IMM ÷ 12)`.
        """
        leave_days = sum(
            wd.number_of_days or 0.0
            for wd in payslip.worked_days_line_ids
            if self._is_medical_leave_entry(wd.work_entry_type_id))
        if leave_days <= 0:
            return 0, "sin línea de licencia médica en la liquidación"
        leave_days = min(Decimal(str(leave_days)), Decimal("30"))
        if full_month_leave:
            taxable, source = self._medical_leave_previous_taxable(payslip, dataset)
            if taxable > 0:
                rima = taxable / 30 * leave_days
                return int(rima.quantize(Decimal("1"), rounding=ROUND_HALF_UP)), (
                    "renta imponible de %s dentro de los tres meses anteriores; "
                    "proporcional a %s días de licencia" % (source, leave_days))
        wage = Decimal(str(getattr(payslip.contract_id, "wage", 0) or 0))
        if wage <= 0:
            return 0, "el contrato no tiene sueldo base"
        gratification = Decimal(0)
        if getattr(payslip.contract_id, "has_gratification", True):
            imm = self._medical_leave_minimum_wage(payslip, dataset)
            if not imm:
                return 0, ("no hay IMM del período %s en el indicador mensual "
                           "ni en el respaldo histórico" % dataset.period)
            gratification = min(wage * Decimal("0.25"),
                                Decimal("4.75") * Decimal(imm) / 12)
        rima = int(((wage + gratification) / 30 * leave_days).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP))
        return rima, (
            "(%s sueldo base + %s gratificación) / 30 × %s días de licencia"
            % (int(wage), int(gratification), int(leave_days)))

    # -- campo 13 «Días Trabajados» ---------------------------------------

    @staticmethod
    def _payslip_ref(payslip):
        """Referencia segura de una liquidación para los mensajes de error.

        Usa el número de documento (`SLIP/491`), que no lleva datos
        personales; si no lo tiene, el id interno.
        """
        return payslip.number or ("#%s" % payslip.id)

    def _set_worked_days(self, record, payslip, dataset):
        """Fija el campo 13 desde la línea de asistencia de la liquidación.

        Regla (documento funcional, corrección 1):

        * La fuente es la línea de días trabajados cuyo tipo de entrada es
          «Asistencia»: se prefiere el código técnico estable
          `WORK100`; si la instalación no lo usa, se acepta una línea cuyo
          Tipo **y** Descripción sean ambos «Asistencia» (normalizados).
        * Se suman **sólo** esas líneas. «Fuera de contrato», licencias,
          permisos, ausencias y vacaciones quedan excluidos siempre. Se
          elimina el respaldo genérico que sumaba toda línea no marcada como
          ausencia (podía incluir «Fuera de contrato» y dar un valor falso).
        * El formato oficial es entero: se redondea HALF_UP la asistencia
          total para la declaración, conservando la liquidación original.
        * El mes previsional Previred es de 30 días: la especificación exige
          `0 =< días =< 30` y el propio generador del proveedor acota con
          `min(30, …)`. Si la suma de asistencia supera 30 (p. ej. un mes
          calendario de 31 días) se acota a 30 y queda una advertencia; no es
          pérdida de dato sino el modelo de 30 días del formato.
        * Si todas las líneas con días son ausencias (p. ej. licencia médica
          todo el mes), el campo 13 es `0`: la persona trabajó 0 días.
        * Una licencia médica con fin de contrato dentro del período también
          declara 0 cuando los únicos días restantes son «Fuera de contrato».
        * Si hay otros días en líneas que no son ausencia ni asistencia (p. ej.
          «Fuera de contrato») y ninguna de asistencia, no se inventa un valor
          (ni días calendario, ni el rango de la liquidación, ni
          «30 − ausencias»): se informa un error preciso que identifica la
          liquidación y las líneas conflictivas.
        * El valor resultante se escribe en **todas** las filas del registro
          (principal y anexas), salvo la línea adicional 01 de una licencia
          médica: la revisión 2 del ticket #18 exige allí campo 13 = 0.
        """
        worked_days_lines = payslip.worked_days_line_ids
        attendance = worked_days_lines.filtered(
            lambda line: (line.work_entry_type_id.code or "")
            in previred.ATTENDANCE_CODES and (line.number_of_days or 0) > 0)
        if not attendance:
            attendance = worked_days_lines.filtered(
                lambda line: previred.is_attendance_label(
                    line.work_entry_type_id.name, line.name)
                and (line.number_of_days or 0) > 0)

        current = str(record.principal[previred.F_WORKED_DAYS - 1] or "").strip()
        value = None
        if attendance:
            total = sum(attendance.mapped("number_of_days"))
            amount = Decimal(str(total))
            days = int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if amount != amount.to_integral_value():
                dataset.issues.append(previred.Issue(
                    previred.SEVERITY_WARNING, "worked_days_rounded",
                    _("RUT %(rut)s-%(dv)s: los días de asistencia de la "
                      "liquidación %(slip)s son %(value)s; el campo 13 "
                      "se redondea a %(days)s días para Previred.",
                      rut=record.rut, dv=record.dv,
                      slip=self._payslip_ref(payslip), value=total, days=min(days, 30))))
            if days > 30:
                dataset.issues.append(previred.Issue(
                    previred.SEVERITY_WARNING, "worked_days_capped",
                    _("RUT %(rut)s-%(dv)s: la asistencia de la liquidación "
                      "%(slip)s suma %(days)s días; el mes previsional "
                      "Previred es de 30 y el campo 13 se acota a 30.",
                      rut=record.rut, dv=record.dv,
                      slip=self._payslip_ref(payslip), days=days)))
                days = 30
            value = str(days)
        elif worked_days_lines:
            positive_days = worked_days_lines.filtered(
                lambda line: (line.number_of_days or 0) > 0)
            non_leave = positive_days.filtered(
                lambda line: not line.work_entry_type_id.is_leave)
            contract = payslip.contract_id
            ended_in_period = (
                contract.state == "close" and contract.date_end
                and payslip.date_from <= contract.date_end < payslip.date_to)
            if not non_leave:
                value = "0"
            elif (ended_in_period
                  and all(line.work_entry_type_id.code == "OUT" for line in non_leave)
                  and any(self._is_medical_leave_entry(line.work_entry_type_id)
                          for line in positive_days)):
                value = "0"
                self._set_terminated_medical_movement(record, payslip, dataset)
            else:
                # Hay líneas con días que no son ausencia ni asistencia (p. ej.
                # «Fuera de contrato»): no se deduce el campo 13 de ellas ni de
                # ninguna otra fuente. Se bloquea con un error trazable.
                dataset.issues.append(previred.Issue(
                    previred.SEVERITY_ERROR, "worked_days_source_missing",
                    _("RUT %(rut)s-%(dv)s: la liquidación %(slip)s tiene días "
                      "en líneas que no son de asistencia (%(lines)s) y "
                      "ninguna línea de asistencia (código %(code)s, o Tipo y "
                      "Descripción «Asistencia») de la que tomar el campo 13.",
                      rut=record.rut, dv=record.dv,
                      slip=self._payslip_ref(payslip),
                      lines=", ".join(sorted(set(
                          non_leave.mapped("work_entry_type_id.name")))),
                      code="/".join(previred.ATTENDANCE_CODES))))

        if value is None:
            # Sin fuente canónica: se conserva lo que entregó el motor (en el
            # motor Blueminds y en las bases de prueba suele ser un valor
            # válido). Si viene vacío, `validate_row` lo marcará como campo
            # obligatorio faltante y el error anterior explica la causa real.
            value = current

        for row in record.rows:
            if len(row) == previred.FIELD_COUNT:
                row[previred.F_WORKED_DAYS - 1] = value

    def _set_terminated_medical_movement(self, record, payslip, dataset):
        """Declare the first movement on the contribution row when days are zero."""
        movement_offset = previred.F_MOVEMENT_CODE - 1
        movement_fields = slice(movement_offset, previred.F_MOVEMENT_TO)
        principal_movement = record.principal[movement_offset].strip()
        if principal_movement in ("3", "03"):
            return

        # Only a movement-only annex may be moved. If this row also carries
        # amounts or elections, require review instead of dropping them.
        repeated_worker_fields = {
            previred.F_FAMILY_BRACKET, 19, 20, 21, 25,
            previred.F_HEALTH_CODE, 78, previred.F_CCAF_CODE,
            previred.F_WORKDAY_TYPE, previred.F_COST_CENTER,
        }
        if principal_movement in previred.MOVEMENT_NONE:
            for annex in record.annexes:
                if (len(annex) != previred.FIELD_COUNT
                        or previred.normalize_line_type(annex[previred.F_LINE_TYPE - 1])
                        != previred.LINE_ADDITIONAL
                        or annex[movement_offset].strip() not in ("3", "03")
                        or any(str(value or "").strip().strip("0")
                               for field, value in enumerate(
                                   annex[previred.F_MOVEMENT_TO:], previred.F_MOVEMENT_TO + 1)
                               if field not in repeated_worker_fields
                               or value != record.principal[field - 1])):
                    continue
                try:
                    start, end = (datetime.strptime(value.replace("/", "-"), "%d-%m-%Y").date()
                                  for value in annex[movement_offset + 1:previred.F_MOVEMENT_TO])
                except ValueError:
                    continue
                start = max(start, payslip.date_from)
                end = min(end, payslip.contract_id.date_end)
                if start <= end:
                    record.principal[movement_fields] = [
                        annex[movement_offset], start.strftime("%d-%m-%Y"), end.strftime("%d-%m-%Y"),
                    ]
                    record.annexes.remove(annex)
                    return

        dataset.issues.append(previred.Issue(
            previred.SEVERITY_ERROR, "terminated_medical_movement_missing",
            _("La liquidación %(slip)s con licencia y término de contrato requiere "
              "el movimiento de licencia médica en la línea principal.",
              slip=self._payslip_ref(payslip))))

    # -- alcance -------------------------------------------------------------

    def _apply_scope(self, dataset, departments, allow_without_department):
        """Filtra por departamento y aplica la política de «sin departamento».

        Por defecto un trabajador sin departamento **bloquea** la generación:
        repartir el archivo dejaría fuera a esa persona sin que nadie lo note.
        Sólo una opción explícita del asistente permite agruparlos aparte, y
        queda registrada en la auditoría.
        """
        orphans = dataset.without_department
        if orphans and not allow_without_department:
            dataset.issues.append(previred.Issue(
                previred.SEVERITY_ERROR, "without_department",
                _("%(count)s trabajador(es) no tienen departamento. Asigne el "
                  "departamento en su contrato, o marque «Permitir "
                  "trabajadores sin departamento» para agruparlos en un "
                  "archivo «%(label)s».",
                  count=len(orphans), label=previred.NO_DEPARTMENT_LABEL)))

        if departments:
            selected_ids = set(departments.ids)
            kept = []
            dropped = 0
            for record in dataset.records:
                if record.department_id in selected_ids:
                    kept.append(record)
                elif not record.department and allow_without_department:
                    kept.append(record)
                else:
                    dropped += 1
            dataset.records = kept
            if dropped:
                dataset.issues.append(previred.Issue(
                    previred.SEVERITY_WARNING, "scope_filtered",
                    _("%(count)s trabajador(es) quedaron fuera del archivo "
                      "por la selección de departamentos.", count=dropped)))

    # -- utilidades ----------------------------------------------------------

    @staticmethod
    def _company_vat(company):
        """RUT de la compañía para el nombre del archivo."""
        vat = company.vat or company.partner_id.vat or ""
        return previred.vat_code(vat)

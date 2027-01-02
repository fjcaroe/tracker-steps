# Operación y publicación de Odoo

### T401 — Planificación semanal y órdenes de producción

Gestión y Costos permite distribuir las tareas del presupuesto agrícola por
semana, conservar los históricos y generar una OP por presupuesto, especie y
semana. La OP permite enlazar los seis documentos operativos nativos desde
sus propios formularios. Se comprobó la conservación de los IDs y la auditoría
histórica, sin aprobar planes ni crear OP durante la instalación.

Publicado el 01-01-2027 en Desarrollo, Cerro El Plomo y QA-Cerro. Paquete certificado
`8c4ea10d383f0f108dd36b1c3a7af8be4e8abb63`, SHA-256
`eb28ac0fec4930b086860738041b5b297de78f77100713b7fec7cb4a5da4c4f3`.
Módulos `step_management_costs` 18.0.21.2.2, `step_budget_design` 18.0.1.5.2 y
`step_weekly_production_orders` 18.0.1.0.0. Las copias frescas de Desarrollo,
Cerro y QA-Cerro aprobaron 319 pruebas cada una. En Cerro se ensayó y aplicó el
calendario nativo del plan reportado, conservando los 17 IDs originales,
con 181 tareas nuevas y dos semanas obsoletas anuladas con motivo. El flujo
se comprobó mediante HTTPS en los tres ambientes activos, incluidos los menús,
los seis formularios y el plan real en Cerro. Respaldos de instalación
`management_development_20270101T215917Z`, `management_cerro_20270101T220725Z` y
`management_qa-cerro_20270102T010215Z`.
Evidencia privada en `/opt/steps-validation/management_{development,cerro,qa-cerro}_t401_8c4ea10d`,
`/opt/steps-validation/t401-af794396-calendar/calendar-case` y
`/opt/steps-validation/t401-26cfbf32-http`.

QA-Cerro se homologó con el mismo paquete certificado tras la instrucción del
usuario de continuar la entrega pendiente. Se conservaron los datos de
capacitación y el aislamiento, con cron y correo inactivos, y se comprobó la
paridad de versiones y código efectivo de los tres módulos. Evidencia de
paridad en `/opt/steps-validation/t401-8c4ea10d/cerro-parity.json` y prueba
HTTPS de QA-Cerro en `weekly-http-qa-cerro-20270102T010703Z/proof.json`.


### T400 — Facturación de fruta embalada convertida a granel

La compra mensual excluye las tarjas E que se convirtieron a granel mediante
Cambiar a fruta a proceso. Incluye las tarjas C y sus procesos según la base
seleccionada, conserva las E no convertidas de una recepción parcial y
protege las compras históricas activas contra la duplicación de facturas.
En Proformas de compra se habilita Actualizar fruta convertida para
borradores por recepciones sin documentos de compra o factura vinculados.
La actualización usa el vínculo nativo de conversión, la lista mensual y
el tipo de cambio del borrador, manteniendo las demás fuentes. Los anticipos
existentes conservan sus fuentes y documentos originales.

Publicado el 31-12-2026 en Desarrollo y Cerro El Plomo.
`step_packing_producer_change` 18.0.1.4.5, candidato certificado
`af6423dcd47cb5d117f13a874ab72df9e0109cdd`, SHA-256
`48b7d441356b66c686fb523744a67890b6f524dd92294fbfc94ca82a82142ce3`.
Las copias frescas de ambos destinos aprobaron las 27 pruebas y validaciones
de menús, permisos y formularios. En la copia de Cerro se ensayó la
sustitución completa de las cuatro fuentes embaladas por sus fuentes a granel,
con 2.531,48 kg y sin variar el neto de la proforma. Se aplicó el mismo flujo
nativo en Cerro, sin modificar stock ni anticipos históricos y sin facturas.
Evidencia privada `/opt/steps-validation/t400-af6423dc/actual-billing` y
`management_{development,cerro}_t400_af6423dc`. Respaldos
`management_development_20261231T100457Z`,
`management_cerro_20261231T100704Z` y
`t400_packed_fruit_20261231T100840Z` en `/opt/steps_backups`.

### T399 — Anulación de una recepción de fruta embalada

Packing → Recepciones → Fruta embalada incorpora Anular recepción para
un responsable de Packing e Inventario. Exige un motivo, stock íntegro y sin
reservas y trazabilidad sin procesos, despachos, conversiones ni documentos
irreversibles. Devuelve las cantidades nativas por producto, lote, propietario
y tarja, comprueba la compensación de valoración y conserva la recepción
original realizada con su devolución vinculada. Las tarjas anuladas quedan
sin stock y se excluyen de nuevas proformas. Con permisos de Contabilidad
retira solo las fuentes de proformas no aprobadas ni facturadas, conservando
las cantidades, precios y documentos restantes.

Publicado el 31-12-2026 en Desarrollo y Cerro El Plomo. Módulo
`step_packing_producer_change` 18.0.1.4.4, paquete certificado
`408b8da043fe534fa65400f027261c91217d3c18`, SHA-256
`8b06a7d088aa68e5e386493fad13709b3f8347a4919ce6ddc9a86148671e9548`.
Las copias frescas de ambos destinos aprobaron 27 pruebas cada una, más la
verificación de los formularios, permisos y trazabilidad. En la copia de
Cerro se ensayó la anulación completa de la recepción reportada y la
corrección de su proforma en borrador. Se aplicó el mismo flujo nativo en
Cerro con respaldo independiente y bloqueo compartido, sin crear factura.
Evidencia privada en `/opt/steps-validation/t399-408b8da0/actual-cancel`,
copias certificadas `management_{development,cerro}_t399_408b8da0`.
Respaldos `management_development_20261231T095310Z`,
`management_cerro_20261231T095545Z` y
`t399_packed_fruit_20261231T095730Z` en `/opt/steps_backups`.
El script `tools/ops/apply_packed_fruit_ticket.py` exige identidad del
expediente privado y coincidencia del paquete certificado antes de aplicar
la operación nativa. No repetir sobre un registro ya anulado.

### T397 y T398 — Historial de stock de fruta y cuadratura de importación

Packing → Informes → Stock de fruta e historial presenta una fila por la
tarja C original, incluyendo saldos cero. Las divisiones conservan sus folios
físicos y el vínculo nativo del repaletizado. La migración incorpora únicamente
el vínculo histórico de las partes, sin reescribir cantidades, fechas ni
usuarios de modificación. La compañía de una tarja histórica sin compañía
nativa se obtiene de su recepción. El formulario de tarja muestra las OT
cerradas, folios aplicados, cajas y kilos. Las cantidades se expresan en la
unidad de inventario, usando kilos si un pallet contiene varias unidades.

El importador de procesos conserva el consumo proporcional por cajas de T202.
Cuando falla la cuadratura, indica kilos Excel y calculados por tarja, total
de entrada, exportación, comercial, precalibre, desecho, sobrepeso, salida
total y merma. En los pallets preexistentes solo considera el aporte de la OT.

Publicado el 30-12-2026 en Desarrollo y Cerro El Plomo.
`step_packing_ticket_revision` **18.0.1.2.21**, candidato certificado
`e221b548e2ce8f1aa8bc9e0445337ce84f4dae49`, SHA-256
`f6824979c86343c9eaac3a606f16a6e804a81d2171febb7801a11e2fc1d784d9`.
Paquete `reception-excel` mediante `build_management_release.py` y
`manage_management.py`. Las copias frescas de ambos destinos aprobaron
14 pruebas cada una y conservaron los registros de negocio originales.
En Cerro se enlazaron 16 divisiones históricas y 32 partes. Los menús,
listas y formularios se verificaron por HTTPS con perfiles autorizados;
el caso real de consumo parcial cuadró tanto en la copia como en el
servicio productivo. La OP reportada fue corregida y cerrada por el
solicitante antes de la publicación. No se crearon ni validaron movimientos
de negocio durante la entrega.

Respaldos `/opt/steps_backups/management_development_20261230T214610Z`
y `/opt/steps_backups/management_cerro_20261230T214851Z`. Certificados
`management_development_t397398_e221b548` y
`management_cerro_t397398_e221b548`. Evidencia HTTPS y comprobación activa
en `/opt/steps-validation/t397398-e221b548`. El verificador
`tools/ops/verify_fruit_stock_history_http.py` comprueba lista, formulario,
menús, saldos y una tarja existente opcional; revoca las sesiones temporales.

### T396 — Listas mensuales de fruta en pesos y dólares

Packing → Facturación → Listas de precios productores y Preparar compra mensual
de fruta permiten listas nativas en **CLP y USD**. El selector se llama Lista de
precios. Se conservan empresa, especie, calibre, vigencia, exclusiones, trazabilidad,
impuestos y controles de duplicados. La conversión utiliza la moneda de la lista,
la moneda de la compañía y la fecha de proforma; una lista en CLP en una compañía
CLP mantiene sus importes. Las listas y reglas existentes conservan sus IDs.

Publicado el 30-12-2026 en Desarrollo, Cerro El Plomo y QA-Cerro. Módulo
`step_producer_advances` **18.0.1.2.9**, paquete certificado
`68302bbb346844bb05a4cb17ac32660463ef2f94`, SHA-256
`9d9eba272e629d5c47534650fbdbc4335fdc2f5fdf0b2f7f701377b6c928fabc`.
La actualización acotada utiliza `build_management_release.py --kind
advance-price-validation` y `manage_management.py` con el mismo tipo.

Las copias frescas de los tres destinos aprobaron 56 pruebas cada una,
incluidos la selección de CLP, proforma, aprobación, factura en borrador,
reintento y conversión única desde USD con importes en CLP comprobados.
`verify_monthly_price_currency_http.py` comprobó los menús y formularios
servidos y la lista preexistente del caso en la sucursal de Cerro. Las sesiones
se revocaron. Código y versión de Cerro y QA-Cerro coinciden y se conservó
el aislamiento de la copia de capacitación. No se emitieron facturas reales.

Respaldos decodificados `management_development_20261230T170138Z`,
`management_cerro_20261230T170727Z` y
`management_qa-cerro_20261230T171307Z`, bajo `/opt/steps_backups`.
Evidencia privada en `/opt/steps-validation/monthly-prices-68302bbb`.

### T394 y T395 — Asistencia vigente al recalcular nómina

`step_payroll_attendance_refresh` amplía el motor instalado sin actualizar
los otros módulos de nómina. Calcular hoja vuelve a consultar las entradas
de trabajo vigentes y elimina de los días calculados las ausencias retiradas.
Una ausencia aprobada vinculada al maestro no remunerado se incorpora también
cuando no se generó su entrada después del término de contrato. Conserva
los maestros, contratos, entradas adicionales y fuentes de asistencia.
El cálculo admite solamente liquidaciones abiertas y protege las pagadas,
confirmadas, bloqueadas y con asiento publicado.

El solicitante indicó el 30-12-2026 publicar primero en **SyS**, por el pago
de sueldos del día. Esta excepción cambia el orden de publicación: exige
certificación previa del mismo paquete en una copia fresca de Desarrollo y
de SyS. Después se homologan Desarrollo, Cerro y QA-Cerro, conservando los
ejercicios y el aislamiento de la copia del cliente. Demo-SYS conserva su
alcance y no recibe esta entrega por inferencia.

Preparar con `build_management_release.py --kind payroll-attendance
--attendance-refresh --environment sys` y usar `manage_management.py` con
los mismos argumentos de alcance. Para la publicación inicial de SyS,
`--development-proof` identifica el certificado de la copia de Desarrollo.
La comprobación activa de menú, acción, formulario y lectura del recibo se
realiza con `verify_payroll_refresh_http.py`; sus sesiones se revocan.

Publicado el 30-12-2026, primero SyS y después Desarrollo, Cerro y QA-Cerro.
Versión **18.0.1.0.0**, paquete certificado
`3624547ed03530201da18579a0fbdffd5d0a1b2c`, SHA-256
`e5e2bafa1afc43227bedaa7002b46ad831389b6c27857aac06870fd7af3e9b5f`.
Cada copia fresca aprobó siete pruebas. Se comprobaron los menús y formularios
activos y la paridad de código de Cerro y QA-Cerro. En SyS se ensayó y aplicó
la recalculación nativa de los recibos abiertos reportados, con verificación
de los días y del líquido cero del caso de inasistencia total. Los ejercicios,
permisos y aislamiento de QA-Cerro se conservaron.

Respaldos decodificados `management_sys_20261230T163200Z`,
`management_development_20261230T163425Z`,
`management_cerro_20261230T163858Z` y
`management_qa-cerro_20261230T164526Z`, bajo `/opt/steps_backups`.
Evidencia privada en `/opt/steps-validation/payroll-refresh-3624547e`.


### T393 — Convertir fruta embalada a fruta a proceso

Packing → Recepciones → Fruta embalada → Cambiar a fruta a proceso permite
al responsable de Inventario y Packing seleccionar todas o algunas tarjas E
validadas, indicar el producto y embalaje de granel, los envases reales y
el motivo. Genera una entrada a proceso realizada con la guía, origen,
folios, variedad y kilos de la recepción original. La tarja E histórica
queda repaletizada y sin existencia. La tarja C conserva el mismo folio,
su vínculo de origen, el propietario del stock y la trazabilidad nativa
de los movimientos, lotes y recepción.

El ingreso C se excluye de las fuentes comerciales de recepción. Los
documentos de compra y anticipos conservan las tarjas E originales,
sus cantidades e importes. Una OT de fruta convertida se excluye de la
compra mensual por proceso; una OT mixta requiere revisar la distribución
comercial. Se exige stock íntegro y sin reservas y conciliación de la
valoración de los movimientos.

Publicado en Desarrollo y Cerro El Plomo el 29-12-2026 (Santiago).
Módulo `step_packing_producer_change` **18.0.1.4.2**, paquete certificado
`743d9c20a10137025feb4c64df2e3102a49a1f8a`, SHA-256
`40da4729024b27ff623862308eddd95e6f78d5d7ec55a615c690bd91408aba97`.
Usar `build_management_release.py --kind producer-change` y
`manage_management.py` con ese mismo tipo. Las copias frescas
`MANAGEMENT_QA_DEVELOPMENT_t393_743d9c20` y
`MANAGEMENT_QA_CERRO_t393_743d9c20` aprobaron 26 pruebas cada una.
En la copia de Cerro se ensayó la selección parcial del caso real, se
validó la resolución de las tarjas C por el importador de procesos y
se comprobó la igualdad de los documentos de compra y del historial
original. El ensayo se revirtió. Se verificaron los formularios y menús
en los destinos activos con perfiles existentes de Packing. Respaldos
`/opt/steps_backups/management_development_20261229T235449Z` y
`/opt/steps_backups/management_cerro_20261229T235730Z`.
Evidencia privada en
`/opt/steps-validation/management_development_t393_743d9c20` y
`/opt/steps-validation/management_cerro_t393_743d9c20`.


La revisión 2 hereda las dos fechas de la recepción embalada al validar
una conversión a fruta a proceso. El panel excluye las tarjas E convertidas
de las recepciones embaladas y del total de exportación, con el mismo filtro
en las tarjetas y sus acciones nativas. El historial de la E y los documentos
comerciales se conservan.

Publicado el 30-12-2026 en Desarrollo y Cerro El Plomo. Módulo
`step_packing_producer_change` **18.0.1.4.3**, paquete `7d317dee`,
SHA-256 `2644f672433c877db913aae93352a3c82419d6a3a5785e54879eb8cbdf78ea7f`;
`step_packing_dashboard` **18.0.1.0.9**, paquete `cafef6c2`, SHA-256
`2138d2b577da461df3387a6a1593347692108e83d4dfe31abbb88a05b9a98c56`.
Se certificaron ambos paquetes por separado en copias frescas de Desarrollo
y de Cerro (26 y 14 pruebas por destino respectivamente), junto con sus
menús, formularios y acciones nativas. Evidencia privada en
`management_{development,cerro}_t393r2_dates_7d317dee` y
`management_{development,cerro}_t393r2_panel_cafef6c2` bajo
`/opt/steps-validation`. Respaldos adicionales de publicación en
`/opt/steps_backups/management_cerro_20261230T040738Z`,
`management_development_20261230T012327Z`,
`management_development_20261230T041425Z` y
`management_cerro_20261230T041556Z`.

La corrección puntual autorizada de las fechas de cabecera del ingreso
convertido se certificó e hizo idempotente en una copia fresca de Cerro
con `tools/ops/correct_packed_conversion_dates.py rehearse`, y se aplicó
con `apply` usando el mismo plan privado, respaldo y bloqueo compartido.
La verificación activa confirmó ambas fechas locales al día autorizado,
la trazabilidad de las cuatro tarjas, las acciones del panel y la conservación
de inventario y compras. Certificado y evidencia privada del respaldo en
`/opt/steps-validation/t393-date-repair-cafef6c2-r2`.


### T392 — Corrección de producto después de cambiar productor

Packing → Recepciones → Fruta a proceso → Corregir producto admite las
tarjas C cuyo historial posterior corresponde a los ajustes de propietario
realizados por Cambiar productor de esa misma recepción y tarja. Conserva
el propietario vigente, las cantidades, los lotes, el historial original
y los movimientos auditados. Se mantienen las validaciones de stock
íntegro, ubicación original, reservas, proformas, procesos, despachos,
repaletizados y movimientos ajenos a las correcciones.

Publicado el 29-12-2026 en Desarrollo y Cerro El Plomo, módulo
`step_packing_reception_revision` **18.0.1.3.12**, candidato certificado
`72af84af19eaa1549a026628b3981416308fa0a1`, SHA-256
`3ca22382d89a71dc4721d709ea0210a030b3dd8ed0c7b4354a0b1ee4e131026c`.
Paquete `reception-lots` de `build_management_release.py`. Usar
`manage_management.py qa development` y `compatibility cerro` para
certificar el mismo paquete antes de `deploy`. Las copias frescas
`MANAGEMENT_QA_DEVELOPMENT_t392_lots_72af84af` y
`MANAGEMENT_QA_CERRO_t392_lots_72af84af` aprobaron 32 pruebas por destino,
menús y formularios nativos. En la copia privada de Cerro se corrigieron
las cuatro tarjas del caso real con ocho movimientos, conservando el stock
íntegro y el historial de cambio de productor; se revirtió la prueba.
Respaldos `/opt/steps_backups/management_development_20261229T203130Z` y
`/opt/steps_backups/management_cerro_20261229T203417Z`.
Evidencia en `/opt/steps-validation/management_development_t392_lots_72af84af`
y `/opt/steps-validation/management_cerro_t392_lots_72af84af`.


### T391 — Cartola por cliente de bandejas

Operación de vivero → Bandejas → Cartola por cliente abre el Libro de
Existencias con Contacto obligatorio debajo de Empresa, filtro de bandejas
retornables, período, categorías, productos, bodegas y ubicaciones. Los
movimientos se seleccionan mediante el contacto nativo del picking o, en
su ausencia, del movimiento. Los productos se agrupan con saldo inicial,
entradas, salidas, valores y saldo final del contacto desde la perspectiva
de la empresa. La valoración de los traslados conserva el promedio
histórico de toda la empresa. Los PDF y Excel muestran el título y contacto
seleccionado. El PDF usa el layout nativo de Odoo con UTF-8.

Publicado exclusivamente en Desarrollo, donde está configurada Viveros
Agroplant SpA, el 29-12-2026. Módulos `step_stock_inventory_ledger` y
`step_nursery_inventory_ledger` **18.0.1.1.0**, candidato certificado
`b60d3cd448a525f8ecdc1fe3e4c29bc61b58a990`, huellas de paquete
`d102f11fc697798bd0f4e4c076847da3b1a16e9c2a5d99397bde45a5434b8ddd` y
`ef7cfaa6dd9b50a86f7bb5bff3088beb62b3dfda03ae72b50448b1d27d696f1d`.
Usar `tools/ops/release_inventory_ledger.py development <commit> --upgrade`
para certificar en copia fresca, y el mismo comando con `--publish` para
publicar. Pasaron cinco pruebas, formulario y menú nativos, PDF y Excel
con seis movimientos de bandejas de un contacto real; saldo de movimientos
-98 unidades y -117.600 CLP del 1 al 29 de diciembre. El libro general
mantuvo 3.700 unidades y CLP 3.700.000 del ejemplo anterior. Sesiones
temporales revocadas, datos de inventario preservados y respaldo
completamente decodificado en
`/srv/odoo-data/managed-ticket-artifacts/t388-inventory-ledger/nursery-dev_ldb60d3cd4/publish-20261229T135745Z`.
Evidencia de copia y publicación en la etapa `nursery-dev_ldb60d3cd4`.


El adjunto de correcciones de forma del mismo ticket se publicó en Desarrollo
el 29-12-2026, módulos `step_stock_inventory_ledger` y
`step_nursery_inventory_ledger` **18.0.1.1.1**, candidato certificado
`4264d25eedb6e5e825689630efbd6e2be0c08397`. En la Cartola por cliente,
PDF y Excel muestran cantidades con dos decimales, valores en CLP sin
decimales, precios de entrada y promedio con tres decimales y totales
alineados a la derecha debajo de sus columnas. Las cinco pruebas de la
copia fresca y el flujo HTTP real del menú 2082, acción 2411 y formulario
7555 fueron correctos. Los seis movimientos del ejemplo del cliente
concilian -98 unidades y CLP -117.600. El PDF publicado fue idéntico
visualmente al certificado y el Excel coincidió en valores y formatos.
Huellas de los módulos `328fe57549f630cea3d139e836976130b864f6194317e9d78ddfa396f1051d29`
y `bc680f8ba15c0ecea20fbf0cf6ec17be71ac921b75e96d8ecacf4ff73ea4c3c7`.
Respaldo decodificado `nursery-dev_ld4264d25e/publish-20261229T152106Z` y
verificación activa `nursery-dev_ld4264d25e/live-20261229T152159Z`, bajo
`/srv/odoo-data/managed-ticket-artifacts/t388-inventory-ledger`.


### T390 — Fechas en la corrección de recepciones embaladas

Packing → Recepciones → Fruta embalada → Corregir recepción muestra la
Fecha prevista y la Fecha efectiva nativas, precargadas y editables. El
responsable de Inventario con permiso de modificación de Packing puede
corregir las fechas de cabecera con motivo y auditoría. Se conservan los
movimientos, fechas de inventario, quants y valoración histórica. Una
recepción antigua sin embalaje admite corregir solo las fechas. Los cambios
de producto/embalaje siguen exigiendo sus maestros. Un anticipo en borrador
se regenera con su lista y período originales; si las fechas salen de ese
período, se cancela y prepara de nuevo de forma explícita. Las proformas
que no admiten regeneración conservan el bloqueo de corrección.

Publicado el 29-12-2026 en Desarrollo y Cerro El Plomo, módulo
**18.0.1.4.1** `step_packing_producer_change`, commit certificado
`4e879b2e48d7cb2579b953d2a2834d757d92b613`, SHA-256 de paquete
`2cd75ca9ae0989f8dea1037648693b7c995b56d2a5ea6c4c1665e2ccdc5ce059`.
Paquete `producer-change` con `build_management_release.py` y
`manage_management.py`. Las copias frescas
`MANAGEMENT_QA_DEVELOPMENT_t390_4e879b2e` y
`MANAGEMENT_QA_CERRO_t390_4e879b2e` aprobaron 25 pruebas por destino,
formulario y menú nativos. La prueba privada de Cerro cambió ambas fechas
en una recepción real elegible, comprobó los movimientos y saldos y
revirtió la prueba. El ejemplo del adjunto conservó el bloqueo de su
proforma vinculada. Respaldos
`/opt/steps_backups/management_development_20261229T133604Z` y
`/opt/steps_backups/management_cerro_20261229T133838Z`. Evidencia en
`/opt/steps-validation/management_development_t390_4e879b2e` y
`/opt/steps-validation/management_cerro_t390_4e879b2e`.


### T389 — Resumen histórico de procesos en el panel de Packing

Las tarjetas Kilos procesados y Kilos exportación packing consultan los
campos nativos de kilos a proceso y de exportación de las OT cerradas,
costeadas o contabilizadas, con la empresa, especie y fecha de proceso del
filtro. Así conservan los kilos originales en la OT cuando una tarja
resultante es repaletizada parcialmente. Ambas tarjetas abren la acción
nativa Resumen de procesos con las mismas OT, lista y formulario.

Publicado en Desarrollo y Cerro El Plomo el 28-12-2026 (Santiago),
`step_packing_dashboard` **18.0.1.0.8**, commit certificado
`d6b0be2174f85b2ff242a222fba2f6009cdd21c7`, SHA-256 del paquete
`df6d4b6769c36a18c4bedde7235eae81da4faf23bc8ca9cc79461e0040c50634`.
Las copias `MANAGEMENT_QA_DEVELOPMENT_t389_d6b0be21` y
`MANAGEMENT_QA_CERRO_t389_d6b0be21` aprobaron 13 pruebas cada una y
preservaron datos de negocio. Se verificó la versión y el panel servido en
ambos destinos con las dos tarjetas, sus listas y formularios reales.
Respaldos decodificados `/opt/steps_backups/management_development_20261229T005830Z`
y `/opt/steps_backups/management_cerro_20261229T010117Z`.

Fruit Services, T2627: 14 OT cerradas, 163.579,32 kg a proceso y
106.940,00 kg de exportación, concordantes con Resumen de procesos de
ese rango. Las otras ocho OT de la captura tienen fechas de proceso de
diciembre de 2025, aunque consumos y salidas se registraron en diciembre
de 2026. Aportan 69.159,00 y 35.175,00 kg respectivamente. El solicitante
confirmó en el mensaje 12040 conservar día y mes y cambiar 2025 a 2026.
La corrección de datos `tools/ops/correct_packing_process_year.py`, commit
`1b079d40`, se certificó en una copia fresca de Cerro y se aplicó el
29-12-2026 UTC con respaldo decodificado y bloqueo. Conserva las fechas
nativas anteriores, los estados cerrados, los movimientos, tarjas, kilos,
valoración y contabilidad. Se comprobó la repetición sin nuevos cambios.
El panel y Resumen de procesos del rango T2627 ahora concilian 22 OT,
232.738,32 kg procesados y 142.115,00 kg de exportación. Evidencia privada
en `/opt/steps-validation/t389-date-1b079d40`.


### T388 — Libro de Existencias por producto

Inventario → Reportes → Libro de Existencias permite seleccionar varias
categorías, productos, bodegas y ubicaciones con sus sububicaciones, un rango
de fechas y la empresa activa. Genera PDF y Excel con saldo inicial,
movimientos, cantidades, valores, costo de entrada y promedio histórico.
La valorización concilia con las capas nativas de Odoo por empresa; las fechas
de las capas son las de creación y los traslados internos se valorizan al
promedio histórico de la empresa. Los ajustes sin cantidad se distribuyen
por las existencias positivas a la fecha. Cuando no tienen ubicación
atribuible se conservan en el total de empresa. Los saldos por ubicación son
la distribución histórica de la valorización nativa. La operación requiere
el grupo nativo responsable de inventario y no crea movimientos contables ni de stock.

En Desarrollo se agregó además Operación de vivero → Bandejas → Libro de
Existencias, limitado al marcador nativo de bandejas retornables del producto.
Cerro conserva únicamente el módulo principal porque no tiene instalado
Operación de vivero.

Publicado en Desarrollo y Cerro El Plomo el 28-12-2026 (Santiago), versión
**18.0.1.0.0**, commit certificado
`180f695abe673afc9aeb853326952f804e52a102`.
SHA-256 de `step_stock_inventory_ledger`
`64695c1d03d4fb00e378077ec0ba7afea6608d23857a38fde403c99f373ec5fc`.
Puente `step_nursery_inventory_ledger`, exclusivamente Desarrollo,
`026d7b8d89c42fc346dc976cbf14b4c4fe79a17535427a2d3fc316302bfde421`.

`tools/ops/release_inventory_ledger.py` certificó cuatro pruebas en cada
copia reciente, incluida la entrada, traslado interno, salida, ajuste de
valoración, saldo inicial y exportaciones. Se verificaron los menús, la
acción, el formulario, y la descarga PDF y Excel con perfiles existentes en
las copias y destinos publicados. El ejemplo Urea de Desarrollo (del
01-11 al 22-12-2026) concilia 3.700 kg y CLP 3.700.000 tanto en la empresa
como en BD1/Stock. Se conservan evidencias y respaldos bajo
`/srv/odoo-data/managed-ticket-artifacts/t388-inventory-ledger`, etapas
`nursery-dev_ld180f695a/publish-20261229T003255Z` y
`nursery-dev_lc180f695a/publish-20261229T003530Z`.


### T387 — Documento proveedor en formulario de bodega

`step_stock_supplier_document` 18.0.1.0.0 agrega **Documento proveedor**,
un campo opcional del traslado nativo para registrar el número de la guía o
factura del proveedor. Se ubica después de Documento origen en las entradas
y los traslados internos, admite ceros iniciales y conserva el folio fiscal,
la referencia de origen y los movimientos de stock. No se copia a otra
operación al duplicar el traslado; permite registrar el documento incluso
cuando la operación ya fue realizada, salvo que esté cancelada.

Publicado únicamente en Desarrollo el 28-12-2026, commit
`0695395ce6d2b83cb85cf6786910dce504bed64f`, SHA-256
`0b0c85bd44500222ab47f322d3a4b3a0a8461067787421970a2dbfd2488a3ceb`.
Dos pruebas Odoo y comprobación HTTP nativa en copia fresca: menú Inventario
y Bandejas prestadas, formulario del ejemplo BD1/INT/00012, guardado y recarga
del folio de un borrador aislado. Se verificó el formulario y el registro
efectivos después de publicar; el traslado original sigue preparado y sin
folio de proveedor informado. Sesiones temporales revocadas.

Gestor `tools/ops/release_stock_supplier_document.py`, evidencia y respaldo
privados en `/srv/odoo-data/managed-ticket-artifacts/t387-stock-supplier-document/nursery-dev_sd0695395c`.

### T385 — Importación Excel de repaletizado de Packing

Packing → Proceso → Importar repaletizado por Excel valida la plantilla de
folios, fecha y maestros de cabecera, tarjas que salen y tarjas que entran.
Los campos vacíos de destino heredan los datos del origen. El asistente admite
consolidar pallets y convertir C a E con producto, embalaje y calibre del
maestro; el cambio de productor comercial utiliza el tipo Cambio Productor.
Se conserva el productor de origen de cada aporte, los paquetes y lotes
originales, la propiedad de las existencias y los kilos. Una diferencia de
peso exige un proceso distinto. La reclasificación crea movimientos nativos y
verifica la igualdad de valoración total; el repaletizado conserva el folio
Excel y su distribución. Revisar, crear en borrador y validar son acciones
explícitas; repetir la carga conserva el documento previo.

Publicado en Desarrollo y Cerro El Plomo el 26-12-2026, versión
**18.0.1.3.0** de `step_packing_producer_change`, commit
`82a59090eb8530fadfec1f2d29c056fc27a3be5d`, SHA-256
`f00ede33840284f820ac3a2eb40520d31e4972e170998b8191648b5c101df78b`.
Usar `build_management_release.py --kind producer-change` y el publicador
`manage_management.py` con ese mismo tipo. Las copias frescas
`management_development_t385_82a59090` y `management_cerro_t385_82a59090`
aprobaron 21 pruebas por destino, incluidos la reclasificación, el control
de kilos, la trazabilidad y el reintento. El libro original se ensayó en la
copia de Cerro con dos tarjas de salida, 384 cajas y 960 kilos, usando la
selección explícita del maestro de proceso y la línea de la empresa activa.
El tipo de corrección suministrado en el ejemplo se configuró en la copia
para comprobar el caso. Los maestros alternativos se eligen en el formulario.
`verify_repack_excel_http.py` verificó ambos servicios activos, menú,
formulario y empresa predeterminada, con sus sesiones temporales revocadas.
Respaldos `/opt/steps_backups/management_development_20261227T011806Z` y
`/opt/steps_backups/management_cerro_20261227T012109Z`. Evidencia privada bajo
`/opt/steps-validation/t385-82a59090` y las etapas de copia citadas.



Segunda entrega T385 (mensaje humano 11996), publicada el 27-12-2026 en
Desarrollo y Cerro El Plomo: `step_packing_producer_change` **18.0.1.4.0**.
La planilla admite salidas parciales y repetidas en uno o varios folios;
las cajas, kilos y cantidades de inventario se distribuyen proporcionalmente
según los detalles de origen y su unidad. El asistente muestra el saldo
previsto. La tarja original conserva su folio y estado Validada mientras tenga
saldo; se rebajan sus detalles, cajas y stock, conservando las cantidades
originales para la OT de origen. Al agotar el saldo la tarja queda Repaletizada.
Los bloqueos del documento, paquete y quant impiden sobreconsumos concurrentes;
se comprueba el saldo nuevamente al validar. El histórico importado conserva
el documento original y los movimientos de cada repaletizado.

Paquete certificado `d1acc30b69a9a101540c74d21c222b44479f77e4`, SHA-256
`10bdf611c787cb5ff6c31ad9ae417087de68b0f0b0475a8314d7fa938de1c109`.
Las copias `MANAGEMENT_QA_DEVELOPMENT_t385p_d1acc30b` y
`MANAGEMENT_QA_CERRO_t385p_d1acc30b` aprobaron 25 pruebas cada una. En Cerro el
folio original ya estaba validado por el usuario; el verificador certificado
ensayó su tarja resultante real (384 cajas, 960 kg), una salida de 192 cajas y
480 kg, el saldo de 192 cajas y 480 kg con el mismo folio, la segunda salida
hasta agotarlo y el rechazo de sobreconsumo. Todas las pruebas se revirtieron
en la copia. `verify_repack_excel_http.py` comprobó versión, menú, acción,
formulario y empresa activa en los dos destinos publicados (Desarrollo 2079 /
2407, Cerro 1416 / 1664). Respaldos
`/opt/steps_backups/management_development_20261227T143130Z` y
`/opt/steps_backups/management_cerro_20261227T143515Z`. Evidencia privada en
`/opt/steps-validation/management_{development,cerro}_t385p_d1acc30b` y
`/opt/steps-validation/t385-partial-5fcdf821`.


### T384 — Carga Excel de embarques y despachos de Packing

Packing → Despacho → Importar despachos por Excel recibe la plantilla con
folios de Packing List, embarque, guía y tarja E. La carga corresponde a la
empresa emisora activa. El asistente permite resolver los maestros y completar
datos de logística y programa de ventas vigente. La revisión comprueba folios,
cajas y kilos reales contra el detalle existente. La confirmación explícita
crea o reutiliza el embarque validado de la matriz, registra la guía de folio
externo, ejecuta la salida nativa de inventario y crea el Packing List de la
sucursal vinculado a esa guía. El reintento de la misma carga conserva los
registros ya confirmados. Las pruebas de salida se realizan en copias privadas.

Publicado en Desarrollo y Cerro El Plomo el 26-12-2026, versión
**18.0.1.0.10** de `step_packing_interplant`, commit
`8f9f8e309f9e3d4bf3b7068afe57ed4db565a20a`, SHA-256 del paquete
`6699301536d38dcddf53a427aea5244e31cd3fbddedae3b527d81f69f401e5f5`.
Certificar `reception-excel --interplant-recipient-only` con
`build_management_release.py` y `manage_management.py`. Las copias frescas
`management_development_t384_8f9f8e30b` y `management_cerro_t384_8f9f8e30`
aprobaron cuatro pruebas nativas por destino y la comprobación efectiva del
menú y formulario. El mismo paquete se publicó con respaldo y exclusión
compartida. `verify_dispatch_excel_http.py` verificó ambos servicios activos,
la acción, el formulario y la empresa predeterminada con la sesión de un
perfil existente; las sesiones se revocaron al finalizar. Respaldos bajo
`/opt/steps_backups/management_development_20261227T001519Z` y
`/opt/steps_backups/management_cerro_20261227T002132Z`; evidencia privada en
`/opt/steps-validation/t384-8f9f8e30` y las etapas citadas.


Segunda entrega T384 (respuesta 12003), publicada en Desarrollo y Cerro El
Plomo el 27-12-2026, **18.0.1.0.11**. El formulario nativo de tarja muestra
Temporada mediante su maestro de exportación. La migración versionada de
Cerro y de su copia privada completa las temporadas vacías con el maestro
existente T2627. Se completaron 636 tarjas y se verificaron 1.582 de 1.582
con T2627. No se modificaron las existencias ni se reasignaron temporadas
existentes. Desarrollo recibe el formulario y conserva sus temporadas.

Paquete certificado `64d0978b31458c638a90905b4173708cf23737d3`, SHA-256
`8bb0d650ec11efebba6a27076d8c90dd4a17477fe68abf8c81719a693f59f208`.
Las copias `MANAGEMENT_QA_DEVELOPMENT_t384s_64d0978b` y
`MANAGEMENT_QA_CERRO_t384s_64d0978b` aprobaron cuatro pruebas cada una.
El archivo reportado pasó la comprobación de temporada (siete tarjas,
1.200 cajas, 3.000 kg). Se verificó el despacho y reintento nativo en la copia
Cerro con un programa de prueba y el instructivo validado; todas las
operaciones se revirtieron. La importación productiva permanece pendiente
de completar y validar el instructivo con un programa de ventas vigente
asociado al recibidor. Evidencia privada en
`/opt/steps-validation/t384-season-64d0978b/real-verification.log`.
El verificador HTTP confirmó la versión, el menú, el asistente y la temporada
en el formulario de tarja (Desarrollo 2078/2406 y Cerro 1415/1663). Respaldos
`/opt/steps_backups/management_development_20261227T202021Z` y
`/opt/steps_backups/management_cerro_20261227T202353Z`.


Tercera entrega T384 (respuesta 12006), publicada el 27-12-2026 en
Desarrollo y Cerro El Plomo, **18.0.1.0.12**. Si el embarque existente
no cumple las condiciones de importación, el asistente lista todos los campos
discrepantes con el valor actual del embarque y el esperado por la carga.
Incluye estado, recibidor, país, ambos puertos, transporte, especie y temporada.
Conserva las reglas de validación y la atomicidad del despacho.

Paquete certificado `05d88286300d7f002a3668ba7f04b5a2222ba86e`, SHA-256
`45adadba8fb17d754c9d11b1b697e942fa448b206f4f4ed24ddc72b7c20a8464`.
Las copias `MANAGEMENT_QA_DEVELOPMENT_t384d2_05d88286` y
`MANAGEMENT_QA_CERRO_t384d2_05d88286` aprobaron cinco pruebas cada una,
incluida la regresión de diferencias simultáneas y corrección/reintento.
`verify_dispatch_differences_customer_copy.py` probó el Excel original en
la copia de Cerro, con ambos puertos no informados en el embarque existente.
Después de completarlos exclusivamente en la copia, aprobó siete tarjas,
1.200 cajas, 3.000 kg, despacho nativo y reintento; todo revertido.
Respaldos `/opt/steps_backups/management_development_20261227T212428Z` y
`/opt/steps_backups/management_cerro_20261227T212803Z`.
El verificador HTTP confirmó versión, menú y formulario activos en Desarrollo
(2078/2406) y Cerro (1415/1663). Una comprobación de solo lectura en Cerro
reprodujo el aviso de ambos puertos con sus valores y dejó la guía intacta.
Evidencia privada en `/opt/steps-validation/t384-differences-05d88286` y las
etapas de certificación citadas.


### T335 — Reforma previsional del Libro de Remuneraciones Electrónico

`step_hr_lre_reform` 18.0.1.0.0 añade la hoja SSP en el contrato nativo y
actualiza los dos accesos habituales al libro corporativo. La condición y
fecha original de incorporación se registran en Nómina → Contratos → SSP.
Los contratos existentes necesitan completar este antecedente respaldado.
El archivo de 153 encabezados utiliza el CSV efectivo y los aportes separados
de las reglas originales Simple Digital; la base de licencia proviene de
Previred, con tope imponible proporcional.

Publicado el 25-12-2026 en Desarrollo, SyS y Cerro El Plomo. El mismo addon
`496ccca39600a4c49c0c7235d348eb8394c8a73d` (SHA-256
`e48013c84b663724d6c5e566eab4383d001bdd182679916490cd625c4ff63d7a`)
aprobó cuatro pruebas por copia, comprobación de menú y formulario y la
descarga HTTP de la plantilla en los tres destinos. SyS incluyó una licencia
médica real de la copia; Cerro usó un registro sintético al no existir
liquidaciones cerradas del período. El gestor `release_lre_reform.py` conserva
respaldo, bloqueo, bitácora privada y recibos bajo
`/srv/odoo-data/managed-ticket-artifacts/t335-lre-reform`. Ver
`docs/T335_LRE_REFORMA.md`.

### T383 — Menú de Gestión y Costos

El addon `step_management_menu` reorganiza los menús nativos de Presupuesto
Operacional, Maestros y Configuración en Desarrollo y Cerro El Plomo. Conserva
los identificadores y acciones existentes, y agrega una entrada al maestro de
productos filtrada por tipo Servicio e `is_labor`. Las nuevas entradas reutilizan
los permisos de los menús originales y las reglas nativas de los modelos.

Certificar el mismo commit con `tools/ops/release_management_menu.py development`
y `tools/ops/release_management_menu.py cerro`. El publicador exige ambos
certificados, respaldo y bloqueo compartido. Verificar las nueve agrupaciones,
las acciones y los formularios mediante sesión de revisión existente. El addon
consolida la disposición de los módulos instalados sin actualizarlos; incluirlo
en las actualizaciones posteriores de esos módulos para reaplicar el diseño.

Publicado el 25-12-2026 en ambos destinos, versión **18.0.1.0.0**. Mismo
paquete del commit `37818b39b620de127eaaf4b6b9474078663ad84e`, SHA-256
`4023d7d6d1de2a6ff7e3999ecd8069fb48f8e1de37716469677fad4d41261e4d`.
Cada copia pasó dos pruebas nativas, nueve grupos de menú y diez acciones
con vistas efectivas. Ambos servicios activos repitieron las comprobaciones
HTTP de menús, formularios y búsqueda de labores con el perfil existente.
Resguardos y certificados en `/srv/odoo-data/managed-ticket-artifacts/t383-management-menu`
(`nursery-dev_md37818b39` y `nursery-dev_mc37818b39`). La revisión activa
usa un directorio privado separado del respaldo y revoca sus sesiones.

### T382 — Portada y grupos de navegación del ERP

`step_erp_navigation` 18.0.1.0.0 incorpora los perfiles Agrícola, Invernadero y
Exportadora y agrícola. En el formulario de empresa, un administrador selecciona
la portada. Los menús provienen de los menús raíz nativos visibles al usuario;
las aplicaciones adicionales quedan disponibles en Otras aplicaciones. Al
seleccionar una aplicación se conserva la acción inicial y su navegación interna.

Publicado en Desarrollo el 25-12-2026, con los perfiles agrícola e invernadero
activados en las empresas de revisión correspondientes. El perfil exportador se
certificó en una copia y está disponible en el selector. No se determinó aún la
activación por empresa en los ambientes productivos. El candidato certificado
`fe709ee3532e378a557418dc2eb671ecc6a2dfd4` tiene hash de paquete
`2f70044bb2410d0db892e0d8c283faea0ca5e86fdd76bef9ca4974687b0f5178`.
Tres pruebas de agrupación, dos pruebas Odoo y seis comprobaciones en navegador
aprobaron en copia fresca; se verificaron versión, formulario, portada, módulos
nativos y móvil en Desarrollo. Se subsanó un error Sass de la primera copia
antes de publicar. Respaldo y certificación privada bajo
`/srv/odoo-data/managed-ticket-artifacts/t382-erp-navigation/nursery-dev_erfe709ee3`.
El gestor `tools/ops/release_erp_navigation.py` conserva el mismo paquete
certificado, usa copia neutralizada, overlay privado, respaldo, control de
versiones y bloqueo compartido. Para promoverlo a un destino productivo,
certificar el mismo paquete contra una copia fresca del destino solicitado.

Segunda entrega T382 (respuesta 11965), publicada el 25-12-2026 en Desarrollo:
`step_erp_navigation` 18.0.1.1.0. El botón Menú de la barra superior mantiene
el selector agrupado visible en las aplicaciones y permite abrir directamente
otra aplicación o regresar a Inicio ERP. Paquete `a80739a4`, SHA-256
`f915ad8611b44660a416df76f87ce64ef6545dcfd6d9f6ea0118e7893cd45741`.
Tres pruebas JS, dos Odoo, formulario de empresa efectivo y cinco
comprobaciones en navegador en copia fresca: portada, menú nativo, cambio
Gestión y Costos → Inventario → Gestión y Costos, menú móvil y retorno al
inicio. Las cinco comprobaciones se repitieron en Desarrollo publicado.
Respaldo y recibos en `nursery-dev_era80739a4/publish-20261225T210900Z`
bajo la misma ruta privada T382. Sigue pendiente confirmar la asignación de
perfiles por empresa y destinos productivos.


### T380 — Acceso al CRM de Steps

El servicio `odoo18.service` de Steps agotaba sus 10 conexiones Odoo durante
la carga concurrente del CRM. Se aumentó `db_maxconn` a 24 únicamente en
`/etc/odoo18.conf`; PostgreSQL conserva su configuración. El publicador
`tools/ops/release_steps_crm_pool.py` verifica el margen de conexiones,
usa el bloqueo compartido y restaura copias privadas frescas para certificar
el ajuste. Desarrollo no tiene CRM instalado: se ensayó Contactos con 18
lecturas concurrentes. La copia de Steps reprodujo el agotamiento con 10
y completó 18 lecturas con 24, abriendo el menú y formulario nativos del CRM.

Publicado el 24-12-2026 en Steps (karo_consultorias), CRM 18.0.1.8, mediante
el paquete `d1b14e6b81a86a6bd9263c67521922047eab18a1`. Se preservó un
respaldo de configuración y de base. Se comprobaron menú 340, acción 505,
formulario 1484, lectura de una oportunidad real y 18 consultas HTTPS
concurrentes. Evidencia privada bajo `/opt/steps-validation/t380-pool-d1b14e6b81a8`.

### T379 — Coexistencia de anticipos y facturación de fruta

Las proformas de anticipo y mensuales conservan sus vínculos sobre las mismas
tarjas. Una proforma mensual sin factura no reserva los kilos para anticipos.
Preparar anticipos incorpora «Acepto generar anticipos sobre fruta ya facturada»;
la aceptación se conserva en la proforma y se exige cuando existe factura de
compra vinculada, también por las OT o el origen de una tarja dividida.
Se mantienen los controles de duplicación entre anticipos. Los documentos,
importes e inventario anteriores no se modifican.

Certificar el paquete de un módulo `advance-price-validation` en copia fresca
de Desarrollo y comprobar el flujo en copias frescas de Cerro y QA-Cerro.
Por la urgencia de T379, publicar primero en Cerro con `--development-proof`
del mismo paquete certificado; después homologar Desarrollo y QA-Cerro.
Conservar respaldo, bloqueo compartido y overlays privados. Verificar el menú,
el formulario, los reintentos y la aceptación antes del cierre.

### T374 — Etapas, registro diario y costeo de fabricación del vivero

Las OT muestran las fechas y días de la etapa en el plan. El seguimiento de
tiempo obtiene el costo hora del contrato vigente en la fecha de trabajo.
Un administrador puede actualizar las tasas pendientes después de completar
el contrato. Las producciones de etapa usan el equipo y su capacidad y costo
hora; las salidas de inventario mantienen la receta, el consumo y su valoración
nativos. Otros costos permiten preparar la factura nativa en borrador cuando
se indica proveedor y folio. El reparto semanal de cada lote se distribuye
entre las etapas con días de ocupación de esa semana, respetando las relaciones
de centros definidas en los centros de trabajo cuando existen.

La MO muestra el resumen por etapas y un saldo de materiales y reparto sin
etapa. El registro diario de producto terminado utiliza las cantidades del
mismo producto y unidad de fabricación, tanto desde la MO como desde la
última OT. Para cerrar, el botón Registrar producción y cerrar MO usa la
validación de inventario de Fabricación. Cuando la MO tiene registros diarios,
el costo de conversión registrado se fija al ejecutar el ingreso de inventario,
con la valoración y los asientos nativos según la categoría del producto.
La actualización no revaloriza las MO cerradas anteriormente.

Certificar el paquete en una copia fresca de Desarrollo con
`release_nursery_forecast.py --occupancy-only --home-review`, incluyendo
los campos de costeo de OT, el resumen, el registro de producción y el ensayo
funcional de cierre y valorización. Publicar el mismo paquete con respaldo y
bloqueo compartido, solo en Desarrollo.

### T373 — Inicio ejecutivo y operacional del vivero

Inicio admite especie y fechas en ambas vistas. Ventas presupuestadas usa
solo programas de ventas vigentes y sus semanas de entrega. Ventas
confirmadas usa la fecha de la nota de venta, sin pedidos genéricos;
facturación usa la fecha de factura contabilizada y resta notas de crédito.
Las especies históricas equivalentes se consolidan en la especie comercial.
Las cantidades se convierten a plantas con el ciclo y formato de cada producto.

El cuadro de costos presupuestados reutiliza el presupuesto de receta y
etapas del programa. El real usa las MO de vivero por fecha de inicio y suma
los costos de sus OT registradas. Las bandejas y plantas corresponden a las
cantidades de fabricación de esas MO; la preparación de semilla en custodia
no aporta plantas. Los costos unitarios y porcentajes de
los totales se recalculan con sus denominadores. Una cantidad sin conversión
o un presupuesto incompleto se indica en pantalla. El margen previsto
conserva el cálculo de la venta confirmada y su fabricación vinculada.

En la vista operacional se listan MO, producto, bandejas, plantas, costo real
de OT, costo estándar total de MO y sus variaciones absoluta y porcentual.
La variación porcentual negativa se muestra en azul y la positiva en rojo.
El folio abre la MO nativa. La navegación de Inicio permanece accesible.
Certificar en una copia de Desarrollo con release_nursery_forecast.py,
--occupancy-only y --home-review. Verificar los dos filtros, tablas, totales
y navegación a fabricación en el navegador antes de publicar.


### T371 — Ubicaciones dentro de las naves

En Operación de vivero → Configuraciones → Naves o mesones se muestran
las naves con capacidad. Sus ubicaciones interiores se mantienen en la
hoja Ubicaciones de cada nave, usando los registros nativos de inventario.
Los planes de siembra, sus líneas de ocupación y las labores del lote
seleccionan esas mismas ubicaciones. La jerarquía logística y las
asignaciones previamente registradas se conservan.

El informe de ocupación permite seleccionar una ubicación de la nave.
El comparativo permite agrupar por ubicación. Al consultar la nave, su
capacidad es compartida; al consultar una ubicación, se usa su capacidad
propia. Las bandejas planificadas siguen distribuyéndose por los días de
ocupación del lote.

Certificar en una copia de Desarrollo con
`release_nursery_forecast.py --nursery-location-slot-id` y revisión de
Inicio. Comprobar una asignación real y que una nueva ubicación guardada
en la hoja esté disponible en la ocupación y en las labores.

### T370 — Presupuesto de programas de ventas

Operación de vivero → Planificación → Planificación contiene los programas
de ventas y sus informes. En el formulario de un programa, las hojas
Resultado y Materiales estiman las ventas, los componentes de la receta
y los costos estándar de sus etapas. Los insumos se valorizan con Costo
presupuesto del maestro de producto. Los costos sin valor informado
se identifican como pendientes.

Los dos informes permiten consultar la última versión validada o vigente
de cada programa, o limitarse a los programas vigentes. Usan la semana de
entrega para agrupar por mes o trimestre, moneda de la empresa y las
dimensiones comerciales del programa. En el informe general, los costos
son negativos y el total representa el margen. Las bandejas y plantas
se cuentan una sola vez por semana dentro de cada agrupación.

Certificar y publicar el mismo paquete en Desarrollo con
`release_nursery_forecast.py --sales-program-budget-id`, la revisión de
Inicio y las pruebas de formulario, menús y ambos informes.

### T356 — Registro contable de factura de compra emitida fuera de Odoo

En Contabilidad → Proveedores → Facturas, elegir el documento chileno 46 y
marcar **Factura emitida fuera de Odoo** cuando el DTE se emitió en otro sistema.
Capturar el folio original en Número de documento. Seleccionar en cada línea
los impuestos de compra configurados que corresponden al documento recibido.
El registro usa la numeración manual de Odoo y conserva el tipo 46. La
contabilización manual no genera XML ni envía un DTE duplicado al SII.

Certificar el paquete `company-form --external-purchase-dte` en copias de
Desarrollo y Cerro. En la copia de Cerro, usar el caso privado para verificar
el folio original, la retención, el asiento balanceado y el total. Publicar el
mismo paquete con respaldo y bloqueo común, primero en Desarrollo. El
comprobante productivo queda a cargo de Contabilidad.

### T354 — Corrección de una recepción de fruta embalada

En Packing → Recepciones → Fruta embalada, abrir una recepción realizada y
usar **Corregir recepción** con un responsable de Inventario autorizado en
Packing. Indicar el motivo y revisar el productor, la guía, los fundos y el
producto y embalaje por tarja. Se conservan las tarjas, kilos, cajas y movimientos
originales. Un cambio que afecta existencias crea movimientos de corrección
trazables. Las tarjas deben estar íntegras en la recepción y sin uso ni reservas.
Una proforma aprobada o con factura impide la corrección. Contabilidad debe
estar habilitada para regenerar un anticipo en borrador y sin factura con su
lista de precios y período originales. Si falla la regeneración, se revierte
la corrección completa.

Preparar el paquete `producer-change --with-packed-receipt-correction` y usar
el mismo indicador con `manage_management.py`. Certificar el mismo paquete en
copias frescas de Desarrollo y Cerro. Publicar con respaldo y bloqueo común,
primero Desarrollo. Usar el caso privado de Cerro para comprobar el formulario
y ensayar las modificaciones únicamente en la copia.

### T352 y T355 — Maquila y menú de vivero

Planificación aparece antes de Operaciones. Maquila → Notas de ventas maquila
abre las notas confirmadas con servicios de la categoría de maquila. Desde una
nota con fabricación vinculada, Cobros de maquila abre sus preparaciones. El
cobro usa el servicio de la venta, el lote de la MO y los despachos seleccionados.
Los insumos propios incluidos se muestran en la preparación. La factura de
servicio solo incluye el servicio de la nota de venta. Para cobrar insumos
separados, preparar su nota de venta, revisar los precios y facturar en Ventas.
Los insumos ya consumidos en la MO no generan una segunda salida de inventario.

Estado de cuenta abre documentos asociados a la MO y pagos conciliados.
Bandejas muestra el registro de préstamos del cliente. El saldo de la
preparación corresponde a los despachos seleccionados. Facturado requiere una
factura contabilizada. Terminado se registra con el botón del cobro.

Certificar y publicar la misma versión en Desarrollo con
`release_nursery_billing.py`, respaldo y bloqueo común.

### T353 — Aplicación móvil de vivero

Vivero móvil abre como aplicación independiente en `/nursery-offline/`.
Descargar órdenes con el usuario de Operación de vivero antes de trabajar sin
conexión. Seleccionar la MO y su OT. La captura puede registrar tiempo por
trabajador, producción de etapa o el consumo de un componente pendiente.
Las líneas se aplican a la OT y MO nativas al sincronizar. La validación final
de la fabricación sigue en Odoo. Para componentes con lote o custodia, el
móvil registra la cantidad ya reservada en Odoo. Las capturas previas de
germinación, riego y observaciones se conservan.

Verificar con `release_nursery_offline.py` en una copia fresca de Desarrollo.
Ejecutar `check_nursery_offline_ui.cjs` para comprobar almacenamiento, reinicio
sin conexión y sincronización al reconectar. Publicar el mismo paquete bajo
bloqueo común. Verificar acceso independiente, formulario de OT, manifiesto y
worker en Desarrollo.

### T351 — Órdenes de maquila y fabricación propia

Maquila → Órdenes de fabricación muestra órdenes con semilla en custodia
y órdenes de empresas de vivero cuyo producto está en una categoría marcada
como Fabricación de maquila. Operaciones → Órdenes de fabricación muestra
la fabricación propia. La migración habilita la categoría existente
Maquila / Servicio maquila cuando ya tiene órdenes de vivero. Una orden
nueva de maquila requiere la custodia antes de confirmar. Si una orden
anterior ya está confirmada sin el vínculo, el formulario avisa para
revisar sus reservas antes de continuar. La actualización conserva los
movimientos y reservas existentes.

Certificar y publicar con `release_nursery_sales.py` y la opción
`--reported-maquila`. Comprobar el folio reportado en Maquila, la orden propia
de S00642 en Operaciones y la confirmación con custodia solo en la copia de
Desarrollo.

### T350 — Notas de venta de vivero

Operación de vivero → Planificación → Notas de venta abre los pedidos
confirmados de las empresas de vivero con los permisos de Ventas existentes.
El botón Fabricación abre la orden nativa. En Operaciones → Órdenes de
fabricación también aparecen las órdenes enlazadas a un pedido mediante la
línea de venta o el movimiento de entrega generado por abastecimiento.

Para maquila, abrir Maquila → Órdenes de fabricación y preparar la orden
con la receta. En Vivero, elegir Semilla en custodia y Nota de venta de
maquila del mismo cliente antes de confirmar. La receta requiere una línea
del producto recibido en esa custodia.

Certificar con `release_nursery_sales.py` usando los folios del ticket.
Comprobar el recorrido de la venta a su orden existente y el guardado del
vínculo de maquila en copia. Publicar el mismo paquete en Desarrollo.

### T349 — Componentes de recetas del vivero

En Operación de vivero → Maestros → Recetas, el listado y el formulario
abren las vistas nativas de Fabricación. Componentes permite buscar
productos con las reglas de la compañía activa. La acción de embalaje de
fruta conserva sus propias vistas y su filtro de materiales.

Certificar y publicar en Desarrollo con `release_nursery_recipe.py`. El
ensayo abre PILV-PT002 de Maquila, busca Fertilizante desarrollo, guarda una
línea en la copia y revierte el cambio.

### T347 y T348 — Capacidad de equipos y muestra de calidad

En Operación de vivero → Configuraciones → Equipos de producción, la ficha
nativa del equipo admite capacidad por hora y su unidad del maestro (kilos,
unidades o bandejas). Las fichas existentes admiten capacidad sin informar.

En Calidad → Control de calidad, Mediciones de vivero permite elegir una
variable configurada en el punto del control. El porcentaje de fallas usa
la muestra en bandejas o plantas, según la unidad elegida. Sin una muestra
aplicable, el porcentaje queda vacío. El estado del control sigue a cargo
del personal de Calidad.

Certificar ambos formularios con `release_nursery_equipment_inspection.py`
en una copia fresca de Desarrollo. La prueba guarda capacidad en Sembradora
2 y verifica ambos denominadores en QC00003. Los datos de ensayo se
revierten. Publicar el paquete certificado en Desarrollo con el mismo
instrumento, respaldo y bloqueo compartido.

### T342 a T345 — Maestros de contactos y vivero

En la ficha de un contacto existente, Ventas y compras permite marcarlo como
cliente o proveedor según los permisos de Ventas o Compras del usuario. Las
dos clasificaciones pueden coexistir. Se usan los rangos nativos que aplican
los filtros de los maestros. Productos muestra hasta cinco productos de las
ventas confirmadas visibles de la compañía activa, por monto sin impuestos.
La cantidad usa la unidad del producto y la última compra la fecha del pedido.

Certificar el perfil con `release_inventory_policy_development.py qa <commit>
--partner-sales-profile`. Publicar en Desarrollo con `publish` y comprobar
los dos menús, el formulario y la tabla. Para Cerro y QA-Cerro, generar el
paquete con `build_management_release.py --kind manual-contact
--partner-sales-profile` y ejecutar `manage_management.py` con los mismos
indicadores en la copia y el destino. Para Minería usar
`release_mining_case.py certify T342 <commit>` y después `publish`.
Usar los mismos archivos certificados, respaldo y bloqueo común.

Una etapa archivada puede conservar su vínculo con un ciclo de siembra aunque
desaparezca del formulario. Para recuperar las etapas de una compañía, usar
`restore_nursery_cycle_operations.py` con un respaldo anterior al incidente.
Reactivar las operaciones originales vinculadas y activas en ese respaldo.
El ensayo reproduce la ficha de los ciclos y la aplicación conserva sus IDs,
recetas y centros de trabajo.

En Desarrollo, Configuraciones → Naves o mesones registra Metros cuadrados
en la ubicación nativa de vivero. La superficie admite dos decimales y se
puede utilizar como dato para un driver de costeo. La publicación no configura
ninguna regla de reparto. Usar `release_nursery_location_area.py` para probar
el guardado en copia y verificar la ficha en Desarrollo.

### T346 — Variables en los puntos de control de vivero

Calidad → Configuración → Variables de calidad mantiene las variables por
compañía y etapa de control. La pestaña Variables de cada punto nativo permite
elegir una variable del maestro y configurar aceptación, muestra y unidad de
medición de vivero. La configuración de un punto es independiente de la de
los demás y el historial de controles conserva sus datos. Las ocho variables
del requerimiento se relacionan con los puntos existentes de recepción,
producción y despacho cuando existe una coincidencia única.

Usar `release_nursery_quality.py --variables` para certificar en una copia de
Desarrollo. La prueba abre el maestro y los puntos de control, comprueba la
asignación y guarda una configuración de ensayo que luego revierte. Publicar
el mismo paquete en Desarrollo y verificar el formulario activo.

### T340 y T341 — Informe de mantención y programación de inventario

Mantenimiento → Informes → Informe por OT abre el pivote nativo. Número de
OT cuenta órdenes distintas y Duración OT se toma una vez por orden. El
detalle de trabajador muestra horas y costo de operarios. El de producto
muestra gastos y repuestos. Consulte los valores de la compañía activa.
El informe suma las devoluciones con signo contrario y señala las salidas
históricas que no tienen un costo registrado. No asignarles el costo actual
del producto como si fuera el histórico.

Inventario → Operaciones → Tomas programadas → Programar tomas admite todos
los productos almacenables de la categoría o un subconjunto. Con Categoría de
producto vacía, permite seleccionar productos de varias categorías. Aplica
la política vigente de cada producto a la ubicación y período del asistente,
conserva los conteos existentes y evita repetir actividades o eventos.

Usar --maintenance-operations en release_inventory_policy_development.py y
el caso T340 en release_mining_case.py. Certificar los dos módulos en copia
de Desarrollo y del piloto de Minería, con el mismo paquete. El recorrido
comprueba el pivote, la salida y devolución, la programación por categoría,
la selección manual y la repetición del asistente. Publicar bajo bloqueo
común y con respaldo, primero en Desarrollo, luego en el piloto aislado.

Publicado el 16-12-2026 en Desarrollo y Minería, ambos módulos en
18.0.1.0.0, commit 9b215740ed43d840c59eb9b56a4727c8f323a424 y paquete
SHA-256 1417f358d2cad5b0dc342e8a7f824c630061ab6e085966e5ee41740bd9ea0939.
Respaldos t340-t341-operations/mo9b215740ed/publish-20261216T130215Z y
t288-mining/t340-9b215740ed43/publish-20261216T130542Z. Verificados juntos
el pivote y el asistente en ambos servicios activos.

Para una regularización aprobada de valores históricos de un mismo producto
en Minería, value_maintenance_historical_mining.py certifica los folios
explícitos con el costo indicado en el maestro de esa compañía. Aplica
únicamente el valor para la OT y conserva cantidades, movimientos,
existencias y capas de valoración. Requiere coincidencia con la copia
certificada, respaldo nuevo y bloqueo común. La regularización autorizada
en T340 se probó y aplicó a dos salidas. Recibo y respaldo en
t288-mining/t340-historical-f1bbf1fffd31/apply-20261216T131219Z.

### T338 — Costos de la OT de mantenimiento

En Mantenimiento, abra una solicitud existente con el perfil Administrador de
Mantenimiento. Operarios registra trabajador, fecha, tarea del maestro de
labores y horas. El costo unitario proviene de Costo Empresa → Costo Hora del
único contrato vigente en la fecha del trabajo. La línea conserva la tarifa
aplicada y presenta el costo total de las horas.

Otros gastos registra proveedor, fecha, documento, folio, producto, detalle,
cantidad y precio. Abrir factura reúne las líneas del mismo proveedor, fecha y
folio de una OT en un borrador de proveedor y lo vuelve a abrir al repetir la
acción. El registro y la contabilización de la factura usan el formulario y
los permisos de Contabilidad. Los importes capturados en la OT se expresan en
la moneda de la compañía y corresponden a cantidades por precios unitarios.

Certificar el módulo `step_maintenance_costs` con
`release_inventory_policy_development.py qa <commit> --maintenance-costs`
y luego con `release_mining_case.py certify T338 <commit>`. Publicar la misma
versión con respaldo bajo el bloqueo común, primero en Desarrollo y luego
en el piloto aislado de Minería. La verificación funcional crea un contrato y
una factura de ensayo en copia y revierte las pruebas. En el piloto activo,
cada trabajador debe tener su contrato vigente y su costo horario configurado.

Publicado el 15-12-2026 en Desarrollo y el piloto de Minería, versión
**18.0.1.0.0**, commit certificado 67f400b9fd77dad0884c4562c31cd0b9f3ce43dd,
SHA-256 del módulo 50e927cabd33341eec3354613c34c99c76544cb5ebc7e51151464d29ee327a46.
Menús y formularios comprobados en ambos entornos activos. En cada copia se
verificaron tres horas con tarifa del contrato, un gasto y un borrador de
proveedor para dos líneas del mismo folio. Respaldos de la publicación en
t338-maintenance/mt67f400b9fd/publish-20261215T201606Z y
t288-mining/t338-67f400b9fd77/publish-20261215T201912Z. La base previa del piloto
se conservó como MINERIA_T338_BEFORE_20261215T201912Z.

### T322 — Acceso multicompañía a Steps MAQ

Una petición web puede iniciarse en la empresa principal del usuario aunque
Steps MAQ esté habilitado en otra de sus empresas autorizadas. La entrada y
la descarga de maestros seleccionan la compañía indicada en el enlace; si no
se indica, usan la actual cuando está habilitada o la única habilitada entre
las compañías del usuario. Nunca se amplían sus membresías ni el grupo Operador
Steps MAQ. La sincronización verifica la compañía del registro y conserva el
aislamiento de maestros y la idempotencia de los registros pendientes.

El enlace /steps-maq conserva la compañía en la aplicación y en su retorno del
login. El caché de la aplicación admite ese parámetro sin almacenar las APIs;
los registros locales pendientes se conservan. No cambiar la empresa principal
ni habilitar la aplicación en una compañía ajena para resolver este error.

`release_steps_maq_access.py qa <commit> --company-id <id>` actualiza sólo el
módulo móvil en una copia fresca y neutralizada de Desarrollo. Exige las pruebas
de captura, reenvío, estanque, sesión multicompañía y rechazos, y comprueba los
grupos, membresías, compañías principales y maestros existentes. `deploy`
publica el mismo paquete certificado con respaldo, overlay privado y bloqueo
compartido. Comprobar en el navegador el enlace original con el perfil existente
y su empresa principal antes de entregar. El piloto operativo sigue sujeto a
operador y labor reales, registrados en la compañía correspondiente.

Publicado en Desarrollo el 15-12-2026: **18.0.1.0.1**, commit certificado
`9994b9d44fc754848c03a679063e2579366b31cb`, paquete SHA-256
`bdc701dac7a0544d63c9fe91e8047ef2ffb1060aa2fd2cb986e92d5437948aa1`.
Pasaron seis pruebas de Odoo y la comprobación del worker sin conexión.
Se verificó en navegador el enlace original con el perfil existente y su
empresa principal original: abrió la compañía autorizada, cargó maestros,
máquina y órdenes de fabricación. Acta privada en T322, mensaje 11611.
Certificado en `steps-maq-access/nursery-dev_ma9994b9d4` y respaldo en
`steps-maq-access/ecoplantas-ui-20261215T175533Z`, ambos bajo
`/srv/odoo-data/managed-ticket-artifacts/`.

### T336 — Compañía del maestro de productos

Usar el campo nativo `product.template.company_id`; no crear otro maestro ni
duplicar el campo de compañía. El listado privado se identifica por referencia,
nombre y, ante nombres duplicados, la categoría nativa del archivo. Separar los
productos ausentes y los que tienen relaciones con otras compañías antes de
generar el plan privado. No modificar proyectos ajenos para forzar una asignación.

`tools/ops/audit_product_company_scope.py` lee las referencias nativas.
`tools/ops/restrict_product_company.py qa <plan-privado>` certifica la asignación
en una copia fresca y neutralizada de Desarrollo. Verifica los demás campos del
producto, impuestos, precios, movimientos, cantidades, valoración y proyectos,
así como la visibilidad y el uso comercial con perfiles existentes. Odoo calcula
la compañía del lote desde su producto: permitir únicamente ese vínculo y sus
marcas de auditoría para los lotes afectados, conservando nombres, productos,
fechas y demás datos. No parchear los lotes ni mover existencias.

`apply` requiere el mismo script y plan certificados y las versiones y
configuración verificadas. Detiene Desarrollo dentro del bloqueo compartido,
toma y decodifica un respaldo nuevo, aplica por ORM y vuelve a iniciar el
servicio. El formulario y la compañía se verifican en Desarrollo activo antes
de entregar. Las excepciones y respuestas humanas permanecen en el ticket y
los anexos privados.

### T323, T332 y T334 — Completar operación de vivero

El paquete de Vivero conserva las entregas de Forecast y ocupación y completa
las salidas intermedias y el cobro de maquila en Desarrollo, compañía de vivero
ya habilitada. La materia prima usa una fabricación nativa independiente con
su receta y las ubicaciones de la MO de origen. No se valoriza como subproducto
de la MO de plantines ni se cambian los costos de esa MO al registrar la etapa.
La respuesta humana 11576 agrega consumo inmediato total o parcial. Después de
terminar la fabricación intermedia, Consumir en OT registra el movimiento nativo
de componente, descuenta existencias y conserva el saldo. Al cerrar la MO se
incluye ese costo una vez y se enlazan los lotes de consumo y producto terminado.

La maquila conserva semilla y materiales con sus propietarios nativos, permite
aportes propios separados y cobra servicios de las etapas terminadas mediante
líneas de la nota de venta nativa. Los materiales propios pueden incluirse en
la tarifa o cobrarse por separado desde sus consumos. El margen del pedido usa
las salidas valorizadas, los tiempos de OT y gastos repartidos confirmados.
No cargar tarifas ficticias ni operar órdenes reales al publicar.

T332 solicita el nuevo formato y las columnas Estándar. Verificar el formato
entregado y conservar vacío un objetivo que la empresa aún no ha establecido;
el requerimiento no establece metas numéricas para Producción o Calidad.

`release_nursery_pending.py` certifica y publica el mismo paquete con copia
fresca, al menos 35 pruebas funcionales, conservación de registros, respaldo
decodificado y bloqueo compartido. Comprueba menús, formularios y flujos de los
tres tickets, incluida la producción de 500 y 1.100 kg y el consumo de 1.400 kg
con saldo de 200 kg en la copia. Ver
`OPERACION_VIVERO.md` para la configuración y los pasos del operador.

### T318 — Corregir recepciones a fruta embalada

La respuesta 11417 autoriza corregir las tarjas y fuentes de compra afectadas
del plan privado, incluido el anticipo aprobado sin factura de la solicitud.
Usar `tools/ops/correct_packed_reception.py` únicamente para la sucursal
indicada en Cerro. Conservar los movimientos originales y clasificar la
existencia con dos movimientos nativos por tarja, en las unidades de stock
de cada producto. Conservar folios, propietario, kilos, cajas y nombre de lote.
Actualizar las fuentes de los documentos vigentes con precios e importes
originales. Verificar reportes de recepciones y panel de Packing.

Aplicar el gestor de reparación con los mismos archivos certificados en copia
fresca, segunda ejecución idempotente, respaldo nuevo y bloqueo compartido.

### T316 — Materia prima mixta al importar procesos de Packing

En Packing → Importar procesos por Excel, marcar Permitir más de un producto
y embalaje en materia prima después de revisar las equivalencias. La OT
registra la confirmación y permite revisar cada tarja C con su producto,
embalaje, lote y cantidades. Continúan los controles de productor, especie,
variedad, ubicación, stock y folios de salida.

Construir y aplicar `reception-excel --with-mixed-raw-material`, que incluye
Operación de Packing y el importador. Certificar el mismo paquete en Desarrollo
y en copias de Cerro y QA-Cerro. Verificar la importación con y sin la opción,
la validación y cierre en copia, y la trazabilidad de los movimientos de entrada.

### T313 — Mezcla de variedades al importar procesos de Packing

Packing → Importar procesos por Excel informa en un solo aviso los pallets
de la OP y línea que requieren revisión. Incluye fila del Excel, folio y
valores distintos del pallet y del aporte. Si se confirmó la mezcla física,
marcar Aceptar mezcla de variedades. Cada aporte conserva la variedad del
maestro, productor, cajas y kilos. Se mantienen los demás controles de
completado y la carga se revierte íntegramente si algún pallet falla.
El programa comercial revisa todas las variedades del pallet. La liquidación
requiere una asignación por variedad para pallets con más de una.

Certificar `reception-excel` en Desarrollo y en copias de Cerro El Plomo y
QA-Cerro. Verificar con el Excel informado el aviso sin aceptación y la
carga al aceptarla, además del cierre, la trazabilidad y la conservación
de las tarjas en copia antes de publicar el mismo paquete.

### T312 — Costo por kilómetro de vehículos

La ficha de Categorías de maquinaria usa costo por kilómetro para las categorías
marcadas Camín o Camioneta en Uso en minería. Registrar kilómetros por litro
y kilómetros estándar del mes por compañía. Los consumos y provisiones
mensuales se dividen por la distancia estándar. Las otras categorías conservan
el costo por hora. Se mantienen los montos mensuales y los registros de
operación de maquinaria.

Certificar `machinery-category-cost` en Desarrollo y el mismo paquete en la
copia del piloto Community con el procedimiento T300. Verificar por el menú
Maquinaria, Maestros, Categorías de maquinaria.

### T311 — Cálculo mensual de compra de fruta

En el asistente mensual, Calcular por ofrece Kilos procesados, Kilos recibidos
y Fruta embalada recibida. Las bases de recepción usan la fecha local más
antigua entre prevista y efectiva y una lista de productores en CLP o USD (T396). La
proforma conserva tarjas, guías, especie, precios y regla de IVA vigentes.
La marca Incluir fruta de anticipos sin factura permite considerar esos kilos
por su importe completo. La aprobación y facturación comprueban nuevamente los
vínculos y conservan el bloqueo sobre fruta ya facturada.

Certificar el mismo paquete de proformas y anticipos en Desarrollo y en copias
de Cerro El Plomo y QA-Cerro. En el asistente mensual verificar el selector, la
aceptación, el cálculo por fuente y el DTE 46 con retención antes de publicar.

Exclusiones permite omitir productos de la categoría Fruta antes de buscar
precios. Se conserva la tarja completa como unidad de trazabilidad. Para esta
ampliación usar `producer-advances --with-monthly-product-exclusions` al
construir y aplicar el paquete, incluida la valoración contractual de Packing.

### T310 — Horas de maquinaria y traslado en minería

Maquinaria → Horas Máquina Minería usa el registro y los estados existentes.
Elegir el proyecto minero de la compañía, una categoría y un equipo de esa
categoría. El empleado debe ser operador en maquinaria o chofer en camiones
y camionetas. Marcar la categoría en el maestro de flota según corresponda.
Usar productos que sean labores y estén marcados como Tarea de minería.
La actividad se trae de la labor. En camiones se captura producto y cantidad,
con la unidad del producto. La lectura se convierte en kilómetros para
transporte. Registrar horas efectivas para aplicar el costeo por hora vigente.
La pestaña Costeo dólares usa la tasa contable de la fecha del registro.

Certificar `mining-machinery` en Desarrollo y el mismo paquete en el piloto
Community con `release_mining_case.py` T310, después de publicar T309.
Las categorías nativas existentes se clasifican en el candidato del piloto.

### T309 — Personal habilitado para maquinaria minera

En Ajustes → Compañías, marcar Compañía de minería para mostrar Minería en el
formulario de sus empleados. Recursos Humanos registra tipo, número, vencimiento
e imagen nativa de la licencia y marca Chofer, Operador de maquinaria o ambos
según la habilitación. La ficha de empleados de otras compañías conserva sus
pestañas generales y los datos de licencia se mantienen en Recursos Humanos.

Certificar el paquete `mining-personnel` en una copia de Desarrollo y el mismo
paquete en la copia del piloto Community mediante `release_mining_case.py` T309.
En el piloto se activa el ajuste de la compañía existente RentaMaq Teck dentro
del candidato certificado. Comprobar el menú y el formulario al publicar.

### T306 y T307 — Catálogo de EPP en cargos y labores mineras

Protección Laboral → Grupo EPP administra el maestro y qué protege cada grupo.
La pestaña EPP del producto conserva la marca existente y vincula el grupo.
Empleados → Puestos de trabajo → EPP y el formulario de producto → Minería
usan variantes nativas del mismo catálogo, con su unidad de medida y una
cantidad positiva. Marcar Tarea de minería en el producto abre la pestaña
Minería. Las labores agrícolas conservan sus pestañas y la Actividad usa el
maestro analítico existente. La configuración de una labor o cargo no genera
entregas ni movimientos de inventario.

El paquete `mining-ppe-catalog` instala `step_mining_ppe_catalog`, únicamente
en Desarrollo y el piloto aislado de Minería. Desarrollo migra en la misma
tabla los grupos Studio, conservando sus IDs, relaciones y conversaciones.
Validar los dos formularios y el maestro en copia fresca, luego certificar y
publicar el mismo paquete en el piloto mediante `release_mining_case.py` T306.

### T305 — Productos sin tarifa en anticipos de fruta

El flujo de Anticipos conserva los criterios de precio vigentes. Al preparar una
proforma, el aviso reúne los productos cuya regla aplicable falta o devuelve un
precio no positivo. Identifica la lista y dirige al campo Exclusiones del asistente.
La validación bloquea el guardado hasta corregir las tarifas o escoger las exclusiones.

El paquete `advance-price-validation` contiene solo `step_producer_advances`.
Certificarlo en Desarrollo y en las copias de Cerro y QA-Cerro antes de publicar.
Comprobar la versión, el menú, la vista del asistente y el flujo de preparación,
incluido el reintento con una exclusión manual en las copias.

### T304 — Fecha efectiva del presupuesto minero

En el proyecto minero, Fecha de creación del presupuesto admite hoy o una
fecha anterior. Cada partida conserva los límites del proyecto y debe empezar
en la fecha del presupuesto o después. Para presupuestos previos, la fecha
inicial preserva las partidas ya registradas y la fecha de creación nativa.
Certificar `mining-project-budget` en Desarrollo. Usar `release_mining_case.py`
con T304 y el mismo paquete para actualizar el piloto y su proveedor vigente.

### T303 — Política de toma de inventario

En la categoría de producto se configura la frecuencia. El producto muestra
la política heredada en Inventario y permite configurarle una propia. Los
ciclos mensuales usan la primera, segunda, tercera o cuarta ocurrencia del
día elegido. El mes ancla fija el ciclo de tres, seis o doce meses.

Inventario → Operaciones → Tomas programadas → Programar tomas crea las
fechas según política para un producto y una ubicación interna exacta. El
equipo recibe actividades internas y el evento en su calendario de Odoo.
El calendario de tomas abre cada ficha. Registrar las cantidades por lote,
paquete y propietario desde Inventario físico. El responsable de Inventario
valida todas las existencias del conteo. La validación genera los movimientos
nativos de ajuste y acredita a todo el equipo. Cumplimiento de tomas muestra
las asignaciones, las validadas y las que se completaron hasta la fecha
programada. El filtro inicial mide las programadas hasta hoy.

Certificar `stock-count-policy` en Desarrollo y ensayar el mismo paquete en
copias privadas del piloto Community y de Cerro El Plomo. La prueba debe
programar un equipo, abrir el inventario físico, ajustar stock y comprobar
que ambos integrantes reciben el cumplimiento. Publicar con respaldo,
bloqueo y comprobación del menú, formulario, versión y datos previos.

### T302 — Presupuesto por proyecto minero

Minería → Proyectos usa proyectos y tareas nativos. Marcar Proyecto de
minería para habilitar sus objetivos específicos y totales, con fechas
planificadas, gerente de proyecto y contrato comercial vinculado al pedido
de venta confirmado. En cada tarea, la pestaña Presupuesto registra
maquinaria, camiones, trabajadores y gastos o servicios. Un rango aplica la
cantidad diaria de la partida a todos sus días. Usar rangos consecutivos o
partidas de un día para variar la cantidad. La maquinaria usa horas, días o
kilómetros. Los camiones calculan viajes y distancia. La mano de obra usa
personas por turno. Cada partida usa el costo vigente del producto en la
compañía. El factor de consumo traduce la operación a unidades del producto.

Minería → Configuración → Dólar presupuestario abre el maestro mensual de
Gestión y Costos. Un administrador de Gestión y Costos registra la tasa de
la compañía. Seleccionar esa tasa desde el proyecto para mostrar ambos
totales. El piloto usa el maestro como complemento Community. Su moneda
contable se conserva en USD. Las tasas contables reales siguen en la tabla
nativa de monedas de Odoo.

Certificar el paquete `mining-project-budget` en copia privada de Desarrollo.
`release_mining_case.py certify T302 <commit> --release <paquete>
--companion <mining-budget-rate-provider>` verifica el mismo paquete y su
proveedor en una copia del piloto. Publicar ambos con los certificados y
comprobar el formulario de proyecto y la pestaña Presupuesto desde el menú.

### T301 — Costo empresa por cargo

Empleado → Configuración → Empleado → Puestos de Trabajos habilita Costo
Empresa a responsables de RR. HH. El cálculo estima el presupuesto mensual
del cargo en CLP, incluso para compañías con contabilidad en otra moneda.
Incluye haberes imponibles y no imponibles, indicadores Previred
del mes, tasas patronales de la compañía y su calendario hábil. Feriado usa
5,83 % del sueldo más otros imponibles y la provisión IAS de 8,33 % del
imponible se activa para obra o faena. Las referencias de horas extras se
presupuestan en Otros imponibles. Los valores del maestro sirven para estimar
costos sin generar liquidaciones ni finiquitos.

`job-company-cost` certifica el formulario y el cálculo en Desarrollo. En el
piloto se instala el mismo paquete más `job-cost-community-parameters`, que
habilita el maestro mensual Previred sin motor de Nómina. El T301 autoriza las
tasas de 0,93 % base y 0,00 % adicional en la compañía del piloto. El primer
período proviene de la publicación oficial de noviembre de 2026. Registrar
los meses siguientes en Empleado → Configuración → Indicadores previsionales
Previred. Ante un período ausente o ambiguo se solicita completar los datos.

### T300 — Costo hora por categoría de maquinaria

Maquinaria → Maestros → Categorías de maquinaria abre el catálogo nativo.
Seleccionar una fila abre el formulario de esa categoría. La pestaña Costo Hora configura combustible, consumos, provisiones y horas
estándar por empresa. El resumen suma los tres costos por hora. Las líneas
usan el maestro de conceptos de Maquinaria. La categoría y cada máquina
conservan su propio costo estándar.

El paquete `machinery-category-cost` se certifica en Desarrollo general.
Para el piloto Community, `release_mining_case.py certify T300 <commit>
--release <paquete>` repite el formulario, la configuración y el cálculo
en una copia independiente. Publicar con el mismo archivo y verificar la
navegación y el formulario en ambos destinos. Alcance: Desarrollo y piloto.

### T293 — Auditoría de bodega minera

El piloto Community muestra Auditoría de bodega. La auditoría guarda bodega,
turno y responsables, genera los diez criterios del numeral G y solicita
evidencia para cada evaluación. El informe usa el registro F07 para las no
conformidades. Un hallazgo crítico exige documentar la detención y los avisos.
El responsable registra la corrección, Prevención verifica la efectividad y
la jefatura asignada valida el cierre. La frecuencia mensual se registra
como tipo de auditoría, su programación queda a cargo de Prevención y SIG.
El informe y los adjuntos quedan bajo el acceso de la empresa y los roles
asignados. La instalación piloto habilita el perfil nominal de revisión.

### T292 — Préstamos de inventario al personal

Inventario → Operaciones → Salidas a préstamo usa traslados nativos hacia
una custodia interna fuera del stock disponible. El trabajador y las fechas
se registran en la cabecera individual o por línea en una salida masiva.
El acta tiene espacio de firma por línea. Usar Devolver sobre el traslado
validado para registrar devoluciones, incluso parciales. Inventario por
trabajador muestra el saldo pendiente y resalta las fechas vencidas.
Un bien nuevo se crea en el catálogo nativo y puede prestarse sin control
de existencias cuando corresponda. Los productos almacenables conservan
sus movimientos nativos.

En el piloto, tools/ops/release_mining_case.py certifica T292 y T293 en
una copia privada, prueba cada flujo y publica el mismo módulo con respaldo
decodificado, bloqueo compartido y comparación del estado antes del corte.
Usar una certificación fresca si cambia la configuración de origen.
Los destinos generales de Desarrollo y Cerro requieren su edición Community
certificada antes de publicar el préstamo.

### T291 — Ajustes de la demo minera

tools/ops/grant_mining_settings.py concede Ajustes nativos a la cuenta
interna indicada por entrada estándar en MINERIA_T288 únicamente después
de comprobar el segundo factor. El proceso ensaya el menú y el formulario
en una copia, conserva un respaldo decodificado y vuelve a comprobar el
permiso en la base activa. La cuenta sigue usando su autenticador.

### T290 — Política de inventario en Community

En Inventario → Operaciones → Abastecimiento → Política de inventario se
consultan las reglas nativas por producto, compañía y ubicación. La pantalla
muestra stock proyectado, mínimo, máximo y reposición sugerida. La criticidad
prioriza la revisión y conserva la lógica de reposiciones y permisos. Las
reglas creadas desde esta pantalla se inician en modo manual. Los usuarios
de bodega pueden consultar. Los administradores de Inventario pueden ajustar
la regla y solicitar reposición según la ruta de abastecimiento.

Instalar step_inventory_policy en la edición Community de Steps.
step_mining_inventory_policy añade el mismo acceso al menú Minería.
Los ejemplos ficticios se generan solo en MINERIA_T288. El filtro tiene
mínimo 20, máximo 32 y reposición en múltiplos de 4. El casco permite comparar
con una regla sin reposición pendiente.

tools/ops/release_mining_policy.py certify <commit> restaura una copia
privada del piloto y prueba crear la política, detectar el faltante, generar
la solicitud de cotización y validar su recepción nativa. La prueba de
tools/ops/verify_mining_policy.cjs queda como browser.json, con el mismo
commit y las vistas de escritorio y móvil. publish <commit> prepara el
mismo paquete sobre un respaldo nuevo, bajo el bloqueo compartido, y
comprueba la integridad antes del corte. Los movimientos de prueba se
revierten en la copia.

LAB_TAREAS y CERRO_EL_PLOMO requieren su edición Community certificada
para publicar este paquete. Los ejemplos corresponden al piloto minero.

### T289 — Módulos Steps para la demo minera

La publicación se limita a `MINERIA_T288` y usa el motor Community de Steps
ya certificado en T288. Incorpora Empleados, Protección Laboral, Flota con
los campos de Maquinaria y Guías de despacho. El puente
`step_mining_operations` enlaza las acciones existentes y usa los
trabajadores, productos y movimientos de Inventario para entregar EPP.
El motivo de entrega y el trabajador quedan en el movimiento. La guía se
vincula a su traslado y el modo Tercero registra un folio externo. El
ejemplo queda en borrador y no emite DTE.

`tools/ops/release_mining_operations.py certify <commit>` restaura una
copia privada, comprueba que las versiones ya instaladas se mantienen,
retira la selección automática de módulos Enterprise sin proveedor y
conserva los permisos previos antes de habilitar el perfil de revisión.
La prueba de flujo valida EPP con descuento en bodega y confirma una
guía desde una salida a taller. Se revierten ambos movimientos de prueba.
El módulo conserva los protocolos nativos y los permisos confidenciales
de Ley Karin. Las antiguas acciones de Studio quedan en su instalación
de origen; la ficha de EPP del prototipo usa Inventario.

`tools/ops/verify_mining_operations.cjs` recibe el origen, `scenario.json`,
el commit, `qa` o `live` y la ruta privada de capturas. Recibe el acceso
nominal por entrada estándar. Revisar los formularios a 1440 y 390 px.
Guardar su prueba QA como `browser.json` en el directorio certificado.
`publish <commit>` exige las mismas huellas, compara el estado de origen
bajo el bloqueo compartido y conserva la base, el filestore y la
configuración anteriores. Verificar después por HTTPS con el mismo perfil.
Los criterios de dotación y reposición reales se levantan por cargo y faena.

### T288 — Prototipo de logística minera en Desarrollo

El prototipo usa la base independiente `MINERIA_T288` y el servicio local
`odoo18-mineria-dev` en `odoo-new`. El acceso interno usa el puerto 8108
por túnel SSH. La instancia tiene su propio PostgreSQL por socket y su
overlay privado. Correo y tareas programadas quedan desactivados.

`MINERIA_T288` usa el motor Community verificado en las migraciones de
Steps (`4b4efe68291d6def5bb7d2e1f2b829e0cda577d4`) y el módulo propio
`step_mining_logistics` 18.0.1.2.0. El tablero muestra indicadores con acceso
a sus documentos, logotipo y recorrido ficticio. El servicio, el dominio,
el perfil nominal y el nombre de base de Desarrollo se conservan.
`tools/ops/migrate_mining_to_community.py` prueba la retirada nativa de
Enterprise en una copia, compara usuarios, relaciones, registros operativos
y adjuntos, y verifica un ciclo de compra, recepción y salida al taller.
El corte exige la certificación en navegador, conserva la fuente Enterprise
renombrada y el respaldo decodificado bajo bloqueo. El servicio arranca
Community mediante `50-community.conf`. Los procedimientos de alta y
publicación anteriores corresponden a las etapas previas de la demo.

La versión 18.0.1.3.0 incorpora el plano operativo y el lector sobre Community.
El lector usa el componente de cámara de Odoo. El conteo se guarda en los
movimientos nativos con comprobación de permisos, lectura previa y cantidad
prevista o reservada. La validación conserva el flujo de Inventario.
`tools/ops/release_mining_scanner.py certify <commit>` actualiza una copia
fresca y genera los casos ficticios. Verificar el plano, la cámara y la
validación de ambas operaciones en navegador. `publish <commit>` exige el
certificado del mismo paquete y el respaldo bajo el bloqueo compartido.

`tools/ops/provision_mining_logistics.py certify` prepara la copia
`MINERIA_T288_QA` con los mismos maestros ficticios. Certificar los formularios
y la compra, recepción, cuarentena y salida a mantención en la copia. La
salida a mantención exige una solicitud nativa de la misma compañía y
con equipo asignado. Verificar además el menú de Inventario y el formulario
de salida con un navegador antes de registrar el SHA-256 certificado en
`browser-certified.json`. `publish` verifica esa huella, respalda la base
inicial y activa el servicio de revisión bajo el bloqueo compartido.

En la base publicada, Inventario muestra Bodega piloto, Ingreso a cuarentena
y Salida a mantención. Compras permite iniciar la orden del Proveedor
ficticio T288 con el código `000-T288-01`. Mantención contiene el
Equipo piloto DEMO-01. Se prueban los movimientos en la copia.
La definición de autorización y cierre de la OT queda pendiente del usuario.

La revisión por navegador usa [Minería en Desarrollo](https://mineria-dev.stepsapp.cl/web/login).
El dominio sirve exclusivamente `MINERIA_T288` y conserva PostgreSQL, HTTP
interno y archivos del prototipo aislados. El rol nominal abre Compras,
Inventario y Mantenimiento con los permisos nativos. El equipo de muestra se
comparte con ese revisor mediante el seguimiento nativo del registro.
`tools/ops/enable_mining_review.py` recibe el perfil por entrada estándar,
respalda y ensaya la compra y salida en una copia privada fresca. Después
habilita HTTPS, comprueba el inicio y configura únicamente el perfil de
revisión. Entregar la clave inicial por un canal privado con acceso restringido.
La secuencia de la demo y los criterios del próximo piloto están en
[Operación minera](OPERACION_MINERIA.md).

La [portada de Minería](https://mineria-dev.stepsapp.cl/) sirve archivos
estáticos de `step_mining_logistics/static/landing` en el dominio de Desarrollo.
El acceso a la demo continúa por el inicio de sesión nativo de Odoo.
`tools/ops/publish_mining_landing.py` publica la portada desde un archivo
Git extraído en un directorio privado del servidor. Pasar el commit completo
como argumento y el perfil nominal de verificación por entrada estándar.
El publicador ensaya los mismos archivos, el acceso, los menús y el formulario
en una copia fresca. Guarda el respaldo y la configuración anterior, verifica
la huella de los archivos y activa el cambio con el bloqueo compartido.
La portada y sus archivos tienen rutas propias. Su publicación no requiere
modificar la base activa ni actualizar módulos de Odoo.

La [operación minera](https://mineria-dev.stepsapp.cl/odoo/operacion-minera)
agrupa Abastecimiento, Bodega, Mantención y Equipos. La versión 18.0.1.1.0
añade encabezados y navegación a los formularios nativos, conserva el motivo
de cuarentena y enlaza en ambos sentidos la salida de repuestos y su
solicitud. El tipo de ingreso de la bodega de demostración se identifica
mediante migración; los movimientos ya terminados conservan su historial.
`tools/ops/release_mining_workspace.py certify <commit>` crea una copia,
prueba los bloqueos y prepara un recorrido ficticio e idempotente. Verificar
en navegador el mismo perfil y guardar `browser.json` con el commit, la base
de copia y el resultado. `publish <commit>` exige la misma huella, la
versión de origen y la concordancia de registros operativos. Respalda base,
filestore y configuración, actualiza el overlay privado y registra los
documentos ficticios solo en MINERIA_T288. El dominio sigue en Desarrollo.

T287 habilita Días corridos en el formulario de una etapa abierta desde
Vivero → Operaciones → Ciclos de siembra. La duración en minutos de
Fabricación se conserva. Usar `tools/ops/release_ecoplantas_ui.py` con
`--nursery-only` para certificar y publicar únicamente el módulo de
Vivero en Desarrollo. Verificar el ciclo Almácigo Lechuga 128 y el
guardado y recálculo de fechas en la copia antes de publicar con respaldo.

T280 muestra Costo cosechero, Otros costos y gastos, Costo total y Costo kilo
en Registros de cosecha. El pie y el KPI usan el costo total de las órdenes
del período filtrado y conservan el cambio de moneda a USD. El desglose toma
los costos complementarios que ya están imputados a la OT desde Actividades
y Maquinaria. Verificar la OT OC00005-25-nov de Cerro. La incorporación de
consumos de Inventario depende de identificar una entrega validada y su OT
en T279. Certificar en copias de Desarrollo, Cerro y QA-Cerro antes de publicar.
La autorización posterior para T280 indica publicar el desglose existente primero
en Cerro El Plomo y después en QA-Cerro, dejando la integración de Inventario
pendiente en T279. Verificar columnas y formulario nativo con el perfil existente
en cada destino. La comprobación por navegador usa una sesión temporal privada.

### T281 — Piloto independiente de EcoPlantas

El solicitante confirmó que la base propia comienza como demo del piloto actual
de Desarrollo. La misma base podrá pasar gradualmente a operación una vez que
EcoPlantas apruebe cada etapa. El circuito de QA de ingeniería sigue en Desarrollo.

`ECOPLANTAS_PILOTO` usa `https://ecoplantas-piloto.stepsapp.cl`, servicio
`odoo18-ecoplantas-piloto`, puerto local 8085, filestore, código, configuración,
rol de base de datos y registro Enterprise propios. Usa los módulos de vivero
del piloto y el mismo set privado. Los maestros agrícolas del catálogo canónico
se instalan sin dependencias de RR. HH. La demo histórica T176 conserva su
dominio y servicio. Solo se transfiere el set de evaluación de EcoPlantas.
Los ejemplos de compras y ventas quedan en borrador. El acceso inicial corresponde
al administrador interno. Correo y tareas programadas inactivos y salida de red
restringida al loopback.

`tools/ops/provision_ecoplantas_pilot.py` prepara el paquete (`package`), prueba
el flujo completo en una base privada (`certify`), restaura la misma imagen
certificada en la base independiente (`publish`) y verifica sesión, formulario
y datos del piloto en el dominio dedicado (`https`). El enlace HTTPS requiere
un registro A propio en la zona de Steps y un certificado antes de habilitarlo.
Usar el bloqueo compartido. Archivar el respaldo decodificado y los resultados
de la prueba. El set privado no se incluye en Git.

Antes de activar una parte operativa, registrar la aceptación de EcoPlantas,
validar usuarios y permisos, los datos reales de apertura y las integraciones
que corresponda activar. Acordar la suscripción propia antes de la operación.
Separar los ejemplos de evaluación de los primeros movimientos reales.
Cada cambio se prueba en una copia, con respaldo y aprobación de esa etapa.


### Evaluación de almácigos de EcoPlantas

El piloto de origen se configuró en la empresa EcoPlantas de Desarrollo (LAB_TAREAS).
El módulo Operación de vivero añade siembra por bandeja comercial, adopción
de la orden nativa por pedido, reserva de cámara e invernadero y revisión
de costos y margen operativo por lote. Mantener el flujo existente por
plantín para otros viveros. El configurador carga el set recibido desde un
JSON privado y registra una identidad estable por maestro y documento.
Los pedidos y las recepciones del piloto quedan en borrador en el servicio
activo. Las muestras de inventario, devoluciones, mermas y facturas se
ejercitan exclusivamente en una copia neutralizada de Desarrollo.

Validar el paquete exacto mediante test_nursery_development.py con el set
privado y el commit. deploy_ecoplantas_pilot.py acepta ese certificado y la
misma huella de datos, exige respaldo y bloqueo, y limita la asignación
de acceso al perfil EcoPlantas existente. Conservar la documentación
cliente y los valores auxiliares en el expediente privado. Acordar con
EcoPlantas los precios y costos definitivos, saldo inicial y condiciones
de custodia antes de convertir el piloto en operación. Ver
[operación de vivero](OPERACION_VIVERO.md).

T277 usa el paquete de Actividades en Desarrollo, Cerro El Plomo y QA-Cerro.
La pestaña Costeo en dólares convierte el Costo Empresa de personal propio
y el Total Trato de contratistas con la cotización nativa de la compañía
legal para la fecha de la actividad o la última de los seis días anteriores.
Muestra la fecha efectiva y avisa si falta cotización. Verificar ambos
menús y el caso OC00003 de Cerro en copias frescas. Publicar el mismo
paquete con respaldo, bloqueo y paridad.

T295 usa `shipping-design` en Desarrollo, Cerro y QA-Cerro. En Exportaciones →
Configuración → Folios de exportación, la empresa puede activar la distribución
automática para el modo de folio único. Al confirmar una nota, la fecha del
documento selecciona la temporada por su rango, el producto o su programa
aporta la especie y el folio aporta la cuenta de Embarque. Se usan las cuentas
nativas de los tres planes al 100 %. Se conserva la imputación de otros planes.
La factura vinculada hereda la distribución y comprueba las cuentas al
contabilizar. Validar ambos formularios y el ciclo con factura contabilizada
en una copia. La actualización conserva los documentos históricos.

T294 usa `shipping-design` en Desarrollo, Cerro y QA-Cerro. Al guardar una
nota de Exportaciones con folio comercial único se crea o reutiliza la cuenta
del plan analítico Embarque en la misma compañía. El embarque vinculado usa
esa cuenta en Provisión gastos. La migración recupera las notas elegibles,
incluidos los folios 261 a 270 de Cerro, y reutiliza la cuenta histórica del 260.
La prueba en cada copia verifica formulario, menú, guardado en borrador,
relación con el embarque y preservación de asientos y cuentas existentes.
Usar el mismo paquete en los tres destinos. Publicar después de Desarrollo
con respaldo decodificado, bloqueo compartido y paridad Cerro/QA-Cerro.

T276 usa `shipping-design` en Desarrollo, Cerro y QA-Cerro. El instructivo
propone el recibidor del folio seleccionado y limita su selector al mismo
contacto comercial. Verificar el folio 260 en una copia fresca de Cerro,
con el programa genérico de Corea, el contacto nativo de la nota y el flujo
hasta Validado. Publicar con respaldo y bloqueo, sin crear ese embarque en vivo.

T273 agrega Calibre después de Embalaje en las líneas de Notas de venta
y proformas de Exportaciones. Reutilizar el maestro de calibres de fruta
y su ámbito de empresa. Permitir notas existentes sin calibre y conservar
cantidades, embalaje y precios. Certificar `document-design` en Desarrollo,
Cerro El Plomo y QA-Cerro, con prueba de selección y guardado en copia,
publicación con respaldo y comprobación de la vista efectiva y su paridad.

T272 usa `packing-dashboard` en Desarrollo, Cerro El Plomo y QA-Cerro. El
panel separa kilos de exportación producidos en OT terminadas y kilos de
recepciones de fruta embalada validadas, según la fecha de cada operación y
sin duplicar repaletizados. Las últimas OT muestran especie, variedad, kilos
por resultado y porcentajes sobre los kilos a proceso. Resaltar en rojo
la exportación bajo 80 %. Verificar ambas tarjetas y sus tarjas, la tabla y
el acceso a la OT con el perfil existente. Publicar el mismo paquete
certificado en copias frescas, con respaldo, bloqueo y paridad.

T274 publica `harvest-operations --with-activity-costs` en Desarrollo,
Cerro El Plomo y QA-Cerro. En las actividades propias y de contratistas,
OT Cosecha exige una orden nativa de la misma empresa. Al entrar a Costeo,
sumar el importe de la actividad una sola vez al costo de la OT, además
del costeo propio de Cosecha. Conservar el flujo contable de cada módulo
y la auditoría de las OT. Con una tarifa que no limita los centros,
ofrecer el maestro activo del plan Centro de costos de la empresa.
Probar ambos registros, aislamiento, retorno de Costeo y el caso
reportado en copia antes de publicar.

T271 ajusta el PDF mensual de Packing en Desarrollo, Cerro El Plomo y
QA-Cerro. En el comprador y encabezado usar la casa matriz nativa de la
sucursal. Mostrar el tipo de cambio guardado, calibre después de variedad,
tarifa unitaria USD si viene de esa lista y precio en CLP a dos decimales.
Mantener importes y documentos existentes. Certificar el paquete
`producer-advances`, revisar el PDF y el anexo corto/largo en las copias
y comprobar la proforma reportada en la copia de Cerro antes de publicar
con respaldo, bloqueo y paridad.

T270 usa el paquete `producer-advances` en Desarrollo, Cerro El Plomo y
QA-Cerro. Packing → Facturación reutiliza el maestro de listas de
Productores. En Preparar compra mensual, Contrato conserva el flujo
vigente. Lista de precios toma kilos de salida de las OT del período y
requiere una tarifa fija en CLP o USD (T396) para el calibre de cada tarja. La vigencia
se coteja con la fecha de la OT y la conversión a moneda de la compañía
usa la fecha de proforma. Guardar regla, calibre, kilos, tarifa y tipo de
cambio en el anexo de origen. Mantener resumen por variedad, impuestos,
revisión, factura en borrador y controles de duplicados. Certificar el
mismo paquete en copias de los tres destinos y publicar con respaldo,
bloqueo y paridad. Configurar los precios reales desde el menú autorizado.

T269 identifica todas las tarjas de entrada ya asignadas a otra OT en la
carga de procesos por Excel. El aviso señala OP, fila, folio del archivo y
la parte vigente cuando es distinta. Verificar el Excel reportado en copia
de Cerro. Certificar el mismo paquete de Packing en las copias de Desarrollo,
Cerro y QA-Cerro antes de promoverlo junto con T268.

T268 completa pallets de Packing importados por Excel con aportes de distintos
productores y calibres, cuando coincidan especie, variedad, tipo de fruta y
producto. Conserva folio, cajas, kilos, inventario y la tarja de cada OT de
origen. La respuesta 10981 confirma el calibre del propio aporte para la
liquidación. El detalle del recibidor usa los kilos de cada calibre y las
ventas ingresadas por calibre. El precio pool agrupa por ese calibre. La
asignación al productor conserva el folio y suma sus aportes. Preservar las
liquidaciones y documentos anteriores. Publicar el mismo paquete
`reception-excel --with-mixed-pallet-settlement` en Desarrollo, Cerro y
QA-Cerro, con copia fresca de cada destino, respaldo, bloqueo y paridad.
El paquete mantiene la versión de esquema 18.0.2.9.8 de Exportaciones y
carga el cambio de liquidación desde el overlay. El gestor compara la
huella de la base instalada y actualiza el esquema únicamente para
Packing. Los maestros de formatos y sus relaciones se preservan.

T267 actualiza reception-excel para importar procesos de Fruit Services en
Cerro El Plomo, Desarrollo y QA-Cerro. Un folio repetido en la misma OP y línea
se admite para calibres distintos del maestro. Cada calibre conserva sus cajas,
kilos y embalaje en una tarja E identificable, con el folio de pallet original
visible en la OT. La sección Fruta IQF / Merma admite los folios detallados 2
(comercial) y 3 (desecho) y concilia sus kilos netos con Rendimiento. La carga
deja la OT abierta y conserva la modalidad resumida anterior.
La respuesta 10973 confirma que el Tipo 3 queda únicamente en Cuadratura.
El detalle conserva folio, embalaje del maestro, bandejas y kilos brutos y
netos. No requiere producto de inventario ni genera tarjas de stock.
Una tarja C dividida manualmente se reconoce por la guía y su vínculo nativo
de origen cuando una única parte vigente coincide en cajas y kilos. Las
existencias, reservas y asignaciones se validan como para cualquier entrada.
Validar primero
en las copias privadas usando Desarrollo como QA de ingeniería. Por el orden
solicitado, publicar el mismo paquete certificado en Cerro y después en
Desarrollo y QA-Cerro, con respaldo, bloqueo y verificación de paridad.
La opción --t267-cerro-first está limitada al paquete de T267 y exige los
certificados del mismo paquete en Desarrollo y Cerro antes de publicar.

T264 actualiza `harvest-operations` en Desarrollo, Cerro El Plomo y QA-Cerro.
La pestaña Costeo en dólares presenta el costo empresa de cosecha propia y
el costo total, incluidas bonificaciones, de contratistas. Usa la fecha local
de la OT en Chile y la cotización nativa de la compañía legal disponible
ese día o la última de los seis días anteriores, como el proveedor del
Banco Central. Muestra la fecha efectiva y avisa si falta
una cotización. La medida Valores en US$ suma los valores convertidos de
cada OT en la analítica nativa. Inicializar los campos del informe sin cambiar
la contabilización, los importes originales, las OT ni su auditoría.
Validar en copias frescas y publicar el mismo paquete con respaldo,
bloqueo compartido y paridad.
Para completar el período histórico del caso, aplicar solo observaciones USD
oficiales que falten en el maestro nativo para las fechas de las OT revisadas.
`tools/ops/backfill_harvest_usd_rates.py` ensaya el plan en copia y permite
repetirlo bajo el bloqueo compartido con respaldo previo. Los valores nativos
ya registrados se conservan.

T262 actualiza el panel y el registro de Cosecha con `harvest-operations` en
Desarrollo, Cerro El Plomo y QA-Cerro. Para OT en cajas, mostrar el peso
capturado o declarado y, a falta de ambos, calcular cajas por kilos del
embalaje nativo. El indicador y las razones del panel usan ese peso. Para
contratistas costeados o contabilizados, sumar Costo Total con bonificaciones.
Conservar los pesos ingresados, las unidades de recepción, registros y
documentos. Certificar copias frescas y publicar el mismo paquete con respaldo,
bloqueo y paridad.

T260/T261 actualizan `harvest-operations` en Desarrollo, Cerro El Plomo y
QA-Cerro. Precargar cada trabajador de la cuadrilla contratista una vez y
conservar sus valores al volver a elegirla. Rechazar nuevas líneas repetidas
y evitar aprobar, costear o generar proforma con trabajadores duplicados.
Mostrar el NIP del maestro, Bonificación y Costo Total (Total Trato más
Bonificación). Generar la proforma nativa en borrador por el costo total.
Conservar las líneas históricas, los maestros y los documentos. Una OT
histórica con cantidades u horas repetidas requiere los valores originales
antes de corregirla. Certificar el mismo paquete en copias frescas y publicar
con respaldo, bloqueo y paridad entre Cerro y QA-Cerro.

T258 amplía `producer-advances` en Desarrollo, Cerro El Plomo y QA-Cerro.
En Productores → Anticipos → Preparar anticipos, Fruta embalada recibida usa
los kilos netos de tarjas E de recepciones validadas de Fruta embalada, por
fecha de recepción y sin corte de proceso. Reutilizar la lista de precios,
las reservas de origen y el flujo de proforma y factura en borrador. Probar
las modalidades existentes, reintentos y duplicados en copias frescas y
publicar el mismo paquete con respaldo, bloqueo y paridad.

T257 amplía el paquete `reception-excel` de T256 en Desarrollo, Cerro El Plomo
y QA-Cerro. Al crear órdenes desde Packing → Importar procesos por Excel,
identificar la fila, tarja C y guía del Excel. Si el folio corresponde a una
sola recepción validada de la empresa activa y la guía difiere, mostrar
también la guía registrada. Conservar la validación, los permisos y los
controles de stock. Probar la discrepancia y la importación con datos de
prueba en copias frescas antes de promover el mismo paquete.

T256 actualiza el diagnóstico de Importar procesos por Excel en Packing,
mediante `reception-excel` en Desarrollo, Cerro El Plomo y QA-Cerro. Cuando
una OP y línea quedan incompletas, indicar la sección y las filas de Excel.
Identificar también el encabezado rechazado y sus columnas requeridas
ausentes o repetidas. Conservar la interpretación de kilos y los controles de
importación. Tras la reapertura, reconocer la fecha de embalaje en formato
chileno día-mes-año, además de fechas nativas de Excel y fechas ISO. Si la fecha
es inválida, el aviso debe señalar F. Embalaje y su fila. Verificar ambos
archivos informados y un proceso válido en copias frescas y publicar el mismo
paquete con respaldo, bloqueo y paridad.

T253 autoriza el paquete `payroll-contract-cause` en Desarrollo, SyS y Cerro
El Plomo, con el mismo paquete en QA-Cerro por paridad. En Nómina → Contratos,
RR. HH. selecciona una causal del maestro de Finiquitos al pasar el contrato
a Vencido. El formulario muestra la causal debajo de Cuenta analítica.
Los contratos con fecha cumplida esperan la confirmación de RR. HH. y conservan
su fecha de término. El cierre de un finiquito contabilizado usa la causal
que RR. HH. ya registró allí. Las instalaciones conservan contratos, causales,
movimientos y liquidaciones existentes. Probar en copias frescas y publicar
el mismo paquete con respaldo y bloqueo compartido.

T255 amplía `reception-excel` en Desarrollo, Cerro El Plomo y QA-Cerro con
Importar registros en Packing → Recepciones → Fruta embalada. El formato de
Packing San Javier usa el folio y fundo para agrupar borradores y N° Lote como
identificador de tarja, según la equivalencia ya usada por el importador.
La recepción exige embalaje y clase de exportación del maestro. Al validar,
se generan tarjas E y stock con las operaciones nativas. Conservar recepciones
históricas, plantillas y la carga de fruta a proceso. Ensayar en copias frescas
y publicar el mismo paquete con respaldo, bloqueo y paridad de Cerro y QA-Cerro.

T254 autoriza `payroll-movement-hours` en Desarrollo, SyS y Cerro El Plomo,
con el mismo paquete en QA-Cerro por paridad. Mostrar la cantidad de horas
en el formulario nativo Movimientos de Empleados antes de Monto. Reusar la
valorización vigente y las reglas salariales de cada ambiente. Probar el
ingreso y cálculo desde el formulario, el consumo por la regla existente y
los movimientos con monto manual. Conservar maestros, importes históricos,
reglas y liquidaciones. Certificar copias frescas y promover con respaldo y
bloqueo compartido.

T252 autoriza `payroll-personal-time` en Desarrollo, SyS y Cerro El Plomo,
con la misma aplicación en QA-Cerro por paridad. En el formulario de Nómina
solo se puede seleccionar un empleado con contrato vigente durante toda la
solicitud. Se conserva el historial, las solicitudes previas y las relaciones
del maestro. Probar el selector y el registro nativo en copias frescas con
un contrato vigente, uno vencido y uno futuro antes de publicar.

T298 aplica `previred-fix` en Desarrollo y SyS. Al exportar licencias,
SIS y Expectativa de Vida toman las tasas del indicador nativo del período
y conservan la base imponible más RIMA. Noviembre de 2026 usa 1,79 % y
0,71 %. Certificar los campos 29 y 94 del TXT descargado desde el asistente
con la liquidación reportada, sin recalcular ni modificar asientos o nóminas
cerradas. La entrega 18.0.3.9.0 conserva las dependencias de 18.0.3.8.7
instaladas en estos destinos. La rama canónica conserva la separación del
motor en 18.0.3.9.1. Usar el mismo paquete probado, con respaldo y bloqueo.

T308 aplica `previred-fix` en Desarrollo y SyS. Con licencia médica,
contrato cerrado dentro del período y días restantes Fuera de contrato, el
campo 13 declara cero cuando no hay asistencia. El movimiento de licencia se
informa en la línea principal con fechas del período y el término queda en la
línea adicional. Validar el TXT de la empresa informada y los campos de cotización
antes de publicar. La entrega 18.0.3.9.4 conserva el proveedor instalado y la
rama canónica mantiene la separación en 18.0.3.9.5.

T299 aplica `previred-fix` en Desarrollo y SyS. Para empresas sin CCAF,
el importe vigente de la liquidación se conserva en el campo 22 y se copia
al campo 73 como crédito IPS. No se acumula un crédito previo. Certificar
el TXT del asistente con las dos liquidaciones reportadas de noviembre de
2026 y conservar la nómina. La entrega 18.0.3.9.2 mantiene el proveedor de
nómina de los destinos y la rama canónica conserva su separación en
18.0.3.9.3. Usar el mismo paquete certificado con respaldo y bloqueo.

T251 autoriza el paquete `previred-indicators` en Desarrollo, Cerro el Plomo,
QA-Cerro y SyS. La extensión de Nómina Simple Digital conserva el maestro,
menú, permisos y formulario existentes. Comprueba el período de la
publicación de Previred y actualiza en una sola escritura UF, UTM/UTA,
AFP, Seguro Social, asignación familiar y los demás valores publicados.
Los campos de independientes sin una tasa propia en la tabla conservan su
valor. La instalación no reescribe indicadores ni liquidaciones. Validar
en copia fresca con la ficha oficial de noviembre de 2026, conservar los
datos de cada destino y promover el mismo paquete con respaldo y bloqueo.
QA-Cerro mantiene bloqueada la salida a internet. Ante un fallo de conexión,
la aplicación puede leer la misma publicación pública desde
`/srv/odoo-data/previred-public/indicadores.html`. Actualizar la copia con
`cache_previred_publication.py` y comprobar el mes antes de guardar.

T250 autoriza actualizar Control de Envases de Cosecha en Desarrollo, Cerro y
QA-Cerro mediante el paquete `harvest-container-control`. Las devoluciones
vinculadas a una recepción de fruta muestran su guía y fecha efectiva. El tipo
de pallet puede vincularse a un envase almacenable del maestro de productos;
generar su detalle desde las operaciones realizadas, sin escribir sobre
devoluciones anteriores. Permitir el faltante de envases sin lote ni serie
en la cuenta del productor en ese flujo, reservando primero el saldo libre.
Mantener los controles de entregas, otros traslados, lotes, series, estados
de origen y empresas. Probar el movimiento nativo, menú y formularios en copias
frescas y publicar el mismo paquete con el bloqueo y los respaldos habituales.

T247 y T249 autorizan `packing-fruit-masters` en Desarrollo, Cerro y QA-Cerro:
especies y grupos de color en el maestro existente de colores; especies, rango
de medida y peso en gramos en el calibre compartido. Conservar IDs, códigos RGB
históricos, empresas y todas las relaciones de las aplicaciones consumidoras.
No cargar ejemplos ni reclasificar datos reales al instalar. T248 se contrasta
con su maestro ya versionado y la aclaración del usuario, sin fusionar tablas.
Exigir el mismo paquete en copias frescas, respaldo, bloqueo y revisión de
menús, formularios y flujo antes de cerrar. Ver `T247_T249_MAESTROS_FRUTA.md`.

T246 autoriza cambiar el productor recibido de fruta a proceso mientras todas
las tarjas C de la recepción conserven su stock en inventario, sin despacho
ni proceso. Publicar `step_packing_producer_change` 18.0.1.1.2 en Desarrollo,
Cerro y QA-Cerro con copias frescas y el mismo paquete probado; conservar
datos y aislamiento de QA-Cerro. La instalación no corrige registros reales.
Ver `T246_PRODUCTOR_RECEPCION.md`.

La revisión del reclamo de versiones Harvest del 26-11-2026 mantiene el paquete
certificado 0.0.11 en Desarrollo, Cerro y QA-Cerro y corrige únicamente su caché
HTTP. Las entregas reproducibles comparten fecha y tamaño del HTML: el ETag de
Nginx podía validar erróneamente la página anterior. Usar `no-store`, `etag off`
e `if_modified_since off` para el shell, SW y manifiesto; conservar los recursos
con hash y los pendientes del navegador. La reparación usa el mismo paquete,
prueba real en Nginx/Chromium desde 0.0.3 y 0.0.5, respaldo, bloqueo y revisión
de Desarrollo primero. No cambia addons ni datos. Ver `HARVEST_CACHE_VERSIONES.md`.

T241 autoriza corregir las relaciones de embalaje de las recepciones indicadas
en el plan privado de Cerro, sucursal Packing San Javier. Conservar kilos,
cajas, productos/lotes de los movimientos históricos y la corrección nativa
de producto. Armonizar solo el embalaje y su etiqueta en los anticipos aún en
borrador, sin cambiar precios, impuestos, cambio ni importes. Usar
`correct_reception_packaging.py` con copia fresca, repetición sin escrituras,
comparación completa de datos conservados, respaldo decodificado y bloqueo
compartido. No instala addons ni genera movimientos o documentos financieros.
Las referencias no encontradas requieren aclaración: no inferir otros folios
ni acreditar catorce correcciones si solo se identificaron doce. Mantener el
ticket abierto mientras falten referencias. Ver `T241_CORRECCION_EMPAQUETADO.md`.

T243 (10677, adjunto 3644) autoriza Harvest 0.0.11 y `step_harvest_launcher`
18.0.1.6.0 en Desarrollo, Cerro y QA-Cerro. La opción Folio de tarja → Sin tarja
se aplica a las nuevas OT y desactiva la asociación de trabajador a folio.
Se registra la cosecha con su trabajador, cajas y kilos nativos, dejando vacío
el folio. No se abre ni cierra una tarja en el dispositivo. Se conservan las
entregas ya registradas y su ciclo de cierre y aprobación por OT. Certificar
el paquete en copias privadas `t243_<commit-backend>`, incluido el registro
con y sin folio, el reintento de sincronización y la regresión de T242.

T242 (10673, adjunto 3643) autoriza Harvest 0.0.10 y `step_harvest_launcher`
18.0.1.5.0 en Desarrollo, Cerro y QA-Cerro. Las nuevas OT con peso estándar
usan el embalaje nativo del grupo Cosecha y conservan sus kilos por caja al
crear la OT. La entrega registra cajas como cantidad de trato y calcula el
peso con dos decimales. El modo manual conserva el ingreso de kilos con dos
decimales. La configuración móvil aplica a nuevas OT y las anteriores conservan
sus unidades y registros. Una diferencia del peso maestro al crear una OT
offline se informa antes de registrar la entrega y conserva la cola pendiente.
Certificar el mismo backend y web en copias privadas `t242_<commit-backend>`.
Comprobar selección de envase, cálculo estándar, captura manual y sus registros
nativos, además de las transiciones, permisos, reintentos y asistencia vigentes.
Publicar primero en Desarrollo, con respaldo, bloqueo compartido, controles de
concurrencia y versión y paridad de Cerro/QA-Cerro. El APK Android conserva su
alcance independiente.

T240 autoriza corregir los kilos de siete tarjas C de la sucursal indicada en
el plan privado, únicamente en Cerro. La confirmación humana durante la atención
incluye actualizar dos anticipos en borrador, sin facturas, conservando precios,
tipo de cambio e impuestos. Usar `correct_reception_weights.py`: copia fresca,
prueba de repetición, respaldo nuevo, bloqueo y rechazo de cambios concurrentes.
Conservar cajas, lotes, propietarios y movimientos históricos; agregar solo
las diferencias mediante movimientos nativos de stock de tercero, sin valoración
ni contabilidad. Comprobar los formularios reales y ambos borradores, retirar
la sesión temporal y conservar evidencia privada. No actualiza addons ni los
datos de capacitación de QA-Cerro. Ver `T240_CORRECCION_KILOS_RECEPCION.md`.

Las respuestas humanas T236/10650 y T237/10648 amplían la entrega a Harvest
0.0.9 y `step_harvest_launcher` 18.0.1.4.1. La 0.0.8 se publicó inicialmente
solo en Desarrollo; no acredita esas respuestas ni el cierre de los tickets.
La entrega completa debe volver a certificarse como un mismo paquete con
`harvest-app` en Desarrollo, Cerro y QA-Cerro. El ciclo móvil Cerrar OT →
Revisar y aprobar → Enviar OT confirma las entregas del dispositivo en Odoo.
Permite reabrir antes de Enviada, elige un aprobador en la creación (incluido
el ingresador) y ejecuta la aprobación nativa con sus permisos existentes.
No costear ni contabilizar por una transición móvil, ni degradar OT históricas.
El envío debe completar y confirmar las tarjas pendientes; una OT Enviada
rechaza reapertura y nuevas entregas, conservando los reintentos por UUID.
Mostrar el vínculo a la OT nativa y preservar los pendientes al actualizar.

Cuadrillas toma tipo de tareo y contratista del maestro. El enrolamiento conserva
empleados, cargos y miembros nativos. Preparar el cargo Cosechero por empresa,
si falta, mediante configuración versionada y conservar los permisos del operador.
El enrolamiento usa ese cargo del maestro. La asistencia usa `hr.attendance`, con
la cuadrilla relacionada y los permisos existentes, desde los dos menús de Cosecha.
La cola por ambiente, usuario y empresa envía empleados y asistencia antes de las
entregas. La primera etapa usa la misma tabla nativa de asistencia con ámbito
explícito de Cosecha: los menús de Cosecha la consultan y las búsquedas ordinarias
de RR. HH. y nómina la excluyen. No generar entradas de trabajo ni horas extra
para esa asistencia ni alterar la asistencia ordinaria existente. La integración
con RR. HH. corresponde a una etapa posterior. No crear empleados ni asistencias
reales al publicar; el cargo Cosechero se prepara como configuración versionada.

Certificar el backend y el web juntos en copias frescas de los tres destinos,
con stage `t236237_<commit-backend>`, preservación y pruebas de contexto,
enrolamiento, entrada/salida, reintentos y transiciones. La opción de escritura
del proxy se limita a esas copias, al origen loopback exacto y a las tres rutas
Harvest explícitas; la revisión de ambientes publicados conserva solo lectura.
Verificar también el formulario nativo, menú, pantallas móviles y versión servida.
Publicar el mismo paquete primero en Desarrollo, con respaldo, bloqueo común,
rechazo de cambios concurrentes y de downgrade, y paridad Cerro/QA-Cerro.
El APK piloto Android conserva su alcance independiente de Desarrollo.

T239 actualiza `step_packing_ticket_revision` a 18.0.1.2.8 con `reception-excel`
en Desarrollo, Cerro y QA-Cerro. Una guía del productor puede abarcar varias
referencias externas de recepción del mismo fundo; no identifica por sí sola
una carga duplicada. Conservar la unicidad de referencia por empresa, packing,
temporada y fundo, y la de los números de tarja. Probar las cuatro referencias
del adjunto con sus ocho tarjas, kilos y envases en copia fresca, sin mover stock
ni guardar la carga del cliente en los destinos reales. Certificar el mismo
paquete, revisar menú y formulario y publicar con respaldo, bloqueo compartido,
ausencia de downgrade y paridad, conservando la capacitación de QA-Cerro.

La revisión solicitada el 24-11-2026 autoriza preparar Harvest 0.0.7 y un APK
Android de prueba exclusivamente para Desarrollo. El contenedor usa el HTTPS
canónico y la sesión nativa Odoo; conservar usuarios, credenciales, perfiles y
empresas existentes. La identidad del usuario y empresa del piloto debe quedar
confirmada antes de acreditar su acceso. No autoriza publicar esta versión en
Cerro, QA-Cerro ni los demás ambientes. Certificar los mismos archivos web en
una copia fresca mediante `prepare_harvest_web_copy.py`, con backend idéntico,
registros conservados y feature `harvest-android-pilot` / etapa `harvestandroid`.
Revisar la captura móvil y manual, almacenamiento durable y conservación de
pendientes, selector de empresas y cuarteles, junto a los formularios nativos.
Publicar solo el paquete revisado, con respaldo, bloqueo compartido y rechazo
de cambios concurrentes o downgrade. El proxy temporal de revisión admite
`--user-id` para comprobar un perfil existente sin ampliar permisos ni cambiar
claves; sigue siendo de solo lectura y no acredita un login con contraseña ni
una escritura desde hardware Android. La opción explícita `--allow-copy-sync`
solo habilita `POST /api/harvest/sync` en la copia `harvestandroid` certificada,
con origen loopback exacto y destino privado; conserva bloqueadas las demás
escrituras y los ambientes publicados. Registrar su política sin sesión en
`harvest-review-policy.json`, comprobar la sincronización nativa y su reintento
sin duplicados con `smoke_harvest_android_sync.py` y retirar las sesiones al
terminar. El smoke exige certificado y política del mismo stage, origen exacto
de loopback y una OT y trabajador nativos existentes. Comprueba primero el
rechazo de un scope alterado, luego una entrega QA y el reenvío del mismo UUID
sin otra línea. Su evidencia omite nombres, credenciales y sesiones y se guarda
fuera del checkout. La certificación preserva
el backend y los registros iniciales; ese ensayo posterior puede crear sus
registros de prueba únicamente en la copia. Registrar por separado compilación,
pruebas web y prueba real en dispositivo. La distribución del piloto debe
identificar su APK, versión, hash y resultado de instalación.

T235 amplía `step_cosecha_operations` a 18.0.1.2.0 con `harvest-app` en
Desarrollo, QA-Cerro y Cerro, completando la entrega conjunta T233/T234/T235.
La hoja de costeo toma la labor y unidad de la cabecera cuando faltan en las
líneas. Busca la tarifa vigente en la unidad registrada; muestra su mínimo y
calcula Total trato = Tarifa × Cantidad, Variable trato = máximo(Total trato −
Sueldo base, 0). La consulta usa copias virtuales y conserva los insumos
históricos. Al costear o contabilizar se guardan explícitamente los insumos
nativos; lo contabilizado conserva esa tarifa. Volver a Aprobado solo opera
desde Costeo sin documentos asociados, con el permiso original de escritura.
Probar el caso adjunto de QA-Cerro y las transiciones en copias frescas de los
tres destinos. Publicar el mismo paquete con respaldo, bloqueo y paridad, sin
actualizar el núcleo Cosecha ni cambiar maestros o documentos reales.

T233 revisión móvil, T234 y T235 se entregan juntos con `harvest-app` en Desarrollo,
QA-Cerro y Cerro: Harvest 0.0.6 y `step_cosecha_operations` 18.0.1.2.0.
Cuartel permanece visible en Nueva OT en todos los modos de ubicación; se exige
en modo Cuartel y conserva la selección nativa opcional en los otros modos.
El panel Cosecha inicia en Hoy, agrega Ayer, Especie y Fundo, muestra las once
columnas del adjunto y desplaza Control operativo al final en horizontal.
Dotación cuenta una vez los trabajadores de los registros y entregas nativos;
si no hay líneas de asistencia, usa la cuadrilla asignada. Conserva las horas
registradas en la OT, sin sustituirlas por las horas planificadas de la cuadrilla.
Horas por jornada se configura en la empresa, con 8 horas iniciales; el promedio
es Kilos / Horas totales × Horas por jornada, sin dividir por cero. Consultar
costos nativos sin recalcular ni guardar las líneas originales. Respetar las ACL,
la empresa activa y las relaciones originales. No actualizar el núcleo Cosecha
ni sus históricos para esta ampliación: el módulo de operación extiende su acción.
Certificar el mismo backend y web en copias frescas, comprobar los formularios
móviles y de escritorio, filtros, cálculos, configuración y conservación.
Publicar primero Desarrollo, con respaldo y bloqueo compartido; mantener la
paridad e independencia de Cerro y QA-Cerro. Los prototipos SAG conservan su alcance.

T233 autoriza `harvest-app` en Desarrollo, QA-Cerro y Cerro. Harvest 0.0.5 y
`step_harvest_launcher` 18.0.1.2.1 usan la relación nativa de Cuartel al
crear una OT en el modo Cuartel. El formulario solicita un cuartel del centro
elegido, limpia la elección si cambia el centro y conserva el ID en la OT local
hasta la sincronización. Validar en el servidor la pertenencia al centro, los
permisos y la coherencia con la OT existente. Los registros y pendientes
anteriores sin cuartel conservan su flujo. Certificar en copias frescas la
selección móvil, la creación nativa y el reintento; publicar el mismo paquete
con respaldo y bloqueo, empezando por Desarrollo. Conservar el aislamiento de
QA-Cerro y verificar la versión, el menú y el formulario en cada destino.

El selector de empresa solicitado el 23-11-2026 amplía Harvest a 0.0.4 en
Desarrollo, QA-Cerro y Cerro. Usa las empresas autorizadas de la sesión nativa
y su cookie `cids`, sin cambiar permisos, empresas predeterminadas ni maestros.
Conservar los pendientes por base, usuario y empresa; bloquear el cambio sin
conexión o mientras se sincroniza, y verificar el contexto nuevo antes de
habilitar el registro. El backend 43b2c8e1 no cambia. Certificar el mismo
paquete estático en copias frescas con `prepare_harvest_web_copy.py`, sin
actualizar addons ni duplicar migraciones ya probadas. Probar el selector en
móvil, ida y vuelta entre empresas, pendientes conservados y separación de
datos. `publish_harvest_web.py` exige esas pruebas, Desarrollo publicado primero,
respaldo, bloqueo compartido, backend idéntico, ausencia de downgrade y de cambios
concurrentes. Conservar la capacitación y el aislamiento de QA-Cerro.

Decisión explícita del usuario, 23-11-2026: los requerimientos pueden exigir
modificar también el core propio. Sustituir las aplicaciones y pantallas Studio
afectadas por código versionado con layout y marca Steps, conservando relaciones,
registros y flujo. Esta autorización de implementación mantiene los destinos
de cada requerimiento y los controles de copia, publicación, respaldo y bloqueo.

T231/T232 se prueban y publican con `harvest-app`: `step_cosecha_operations`
18.0.1.0.1 y `step_harvest_launcher` 18.0.1.2.0 en Desarrollo, Cerro y QA-Cerro.
La PWA tiene su repositorio propio `stepconsulting/step_harvest`, rama canónica
`main` (checkout independiente `step_harvest_web`); no corresponde al repositorio
legado `fjcaroe/step_harvest`. Certificar sus mismos archivos compilados junto
al paquete Odoo en copias de los tres destinos. El API identifica su contexto
por base, UUID, usuario y empresa efectivos, y rechaza sincronizaciones sin ese
contexto o con uno diferente antes de crear registros. Las lecturas conservan
las relaciones, permisos y controles de compañía nativos. El acceso Harvest
resuelve el dominio de los tres destinos por la base real, aunque un parámetro
antiguo apunte a Desarrollo; una copia privada conserva su ruta local. Las
jornadas nuevas enlazan IDs nativos de fundo, variedad, centro y cuadrilla, y las
existentes se seleccionan por su ID. Rechazar trabajadores o documentos de otra
empresa, así como identificaciones ambiguas. La PWA no ofrece datos
de ejemplo cuando falta sesión o una lista está vacía; sus pendientes se separan
por contexto. Los datos locales antiguos sin atribución se conservan para revisión
y no se asignan automáticamente. El service worker almacena solo archivos de
la app, sin respuestas del API ni autenticación y sin borrar cachés de otras apps.
Mantener paquetes estáticos y despliegues separados por destino para no publicar
en Cerro al revisar Desarrollo. Exigir menú, formulario de tarifas, lectura real,
contexto, cola local y paridad de los paquetes publicados.

T231 actualiza `step_cosecha_operations` a 18.0.1.0.1 con `harvest-operations`
en Desarrollo, Cerro y QA-Cerro. Los accesos originales de tarifas propias y
contratistas abren el formulario propio de Cosecha con labor y unidad visibles,
sin heredar los subformularios Studio de la tarifa general.
Conservar la relación nativa entre labor y producto y proponer la unidad de su
ficha, respetando una unidad explícita. El selector de centros admite el plan
raíz existente Centro Costos / Centro de costos y sus hijos, limitado a la
compañía del documento o registros compartidos. No recalcular tarifas ni alterar
maestros al actualizar. Probar creación, modificación, cálculo nativo y selección
de centros en copias frescas; verificar menú, formulario y flujo antes de publicar
el mismo paquete con respaldo, bloqueo compartido, paridad y aislamiento.

T230 actualiza `step_budget_design` a 18.0.1.4.1 con `budget-design` en
Desarrollo, Cerro y QA-Cerro. La respuesta del usuario en este chat confirma
Variación = (Real − Presupuesto) / Presupuesto y solo cuentas de gastos/costos
publicadas. Separar Operación de Inversión/Crecimiento, respetar el libro
contabilizado y los permisos de T229. Mostrar rojo si la variación es positiva
y azul en los demás valores calculables; bases en cero o datos faltantes quedan
sin porcentaje. Monto presupuestado y Proyección conservan su alcance previo,
incluidos los centros antiguos sin etapa; Proyección agrega totales. Presupuestos muestra una fila por
centro con hectáreas del maestro y estimaciones vigentes sin duplicar revisiones;
las dos últimas columnas promedian los valores disponibles. CONTROL compara
solo centros en Operación, separa Cosechar de las demás actividades y calcula
diferencia, variación y costo real por hectárea. Maestros va debajo del Flujo
recomendado. Exigir copias frescas, mismo paquete, respaldo, bloqueo, preservación
y revisión del panel, sus filtros, los formularios y el flujo en los tres destinos.

T229 actualiza `step_budget_design` a 18.0.1.3.2 con `budget-design` en
Desarrollo, Cerro y QA-Cerro. Control de costos → Costos reales consulta
apuntes publicados con distribución analítica, sin copiar montos a otra tabla.
Desglosa centros, conserva una fila sin centro para la parte no asignada y
evita duplicar importes por planes independientes. Los planes de temporada,
centros y actividades son relaciones configurables a los maestros existentes.
El Excel conserva las 17 columnas del anexo. CLP y USD usan los importes
originales y el libro operacional contabilizado de Steps cuando corresponde;
conservar su fecha/tasa fijada al registrar el comprobante. Solo si no aplica
ese libro, convertir con la tasa real de la fecha. Los faltantes quedan vacíos y el
redondeo conserva el total del apunte. Intersectar permisos y reglas del apunte
original en búsquedas y lecturas directas. Resolver grupo y origen con la
jerarquía producto → subcategoría → categoría, la empresa del apunte y las
reglas nativas de grupos. Probar filtros, reversas, repartos, descarga,
preservación y lectura con el perfil empresarial existente en copias frescas;
revisar listado, formulario y Excel
antes de publicar el mismo paquete con respaldo, bloqueo y paridad. No publicar
ni modificar comprobantes existentes durante la verificación.

T228 actualiza `step_budget_design` a 18.0.1.2.0 dentro de `budget-design` en
Desarrollo, Cerro y QA-Cerro. El panel filtra temporada y especie desde los
maestros, presenta importes en CLP o USD y separa las etapas Inversión y
Crecimiento de la operación. El resultado por especie respeta la naturaleza
del grupo. Los presupuestos recientes muestran Cosecha, Mantención, Valor
total, Kilos estimados, Costo unitario y Costo ha. Los kilos corresponden a la
estimación validada más reciente por centro y temporada, sin duplicar revisiones
ni multiplicar su total por cuartel. Indicar datos o tasas faltantes. Probar
sumas, filtros, conversiones y aislamiento en copias frescas, revisar el panel
en navegador y publicar el mismo paquete con respaldo, bloqueo y paridad.

T227 amplía `step_management_estimation_entry` a 18.0.1.1.2 dentro de
`budget-design`, en Desarrollo, Cerro y QA-Cerro. Calcular detalle genera
una línea por cuartel nativo con sus hectáreas y plantas, conservando los
rendimientos editados por cuartel. Los borradores previos se despliegan al
recalcular. La migración permite varios cuarteles del mismo centro sin
reescribir filas, cantidades ni validaciones históricas. Probar cálculo,
duplicados, revisiones y el caso reportado en copias frescas antes de publicar
el mismo paquete con respaldo, bloqueo compartido, paridad y aislamiento.

T226 amplía el paquete `budget-design` en Desarrollo, Cerro y QA-Cerro con
`step_management_estimation_entry`. Extiende el puente agrícola instalado y
permite seleccionar centros en el
detalle de estimaciones, toma plantas, superficie y cuarteles del maestro,
y agrega Fundo al encabezado. Ambos selectores respetan Fundo, Especie y
Variedad. Conservar las estimaciones históricas y sus importes y probar los
métodos Plantas, Hectáreas y Kilos en copias frescas antes de publicar el
mismo paquete con respaldo, bloqueo, paridad y aislamiento.

T225 actualiza `budget-design` en Desarrollo, Cerro y QA-Cerro. En el detalle
del presupuesto, Producto aparece debajo de Actividad y usa el grupo asignado
en la ficha de producto. El campo libre de actividad se retira de la vista sin
reescribir sus datos. Configuración → Actividades abre las cuentas del plan
existente Actividad para el perfil administrador de Gestión y Costos.
Comprobar selección, guardado y el maestro nativo en copias frescas antes de
promover el mismo paquete con respaldo, bloqueo compartido y paridad.

T224 actualiza `budget-design` en Desarrollo, Cerro y QA-Cerro. Permite editar
y guardar la distribución de un presupuesto general manual. La cuadratura
se exige al validar y aprobar el presupuesto con todos sus meses guardados.
Probar el guardado del formulario en copias frescas y publicar primero en
Desarrollo. Los dos destinos Cerro deben recibir el mismo paquete, con
respaldo, bloqueo compartido y preservación de los presupuestos existentes.

T220 autoriza publicar en Cerro y QA-Cerro la ampliación instalada de
Presupuestos de Gestión y Costos, con el paquete `budget-design`.
La versión y los archivos deben coincidir con Desarrollo. Certificar el
mismo paquete en Desarrollo y en copias de ambos destinos. Verificar los
menús de presupuesto, la plantilla por temporada, el cálculo y la revisión
de un presupuesto. Mantener los registros históricos, los permisos y la
capacitación. Publicar con respaldo y bloqueo compartido.

T221 usa `bpa-inventory` en Desarrollo, Cerro y QA-Cerro. El menú habitual de
Aplicaciones foliares conserva el ingreso manual de productos. Inventario
prepara el movimiento desde el tipo Consumo BPA de la empresa de la aplicación
y Bodega conserva la validación. El reparto por hectáreas se guarda con el
movimiento y usa la valoración estándar de Inventario en Cerro. Comprobar
el formulario, el flujo, la distribución y el aislamiento por empresa en
copias frescas. No generar ni confirmar consumos reales al publicar.

T222 publica `activities-company` 18.0.1.3.0 en Cerro y QA-Cerro con el
paquete ya instalado en Desarrollo. Validar los seis menús de Actividades,
el formulario de cuadrilla y el guardado del trabajador con la empresa y
el contratista correctos. Comprobar en copias el rechazo de trabajadores de
otra empresa o contratista. Conservar las cuadrillas, sus líneas y accesos.

T223 compara Tesorería y Multimoneda con las versiones efectivas de
Desarrollo. Para Cerro productivo, `publish_treasury_enterprise.py` usa el
núcleo del paquete `82a3e8f` con el puente Enterprise de esa misma revisión.
Los cinco menús conservan sus acciones, permisos e identificadores. Exigir una
copia fresca de Cerro, comparar los archivos del núcleo con Desarrollo y
verificar los cinco accesos, el panel de Tesorería y el formulario de Pago.
Publicar con respaldo y bloqueo compartido. Los informes Community siguen
el circuito autorizado para Desarrollo y QA-Cerro.

T218 usa `reception-excel` en Desarrollo, Cerro y QA-Cerro. Packing →
Maestros → Materiales de embalajes abre las fichas nativas de productos de
la categoría de embalajes y sus subcategorías. Verificar el menú, listado,
formulario y filtro en copias con los productos existentes. Publicar el
mismo paquete con respaldo y bloqueo.

T217 usa `monthly-accounting-books` en Desarrollo, Cerro, QA-Cerro y SyS.
Los menús de Clientes y Proveedores abren los libros Excel de la empresa
activa. Ventas usa la fecha de factura para elegir el período. Compras y
Honorarios usan la fecha contable y muestran la fecha original del documento
en el Excel. Probar los cruces de mes en ambos sentidos. Usar documentos chilenos
contabilizados y los saldos en moneda contable, con notas de crédito negativas.
Verificar los tres menús, el asistente y los totales del Excel en copias.
Publicar el mismo paquete con respaldo y bloqueo.

T216 usa `reception-excel --with-fruit-report-date` en Desarrollo, Cerro y
QA-Cerro. El informe de fruta a proceso agrupa por la fecha prevista. La
fruta embalada conserva la fecha efectiva. La actualización reaplica las
acciones de Packing para conservar los filtros de devoluciones. Verificar
los menús, el pivote y sus totales con recepciones de fechas distintas en
copias del destino antes de publicar el mismo paquete con respaldo y bloqueo.

T275 usa el mismo paquete en Desarrollo, Cerro y QA-Cerro para agrupar
también el Informe fruta embalada por la fecha prevista. Las recepciones
históricas sin fecha prevista usan la efectiva o la fecha de operación.
El pivote permite agrupar por Calibre con el maestro de la línea de recepción.
Comprobar fechas de meses distintos, agrupación por calibre, medidas y
exclusión de devoluciones. Publicar con copias frescas, respaldo y paridad.

T215 amplía `reception-excel --with-interplant` en Desarrollo, Cerro y QA-Cerro.
Packing → Despacho → Packing List muestra los documentos de la sucursal
emisora según la compañía de su guía. El mismo documento y folio siguen
vinculados al embarque de la matriz. La regla adicional concede lectura a
la emisora y conserva los permisos de creación, edición y eliminación.
Probar el documento existente de M0260 desde Cool & Go y desde la matriz.

T213 amplía `reception-excel --with-interplant` en Desarrollo, Cerro y QA-Cerro.
El Packing List de sucursal toma la guía confirmada y sus tarjas, conserva
la compañía matriz del documento y se muestra en Tarjas y despachos.
Reutilizar la secuencia de la matriz o la global vigente. Crear la secuencia
nativa de la matriz solo cuando falten ambas. Probar desde la sucursal
activa, verificar el reflejo en la matriz y revertir el caso en la copia.
La corrección posterior del selector requiere probar el autocompletado en el
navegador con la matriz activa y guardar el caso M0260 / guía 6666 desde
Cool & Go en la copia privada de QA-Cerro.

T214 amplía `reception-excel --with-interplant` en Desarrollo, Cerro y QA-Cerro.
El importador agrupa por referencia del Excel y fundo resuelto. Conserva el
folio de origen en cada borrador y comprueba duplicados dentro de empresa,
packing, temporada y fundo. Verificar el adjunto con las equivalencias del
último intento solo en una copia privada de QA-Cerro y revertir la prueba.
Los borradores conservan kilos, envases, guía y propietario por fundo.

T212 amplía `reception-excel --with-interplant` en Desarrollo, Cerro y QA-Cerro.
En Packing → Despacho → Despacho, el tipo Embarque ofrece contactos marcados
para Exportación y embarques validados de la matriz autorizada del usuario.
Conservar la compañía de origen de la guía y el vínculo nativo con el embarque.
Mostrar la sucursal en Tarjas y despachos, tanto en las guías como en los
Packing Lists. Reutilizar el tipo Embarque y habilitarlo en las sucursales
de la misma empresa cuando su asignación existente esté acotada a ella.
Probar selector, guardado y confirmación en copia, sin confirmar o reasignar
guías existentes durante la publicación.

T211 amplía `agriculture-multicompany` en Desarrollo, Cerro y QA-Cerro.
Grupo del contacto relaciona contactos existentes. La pestaña Productor
permite seleccionar otro productor visible de una compañía compatible,
y la columna de Fundos muestra el grupo del productor vinculado. Probar
el guardado y ambos listados en copias frescas. Las fichas y sus grupos
quedan intactos durante la publicación.

T210 actualiza `step_export_document_revision` con `document-design` en
Desarrollo, Cerro y QA-Cerro. La nota usa la modalidad del maestro de la
empresa, su matriz o compartida. La acción de Notas de venta usa el
formulario de Exportaciones, enlazado a las vistas del maestro Steps de
Packing. El maestro y la relación logística reutilizan `product.packaging`.
El selector filtra por Grupo embalaje Exportación, producto y empresa o
matriz, conforme a las reglas de lectura vigentes. El cálculo por cajas
solo ofrece embalajes con peso configurado y propone uno si es el único.
Comprobar en el navegador de una copia de QA-Cerro el caso Cool & Go sin
cliente y el cálculo de 100 cajas de 1,5 kg. En copia de Cerro, comprobar
la entrega nativa con el mismo embalaje y el rechazo de empresas ajenas.

T209 actualiza `step_packing_interplant` a 18.0.1.0.3 con el mismo paquete
`reception-excel --with-interplant`. El almacén de destino se consulta con
el contexto de la planta destinataria autorizada, aunque solo esté activa
la sucursal de origen. Un único almacén se propone automáticamente; varios
requieren selección. Las guías existentes sin selección resuelven el almacén
único al confirmar. No modificar las membresías del usuario ni su compañía
activa y conservar la recepción pendiente de validación en destino.
Reutilizar lotes nativos de igual código, producto y empresa al retornar o
recibir fruta nuevamente; conservar los vínculos de origen de cada movimiento
y el origen inicial del lote, sin sobrescribirlo. La migración conserva la compañía nativa de las tarjas anteriores al campo de compañía persistente, sin alterar stock ni maestros. Exigir 24 pruebas por copia, selector visual con una sola sucursal activa y
reproducción de la guía reportada mediante `run_interplant_draft_probe.py`
en una copia certificada de Cerro, siempre revertida. No confirmar una guía
real del cliente como prueba. Publicar y verificar el mismo paquete en
Desarrollo, Cerro y QA-Cerro, con respaldo y aislamiento intactos.
Si QA-Cerro aún no tiene el tipo nativo de traslado, usar
`configure_interplant_qa_type.py` con las dos plantas autorizadas: exige
prueba revertida en su copia, respaldo nuevo y conservación de guías y stock.
La revisión visual de guías nuevas espera cada respuesta de cálculo antes
de continuar y comprueba la propuesta automática del almacén único.


T207–T208 se entregan con `reception-excel --with-interplant` en Desarrollo,
Cerro y QA-Cerro. El paquete incluye `step_packing_interplant` 18.0.1.0.0 y
`step_packing_ticket_revision` 18.0.1.2.5. Tipo despacho precede al destinatario
y selecciona clientes, productores o empresas y sucursales del mismo grupo.
En Folio Pallet se eligen tarjas C, E y N con stock libre; usar Traer detalle
de pallets antes de confirmar. Se conservan instructivos de exportación y
traslados de materiales mediante movimientos nativos.

El traslado interplanta deja una recepción pendiente en Packing / Recepciones /
Recepciones interplanta. La planta receptora debe validar la llegada; hasta
entonces no tiene stock disponible. Preservar folio, lote, propietario,
cantidades y vínculos originales. No ampliar asignaciones de maestros ni
permisos de otras empresas para efectuar el traslado. Probar con un operador
que tenga acceso solo al destino y rechazar reservas, duplicados o cambios
en el origen, lote y cantidades de una recepción pendiente.

Las recepciones con devolución realizada se excluyen de los listados vigentes
y los informes dinámicos, conservando originales y devoluciones en Inventario.
Verificar filtros guardados, ambos tipos de recepción, totales y trazabilidad.
Cada copia del destino exige 19 pruebas, además del flujo real revertido en
la copia de Cerro. Revisar las pantallas con `check_interplant_dispatch_ui.cjs`
y retirar las sesiones privadas. `collect_interplant_delivery.py` comprueba
paquete idéntico, versiones, fuentes, respaldos legibles y aislamiento de QA.
El cierre interno requiere esas evidencias, revisión visual y ausencia de
respuestas nuevas. QA-Cerro conserva sus datos; no se refresca desde producción.

T204–T206 se entregan con `reception-excel --with-receipt-dispatch` en
Desarrollo, Cerro y QA-Cerro. Los tipos de despacho reutilizan el maestro
nativo, conservan las guías existentes y pueden compartirse entre empresas.
En recepciones, la unicidad aplica a folios vigentes y la guía se comprueba
por fundo. La corrección de una recepción a proceso realizada devuelve el
stock intacto mediante movimientos nativos y abre un borrador vinculado.
Verificar el Excel del folio 42 en copia y ensayar devolución y revalidación
sin modificar una recepción realizada del cliente.

T203 se entrega junto con T202 mediante `reception-excel --with-master-access`
en Desarrollo, Cerro y QA-Cerro. El paquete contiene el importador y los
perfiles de aplicación. Verificar en copia la pestaña Maestros Steps del
usuario, los menús elegidos, la consulta y edición de fundos, la revocación
sin reiniciar y el rechazo de cambios en empresas ajenas. La personalización
es optativa, conserva los selectores de lectura y no modifica las asignaciones
existentes de usuarios, grupos y empresas.

T202 amplía `reception-excel` en Desarrollo, Cerro y QA-Cerro. Verificar en
copia el consumo por cajas y kilos proporcionales, la reutilización del saldo
C y la consolidación de pallets E de un mismo productor con distintas
variedades. La importación conserva la OT abierta. La validación aplica la
división C nativa y el cierre registra las contribuciones E por repaletizado
con sus lotes y OT originales. Comprobar que una reimportación, una tarja
reservada o un exceso de capacidad se rechacen sin afectar stock.

T201 usa `packing-dashboard` para ampliar el panel nativo en Desarrollo,
Cerro y QA-Cerro. El paquete contiene solo `step_packing_dashboard`, sin
modificar operaciones, existencias ni documentos. Validar los siete
indicadores, períodos, rango manual, especie y empresa activa; comprobar
repaletizado, consumo real y despacho en copia. Los flujos usan la fecha
de recepción, proceso o salida. El stock muestra las tarjas actualmente
validadas originadas en el período. No duplicar ingresos por repaletizado.
Incluir las tarjas históricas vacías sin empresa solo cuando una recepción,
OT o repaletizado de la empresa activa acredite su origen; no reasignarlas
ni incluir paquetes sin trazabilidad.
Verificar además el panel servido, título blanco, siete tarjetas, filtros,
lista y formulario de detalle. Conservar el comparativo independiente.
Publicar el mismo paquete con respaldo, bloqueo y paridad.

T200 amplía `agriculture-multicompany` en Desarrollo, Cerro y QA-Cerro.
Los calibres del catálogo de Inventario permiten asignar varias empresas,
conservando su origen, identificadores y relaciones. Su grupo se habilita
para las empresas agregadas con los permisos del editor. Migrar únicamente
las asignaciones originales, sin fusionar calibres ni reasignar documentos.
Probar el formulario, el selector de Excel y el guardado de una tarja desde
otra sucursal, además de permisos y conservación de asignaciones utilizadas.
El caso privado de recepción de T194 se exige para su versión 18.0.1.0.4;
T200 mantiene sus pruebas de regresión sin repetir aquel documento real.
Publicar el mismo paquete con respaldo, bloqueo y paridad.

T199 usa `packing-output-lots` para publicar en Desarrollo, Cerro y
QA-Cerro el menú de calibres de Packing. El acceso abre la acción del
catálogo que ya usan las tarjas de proceso. Verificar el menú, el listado
y la selección de un calibre existente en una tarja de prueba. Conservar
los calibres y las relaciones de contratos e historial. Publicar el mismo
paquete con respaldo y bloqueo, sin plan de reparación de lotes.

Para T199, la comparación de Desarrollo conserva la suite amplia y
contrasta el paquete con la versión instalada. Si ambas ejecuciones
reproducen los mismos seis fallos contables, el certificador verifica
que el único cambio funcional sea el enlace del menú y ejecuta la
comprobación del catálogo antes de autorizar la publicación.

T198 amplía `producer-advances` en Desarrollo, Cerro y QA-Cerro. El
asistente omite los productos valorizados que se excluyan en cada
preparación, antes de buscar tarifas y reservar kilos. Conservar las
proformas existentes y evitar que preparaciones con distintas exclusiones
agreguen líneas al mismo borrador. Probar ambos modos de cálculo y el
flujo de factura en copia. Publicar el mismo paquete con respaldo y bloqueo.

T197 amplía `reception-excel` en Desarrollo, Cerro y QA-Cerro. El listado
nativo de Fruta a proceso muestra producto, embalaje, envases, kilos netos
y kilos por envase. Totaliza los envases y kilos visibles. Usar las tarjas
registradas y consultar las operaciones cuando falte el dato. Verificar el
menú y la lectura de recepciones existentes en copias antes de publicar.

T196 amplía `reception-lots` en Desarrollo, Cerro y QA-Cerro. Inventario
puede corregir el producto de tarjas C íntegras, sin reservas, procesos o
documentos asociados, mediante dos movimientos nativos trazables. Mantener
la recepción realizada, sus movimientos originales, los kilos, los envases
y el propietario. El solicitante autorizó habilitar inventario y lotes en
el AR11 existente y corregir solo las dos tarjas identificadas en Cerro.
Ensayar ese mismo plan en una copia fresca antes de aplicarlo con respaldo
y bloqueo. QA-Cerro conserva sus datos de capacitación.

El solicitante autorizó cancelar el anticipo en borrador que pasó a incluir
las tarjas durante la intervención y corregir ambas tarjas en Cerro. Usar
la cancelación nativa y conservar el historial de la proforma. Ensayar y
aplicar el mismo plan privado con el ejecutor versionado
`tools/ops/apply_receipt_product_case.py`, con respaldo y bloqueo compartido.

T195 amplía `producer-advances` en Desarrollo, Cerro y QA-Cerro. El
asistente selecciona kilos procesados o los kilos netos de tarjas C y E de
recepciones validadas. La fecha de corte aplica al cálculo procesado. Usar
precios explícitos para los productos de cada modalidad en la lista nativa.
Conservar los documentos históricos y evitar el doble uso de tarjas y del
origen entre modalidades, incluso cuando la tarja C se dividió. Verificar el
flujo 33/46, ambos informes, los permisos y la compra mensual en copias.
Publicar el mismo paquete con respaldo, bloqueo y paridad.

T194 amplía `agriculture-multicompany` en Desarrollo, Cerro y QA-Cerro. Un
usuario de Inventario con acceso al contacto de origen puede validar fruta de
un fundo asignado a la sucursal receptora, sin activar la otra sucursal. La
excepción de Inventario se limita al productor del mismo grupo de empresas y a
su recepción y tarjas; conserva el contacto, el dueño de la fruta y las reglas
de escritura. Probar en copia el caso reportado y el rechazo en transferencias
ordinarias. Publicar con respaldo, bloqueo y paridad, sin validar documentos
reales ni refrescar QA-Cerro.

T192 solicita un refresco explícito de QA-Cerro desde Cerro El Plomo. Preparar
una copia privada con el script `tools/ops/refresh_cerro_qa.py`, conservar las
versiones vigentes de Tesorería y Multimoneda en QA, y validar formularios,
informes y adjuntos. Antes de publicar, respaldar y archivar la base de
capacitación anterior, su configuración y su filestore. Mantener la
neutralización y el aislamiento de QA-Cerro. Desarrollo conserva el QA general.

T193 amplía `reception-excel` en Desarrollo y Cerro. Verificar la carga de
recepciones desde Fruta a proceso, la reutilización de plantillas y la carga
de una OT desde las secciones Fruta procesada y Fruta embalada. Las tarjas C
provienen de recepciones validadas. El Excel deja la OT abierta y no mueve
existencias. Probar los adjuntos en copia antes de publicar.

T191 autoriza `activities-accounting-list` en Desarrollo, Cerro y QA-Cerro.
La acción nativa de Contabilización Personal Propio conserva sus vistas y
limita los asientos a la empresa activa. Probar el cambio de empresa con
ambas seleccionadas en Desarrollo y verificar menú, listado y formulario en
copias frescas de los destinos. Publicar con respaldo, bloqueo y paridad.

T190 autoriza recuperar el ciclo nativo de Compras en Desarrollo, Cerro y
QA-Cerro, manteniendo proformas mensuales y anticipos como ciclos adicionales.
El formulario primario de anticipos no debe ser predeterminado de purchase.order.
Corregir prioridades y accesos en código, conservar los registros y probar
solicitud, confirmación, recepción y factura en copia, junto a la regresión de
proformas 33/46. Mismo paquete producer-advances, respaldo, bloqueo y paridad;
no validar compras, stock ni facturas reales ni refrescar QA-Cerro.

T189 autoriza `reception-excel` en Desarrollo, Cerro y QA-Cerro. Probar
la primera hoja del Excel externo y el guardado en borrador de una recepción
por folio. El usuario confirma los maestros cuando sus nombres difieren del
archivo. Mantener fecha efectiva y stock bajo el flujo de validación nativo.
Probar el adjunto en copia sin cargar registros del caso en producción.

T187 autoriza `activities-dashboard` en Desarrollo, Cerro y QA-Cerro.
Validar el panel nativo, los cuatro períodos y los indicadores de costo
con datos de la empresa activa. Publicar el mismo paquete con respaldo y
bloqueo, conservando la versión instalada de Actividades por empresa.

T188 amplía `reception-lots` en Desarrollo, Cerro y QA-Cerro. La pestaña
Fruta incorpora las condiciones de recepción y la clasificación. Validar los
dos menús de recepción y el guardado en copias frescas. Las selecciones
históricas quedan sin valor predeterminado. Publicar el mismo paquete con
respaldo y bloqueo, sin ejecutar el plan de reparación de lotes de T165.

T186 amplía `producer-advances` en Desarrollo, Cerro y QA-Cerro. Las dos
acciones de tarifas de Actividades abren su formulario agrícola y la acción
de Productores abre su formulario de anticipos. Verificar guardado de labor,
producto y unidad con ambas tarifas de Actividades y conservar el flujo de
precios de fruta. Mismo paquete en copias frescas, respaldo y bloqueo.

T185 autoriza `packing-company` en Desarrollo, Cerro y QA-Cerro. Al guardar
una tarja nueva se conserva la compañía de origen aunque esté sin existencias.
En Cerro, anular solo los tres borradores auditados sin stock, movimientos ni
referencias externas y enlazarlos con sus tarjas vigentes. Preservar sus
detalles y excluirlos de los listados de tarjas. Repetir el plan privado
validado en copia con el mismo paquete, respaldo y bloqueo.

T184 amplía `activities-company` en Desarrollo para el caso de EcoPlantas.
El selector de trabajadores de una cuadrilla contratista usa la empresa y el
contratista del registro, conserva las reglas de acceso y valida las líneas al
guardar. Verificar el formulario y el guardado en copia con la cuadrilla
reportada y trabajadores locales. Usar el paquete probado con respaldo y bloqueo.

T183 amplía `activities-company` en Desarrollo, Cerro y QA-Cerro. En el
registro de tareas, verificar que Contabilizar informe los maestros pendientes
antes de crear el asiento. Probar en copia una tarja inválida y la OT00068 de
EcoPlantas con sus maestros completos hasta generar un asiento cuadrado en
borrador. Publicar el mismo paquete con respaldo y bloqueo compartido.

T182 amplía `activities-company` en Desarrollo (incluida la empresa EcoPlantas),
Cerro y QA-Cerro. El detalle de la tarja sin lista de precios permite seleccionar
centros activos del plan de costos de la empresa. Con lista se mantiene su
selección de centros. Verificar la búsqueda nativa, el registro de labores
y la conservación de las reglas de T179 en copias frescas. Mismo paquete,
respaldo, bloqueo y paridad sin refrescar QA-Cerro.

T180 autoriza `payroll-steps-layout` solo en Desarrollo y para la empresa
seleccionada en el plan privado del caso. Conservar la acción nativa de
Nómina y los importes almacenados de Simple Digital. Verificar el formulario,
el menú Imprimir, el formato alternativo y el PDF real en una copia fresca.
Revisar visualmente el PDF y publicar el mismo paquete con respaldo y bloqueo.

T181 autoriza `payroll-simpledigital-base` en Desarrollo para la empresa
indicada en el plan privado. Usar la categoría imponible de la estructura
nativa cuando la regla GROSS conserva la fórmula anterior BASIC + ALW.
Verificar imponible, cotizaciones y líquido al calcular copias en borrador
del lote reportado. Preservar los originales y sus asientos al instalar.
La autorización posterior permite corregir los tres recibos de demostración
del lote indicado. Repetir el mismo flujo nativo en copia y conservar IDs,
referencias y el respaldo de los borradores previos. Los asientos regenerados
deben quedar cuadrados y en borrador. Sin pagos ni notificaciones.

T179 (adjunto 3544 y confirmación del usuario) autoriza `activities-company`
en Desarrollo, Cerro y QA-Cerro. Cuadrillas, registro de tareas y costeo
usan la empresa actual para personal propio y contratistas, incluso al tener
varias empresas habilitadas. Aplicar las reglas sobre los modelos existentes
y sus detalles. Conservar sus datos, permisos de grupo, menús y referencias.
Probar los seis menús, el acceso directo y los detalles en copias frescas.
Publicar el mismo paquete con respaldo, bloqueo y paridad. Mantener el
aislamiento y los ejercicios de QA-Cerro.

T175 (mensaje 10205, adjuntos 3536/3537) autoriza `producer-advances` en
Desarrollo, Cerro y QA-Cerro. Listas de anticipos sobre product.pricelist e
items nativos, compañías autorizadas, mercado y embalaje relacionados con los
maestros existentes. Proformas sobre purchase.order y factura nativa tras
validación, con fechas separadas de pago neto e IVA. El período usa la fecha
local programada de recepción, igual al informe de recepciones del productor;
el corte de proceso permite incluir OT posteriores. Distribuir la exportación
por los kilos consumidos de cada recepción y reservar cada parte una sola vez,
conservando tarjas, OT y guías. Impedir otra compra mensual sobre esos kilos.
La retención se toma de la política de especie y su impuesto seleccionado.
No cargar los precios ilustrativos del anexo en producción, modificar impuestos,
emitir DTE ni contabilizar documentos reales al instalar. La adaptación del
alias de labor obligatorio de tarifas conserva la exigencia para las tarifas
ordinarias y permite categorías de fruta sin inventar una labor. Probar también
la regresión de proformas mensuales, formularios, menús, cuotas nativas y PDF.
Mismo paquete en copias frescas, revisión visual, respaldo, bloqueo y paridad.

T175 revisión 1 (mensaje 10210): seleccionar la fecha local más antigua de
recepción prevista y efectiva; usar esa misma fecha para la vigencia de precios.
El corte utiliza la fecha nativa de la OT que se muestra como Date Packing,
independiente de su registro en el ERP. En recepciones históricas sin fundo,
admitir el productor nativo de la recepción si coincide con la tarja de origen.
Si una tarja histórica no indica embalaje, usar únicamente el único embalaje
nativo disponible de su producto exacto y alcance de compañía, si existe.
Preservar fundos, tarjas, órdenes, precios guardados y documentos existentes.
Verificar el caso real en copia fresca y promover el mismo paquete únicamente
en Desarrollo, Cerro y QA-Cerro.

T171 revisión 1 (mensaje 10199, adjunto 3535) autoriza `packing-proforma-policy`
en Desarrollo, Cerro y QA-Cerro. Actualizar explícitamente los impuestos de
proformas en borrador tras cambiar la política de su especie; el asistente
mensual también actualiza los borradores que reutiliza. Impedir aprobar un
borrador fiscalmente desactualizado. Conservar netos, cantidades, precios,
tarjas, OT y referencias anteriores si cambia la numeración interna 33/46.
Las proformas aprobadas o facturadas conservan su configuración aprobada.
El plan privado identifica el único borrador reportado y sus impuestos ya
configurados por el cliente; comprobarlo en copia fresca antes de actualizarlo
en Cerro. No aprobarlo, facturarlo ni modificar maestros o tasas al publicar.
Mismo paquete, respaldo, bloqueo, PDF revisado y paridad Cerro/QA-Cerro.

T174 (mensaje 10192, adjunto 3531) autoriza `previred-movement-dates` en
Desarrollo y SyS. Contratación a plazo indefinido (1) y cambio a indefinido (8)
admiten fecha Hasta vacía. Corregir únicamente el requisito falso de cierre
del validador instalado; conservar Desde obligatorio, los controles de otros
movimientos y todas las fechas e importes almacenados y emitidos. Probar
anexas mixtas y la descarga nativa, formularios y casos reales en copia fresca.
Mismo paquete, respaldo, bloqueo y ninguna declaración o cambio de nómina real.

T173 (mensaje 10187, adjunto 3530) amplía `previred-simpledigital` en Desarrollo
y SyS. Clasificar explícitamente la regla salarial nativa que paga la asignación
familiar retroactiva y llevar su total guardado al campo 23, únicamente en la
línea principal y para empleadores con CCAF. No inferir por nombre o por un
código dinámico ni sumar al campo 22. La clasificación de reglas existentes se
identifica en un plan privado certificado en copia; conserva IDs, fórmulas,
auditoría, recibos e importes. No recalcular nómina ni enviar declaraciones.
Mismo paquete, copias frescas, respaldo, bloqueo y prueba del caso reportado.

El paquete `previred-revision` certifica T173 y T174 juntos, únicamente en
Desarrollo y SyS. Incluye las dos extensiones y prueba en el mismo registro
sus quince casos, los archivos descargados y la clasificación privada de la
regla existente. T172 conserva además su entrega independiente en Demo-SYS.

T172 (mensaje 10183, adjunto 3529) autoriza `previred-simpledigital` en
Desarrollo, SyS y Demo-SYS. Corregir únicamente los campos CCAF 84/90
omitidos por la puerta de cero días del proveedor, después de recuperar la
asistencia nativa del recibo. Usar la renta Fonasa ya emitida y el indicador
del período; no modificar contratos, tasas, recibos ni asientos. Mantener
las cotizaciones existentes y no repetir importes en anexas. Exigir copias
frescas, prueba del caso privado de SyS, mismo paquete, respaldo, bloqueo,
verificación de menú/formulario/flujo y alcance instalado de SyS para Demo-SYS.

T171 (comentarios 10173/10174 y adjunto 3528) autoriza `packing-fruit-proforma`
en Desarrollo, Cerro y QA-Cerro. La compra mensual prepara proformas nativas
de Compras, separadas de Contabilidad y sin movimientos de stock; solo tras
aprobación se prepara la factura de proveedor en borrador. La especie permite
seleccionar el impuesto de retención existente: no inferir factores por nombre
ni modificar impuestos, contratos, cuentas o configuración fiscal al instalar.
El traslado de borradores mensuales anteriores nunca es automático: requiere
revisión explícita, conserva el original cancelado y rechaza diferencias de
importes o documentos ya contabilizados. El plan privado de Cerro identifica
el borrador real y los importes, tarjas y OT que deben conservarse en la copia.
Validar el ciclo 33/46, formularios, menús, PDF y anexo de mil filas, reintentos,
permisos y preservación de maestros y stock. Publicar el mismo paquete con
respaldo, bloqueo y paridad; no emitir DTE, consumir folios ni enviar al SII.

Entrega T171 verificada con `step_packing_fruit_proforma` 18.0.1.0.1 y el mismo
paquete en los tres destinos: 23 pruebas por copia, ciclo 33/46, caso original,
PDF y anexo de mil tarjas. Se conservaron maestros, stock y el borrador real.
Con esta ampliación instalada, la compra mensual se verifica mediante
`packing-fruit-proforma`; el antiguo plan T170 sin facturación previa ya no
representa el flujo de proformas. El usuario selecciona Cambio sujeto IVA y
Retención en Packing / Configuraciones / Fruta / Especie para la empresa activa,
y confirma explícitamente cualquier traslado de borradores anteriores.

T170 autoriza `packing-holding-contract` en Desarrollo, Cerro y QA-Cerro.
La compra mensual utiliza las cuentas nativas del producto/categoría en la
sucursal, con prioridad de la cuenta contractual específica y posición fiscal;
los impuestos y los diarios compatibles respetan la jerarquía nativa de empresas.
No revalorizar stock ni modificar contratos o cuentas al publicar. Para Cerro,
`--monthly-fruit-plan` identifica privadamente el caso real sin facturación
previa, con OT, período, cantidades, moneda, cuentas, impuestos y totales esperados.
La copia fresca debe completar la preparación del borrador y su reintento con
los mismos maestros, preservando stock e históricos. No sustituir ese caso por
un contrato/cuenta ficticios. La promoción exige el mismo plan certificado,
paquete, respaldo y bloqueo; conservar paridad e aislamiento de QA-Cerro.
No contabilizar facturas ni modificar maestros reales como parte de la prueba.

T166 autoriza `packing-output-lots` en Desarrollo, Cerro y QA-Cerro.
Agregar LOTE a la OT, con el número de OT por defecto y valor editable antes
del cierre. Propagar el nombre a stock.lot por producto y empresa en las
tarjas resultantes E/N. El plan privado del adjunto 3517 autoriza reemplazar
los lotes de las siete OT indicadas de Cool & Go en Cerro. Probar el plan en
copia fresca, conservar estados, cantidades, materiales, movimientos, permisos
y registros previos. Publicar el mismo paquete con respaldo, bloqueo y paridad.

T165 autoriza `reception-lots` en Desarrollo, Cerro y QA-Cerro. El lote de la
hoja Fruta crea o reutiliza stock.lot por producto y empresa y se conserva en
las tarjas C, sus existencias y el detalle consultado desde la OT.
El plan privado del adjunto 3516 autoriza reparar seis recepciones reales de
Cool & Go únicamente en Cerro, incluidos sus vínculos de división de tarjas.
Probar ese mismo plan y herramienta en copia fresca. Comparar cantidades,
reservas, propietarios, ubicaciones, estados, registros y contabilidad antes
y después. Publicar con respaldo y bloqueo, preservando datos de capacitación.

T162 y T163 autorizan `packing-tag-folio` en Desarrollo, Cerro y QA-Cerro.
Conservar los registros históricos y omitir del informe únicamente duplicados
de borrador desvinculados, sin stock, movimientos ni uso documental.
Revertir el cierre de la OT mediante movimientos nativos con referencia a los
originales. Solo Inventario, con stock íntegro y sin asientos, movimientos
posteriores, reservas, embarques, inspecciones ni documentos de costeo.
Validar reapertura y segundo cierre en copia. No revertir una OT real al publicar.

T161 autoriza `packing-material-consumption` en Desarrollo, Cerro y QA-Cerro.
Preparar materiales solo para tarjas E de exportación, sin alterar el producto
ni los kilos históricos. Copias frescas, mismo paquete, respaldo y bloqueo.

Las respuestas 10078 de T158, 10086 de T159 y 10076 de T160 autorizan
`packing-document-corrections`
para Desarrollo, Cerro y QA-Cerro. Actualizar únicamente los documentos de
Packing, con copias frescas, mismo paquete, respaldo y bloqueo compartido.

La respuesta 10082 de T157 incorpora ambos campos al formulario de Packing.
Validar su menú efectivo junto con el alcance de compañías.

T157–T160 autorizan `packing-producer-documents` en Desarrollo, Cerro y QA-Cerro.
Aplicar alcance explícito a listas de materiales nativas y agregar PDF y Excel
de OP, recepciones y proceso por productor. El correo se encola al confirmar
desde el asistente; las pruebas no envían correo real. Mismo paquete, copias
frescas, respaldo, bloqueo y paridad.

T156 y su respuesta 10102 autorizan `packing-process-report` en Desarrollo, Cerro y QA-Cerro.
Conservar la acción PDF de la OT y agregar Excel con resumen y anexo de tarjas.
Probar el mismo paquete en copias frescas, revisar ambos formatos y publicar
con respaldo y bloqueo compartido. Mantener la paridad de Cerro y QA-Cerro.

T152 autoriza `reception-variety` en Cerro, Desarrollo y QA-Cerro. La instrucción
expresa del usuario del 02-11-2026 cambia únicamente el orden de publicación:
primero Cerro producción y luego homologar Desarrollo y QA-Cerro. Antes de Cerro
se mantiene certificación en copia privada de Desarrollo y compatibilidad en
copia fresca de Cerro. Mismo paquete, respaldo y bloqueo compartido; migrar
Variedad del encabezado a cada línea conservando encabezados, tarjas e históricos.
Esta excepción no modifica el alcance de otros tickets ni autoriza SAG en producción.


T147–T151 autorizan `agriculture-holding` en Desarrollo, Cerro y QA-Cerro:
OP y OT en la sucursal elegida desde la matriz; panel de Productores con
selección de compañías autorizadas del holding; guías e instructivos de una
sucursal vinculados a sus embarques o los de su matriz; mercado, recibidor
genérico y contactos Notify/Consignatario; sobrepeso total firmado en kilos y
porcentajes de cuadratura. Reutilizar compañías, mercados, contactos y
documentos existentes. No asignar permisos, trasladar stock, validar documentos
reales ni cambiar pesos estándar al publicar. Copias frescas, mismo paquete,
respaldo, bloqueo, conservación de históricos y paridad Cerro/QA-Cerro.

Este procedimiento aplica a todos los agentes que trabajen en este repositorio.
Las instrucciones específicas de un producto se conservan, pero no reemplazan
la identificación y comprobación del ambiente real.

## Identificar antes de intervenir

Definición vigente del cliente, 06-10-2026:

- **Desarrollo es el único QA** y destino de revisión funcional.
- **Demo-SYS replica exclusivamente el alcance actual de SyS**, incluida Nómina
  Simple Digital y soporte de Luis. No es una copia de Desarrollo ni de Steps;
  no instalar allí aplicaciones para igualar todos los ambientes.
- Producción: **SyS (Luis), Steps / karo_consultorias y Cerro El Plomo**.
- Demo, Admin Studio y Everfruit son instalaciones legadas, fuera de QA y
  promoción. Conservar datos y respaldos; no eliminarlas ni distribuir mejoras
  allí. Su retiro de infraestructura requiere inventario y conservación previa.

Primero instalar y probar en Desarrollo. Las copias privadas de una producción
pueden validar compatibilidad, pero no son otros QA públicos. Promover el mismo
paquete revisado. Nómina oficial: Simple Digital; no instalar el motor anterior
ni recalcular liquidaciones pagadas al cambiar de motor. El retiro de un motor
requiere migración comprobada de estructuras/reglas e históricos antes de
desinstalar dependencias que puedan borrar registros.

La fuente de puertos, bases, servicios y dominios es
[`tools/ops/environments.json`](../tools/ops/environments.json). Por ejemplo,
`http://35.222.25.110:8075/odoo` es Desarrollo / `LAB_TAREAS`, y `8070` es
SyS. `8069` es Steps; no es SyS. Admin es una referencia Studio multi-base,
no una base para copiar ciegamente a los demás ambientes.

1. Leer descripción, adjuntos y comentarios recientes del ticket. Si el cliente
   respondió una decisión, incorporarla aunque haya una nota de análisis anterior.
2. Resolver URL, puerto y nombre del ambiente con el registro; verificar por SSH
   la configuración, base, servicio y rutas efectivas de addons. Una API sin
   acceso no demuestra que el servidor sea inaccesible: SSH sigue disponible.
   Si HTTPS responde pero la conexión directa a SSH agota su tiempo, usar el
   acceso de Google Cloud con `--tunnel-through-iap`. Comprobar la huella del
   servidor contra `~/.ssh/google_compute_known_hosts` y fijarla en el cliente;
   conservar las claves y los permisos existentes.
3. Inventariar versión instalada, versión de manifiesto y hash del código que
   realmente carga cada servicio. `audit_runtime.py` no imprime contraseñas.
4. Consultar el manifiesto de la última entrega instalada, no elegir por la fecha
   de una rama ni por el checkout abierto. Gestión y sus puentes se consolidan
   en `origin/codex/ambientes-canonicos-reparacion`; el stack agrícola previo
   está integrado en esa base. Steps Móvil y Web Tracker conservan sus bases
   propias documentadas. Crear worktree propio y preservar cambios ajenos.

## Excepción específica T115, 24-10-2026

El usuario autorizó crear **QA-CERROELPLOMO** desde la producción de Cerro para
pruebas de implementación y capacitación del cliente. Es una copia aislada,
neutralizada y con fuentes/filestore propios. Desarrollo conserva el QA general
y la revisión previa del circuito de ingeniería. La copia del cliente no cambia
los destinos de publicación genéricos ni autoriza producción, accesos adicionales
entre empresas, envíos reales o una actualización automática de sus datos.
Un refresco futuro requiere conservar primero los ejercicios de capacitación;
no sobrescribir la copia por una ejecución recurrente.

El registro `qa-cerro` documenta esta excepción con `deploy_enabled=false`;
`tools/ops/provision_cerro_qa.py` implementa su creación explícita. Su servicio
no tiene tareas programadas ni salida a Internet, con excepción del acceso a
su propio HTTP local para informes. Los demás ambientes legados y SAG T92/T93
conservan sus restricciones.

## Actualizaciones explícitas T117/T118/T119/T120 de QA-CERROELPLOMO

T118, T119 y T120 solicitan aplicar sus cambios de recepciones de Packing a Desarrollo,
Cerro El Plomo y QA-CERROELPLOMO. La respuesta humana 9692 de T117 solicita
además actualizar la copia QA con las taras ya entregadas en Desarrollo y Cerro.
Los tipos de paquete `reception-revision` y `packing-tare` permiten únicamente
esos destinos dentro de estas autorizaciones explícitas. El registro de la copia conserva `deploy_enabled=false`
y no se habilitan promociones genéricas ni refrescos de datos. Se exige copia
fresca de cada destino, paquete idéntico, respaldo y bloqueo antes de publicar.
La capacitación existente, la neutralización, el correo y la red aislada se
conservan. Para probar la copia del cliente, un contexto temporal autoriza a su
rol únicamente la base clonada por socket local; retira la regla al terminar,
sin modificar claves ni dar acceso a producción.

## Contrato funcional

T141 autoriza `reception-report` en Desarrollo, Cerro y QA-Cerro: adaptar el
recibo de entrega nativo para recepciones entrantes de fruta según el adjunto.
Conservar acción, logo, direcciones y documentos de stock ajenos a Packing.
Guía, tipo/clase, lote, operaciones, tarjas con pesos y totales y transporte
proceden de los registros existentes. El recibo conserva formato numérico y
fechas de español de Chile sin cambiar el idioma del usuario. No validar recepciones reales ni cambiar
pesos o existencias. Mismo paquete en copias frescas, PDF nativo corto y largo,
revisión visual, respaldo, bloqueo, paridad e aislamiento de QA-Cerro.


T139/T140 autorizan `agriculture-multicompany` en Desarrollo, Cerro y QA-Cerro:
selección explícita de empresas y sucursales para Fundos de productores,
categoría, clase, calidad y color de fruta. Reutilizar los maestros y conservar
IDs, datos, empresa de origen y relaciones. No compartir documentos contables
ni inventario, ni asignar automáticamente otras empresas. Incorporar Fundos
a Packing / Maestros. La lectura de los operadores no debe requerir acceso
a fichas de compañías ajenas. Copias frescas, mismo paquete, respaldo, bloqueo y
paridad del módulo afectado; no refrescar capacitación ni retirar aislamiento.


### Paridad de las entregas de Cerro y QA-Cerro — 30-10-2026

El usuario indicó mantener QA-Cerro incluido en los cambios aplicables que se
entreguen a Cerro producción, para evitar versiones dispares y promociones
erróneas. Para cada módulo afectado, comprobar versión y código efectivo de
ambos antes de registrar la entrega. Usar el mismo paquete certificado en
Desarrollo, con prueba fresca de cada destino, respaldo y bloqueo. La copia
del cliente conserva capacitación, aislamiento y datos propios; no se refresca.
No promover código, configuraciones de ejercicio o datos desde QA-Cerro hacia
producción por coincidencia de versiones. Las restricciones de prototipos SAG
y de la migración Community se conservan; esta regla no publica prototipos.

La ampliación actual de T138 incluye expresamente QA-Cerro con `payroll-days`,
mismo paquete y versión 18.0.1.2.0 que ya se verificó en Cerro. Se conserva
deploy_enabled=false para promociones genéricas; los gestores incorporan cada
tipo de paquete conforme a su alcance, sin habilitar instalaciones arbitrarias.
Comprobar los módulos de la entrega con
`python tools/ops/verify_cerro_release_pair.py --module nombre_del_modulo` en
el servidor; compara estado instalado, versión y hash del código efectivo.
No anunciar paridad de todos los addons por haber comprobado solo un módulo.

T138 autoriza `payroll-days` en Desarrollo, SyS, Demo-SYS, Cerro y QA-Cerro:
inasistencias injustificadas de contratos mensuales que cubren el mes completo,
base de 30 días menos faltas. Conservar licencias, contratos parciales, atrasos
y liquidaciones almacenadas. Probar los casos reportados por cálculo nativo en
copia de SyS; no recalcular recibos reales ni históricos al publicar. Demo-SYS
exige el alcance instalado de SyS, sin addons adicionales. Mismo paquete en
copias frescas de cada destino, respaldo, bloqueo y overlays privados.

T137 amplía `packing-stock` en Desarrollo, Cerro y QA-Cerro para admitir las
tarjas E/N ya validadas de la misma OT que aún no tienen existencias ni
movimientos. La validación de la tarja no genera inventario. Conservar las
validaciones de origen, empresa, productor, variedad, balance, reservas y
materiales; impedir reutilizar tarjas con stock o historial de movimiento.
Prueba en copias frescas, mismo paquete, respaldo y bloqueo. No validar ni cerrar
la OT real del cliente durante el despliegue ni cambiar la definición de sus
productos sin resolver el dato pendiente. QA mantiene ejercicios y aislamiento.

T132/T133/T134 amplían `reception-revision` en Desarrollo, Cerro y QA-Cerro:
envases físicos independientes del peso, detalle de tarjas, selector de Packing,
informes que consultan stock/recepciones nativos y encabezado de proceso.
Convertir los cuatro campos de los prototipos de QA en el sitio, con IDs y datos
conservados y vistas originales archivadas. No refrescar capacitación ni crear
maestros paralelos. La divergencia de fecha nativa/prototipo de una OT requiere
la decisión humana solicitada antes de cambiar el valor nativo. Se pueden
adoptar ambos campos conservando los dos valores mientras se espera. Copias frescas, mismo
paquete, respaldo y bloqueo compartido; no simular una entrega con Studio.


T128 y T135 autorizan `payroll-review` exclusivamente en Desarrollo y SyS:
mensajes con trabajadores y contratos pendientes, y validación de entradas del
período local del lote. No confirmar parámetros, corregir asistencias ni calcular
nómina real durante la publicación. Probar el asistente en copias frescas,
conservar las liquidaciones históricas y publicar el mismo paquete con respaldo
y bloqueo compartido. SyS continúa con Simple Digital.


T131 amplía `company-form` en Desarrollo, Cerro y QA-Cerro para corregir la
validación del contacto generado al crear sucursales nativas. La respuesta
humana 9790 y el adjunto 3432 permiten reproducir la validación del cliente web.
No modificar la obligatoriedad ORM del contacto ni crear sucursales reales
durante la verificación. Exigir copias frescas, mismo paquete, respaldo, bloqueo
y preservación de la capacitación y aislamiento de QA-Cerro.

T130 autoriza `company-form` en Desarrollo, Cerro y QA-Cerro para recuperar
el formulario completo de Ajustes / Empresas. Se conservan los formularios
específicos de Folios y Bodega Packing, los datos y los permisos. Copia fresca
de cada destino, paquete idéntico, respaldo y bloqueo; no refrescar QA-Cerro.

El 28-10-2026 el usuario autorizó `manual-contact` en Cerro y QA-Cerro para
crear proveedores sin el aviso de créditos del autocompletado IAP. Se revisa
primero en Desarrollo y se exige copia fresca de cada destino, paquete idéntico,
respaldo y bloqueo. Se conserva la búsqueda local, permisos, contactos y datos
de capacitación; no se compran créditos ni se refresca QA-Cerro.

T127 autoriza `product-bpa` en Desarrollo, Cerro y QA-CERROELPLOMO. El
28-10-2026 el usuario confirmó implementar como producto Community los campos
y el maestro BPA heredados de Studio. El núcleo depende solo de Product y Mail;
el puente reutiliza los maestros agrícolas actuales. Migrar en el sitio, con
IDs, relaciones, textos, fechas e historial conservados. QA-Cerro mantiene sus
ejercicios y aislamiento; no se refrescan datos ni se retira Enterprise.
Exigir copias frescas, paquete idéntico, respaldo y bloqueo compartido.

El 27-10-2026 el usuario autorizó reemplazar las cinco acciones de informes de
Tesorería por alternativas Community y desplegar el paquete en QA-Cerro para
probar, sin modificar producción. Esta autorización es específica de
`step_treasury_community_reports` y la extracción contable que necesita.
`tools/community/manage_community_reports.py` solo publica en Desarrollo y
QA-Cerro, exige pruebas del mismo paquete en Community, copia fresca de Cerro
y copia fresca del destino, ausencia de cambios concurrentes, respaldo y bloqueo.
No refresca QA-Cerro, no retira Enterprise, no asigna perfiles ni altera
vencimientos. La revisión inicial continúa en Desarrollo. El registro conserva
`deploy_enabled=false` para promociones genéricas de QA-Cerro.

T123 usa `invoice-payments` en Desarrollo, Cerro y QA-CERROELPLOMO, según
confirmación explícita del usuario en este chat el 26-10-2026. El adjunto pide
seleccionar facturas pendientes y distribuir el pago/cobro total o parcial,
con una contrapartida contable por factura y conciliación nativa. QA-Cerro
conserva sus ejercicios, red y correo neutralizados; no se refresca su base.
La instalación no cambia pagos ni facturas históricos. Las pruebas contables
se ejecutan en copia, publicando el mismo paquete con respaldo y bloqueo.

T114 y T122 autorizan `packing-controls` en Desarrollo, Cerro y QA-CERROELPLOMO:
perfiles por aplicación y analítica de consumos de Packing. Los perfiles no se
asignan automáticamente ni alteran membresías existentes; la contabilidad
conserva sus grupos nativos. El plan nativo OT Packing y las reglas por empresa
se configuran sin generar asientos o movimientos. Las cuentas de OT se crean
al preparar el comprobante. Las correcciones de cargos de asientos anteriores
se presentan como reclasificaciones en borrador, conservando los publicados.
Se exige copia fresca del destino, paquete idéntico, respaldo y bloqueo; QA
conserva sus ejercicios y aislamiento. El stock en kg y cajas separadas de T121
fue confirmado en la respuesta humana 9720, que informa el ciclo probado.

T121 autoriza además el paquete `packing-stock` en Desarrollo, Cerro y
QA-CERROELPLOMO: configurar una bodega nativa Packing, el origen de materiales y
el traslado de tarjas C al proceso. Se reutiliza la bodega existente cuando es
única y compatible. La configuración inicial solo crea registros logísticos
nativos; no inventa existencias ni mueve fruta o materiales de los ambientes
activos. Las tarjas se trasladan cuando el operador valida o cierra la OT.
La prueba en copias permite altas de configuración de la empresa autorizada,
manteniendo huellas de todos los registros previos y de todas las cantidades,
movimientos, reservas, documentos y registros contables. QA conserva su
aislamiento, sin refresco de datos ni autorización genérica de publicación.

Decisión del usuario, 06-10-2026: no crear ni ampliar desarrollos Studio.
Todo nuevo desarrollo se implementa en código versionado. El inventario de
retiro comprende modelos, campos, vistas, reportes, automatizaciones y permisos;
una portada propia no convierte el modelo manual que todavía consulta.
Para la migración de Fletes, la decisión vigente retira los nombres técnicos
`x_`: usar modelos `step.freight.*` y campos descriptivos propios, renombrando
tablas y referencias mediante migración. Conservar los IDs cuando sea posible,
sin crear maestros paralelos. Esta convención se aplica a nuevos desarrollos.
Los campos dinámicos nativos de
planes analíticos y reportes de nómina no se eliminan por ser `manual`.

- Relacionar temporada, especie, variedad, cuenta, productor, fundo y centro
  con los maestros existentes del ERP cuando el documento pide seleccionarlos.
  No reemplazar una tabla por texto ni crear un segundo maestro para simplificar.
- Un texto histórico o importado puede conservarse como snapshot de solo lectura,
  junto con su relación explícita. No resolver coincidencias ambiguas por nombre.
- Inventariar modelos y menús Studio antes de convertirlos; migrar de forma
  versionada. No crear campos ni parchear vistas manualmente por XML-RPC para
  aparentar una entrega de código. No desactivar Studio fuera del alcance.
- Comparar los campos y las vistas efectivas, no solo el XML del repositorio.
  Probar las acciones de menú y el formulario con el perfil de usuario previsto.
- Los maestros compartidos no autorizan a compartir documentos contables:
  mantener reglas por empresa y comprobar las relaciones en el servidor.

## T378 — Selección del año del tipo de cambio

La publicación de UF puede abrir el año siguiente en diciembre. El proveedor
chileno selecciona explícitamente el año de la fecha solicitada en la tabla
oficial y comprueba que la respuesta corresponde a ese año. La búsqueda de la
última observación disponible también puede cruzar el cambio de año, dentro
del plazo de seis días. Los importes y fechas existentes se conservan.
Certificar `bcch-rates` en Desarrollo y en copia de Cerro, publicar el mismo
paquete con respaldo y bloqueo común. Renovar la publicación pública local con
el mismo lector certificado para que las copias aisladas puedan actualizarse.

## T259 Tipos de cambio del Banco Central

El paquete `bcch-rates` recupera las observaciones fechadas de Dólar
observado, Euro, UF y UTM desde las tablas oficiales. Conserva la selección del
servicio chileno, los formularios de Monedas y la actualización nativa, junto
con las tasas extranjeras que ya existen para una fecha. Las fechas sin
publicación conservan la fecha efectiva de la observación usada. El botón
de actualización de una sucursal usa la compañía legal con los permisos nativos.

Validar el paquete en copias frescas de Desarrollo, Cerro y QA-Cerro, con
respaldo, bloqueo, versión y flujo de actualización. El cron nativo diario
se configura a las 16:00 UTC cuando todas las compañías automatizadas usan el
proveedor chileno. QA-Cerro mantiene los crons inactivos y su salida bloqueada.
Para ese ambiente la publicación diaria local se obtiene con
`tools/ops/cache_bcch_rates.py` y se guarda en
`/srv/odoo-data/bcch-public/rates.json`. El temporizador del servidor
`steps-bcch-cache.timer` renueva solo ese archivo público. Los operadores de QA usan el botón
nativo de actualización y el mismo conjunto de observaciones, sin conectar QA
al exterior. La copia local vencida se rechaza.

## Pruebas, promoción y evidencia

Una comprobación de sintaxis o HTTP 200 es insuficiente para publicar una
migración o cerrar un ticket. El paquete exacto debe pasar en una copia aislada
del ambiente objetivo; no reutilizar una copia con migraciones fallidas como
si representara el estado inicial.

`build_management_release.py` genera el paquete desde Git y registra commit,
versiones y SHA-256 por archivo. `manage_management.py qa` restaura una copia,
desactiva correo y tareas programadas, ejecuta pruebas del flujo y verifica
formularios y preservación de importes/filas. `deploy` exige la prueba del
mismo paquete y rechaza cambios concurrentes o una versión anterior.

Antes de modificar un servicio, adquirir la exclusión compartida
`/run/lock/steps-environments.lock` y comprobar que no haya otro upgrade activo.
Guardar dump y configuración recuperables. Usar una superposición privada de
addons; no reemplazar una raíz compartida con producción. No copiar bases de
clientes entre ambientes. Actualizar solo los módulos instalados afectados y
las dependencias nuevas justificadas.

Para Demo-SYS, comprobar primero los módulos realmente instalados en SyS con
``tools/ops/demo_sys_scope.py``. Su referencia es ``policy.mirrors`` del registro.
Un paquete para Demo-SYS no puede incluir addons ajenos a esa referencia, aunque
no vaya a instalarlos. El publicador de Nómina hace esa comprobación antes de
copiar addons o intervenir el servicio. Preparar su paquete con
``build_management_release.py --kind payroll --environment demo-sys``; no usar
el paquete agrícola combinado. No restringir la definición a dos aplicaciones:
Contabilidad, Colaciones y las otras aplicaciones que ya estén en SyS también
pertenecen a su alcance, respetando los permisos de cada usuario.

La auditoría del 06-10-2026 encontró 330 módulos instalados en SyS y 356 en
Demo-SYS: 26 adicionales, entre ellos Packing, Productores, Exportaciones,
Maquinaria, Gestión y Calidad. Es una diferencia previa que debe retirarse
con inventario de registros/dependencias y ensayo en copia, preservando datos.
Ocultar menús no equivale a desinstalar esos módulos ni a completar la réplica.
Esta corrección de alcance y publicadores no los desinstala ni cambia las
aplicaciones de SyS.

Verificar después: origen del código, versión instalada, servicio, URL HTTPS,
menús, vistas efectivas y un flujo representativo. Registrar qué se probó y
qué requiere hardware o aceptación del cliente. No decir «resuelto» por haber
hecho un commit o instalado el módulo. Conservar los respaldos ante un fallo;
no restaurar una base descartando datos nuevos sin evaluar la recuperación.

Los accesos por puerto redirigen a destinos fijos HTTPS mediante nginx, usando
[`return 308`](https://nginx.org/en/docs/http/ngx_http_rewrite_module.html#return)
y [`listen`](https://nginx.org/en/docs/http/ngx_http_core_module.html#listen) sobre
la dirección privada de la VM. Ruta y query se conservan. Las API deben usar
directamente el dominio canónico porque algunos clientes XML-RPC no siguen
redirecciones. No cambiar claves para resolver esta diferencia de URL.

La etapa y el comentario de un ticket deben describir el ambiente donde se
aplicó y verificó la solución. No cerrar si el ambiente solicitado sigue sin
actualizar. Los comentarios al cliente usan lenguaje de negocio; la evidencia
técnica detallada queda en el acta interna. No enviar mensajes ni notificaciones
externas sin la autorización correspondiente.

Terminar con commits, push y `python tools/git/verify_handoff.py --require-pushed`.


## Ampliación de capacidad autorizada — 28-10-2026

El usuario autorizó explícitamente ampliar odoo-data-balanced-20260923 de 100
a 150 GiB, con respaldo verificado y bloqueo compartido. Se completó en odoo-new
(stepsconsulting/us-central1-c): dumps SyS/CERRO_EL_PLOMO totalmente decodificados,
snapshot odoo-data-pre150-20261028-205103 READY y ext4 ampliado en línea.
Sin DML de negocio, reinicio, cambio de credenciales o particionado.
Prueba privada: /opt/steps-validation/community-payroll-disk-resize-20261028/
proof.json y resize.py, verificables con tools/community/summarize_payroll_api.py.
No repetir la operación ni interpretar esta autorización de infraestructura como
permiso para desplegar cambios de negocio en producción o refrescar QA-Cerro.
Ver COMMUNITY_SYS_REFERENCE.md para paquete F y alcance pendiente.

## Tickets 141 y 144 — 30-10-2026

La respuesta humana 9868 reabre T141 para imprimir el folio nativo en el título
“RECIBO DE RECEPCIÓN N° …”. Mismos destinos y controles de reception-report.

T144 (mensaje 9881, adjunto 3449) autoriza packing-company en Desarrollo, Cerro
y QA-Cerro: conservar la compañía nativa de las tarjas E/N según su OT, incluso
sin existencias. Completar únicamente compañías vacías de tarjas vinculadas;
rechazar contradicciones con stock u origen. Preservar ubicación, cantidades,
estados, IDs y entrenamiento. Mismo paquete, copias frescas, respaldo, bloqueo,
paridad y aislamiento. No crear existencias ni validar OT reales.

T143 (mensaje 9877 y adjunto 3448) autoriza payroll-attendance en Desarrollo,
SyS, Cerro y QA-Cerro. Implementa la alternativa b solicitada: eliminación
manual de asistencia validada si todas sus liquidaciones están en borrador,
sin pago, bloqueo histórico ni asiento publicado. Conservar licencias y otras
ausencias, reglas de acceso y liquidaciones confirmadas. No eliminar registros
reales ni cambiar contratos durante el despliegue. Probar corrección y cambio
de fecha en copia, mismo paquete y controles de publicación.

T142 (mensaje 9873, adjunto 3447) autoriza holding-purchase en Desarrollo, Cerro
y QA-Cerro: Entregar a incorpora operaciones de las sucursales de la misma
raíz legal incluidas en las compañías activas del comprador. Seleccionar antes
de agregar productos; pedido, líneas y recepción pertenecen nativamente a la
sucursal. Mostrar su dirección de entrega. No compartir documentos ni ampliar
permisos. Prueba de compra/recepción en copia, sin compras o movimientos reales
al publicar. Mismo paquete, respaldo, bloqueo y paridad Cerro/QA-Cerro.

T145 (mensaje 9885, adjunto 3450) autoriza export-branches en Desarrollo, Cerro
y QA-Cerro: consolidar guías y tarjas de sucursales de la misma raíz legal en
instructivos y Packing Lists, y mostrar compañía/sucursal en Consultar Tarjas.
Usar únicamente membresías de compañía ya autorizadas al usuario; mantener
propiedad de guías, tarjas, inventario y documentos contables. Las facturas
conservan frontera exacta por compañía. No crear movimientos reales al publicar,
no asignar empresas/perfiles y no refrescar datos. Mismo paquete en copias
frescas, publicación con respaldo, bloqueo y comprobación de paridad.

T146 (mensaje 9916, adjunto 3455) autoriza bpa-masters en Desarrollo, Cerro y
QA-Cerro: Productos BPA bajo Maestros, Configuraciones con los maestros
existentes de sustancias activas y aptitudes plaguicidas y plantillas Excel
para el importador nativo. Conservar IDs, relaciones, maestros y permisos.
No cargar datos ficticios en destinos reales. Copias frescas y mismo paquete,
respaldo, bloqueo, paridad y aislamiento sin refrescar datos de capacitación.


T168 (mensaje 10146, adjunto 3519) autoriza packing-material-rules en Desarrollo,
Cerro y QA-Cerro: E completa consume caja y pallet; E parcial solo caja.
Repaletizado incorpora consumo de pallet preparado, editable y atómico junto
al movimiento nativo de fruta, valoración y gasto con analítica de su OT.
El parámetro por empresa permite materiales sin stock por defecto, como solicita
el adjunto, exige costo positivo y no habilita déficit de fruta ni apropiación
de stock de terceros. No se validan operaciones reales al publicar ni se
reescriben aprobaciones existentes: deben reabrirse y prepararse con la nueva
regla. Copias frescas, mismo paquete, respaldo, bloqueo y paridad de destinos.


T169 (mensaje 10150, adjunto 3520 y confirmación del solicitante en este chat)
autoriza journal-branches en Desarrollo, Cerro y QA-Cerro: mantener disponibilidad
automática nativa de diarios de matriz en todas las sucursales y mostrarla en
formulario y lista. La columna solo calcula descendientes activos con membresía
del usuario existente; no cambia permisos, relaciones legales, diarios, cuentas,
asientos ni configuración fiscal. Probar asiento nativo de sucursal en diario
matriz y rechazo de compañía ajena exclusivamente en copia privada del destino.

T176 y la confirmación del solicitante en este chat autorizan una base nueva e
independiente ECOPLANTAS para demostración comercial. No trasladar la suscripción
de Desarrollo ni copiar su código, UUID, vencimiento, registros de clientes o
personalizaciones Studio. Usar la edición Enterprise nativa disponible, con su
registro propio. El alta comercial de una suscripción se gestiona por separado.
Preparar únicamente los módulos estándar de contactos, CRM, ventas, compras,
inventario y contabilidad chilena. Verificar primero los formularios y un ciclo
de borradores en una copia privada descartable; ningún documento se publica.
La instancia nueva usa usuario, base, puerto 8084, dominio HTTPS y addons privados
propios; impedir el acceso de su rol a las otras bases. No sustituye Desarrollo
como QA ni entra en el circuito de publicación de los productos. El procedimiento
versionado es tools/ops/provision_ecoplantas_demo.py y utiliza el bloqueo común.

La ampliación solicitada para el invernadero autoriza habilitar Fabricación,
Calidad, Mantenimiento y Proyectos exclusivamente en ECOPLANTAS. Reutilizar
sus módulos nativos, lotes, productos, ubicaciones, materiales y tareas.
Agregar ejemplos identificados como DEMO para la recepción de insumos, lote
de plantines, revisión visual, riego y mantenimiento. Conservar los registros
y las credenciales existentes, la licencia independiente y el bloqueo de correo.
Certificar la misma instalación y ejemplos en una copia privada fresca de
ECOPLANTAS antes de publicar con respaldo y bloqueo común. Completar la
recepción y fabricación de prueba únicamente en la copia; en la demo dejar
los documentos de ejemplo en borrador. Verificar el panel y los formularios
con el usuario de revisión existente. Ver `docs/DEMO_ECOPLANTAS_INVERNADERO.md`.

La revisión para la demo del martes autoriza `step_ecoplantas_greenhouse`
únicamente en ECOPLANTAS. Porta el layout agrícola de Steps a la portada y a
los formularios nativos, fija Invernadero como inicio del usuario de revisión y
agrega un despacho de ejemplo en borrador. Mantener el lote, recepción, labores
y maestros previos. Certificar en copia privada fresca la recepción, producción,
calidad, salida parcial por el mismo lote y saldo de inventario. Revisar el
navegador en escritorio y teléfono mediante vista previa privada. Publicar el
mismo paquete con respaldo, bloqueo compartido y comprobación de datos, permisos
y correo. Operación en `tools/ops/manage_ecoplantas_layout.py`.

El vivero ECOPLANTAS autoriza centros analíticos padres, reglas por labor y
carga manual del driver por centro hijo y semana. El catálogo comparte la
tabla existente de Aserradero. Validar su adopción conservando modelo, IDs y
permisos en copia privada. El reparto genera movimientos analíticos compensados
por semana, conserva otras dimensiones y deja los documentos contables
originales intactos. Exigir vista previa, permiso contable, reversa y control
de duplicados. Habilitar el grupo de analítica en el perfil contable de
revisión de la demo. Dejar el ejemplo calculado en borrador. Certificar copia fresca,
formularios, navegador, respaldo y bloqueo; publicar únicamente el módulo de
vivero y su catálogo en ECOPLANTAS. Aserradero conserva su versión instalada en
sus ambientes. Operación en `tools/ops/manage_ecoplantas_costs.py`.

La decisión posterior del usuario traslada la demo activa de ECOPLANTAS a la
empresa EcoPlantas que ya existe en Desarrollo (LAB_TAREAS). Respalda ambas
bases y conserva la anterior como fuente histórica. No reemplaza la base,
empresa, bodega, planes, usuarios, credenciales o suscripción de Desarrollo.
Importa los registros de ejemplo con relaciones nativas, reutiliza el perfil
interno existente y acota el tema a la empresa activa. Instala los módulos
faltantes mediante overlay privado, incluida la adopción del catálogo de
drivers de Aserradero sin pérdida de identidad. Valida los cargos, el reparto,
los borradores y el flujo de lote en una copia privada fresca de Desarrollo.
Operación en `tools/ops/move_ecoplantas_to_development.py`.

### T337 — Política de inventario en Desarrollo

El ticket autoriza instalar el módulo existente step_inventory_policy en
Desarrollo. Conserva las reglas nativas, sus registros y los permisos. No
instala menús de Minería ni copia los ejemplos ficticios del piloto.

tools/ops/release_inventory_policy_development.py qa <commit> instala el
mismo paquete en una copia fresca neutralizada. Comprueba vistas y menú
con el perfil interno existente, edición de umbrales y criticidad, aislamiento
entre empresas, reposición manual, solicitud de cotización y recepción.
Revierte el flujo y contrasta los datos históricos y permisos. publish <commit>
exige ese certificado, las mismas versiones y configuración, publica mediante
overlay privado, respaldo y bloqueo compartido y verifica la instalación activa.
La revisión en navegador del menú y formulario se realiza antes de cerrar el
ticket. No se crean reglas, compras o movimientos de prueba en Desarrollo.

### T339 — Salidas de repuestos y valorización de OT

En Desarrollo, Inventario → Traslados internos permite seleccionar una OT de
mantención de la misma compañía con equipo asignado. En la solicitud, Número
OT identifica el registro existente y Salidas de repuestos muestra sus folios.
Use las ubicaciones y tipos de traslado internos que correspondan a la bodega
con un usuario que tenga acceso a la OT.
El paquete conserva las configuraciones, permisos e inventario existentes.

Valorización resume los repuestos propios efectivamente trasladados, el costo
de Operarios y los importes de Otros gastos. Cada traslado conserva el costo
unitario del producto en la compañía al validar. Una devolución nativa rebaja
el valor de la salida de origen. Esta valorización operativa usa los registros
de inventario y de la OT. El traslado conserva el tratamiento contable nativo.

Certificar con release_inventory_policy_development.py qa <commit>
--maintenance-stock en una copia de Desarrollo. El flujo comprueba la salida
parcial, el saldo pendiente, la devolución, la preservación del importe ante
un cambio de costo, el acceso y el total de los tres componentes. Publicar el
mismo paquete con publish <commit> --maintenance-stock. Verificar la versión,
los formularios y los menús bajo perfiles existentes. La publicación se limita
a Desarrollo.

Publicado en Desarrollo el 15-12-2026 de Santiago, versión **18.0.1.0.0**.
Commit certificado af5827c988737538586cb6e8eb58e1e899f983c1.
SHA-256 del módulo ffa52f14733559f53cbf278c92b3687cfc53972d2aba84ffdb5abbb95c3fd862.
Verificados menú y formularios con perfiles existentes en la base activa.
Copia certificada y respaldo en t339-maintenance/msaf5827c988, publicación
publish-20261216T022322Z. La prueba de stock y el costeo se revirtieron en la copia.

# T401: planificación semanal y órdenes de producción

La decisión del solicitante del 01-01-2027 es **una OP por presupuesto y
semana**, incluyendo todos los centros de costo de la misma especie. La respuesta del
Helpdesk 12229 confirma que el presupuesto agrícola es por especie. Un
presupuesto con especies distintas requiere separarlas antes de calcular,
aprobar o generar OP; se conserva la historia aprobada. Se conserva el
modelo nativo `step.management.production.order`; las OP históricas por centro
mantienen su identidad, snapshots, revisiones y relaciones.

## Uso

En Gestión y Costos, abrir el plan y confirmar la vista previa de las tareas
semanales del presupuesto aprobado. La confirmación de la planificación por
un aprobador de Gestión genera y autoriza una OP por semana ISO, con folio
`OP W45-001 Cerezas`. En un plan ya planificado está disponible **Generar OP
semanales**. Repetir la confirmación no duplica las OP.

La hoja OP semanales conserva el presupuesto, la semana y las tareas de origen.
Un segundo plan del mismo presupuesto no puede crear otra OP de esa semana.
Las cantidades de las tareas incluidas en una OP autorizada son inmutables;
su progreso, responsable y observaciones pueden mantenerse. Las revisiones
de presupuesto se planifican por separado, conservando el historial anterior.

El campo opcional **OP semanal** aparece en los formularios nativos de:

- Actividades, `step.tarja`.
- Inventario, `stock.picking`.
- Facturas de proveedores, `account.move`.
- Maquinaria, `step.hrs.machinery`.
- Aplicaciones foliares, `step.agriculture.application`.
- Riego y fertilización, `step.agriculture.irrigation`.

El selector usa empresa y año/semana ISO de la fecha operacional y exige una
OP autorizada. La misma validación se aplica al guardar por RPC, al cambiar
la fecha o al cambiar la empresa. Las fechas horarias usan el huso de la
empresa, con Santiago como valor supletorio. Los perfiles y membresías
existentes se conservan: el campo requiere el permiso de consulta de Gestión.
La integración no crea movimientos de stock ni documentos contables.

## Calendario anterior

La regeneración conserva los IDs de las tareas pendientes que coinciden por
línea presupuestaria y semana, incluyendo el calendario erróneo 2627/2628.
No permite regenerar tareas ejecutadas ni fuentes de OP autorizadas.

`apply_weekly_plan_calendar.py rehearse` ensaya la vista previa nativa en la
copia certificada del destino y revierte la operación. `apply` exige el
certificado del mismo paquete, coincidencia de las tareas originales y del
código publicado, respaldo completamente decodificado y bloqueo compartido.
Conserva los IDs, las fuentes, los responsables, las notas y el presupuesto
originales. Recalcula las cantidades y valores desde la distribución mensual
aprobada de la temporada vigente, incluyendo tareas con valor sin cantidad.
Para el calendario erróneo remapea las tareas pendientes a las semanas del
mismo origen, incorpora las faltantes y conserva como anuladas las semanas
históricas sin equivalente, con sus valores originales y motivo. Las anuladas
quedan fuera del informe vigente y de las nuevas OP. Verifica el resultado
completo contra la vista previa ensayada. No aprueba el plan ni genera OP de negocio.

## Certificación y publicación

Preparar el paquete desde un commit guardado:

```text
python tools/ops/build_management_release.py <paquete> --kind weekly-planning --environment development
python tools/ops/manage_management.py qa development <paquete> <run> --kind weekly-planning
python tools/ops/manage_management.py compatibility cerro <paquete> <run> --kind weekly-planning
python tools/ops/manage_management.py compatibility qa-cerro <paquete> <run> --kind weekly-planning
```

El paquete contiene `step_management_costs`, `step_budget_design` y el puente
`step_weekly_production_orders`. La suite completa incluye el flujo de OP,
los seis vínculos operacionales, duplicados, empresas, fechas, permisos y
conservación de fuentes. Las pruebas antiguas de importación y panel deben
usar los maestros nativos instalados. La conciliación de un presupuesto
general manual se exige al validar, después de terminar su edición mensual.

Publicar el mismo paquete certificado con `deploy`, primero en Desarrollo y
después en Cerro y QA-Cerro, preservando la copia de capacitación. El gestor
exige el respaldo, baseline vigente, ausencia de downgrade y bloqueo
`/run/lock/steps-environments.lock`. No reemplaza las raíces compartidas.

`verify_weekly_planning_http.py` comprueba las versiones, los menús, las
acciones, el informe y los seis formularios servidos por HTTPS con un perfil
existente. Revoca su sesión temporal. Completar la comprobación del caso real
y `verify_cerro_release_pair.py` antes de cerrar el ticket, y ejecutar
`python tools/git/verify_handoff.py --require-pushed` después del push.

Publicado y verificado en Desarrollo, Cerro El Plomo y QA-Cerro. El paquete
`8c4ea10d383f0f108dd36b1c3a7af8be4e8abb63` tiene SHA-256
`eb28ac0fec4930b086860738041b5b297de78f77100713b7fec7cb4a5da4c4f3`.
Las tres copias frescas aprobaron 319 pruebas cada una. En Cerro se corrigió el
plan `PLAN/2026/00002`: conserva los 17 IDs originales, incluye 181 tareas nuevas
y conserva dos semanas obsoletas anuladas. Son 196 tareas vigentes. La
instalación y corrección se realizaron con respaldo y bloqueo; se verificaron
las tres versiones de módulo, menú, informe, formularios y el plan real, con
paridad de código entre Cerro y QA-Cerro y los cron y correo de capacitación
inactivos. La evidencia privada está referenciada en
`docs/OPERACION_ODOO_CANONICA.md`.

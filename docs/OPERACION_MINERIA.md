# Piloto de abastecimiento y mantención minera

## Recorrido en Desarrollo

1. En [Minería en Desarrollo](https://mineria-dev.stepsapp.cl/web/login),
   abrir Compras y buscar el proveedor ficticio. El repuesto de muestra se
   identifica por el código `000-T288-01`.
2. En Inventario, abrir Bodega piloto y ubicar Ingreso a cuarentena y Salida
   a mantención. En esta última, elegir el tipo de operación y revisar el
   campo Solicitud de mantención.
3. En Mantenimiento, ir a Equipos y abrir Equipo piloto DEMO-01. La solicitud
   de salida debe tener un equipo de la misma compañía. Los movimientos
   completos de aceptación se ejecutan en una copia.

## Primer piloto con el cliente

Usar una faena, una bodega, un equipo y una OT anonimizada. Recorrer
solicitud de compra, recepción parcial, cuarentena, despacho autorizado,
devolución del sobrante y cierre técnico. Exigir que un auditor pueda
reconstruir quién hizo cada movimiento, saldos por ubicación, evidencia,
consumo y costo por OT. Incluir casos de rechazo para el material en
cuarentena, la salida duplicada y el usuario sin autorización.

| Alcance | Confirmar con el cliente | Criterio de aceptación |
| --- | --- | --- |
| Recepción, custodia y trazabilidad | Catálogo, conservación de códigos de origen, números de parte equivalentes, ubicaciones, lotes o series y responsable de liberar cuarentena. | Una recepción parcial conserva la procedencia. El saldo retenido solo queda disponible tras la liberación registrada. |
| OT, consumo y costos | Si la solicitud de Mantenimiento ya equivale a una OT. Quién solicita, autoriza, entrega, recibe y cierra. Cómo tratar devoluciones, reparación de componentes y costo por equipo, contrato y faena. | La salida y la devolución se concilian con la misma OT. Se distingue traslado a taller de consumo efectivo y se puede rastrear el costo de origen. |
| Bodega y turnos | Stock crítico, reposición, préstamos, EPP, inventario cíclico, entrega de turno y principales formatos exigidos por el mandante. | La persona del turno entrante ve faltantes, préstamos vencidos, materiales retenidos y diferencias por conciliar, con responsables y evidencia. |
| Ampliación de mantención | Preventiva por horas, kilometraje o calendario, correctiva, tiempos de detención, garantías, componentes reparables y talleres externos. | El equipo conserva historial de intervenciones y separa horas planificadas, parada real y costo. |
| Faena y respaldo digital | Cobertura, equipos disponibles, captura móvil, correlativo de contingencia, sistemas maestros, roles de contratista y mandante, y retención de evidencia. | Reingresar un movimiento de contingencia no duplica stock. Los perfiles quedan acotados a su rol, compañía y faena. |
| Prevención y medio ambiente | Responsable de cada registro, formato vigente de inspecciones, acreditaciones, evidencia de acciones, sustancias y residuos, y reportes aplicables. | El responsable valida qué documentos se capturan, quién revisa la evidencia y qué se entrega al sistema oficial. |

El procedimiento del cliente ya menciona 14 registros de control. En el
levantamiento, mapear cada registro al documento nativo que genera los datos,
la evidencia exigida, su frecuencia y su responsable. Levantar las brechas de
integración con ERP, CMMS y telemetría antes de comprometer automatizaciones.
Medir exactitud de inventario, disponibilidad de repuestos críticos, urgencias
de compra y tiempo de atención de la OT a partir de la línea base de la faena.

En Chile, revisar los requisitos aplicables con Prevención y con el mandante.
Usar el [Reglamento de Seguridad Minera](https://www.bcn.cl/leychile/navegar?idNorma=221064),
el [DS 44 de gestión preventiva](https://www.bcn.cl/leychile/navegar?idNorma=1205298)
y los [formularios de Sernageomin](https://www.sernageomin.cl/formularios-seguridad-minera/)
como referencias de levantamiento. Los procedimientos y registros oficiales
siguen a cargo de sus responsables. El prototipo cubre la gestión y su
evidencia, con la habilitación de cada proceso sujeta a validación de la faena.

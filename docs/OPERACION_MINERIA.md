# Piloto de abastecimiento y mantención minera

## Recorrido en Desarrollo

1. En [Operación minera en Desarrollo](https://mineria-dev.stepsapp.cl/odoo/operacion-minera),
   abrir Abastecimiento y buscar la referencia de proveedor
   `DEMO-T288-COMPRA-001`. Desde la orden se puede abrir su recepción de
   diez filtros de muestra, código `000-T288-01`.
2. En Bodega, abrir Ingreso a cuarentena y buscar una segunda entrega con
   referencia `DEMO-T288-GUIA-002`. Dos filtros quedaron retenidos por
   embalaje dañado. El movimiento conserva el motivo y permite anexar
   respaldo en su historial. Para las salidas de mantención, Odoo
   bloquea el descuento directo desde ubicaciones de cuarentena.
3. En Mantención, abrir **DEMO T288 — Cambio de filtro del equipo DEMO-01**.
   La pestaña Salidas de repuestos muestra el traslado de un filtro al
   taller. El formulario de salida abre la solicitud vinculada y la ficha
   del equipo se encuentra en el menú Equipos.

El conjunto usa registros ficticios identificados. El flujo de autorización,
liberación y cierre definitivo queda sujeto a los roles del cliente.

En el inicio, **Estado de la operación** muestra compras por confirmar,
recepciones pendientes, salidas al taller, productos en cuarentena y
solicitudes de mantención abiertas. Cada indicador abre los registros que
cuenta con los permisos del usuario. **Recorrido de demostración** abre
directamente los documentos del caso identificado en la misma compañía.

## Mapa y lector de repuestos

- [Mapa de faena](https://mineria-dev.stepsapp.cl/odoo/mapa-minero) muestra el
  plano esquemático de la bodega de demostración. Recepción y Taller abren
  los traslados pendientes. Bodega y Cuarentena abren las existencias de su
  ubicación nativa para la compañía activa.
- [Lector de repuestos](https://mineria-dev.stepsapp.cl/odoo/lector-mineria)
  acepta cámara, lector USB/Bluetooth en modo teclado o ingreso manual.
  También se abre desde **Leer repuestos** en el formulario de un traslado
  pendiente.
- Hay una recepción de tres filtros y una salida a taller de dos filtros de
  prueba. Busca **DEMO T288 LECTOR** en el selector. Usa la etiqueta EAN-13
  `2000000000015` o la referencia `000-T288-01`. Cada lectura suma una unidad.
  **Guardar conteo** registra las cantidades en los movimientos nativos.
  Abre el traslado y pulsa **Validar** para terminar con los controles habituales
  de Odoo. Los productos con lotes, series, paquetes completos o unidades
  distintas se registran desde el formulario del traslado.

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

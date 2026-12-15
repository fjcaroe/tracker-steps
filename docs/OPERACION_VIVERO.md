# Operación de vivero en Odoo 18

La aplicación `step_nursery_operations` complementa la portada de
Invernadero. Usa los pedidos, recetas, órdenes, lotes, paquetes,
ubicaciones, recepciones, traslados y facturas nativos. Usa también los
maestros agrícolas y el reparto semanal ya instalado. No carga datos de
una empresa real ni cambia la configuración al instalar.

- **Operación de vivero**: planes, ocupación, custodia y bitácora. El
  operador necesita también acceso nativo a los pedidos, bodegas y
  empresas que atiende. **Administración de vivero** mantiene ciclos.
- **Contabilidad**: revisar repartos y costo de lote. Solo usuarios con
  facturación pueden preparar cobros. Los cobros quedan en borrador. La
  tarea de preparación de vencidos se instala desactivada.
- **Inventario**: la ubicación interna de custodia de bandejas o semillas
  debe quedar fuera de la ubicación de stock disponible para producción y
  ventas normales. El propietario y el lote de semilla se conservan en
  movimientos nativos. Los empaques nativos se usan para identificar
  bandejas, incluso antes de la prueba con una impresora del cliente.

## Configuración y aceptación

| Requisitos | Configuración y caso de aceptación |
| --- | --- |
| PRD-01 a PRD-04 | Crear bandejas por cavidad, unidad/millar y ciclos con los maestros vigentes. Con un pedido de 1.000 plantas, 35 días, +10% y 128 cavidades, verificar 9 bandejas y 1.152 unidades a sembrar sin modificar las 1.000 vendidas. Superponer dos etapas en un mesón y comprobar el aviso en las fechas afectadas. |
| PRD-05 a PRD-09 | Configurar operaciones nativas Siembra, Germinación, Crecimiento y Rustificación y despacho por lote. Correr todo el lote con Calidad durante crecimiento y antes de despacho; registrar germinación y labores; contar, descartar, comprobar saldo y replanificar pendientes. La receta y criterios de calidad se toman del cliente. |
| INV-01 a INV-06 | Crear ubicaciones internas por estado; registrar salida de 10 bandejas y devolución de 3; verificar saldo 7. Cargar una muestra de semilla con peso y germinación y convertir el peso neto de una recepción en unidades desde sus operaciones detalladas; configurar vencimiento, recetas y consumo real; recibir semilla de cliente sin capitalizarla; provocar una necesidad con mínimo de stock. |
| VTA-01 a VTA-04 | Crear cuatro cuotas de 25.000 en un pedido de 100.000. Confirmar y verificar cuatro despachos nativos. Validar anticipo y deducción con entregas parciales. Validar plantines y bandejas y abrir el comprobante combinado. La guía tributaria nativa y el tratamiento de préstamo deben probarse con certificación SII; el comprobante combinado no reemplaza el DTE. Preparar un cargo por préstamo vencido y repetir la acción sin duplicarlo. |
| COM-01 a COM-03 | Configurar rutas y reglas de reabastecimiento; verificar demanda de insumos y solicitud de cotización. Probar autorización por monto, recepción parcial y cotejo con factura. Configurar método de valorización compatible y verificar distribución de flete, seguro y aduana en recepción. |
| FIN-01 y FIN-02 | Terminar un lote, registrar merma normal y anormal, asignar indirectos del reparto semanal confirmado por centro y verificar costo de las unidades útiles y de las entregas netas. El reporte es de gestión: no genera un asiento, cambia el costo estándar ni reescribe la valoración de movimientos cerrados. |
| FIN-03 a FIN-05 | Definir RUT, plan, diarios, monedas, UF, formato de cartola y dimensiones de análisis. Probar DTE de emisión, recepción y acuse en certificación por tipo de documento y conciliación en el banco real. Validar separación de empresas y conciliación del margen analítico con Contabilidad. |
| MAQ-01 a MAQ-06 | Recibir la misma variedad de dos propietarios; reservar y consumir solo el lote del dueño vinculado a la orden. Consultar recibido, consumido, devuelto y saldo; registrar germinación; probar etiqueta y lectura por bandeja. Preparar cobro por bandeja o por planta entregada y validar devolución de sobrantes con guía cuando corresponda. |
| TEC-01 | En un dispositivo autorizado descargar órdenes, cortar conectividad, recargar, registrar riego y germinación, reconectar y validar un solo registro de cada evento. El piloto cubre bitácora, no las transacciones completas del ERP. Guardar y sincronizar con el mismo usuario; no usar un perfil de navegador compartido. |
| TEC-03 | Verificar el acceso API con un usuario técnico de mínimos permisos. Lectores y sensores requieren definir dispositivo, protocolo y escenarios. |

El ciclo usa días corridos desde la fecha pactada. Las bandejas de siembra
se redondean hacia arriba. El registro de una cuota crea su propia agrupación
logística en rutas que propagan el grupo. Antes de usar fabricación contra
pedido, verificar la regla de abastecimiento para que no genere una segunda
orden además de la siembra programada.

## Prueba en Desarrollo

`tools/ops/test_nursery_development.py <identificador>` se ejecuta en el host
canónico desde el paquete exacto. Toma una copia fresca, neutraliza correo y
cron, escucha solo en loopback durante las pruebas y elimina la copia al
terminar. No cambia el servicio ni la base activa. El comprobador de navegador
`tools/ops/check_nursery_offline_ui.cjs` usa Chromium y Playwright para ensayar
caché, cola local, pérdida de conectividad y sincronización, sin datos reales.

Verificar las vistas efectivas con los perfiles del cliente y los
casos completos antes de habilitar el módulo para revisión. Si se publica,
usar el mismo paquete certificado, respaldo, bloqueo compartido y overlay
privado conforme a `docs/OPERACION_ODOO_CANONICA.md`.

## Evaluación de almácigos en EcoPlantas

En Desarrollo, activar EcoPlantas y abrir Operación de vivero. El piloto
usa los nueve productos identificados por el prefijo PILV y los escenarios
cargados desde el expediente privado. La unidad comercial de esos productos
es una bandeja de plantines. El contenedor retornable es otro producto
existente en el mismo catálogo y viaja mediante un préstamo. Sus movimientos
internos conservan el activo en custodia. Configurar y certificar venta de
envases, depósitos o pérdidas antes de activar su cobro.

El pedido bajo demanda genera la orden nativa. En el plan, Reservar cámara e
invernadero registra las tandas compatibles con la capacidad disponible.
Preparar orden de siembra abre la orden existente y rechaza una segunda si
la receta, el producto o la cantidad difieren. Confirmar la orden activa
los puntos de calidad de siembra, germinación, desarrollo y selección.
Calidad genera controles adicionales en la recepción de semilla y en la
entrega. La reserva de espacio representa días biológicos. Manufactura
mantiene una orden comercial y las tandas de ocupación se consultan en el
plan de vivero. Si se requieren lotes de producción, consumos y despachos
independientes por cada tanda, acordar la regla de partición con EcoPlantas.

**Informes para la reunión**

- Manufactura. Plan maestro a 120 días, pronóstico y necesidades por
  componente, estructura y costo de la receta, y órdenes por centro.
- Inventario. Existencias por ubicación, producto y lote, trazabilidad de
  movimientos y bandejas pendientes de retiro por cliente.
- Ventas y Finanzas. Medida Margen en el análisis de ventas agrupado por
  cliente y producto, comparación del costo estándar con la receta y costo
  operativo neto en la orden de siembra. El margen del lote usa las unidades
  entregadas menos las devueltas. Conciliar con facturas para obtener el
  margen contable.
- Calidad y Mantenimiento. Estado de controles, alertas por lote, calendario
  de intervenciones y lecturas acumuladas del medidor.

Para repetir la evaluación, restaurar una copia fresca de Desarrollo y
neutralizarla. Ejecutar recibo por lote, retroceso de 1.500 bandejas,
préstamo de 10 y devolución de 3, desecho de una semilla no conforme,
bloqueo de cámara y reposición de fertilizante. En el servicio de revisión,
conservar los registros iniciales preparados y los precios de simulación
identificados. La sembradora queda parametrizada a 250 horas. Registrar
el medidor en Mantenimiento y preparar el preventivo cuando venza. La
lectura del piloto es manual. Una integración con medidor requiere acordar
su origen, unidad y frecuencia.

Antes de promover el piloto a una operación real, validar con EcoPlantas
las recetas discrepantes, las horas efectivas, las fechas, el inventario de
apertura y la custodia por cliente, los precios, las tarifas por centro y
los criterios de aceptación de calidad. La facturación se prepara en
borrador. La emisión tributaria se valida por separado en certificación.

## Ajustes de Invernadero T282 a T286 en Desarrollo

### Producción intermedia de una OT (T334)

En Productos → Producción se clasifica la materia prima inventariable o el
producto en proceso y se relacionan sus especies. La etapa de receta selecciona
Producto obtenido. La pestaña Producción de la OT registra fecha, cantidad en
la unidad nativa del producto, turno y horas.

Para materia prima, **Ingreso a inventario** prepara una fabricación nativa
independiente con la receta del producto y las ubicaciones de la MO de origen.
Se abre esa fabricación para revisar componentes, lotes y destino, confirmar y
terminar. El stock ingresa al terminarla y usa la valoración nativa de Inventario.
El vivero configura su receta real antes del primer ingreso. El reintento abre
la misma fabricación y el registro de producción queda protegido. Los productos
en proceso solo cuantifican la etapa.

La respuesta 11576 solicita consumo inmediato de toda o parte de la mezcla.
Con la fabricación intermedia terminada, **Consumir en OT** permite elegir la
cantidad. El componente pendiente de la MO se propone si corresponde al mismo
producto y etapa; su cantidad se reduce para evitar un segundo consumo. Si la
mezcla no figura como componente, se añade su consumo real a la MO. Se reservan
solo existencias libres de los lotes obtenidos y se completa el movimiento
nativo de consumo. El saldo permanece en inventario. Si origen y destino no
coinciden, hay que registrar primero el traslado nativo.

**Consumido en OT** muestra la cantidad efectivamente descontada. Cada asistente
se ejecuta una sola vez aunque se reintente. Se conservan los movimientos y su
valoración; al cerrar la MO se incorpora el costo consumido y la trazabilidad a
sus lotes terminados, sin duplicar el consumo ni el costo.

La certificación se ejecuta con `release_nursery_stage_output.py qa <commit>
--company-id <id>` y la publicación con `deploy`, usando el mismo paquete.
La copia debe producir 500 y 1.100 kg, consumir 300 y 1.100 kg y conservar un
saldo de 200 kg. Verificar stock, valoración, reintentos y cierre de la MO sin
doble consumo. Las pruebas de consumo parcial y total comprueban también el
costo FIFO del producto final y sus relaciones nativas de trazabilidad.

### Maquila por etapas y aportes mixtos (T323)

La MO vincula **Nota de venta de maquila** al pedido nativo del cliente. Sus
servicios, unidades, cantidades, tarifas, descuentos e impuestos se acuerdan en
las líneas de ese pedido. En Cobros de maquila, **Etapa terminada** selecciona
la OT, la línea de servicio y la cantidad. Se prepara una factura en borrador
por esa cantidad, aunque otras OT sigan abiertas. Una etapa se cobra una sola
vez. Se conserva el control de cantidades ya facturadas de Ventas y no se mezcla
esta modalidad con el cobro completo por bandejas o plantines.

En Componentes, **Custodia del componente** selecciona otra recepción del mismo
producto y cliente. La semilla principal conserva la custodia de la cabecera.
Para completar esa misma semilla con existencias del vivero, dividir su cantidad
entre dos líneas antes de confirmar y marcar **Aporte propio** en la segunda.
La reserva y consumo conservan los lotes y propietarios nativos. Los aportes
propios solo consumen existencias sin propietario externo; no utilizan el saldo
de otro cliente. El inventario de terceros no genera costo de material propio.

Los materiales propios incluidos en la tarifa quedan sin seleccionar en el
cobro. Para cobrarlos aparte, seleccionar sus movimientos consumidos en
**Materiales propios a cobrar por separado**. Se toma el precio de la lista
nativa del pedido, se agrega su línea comercial y se factura su cantidad real.
Una misma salida no se cobra en dos preparaciones. Nunca se cobra como propio
un aporte del cliente.

La pestaña **Maquila** del pedido muestra sus fabricaciones, costo registrado y
margen sobre el importe comercial sin impuestos. Suma una vez las salidas
valorizadas de material propio, los costos de tiempo de las OT y los repartos
confirmados de gastos. Los permisos contables y de las órdenes se conservan.
Revisar el margen definitivo después de terminar todas las fabricaciones.

- Invernadero muestra el recorrido de la orden y abre los movimientos de
  semilla, bandejas, gastos por lote y el comparativo de Gestión y Costos
  cuando el perfil tiene acceso a esos módulos. Para conciliar el presupuesto
  con cada OT, acordar el plan y la cuenta analítica de Invernadero y probar
  un caso real con Actividades, Inventario, Maquinarias y Fletes.
- En Operación de vivero, Operaciones concentra ciclos, etapas de receta,
  planes, clientes, recetas, centros y naves. Cada etapa usa los días de
  calendario de la operación nativa. El cálculo parte de la fecha local de
  entrega (Chile), deja el término inclusive y conserva las etapas
  calculadas si cambia después el maestro. Los ciclos sin etapas mantienen
  el plazo anterior y la ocupación existente.
- Bandejas agrupa existencias, préstamos, saldos por ubicación de cliente,
  inventario inicial y reparación. Para la reparación se usa la OT de
  Control de Envases de Packing con su valorización y permisos. El producto
  de reparación debe estar habilitado como envase almacenable y retornable.
  El despacho confirma traslados para las cantidades de préstamo indicadas
  en su pestaña de Bandejas. El retorno se registra con el asistente nativo
  ligado a ese traslado. La factura directa puede referenciar el despacho
  y exige que tanto este como sus traslados de bandejas estén validados.
  La guía y la factura comparten el mismo respaldo físico si corresponden
  al mismo despacho.
- Semillas de terceros usa una categoría nativa. Las entradas, consumos
  y devoluciones conservan propietario y lote. La recepción validada alimenta
  el saldo e historial sin volver a cargar cantidades en el reporte.
  Los perfiles de inventario necesitan el permiso nativo para administrar
  propietarios.

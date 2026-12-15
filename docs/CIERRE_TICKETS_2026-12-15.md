# Entrega de tickets del 15 de diciembre de 2026

Destino de los cambios funcionales: Desarrollo, según el registro canónico.
Las actas y los adjuntos de clientes permanecen en Helpdesk y en artefactos
privados; este documento registra el alcance técnico sin copiar esos datos.

## Entregado y cerrado

- **T323:** maquila con materiales propios y del cliente, facturación por etapa,
  cargos opcionales de materiales sin un segundo aprovisionamiento y margen
  basado en movimientos y costos nativos. Acta pública, mensaje 11579.
- **T332:** panel operativo revisado desde el menú nativo, sus cuatro secciones,
  períodos, filtros y columnas de resultado real y estándar. Los objetivos sin
  definición permanecen sin valor. Acta pública, mensaje 11569.
- **T334:** fabricación intermedia vinculada a la producción de la OT, ingreso
  al inventario y consumo inmediato total o parcial mediante movimientos y lotes
  nativos. El consumo reduce la demanda pendiente seleccionada y se incorpora
  una sola vez a la trazabilidad y al costo de la fabricación final. Se incorporó
  la respuesta humana posterior al primer desarrollo. Actas públicas, mensajes
  11580 y 11591.

El módulo `step_nursery_operations` publicado es **18.0.1.19.0**. El paquete
certificado corresponde al commit
`a3aa3c9a0b48d2eb0bf1d9253be5e8e103d08568`, SHA-256
`b8d954b2b63c3f505d5e8713b210c1171c94828985da781900ecf70e7e93d439`.
La prueba en copia fresca neutralizada terminó con **35 pruebas, cero fallos
y cero errores**, además de la comprobación del flujo reportado, preservación
de datos y vistas con un perfil existente. Se publicó el mismo paquete mediante
overlay privado, respaldo y bloqueo compartido. Se comprobaron la versión,
los menús, los formularios y el panel en Desarrollo; no se crearon operaciones
ficticias en el ambiente activo. Los tres tickets quedaron en Solved y se
comprobó la publicación y descarga de sus actas en el portal.

Respaldo de la publicación:
`/srv/odoo-data/managed-ticket-artifacts/nursery-review/ecoplantas-ui-20261215T162451Z`.
Prueba certificada:
`/srv/odoo-data/managed-ticket-artifacts/nursery-pending-validation/nursery-dev_pta3aa3c9a`.

## Maestro de productos completado

**T336:** asignación al campo nativo `product.template.company_id`, a partir del
adjunto del ticket. Se preservó el servicio compartido confirmado por el usuario.
La única referencia inexistente se consultó en el propio ticket, mensaje 11597.
La respuesta humana 11603 indicó omitirla y se incorporó al cierre mediante el
mensaje 11608 y su acta complementaria. No se creó ni se sustituyó un producto
por suposición. **T336 quedó cerrado** después de esa definición.

`tools/ops/audit_product_company_scope.py` identifica los productos existentes y
sus referencias entre empresas. `tools/ops/restrict_product_company.py` prueba
en una copia fresca el mismo script y plan que luego aplica. Contrasta los demás
campos de maestros, precios, impuestos, proveedores, inventario, valoración y
documentos. Comprueba búsqueda y lectura con el perfil existente de cada empresa
y una cotización descartable exclusivamente en la copia. La compañía de los
lotes se sincroniza por el cálculo nativo de Odoo, preservando sus demás datos.

La aplicación activa terminó con respaldo validado, bloqueo compartido y el
servicio restablecido. Las pruebas `qa.json` y `applied.json` están en
`/srv/odoo-data/managed-ticket-artifacts/t336-product-scope/pc85aa82bfd68a`.
El acta del ticket conserva los hashes del Excel original, plan y script, así
como el respaldo de la base. Se comprobó el formulario del producto activo,
la respuesta humana, las actas públicas y el estado Resuelto en el portal.

## Política de inventario publicada y cerrada

**T337**, creado durante la ejecución, quedó completado en Desarrollo con
`step_inventory_policy` **18.0.1.0.0**, sin copiar ejemplos ni menús de Minería.
El paquete coincide con el instalado en el piloto: SHA-256
`81477c663225d69b1f0bf1671f794db8483839be318fa57edfd0efaf588c8952`.
El commit certificado es `7f4d156cd47013b6e24b3dc357f716aef792c7ea`.

La copia fresca verificó las cuatro vistas y el menú con el perfil existente,
edición de umbrales y criticidad, aislamiento entre empresas, reposición manual,
solicitud de cotización por 12 unidades y recepción completa. El flujo se revirtió
y se comprobaron los datos, credenciales y membresías anteriores. La publicación
del mismo paquete mantuvo las demás versiones, incluido Vivero 18.0.1.19.0.
Se comprobó en el navegador Inventario → Operaciones → Abastecimiento → Política
de inventario, la lista y el formulario de una regla existente, sin guardarla ni
solicitar reposición. Acta pública: mensaje 11605. Estado Resuelto y adjunto
comprobados en el portal.

Certificado y recibo:
`/srv/odoo-data/managed-ticket-artifacts/t337-policy/ip7f4d156cd4`.
Respaldo:
`/srv/odoo-data/managed-ticket-artifacts/t337-policy/ip7f4d156cd4/publish-20261215T173159Z`.
Tras el reinicio se detectó saturación transitoria del pool HTTP durante la carga
inicial. La interfaz se recuperó y permitió completar la revisión. No se
cambiaron límites ni permisos para esa recuperación.

## Pendientes con causa identificada

| Ticket | Trabajo realizado | Falta para completar |
| --- | --- | --- |
| T322 | Habilitada la grúa existente con su consumo confirmado, mediante herramienta idempotente y respaldo. | Operador y labor de máquina en la empresa correcta para el piloto real. |
| T335 | Preflight de los campos de la reforma LRE, documentación y tres pruebas; se incorporó la respuesta sobre la fecha de la plantilla. | Encabezado oficial de MiDT anunciado para el 16 de diciembre y antecedentes originales de afiliación; el adaptador completo permanece pendiente. |
| T48 | Diagnóstico actualizado del canal existente; la consulta de plantillas a Meta devuelve HTTP 401. | Autorización válida en Meta y prueba real de extremo a extremo. |
| T46 | Conservados el plan y la rama canónica de Steps Móvil. | Pruebas físicas de terreno/accesibilidad y cuentas y firmas de las tiendas. |
| T45 | Conservada la implementación de software de báscula. | Homologación con báscula, protocolo y operador reales. |

No se modificó la nómina instalada ni se publicaron estas funciones en SyS o
Cerro. No se movieron empleados entre empresas ni se ampliaron permisos ni se
inventaron horas, combustible o resultados de terreno para cerrar pendientes.
Las consultas continúan en sus tickets, incorporando las respuestas recientes.

Las copias descartables se eliminan sólo por nombre y ruta explícitos, bajo el
bloqueo común, comprobando que su base ya no existe y que el filestore activo
queda fuera del objetivo. Se conservan los respaldos, logs y pruebas.

# T247 y T249 — Maestros de colores y calibres

Los adjuntos 3651 y 3653 autorizan `step_packing_fruit_masters` en Desarrollo,
Cerro y QA-Cerro. Se extienden los modelos existentes `step.fruit.color` y
`step.management.fruit.caliber`, conservando sus IDs, empresas y consumidores.

Colores cambia la etiqueta de Código a Código RGB sin convertir sus valores
históricos. Permite relacionar varias especies nativas y un grupo de color
configurable. El catálogo nuevo de grupos responde a la clasificación solicitada;
no copia colores ni reemplaza un maestro existente. Conserva la asignación por
empresas, los permisos de los gestores y las consultas de usuarios internos.

Calibres permite varias especies nativas, un rango de medida libre y peso en
gramos con tres decimales, sin alterar el grupo ni las relaciones que utilizan
Packing, Exportaciones, Productores y Gestión y Costos. El peso no puede ser
negativo ni infinito. Los campos nuevos son opcionales para preservar registros.

No se cargan ejemplos ni se clasifican automáticamente los registros reales.
Listas y formularios muestran los campos nuevos desde las acciones existentes.
Grupos de color se configura en Configuraciones → Fruta de Packing y Exportaciones.

T248 no tiene adjunto. La respuesta del usuario en este chat pide replicar el
maestro Studio si corresponde, aprovechando lo migrado a código. El maestro
que abre Packing es `step.packing.caliber.group`, ya definido en `step_packing`,
con especie, rango de calibre y rango de peso. Verificar su formulario, menú,
creación y modificación en copia antes de acreditar que cubre esa instrucción.
No sustituirlo ni fusionarlo con `step.management.caliber.group` sin una definición
de equivalencia que preserve ambos conjuntos y sus referencias.

Certificar el mismo paquete en copias frescas de los tres destinos. Comprobar
edición, relaciones múltiples, aislamiento, permisos y formularios, además de
la preservación completa de columnas y relaciones previas. Publicar primero
Desarrollo con respaldo, bloqueo compartido y comprobación de versiones y
concurrencia. Mantener los datos de capacitación y el aislamiento de QA-Cerro.

## Entrega verificada — 28 de noviembre de 2026

Publicado `step_packing_fruit_masters` 18.0.1.0.0 en los tres destinos con el
mismo paquete del commit `79aa33e6526fdc540c6de9aa408cd482f4373bfc`, SHA-256
`0bf86cca35aa4b2e7322e060a4bf62244416ac60d694b9cda03b27cf342d0bdc`.
Cada copia fresca `t247_v4` aprobó siete pruebas nativas: 21 ejecuciones.
Incluyen edición sin superusuario, especies múltiples, conservación de IDs y
relaciones, peso, permisos y aislamiento. La comprobación de preservación
conservó las columnas y relaciones originales de los destinos.

Se revisaron en navegador las listas y formularios de colores, calibres,
grupos de calibre y grupos de color con un usuario existente de cada destino,
sin guardar registros reales. Desarrollo se publicó y revisó primero.
Se retiraron las tres sesiones temporales. Cerro y QA-Cerro tienen la misma
versión y código del módulo nuevo; QA conserva su neutralización, el bloqueo
de salida y la prohibición de acceder a la base de origen.

T248 quedó cubierto con el maestro propio existente `step.packing.caliber.group`,
de `step_packing` 18.0.1.1.0. Su versión instalada y de manifiesto coinciden
en los tres destinos, así como los archivos efectivos del modelo y formulario.
Se probó su alta y edición en las copias y se abrió su acceso real en los tres
destinos. No fue necesario recrear una tabla ni trasladar datos de Studio.

Los tres respaldos finales se decodificaron por completo. Están en
`/opt/steps_backups/`:

| Destino | Respaldo |
| --- | --- |
| Desarrollo | `management_development_20261128T220932Z` |
| QA-Cerro | `management_qa-cerro_20261128T221726Z` |
| Cerro | `management_cerro_20261128T222055Z` |

T247, T248 y T249 quedaron en Solved con notas internas 10729, 10730 y 10732,
respectivamente. Se volvió a leer su etapa y el HTML guardado; no se generaron
correos ni notificaciones nuevas. La evidencia privada está en
`~/.codex/local-artifacts/tickets-weekend-20261128/delivery/` y su recopilación
remota en `/opt/steps-validation/t247-release-final/delivery/`.
Las tres copias de ensayos fallidos de esta tarea se retiraron después de
decodificar sus volcados originales; se conservaron esos volcados y sus logs.
Las copias finales y los respaldos de publicación permanecen disponibles.

La automatización existente «Revisión de tickets Odoo» quedó activa los siete
días, incluidos sábados y domingos, a las 09:00, 11:00, 13:00, 15:00 y 17:00
de America/Santiago. Conserva su modelo, esfuerzo, orden de prioridad,
restricciones operativas y configuración de destino. Se verificó la regla
guardada después de actualizarla mediante la herramienta de programación.

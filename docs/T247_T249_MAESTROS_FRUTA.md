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

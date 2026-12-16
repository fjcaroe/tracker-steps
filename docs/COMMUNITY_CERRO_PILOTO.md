# Piloto Community de Cerro El Plomo

## Copia histórica para revisión

La revisión parte del perfil de Cerro del 27 de noviembre de 2026. Se
restauró el respaldo U44M y se reprodujeron los proveedores de conceptos de
pago, traslados, informes de Packing, recepción, seguimiento de cobros y ficha
de recepción hasta llegar a 194 módulos con licencias libres. Se usaron las
fuentes certificadas en `1cf958f40e2155f32b60b4de537d35f190809a71` y el núcleo
Community `4b4efe68291d6def5bb7d2e1f2b829e0cda577d4`.

El ensayo reprodujo el recibo original
`c5efbd5fd72d2a9954dc56ccc9cf1245d99a2e16812be0af03c5fec21b1047e9`.
Coincidieron las 23 rutas y las lecturas completas de sus formularios.
La recepción de fruta aprobó el ingreso de 612 kg y la preparación de la
devolución de 180 envases. La ficha de recepción expuso 211 campos y 21
acciones. Quedan 13 acciones por recuperar, incluidas la corrección y
reversión de recepciones, operaciones de Calidad y guías ante el SII.
El 16 de diciembre de 2026 se comprobó en el servicio activo el inicio de
sesión, la visibilidad del menú, la carga del formulario y la lectura de una
recepción histórica con el perfil existente de Inventario. Se retiró la
sesión temporal de verificación.

`tools/community/launch_cerro_historical_preview.py` comprueba los archivos
de entrada, restaura la base y sus 677 objetos de filestore, verifica el
inventario Community y neutraliza la copia. El Odoo de revisión utiliza su
propio PostgreSQL por socket, filestore, proveedores y espacio de red. El
proxy escucha solamente en el loopback del servidor. Usar las cuentas
autorizadas de la copia.

```console
ssh -N -L 8156:127.0.0.1:8156 odoo-new
```

Abrir [Cerro Community](http://127.0.0.1:8156/web/login). La instancia se
gestiona con `steps-cerro-community-preview.service`,
`steps-cerro-community-preview-db.service` y
`steps-cerro-community-preview-review.socket`. Los archivos de revisión y
recibos privados están en `/srv/odoo-data/cerro-community-qa`. La revisión
usa el túnel SSH.

## Copia fresca para certificar la conversión

El respaldo coherente del 16 de diciembre de 2026 se tomó en modo de solo
lectura bajo el bloqueo compartido y se restauró en otro PostgreSQL privado.
Se verificaron sus 1.583 referencias de adjuntos y los 721 archivos físicos.
La base tiene 425 módulos instalados, incluidos 140 OEEL-1 y uno OPL-1.
Su grafo instalado muestra 120 módulos Steps con al menos una dependencia
de esos proveedores, directa o transitiva.

`tools/community/prepare_cerro_community_source.py` comprueba el sello,
restaura exclusivamente en un clúster sin TCP y guarda el inventario y las
diferencias en `migration-preflight.json`. La siguiente certificación debe
resolver esas dependencias en una derivada nueva del respaldo actual y cotejar
maestros, permisos, históricos, adjuntos y flujos por compañía. Las pruebas de
noviembre acreditan el alcance del perfil histórico. La equivalencia con el
Cerro actual queda pendiente.

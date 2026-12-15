# T335 — Verificación de la reforma del LRE

Revisión del 15 de diciembre de 2026. Destinos solicitados: Desarrollo, SyS y
Cerro El Plomo. No publicar cambios de Nómina sin copia fresca de cada destino,
el mismo paquete, respaldo, bloqueo compartido y verificación de la descarga.

El [suplemento oficial de diciembre de 2026](https://www.dt.gob.cl/portal/1626/articles-119843_recurso_4.pdf),
anexo desde la página 75 del PDF, identifica 1122, 1123, 1124, 4158, 4159 y
4160. Distingue la base durante licencia, la incorporación al Seguro Social y
los aportes del empleador. El SIS conserva su código 4155 y se suma una sola
vez en 5410. La fecha de incorporación conserva los antecedentes originales;
no se sustituye automáticamente por el inicio del contrato vigente.

La [ficha de la DT](https://www.dt.gob.cl/portal/1626/w3-article-119843.html)
exige conservar los encabezados y la estructura oficial del archivo. El
generador Simple Digital instalado todavía entrega la estructura anterior.
En Desarrollo no se encontraron campos explícitos para la condición 1123 ni
la fecha original 1124. La documentación pública consultada no contiene la
plantilla CSV nueva descargable sin entrar al perfil del empleador de Mi DT.
La respuesta humana 11584 confirma que la plantilla se actualizará el
16-12-2026 en el portal de la DT. Al 15-12 no corresponde reiterar la solicitud
de descarga ni tratar esa disponibilidad futura como una respuesta faltante.

`tools/payroll/check_lre_reform.py` contrasta una exportación privada con esa
plantilla real de solo encabezados. Comprueba su orden, los seis códigos,
enteros de hasta diez dígitos, datos de incorporación presentes y la suma de
aportes. No declara ante la DT, modifica liquidaciones ni certifica la fórmula
de cada aporte. No imprime RUT, nombres ni importes de las filas.

```powershell
python tools/payroll/check_lre_reform.py --template C:\ruta-privada\plantilla.csv --export C:\ruta-privada\libro.csv
```

Queda pendiente incorporar la plantilla efectiva y los antecedentes de
afiliación, implementar el adaptador y certificar casos con y sin licencia en
los tres destinos. El ticket permanece abierto. Las liquidaciones y los
exportadores activos se conservan.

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

## Plantilla efectiva recibida el 25 de diciembre de 2026

Adjunto 3985 y mensaje 11956. El archivo contiene 153 encabezados, con los seis
campos nuevos en las posiciones 42–44 y 136–138 (numeración desde uno). Incluye
una fila de ejemplo con cero en esos seis campos y las restantes celdas vacías.
El verificador reconoce únicamente esa fila de plantilla y compara el orden
literal de los encabezados. `--template` sin `--export` valida el formato de
referencia; con `--export` valida los registros producidos. El cero de ejemplo
no constituye condición de afiliación de un trabajador. El suplemento de la DT
identifica el catálogo del 1123 como Si/No.

Se cuenta con la plantilla. Sigue pendiente identificar la fuente de la
condición y fecha original de incorporación previsional por trabajador para
1123/1124. No se ha publicado un exportador nuevo ni certificado su cálculo.

## Implementación del 25 de diciembre de 2026

La respuesta 11963 y los adjuntos 3990 y 3991 definen la hoja SSP del
contrato. En Nómina → Contratos → SSP, seleccionar SI o NO. Si corresponde
SI, Fecha SSP propone la fecha original ya registrada para el trabajador en
la empresa, o la fecha de inicio del contrato con mínimo 01-08-2025. Debe
contrastarse con el antecedente original. La fecha es obligatoria al marcar
SI. Los contratos existentes conservan su condición pendiente de registrar
hasta que Nómina complete el dato respaldado.

El acceso habitual Libro de Remuneraciones y el de Steps utilizan el mismo
asistente de exportación corporativa. El CSV pasa a 153 columnas con los
encabezados literales de la plantilla 3985. Se separan las reglas originales
SIS, RENT_PROT, EXP_VIDA y AFP_EMP de los agregados históricos del proveedor
y se recalcula 5410 sin duplicaciones. La base RIMA proviene de Previred,
con distribución proporcional del tope imponible en licencia médica. El
asistente exige la condición SSP y la fecha original cuando proceden.

Paquete `step_hr_lre_reform` 18.0.1.0.0 de `496ccca3` (SHA-256
`e48013c84b663724d6c5e566eab4383d001bdd182679916490cd625c4ff63d7a`).
Herramientas de certificación `8365e588`, mismo addon. Cuatro pruebas Odoo
por copia, verificación de ambos menús, formulario de contrato, formulario
del libro y descarga HTTP del CSV real. Desarrollo exportó dos registros
(153 columnas), SyS uno con licencia médica y Cerro uno de un fixture
sintético privado, porque no hay liquidaciones cerradas desde agosto de
2025 en esa base. La primera prueba de SyS aprobó las cuatro pruebas pero
mantuvo el archivo de bitácora de origen; se repitió con una copia y
bitácora nuevas.

Publicado el 25-12-2026 en Desarrollo, SyS y Cerro El Plomo con los respaldos
y controles del mismo paquete certificado. Recibos privados debajo de
`/srv/odoo-data/managed-ticket-artifacts/t335-lre-reform/`: `nursery-dev_ds496ccca3`,
`nursery-dev_sy496ccca3` y `nursery-dev_ce496ccca3`. Servicios activos y versión,
menús y formularios verificados en los tres destinos. Para emitir una
declaración de un período real, completar los antecedentes SSP originales
de los contratos elegibles.

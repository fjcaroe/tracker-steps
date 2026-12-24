# Acciones del piloto de Cerro en QA

Esta rama prepara un candidato para la copia Community neutralizada del 23 de diciembre de 2026.
El servidor y el alcance actual deben verificarse antes de publicar. La base de capacitación
QA-CERROELPLOMO, Desarrollo, producción y el piloto histórico del puerto 8156 quedan fuera.

## Alcance del candidato

El formulario histórico de recepción tenía 21 de 34 acciones. Se recuperaron los nombres
de las 13 restantes y se cotejaron otros cinco nombres de vistas de Contabilidad y Contratos
con el respaldo local. Las cinco últimas asignaciones son provisionales. Comparar con el
inventario de la conversión del día 23 antes de aceptar la cobertura.

| Área | Acciones | Comportamiento de la prueba |
| --- | ---: | --- |
| Despacho | 1 | Borrador interno sobre la operación de salida o traslado. Se conservan los documentos existentes. |
| Guía electrónica | 6 | Crear, confirmar, reabrir, simular envío, verificar integridad local e imprimir PDF marcado. Sin conexión al SII, sin CAF y sin modificar estados fiscales. |
| Calidad | 4 | Control manual por operación, registro de alerta y consulta de controles y alertas. Los planes de muestreo, medición y controles específicos de producto siguen bloqueados. |
| Fruta | 2 | Asistentes de reclasificación y devolución con la lógica de stock de Steps y controles sobre vínculos históricos. |
| Facturación y pago | 3 | Guías por factura, revisión de las OT del borrador y selección de facturas pendientes de pago. La revisión no traslada saldos ni genera una proforma. |
| Contratos | 2 | Consulta de documentos emitidos y confirmación de parámetros de nómina por el perfil responsable. |

## Preparación

1. Verificar en el servidor la identidad de la copia aislada y el servicio que escucha en el
   puerto 8157. Comprobar que PostgreSQL solo escucha por socket y que la base está
   neutralizada. Conservar la configuración y las cuentas originales. No habilitar correos,
   servicios fiscales, tareas programadas ni acceso de red en el proceso de ensayo.
2. En la consola Odoo de la copia, cargar `tools/community/probe_cerro_qa_actions.py`
   antes de instalar. Guardar el resultado fuera del repositorio. El inventario solo
   inspecciona las vistas de origen identificadas. Revisar también el informe original
   de la migración, incluidos sus modelos y métodos. Si hay diferencias, corregir primero
   el candidato. No reactivar en bloque las vistas o menús archivados.
3. Ejecutar las pruebas locales y construir con una copia privada de los complementos
   del piloto. El constructor escribe en un directorio nuevo fuera del repositorio.
   Sin `--runtime` produce una vista previa incompleta para las pruebas locales.

```sh
python tools/community/test_cerro_qa_actions.py
python tools/community/build_cerro_qa_actions.py --runtime "$COPIA_ADDONS" --output "$OVERLAY_NUEVO"
```

El paquete combina las fuentes libres de Steps de corrección, reversión, pagos y revisión
de nómina con las adaptaciones de esta rama. Conserva los permisos, los identificadores
privados de escritura de Recepción y los controles de inventario existentes. Verificar los
archivos de `qa-package.json` antes y después de trasladarlo. La extensión de Recepción
solo permite validar con Calidad si el proveedor está presente y los controles requeridos
están aprobados.

## Ensayo y publicación

Bajo el bloqueo habitual, asegurar respaldo restaurable de base, filestore, proveedores y
configuración. Trabajar primero en una derivada desechable `qa_community_rehearsal`
del piloto actual, con PostgreSQL privado, red aislada y filestore propio. Anteponer el
directorio generado en el camino de complementos de esa derivada. Instalar solo
`step_cerro_qa_actions` y repetir su actualización en la copia. Comprobar la procedencia
de los módulos, la ausencia de dependencias propietarias y el inventario de permisos.

Ejecutar en la consola de esa derivada los dos programas siguientes por separado.

- `tools/community/probe_cerro_qa_actions.py` comprueba métodos y formularios con usuarios
  internos por compañía. Investigar toda vista ausente, error o botón sin cobertura.
- `tools/community/rehearse_cerro_qa_actions.py` ensaya los casos con registros visibles
  y revierte cada prueba. Informa casos sin muestra o permisos suficientes. Las secuencias
  de PostgreSQL pueden avanzar incluso con rollback, de ahí el uso de la derivada desechable.

Completar en la derivada la reclasificación de una tarja intacta, la devolución con
borrador, las negativas por usos posteriores, la impresión PDF y la selección de saldos
con un pago de prueba. Cotejar existencias, lotes, propietario, históricos y restricciones
entre compañías. El ensayo automático solo abre los dos asistentes de fruta.
Conservar la evidencia en privado.

Publicar el mismo paquete en `qa_community` únicamente tras validar el alcance y los
recorridos en la derivada. Reiniciar solo el servicio identificado del piloto. Verificar
el módulo y sus rutas efectivas, repetir el inventario y abrir los formularios del puerto
8157 con un perfil autorizado. Ante un fallo, aislar el servicio y recuperar juntos la
base, filestore, configuración y complementos del respaldo antes de volver a abrirlo.

# Menú de entrada de Steps ERP (T382)

Módulo para Odoo 18 Enterprise. La empresa puede seleccionar en Ajustes →
Empresas, en su formulario, la portada Agrícola, Invernadero o Exportadora y
agrícola. Sin selección se mantiene la portada existente. Las tres agrupaciones
siguen el anexo de T382. Los accesos se obtienen de los menús raíz visibles al
usuario, mediante XML ID. Los menús adicionales visibles quedan en Otras
aplicaciones. Cada enlace selecciona el menú con el servicio nativo de Odoo y
conserva la navegación interna y los paneles iniciales de los módulos.

Las ilustraciones reutilizan imágenes propias del repositorio. Agricultura y
Exportadora y agrícola comparten la portada agrícola. Invernadero tiene una
portada específica.

## Estado de revisión

Las pruebas de agrupación funcionan sin servidor con
`node --test step_erp_navigation/tests/test_groups.mjs`. Se debe instalar y
certificar en una copia fresca de Desarrollo con el overlay privado antes de
activar perfiles en el ambiente QA. La comprobación debe incluir inicio,
empresa activa, permisos de un operador, apertura de módulos y retorno a la
portada, cambio de empresa, dispositivos estrechos y conservación de los menús
adicionales. Destino de revisión propuesto: Desarrollo. Cualquier promoción
posterior requiere la certificación del paquete en copia del destino.

"""T384: complete the season of legacy fruit tags in Cerro El Plomo."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version or not (cr.dbname == 'CERRO_EL_PLOMO' or cr.dbname.startswith('MANAGEMENT_QA_CERRO_')):
        return
    cr.execute("SELECT id FROM step_temporada WHERE name = %s AND code = %s", ['T2627', '2627'])
    seasons = cr.fetchall()
    if len(seasons) != 1:
        raise ValueError('T384: el maestro T2627 debe existir una sola vez en Cerro El Plomo.')
    cr.execute("""
        UPDATE stock_quant_package
           SET step_export_season_id = %s
         WHERE is_fruit_tag AND step_export_season_id IS NULL
    """, [seasons[0][0]])
    _logger.info('T384: temporada T2627 completada en %s tarjas', cr.rowcount)

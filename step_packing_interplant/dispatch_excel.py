"""Read the customer dispatch workbook without evaluating Excel formulas."""
import math
import unicodedata
from datetime import date, datetime
from io import BytesIO

from openpyxl import load_workbook


HEADERS = (
    'Número packig list', 'Fecha packing list', 'Número embarque', 'Guía despacho',
    'Tipo embarque', 'Recibidor', 'Puerto embarque', 'País destino', 'Puerto destino',
    'Packing', 'Fecha packing', 'Productor', 'Especie', 'Variedad', 'Producto',
    'Embalaje', 'pallet', 'Cajas por pallet', 'Kg por caja', 'Tipo despacho',
    'Razón de traslado', 'Dirección Origen', 'Patente Camión', 'Chofer',
    'Transportista', 'Tramo', 'Folio tarja', 'Cantidad cajas', 'Kilos reales',
)


def normalized(value):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', str(value or ''))
                            if not unicodedata.combining(c)).casefold().split())


def text(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip() if value is not None else ''


def positive(value, column, row):
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise ValueError(f'Fila {row}: indique {column} como número; recalcule el Excel si es fórmula.') from None
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f'Fila {row}: {column} debe ser positivo.')
    return result


def read_date(value, row, label):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value:
        for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
            try:
                return datetime.strptime(text(value), fmt).date()
            except ValueError:
                continue
        raise ValueError(f'Fila {row}: fecha inválida en {label}.')
    return None


def read_groups(data):
    """Return document groups, carrying headers down only within a document."""
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    expected = [normalized(value).replace('packig', 'packing') for value in HEADERS]
    groups = {}
    seen_tags = set()
    header = False
    current = None
    try:
        for row_num, values in enumerate(workbook.worksheets[0].iter_rows(max_col=len(HEADERS), values_only=True), 1):
            if not header:
                candidate = [normalized(value).replace('packig', 'packing') for value in values]
                if candidate == expected:
                    header = True
                continue
            if not any(v is not None and v != '' for v in values):
                continue
            folio = text(values[26])
            if not folio:
                raise ValueError(f'Fila {row_num}: falta Folio tarja.')
            identity = tuple(text(values[i]) for i in (0, 2, 3))
            if any(identity):
                if not current or any(v and v != k for v, k in zip(identity, current)):
                    if not all(identity):
                        raise ValueError(f'Fila {row_num}: indique Packing List, embarque y guía de la nueva carga.')
                    current = identity
            if not current:
                raise ValueError(f'Fila {row_num}: faltan Packing List, embarque y guía.')
            if folio in seen_tags:
                raise ValueError(f'Fila {row_num}: tarja repetida {folio}.')
            seen_tags.add(folio)
            group = groups.setdefault(current, {'header': {}, 'rows': [], 'last': {}})
            # Document-level information must be consistent across all rows.
            for i in (1, 4, 5, 6, 7, 8, 9, 19, 20, 21, 22, 23, 24, 25):
                value = read_date(values[i], row_num, HEADERS[i]) if i == 1 else text(values[i])
                if value:
                    previous = group['header'].get(i)
                    if previous and previous != value:
                        raise ValueError(f'Fila {row_num}: {HEADERS[i]} cambia en la misma guía.')
                    group['header'][i] = value
            for i in range(10, 19):
                if values[i] is not None and values[i] != '':
                    group['last'][i] = values[i]
            attributes = dict(group['last'])
            attributes.update({26: folio, 27: positive(values[27], HEADERS[27], row_num),
                               28: positive(values[28], HEADERS[28], row_num)})
            if text(attributes.get(16)) and positive(attributes[16], HEADERS[16], row_num) != 1:
                raise ValueError(f'Fila {row_num}: cada folio de tarja representa un pallet.')
            group['rows'].append((row_num, attributes))
        if not header or not groups:
            raise ValueError('No se encontró el encabezado completo de Packing List y despacho con tarjas.')
        return groups
    finally:
        workbook.close()

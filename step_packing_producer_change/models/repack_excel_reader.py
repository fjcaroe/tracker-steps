"""Workbook layout for repalletizing entire source tags into output pallets."""
from datetime import date, datetime
from io import BytesIO
import math
import unicodedata

from openpyxl import load_workbook


HEADERS = (
    'Folio Repaletizaje', 'Fecha proceso', 'Tipo repaletizaje', 'Packing', 'Línea',
    'Folio Tarja que sale', 'Tipo tarja', 'Productor', 'Producto', 'Embalaje', 'Calibre', 'Cajas', 'Kilo',
    'Folio Tarja que sale', 'Tipo tarja', 'Productor', 'Producto', 'Embalaje', 'Calibre', 'Cajas', 'Kilo',
)


def text(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return '' if value is None else str(value).strip()


def normalized(value):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', text(value))
                            if not unicodedata.combining(c)).casefold().split())


def number(value, row, field):
    if value is None or value == '':
        return None
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise ValueError(f'Fila {row}: {field} debe ser numérico.') from None
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f'Fila {row}: {field} debe ser positivo.')
    return result


def read_date(value, row):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if value:
        for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
            try:
                return datetime.strptime(text(value), fmt).date().isoformat()
            except ValueError:
                continue
        raise ValueError(f'Fila {row}: fecha de proceso inválida.')
    return ''


def read_groups(data):
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    groups = {}
    used_sources = set()
    used_targets = set()
    expected = [normalized(value) for value in HEADERS]
    current = target = None
    header = False
    try:
        for row, cells in enumerate(workbook.worksheets[0].iter_rows(max_col=21, values_only=True), 1):
            if not header:
                candidate = [normalized(value) for value in cells]
                # The provided template repeats "sale" in the target header.
                if candidate[13] in ('folio tarja que entra', 'folio tarja que sale'):
                    candidate[13] = expected[13]
                header = candidate == expected
                continue
            if not any(value is not None and value != '' for value in cells):
                continue
            folio = text(cells[0]) or current
            if not folio:
                raise ValueError(f'Fila {row}: indique folio de repaletizaje.')
            if folio != current:
                current, target = folio, None
            group = groups.setdefault(folio, {'header': {}, 'targets': {}})
            for index in range(1, 5):
                value = read_date(cells[index], row) if index == 1 else text(cells[index])
                if value:
                    if group['header'].get(index, value) != value:
                        raise ValueError(f'Fila {row}: {HEADERS[index]} cambia dentro del folio {folio}.')
                    group['header'][index] = value
            new_target = text(cells[13])
            if new_target:
                if new_target != target and new_target in used_targets:
                    raise ValueError(f'Fila {row}: tarja de entrada repetida {new_target}.')
                target = new_target
                used_targets.add(target)
            if not target:
                raise ValueError(f'Fila {row}: falta el folio de la tarja que entra.')
            destination = group['targets'].setdefault(target, {'attributes': {}, 'sources': []})
            for index in range(14, 21):
                value = (number(cells[index], row, HEADERS[index]) if index >= 19 else text(cells[index]))
                if value is not None and value != '':
                    if destination['attributes'].get(index, value) != value:
                        raise ValueError(f'Fila {row}: {HEADERS[index]} cambia dentro de la tarja {target}.')
                    destination['attributes'][index] = value
            source = text(cells[5])
            if not source or source in used_sources:
                raise ValueError(f'Fila {row}: indique una tarja que sale única y completa.')
            used_sources.add(source)
            attributes = {index: text(cells[index]) for index in range(6, 11)}
            attributes.update({index: number(cells[index], row, HEADERS[index]) for index in (11, 12)})
            destination['sources'].append((row, source, attributes))
        if not header or not groups:
            raise ValueError('No se encontró el encabezado completo ni filas de repaletizaje.')
        if used_sources & used_targets:
            raise ValueError('Una tarja no puede aparecer como origen y destino en la misma carga.')
        return groups
    finally:
        workbook.close()

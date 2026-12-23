"""Read dated observations from the public Banco Central de Chile tables."""
from datetime import date, timedelta
from decimal import Decimal
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from lxml import html
import requests


INDEX = 'https://si3.bcentral.cl/indicadoressiete/secure/Indicadoresdiarios.aspx'
SERIES = {'USD': 'PRE_TCO', 'EUR': 'PRE_EUR', 'UF': 'UF', 'UTM': 'PRE_UTM'}
MONTHS = ('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
          'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre')
CHILEAN_NUMBER = re.compile(r'(?:\d+|\d{1,3}(?:\.\d{3})+),\d{1,6}')


def parse(body):
    if not body or len(body) > 2_000_000:
        raise ValueError('Tamaño inesperado en la publicación del Banco Central.')
    return html.fromstring(body, parser=html.HTMLParser(encoding='utf-8'))


def table_url(index, series):
    known = urlsplit(INDEX)
    matches = set()
    for href in index.xpath('//a/@href'):
        candidate = urlsplit(urljoin(INDEX, href))
        if (candidate.scheme == 'https' and candidate.netloc == known.netloc
                and candidate.path.lower() == '/indicadoressiete/secure/serie.aspx'
                and parse_qs(candidate.query).get('gcode') == [series]):
            matches.add(candidate.geturl())
    if len(matches) != 1:
        raise ValueError('El Banco Central no identifica una serie única para %s.' % series)
    return matches.pop()


def observation(table, currency, day):
    grids = table.xpath('//table[@id="gr"]')
    if len(grids) != 1:
        raise ValueError('No se encontró la tabla del Banco Central para %s.' % currency)
    rows = [
        [' '.join(cell.text_content().split()) for cell in row.xpath('./th|./td')]
        for row in grids[0].xpath('./tr|./tbody/tr|./thead/tr')
    ]
    monthly = currency == 'UTM'
    header = 'año' if monthly else 'día'
    if not rows or tuple(cell.lower() for cell in rows[0]) != (header, *MONTHS):
        raise ValueError('La publicación del Banco Central cambió el formato de %s.' % currency)
    if not monthly:
        years = table.xpath('//select/option[@selected]/text()')
        if [value.strip() for value in years] != [str(day.year)]:
            raise ValueError('La serie diaria del Banco Central no corresponde al año solicitado.')
    row_key = str(day.year if monthly else day.day)
    selected = [row for row in rows[1:] if row and row[0] == row_key]
    if len(selected) != 1 or len(selected[0]) != 13:
        raise ValueError('La fecha no identifica una fila única del Banco Central.')
    value = selected[0][day.month]
    if not value:
        return None
    if not CHILEAN_NUMBER.fullmatch(value):
        raise ValueError('Importe inválido en la publicación del Banco Central para %s.' % currency)
    clp = Decimal(value.replace('.', '').replace(',', '.'))
    if clp <= 0:
        raise ValueError('El Banco Central publicó un importe no positivo para %s.' % currency)
    return (date(day.year, day.month, 1) if monthly else day, clp)


def select_year(table, year, post):
    """Request the required year even when the Bank opens the next year's UF."""
    if table.xpath('//select/option[@selected]/text()') == [str(year)]:
        return table
    forms = table.xpath('//form[.//select[@name="DrDwnFechas"]]')
    if len(forms) != 1:
        raise ValueError('No se encontró el selector de año del Banco Central.')
    form = forms[0]
    if len(form.xpath('.//select[@name="DrDwnFechas"]/option[@value=$year]', year=str(year))) != 1:
        raise ValueError('El Banco Central no ofrece el año solicitado.')
    data = {
        item.get('name'): item.get('value', '')
        for item in form.xpath('.//input[@type="hidden"][@name]')
    }
    data.update(__EVENTTARGET='DrDwnFechas', __EVENTARGUMENT='', DrDwnFechas=str(year))
    return post(data)


def published_rates(currencies, day):
    requested = [currency for currency in SERIES if currency in currencies]
    if not requested:
        return {}
    with requests.Session() as session:
        def read_response(response):
            if response.status_code != 200:
                raise ValueError('El Banco Central devolvió HTTP %d.' % response.status_code)
            return parse(response.content)

        def read(url):
            return read_response(session.get(url, timeout=(5, 15), allow_redirects=False))

        index = read(INDEX)
        values = {}
        for currency in requested:
            url = table_url(index, SERIES[currency])
            initial_table = read(url)
            tables = {}

            def post(data):
                return read_response(session.post(url, data=data, timeout=(5, 15), allow_redirects=False))
            # The USD and EUR cells are blank on non-banking days or until
            # publication. Keep the date attached to the official observation.
            for days_ago in range(7):
                effective = day - timedelta(days=days_ago)
                if currency == 'UTM' and days_ago:
                    break
                if effective.year not in tables:
                    tables[effective.year] = (initial_table if currency == 'UTM' else
                                              select_year(initial_table, effective.year, post))
                result = observation(tables[effective.year], currency, effective)
                if result:
                    values[currency] = result
                    break
            if currency not in values and currency in ('UF', 'UTM'):
                raise ValueError('El Banco Central aún no publicó %s para el período solicitado.' % currency)
        return values

"""Cardio com números quebrados: minutos (12,5) e km (3,25).

Os campos usam step="any" (antes, minutos só aceitava inteiro e km uma
casa, e o navegador barrava o envio); o servidor já aceitava vírgula ou
ponto (services/cardio._numero) e guarda segundos e km com 2 casas.
"""
import re

from tests.integration.test_routes.test_cardio import DATA, _montar, _series_do
from tests.integration.test_routes.test_register_routes import _login


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read()


def test_campos_de_minutos_e_km_aceitam_decimais():
    linha = _ler('templates/register/_linha_exercicio.html')
    tela = _ler('templates/register/registrar_treino.html')
    for html in (linha, tela):
        for campo in re.findall(r'<input[^>]*class="[^"]*cardio-(?:duracao|distancia)[^"]*"[^>]*>', html.replace('\r\n', ' ').replace('\n', ' ')):
            assert 'step="any"' in campo, campo
    cal = _ler('templates/calendar/calendario.html')
    for nome in ('duracao_', 'distancia_'):  # edição do dia pelo calendário
        campo = re.search(r'<input type="number" name="%s\$\{[^>]*>' % nome, cal).group(0)
        assert 'step="any"' in campo, campo
    for id_ in ('cardioModalMin', 'cardioModalKm'):
        campo = re.search(r'<input[^>]*id="%s"[^>]*>' % id_, tela).group(0)
        assert 'step="any"' in campo and 'inputmode="decimal"' in campo


def test_salva_e_reabre_com_decimais(client, app):
    with app.app_context():
        ctx = _montar('cardio_decimal')
    _login(client, 'cardio_decimal')
    client.post('/registrar/registrar-treino', data={
        'treino': str(ctx['treino_id']), 'data': DATA,
        f'duracao_{ctx["esteira"]}': '12,5', f'distancia_{ctx["esteira"]}': '3.25',
    })
    with app.app_context():
        serie = _series_do(ctx['user_id'], base_id=ctx['esteira_id'])[0]
        assert serie.duracao_segundos == 750
        assert float(serie.distancia_km) == 3.25
    html = client.get(f'/registrar/registrar-treino?data={DATA}&treino={ctx["treino_id"]}').get_data(as_text=True)
    assert 'value="12.5"' in html and 'value="3.25"' in html

"""Tempo do cardio em mm:ss e km com números quebrados.

O tempo é digitado e mostrado em mm:ss (static/js/tempo-cardio.js e
services/cardio.formatar_duracao); o servidor guarda segundos. Um número
sozinho continua valendo como minutos (rascunhos e fila offline do
formato antigo). Km segue aceitando decimal (step="any").
"""
import re

from services import cardio
from tests.integration.test_routes.test_cardio import DATA, _montar, _series_do
from tests.integration.test_routes.test_register_routes import _login


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read()


def _uma_linha(html):
    return html.replace('\r\n', ' ').replace('\n', ' ')


def test_campo_de_tempo_e_mmss_e_km_aceita_decimal():
    linha = _uma_linha(_ler('templates/register/_linha_exercicio.html'))
    tela = _uma_linha(_ler('templates/register/registrar_treino.html'))
    for html in (linha, tela):
        for campo in re.findall(r'<input[^>]*class="[^"]*cardio-duracao[^"]*"[^>]*>', html):
            assert 'type="text"' in campo and 'fl-tempo-mmss' in campo and 'placeholder="mm:ss"' in campo, campo
        for campo in re.findall(r'<input[^>]*class="[^"]*cardio-distancia[^"]*"[^>]*>', html):
            assert 'step="any"' in campo, campo
    campo = re.search(r'<input[^>]*id="cardioModalMin"[^>]*>', tela).group(0)
    assert 'fl-tempo-mmss' in campo and 'placeholder="mm:ss"' in campo
    assert 'step="any"' in re.search(r'<input[^>]*id="cardioModalKm"[^>]*>', tela).group(0)
    cal = _uma_linha(_ler('templates/calendar/calendario.html'))  # edição do dia pelo calendário
    campo = re.search(r'<input type="text" name="duracao_\$\{[^>]*>', cal).group(0)
    assert 'fl-tempo-mmss' in campo and "ex.duracao_txt" in campo
    assert 'step="any"' in re.search(r'<input type="number" name="distancia_\$\{[^>]*>', cal).group(0)
    # o script da máscara entra nas duas telas
    assert "static_v('js/tempo-cardio.js')" in tela and "static_v('js/tempo-cardio.js')" in cal
    assert 'Minutos</span>' not in linha and '<span>Minutos</span>' not in cal


def test_leitura_do_campo():
    f = cardio.segundos_do_campo
    assert (f('12:30'), f('1:00:00'), f('00:45'), f('20'), f('12,5')) == (750, 3600, 45, 1200, 750)
    assert (f(''), f(None), f('a:b'), f('1:2:3:4')) == (None, None, None, None)


def test_salva_e_reabre_em_mmss(client, app):
    with app.app_context():
        ctx = _montar('cardio_mmss')
    _login(client, 'cardio_mmss')
    client.post('/registrar/registrar-treino', data={
        'treino': str(ctx['treino_id']), 'data': DATA,
        f'duracao_{ctx["esteira"]}': '12:31', f'distancia_{ctx["esteira"]}': '3.25',
    })
    with app.app_context():
        serie = _series_do(ctx['user_id'], base_id=ctx['esteira_id'])[0]
        assert serie.duracao_segundos == 751          # segundos exatos
        assert float(serie.distancia_km) == 3.25
    html = client.get(f'/registrar/registrar-treino?data={DATA}&treino={ctx["treino_id"]}').get_data(as_text=True)
    assert 'value="12:31"' in html and 'value="3.25"' in html


def test_numero_sozinho_continua_valendo_minutos(client, app):
    with app.app_context():
        ctx = _montar('cardio_mmss_antigo')
    _login(client, 'cardio_mmss_antigo')
    client.post('/registrar/registrar-treino', data={
        'treino': str(ctx['treino_id']), 'data': DATA, f'duracao_{ctx["esteira"]}': '12,5'})
    with app.app_context():
        assert _series_do(ctx['user_id'], base_id=ctx['esteira_id'])[0].duracao_segundos == 750


def test_resumo_e_whatsapp_em_mmss():
    tela = _ler('templates/register/registrar_treino.html')
    assert "cardioEl.textContent = FitLogTempoCardio.texto(cardioMin * 60) || '00:00';" in tela
    assert "`• ${ex.nome}: ${ex.minutos}${ex.km !== '' ? ` · ${ex.km} km` : ''}`" in tela
    js = _ler('static/js/tempo-cardio.js')
    assert 'window.FitLogTempoCardio' in js and "classList.contains('fl-tempo-mmss')" in js


def test_cancelar_edicao_quebra_linha():
    tela = _ler('templates/register/registrar_treino.html')
    assert ("'As alterações feitas agora serão descartadas.<br>O treino salvo continua como estava.'") in tela


def test_tempo_de_treino_no_calendario_em_hhmmss():
    cal = _ler('templates/calendar/calendario.html')
    bloco = cal.split('function formatarDuracaoTreino(segundosTotais) {')[1].split('\n    }')[0]
    assert 'return `${pad(horas)}:${pad(minutos)}:${pad(segundos)}`;' in bloco

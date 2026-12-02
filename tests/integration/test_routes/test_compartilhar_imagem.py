"""Rota das imagens de compartilhar: POST /compartilhar/imagem/<tipo>."""
from unittest import mock

from services import arte_compartilhar as A


def test_precisa_de_login(client):
    resposta = client.post('/compartilhar/imagem/cardio', json={})
    assert resposta.status_code in (302, 401)


def test_tipo_desconhecido(auth_client):
    assert auth_client.post('/compartilhar/imagem/outro', json={}).status_code == 404


def test_corpo_grande_demais(auth_client):
    resposta = auth_client.post('/compartilhar/imagem/mapa', data='x' * (700 * 1024 + 1), content_type='application/json')
    assert resposta.status_code == 413


def test_devolve_png_sem_cache_e_com_tema_validado(auth_client):
    with mock.patch.object(A, 'gerar_png', return_value=b'\x89PNG') as gerar:
        resposta = auth_client.post('/compartilhar/imagem/cardio?tema=hack', json={'minutos': '30'})
    assert resposta.status_code == 200
    assert resposta.mimetype == 'image/png' and resposta.data == b'\x89PNG'
    assert resposta.headers['Cache-Control'] == 'no-store'
    tipo, dados, tema = gerar.call_args.args
    assert (tipo, dados, tema) == ('cardio', {'minutos': '30'}, A.TEMA_PADRAO)


def test_servico_fora_do_ar_responde_503(auth_client):
    with mock.patch.object(A, 'gerar_png', side_effect=A.ArteIndisponivel('fora')):
        resposta = auth_client.post('/compartilhar/imagem/calendario?tema=tech', json={})
    assert resposta.status_code == 503
    assert 'Tenta de novo' in resposta.get_json()['erro']


def test_telas_usam_o_novo_compartilhar():
    js = open('static/js/fitlog-share.js', encoding='utf-8').read()
    assert "'/compartilhar/imagem/'" in js and 'getContext' not in js       # nada de desenho no canvas
    for tema in ('rock', 'tech', 'claro'):
        assert f"['{tema}'," in js
    est = open('templates/aluno/estatisticas.html', encoding='utf-8').read()
    assert 'graficoEvolucaoParaImagem' not in est
    assert 'barras: g.barras.map(ds => ({ rotulo: ds.label, valores: (ds.valoresReais || ds.data).map(Number) }))' in est

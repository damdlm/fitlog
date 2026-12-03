"""Rotas das imagens de compartilhar: POST /compartilhar/arte/<tipo> (HTML que
o navegador desenha) e /compartilhar/imagem/<tipo> (PNG pelo serviço)."""
from unittest import mock

from services import arte_compartilhar as A


import pytest


@pytest.mark.parametrize('rota', ['arte', 'imagem'])
def test_precisa_de_login(client, rota):
    resposta = client.post(f'/compartilhar/{rota}/cardio', json={})
    assert resposta.status_code in (302, 401)


@pytest.mark.parametrize('rota', ['arte', 'imagem'])
def test_tipo_desconhecido(auth_client, rota):
    assert auth_client.post(f'/compartilhar/{rota}/outro', json={}).status_code == 404


@pytest.mark.parametrize('rota', ['arte', 'imagem'])
def test_corpo_grande_demais(auth_client, rota):
    resposta = auth_client.post(f'/compartilhar/{rota}/mapa', data='x' * (700 * 1024 + 1), content_type='application/json')
    assert resposta.status_code == 413


def test_arte_em_html_para_o_navegador_desenhar(auth_client):
    resposta = auth_client.post('/compartilhar/arte/cardio?tema=tech', json={'minutos': '30', 'nomeUsuario': '<b>Ana</b>'})
    assert resposta.status_code == 200 and resposta.mimetype == 'text/html'
    assert resposta.headers['Cache-Control'] == 'no-store'
    html = resposta.get_data(as_text=True)
    assert 'class="arte tech"' in html and 'Cardio · &lt;b&gt;Ana&lt;/b&gt;' in html
    # fundo, logo, fontes e SnapDOM pelo próprio site (cache do navegador), sem worker de blob:
    for caminho in ('/static/img/compartilhar/fundo-tech.webp', '/static/img/compartilhar/logob.webp',
                    '/static/vendor/inter/inter-latin-wght-normal.woff2', '/static/vendor/dejavu-mono/DejaVuSansMono-latin.woff2',
                    '/static/vendor/snapdom/snapdom.js'):
        assert caminho in html, caminho
    assert 'window.Worker = undefined;' in html and 'data:image/webp' not in html
    assert '/static/img/compartilhar/logo.webp' not in html          # Tech usa a logo de fundo escuro


def test_arte_tema_invalido_cai_no_padrao(auth_client):
    html = auth_client.post('/compartilhar/arte/calendario?tema=hack', json={}).get_data(as_text=True)
    assert f'class="arte {A.TEMA_PADRAO}"' in html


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
    assert "'/compartilhar/arte/'" in js and 'getContext' not in js         # nada de desenho no canvas
    assert 'win.snapdom(arte, opcoes)' in js and 'quadro.srcdoc = html;' in js
    for tema in ('rock', 'tech', 'claro'):
        assert f"['{tema}'," in js
    est = open('templates/aluno/estatisticas.html', encoding='utf-8').read()
    assert 'graficoEvolucaoParaImagem' not in est
    assert 'barras: g.barras.map(ds => ({ rotulo: ds.label, valores: (ds.valoresReais || ds.data).map(Number) }))' in est


def test_script_de_compartilhar_lista_arquivos_para_baixar_antes(auth_client):
    """As telas incluem compartilhar/_script.html: o fitlog-share.js baixa antes
    (página parada) os mesmos arquivos que a arte usa."""
    html = auth_client.get('/calendar/calendario').get_data(as_text=True)
    assert '/static/js/fitlog-share.js' in html and 'data-recursos="' in html
    for caminho in ('/static/vendor/snapdom/snapdom.js', '/static/img/compartilhar/logo.webp', '/static/img/compartilhar/logob.webp',
                    '/static/img/compartilhar/fundo-rock.webp', '/static/img/compartilhar/fundo-claro.webp'):
        assert caminho in html, caminho

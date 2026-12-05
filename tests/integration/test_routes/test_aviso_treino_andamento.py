"""Aviso no "Editar treino" quando o treino está com registro em andamento
(minimizado): remover exercícios descarta o que já foi lançado neles."""
from tests.integration.test_routes.test_observacao_exercicio_treino import (
    _criar_usuario, _login, _montar_versao_com_treino_e_exercicio,
)

TEXTO = 'Há um treino em andamento; remover exercícios descarta o que já foi lançado neles.'


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read()


def test_aviso_vem_escondido_no_modal(client, app):
    with app.app_context():
        user = _criar_usuario('aviso_andamento')
        _montar_versao_com_treino_e_exercicio(user)
    _login(client, 'aviso_andamento')
    html = client.get('/aluno/cadastrar-treinos').get_data(as_text=True)
    assert '<div class="etv-aviso-andamento" id="ctAvisoAndamento" role="alert" hidden>' in html
    assert TEXTO in html


def test_aparece_so_para_o_treino_em_andamento():
    js = _ler('static/js/cadastrar-treinos.js')
    bloco = js.split("const avisoAndamento = document.getElementById('ctAvisoAndamento');")[1].split('\n        }\n')[0]
    assert 'window.FitLogTreinoMinimizado.estado()' in bloco
    assert 'String(emAndamento.treino) === String(treinoVersaoId)' in bloco
    assert '!modoAdicionar' in bloco


def test_estilo_do_aviso():
    css = _ler('static/css/editar-treino-versao.css')
    assert '.etv-aviso-andamento {' in css and '.etv-aviso-andamento[hidden] { display: none; }' in css
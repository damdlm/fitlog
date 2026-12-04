"""Minimizar o treino em andamento.

O topo do modo treino troca o "Cancelar" por "Minimizar" (o treino segue
no aparelho pelo auto-save); "Cancelar treino" vai para o fim da lista; e
as outras telas mostram a barra "Treino em andamento" para voltar
(static/js/treino-minimizado.js).
"""
import re
from datetime import timedelta

from services.estatistica_service import EstatisticaService
from tests.integration.test_routes.test_register_routes import (
    _criar_usuario, _login, _montar_versao_com_treino_e_exercicio,
)


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


def _tela_do_treino(client, app, nome):
    with app.app_context():
        user = _criar_usuario(nome)
        _, treino_id, _ = _montar_versao_com_treino_e_exercicio(
            user.id, EstatisticaService.hoje_brasil() - timedelta(days=30))
    _login(client, nome)
    return client.get(f'/registrar/registrar-treino?treino={treino_id}').get_data(as_text=True)


class TestTelaDoTreino:
    def test_topo_tem_minimizar_e_nao_cancelar(self, client, app):
        html = _tela_do_treino(client, app, 'min_topo')
        barra = html.split('id="top-save-bar"')[1].split('</div>\n    </div>')[0]
        assert 'id="btnMinimizarTreino"' in barra and 'bi-chevron-down' in barra
        assert 'btnCancelarTreino' not in barra

    def test_cancelar_fica_no_fim_da_lista(self, client, app):
        html = _tela_do_treino(client, app, 'min_fim')
        form = html.split('id="registroForm"')[1].split('</form>')[0]
        assert form.count('id="btnCancelarTreino"') == 1
        # depois do resumo, por último no formulário
        assert form.index('resumo-treino-box') < form.index('id="btnCancelarTreino"')
        assert 'Descarta o que foi registrado hoje' in form

    def test_barra_nao_aparece_na_propria_tela_mas_o_script_carrega(self, client, app):
        html = _tela_do_treino(client, app, 'min_script')
        assert re.search(r'js/treino-minimizado\.js[^"]*" data-registrar="/registrar/registrar-treino"', html)
        assert 'css/treino-minimizado.css' in html


class TestScripts:
    def test_menu_minimiza_em_vez_de_perguntar(self):
        tpl = _ler('templates/register/registrar_treino.html')
        gancho = tpl.split('window.FitLogBeforeNavigate = function')[1].split('};')[0]
        assert 'FitLogMinimizarTreino()' in gancho and 'return true' in gancho
        assert 'FitLogConfirmarSaidaTreino' not in gancho
        # ao minimizar, o aviso nativo de saída não aparece
        assert "emAndamento() && !window.FitLogTreinoState.minimizando()" in tpl

    def test_auto_save_guarda_o_que_a_barra_precisa(self):
        tpl = _ler('templates/register/registrar_treino.html')
        estado = tpl.split('function coletarEstado()')[1].split('};\n    }')[0]
        for campo in ('userId:', 'url:', 'rotulo:', 'totalExercicios:'):
            assert campo in estado
        # rascunho de outra conta (aparelho compartilhado) não vale
        assert 'estado.userId !== usuarioAtual()' in tpl

    def test_outro_treino_volta_para_o_que_esta_em_andamento(self):
        tpl = _ler('templates/register/registrar_treino.html')
        assert 'window.FitLogTreinoMinimizado.voltar(estado)' in tpl

    def test_barra_usa_o_mesmo_rascunho_do_registrar(self):
        js = _ler('static/js/treino-minimizado.js')
        tpl = _ler('templates/register/registrar_treino.html')
        assert "STORAGE_KEY = 'fitlog:treinoEmAndamento:v1'" in tpl
        assert "STORAGE_KEY = 'fitlog:treinoEmAndamento:v1'" in js
        assert 'VALIDADE_MS = 6 * 60 * 60 * 1000' in js and 'VALIDADE_MS = 6 * 60 * 60 * 1000' in tpl
        # guarda contra vai e volta quando o treino deixou de existir
        assert 'GUARDA_MS' in js and 'descartar()' in js


class TestBase:
    def test_deslogado_sem_barra(self, client):
        html = client.get('/').get_data(as_text=True)
        assert 'treino-minimizado.js' not in html

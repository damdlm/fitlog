"""Abrir um treino já registrado na data: a tela pergunta se é para editar
("Este treino já foi realizado hoje. Deseja editar?") e, em "Editar
treino", abre o modo treino com os valores do dia e o tempo salvo parado
no topo (FitLogCronoTreino.editar em registrar_treino.html).
"""
from datetime import datetime, timedelta

from models import db, HistoricoTreino, RegistroTreino
from services.estatistica_service import EstatisticaService
from tests.integration.test_routes.test_register_routes import (
    _criar_usuario, _login, _montar_versao_com_treino_e_exercicio,
)


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


def _cenario(app, nome, dias_atras, tempo=3125):
    with app.app_context():
        user = _criar_usuario(nome)
        hoje = EstatisticaService.hoje_brasil()
        versao, treino_id, ex = _montar_versao_com_treino_e_exercicio(user.id, hoje - timedelta(days=30))
        dia = hoje - timedelta(days=dias_atras)
        r = RegistroTreino(treino_versao_id=treino_id, versao_id=versao.id, periodo='p', semana=1,
                           exercicio_usuario_id=ex.id, user_id=user.id,
                           data_registro=datetime(dia.year, dia.month, dia.day))
        db.session.add(r)
        db.session.flush()
        for ordem in range(3):
            db.session.add(HistoricoTreino(registro_id=r.id, carga=40, repeticoes=10, ordem=ordem, tempo_treino=tempo))
        db.session.commit()
        return treino_id, dia


class TestAlertaDeEdicao:
    def test_treino_de_hoje_pergunta_se_quer_editar(self, client, app):
        treino, dia = _cenario(app, 'edit_hoje', 0)
        _login(client, 'edit_hoje')
        html = client.get(f'/registrar/registrar-treino?treino={treino}&data={dia.isoformat()}').get_data(as_text=True)
        assert 'id="preInicioEdicao"' in html
        assert 'Treino realizado hoje!' in html and 'Deseja editar?' in html
        assert 'data-tempo-salvo="3125"' in html
        assert 'id="preInicioBtnEditar"' in html and 'id="preInicioBtnVoltar"' in html
        assert 'data-tem-hoje="1"' in html and 'value="40' in html

    def test_outra_data_mostra_a_data(self, client, app):
        treino, dia = _cenario(app, 'edit_ontem', 2, tempo=4000)
        _login(client, 'edit_ontem')
        html = client.get(f'/registrar/registrar-treino?treino={treino}&data={dia.isoformat()}').get_data(as_text=True)
        assert f'Treino realizado em {dia.strftime("%d/%m")}!' in html

    def test_sem_registro_no_dia_nao_pergunta(self, client, app):
        treino, dia = _cenario(app, 'edit_novo', 3)
        _login(client, 'edit_novo')
        hoje = EstatisticaService.hoje_brasil()
        html = client.get(f'/registrar/registrar-treino?treino={treino}&data={hoje.isoformat()}').get_data(as_text=True)
        assert 'id="preInicioEdicao"' not in html


class TestModoEdicao:
    def test_cronometro_parado_e_rascunho_guarda_a_edicao(self):
        tpl = _ler('templates/register/registrar_treino.html')
        editar = tpl.split('editar: function (segundosSalvos) {')[1].split('\n        },')[0]
        assert 'rodando = false' in editar and 'is-editavel' in editar
        assert 'revelarExercicios()' in editar
        # o tempo parado pode ser corrigido (botão e o próprio relógio)
        assert 'function abrirEditorTempo()' in tpl and 'if (emEdicaoTempo()) {' in tpl
        assert 'total < 60 || total > 6 * 3600' in tpl
        # hh : mm : ss em três partes tocáveis; 2 dígitos passam para a próxima
        assert tpl.count("seg('h', 'Horas')") == 1 and "seg('m', 'Minutos')" in tpl and "seg('s', 'Segundos')" in tpl
        assert 'if (campo.value.length === 2 && partes[i + 1]) partes[i + 1].focus();' in tpl
        # Cancelar treino vira Cancelar edição (o treino salvo não muda)
        assert 'Cancelar edição' in editar and 'Continuar editando' in editar
        assert "window.FitLogCronoTreino.editar(segundos)" in tpl
        assert 'edicao: !!(crono && crono.emEdicao && crono.emEdicao())' in tpl
        assert 'if (estado.edicao && typeof crono.editar ===' in tpl
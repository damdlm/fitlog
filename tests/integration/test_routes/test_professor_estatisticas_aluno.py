"""Testes de integração para a tela de estatísticas do aluno vista pelo
professor (routes/professor_routes.py:estatisticas_aluno). Desde o lote 4
da análise de UX (Pr4) ela é a mesma tela Progresso do aluno, só leitura,
com o "Desempenho por Treino" no fim; o período padrão é o da tela
Progresso (últimos 30 dias).
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from services.estatistica_service import EstatisticaService
from models import (db, User, AlunoProfessor, Musculo, ExercicioUsuario,
                     VersaoGlobal, TreinoVersao, RegistroTreino, HistoricoTreino)


def _criar_usuario(username, tipo_usuario='aluno'):
    u = User(username=username, email=f'{username}@teste.com',
             tipo_usuario=tipo_usuario, nome_completo=username.title())
    u.set_password('123456')
    db.session.add(u)
    db.session.commit()
    return u


def _login(client, username):
    return client.post('/auth/login', data={'username': username, 'password': '123456'})


def _montar_aluno_com_registro(aluno_id, data_treino, carga=100, repeticoes=10):
    """Cria (ou reaproveita, se já existir pra esse aluno) músculo +
    exercício + versão + treino, adiciona 1 registro (1 série) na data
    informada, e devolve o registro criado. Reaproveitar entre chamadas
    pro mesmo aluno é necessário porque (user_id, numero_versao) e
    (versao_id, codigo) são únicos no banco."""
    musculo = Musculo.query.filter_by(nome='peito_teste').first()
    if not musculo:
        musculo = Musculo(nome='peito_teste', nome_exibicao='Peito')
        db.session.add(musculo)
        db.session.commit()

    exercicio = ExercicioUsuario.query.filter_by(usuario_id=aluno_id, nome='Supino').first()
    if not exercicio:
        exercicio = ExercicioUsuario(usuario_id=aluno_id, nome='Supino', musculo_id=musculo.id)
        db.session.add(exercicio)
        db.session.commit()

    versao = VersaoGlobal.query.filter_by(user_id=aluno_id, numero_versao=1).first()
    if not versao:
        versao = VersaoGlobal(numero_versao=1, descricao='V1', divisao='A',
                               data_inicio=date(2020, 1, 1), user_id=aluno_id)
        db.session.add(versao)
        db.session.commit()

    treino = TreinoVersao.query.filter_by(versao_id=versao.id, codigo='A').first()
    if not treino:
        treino = TreinoVersao(versao_id=versao.id, codigo='A', nome_treino='Treino A')
        db.session.add(treino)
        db.session.commit()

    registro = RegistroTreino(
        treino_versao_id=treino.id, versao_id=versao.id, periodo='manha',
        semana=1, exercicio_usuario_id=exercicio.id, data_registro=data_treino,
        user_id=aluno_id,
    )
    db.session.add(registro)
    db.session.commit()

    serie = HistoricoTreino(registro_id=registro.id, carga=carga, repeticoes=repeticoes, ordem=1)
    db.session.add(serie)
    db.session.commit()
    return registro



def _hoje_br():
    """Hoje no fuso do app (São Paulo). date.today() é UTC no CI e, das 21h
    à meia-noite, já é o dia seguinte -- o período padrão não batia."""
    return datetime.now(ZoneInfo('America/Sao_Paulo')).date()

class TestFiltroPeriodo:
    def test_requer_login(self, client):
        resp = client.get('/professor/aluno/1/estatisticas')
        assert resp.status_code == 302

    def test_sem_parametros_usa_ultimos_30_dias_e_inclui_registro_de_hoje(self, client, app):
        with app.app_context():
            prof = _criar_usuario('est_prof_1', tipo_usuario='professor')
            aluno = _criar_usuario('est_aluno_1')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id,
                                           ativo=True, data_associacao=datetime.utcnow()))
            db.session.commit()
            hoje_meia_noite = datetime.combine(_hoje_br(), datetime.min.time())
            _montar_aluno_com_registro(aluno.id, hoje_meia_noite, carga=100, repeticoes=10)
            username, aluno_id = prof.username, aluno.id

        _login(client, username)
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas')
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')

        assert f'const ALUNO_ALVO = {aluno_id};' in html  # Progresso do aluno, via ?aluno_id=
        desempenho = html.split('id="estDesempenhoTreino"', 1)[1]
        inicio = (_hoje_br() - timedelta(days=29)).isoformat()
        assert f'name="inicio" value="{inicio}"' in desempenho
        assert '1.000 kg' in desempenho, 'volume do treino A: 100 x 10 = 1000 kg (registro de hoje)'

    def test_registro_fora_do_periodo_selecionado_nao_entra_no_total(self, client, app):
        with app.app_context():
            prof = _criar_usuario('est_prof_2', tipo_usuario='professor')
            aluno = _criar_usuario('est_aluno_2')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id,
                                           ativo=True, data_associacao=datetime.utcnow()))
            db.session.commit()
            # um registro em janeiro/2026, outro em março/2026
            _montar_aluno_com_registro(aluno.id, datetime(2026, 1, 15), carga=50, repeticoes=10)
            _montar_aluno_com_registro(aluno.id, datetime(2026, 3, 10), carga=200, repeticoes=10)
            username, aluno_id = prof.username, aluno.id

        _login(client, username)
        # filtra só fevereiro/2026 -- nenhum dos dois registros deveria entrar
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=2026-02-01&fim=2026-02-28')
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        assert '>0 kg<' in html, 'Volume Total deveria ser 0 kg (nenhum registro em fevereiro)'

        # filtra só janeiro/2026 -- só o registro de 50x10=500kg deveria entrar
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=2026-01-01&fim=2026-01-31')
        html = resp.data.decode('utf-8')
        assert '>500 kg<' in html
        assert '2.000 kg' not in html

        # filtra janeiro+março (intervalo cobrindo os dois) -- 500+2000=2500kg
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=2026-01-01&fim=2026-03-31')
        html = resp.data.decode('utf-8')
        assert '2.500 kg' in html

    def test_data_final_e_inclusiva_ate_23h59(self, client, app):
        with app.app_context():
            prof = _criar_usuario('est_prof_3', tipo_usuario='professor')
            aluno = _criar_usuario('est_aluno_3')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id,
                                           ativo=True, data_associacao=datetime.utcnow()))
            db.session.commit()
            # registro gravado às 23:30 do último dia do intervalo
            _montar_aluno_com_registro(
                aluno.id, datetime(2026, 5, 31, 23, 30), carga=10, repeticoes=10)
            username, aluno_id = prof.username, aluno.id

        _login(client, username)
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=2026-05-01&fim=2026-05-31')
        html = resp.data.decode('utf-8')
        assert '>100 kg<' in html, 'registro às 23:30 do dia final selecionado deveria contar (fim é o dia inteiro)'

    def test_data_inicial_maior_que_final_e_trocada_automaticamente(self, client, app):
        with app.app_context():
            prof = _criar_usuario('est_prof_4', tipo_usuario='professor')
            aluno = _criar_usuario('est_aluno_4')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id,
                                           ativo=True, data_associacao=datetime.utcnow()))
            db.session.commit()
            _montar_aluno_com_registro(aluno.id, datetime(2026, 6, 15), carga=30, repeticoes=10)
            username, aluno_id = prof.username, aluno.id

        _login(client, username)
        # inicio depois do fim -- rota deve trocar os dois, não quebrar nem ignorar
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=2026-06-30&fim=2026-06-01')
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        assert '>300 kg<' in html
        assert 'value="2026-06-01"' in html
        assert 'value="2026-06-30"' in html

    def test_datas_invalidas_caem_no_padrao_sem_quebrar(self, client, app):
        with app.app_context():
            prof = _criar_usuario('est_prof_5', tipo_usuario='professor')
            aluno = _criar_usuario('est_aluno_5')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id,
                                           ativo=True, data_associacao=datetime.utcnow()))
            db.session.commit()
            username, aluno_id = prof.username, aluno.id

        _login(client, username)
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=lixo&fim=2026-99-99')
        assert resp.status_code == 200
        assert 'ainda não registrou treinos' in resp.data.decode('utf-8')  # aluno sem registros
        with app.app_context():
            _montar_aluno_com_registro(aluno_id, datetime.combine(_hoje_br(), datetime.min.time()))
        parcial = client.get(f'/professor/aluno/{aluno_id}/estatisticas?parcial=1&inicio=lixo&fim=2026-99-99')
        inicio = (_hoje_br() - timedelta(days=29)).isoformat()
        assert f'name="inicio" value="{inicio}"' in parcial.get_data(as_text=True)

    def test_treino_stats_tambem_respeita_o_periodo(self, client, app):
        """Os cards por treino (ranking), não só o resumo geral, também
        devem refletir o período selecionado."""
        with app.app_context():
            prof = _criar_usuario('est_prof_6', tipo_usuario='professor')
            aluno = _criar_usuario('est_aluno_6')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id,
                                           ativo=True, data_associacao=datetime.utcnow()))
            db.session.commit()
            _montar_aluno_com_registro(aluno.id, datetime(2026, 4, 1), carga=999, repeticoes=1)
            username, aluno_id = prof.username, aluno.id

        _login(client, username)
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=2026-01-01&fim=2026-01-31')
        desempenho = resp.get_data(as_text=True).split('id="estDesempenhoTreino"', 1)[1]
        assert '999 kg' not in desempenho and '>0 kg<' in desempenho
        parcial = client.get(f'/professor/aluno/{aluno_id}/estatisticas?parcial=1&inicio=2026-04-01&fim=2026-04-30')
        assert '999 kg' in parcial.get_data(as_text=True)

    def test_outro_professor_nao_acessa(self, client, app):
        with app.app_context():
            _criar_usuario('est_prof_7', tipo_usuario='professor')
            aluno = _criar_usuario('est_aluno_7')
            outro_prof = _criar_usuario('est_prof_8', tipo_usuario='professor')
            username, aluno_id = outro_prof.username, aluno.id

        _login(client, username)
        resp = client.get(f'/professor/aluno/{aluno_id}/estatisticas', follow_redirects=True)
        assert resp.status_code == 200
        assert 'não tem permissão'.encode('utf-8') in resp.data


class TestFiltroVersaoDesempenhoPorTreino:
    """Seção "Desempenho por Treino": filtro por versão do aluno, com a
    versão ativa carregada por padrão."""

    def _montar(self, app, sufixo):
        prof = _criar_usuario(f'ver_prof_{sufixo}', tipo_usuario='professor')
        aluno = _criar_usuario(f'ver_aluno_{sufixo}')
        db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id,
                                       ativo=True, data_associacao=datetime.utcnow()))
        musculo = Musculo.query.filter_by(nome='peito_teste').first()
        if not musculo:
            musculo = Musculo(nome='peito_teste', nome_exibicao='Peito')
            db.session.add(musculo)
        db.session.commit()
        exercicio = ExercicioUsuario(usuario_id=aluno.id, nome='Supino', musculo_id=musculo.id)
        db.session.add(exercicio)
        db.session.commit()

        # "hoje" no fuso do Brasil (o mesmo que o gráfico usa): com date.today()
        # em UTC, o teste quebrava das 21h às 24h de Brasília.
        hoje = datetime.combine(EstatisticaService.hoje_brasil(), datetime.min.time())
        ids = {}
        for numero, codigo, nome, fim in ((1, 'A', 'Treino Antigo', date(2020, 6, 1)),
                                          (2, 'B', 'Treino Atual', None)):
            v = VersaoGlobal(numero_versao=numero, descricao=f'Versao {numero}', divisao='A',
                              data_inicio=date(2020, 1, 1), data_fim=fim, user_id=aluno.id)
            db.session.add(v)
            db.session.commit()
            tv = TreinoVersao(versao_id=v.id, codigo=codigo, nome_treino=nome)
            db.session.add(tv)
            db.session.commit()
            r = RegistroTreino(treino_versao_id=tv.id, versao_id=v.id, periodo='manha',
                                semana=1, exercicio_usuario_id=exercicio.id,
                                data_registro=hoje, user_id=aluno.id)
            db.session.add(r)
            db.session.commit()
            db.session.add(HistoricoTreino(registro_id=r.id, carga=50, repeticoes=10, ordem=1))
            db.session.commit()
            ids[numero] = v.id
        return prof.username, aluno.id, ids

    def _get(self, client, aluno_id, qs=''):
        return client.get(f'/professor/aluno/{aluno_id}/estatisticas{qs}').get_data(as_text=True)

    def test_padrao_carrega_a_versao_ativa(self, client, app):
        with app.app_context():
            username, aluno_id, ids = self._montar(app, 'pad')
        _login(client, username)

        html = self._get(client, aluno_id)

        assert 'Treino Atual' in html
        assert 'Treino Antigo' not in html
        # seletor marca a ativa como selecionada
        assert f'<option value="{ids[2]}" selected>' in html
        assert '(ativa)' in html

    def test_escolher_outra_versao_mostra_so_os_treinos_dela(self, client, app):
        with app.app_context():
            username, aluno_id, ids = self._montar(app, 'out')
        _login(client, username)

        html = self._get(client, aluno_id, f'?versao={ids[1]}')
        # só o cartão do desempenho (os botões da Evolução sempre trazem os
        # treinos da ficha ativa, com o nome em data-nome)
        desempenho = html.split('id="estDesempenhoTreino"', 1)[1]

        assert 'Treino Antigo' in desempenho
        assert 'Treino Atual' not in desempenho

    def test_todas_as_versoes(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'tod')
        _login(client, username)

        html = self._get(client, aluno_id, '?versao=todas')

        assert 'Treino Antigo' in html and 'Treino Atual' in html

    def test_versao_invalida_ou_de_outro_aluno_volta_para_a_ativa(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'inv')
            outro = _criar_usuario('ver_outro_aluno')
            v_outro = VersaoGlobal(numero_versao=1, descricao='Alheia', divisao='A',
                                    data_inicio=date(2020, 1, 1), user_id=outro.id)
            db.session.add(v_outro)
            db.session.commit()
            id_alheia = v_outro.id
        _login(client, username)

        for qs in ('?versao=abc', '?versao=999999', f'?versao={id_alheia}'):
            html = self._get(client, aluno_id, qs)
            assert 'Treino Atual' in html
            assert 'Treino Antigo' not in html
            assert 'Alheia' not in html

    def test_filtro_de_versao_preserva_o_periodo(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'per')
        _login(client, username)

        html = self._get(client, aluno_id, '?inicio=2020-01-01&fim=2020-01-31')

        assert '<input type="hidden" name="inicio" value="2020-01-01">' in html
        assert '<input type="hidden" name="fim" value="2020-01-31">' in html

    def test_parcial_devolve_so_o_card_sem_a_pagina_inteira(self, client, app):
        # A troca de versão pede ?parcial=1 e substitui só o card.
        with app.app_context():
            username, aluno_id, ids = self._montar(app, 'par')
        _login(client, username)

        html = self._get(client, aluno_id, f'?versao={ids[1]}&parcial=1')

        assert 'Treino Antigo' in html and 'Treino Atual' not in html
        assert 'id="estFiltroVersaoSel"' in html
        assert '<html' not in html and 'est-filtro-periodo' not in html
        assert 'muscleChart' not in html

    def test_filtro_de_periodo_preserva_a_versao_escolhida(self, client, app):
        with app.app_context():
            username, aluno_id, ids = self._montar(app, 'pv')
        _login(client, username)

        html = self._get(client, aluno_id, f'?versao={ids[1]}')

        assert f'<option value="{ids[1]}" selected' in html.split('id="estDesempenhoTreino"', 1)[1]


class TestEvolucaoDoVolumeDoAluno:
    """Gráfico "Evolução do Volume" na tela de estatísticas do aluno
    (mesmo gráfico da página Estatísticas; dados via
    /professor/aluno/<id>/progresso, no formato de /api/progresso)."""

    _montar = TestFiltroVersaoDesempenhoPorTreino._montar

    def _json(self, client, aluno_id, qs=''):
        resp = client.get(f'/professor/aluno/{aluno_id}/progresso{qs}')
        return resp.status_code, resp.get_json()

    def test_pagina_mostra_o_card_e_os_botoes_de_treino_da_versao_ativa(self, client, app):
        with app.app_context():
            username, aluno_id, ids = self._montar(app, 'ev1')
            tv_ativo = TreinoVersao.query.filter_by(versao_id=ids[2]).first().id
            tv_antigo = TreinoVersao.query.filter_by(versao_id=ids[1]).first().id
        _login(client, username)

        html = client.get(f'/professor/aluno/{aluno_id}/estatisticas?inicio=2026-01-01&fim=2026-01-31'
                          ).get_data(as_text=True)

        assert 'Evolução do Volume' in html
        assert 'id="evolucaoChart"' in html
        assert 'id="filtroPeriodoEvolucao"' in html and 'id="filtrosModoEvolucao"' in html
        assert f'data-treino="{tv_ativo}"' in html
        assert f'data-treino="{tv_antigo}"' not in html  # ficha encerrada fica fora
        # dados do gráfico: /api/progresso com ?aluno_id= (comAluno)
        assert f'const ALUNO_ALVO = {aluno_id};' in html and "comAluno(`/api/progresso?" in html

    def test_semana_na_versao_ativa_soma_so_o_que_o_aluno_treinou(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'ev2')
        _login(client, username)

        status, dados = self._json(client, aluno_id, '?modo=semana&dias=30')

        assert status == 200
        assert set(dados) >= {'semanas', 'volumes', 'cargas_medias', 'detalhes', 'sessoes_por_treino'}
        # os dois registros (versão 1 encerrada e versão 2 ativa) caem na
        # janela e contam pela letra do treino: 2 x (50kg x 10)
        assert sum(dados['volumes']) == 1000

    def test_modo_treino_e_periodo_tudo(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'ev3')
        _login(client, username)

        status, dados = self._json(client, aluno_id, '?modo=treino&tudo=1')

        assert status == 200 and sum(dados['volumes']) == 1000

    def test_filtra_por_treino_do_proprio_aluno(self, client, app):
        with app.app_context():
            username, aluno_id, ids = self._montar(app, 'ev4')
            tv_ativo = TreinoVersao.query.filter_by(versao_id=ids[2]).first().id
        _login(client, username)

        status, dados = self._json(client, aluno_id, f'?modo=semana&dias=30&treino={tv_ativo}')

        assert status == 200 and sum(dados['volumes']) == 500

    def test_treino_de_outro_aluno_ou_invalido_volta_vazio(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'ev5')
            _, _, ids_outro = self._montar(app, 'ev5b')
            tv_alheio = TreinoVersao.query.filter_by(versao_id=ids_outro[2]).first().id
        _login(client, username)

        for qs in (f'?treino={tv_alheio}', '?treino=abc', '?treino=999999'):
            status, dados = self._json(client, aluno_id, qs + '&dias=30')
            assert status == 200
            assert dados['semanas'] == [] and dados['volumes'] == []

    def test_periodo_invalido_devolve_400(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'ev6')
        _login(client, username)

        status, _ = self._json(client, aluno_id, '?inicio=2026-13-40&fim=2026-01-01')
        assert status == 400

    def test_modo_ausente_ou_invalido_cai_em_semana(self, client, app):
        with app.app_context():
            username, aluno_id, _ = self._montar(app, 'ev7')
        _login(client, username)

        status, dados = self._json(client, aluno_id, '?modo=qualquer&dias=30')
        assert status == 200 and sum(dados['volumes']) == 1000

    def test_outro_professor_recebe_403_e_sem_login_redireciona(self, client, app):
        with app.app_context():
            _, aluno_id, _ = self._montar(app, 'ev8')
            intruso = _criar_usuario('ev_prof_intruso', tipo_usuario='professor').username

        assert client.get(f'/professor/aluno/{aluno_id}/progresso').status_code == 302

        _login(client, intruso)
        status, dados = self._json(client, aluno_id)
        assert status == 403
        assert 'semanas' not in dados
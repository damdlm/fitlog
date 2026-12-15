"""Peso corporal: pesagens (services/peso_service.py), APIs, perfil, LGPD,
alerta do painel do professor e contexto do FitBot."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from models import db, User, AlunoProfessor, PesoCorporal
from services.peso_service import PesoService, PesoInvalido, hoje_brasil


def _usuario(username, tipo='aluno'):
    u = User(username=username, email=f'{username}@teste.com', tipo_usuario=tipo,
             nome_completo=username.title())
    u.set_password('123456')
    db.session.add(u)
    db.session.commit()
    return u


def _vincular(aluno, professor):
    db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=professor.id, ativo=True,
                                  data_associacao=datetime.now(timezone.utc)))
    db.session.commit()


def _login(client, username):
    return client.post('/auth/login', data={'username': username, 'password': '123456'})


HOJE = hoje_brasil()


class TestServico:
    def test_uma_pesagem_por_dia_e_perfil_sincronizado(self, app):
        with app.app_context():
            u = _usuario('ps_dia')
            PesoService.registrar(u.id, '82,4', data=HOJE - timedelta(days=3))
            PesoService.registrar(u.id, 81.96)            # hoje, arredonda para 82.0
            PesoService.registrar(u.id, '81,5')           # hoje de novo: substitui
            assert PesoCorporal.query.filter_by(usuario_id=u.id).count() == 2
            assert u.peso_kg == Decimal('81.5')
            PesoService.remover(u.id, HOJE)
            assert u.peso_kg == Decimal('82.4')           # volta para a anterior
            PesoService.remover(u.id, HOJE - timedelta(days=3))
            assert u.peso_kg is None

    def test_pesagem_antiga_nao_vira_peso_atual(self, app):
        with app.app_context():
            u = _usuario('ps_antiga')
            PesoService.registrar(u.id, 80, data=HOJE)
            PesoService.registrar(u.id, 90, data=HOJE - timedelta(days=10))
            assert u.peso_kg == Decimal('80.0')

    @pytest.mark.parametrize('valor', ['29,9', '300,1', 'abc', '', None])
    def test_valor_invalido(self, app, valor):
        with app.app_context():
            u = _usuario(f'ps_inv_{abs(hash(str(valor))) % 9999}')
            with pytest.raises(PesoInvalido):
                PesoService.registrar(u.id, valor)

    def test_data_no_futuro_recusada(self, app):
        with app.app_context():
            u = _usuario('ps_futuro')
            with pytest.raises(ValueError):
                PesoService.registrar(u.id, 80, data=HOJE + timedelta(days=1))

    def test_media_de_7_dias_usa_pesagens_antes_do_periodo(self, app):
        with app.app_context():
            u = _usuario('ps_media')
            PesoService.registrar(u.id, 84, data=HOJE - timedelta(days=12))
            PesoService.registrar(u.id, 82, data=HOJE - timedelta(days=11))
            PesoService.registrar(u.id, 80, data=HOJE - timedelta(days=9))
            pontos = PesoService.historico(u.id, HOJE - timedelta(days=10), HOJE)
            assert [p['peso'] for p in pontos] == [80.0]    # só o que está no período
            assert pontos[0]['media7'] == 82.0               # (84 + 82 + 80) / 3

    def test_tendencia_compara_com_a_media_de_uma_semana_antes(self, app):
        with app.app_context():
            u = _usuario('ps_tend')
            for d, p in ((14, 85), (13, 85), (2, 83), (0, 83)):
                PesoService.registrar(u.id, p, data=HOJE - timedelta(days=d))
            t = PesoService.tendencia(u.id)
            assert t['media7'] == 83.0 and t['variacao'] == -2.0 and t['dias_comparados'] == 13
            assert t['ultimo_peso'] == 83.0 and t['total_pesagens'] == 4

    def test_tendencia_sem_pesagem_antiga_nao_tem_variacao(self, app):
        with app.app_context():
            u = _usuario('ps_tend2')
            PesoService.registrar(u.id, 80)
            assert PesoService.tendencia(u.id)['variacao'] is None
            assert PesoService.tendencia(_usuario('ps_tend3').id) is None


class TestAlertaDoProfessor:
    def _cenario(self, username, pesos):
        aluno = _usuario(username)
        for dias_atras, peso in pesos:
            PesoService.registrar(aluno.id, peso, data=HOJE - timedelta(days=dias_atras))
        return aluno

    def test_perda_de_3_por_cento_em_4_semanas(self, app):
        with app.app_context():
            a = self._cenario('pa_perdeu', [(28, 90), (27, 90), (1, 87), (0, 87)])
            itens = PesoService.variacoes_relevantes([a.id])
            assert len(itens) == 1 and itens[0]['variacao'] == -3.0 and itens[0]['semanas'] == 4

    def test_variacao_pequena_nao_alerta(self, app):
        with app.app_context():
            a = self._cenario('pa_pouco', [(28, 90), (0, 88)])   # 2,2%
            assert PesoService.variacoes_relevantes([a.id]) == []

    def test_sem_pesagem_recente_nao_alerta(self, app):
        with app.app_context():
            a = self._cenario('pa_antigo', [(50, 90), (20, 80)])
            assert PesoService.variacoes_relevantes([a.id]) == []

    def test_alerta_aparece_no_painel_e_leva_ao_card_de_peso(self, client, app):
        with app.app_context():
            prof = _usuario('pa_prof', tipo='professor')
            a = self._cenario('pa_aluno', [(28, 80), (0, 83)])
            _vincular(a, prof)
            aluno_id = a.id
        _login(client, 'pa_prof')
        html = client.get('/professor/dashboard').get_data(as_text=True)
        assert 'pd-alerta--peso' in html
        assert 'ganhou 3,000 kg em 4 semanas (3,8%, média de 7 dias)' in html
        assert f'/professor/aluno/{aluno_id}/estatisticas#pesoCorporal' in html

    def test_recorde_leva_a_tela_de_progresso_e_nao_ao_json(self, app):
        """Antes o "Ver progresso" do recorde apontava para a API JSON
        (professor.progresso_aluno)."""
        import os
        caminho = os.path.join(app.root_path, 'templates', 'professor', 'dashboard.html')
        html = open(caminho, encoding='utf-8').read()
        assert "a.tipo == 'recorde' %}{% set url = url_for('professor.estatisticas_aluno'" in html


class TestApis:
    def test_resumo_e_registro_pos_treino_sem_plano(self, client, app):
        with app.app_context():
            _usuario('pi_aluno')
        _login(client, 'pi_aluno')
        r = client.get('/api/pesagens/resumo').get_json()
        assert r['peso_hoje'] is None and r['ultimo'] is None and r['hoje'] == HOJE.isoformat()
        r = client.post('/api/pesagens', json={'peso_kg': '82,6', 'origem': 'treino'})
        assert r.status_code == 200
        assert r.get_json()['salvo'] == {'data': HOJE.isoformat(), 'peso': 82.6}
        with app.app_context():
            p = PesoCorporal.query.join(User, User.id == PesoCorporal.usuario_id)\
                .filter(User.username == 'pi_aluno').one()
            assert p.origem == 'treino'

    def test_valor_invalido_400(self, client, app):
        with app.app_context():
            _usuario('pi_inv')
        _login(client, 'pi_inv')
        r = client.post('/api/pesagens', json={'peso_kg': 15})
        assert r.status_code == 400 and '30 e 300' in r.get_json()['erro']
        assert client.post('/api/pesagens', json={'peso_kg': 80, 'data': '31/12'}).status_code == 400

    def test_professor_lanca_e_apaga_pesagem_do_aluno(self, client, app):
        with app.app_context():
            prof = _usuario('pi_prof', tipo='professor')
            aluno = _usuario('pi_aluno2')
            _vincular(aluno, prof)
            aluno_id, prof_id = aluno.id, prof.id
        _login(client, 'pi_prof')
        ontem = (HOJE - timedelta(days=1)).isoformat()
        r = client.post(f'/api/pesagens?aluno_id={aluno_id}', json={'peso_kg': 70, 'data': ontem})
        assert r.status_code == 200
        with app.app_context():
            p = PesoCorporal.query.filter_by(usuario_id=aluno_id).one()
            assert p.origem == 'professor' and p.registrado_por_id == prof_id
        dados = client.get(f'/api/pesagens?aluno_id={aluno_id}&dias=30').get_json()
        assert [x['peso'] for x in dados['pontos']] == [70.0] and dados['pode_editar'] is True
        assert client.delete(f'/api/pesagens/{ontem}?aluno_id={aluno_id}').status_code == 200
        assert client.delete(f'/api/pesagens/{ontem}?aluno_id={aluno_id}').status_code == 404

    def test_outro_professor_nao_acessa(self, client, app):
        with app.app_context():
            dono = _usuario('pi_dono', tipo='professor')
            _usuario('pi_intruso', tipo='professor')
            aluno = _usuario('pi_aluno3')
            _vincular(aluno, dono)
            aluno_id = aluno.id
        _login(client, 'pi_intruso')
        assert client.post(f'/api/pesagens?aluno_id={aluno_id}', json={'peso_kg': 70}).status_code == 403
        assert client.get(f'/api/pesagens?aluno_id={aluno_id}').status_code == 403
        assert client.delete(f'/api/pesagens/{HOJE.isoformat()}?aluno_id={aluno_id}').status_code == 403
        assert client.get(f'/api/forca-relativa?aluno_id={aluno_id}').status_code == 403

    def test_aluno_nao_lanca_peso_de_outro_aluno(self, client, app):
        with app.app_context():
            _usuario('pi_a1')
            outro = _usuario('pi_a2')
            outro_id = outro.id
        _login(client, 'pi_a1')
        assert client.post(f'/api/pesagens?aluno_id={outro_id}', json={'peso_kg': 70}).status_code == 403


class TestForcaRelativa:
    def test_1rm_dividido_pelo_peso_do_dia(self, app):
        from models import Musculo, VersaoGlobal, TreinoVersao, ExercicioUsuario, RegistroTreino, HistoricoTreino
        with app.app_context():
            u = _usuario('fr_aluno')
            m = Musculo(nome='fr_peito', nome_exibicao='Peito')
            db.session.add(m)
            db.session.commit()
            v = VersaoGlobal(numero_versao=1, descricao='B', divisao='A', data_inicio=date(2026, 1, 1), user_id=u.id)
            db.session.add(v)
            db.session.commit()
            t = TreinoVersao(versao_id=v.id, codigo='A', nome_treino='A')
            ex = ExercicioUsuario(usuario_id=u.id, nome='Supino', musculo_id=m.id)
            db.session.add_all([t, ex])
            db.session.commit()
            dia = HOJE - timedelta(days=2)
            r = RegistroTreino(treino_versao_id=t.id, versao_id=v.id, periodo='x', semana=1,
                               exercicio_usuario_id=ex.id, user_id=u.id,
                               data_registro=datetime.combine(dia, datetime.min.time()))
            db.session.add(r)
            db.session.commit()
            db.session.add(HistoricoTreino(registro_id=r.id, ordem=0, carga=Decimal('90'), repeticoes=10))
            db.session.commit()

            assert PesoService.forca_relativa(u.id) == {'exercicios': [], 'sem_peso': True}
            PesoService.registrar(u.id, 80, data=dia - timedelta(days=1))
            dados = PesoService.forca_relativa(u.id)
            ponto = dados['exercicios'][0]['pontos'][0]
            assert dados['exercicios'][0]['nome'] == 'Supino'
            assert ponto == {'data': dia.isoformat(), 'rm': 120.0, 'peso': 80.0, 'relativa': 1.5}


class TestPerfilELgpd:
    def test_perfil_alterado_vira_pesagem_e_vazio_desfaz_so_a_de_hoje(self, client, app):
        with app.app_context():
            u = _usuario('pl_perfil')
            PesoService.registrar(u.id, 85, data=HOJE - timedelta(days=5))
            uid = u.id
        _login(client, 'pl_perfil')
        base = {'nome_completo': 'Pl Perfil', 'email': 'pl_perfil@teste.com'}
        client.post('/auth/profile/update', data=dict(base, peso_kg='84,0'))
        with app.app_context():
            assert PesoCorporal.query.filter_by(usuario_id=uid, data=HOJE).one().origem == 'perfil'
            assert db.session.get(User, uid).peso_kg == Decimal('84.0')
        client.post('/auth/profile/update', data=dict(base, peso_kg='84'))   # sem mudança: nada novo
        with app.app_context():
            assert PesoCorporal.query.filter_by(usuario_id=uid).count() == 2
        client.post('/auth/profile/update', data=dict(base, peso_kg=''))     # vazio: desfaz a de hoje
        with app.app_context():
            assert PesoCorporal.query.filter_by(usuario_id=uid).count() == 1
            assert db.session.get(User, uid).peso_kg == Decimal('85.0')      # volta para a anterior

    def test_exportacao_e_exclusao(self, app):
        from services.privacidade_service import PrivacidadeService
        with app.app_context():
            u = _usuario('pl_lgpd')
            PesoService.registrar(u.id, 70, origem='treino')
            dados = PrivacidadeService.exportar_dados(u)
            assert dados['pesagens'] == [{'data': HOJE.isoformat(), 'peso_kg': 70.0, 'origem': 'treino'}]
            assert dados['dados_pessoais']['peso_kg'] == 70.0
            PrivacidadeService.anonimizar_conta(u)
            assert PesoCorporal.query.filter_by(usuario_id=u.id).count() == 0
            assert db.session.get(User, u.id).peso_kg is None


class TestFitBot:
    def test_resumo_traz_a_tendencia_do_peso(self, app):
        from services.fitbot_context_service import FitBotContextService
        with app.app_context():
            u = _usuario('fb_peso')
            PesoService.registrar(u.id, 90, data=HOJE - timedelta(days=30))
            PesoService.registrar(u.id, 87, data=HOJE)
            resumo = FitBotContextService._resumo_base(u.id)
            assert resumo['peso_corporal']['media_7_dias_kg'] == 87.0
            assert resumo['peso_corporal']['variacao_da_media_kg'] == -3.0
            assert resumo['peso_corporal']['variacao_em_dias'] == 30
            assert resumo['data_de_hoje'] == HOJE.isoformat()


class TestCasosLimite:
    """Bateria da revisão de dez/2026: entradas malformadas, corrida no
    mesmo dia, datas, períodos e o ciclo do alerta "visto"."""

    def test_corpo_json_que_nao_e_objeto_da_400_e_nao_500(self, client, app):
        with app.app_context():
            _usuario('cl_json')
        _login(client, 'cl_json')
        for corpo in ('[1, 2]', '"82"', '82', 'null', '{quebrado', '{"peso_kg": "NaN"}', '{"peso_kg": "Infinity"}'):
            r = client.post('/api/pesagens', data=corpo, content_type='application/json')
            assert r.status_code == 400, corpo
        # aba Força: corpo inválido = vazio (sem pesagem de hoje, nada muda)
        r = client.post('/api/peso-corporal', data='[1]', content_type='application/json')
        assert r.status_code == 200 and r.get_json() == {'peso_kg': None}

    def test_pesagem_do_mesmo_dia_criada_no_meio_vira_atualizacao(self, app, monkeypatch):
        """Toque duplo / dois aparelhos: a consulta não acha a pesagem do
        dia, mas outra requisição a grava antes do INSERT."""
        from sqlalchemy.orm import Query
        with app.app_context():
            u = _usuario('cl_corrida')
            db.session.add(PesoCorporal(usuario_id=u.id, data=HOJE, peso_kg=Decimal('80.0'), origem='treino'))
            db.session.commit()
            original = Query.first
            estado = {'enganou': False}

            def first(self):
                if not estado['enganou'] and self.column_descriptions[0]['entity'] is PesoCorporal:
                    estado['enganou'] = True
                    return None
                return original(self)
            monkeypatch.setattr(Query, 'first', first)
            PesoService.registrar(u.id, 81)
            assert estado['enganou']
            linhas = PesoCorporal.query.filter_by(usuario_id=u.id).all()
            assert len(linhas) == 1 and linhas[0].peso_kg == Decimal('81.0')
            assert u.peso_kg == Decimal('81.0')

    def test_datas_limite(self, client, app):
        with app.app_context():
            _usuario('cl_datas')
        _login(client, 'cl_datas')
        ok = (HOJE - timedelta(days=3650)).isoformat()
        velha = (HOJE - timedelta(days=4000)).isoformat()
        amanha = (HOJE + timedelta(days=1)).isoformat()
        assert client.post('/api/pesagens', json={'peso_kg': 80, 'data': ok}).status_code == 200
        r = client.post('/api/pesagens', json={'peso_kg': 80, 'data': velha})
        assert r.status_code == 400 and 'antiga' in r.get_json()['erro']
        r = client.post('/api/pesagens', json={'peso_kg': 80, 'data': amanha})
        assert r.status_code == 400 and 'futuro' in r.get_json()['erro']
        for ruim in ('2026-13-01', '2026-02-30', 'ontem', '11/12/2026'):
            assert client.post('/api/pesagens', json={'peso_kg': 80, 'data': ruim}).status_code == 400, ruim
            assert client.delete(f'/api/pesagens/{ruim.replace("/", "-")}').status_code in (400, 404), ruim

    @pytest.mark.parametrize('valor,esperado', [
        ('30', 30.0), ('300', 300.0), (' 82,45 ', 82.45), ('82.44', 82.44), (82.05, 82.05), ('81,1505', 81.151), ('81.1504', 81.15), ('1e2', 100.0),
    ])
    def test_normalizacao_do_peso(self, valor, esperado):
        from services.peso_service import normalizar_peso
        assert float(normalizar_peso(valor)) == esperado

    @pytest.mark.parametrize('valor', ['NaN', 'Infinity', '-80', '82,4 kg', '8 2', True, [80], {'kg': 80}])
    def test_peso_que_nao_e_numero(self, valor):
        from services.peso_service import normalizar_peso
        with pytest.raises(PesoInvalido):
            normalizar_peso(valor)

    def test_origem_desconhecida_vira_manual(self, app):
        with app.app_context():
            u = _usuario('cl_origem')
            assert PesoService.registrar(u.id, 80, origem='hacker').origem == 'manual'

    def test_periodos_da_api(self, client, app):
        from services.billing_service import BillingService
        with app.app_context():
            u = _usuario('cl_periodo')
            BillingService.iniciar_trial(u)                 # Estatísticas exige plano
            db.session.commit()
            for d in (400, 60, 20, 0):
                PesoService.registrar(u.id, 80 + d / 100, data=HOJE - timedelta(days=d))
        _login(client, 'cl_periodo')
        def datas(q):
            r = client.get('/api/pesagens' + q)
            assert r.status_code == 200, (q, r.status_code)
            return [p['data'] for p in r.get_json()['pontos']]
        assert len(datas('?dias=30')) == 2
        assert len(datas('')) == 3                     # padrão: 90 dias
        assert len(datas('?tudo=1')) == 4
        ini, fim = (HOJE - timedelta(days=61)).isoformat(), (HOJE - timedelta(days=19)).isoformat()
        assert len(datas(f'?inicio={ini}&fim={fim}')) == 2
        assert client.get('/api/pesagens?inicio=2026-99-01&fim=2026-01-01').status_code == 400
        r = client.get('/api/pesagens?tudo=1').get_json()
        assert [x['data'] for x in r['recentes']] == sorted([x['data'] for x in r['recentes']], reverse=True)

    def test_sem_pesagens_a_api_responde_vazio(self, client, app):
        from services.billing_service import BillingService
        with app.app_context():
            BillingService.iniciar_trial(_usuario('cl_vazio'))
            db.session.commit()
        _login(client, 'cl_vazio')
        r = client.get('/api/pesagens').get_json()
        assert r['pontos'] == [] and r['tendencia'] is None and r['recentes'] == []
        assert client.get('/api/forca-relativa').get_json() == {'exercicios': [], 'sem_peso': True}
        assert client.get('/api/pesagens/resumo').get_json()['ultimo'] is None

    def test_alerta_visto_some_e_volta_com_pesagem_nova(self, client, app):
        from services.base_service import CacheService
        with app.app_context():
            prof = _usuario('cl_vprof', tipo='professor')
            a = _usuario('cl_valuno')
            for d, p in ((28, 80), (27, 80), (1, 76)):
                PesoService.registrar(a.id, p, data=HOJE - timedelta(days=d))
            _vincular(a, prof)
            aluno_id, prof_id = a.id, prof.id
        _login(client, 'cl_vprof')
        assert 'pd-alerta pd-alerta--peso' in client.get('/professor/dashboard').get_data(as_text=True)
        chave = (HOJE - timedelta(days=1)).isoformat()
        r = client.post('/professor/alertas/visto', json={'aluno_id': aluno_id, 'tipo': 'peso', 'chave': chave})
        assert r.status_code == 200
        html = client.get('/professor/dashboard').get_data(as_text=True)
        lista = html.split('id="pdListaAlertas"', 1)[1].split('pdMostrarMais', 1)[0]
        assert 'pd-alerta--peso' not in lista
        with app.app_context():
            PesoService.registrar(aluno_id, 75.5)       # pesou de novo: alerta volta
            CacheService.invalidate(f'dashboard_professor:{prof_id}')
        html = client.get('/professor/dashboard').get_data(as_text=True)
        lista = html.split('id="pdListaAlertas"', 1)[1].split('pdMostrarMais', 1)[0]
        assert 'pd-alerta--peso' in lista

    def test_aluno_sem_professor_nao_quebra_registro(self, app):
        with app.app_context():
            u = _usuario('cl_semprof')
            PesoService.registrar(u.id, 70)
            assert u.peso_kg == Decimal('70.0')

    def test_conta_do_professor_excluida_mantem_pesagem_do_aluno(self, app):
        """Pesagem lançada pelo professor: se a conta do professor for
        apagada, a pesagem do aluno fica (registrado_por vira nulo)."""
        with app.app_context():
            prof = _usuario('cl_profx', tipo='professor')
            a = _usuario('cl_alunox')
            PesoService.registrar(a.id, 70, origem='professor', registrado_por_id=prof.id)
            db.session.delete(prof)
            db.session.commit()
            p = PesoCorporal.query.filter_by(usuario_id=a.id).one()
            assert p.registrado_por_id is None and p.peso_kg == Decimal('70.0')

    def test_forca_relativa_ignora_cardio_e_carga_zero(self, app):
        from models import Musculo, VersaoGlobal, TreinoVersao, ExercicioUsuario, RegistroTreino, HistoricoTreino
        with app.app_context():
            u = _usuario('cl_forca')
            m = Musculo(nome='cl_m', nome_exibicao='M')
            db.session.add(m)
            db.session.commit()
            v = VersaoGlobal(numero_versao=1, descricao='B', divisao='A', data_inicio=date(2026, 1, 1), user_id=u.id)
            db.session.add(v)
            db.session.commit()
            t = TreinoVersao(versao_id=v.id, codigo='A', nome_treino='A')
            esteira = ExercicioUsuario(usuario_id=u.id, nome='Esteira', musculo_id=m.id, modo_registro='tempo')
            flexao = ExercicioUsuario(usuario_id=u.id, nome='Flexão', musculo_id=m.id)
            db.session.add_all([t, esteira, flexao])
            db.session.commit()
            dia = datetime.combine(HOJE - timedelta(days=1), datetime.min.time())
            for ex, serie in ((esteira, dict(duracao_segundos=600, distancia_km=Decimal('1.0'))),
                              (flexao, dict(carga=Decimal('0'), repeticoes=20))):
                r = RegistroTreino(treino_versao_id=t.id, versao_id=v.id, periodo='x', semana=1,
                                   exercicio_usuario_id=ex.id, user_id=u.id, data_registro=dia)
                db.session.add(r)
                db.session.commit()
                db.session.add(HistoricoTreino(registro_id=r.id, ordem=0, **serie))
                db.session.commit()
            PesoService.registrar(u.id, 80)
            assert PesoService.forca_relativa(u.id) == {'exercicios': [], 'sem_peso': False}


class TestCardDoInicio:
    """Card "Peso de hoje" no Início: registrar sem estar treinando."""

    def _html(self, client, username):
        _login(client, username)
        r = client.get('/aluno/dashboard')
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        return html.split('id="iniPeso"', 1)[1].split('</section>', 1)[0]

    def test_sem_nenhuma_pesagem(self, client, app):
        with app.app_context():
            _usuario('ci_novo')
        card = self._html(client, 'ci_novo')
        assert 'Peso de hoje' in card and 'Registre para acompanhar sua evolução.' in card
        assert '>Registrar</button>' in card and 'is-principal' in card

    def test_com_pesagem_antiga_mostra_a_ultima(self, client, app):
        with app.app_context():
            u = _usuario('ci_antiga')
            PesoService.registrar(u.id, '84,2', data=HOJE - timedelta(days=2))
        card = self._html(client, 'ci_antiga')
        d = HOJE - timedelta(days=2)
        assert f'Último: 84,200 kg em {d:%d/%m}' in card and '>Registrar</button>' in card
        assert 'data-ultimo="84.2"' in card

    def test_ja_pesou_hoje_mostra_peso_e_media(self, client, app):
        with app.app_context():
            u = _usuario('ci_hoje')
            PesoService.registrar(u.id, 85, data=HOJE - timedelta(days=10))
            PesoService.registrar(u.id, 83, data=HOJE)
        card = self._html(client, 'ci_hoje')
        assert '83,000 kg hoje' in card and 'Média 7 dias: 83,000 kg (−2,000 kg em 10 dias)' in card
        assert '>Alterar</button>' in card and 'is-principal' not in card

    def test_primeira_pesagem_hoje(self, client, app):
        with app.app_context():
            PesoService.registrar(_usuario('ci_primeira').id, 70)
        card = self._html(client, 'ci_primeira')
        assert '70,000 kg hoje' in card and 'Primeira pesagem' in card

    def test_link_para_o_grafico_so_com_estatisticas_liberadas(self, client, app):
        from services.billing_service import BillingService
        with app.app_context():
            _usuario('ci_gratis')
            BillingService.iniciar_trial(_usuario('ci_plano'))
            db.session.commit()
        assert 'href="/aluno/estatisticas#pesoCorporal"' not in self._html(client, 'ci_gratis')
        client.get('/auth/logout')
        assert 'href="/aluno/estatisticas#pesoCorporal"' in self._html(client, 'ci_plano')

    def test_plano_gratis_registra_pelo_inicio(self, client, app):
        with app.app_context():
            _usuario('ci_registra')
        _login(client, 'ci_registra')
        r = client.post('/api/pesagens', json={'peso_kg': '77,7'})
        assert r.status_code == 200 and r.get_json()['salvo']['peso'] == 77.7
        assert '77,700 kg hoje' in self._html(client, 'ci_registra')


class TestTresCasasEModal:
    """Peso com 3 casas decimais; Estatísticas com o modal de pesagem e sem
    a aba de força relativa (dez/2026)."""

    def test_api_grava_e_devolve_tres_casas(self, client, app):
        with app.app_context():
            _usuario('tc_api')
        _login(client, 'tc_api')
        r = client.post('/api/pesagens', json={'peso_kg': '81,155'})
        assert r.status_code == 200 and r.get_json()['salvo']['peso'] == 81.155
        with app.app_context():
            u = User.query.filter_by(username='tc_api').first()
            assert u.peso_kg == Decimal('81.155')
            assert PesoCorporal.query.filter_by(usuario_id=u.id).one().peso_kg == Decimal('81.155')
        assert client.get('/api/pesagens/resumo').get_json()['peso_hoje'] == 81.155

    def test_perfil_aceita_tres_casas(self, client, app):
        with app.app_context():
            _usuario('tc_perfil')
        _login(client, 'tc_perfil')
        html = client.get('/auth/profile').get_data(as_text=True)
        assert 'step="0.001"' in html

    def test_estatisticas_tem_modal_e_nao_tem_forca_relativa(self, client, app):
        from services.billing_service import BillingService
        from tests.integration.test_routes.test_cardio import _montar
        with app.app_context():
            ctx = _montar('tc_est')
            BillingService.iniciar_trial(db.session.get(User, ctx['user_id']))
            db.session.commit()
        _login(client, 'tc_est')
        client.post('/registrar/registrar-treino', data={
            'treino': str(ctx['treino_id']), 'data': HOJE.isoformat(),
            f'duracao_{ctx["esteira"]}': '25', f'distancia_{ctx["esteira"]}': '8'})
        html = client.get('/aluno/estatisticas').get_data(as_text=True)
        assert 'id="modalPesagem"' in html and 'id="pesoFormMenos"' in html and 'id="pesoFormData"' in html
        assert 'Força relativa' not in html and 'forcaChart' not in html
        # editar/excluir pelo modal (lápis na lista); sem a dica embaixo do gráfico
        assert 'id="pesoFormExcluir"' in html and 'id="pesoFormConfirmaSim"' in html
        assert 'Pontos: cada pesagem' not in html
        assert 'css/peso-card.css' in html and 'js/modules/peso-campo.js' in html
        # Peso é o último card do aluno (o modal vem logo depois dele).
        assert html.index('id="pesoCorporal"') > html.index('id="cardioSemana"')


class TestEditarPesagemAdversos:
    """Editar/excluir pelo modal de Estatísticas e situações adversas
    (dez/2026): dia já ocupado, mover data, apagar duas vezes, sessão
    expirada, valores e datas estranhos."""

    def _aluno(self, client, app, nome):
        with app.app_context():
            uid = _usuario(nome).id
        _login(client, nome)
        return uid

    def _pesagens(self, app, uid):
        with app.app_context():
            return {p.data: float(p.peso_kg) for p in PesoCorporal.query.filter_by(usuario_id=uid)}

    def test_dia_ocupado_com_nao_substituir_da_409_e_nao_muda_nada(self, client, app):
        uid = self._aluno(client, app, 'ed_409')
        d = (HOJE - timedelta(days=2)).isoformat()
        client.post('/api/pesagens', json={'peso_kg': 80, 'data': d})
        r = client.post('/api/pesagens', json={'peso_kg': 81.5, 'data': d, 'nao_substituir': True})
        assert r.status_code == 409
        assert r.get_json()['existente'] == {'data': d, 'peso': 80.0}
        assert self._pesagens(app, uid) == {HOJE - timedelta(days=2): 80.0}
        # confirmou "Substituir": reenvia sem o campo
        assert client.post('/api/pesagens', json={'peso_kg': 81.5, 'data': d}).status_code == 200
        assert self._pesagens(app, uid) == {HOJE - timedelta(days=2): 81.5}

    def test_nao_substituir_em_dia_livre_e_sem_data_usa_hoje(self, client, app):
        uid = self._aluno(client, app, 'ed_livre')
        assert client.post('/api/pesagens', json={'peso_kg': 80, 'nao_substituir': True}).status_code == 200
        # de novo hoje, sem data: hoje já está ocupado
        r = client.post('/api/pesagens', json={'peso_kg': 79, 'nao_substituir': True})
        assert r.status_code == 409 and r.get_json()['existente']['data'] == HOJE.isoformat()
        # só true de verdade ativa a proteção (o card pós-treino não manda o campo)
        assert client.post('/api/pesagens', json={'peso_kg': 79, 'nao_substituir': 'sim'}).status_code == 200
        assert self._pesagens(app, uid) == {HOJE: 79.0}

    def test_professor_tambem_recebe_409(self, client, app):
        with app.app_context():
            prof = _usuario('ed_prof', tipo='professor')
            aluno = _usuario('ed_prof_aluno')
            _vincular(aluno, prof)
            aid = aluno.id
        _login(client, 'ed_prof')
        d = (HOJE - timedelta(days=1)).isoformat()
        assert client.post(f'/api/pesagens?aluno_id={aid}', json={'peso_kg': 70, 'data': d}).status_code == 200
        r = client.post(f'/api/pesagens?aluno_id={aid}', json={'peso_kg': 71, 'data': d, 'nao_substituir': True})
        assert r.status_code == 409 and r.get_json()['existente']['peso'] == 70.0

    def test_mover_data_grava_na_nova_e_apaga_a_antiga(self, client, app):
        """Fluxo do modal ao trocar a data: POST na nova, DELETE na antiga."""
        uid = self._aluno(client, app, 'ed_mover')
        d1, d3, d5 = (HOJE - timedelta(days=n) for n in (1, 3, 5))
        for d, kg in ((d5, 82), (d1, 81)):
            client.post('/api/pesagens', json={'peso_kg': kg, 'data': d.isoformat()})
        # a de ontem (a mais recente) foi lançada na data errada: era de 3 dias atrás
        assert client.post('/api/pesagens', json={'peso_kg': 81, 'data': d3.isoformat(), 'nao_substituir': True}).status_code == 200
        assert client.delete(f'/api/pesagens/{d1.isoformat()}').status_code == 200
        assert self._pesagens(app, uid) == {d5: 82.0, d3: 81.0}
        with app.app_context():
            assert db.session.get(User, uid).peso_kg == Decimal('81.000')  # perfil = mais recente

    def test_mover_para_dia_ocupado_pede_confirmacao(self, client, app):
        uid = self._aluno(client, app, 'ed_mover_ocupado')
        d1, d3 = (HOJE - timedelta(days=n) for n in (1, 3))
        client.post('/api/pesagens', json={'peso_kg': 80, 'data': d3.isoformat()})
        client.post('/api/pesagens', json={'peso_kg': 81, 'data': d1.isoformat()})
        r = client.post('/api/pesagens', json={'peso_kg': 81, 'data': d3.isoformat(), 'nao_substituir': True})
        assert r.status_code == 409
        assert self._pesagens(app, uid) == {d3: 80.0, d1: 81.0}  # nada perdido

    def test_excluir_a_mais_recente_volta_o_perfil_para_a_anterior(self, client, app):
        uid = self._aluno(client, app, 'ed_exc')
        d1, d4 = (HOJE - timedelta(days=n) for n in (1, 4))
        client.post('/api/pesagens', json={'peso_kg': 82.25, 'data': d4.isoformat()})
        client.post('/api/pesagens', json={'peso_kg': 81, 'data': d1.isoformat()})
        assert client.delete(f'/api/pesagens/{d1.isoformat()}').status_code == 200
        with app.app_context():
            assert db.session.get(User, uid).peso_kg == Decimal('82.250')
        assert client.delete(f'/api/pesagens/{d4.isoformat()}').status_code == 200
        with app.app_context():
            assert db.session.get(User, uid).peso_kg is None
        # apagar de novo (outra aba, toque duplo): 404, sem quebrar
        assert client.delete(f'/api/pesagens/{d4.isoformat()}').status_code == 404
        assert self._pesagens(app, uid) == {}

    def test_excluir_invalida_o_resumo_do_fitbot(self, client, app):
        uid = self._aluno(client, app, 'ed_cache')
        client.post('/api/pesagens', json={'peso_kg': 80})
        from services.base_service import CacheService
        with app.app_context():
            CacheService.set(f'fitbot_context:{uid}:resumo', {'velho': True}, 600)
        client.delete(f'/api/pesagens/{HOJE.isoformat()}')
        with app.app_context():
            assert CacheService.get(f'fitbot_context:{uid}:resumo') is None

    @pytest.mark.parametrize('data', ['2026-02-30', '15/12/2026', '2026-12-15T10:00', 'hoje', '20261215', ' '])
    def test_datas_estranhas_dao_400(self, client, app, data):
        self._aluno(client, app, f'ed_data_{abs(hash(data)) % 10**6}')
        assert client.post('/api/pesagens', json={'peso_kg': 80, 'data': data}).status_code == 400
        assert client.delete(f'/api/pesagens/{data.strip() or "x"}').status_code in (400, 404, 405)

    @pytest.mark.parametrize('peso', [True, False, [], {}, '81,1,1', '-80', '0', 'Infinity', '9' * 400, None])
    def test_pesos_estranhos_dao_400(self, client, app, peso):
        uid = self._aluno(client, app, f'ed_peso_{abs(hash(repr(peso))) % 10**6}')
        r = client.post('/api/pesagens', json={'peso_kg': peso})
        assert r.status_code == 400 and 'erro' in r.get_json()
        assert self._pesagens(app, uid) == {}

    def test_sem_login_nao_da_500(self, client, app):
        for r in (client.post('/api/pesagens', json={'peso_kg': 80}),
                  client.delete(f'/api/pesagens/{HOJE.isoformat()}'),
                  client.get('/api/pesagens')):
            assert r.status_code in (302, 401)

    def test_corpo_que_nao_e_json(self, client, app):
        self._aluno(client, app, 'ed_corpo')
        r = client.post('/api/pesagens', data='peso=80', content_type='application/x-www-form-urlencoded')
        assert r.status_code == 400
        r = client.post('/api/pesagens', data='{quebrado', content_type='application/json')
        assert r.status_code == 400
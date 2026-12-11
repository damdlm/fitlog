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
        assert 'ganhou 3 kg em 4 semanas (3,8%, média de 7 dias)' in html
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

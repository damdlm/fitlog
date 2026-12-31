"""Falhas achadas na auditoria de 31/12/2026."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from models import (AlunoProfessor, ExercicioSistema, RegistroTreino, HistoricoTreino, SolicitacaoVinculo, User,
                    TreinoVersao, VersaoExercicio, VersaoGlobal, db)
from routes.stats_routes import _chave_semana, _gerar_semanas_calendario
from services.avaliacao_fisica_service import AvaliacaoFisicaService as S
from services.base_service import BaseService
from services.billing_service import BillingService
from services.dashboard_service import DashboardService
from services.privacidade_service import PrivacidadeService
from utils.date_utils import data_para_periodo, data_para_semana

SENHA = 'SenhaForte123!'


def _usuario(nome, tipo='aluno', admin=False):
    u = User(username=nome, email=f'{nome}@teste.com', tipo_usuario=tipo, nome_completo=nome, is_admin=admin)
    u.set_password(SENHA)
    db.session.add(u)
    db.session.commit()
    BillingService.iniciar_trial(u)
    return u


def _entrar(client, nome):
    client.get('/auth/logout')
    client.post('/auth/login', data={'username': nome, 'password': SENHA})


def _vincular(aluno, professor):
    BaseService.vincular_aluno_professor(aluno.id, professor.id)
    db.session.commit()


class TestTabelaDeProgresso:
    def test_treino_do_outro_lado_do_mes_aparece(self, client, app):
        """Segunda 30/11 e quinta 03/12 são a mesma semana. Em 31/12 a coluna
        é a de 03/12, e o treino do dia 30 não aparecia."""
        u = _usuario('aud_tabela')
        ex = ExercicioSistema(id_original='aud1', nome='Supino Auditoria', alvo='pectorals')
        v = VersaoGlobal(numero_versao=1, descricao='F', divisao='LIVRE', user_id=u.id, data_inicio=date(2026, 10, 1))
        db.session.add_all([ex, v])
        db.session.flush()
        t = TreinoVersao(versao_id=v.id, codigo='A', nome_treino='A', ordem=1)
        db.session.add(t)
        db.session.flush()
        db.session.add(VersaoExercicio(treino_versao_id=t.id, exercicio_base_id=ex.id, ordem=1))
        for dia, carga in ((date(2026, 11, 30), 47), (date(2026, 12, 30), 58)):
            r = RegistroTreino(treino_versao_id=t.id, versao_id=v.id, exercicio_base_id=ex.id, user_id=u.id,
                               periodo=data_para_periodo(dia), semana=data_para_semana(dia),
                               data_registro=datetime(dia.year, dia.month, dia.day))
            r.series = [HistoricoTreino(carga=carga, repeticoes=10, ordem=1)]
            db.session.add(r)
        db.session.commit()
        _entrar(client, 'aud_tabela')
        for hoje in (date(2026, 12, 31), date(2027, 1, 1)):
            with patch('services.estatistica_service.EstatisticaService.hoje_brasil', return_value=hoje), \
                    patch('services.estatistica_service.EstatisticaService.inicio_da_janela',
                          return_value=datetime(2026, 10, 1)):
                html = client.get('/estatisticas/visualizar/tabela').get_data(as_text=True)
            celulas = html.split('Supino Auditoria', 1)[1]
            assert '47' in celulas and '58' in celulas, hoje

    def test_todo_dia_do_ano_cai_em_uma_coluna(self):
        for i in range(400):
            hoje = date(2026, 1, 1) + timedelta(days=i)
            colunas = [s['key'] for s in _gerar_semanas_calendario(hoje, 12)]
            assert len(set(colunas)) == 12
            for atras in range(hoje.weekday() + 77 + 1):
                assert _chave_semana(hoje - timedelta(days=atras)) in colunas


class TestPermissaoDaAvaliacao:
    @pytest.fixture
    def cena(self, app):
        p1, p2, aluna = _usuario('aud_p1', 'professor'), _usuario('aud_p2', 'professor'), _usuario('aud_aluna')
        _vincular(aluna, p1)
        S.comecar(aluna, genero='F', nascimento='1995-01-01')
        S.registrar(aluna.id, {'peso': 62, 'alt': 164})
        assert S.situacao_para_professor(aluna) == 'liberada'
        return p1, p2, aluna

    def test_professor_novo_nao_herda_a_permissao(self, client, cena):
        _, p2, aluna = cena
        aluna_id, p2_id = aluna.id, p2.id
        _entrar(client, 'aud_aluna')
        client.post('/aluno/remover-vinculo')
        BaseService.vincular_aluno_professor(aluna_id, p2_id)
        db.session.commit()
        assert S.situacao_para_professor(db.session.get(User, aluna_id)) == 'fechada'
        html = client.get('/aluno/avaliacao-fisica').get_data(as_text=True)
        assert 'aud_p2 pode ver a sua avaliação física?' in html
        client.post('/aluno/avaliacao-fisica/professor', data={'permitir': '1'})
        assert S.situacao_para_professor(db.session.get(User, aluna_id)) == 'liberada'

    def test_recusa_continua_valendo(self, cena):
        _, p2, aluna = cena
        S.permitir_professor(aluna.id, False, 'teste')
        _vincular(aluna, p2)
        assert S.professor_permitido(aluna.id) is False

    def test_professor_exclui_a_conta(self, cena):
        p1, p2, aluna = cena
        assert PrivacidadeService.anonimizar_conta(p1)
        assert AlunoProfessor.query.filter_by(aluno_id=aluna.id, ativo=True).count() == 0
        _vincular(aluna, p2)
        assert S.situacao_para_professor(aluna) == 'fechada'

    def test_admin_nao_ve(self, client, cena):
        _, _, aluna = cena
        aluna_id = aluna.id
        _usuario('aud_admin', 'professor', admin=True)
        _entrar(client, 'aud_admin')
        url = f'/professor/aluno/{aluna_id}/avaliacao-fisica'
        r = client.get(url)
        assert r.status_code == 302 and 'avfDados' not in r.get_data(as_text=True)
        client.post(url + '/pedir')
        pagina = client.get(f'/professor/aluno/{aluna_id}')
        assert pagina.status_code == 200 and url not in pagina.get_data(as_text=True)


class TestLimites:
    def test_professor_monta_ficha_de_muitos_alunos(self, client, app):
        p = _usuario('aud_lim', 'professor')
        ids = []
        for i in range(12):
            a = _usuario(f'aud_al{i}')
            _vincular(a, p)
            ids.append(a.id)
        _entrar(client, 'aud_lim')
        for i in ids:
            assert client.get(f'/professor/aluno/{i}/versao/nova').status_code == 200
            assert client.post(f'/professor/aluno/{i}/versao/nova', data={'descricao': 'Ficha'}).status_code == 302
        assert VersaoGlobal.query.filter(VersaoGlobal.user_id.in_(ids)).count() == 12

    def test_abrir_esqueci_a_senha_nao_gasta_tentativa(self, client):
        for _ in range(8):
            assert client.get('/auth/reset-password-request').status_code == 200
        codigos = [client.post('/auth/reset-password-request', data={'email': 'x@y.com'}).status_code
                   for _ in range(6)]
        assert codigos == [302] * 5 + [429]


@pytest.mark.lgpd_aceite
def test_aceite_dos_termos_volta_para_a_tela_completa(client, app):
    _usuario('aud_aceite')
    _entrar(client, 'aud_aceite')
    r = client.get('/aluno/avaliacao-fisica?permitir=1')
    assert r.headers['Location'].endswith('next=/aluno/avaliacao-fisica?permitir%3D1')


def test_alunos_novos_do_mes_na_ultima_noite(app):
    p, a = _usuario('aud_mes', 'professor'), _usuario('aud_mes_a')
    _vincular(a, p)
    v = AlunoProfessor.query.filter_by(aluno_id=a.id).one()
    v.data_associacao = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)
    db.session.commit()
    assert DashboardService._alunos_novos_mes(p.id, datetime(2026, 12, 31)) == 1
    assert DashboardService._alunos_novos_mes(p.id, datetime(2027, 1, 1)) == 0


def test_cancelar_pedido_que_o_professor_acabou_de_aceitar(client, app):
    """O aceite entra enquanto o cancelamento espera a trava: não pode dizer
    "cancelada" e deixar o aluno vinculado."""
    p, a = _usuario('aud_corrida_p', 'professor'), _usuario('aud_corrida_a')
    pedido = SolicitacaoVinculo(aluno_id=a.id, professor_id=p.id, status='pendente')
    db.session.add(pedido)
    db.session.commit()
    pedido_id = pedido.id

    def aceitar_antes(_professor_id):
        SolicitacaoVinculo.query.filter_by(id=pedido_id).update({'status': 'aprovado'}, synchronize_session=False)

    _entrar(client, 'aud_corrida_a')
    with patch.object(BaseService, 'travar_usuario', side_effect=aceitar_antes):
        html = client.post(f'/aluno/cancelar-solicitacao/{pedido_id}', follow_redirects=True).get_data(as_text=True)
    assert 'já foi processada' in html
    assert db.session.get(SolicitacaoVinculo, pedido_id).status != 'cancelado'

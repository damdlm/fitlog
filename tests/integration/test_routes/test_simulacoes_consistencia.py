"""Achados das simulações de 27/12/2026: janela "últimos N dias" à noite,
gráficos atrasados depois de salvar, toque duplo e catálogo guardado."""
import threading
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from flask import g
from sqlalchemy import event

from models import (db, AlunoProfessor, ExercicioUsuario, HistoricoTreino, RegistroTreino, SolicitacaoVinculo,
                    TreinoVersao, User, VersaoExercicio, VersaoGlobal)
from services.base_service import SEGUNDOS_TOQUE_DUPLO
from services.billing_service import BillingService
from services.estatistica_service import EstatisticaService
from services.exercicio_service import ExercicioService
from services.registro_service import RegistroService
from services.versao_service import VersaoService
from tests.unit.test_services.test_exercicio_service_extra import (
    _criar_exercicio_base, _criar_usuario, _criar_versao_com_treino)

SENHA = 'SenhaForte123!'


def _login(client, username):
    client.post('/auth/login', data={'username': username, 'password': SENHA})
    return client


def _registro(user, versao, tv, ex, dia, carga=50, reps=10):
    r = RegistroTreino(user_id=user.id, versao_id=versao.id, treino_versao_id=tv.id, exercicio_base_id=ex.id,
                       periodo='Dezembro/2026', semana=1,
                       data_registro=datetime.combine(dia, datetime.min.time(), tzinfo=timezone.utc))
    r.series.append(HistoricoTreino(ordem=1, carga=carga, repeticoes=reps))
    db.session.add(r)
    db.session.commit()
    return r


def _aluno_com_ficha(nome):
    u = _criar_usuario(nome)
    BillingService.iniciar_trial(u)
    v, tv = _criar_versao_com_treino(u.id)
    v.data_inicio = v.data_inicio - timedelta(days=60)
    ex = _criar_exercicio_base(f'Supino {nome}')
    db.session.add(VersaoExercicio(treino_versao_id=tv.id, exercicio_base_id=ex.id, ordem=0))
    db.session.commit()
    return u, v, tv, ex


class TestUltimosDiasANoite:
    """Das 21h à meia-noite de Brasília o dia em UTC já virou."""

    @pytest.fixture
    def noite(self):
        hoje = (datetime.now(timezone.utc) - timedelta(days=1)).date()
        with patch.object(EstatisticaService, 'hoje_brasil', staticmethod(lambda: hoje)):
            yield hoje

    def test_treino_de_hoje_conta_em_1_dia(self, client, app, noite):
        with app.app_context():
            u, v, tv, ex = _aluno_com_ficha('noite1')
            _registro(u, v, tv, ex, noite)
        _login(client, 'noite1')
        assert client.get('/api/kpis?dias=1').get_json()['treinos_realizados'] == 1
        assert client.get('/api/atividade-geral?dias=1').get_json()['total_series'] == 1

    def test_primeiro_dia_da_semana_entra_e_o_anterior_nao(self, client, app, noite):
        with app.app_context():
            u, v, tv, ex = _aluno_com_ficha('noite7')
            _registro(u, v, tv, ex, noite - timedelta(days=6))   # 1º dia da janela
            _registro(u, v, tv, ex, noite - timedelta(days=7))   # período anterior
        _login(client, 'noite7')
        kpis = client.get('/api/kpis?dias=7').get_json()
        assert kpis['treinos_realizados'] == 1
        assert client.get('/api/atividade-geral?dias=7').get_json()['total_series'] == 1

    def test_inicio_da_janela(self, noite):
        assert EstatisticaService.inicio_da_janela(1).date() == noite
        assert EstatisticaService.inicio_da_janela(30).date() == noite - timedelta(days=29)


class TestGraficosAcompanhamOTreinoSalvo:
    def test_salvar_e_excluir_limpam_o_cache_do_aluno_e_do_professor(self, app):
        from services.registro_service import CacheService
        with app.app_context():
            prof = _criar_usuario('cache_prof', tipo_usuario='professor')
            u, v, tv, ex = _aluno_com_ficha('cache_aluno')
            db.session.add(AlunoProfessor(aluno_id=u.id, professor_id=prof.id, ativo=True))
            db.session.commit()
            _registro(u, v, tv, ex, EstatisticaService.hoje_brasil())
            with patch.object(CacheService, 'invalidate_pattern') as padrao, \
                    patch.object(CacheService, 'invalidate') as chave:
                assert RegistroService.excluir_por_treino_data(
                    tv.id, v.id, EstatisticaService.hoje_brasil().isoformat(), u.id)
            assert {c.args[0] for c in padrao.call_args_list} == {
                f'estatistica:{u.id}:', f'fitbot_context:{u.id}:'}
            chave.assert_called_once_with(f'dashboard_professor:{prof.id}')

    def test_falha_no_cache_nao_atrapalha_salvar(self, app):
        from services.registro_service import CacheService
        with app.app_context():
            u, *_ = _aluno_com_ficha('cache_falha')
            with patch.object(CacheService, 'invalidate_pattern', side_effect=RuntimeError('redis fora')):
                RegistroService._invalidar_caches(u.id)


class TestToqueDuplo:
    def test_mesmo_treino_em_seguida_nao_duplica(self, client, app):
        with app.app_context():
            u, v, _tv, ex = _aluno_com_ficha('duplo_treino')
            vid, chave = v.id, f'b_{ex.id}'
        _login(client, 'duplo_treino')
        for _ in range(3):
            client.post(f'/aluno/cadastrar-treinos/{vid}/treino', data={'nome_treino': 'Peito', 'exercicios[]': [chave]})
        with app.app_context():
            assert TreinoVersao.query.filter_by(versao_id=vid, nome_treino='Peito').count() == 1

    def test_repetir_de_proposito_depois_continua_podendo(self, client, app):
        with app.app_context():
            u, v, _tv, ex = _aluno_com_ficha('duplo_depois')
            vid, chave = v.id, f'b_{ex.id}'
        _login(client, 'duplo_depois')
        dados = {'nome_treino': 'Peito', 'exercicios[]': [chave]}
        client.post(f'/aluno/cadastrar-treinos/{vid}/treino', data=dados)
        with app.app_context():
            tv = TreinoVersao.query.filter_by(versao_id=vid, nome_treino='Peito').one()
            tv.created_at = datetime.now(timezone.utc) - timedelta(seconds=SEGUNDOS_TOQUE_DUPLO + 5)
            db.session.commit()
        client.post(f'/aluno/cadastrar-treinos/{vid}/treino', data=dados)
        with app.app_context():
            assert TreinoVersao.query.filter_by(versao_id=vid, nome_treino='Peito').count() == 2

    def test_exercicio_novo_em_seguida_nao_duplica(self, client, app):
        with app.app_context():
            uid = _criar_usuario('duplo_ex').id
        _login(client, 'duplo_ex')
        for _ in range(3):
            client.post('/aluno/exercicio/novo', data={'nome': 'Puxada X', 'musculo': 'Costas'})
        with app.app_context():
            assert ExercicioUsuario.query.filter_by(usuario_id=uid, nome='Puxada X').count() == 1

    def test_usuario_repetido_no_mesmo_instante_avisa_em_vez_de_erro_500(self, client, app):
        from sqlalchemy.exc import IntegrityError
        with app.app_context():
            _criar_usuario('duplo_prof', tipo_usuario='professor')
        _login(client, 'duplo_prof')
        with patch('routes.professor_routes.db.session.flush', side_effect=IntegrityError('x', {}, Exception())):
            r = client.post('/professor/aluno/novo', data={
                'username': 'aluno_corrida', 'email': 'corrida@teste.com', 'password': SENHA,
                'confirm_password': SENHA, 'nome_completo': 'Aluno Corrida'})
        assert r.status_code in (200, 302)
        with app.app_context():
            assert User.query.filter_by(username='aluno_corrida').first() is None


class TestCatalogoGuardadoNoNavegador:
    @pytest.mark.parametrize('url', ['/aluno/catalogo-exercicios/cards', '/registrar/catalogo-avulso'])
    def test_so_baixa_de_novo_quando_muda(self, client, app, url):
        with app.app_context():
            u, *_ = _aluno_com_ficha('etag')
            uid = u.id
        _login(client, 'etag')
        primeira = client.get(url)
        etag = primeira.headers['ETag']
        assert primeira.status_code == 200 and primeira.headers['Cache-Control'] == 'private, no-cache'
        segunda = client.get(url, headers={'If-None-Match': etag})
        assert segunda.status_code == 304 and segunda.data == b'' and segunda.headers['ETag'] == etag
        # o Flask-Compress acrescenta ":br" ao ETag
        assert client.get(url, headers={'If-None-Match': etag[:-1] + ':br"'}).status_code == 304
        with app.app_context():
            db.session.add(ExercicioUsuario(usuario_id=uid, nome='Exercício recém-criado'))
            db.session.commit()
        terceira = client.get(url, headers={'If-None-Match': etag})
        assert terceira.status_code == 200 and 'Exercício recém-criado' in terceira.get_data(as_text=True)

    def test_outra_pessoa_no_mesmo_aparelho_nao_ve_a_lista_da_anterior(self, app):
        with app.app_context():
            _aluno_com_ficha('etag_a')
            _aluno_com_ficha('etag_b')
        url = '/aluno/catalogo-exercicios/cards'
        etag = _login(app.test_client(), 'etag_a').get(url).headers['ETag']
        # a fixture deixa um contexto aberto e o Flask-Login guarda o usuário nele
        g.pop('_login_user', None)
        assert _login(app.test_client(), 'etag_b').get(url, headers={'If-None-Match': etag}).status_code == 200


class TestConsultasNaoCrescem:
    @staticmethod
    def _contar(funcao):
        vistas = []

        def anotar(*args):
            vistas.append(args[2])
        event.listen(db.engine, 'before_cursor_execute', anotar)
        try:
            funcao()
        finally:
            event.remove(db.engine, 'before_cursor_execute', anotar)
        return len(vistas)

    def test_contas_do_admin(self, app):
        with app.app_context():
            def criar(i):
                BillingService.iniciar_trial(_criar_usuario(f'conta_{i}', tipo_usuario='professor'))
            for i in range(2):
                criar(i)
            db.session.expire_all()
            poucas = self._contar(BillingService.listar_contas)
            for i in range(2, 10):
                criar(i)
            db.session.expunge_all()
            assert self._contar(BillingService.listar_contas) <= poucas + 1

    def test_exercicios_da_ficha(self, app):
        with app.app_context():
            u, v, tv, _ex = _aluno_com_ficha('cons_ficha')
            for i in range(8):
                ex = _criar_exercicio_base(f'Extra {i}')
                db.session.add(VersaoExercicio(treino_versao_id=tv.id, exercicio_base_id=ex.id, ordem=i + 1))
            db.session.commit()
            vid, uid = v.id, u.id
            db.session.expunge_all()
            versao = VersaoService.get_by_id(vid, user_id=uid, load_relations=True)
            assert self._contar(lambda: [ve.exercicio.nome for t in versao.treinos for ve in t.exercicios]) == 0

    def test_nomes_por_chaves_mantem_ordem_e_chave_desconhecida(self, app):
        with app.app_context():
            u = _criar_usuario('nomes')
            a, b = _criar_exercicio_base('Aaa'), _criar_exercicio_base('Bbb')
            chaves = [f'b_{b.id}', 'b_999999', f'b_{a.id}']
            assert ExercicioService.nomes_por_chaves(chaves, u.id) == ['Bbb', 'b_999999', 'Aaa']


class TestPedidosAoMesmoTempo:
    """Só no Postgres (job "postgres" do CI): o SQLite não tem trava de linha."""

    @pytest.fixture(autouse=True)
    def _so_postgres(self, app):
        if not app.config['SQLALCHEMY_DATABASE_URI'].startswith('postgresql'):
            pytest.skip('precisa do Postgres')

    @staticmethod
    def _juntos(app, username, pedidos):
        clientes = [_login(app.test_client(), username) for _ in pedidos]
        largada, status = threading.Barrier(len(pedidos)), []

        def rodar(cliente, pedido):
            largada.wait()
            status.append(cliente.post(pedido[0], data=pedido[1]).status_code)
        linhas = [threading.Thread(target=rodar, args=par) for par in zip(clientes, pedidos)]
        for t in linhas:
            t.start()
        for t in linhas:
            t.join()
        assert max(status) < 500

    def test_criar_ficha(self, app):
        with app.app_context():
            uid = _criar_usuario('junto_ficha').id
            db.session.remove()
        self._juntos(app, 'junto_ficha',
                     [('/aluno/cadastrar-treinos/versao', {'descricao': 'x', 'divisao': 'ABC'})] * 3)
        with app.app_context():
            assert VersaoGlobal.query.filter_by(user_id=uid).count() == 1

    def test_pedir_vinculo(self, app):
        with app.app_context():
            uid = _criar_usuario('junto_aluno').id
            pid = _criar_usuario('junto_prof', tipo_usuario='professor').id
            db.session.remove()
        self._juntos(app, 'junto_aluno', [(f'/aluno/enviar-solicitacao/{pid}', {})] * 3)
        with app.app_context():
            assert SolicitacaoVinculo.query.filter_by(aluno_id=uid, professor_id=pid).count() == 1

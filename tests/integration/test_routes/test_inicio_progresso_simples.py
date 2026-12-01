"""Início do aluno (treino de hoje, semana e últimos treinos) e tela
Estatísticas simples por padrão -- Cardio, Mapa (Séries e Recuperação),
Volume por músculo e Evolução do Volume --, com as análises avançadas
ligadas por User.estatisticas_avancadas (Ajustes ou fim da própria tela)."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from models import db, User
from tests.integration.test_routes.test_lote4 import _com_trial
from tests.integration.test_routes.test_register_routes import _login
from tests.integration.test_routes.test_registro_ux_lote2 import _ficha_abc, _sessao


def _hoje():
    return datetime.now(ZoneInfo('America/Sao_Paulo')).date()


def _usuario(username):
    return User.query.filter_by(username=username).one()


class TestPreferencia:
    def test_liga_e_desliga(self, client, app):
        with app.app_context():
            _ficha_abc('pref_est')
        _login(client, 'pref_est')
        r = client.post('/api/preferencias/estatisticas', json={'avancadas': True})
        assert r.status_code == 200 and r.get_json() == {'avancadas': True}
        with app.app_context():
            assert _usuario('pref_est').estatisticas_avancadas is True
        assert client.post('/api/preferencias/estatisticas', json={'avancadas': False}).get_json() == {'avancadas': False}
        with app.app_context():
            assert _usuario('pref_est').estatisticas_avancadas is False

    def test_valor_invalido(self, client, app):
        with app.app_context():
            _ficha_abc('pref_est_inv')
        _login(client, 'pref_est_inv')
        for corpo in ({}, {'avancadas': 'sim'}, {'avancadas': 1}):
            assert client.post('/api/preferencias/estatisticas', json=corpo).status_code == 400

    def test_precisa_de_login(self, client):
        r = client.post('/api/preferencias/estatisticas', json={'avancadas': True})
        assert r.status_code in (302, 401)

    def test_novo_usuario_comeca_no_simples(self, app):
        with app.app_context():
            u, *_ = _ficha_abc('pref_est_padrao')
            assert u.estatisticas_avancadas is False

    def test_interruptor_no_ajustes(self, client, app):
        with app.app_context():
            _ficha_abc('pref_est_ajustes')
        _login(client, 'pref_est_ajustes')
        html = client.get('/aluno/dashboard').get_data(as_text=True)
        assert 'id="prefEstatisticasAvancadas"' in html and 'Mostrar análises avançadas' in html
        assert "fetch('/api/preferencias/estatisticas'" in html


class TestProgressoSimples:
    def _html(self, client, app, username, avancadas):
        with app.app_context():
            u, v, ids, ex = _ficha_abc(username)
            _sessao(u, v, ids['A'], ex, _hoje() - timedelta(days=1))
            u.estatisticas_avancadas = avancadas
            db.session.commit()
            _com_trial(username)
        _login(client, username)
        return client.get('/aluno/estatisticas').get_data(as_text=True)

    def test_simples_mostra_so_mapa_musculos_e_volume(self, client, app):
        html = self._html(client, app, 'prog_simples', False)
        for escondido in ('kpiRow', 'recordesPessoais', 'progressaoForca', 'atividade'):
            assert f'id="{escondido}" hidden' in html, escondido
        for visivel in ('barraPeriodo', 'volumeMusculo', 'filtrosEvolucao', 'filtrosModoEvolucao'):
            assert f'id="{visivel}">' in html, visivel
        assert 'data-aba="forca" aria-pressed="false" hidden' in html  # aba Força do mapa (1RM, níveis)
        assert 'est-card mb-3 mm-simples' in html and 'Evolução do Volume' in html
        alvos = re.findall(r'class="est-atalho[^"]*" href="#(\w+)"', html)
        assert alvos == ['mapaMuscular', 'volumeMusculo', 'evolucaoVolume']
        assert 'Ver estatísticas detalhadas' in html
        assert 'id="estDetalhesSwitch"\n' in html.replace('\r\n', '\n') and 'data-fl-pref-estatisticas >' in html

    def test_avancado_mostra_tudo(self, client, app):
        html = self._html(client, app, 'prog_avancado', True)
        assert 'id="kpiRow">' in html and 'id="recordesPessoais">' in html and 'id="atividade">' in html
        assert 'id="barraPeriodo">' in html and 'data-aba="forca" aria-pressed="false">' in html
        assert 'est-card mb-3 mm-simples' not in html and 'Evolução do Volume' in html
        assert 'Estatísticas detalhadas ligadas' in html and 'data-fl-pref-estatisticas checked' in html


class TestInicio:
    def test_treino_de_hoje_com_exercicios_e_semana(self, client, app):
        with app.app_context():
            u, v, ids, ex = _ficha_abc('ini_hoje')
            _sessao(u, v, ids['A'], ex, _hoje())
            nome_ex = ex.nome
            id_b = ids['B']
        _login(client, 'ini_hoje')
        html = client.get('/aluno/dashboard').get_data(as_text=True)
        card = html.split('id="iniHoje"', 1)[1].split('</section>', 1)[0]
        # já treinou A hoje: o cartão vira "Próximo treino" e sugere o B
        assert 'Próximo treino' in card and f'treino={id_b}' in card
        assert f'<li>{nome_ex}</li>' in card and '1 exercício' in card
        semana = html.split('id="iniSemana"', 1)[1].split('</section>', 1)[0]
        assert '1 de 3' in semana  # ficha A, B, C
        assert semana.count('is-feito is-hoje') == 1 and semana.count('<li>') == 7
        # evolução e mapa ficam só nas Estatísticas
        assert 'id="iniEvolucao"' not in html and 'id="iniMapa"' not in html

    def test_sem_ficha(self, client, app):
        from tests.integration.test_routes.test_observacao_exercicio_treino import _criar_usuario
        with app.app_context():
            _criar_usuario('ini_sem_ficha')
        _login(client, 'ini_sem_ficha')
        html = client.get('/aluno/dashboard').get_data(as_text=True)
        card = html.split('id="iniHoje"', 1)[1].split('</section>', 1)[0]
        assert 'Montar minha ficha' in card and '/aluno/cadastrar-treinos' in card


def test_migracao_estatisticas_avancadas(app):
    import importlib.util
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect
    spec = importlib.util.spec_from_file_location(
        'mig_est_av', 'migrations/versions/a7c3e9f1b5d2_estatisticas_avancadas.py')
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.down_revision == 'd2f6a8c4e0b3'
    with app.app_context():
        def rodar(f):
            with db.engine.begin() as conn:
                with Operations.context(MigrationContext.configure(conn)):
                    f()

        def colunas():
            return {c['name'] for c in inspect(db.engine).get_columns('users')}
        assert 'estatisticas_avancadas' in colunas()
        rodar(mig.downgrade)
        assert 'estatisticas_avancadas' not in colunas()
        rodar(mig.upgrade)
        assert 'estatisticas_avancadas' in colunas()

"""Início do aluno novo (treino de hoje, semana, evolução, mapa em
miniatura) e tela Progresso simples por padrão, com as análises avançadas
ligadas por User.estatisticas_avancadas (Ajustes ou fim da própria tela)."""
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

    def test_simples_esconde_as_analises_avancadas(self, client, app):
        html = self._html(client, app, 'prog_simples', False)
        assert 'id="volumeMusculo" hidden' in html and 'id="atividade" hidden' in html
        assert 'id="barraPeriodo" hidden' in html and 'id="filtrosModoEvolucao" hidden' in html
        assert 'data-aba="forca" aria-pressed="false" hidden' in html  # aba Força do mapa (1RM, níveis)
        assert 'est-card mb-3 mm-simples' in html and 'Volume por semana' in html
        assert 'Ver estatísticas detalhadas' in html
        assert 'id="estDetalhesSwitch"\n' in html.replace('\r\n', '\n') and 'data-fl-pref-estatisticas >' in html

    def test_avancado_mostra_tudo(self, client, app):
        html = self._html(client, app, 'prog_avancado', True)
        assert 'id="volumeMusculo">' in html and 'id="atividade">' in html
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
        assert 'id="iniMapa" hidden' in html and "fetch('/api/mapa-muscular?semana=0'" in html

    def test_evolucao_mostra_quanto_subiu(self, client, app):
        hoje = _hoje()
        with app.app_context():
            u, v, ids, ex = _ficha_abc('ini_evolui')
            for dias, carga in ((35, 40), (21, 45), (7, 50)):
                _sessao(u, v, ids['A'], ex, hoje - timedelta(days=dias), series=((carga, 10), (carga - 5, 10)))
            nome_ex = ex.nome
        _login(client, 'ini_evolui')
        html = client.get('/aluno/dashboard').get_data(as_text=True)
        card = html.split('id="iniEvolucao"', 1)[1].split('</section>', 1)[0]
        assert 'Você está evoluindo' in card
        assert f'{nome_ex}: <strong>40 → 50 kg</strong> em 4 semanas' in card

    def test_evolucao_mantida(self, client, app):
        hoje = _hoje()
        with app.app_context():
            u, v, ids, ex = _ficha_abc('ini_mantido')
            for dias in (20, 13, 6):
                _sessao(u, v, ids['A'], ex, hoje - timedelta(days=dias))
        _login(client, 'ini_mantido')
        card = client.get('/aluno/dashboard').get_data(as_text=True).split('id="iniEvolucao"', 1)[1].split('</section>', 1)[0]
        assert 'Sua evolução' in card and '<strong>40 kg</strong> mantidos nas últimas 3 sessões' in card

    def test_sem_tres_sessoes_sem_cartao_de_evolucao(self, client, app):
        with app.app_context():
            u, v, ids, ex = _ficha_abc('ini_pouco')
            _sessao(u, v, ids['A'], ex, _hoje() - timedelta(days=2))
        _login(client, 'ini_pouco')
        assert 'id="iniEvolucao"' not in client.get('/aluno/dashboard').get_data(as_text=True)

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

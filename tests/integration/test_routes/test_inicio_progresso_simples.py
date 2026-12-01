"""Início do aluno (treino de hoje, semana e últimos treinos) e tela
Estatísticas só com Cardio, Mapa (Séries e Recuperação), Volume por
músculo e Evolução do Volume."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from models import db
from tests.integration.test_routes.test_lote4 import _com_trial
from tests.integration.test_routes.test_register_routes import _login
from tests.integration.test_routes.test_registro_ux_lote2 import _ficha_abc, _sessao


def _hoje():
    return datetime.now(ZoneInfo('America/Sao_Paulo')).date()


class TestEstatisticas:
    def _html(self, client, app, username):
        with app.app_context():
            u, v, ids, ex = _ficha_abc(username)
            _sessao(u, v, ids['A'], ex, _hoje() - timedelta(days=1))
            _com_trial(username)
        _login(client, username)
        return client.get('/aluno/estatisticas').get_data(as_text=True)

    def test_so_cardio_mapa_musculos_e_volume(self, client, app):
        html = self._html(client, app, 'est_secoes')
        # saíram: resumo do topo, números do resumo, recordes, progressão
        # de força (1RM), atividade e a opção de estatísticas detalhadas
        for fora in ('class="est-hero"', 'id="kpiRow"', 'id="recordesPessoais"', 'id="progressaoForca"',
                     'id="seletor1RM"', 'id="atividade"', 'estDetalhesSwitch', 'data-fl-pref-estatisticas',
                     'Mostrar análises avançadas', 'data-aba="forca"'):
            assert fora not in html, fora
        for dentro in ('id="barraPeriodo"', 'id="mapaMuscular"', 'id="volumeMusculo"', 'id="evolucaoVolume"',
                       'data-dias="custom">Personalizado', 'data-aba="fadiga"', 'est-card mb-3 mm-simples'):
            assert dentro in html, dentro
        alvos = re.findall(r'class="est-atalho[^"]*" href="#(\w+)"', html)
        assert alvos == ['mapaMuscular', 'volumeMusculo', 'evolucaoVolume']
        # Compartilhar (imagem do volume por músculo) mora no cartão dele
        card = html.split('id="volumeMusculo"', 1)[1].split('card-body', 1)[0]
        assert 'id="btnCompartilharEstatisticas"' in card

    def test_rota_da_preferencia_nao_existe_mais(self, client, app):
        with app.app_context():
            _ficha_abc('est_sem_pref')
        _login(client, 'est_sem_pref')
        assert client.post('/api/preferencias/estatisticas', json={'avancadas': True}).status_code == 404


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

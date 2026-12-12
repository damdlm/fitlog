"""Início do aluno (treino de hoje, semana e últimos treinos) e tela
Estatísticas só com Cardio, Mapa (Séries e Recuperação), Volume por
músculo e Evolução do Volume."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from models import db, User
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
        for dentro in ('id="mapaMuscular"', 'id="volumeMusculo"', 'id="evolucaoVolume"', 'id="pesoCorporal"',
                       'data-aba="fadiga"', 'est-card mb-3 mm-simples'):
            assert dentro in html, dentro
        alvos = re.findall(r'class="est-atalho[^"]*" href="#(\w+)"', html)
        # dez/2026: entrou o quinto card, Peso corporal (pedido do dono)
        assert alvos == ['mapaMuscular', 'volumeMusculo', 'evolucaoVolume', 'pesoCorporal']
        # cada seção tem só o ícone de compartilhar (sem o texto)
        for secao, botao in (('volumeMusculo', 'btnCompartilharEstatisticas'), ('mapaMuscular', 'btnCompartilharMapa'),
                             ('evolucaoVolume', 'btnCompartilharEvolucao')):
            cab = html.split(f'id="{secao}"', 1)[1].split('card-body', 1)[0]
            m = re.search(r'id="' + botao + r'"[^>]*>(.*?)</button>', cab, re.S)
            assert m and m.group(1).strip() == '<i class="bi bi-share-fill"></i>', secao
        assert '> Compartilhar' not in html
        # texto fixo do gráfico
        assert "const DICA_EVOLUCAO = 'Barras: carga média de cada treino. Linha: volume total (peso × repetições × séries)';" in html

    def test_imagens_de_compartilhar_de_cada_secao(self):
        js = open('static/js/fitlog-share.js', encoding='utf-8').read()
        for f, tipo in (('compartilharEstatisticas', 'estatisticas'), ('compartilharEvolucao', 'evolucao'),
                        ('compartilharMapa', 'mapa'), ('compartilharCardio', 'cardio')):
            assert f"{f}: d => abrir('{tipo}', d," in js, f
        mapa = open('static/js/modules/mapa-muscular.js', encoding='utf-8').read()
        assert 'window.FitLogMapaMuscular = { carregar: carregar, paraCompartilhar: paraCompartilhar };' in mapa

    def test_descricao_do_treino_no_filtro_da_evolucao(self, client, app):
        html = self._html(client, app, 'est_desc_treino')
        assert re.search(r'data-treino="\d+" data-nome="[^"]+" data-descricao="[^"]*">A</button>', html)
        assert 'id="evolucaoTreinoDesc" hidden' in html and 'mostrarTreinoEscolhido(botaoTreino);' in html

    def test_filtros_de_periodo_so_no_volume_e_na_evolucao(self, client, app):
        html = self._html(client, app, 'est_filtros')
        # o filtro de período mora dentro do Volume por músculo (não no topo)
        topo, resto = html.split('id="cardioSemana"' if 'id="cardioSemana"' in html else 'id="mapaMuscular"', 1)
        assert 'id="barraPeriodo"' not in topo
        volume = html.split('id="volumeMusculo"', 1)[1].split('id="evolucaoVolume"', 1)[0]
        evolucao = html.split('id="filtroPeriodoEvolucao"', 1)[1].split('</div>', 1)[0]
        global_ = volume.split('id="filtroPeriodoGlobal"', 1)[1].split('</div>', 1)[0]
        for filtro in (global_, evolucao):
            assert re.findall(r'data-dias="(\w+)">([^<]+)<', filtro) == [
                ('7', '7 dias'), ('30', '30 dias'), ('90', '90 dias'), ('custom', 'Selecionar')]
        assert 'id="periodoCustom"' in volume
        # um filtro não mexe no outro
        js = html.split('function aplicarPeriodo(novo) {', 1)[1].split('\n    }', 1)[0]
        assert 'carregarMusculoStats' in js and 'carregarEvolucao' not in js and 'periodoEvolucao' not in js

    def test_rota_da_preferencia_nao_existe_mais(self, client, app):
        with app.app_context():
            _ficha_abc('est_sem_pref')
        _login(client, 'est_sem_pref')
        assert client.post('/api/preferencias/estatisticas', json={'avancadas': True}).status_code == 404


class TestOrdemDasSecoes:
    def test_peso_e_a_ultima_secao_depois_do_cardio(self, client, app):
        from tests.integration.test_routes.test_cardio import _montar
        from services.billing_service import BillingService
        with app.app_context():
            ctx = _montar('est_cardio_fim')
            BillingService.iniciar_trial(db.session.get(User, ctx['user_id']))
            db.session.commit()
        _login(client, 'est_cardio_fim')
        client.post('/registrar/registrar-treino', data={
            'treino': str(ctx['treino_id']), 'data': _hoje().isoformat(),
            f'duracao_{ctx["esteira"]}': '25', f'distancia_{ctx["esteira"]}': '8'})
        html = client.get('/aluno/estatisticas').get_data(as_text=True)
        posicoes = [html.index(f'id="{i}"') for i in ('mapaMuscular', 'volumeMusculo', 'evolucaoVolume', 'cardioSemana', 'pesoCorporal')]
        assert posicoes == sorted(posicoes)
        alvos = re.findall(r'class="est-atalho[^"]*" href="#(\w+)"', html)
        assert alvos == ['mapaMuscular', 'volumeMusculo', 'evolucaoVolume', 'cardioSemana', 'pesoCorporal']
        cab = html.split('id="cardioSemana"', 1)[1].split('card-body', 1)[0]
        assert 'id="btnCompartilharCardio"' in cab and 'window.CARDIO_SEMANA = {' in html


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
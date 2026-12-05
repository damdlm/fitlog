"""Pré-início do treino: "Selecionar dados: [ ] Último treino [ ] Melhor treino".

O servidor manda, além da última sessão (data-ultimas-detalhe), a melhor
sessão de cada exercício (data-melhor-detalhe, ExercicioService.
get_melhor_sessao_series_em_lote); com "Melhor", a tela troca os valores ao
iniciar (window.FitLogFonteCargas em registrar_treino.html).
"""
import json
import re
from datetime import timedelta
from types import SimpleNamespace

from services.estatistica_service import EstatisticaService
from services.exercicio_service import ExercicioService
from tests.integration.test_routes.test_register_routes import (
    _criar_usuario, _login, _montar_versao_com_treino_e_exercicio,
)
from tests.integration.test_routes.test_series_anteriores import _registrar


def _attr(html, nome):
    m = re.search(nome + r"='([^']*)'", html)
    assert m, f'card sem {nome}'
    return json.loads(m.group(1))


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


def _cenario(app, nome, sessoes):
    """sessoes: lista de (dias_atras, [(carga, reps), ...])."""
    with app.app_context():
        user = _criar_usuario(nome)
        versao, treino_id, ex = _montar_versao_com_treino_e_exercicio(
            user.id, EstatisticaService.hoje_brasil() - timedelta(days=60))
        for dias, series in sessoes:
            _registrar(user.id, versao.id, treino_id, ex.id, series, dias_atras=dias)
        return user.id, treino_id, SimpleNamespace(tipo='usuario', id=ex.id, prefixo='u_')


class TestMelhorSessao:
    def test_maior_carga_vence_mesmo_sendo_antiga(self, client, app):
        _, treino, _ = _cenario(app, 'fonte_carga', [
            (20, [(70, 8), (70, 6), (65, 8)]),      # melhor: 70 kg
            (10, [(60, 12), (60, 12), (60, 12)]),
            (2, [(65, 10), (65, 9), (65, 8)]),      # última
        ])
        _login(client, 'fonte_carga')
        html = client.get(f'/registrar/registrar-treino?treino={treino}').get_data(as_text=True)
        assert _attr(html, 'data-ultimas-detalhe') == [[65.0, 10], [65.0, 9], [65.0, 8]]
        assert _attr(html, 'data-melhor-detalhe') == [[70.0, 8], [70.0, 6], [65.0, 8]]

    def test_empate_na_carga_desempata_por_reps_e_volume(self, app):
        with app.app_context():
            uid, _, ex = _cenario(app, 'fonte_empate', [
                (9, [(50, 10), (50, 8)]),
                (6, [(50, 12), (45, 6)]),               # mais reps na carga máxima
                (3, [(50, 12), (40, 6)]),               # mesmas reps, menos volume
            ])
            r = ExercicioService.get_melhor_sessao_series_em_lote([ex], user_id=uid)
            assert r[f'u_{ex.id}'] == [{'carga': 50.0, 'repeticoes': 12}, {'carga': 45.0, 'repeticoes': 6}]

    def test_ignora_o_proprio_dia(self, app):
        with app.app_context():
            uid, _, ex = _cenario(app, 'fonte_hoje', [(5, [(40, 10)]), (0, [(90, 10)])])
            r = ExercicioService.get_melhor_sessao_series_em_lote(
                [ex], user_id=uid, antes_de=EstatisticaService.hoje_brasil())
            assert r[f'u_{ex.id}'] == [{'carga': 40.0, 'repeticoes': 10}]

    def test_variacoes_de_cada_serie_e_seletor_alcanca_todas(self, client, app):
        # melhor sessão com 8 séries, cargas e reps diferentes; a última tem 3
        melhor = [(80, 6), (80, 5), (75, 8), (75, 7), (70, 10), (70, 9), (60, 12), (60, 12)]
        _, treino, _ = _cenario(app, 'fonte_var', [(15, melhor), (2, [(70, 8)] * 3)])
        _login(client, 'fonte_var')
        html = client.get(f'/registrar/registrar-treino?treino={treino}').get_data(as_text=True)
        assert _attr(html, 'data-melhor-detalhe') == [[float(c), r] for c, r in melhor]
        # o seletor de séries e os campos de cada série vão até a 8ª
        assert '<option value="8"' in html
        assert re.search(r'name="carga_u_\d+_8"', html) and re.search(r'name="reps_u_\d+_8"', html)

    def test_sem_historico_lista_vazia(self, client, app):
        _, treino, _ = _cenario(app, 'fonte_vazio', [])
        _login(client, 'fonte_vazio')
        html = client.get(f'/registrar/registrar-treino?treino={treino}').get_data(as_text=True)
        assert _attr(html, 'data-melhor-detalhe') == []
        assert 'data-tem-hoje="0"' in html


class TestPreInicio:
    def test_caixas_abaixo_do_ultimo_exercicio(self, client, app):
        _, treino, _ = _cenario(app, 'fonte_ui', [(3, [(30, 10)])])
        _login(client, 'fonte_ui')
        html = client.get(f'/registrar/registrar-treino?treino={treino}').get_data(as_text=True)
        lista = html.split('class="pre-inicio-lista"')[1].split('class="pre-inicio-footer"')[0]
        assert lista.rindex('pre-inicio-item-nome') < lista.index('id="preInicioFonte"')
        rodape = lista[lista.index('id="preInicioFonte"') - 60:]
        assert 'Selecionar dados:' in rodape
        assert 'value="ultimo"' in rodape and 'Último treino' in rodape
        assert 'value="melhor"' in rodape and 'Melhor treino' in rodape
        # escondido até o JS ver que há histórico
        assert 'id="preInicioFonte"' in rodape and ' hidden>' in rodape

    def test_iniciar_aplica_a_escolha_e_avulso_tambem(self):
        tpl = _ler('templates/register/registrar_treino.html')
        play = tpl.split("btnPlay.addEventListener('click', function () {")[1][:2000]
        assert 'FitLogFonteCargas.aplicar()' in play
        assert play.index('FitLogFonteCargas.aplicar()') < play.index('overlay.remove()')
        assert 'FitLogFonteCargas.aplicarNaLinha(row)' in tpl
        modulo = tpl.split('window.FitLogFonteCargas = (function () {')[1].split('})();')[0]
        assert "'fitlog:fonteCargas:'" in modulo            # salvo no aparelho, por conta
        assert "row.dataset.temHoje === '1'" in modulo        # registro do dia não é tocado


class TestMeta:
    def test_meta_da_ficha_vai_para_o_card_e_a_opcao_aparece(self, client, app):
        from models import db, VersaoExercicio
        with app.app_context():
            _, treino, ex = _cenario(app, 'fonte_meta', [(3, [(30, 10)])])
            ve = VersaoExercicio.query.filter_by(treino_versao_id=treino).first()
            ve.meta_series, ve.meta_reps_min, ve.meta_reps_max = 4, 8, 12
            db.session.commit()
        _login(client, 'fonte_meta')
        html = client.get(f'/registrar/registrar-treino?treino={treino}').get_data(as_text=True)
        assert _attr(html, 'data-meta') == [4, 8, 12, None]
        lista = html.split('class="pre-inicio-lista"')[1].split('class="pre-inicio-footer"')[0]
        assert 'value="meta"' in lista and '> Meta' in lista

    def test_sem_meta_lista_vazia(self, client, app):
        _, treino, _ = _cenario(app, 'fonte_sem_meta', [(3, [(30, 10)])])
        _login(client, 'fonte_sem_meta')
        html = client.get(f'/registrar/registrar-treino?treino={treino}').get_data(as_text=True)
        assert _attr(html, 'data-meta') == []

    def test_meta_usa_series_topo_da_faixa_e_carga_da_meta(self):
        tpl = _ler('templates/register/registrar_treino.html')
        modulo = tpl.split('window.FitLogFonteCargas = (function () {')[1].split('\n})();')[0]
        aplicar = modulo.split('function aplicarMeta(row) {')[1].split('\n    }\n')[0]
        assert 'm[2]' in aplicar and "'.reps-input'" in aplicar     # reps = topo da faixa
        # carga da meta quando tem; sem ela fica a do último treino (já no campo)
        assert "'.carga-input'" in aplicar and 'if (carga && !vazio(m[3])) carga.value = m[3];' in aplicar
        assert "flag.value = 'uniforme'" in aplicar
        assert "v === 'meta'" in modulo                              # escolha salva aceita "meta"
        assert 'opMeta.remove()' in modulo                           # some quando nenhum exercício tem meta
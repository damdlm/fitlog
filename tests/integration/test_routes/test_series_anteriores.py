"""Coluna "Anterior" da tabela de séries (registrar treino): cada linha mostra
a série correspondente do último treino (60 × 12, 60 × 11, 60 × 9...), e não
o mesmo resumo repetido em todas.

O servidor já carrega todas as séries da última sessão
(ExercicioService.get_ultima_sessao_series_em_lote); o card
(_linha_exercicio.html) passa a lista em data-ultimas-detalhe e a tabela
(FitLogSeries.montarTabela em registrar_treino.html) usa a série n na linha n.
"""
import json
import re
from datetime import date, datetime, timedelta

from models import db, HistoricoTreino, RegistroTreino
from services.estatistica_service import EstatisticaService
from tests.integration.test_routes.test_register_routes import (
    _criar_usuario, _login, _montar_versao_com_treino_e_exercicio,
)


def _detalhe(html):
    m = re.search(r"data-ultimas-detalhe='([^']*)'", html)
    assert m, 'card sem data-ultimas-detalhe'
    return json.loads(m.group(1))


def _registrar(user_id, versao_id, treino_id, ex_id, series, dias_atras):
    r = RegistroTreino(treino_versao_id=treino_id, versao_id=versao_id, periodo='p', semana=1,
                       exercicio_usuario_id=ex_id, user_id=user_id,
                       data_registro=datetime.combine(EstatisticaService.hoje_brasil() - timedelta(days=dias_atras),
                                                     datetime.min.time()))
    db.session.add(r)
    db.session.flush()
    for ordem, (carga, reps) in enumerate(series):
        db.session.add(HistoricoTreino(registro_id=r.id, carga=carga, repeticoes=reps, ordem=ordem))
    db.session.commit()


class TestSeriesAnteriores:
    def test_cada_serie_do_ultimo_treino_vai_para_a_tela(self, client, app):
        with app.app_context():
            user = _criar_usuario('ant_series')
            versao, treino_id, ex = _montar_versao_com_treino_e_exercicio(user.id, date.today() - timedelta(days=30))
            # treino mais antigo (não deve aparecer) e o último, com reps caindo série a série
            _registrar(user.id, versao.id, treino_id, ex.id, [(55, 12)] * 4, dias_atras=9)
            _registrar(user.id, versao.id, treino_id, ex.id,
                       [(60, 12), (60, 11), (60, 9), (60, 9), (60, 8)], dias_atras=2)
            treino = treino_id
        _login(client, 'ant_series')
        html = client.get(f'/registrar/registrar-treino?treino={treino}').get_data(as_text=True)
        assert _detalhe(html) == [[60.0, 12], [60.0, 11], [60.0, 9], [60.0, 9], [60.0, 8]]
        assert 'data-ultimas-series="5"' in html

    def test_exercicio_nunca_feito_vem_vazio(self, client, app):
        with app.app_context():
            user = _criar_usuario('ant_vazio')
            _, treino_id, _ = _montar_versao_com_treino_e_exercicio(user.id, date.today() - timedelta(days=30))
        _login(client, 'ant_vazio')
        html = client.get(f'/registrar/registrar-treino?treino={treino_id}').get_data(as_text=True)
        assert _detalhe(html) == []

    def test_tabela_usa_a_serie_da_linha(self, client, app):
        with app.app_context():
            user = _criar_usuario('ant_js')
            _, treino_id, _ = _montar_versao_com_treino_e_exercicio(user.id, date.today() - timedelta(days=30))
        _login(client, 'ant_js')
        html = client.get(f'/registrar/registrar-treino?treino={treino_id}').get_data(as_text=True)
        assert "JSON.parse(row.dataset.ultimasDetalhe || 'null')" in html
        assert "tr.appendChild(el('td', 'mt3-ant', anteriorDaSerie(n)));" in html
        # série a mais que da última vez: "—"; sem o detalhe: o resumo de antes
        assert "if (!s || (s[0] == null && s[1] == null)) return '—';" in html
        assert 'if (!detalhe) return anterior;' in html

def _valores(html, chave, tipo, n):
    """Valores dos campos ocultos carga_<chave>_<i> / reps_<chave>_<i>."""
    out = []
    for i in range(1, n + 1):
        m = re.search(r'name="%s_%s_%d" class="%s-serie-input" data-serie="%d"\s*value="([^"]*)"' % (tipo, chave, i, tipo, i), html)
        out.append(m.group(1) if m else None)
    return out


def _modo(html, chave):
    return re.search(r'name="modo_series_%s" class="modo-series-flag" value="(\w+)"' % chave, html).group(1)


class TestSeriesPreenchidas:
    """Séries uma a uma já vêm com o que foi feito em cada série do último
    treino (e é isso que é salvo se a pessoa não mexer)."""

    def test_ultimo_treino_com_series_diferentes(self, client, app):
        with app.app_context():
            user = _criar_usuario('pre_dif')
            versao, treino_id, ex = _montar_versao_com_treino_e_exercicio(user.id, date.today() - timedelta(days=30))
            _registrar(user.id, versao.id, treino_id, ex.id, [(60, 12), (60, 10), (60, 8), (40, 9)], dias_atras=1)
            chave = f'u_{ex.id}'
        _login(client, 'pre_dif')
        html = client.get(f'/registrar/registrar-treino?treino={treino_id}').get_data(as_text=True)
        assert _modo(html, chave) == 'individual'
        assert _valores(html, chave, 'carga', 4) == ['60.0', '60.0', '60.0', '40.0']
        assert _valores(html, chave, 'reps', 4) == ['12', '10', '8', '9']
        assert _valores(html, chave, 'carga', 5)[4] == ''        # 5ª série (a mais): vazia, usa o valor rápido

    def test_ultimo_treino_com_series_iguais_fica_uniforme(self, client, app):
        with app.app_context():
            user = _criar_usuario('pre_igual')
            versao, treino_id, ex = _montar_versao_com_treino_e_exercicio(user.id, date.today() - timedelta(days=30))
            _registrar(user.id, versao.id, treino_id, ex.id, [(60, 12)] * 3, dias_atras=1)
            chave = f'u_{ex.id}'
        _login(client, 'pre_igual')
        html = client.get(f'/registrar/registrar-treino?treino={treino_id}').get_data(as_text=True)
        assert _modo(html, chave) == 'uniforme'
        assert _valores(html, chave, 'carga', 3) == ['', '', '']

    def test_carga_rapida_vale_para_todas_as_series(self, client, app):
        with app.app_context():
            user = _criar_usuario('pre_js')
            _, treino_id, _ = _montar_versao_com_treino_e_exercicio(user.id, date.today() - timedelta(days=30))
        _login(client, 'pre_js')
        html = client.get(f'/registrar/registrar-treino?treino={treino_id}').get_data(as_text=True)
        assert "const classe = campo.classList.contains('carga-input') ? '.carga-serie-input' : '.reps-serie-input';" in html
        assert 'row.querySelectorAll(classe).forEach(function (o) { o.value = campo.value; });' in html
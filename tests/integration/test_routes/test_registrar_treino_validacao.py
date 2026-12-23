"""Registrar treino com valores errados, ao mesmo tempo ou por cima de outro.

O que se garante: valor preenchido que não serve recusa o treino inteiro com
o motivo, sem descartar nada em silêncio e sem mexer no que já estava salvo.
No navegador: tests/ux/registro_treino.py.
"""
import os
import re
import threading
from datetime import date, datetime

import pytest

from models import ExercicioUsuario, HistoricoTreino, Musculo, RegistroTreino, TreinoVersao, User, VersaoExercicio, db
from services.billing_service import BillingService
from services.cardio import segundos_do_campo
from services.registro_service import RegistroService
from tests.integration.test_routes.test_register_routes import (
    _criar_usuario, _login, _montar_versao_com_treino_e_exercicio,
)
from utils import date_utils
from utils.validators import ler_carga_e_reps, ler_numero

DIA = '2026-01-05'


@pytest.fixture
def ficha(client, app):
    """Um exercício de força (u_<ex>) e um de cardio (u_<cardio>)."""
    with app.app_context():
        u = _criar_usuario('valida_treino')
        _versao, treino_id, ex = _montar_versao_com_treino_e_exercicio(u.id)
        cardio = ExercicioUsuario(usuario_id=u.id, nome='Esteira', modo_registro='tempo')
        db.session.add(cardio)
        db.session.flush()
        db.session.add(VersaoExercicio(treino_versao_id=treino_id, exercicio_usuario_id=cardio.id, ordem=5))
        db.session.commit()
        dados = {'uid': u.id, 'treino': treino_id, 'ex': f'u_{ex.id}', 'cardio': f'u_{cardio.id}'}
    _login(client, 'valida_treino')

    def salvar(carga=None, reps=None, dia=DIA, **outros):
        campos = {'treino': str(dados['treino']), 'data': dia}
        if carga is not None:
            campos.update({f"carga_{dados['ex']}": carga, f"reps_{dados['ex']}": reps})
        campos.update(outros)
        with client.session_transaction() as s:
            s.pop('_flashes', None)
        r = client.post('/registrar/registrar-treino', data=campos)
        with client.session_transaction() as s:
            avisos = ' '.join(m for _c, m in s.pop('_flashes', []))
        return r, avisos

    def gravado(dia=DIA):
        with app.app_context():
            return [(float(h.carga) if h.carga is not None else None, h.repeticoes)
                    for h in HistoricoTreino.query.join(RegistroTreino).filter(
                        RegistroTreino.user_id == dados['uid'],
                        RegistroTreino.data_registro == datetime.strptime(dia, '%Y-%m-%d')).order_by(HistoricoTreino.ordem)]
    dados.update(salvar=salvar, gravado=gravado)
    return dados


@pytest.mark.parametrize('carga, reps, trecho', [
    ('3o', '10', 'carga'), ('-5', '10', 'carga'), ('99999', '10', 'carga'), ('nan', '10', 'carga'),
    ('inf', '10', 'carga'), ('1e400', '10', 'carga'), ('9' * 40, '10', 'carga'),
    ('30', '10,5', 'repetições'), ('30', '-1', 'repetições'), ('30', '150', 'repetições'), ('30', '9' * 25, 'repetições'),
])
def test_valor_errado_explica_e_preserva_o_que_estava_salvo(ficha, carga, reps, trecho):
    ficha['salvar']('30', '10')
    r, aviso = ficha['salvar'](carga, reps)
    assert r.status_code == 302 and 'Nada foi salvo' in aviso and trecho in aviso
    assert ficha['gravado']() == [(30, 10)] * 3


@pytest.mark.parametrize('carga, reps, esperado', [
    ('12,5', '10', (12.5, 10)), (' 12.5 ', '10', (12.5, 10)), ('0', '15', (0, 15)), ('30.55', '10.0', (30.6, 10)),
    ('1000', '100', (1000, 100)),
])
def test_valor_bom_em_qualquer_formato(ficha, carga, reps, esperado):
    _r, aviso = ficha['salvar'](carga, reps)
    assert 'Treino salvo' in aviso
    assert ficha['gravado']() == [esperado] * 3


def test_serie_individual_errada_diz_qual(ficha):
    ex = ficha['ex']
    extra = {f'modo_series_{ex}': 'individual', f'num_series_{ex}': '3', f'reps_{ex}_1': '12', f'carga_{ex}_2': '5000'}
    _r, aviso = ficha['salvar']('30', '10', **extra)
    assert 'série 2' in aviso and not ficha['gravado']()
    extra[f'carga_{ex}_2'] = ''   # vazio herda o valor do card
    ficha['salvar']('30', '10', **extra)
    assert ficha['gravado']() == [(30, 12), (30, 10), (30, 10)]


@pytest.mark.parametrize('series', ['0', '11', 'x', '2.5'])
def test_numero_de_series_errado(ficha, series):
    _r, aviso = ficha['salvar']('30', '10', **{f"num_series_{ficha['ex']}": series})
    assert 'séries' in aviso and not ficha['gravado']()


def test_nao_apontado_do_calendario_continua_ignorado(ficha):
    """O calendário manda 0/0/0 nos exercícios que a pessoa não fez."""
    ficha['salvar']('0', '0', **{f"num_series_{ficha['ex']}": '0', f"duracao_{ficha['cardio']}": '20:00'})
    assert ficha['gravado']() == [(None, None)]


@pytest.mark.parametrize('tempo, km', [('nan', ''), ('inf', ''), ('²:10', ''), ('99:99:99', ''), ('2000', ''),
                                       ('20:00', 'nan'), ('20:00', '900'), ('1' * 5000, ''), ('9' * 5000 + ':00', '')])
def test_cardio_errado(ficha, tempo, km):
    r, aviso = ficha['salvar'](**{f"duracao_{ficha['cardio']}": tempo, f"distancia_{ficha['cardio']}": km})
    assert r.status_code == 302 and 'Esteira' in aviso and not ficha['gravado']()


@pytest.mark.parametrize('tempo', ['inf', '1e400', 'nan', 'x', '-3'])
def test_cronometro_estranho_nao_derruba(ficha, tempo):
    _r, aviso = ficha['salvar']('30', '10', tempo_treino=tempo)
    assert 'Treino salvo' in aviso


def test_mover_para_dia_que_ja_tem_o_treino(ficha):
    ficha['salvar']('30', '10')
    ficha['salvar']('77', '7', dia='2026-01-06')
    _r, aviso = ficha['salvar']('30', '10', dia='2026-01-06', data_original=DIA)
    assert 'já tem este treino' in aviso
    assert ficha['gravado']() == [(30, 10)] * 3 and ficha['gravado']('2026-01-06') == [(77, 7)] * 3
    _r, aviso = ficha['salvar']('31', '10', dia='2026-01-07', data_original=DIA)   # dia livre: move
    assert 'Treino salvo' in aviso and not ficha['gravado']() and ficha['gravado']('2026-01-07') == [(31, 10)] * 3


@pytest.mark.skipif(not os.environ.get('TEST_DATABASE_URL', '').startswith('postgres'),
                    reason='a trava só existe no Postgres')
def test_salvar_ao_mesmo_tempo_nao_duplica(ficha, app):
    with app.app_context():
        versao = db.session.get(TreinoVersao, ficha['treino']).versao_id
    ex = int(ficha['ex'][2:])

    def salvar(i):
        with app.app_context():
            RegistroService.salvar_registros(ficha['treino'], versao, 'Janeiro/2026', 2, {ficha['ex']: {
                'carga': 20 + i, 'repeticoes': 10, 'num_series': 3, 'tipo': 'usuario', 'exercicio_id': ex,
                'data_registro': date(2026, 1, 5)}}, user_id=ficha['uid'])
    for _ in range(5):
        juntos = [threading.Thread(target=salvar, args=(i,)) for i in range(5)]
        [t.start() for t in juntos]
        [t.join() for t in juntos]
        assert len(ficha['gravado']()) == 3


def test_numeros():
    assert ler_numero(' 1,5 ') == 1.5 and ler_numero('nan') is None and ler_numero(None) is None and ler_numero('') is None
    assert ler_carga_e_reps('10', '8') == (10, 8, None)
    assert segundos_do_campo('12:30') == 750 and segundos_do_campo('٣:10') is None


def test_hoje_e_o_de_brasilia(monkeypatch):
    """23h em Brasília já é amanhã em UTC: amanhã não pode ser aceito."""
    monkeypatch.setattr(date_utils, '_agora_brasil', lambda: datetime(2026, 1, 5, 23, 0))
    assert date_utils.validar_data('2026-01-05')[0] and not date_utils.validar_data('2026-01-06')[0]


# --- outras rotas que respondiam erro 500 a pedido inválido ---------------

@pytest.mark.parametrize('metodo, rota, corpo', [
    ('post', '/api/reordenar-exercicios', {'versao_id': [1], 'treino_codigo': 5, 'nova_ordem': [1, None]}),
    ('post', '/api/reordenar-exercicios', {'versao_id': 1, 'treino_codigo': 'A', 'nova_ordem': ['b_x']}),
    ('post', '/api/criar-exercicio', {'nome': ['x']}),
    ('post', '/api/criar-exercicio', {'nome': 'x' * 300}),
    ('get', '/registrar/api/treinos-por-data?data=2026-02-30', None),
])
def test_pedido_invalido_e_400(client, ficha, metodo, rota, corpo):
    r = client.open(rota, method=metodo.upper(), json=corpo)
    assert r.status_code == 400, r.get_data(as_text=True)[:200]


def test_caractere_nulo_na_url(client):
    """O Postgres recusa %00 em texto; robôs mandam isso o tempo todo."""
    assert client.get('/professor/pagina/%00').status_code == 404


@pytest.mark.parametrize('filtro', ['dias=99999999999', 'inicio=0001-01-01&fim=9999-12-31'])
@pytest.mark.parametrize('rota', ['/api/kpis', '/api/musculo-stats', '/api/progresso', '/api/recordes-pessoais'])
def test_periodo_absurdo(client, app, ficha, rota, filtro):
    with app.app_context():
        BillingService.iniciar_trial(db.session.get(User, ficha['uid']))   # as APIs exigem plano
    assert client.get(f'{rota}?{filtro}').status_code == 200


def test_editar_exercicio_com_id_invalido(client, ficha):
    r = client.post('/admin/editar/exercicio', data={'id': 'abc', 'nome': 'x'}, headers={'X-Requested-With': 'XMLHttpRequest'})
    assert r.status_code == 200 and r.get_json()['success'] is False


def test_exercicio_nao_cria_musculo_para_todo_mundo(client, app, ficha):
    """A lista de músculos é uma só: nome inventado vira "Outros"."""
    r = client.post('/api/criar-exercicio', json={'nome': 'Meu exercício', 'musculo': 'Nome inventado'})
    with app.app_context():
        assert db.session.get(ExercicioUsuario, r.get_json()['id']).musculo_ref.nome_exibicao == 'Outros'
        assert not Musculo.query.filter_by(nome_exibicao='Nome inventado').count()


def test_perfil_corrige_a_data_de_nascimento(client, app, ficha):
    pagina = client.get('/auth/profile').get_data(as_text=True)
    email = re.search(r'name="email"[^>]*value="([^"]+)"', pagina)[1]
    for enviado, esperado in (('1994-03-02', date(1994, 3, 2)), ('2026-01-01', date(1994, 3, 2)),
                              ('abc', date(1994, 3, 2)), ('', date(1994, 3, 2)), ('1990-05-06', date(1990, 5, 6))):
        client.post('/auth/profile/update', data={'email': email, 'data_nascimento': enviado})
        with app.app_context():
            assert db.session.get(User, ficha['uid']).data_nascimento == esperado, enviado

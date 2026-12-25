"""Toda rota do app, com valores estranhos em cada campo: nenhuma pode dar erro 500.

As rotas e os campos saem do próprio código (url_map + campos lidos pela
função), então uma rota nova já entra aqui sozinha. No CI roda também no
Postgres, que recusa textos e números que o SQLite aceita.
"""
import inspect
import json
import re

import pytest
import requests

import services.fitbot_service as fitbot
from models import db, ExercicioUsuario, User, VersaoGlobal, TreinoVersao, VersaoExercicio
from services.billing_service import BillingService
from utils.format_utils import data_atual

TEXTOS = ['', '-1', '1e999', '9' * 25, 'abc', '²', 'a\x00b', 'x' * 5000, '9999-12-31', '2026-02-30']
JSONS = [None, True, -1, 1.5, 10 ** 30, [None], [[1]], {'a': 1}, '\ud83d', 'a\x00b', 'x' * 5000]
# Saem da sessão, apagam a conta, abrem um navegador (imagem) ou servem arquivo.
FORA = {'auth.logout', 'static', 'privacidade.excluir_conta', 'compartilhar.imagem', 'exercicios_media', 'professores_media'}
PAPEIS = {'admin': 'adm', 'financeiro': 'adm', 'professor': 'prof'}


@pytest.fixture
def mundo(app, monkeypatch):
    """Um de cada: aluna com ficha, professor e admin. Sem internet."""
    def sem_rede(*a, **k):
        raise requests.exceptions.ConnectionError('teste')
    monkeypatch.setattr(requests.Session, 'request', sem_rede)
    monkeypatch.setattr(fitbot.time, 'sleep', lambda s: None)
    monkeypatch.setattr('services.privacidade_service.PrivacidadeService.tem_consentimento_fitbot', staticmethod(lambda u: True))
    app.config.update(PROPAGATE_EXCEPTIONS=False, TESTING=False)
    from extensions import limiter
    monkeypatch.setattr(limiter, 'enabled', False)

    ids = {}
    for nome in ('ana', 'prof', 'adm'):
        u = User(username=nome, email=f'{nome}@t.com', tipo_usuario='professor' if nome == 'prof' else 'aluno', is_admin=nome == 'adm')
        u.set_password('SenhaForte123!')
        db.session.add(u)
        db.session.flush()
        BillingService.iniciar_trial(u, commit=False)
        ids[nome] = u.id
    from models import AlunoProfessor
    ex = ExercicioUsuario(usuario_id=ids['ana'], nome='Prancha')
    v = VersaoGlobal(numero_versao=1, descricao='F', divisao='A', user_id=ids['ana'], data_inicio=data_atual())
    db.session.add_all([AlunoProfessor(aluno_id=ids['ana'], professor_id=ids['prof']), ex, v])
    db.session.flush()
    t = TreinoVersao(versao_id=v.id, codigo='A', nome_treino='A', descricao_treino='A')
    db.session.add(t)
    db.session.flush()
    db.session.add(VersaoExercicio(treino_versao_id=t.id, exercicio_usuario_id=ex.id, ordem=0))
    db.session.commit()
    return {'aluno_id': ids['ana'], 'usuario_id': ids['ana'], 'professor_id': ids['prof'], 'versao_id': v.id,
            'treino_versao_id': t.id, 'exercicio_id': ex.id, 'chave': f'u_{ex.id}'}


def _campos(funcao, chave):
    fonte = inspect.getsource(inspect.unwrap(funcao))
    campos = set(re.findall(r"""(?:get|getlist|texto_de\(dados,)\(?\s*["']([\w\[\]]+)["']""", fonte))
    if 'exercicios[]' in campos:
        campos |= {f'{c}_{chave}' for c in ('meta_carga', 'meta_reps', 'meta_series', 'observacao')}
    if '_extrair_dados_exercicio' in fonte:
        campos |= {f'{c}_{chave}' for c in ('carga', 'reps', 'num_series')} | {f'modo_series_{chave}'}
    return sorted(campos), 'json' in fonte


def test_nenhuma_rota_da_erro_500(app, mundo):
    clientes = {}
    for nome in ('ana', 'prof', 'adm'):
        clientes[nome] = app.test_client()
        clientes[nome].post('/auth/login', data={'username': nome, 'password': 'SenhaForte123!'})
    normais = {'treino': str(mundo['treino_versao_id']), 'data': data_atual().isoformat(), 'exercicios[]': mundo['chave'],
               'nome_treino': 'A', 'nome': 'Remada', 'versao_id': mundo['versao_id'], 'treino_codigo': 'A', 'nova_ordem': [mundo['chave']],
               'mensagem': 'oi', 'peso_kg': '80', 'acao': 'planos'}
    # As que apagam ou encerram algo ficam para o fim.
    regras = sorted((r for r in app.url_map.iter_rules() if r.endpoint not in FORA),
                    key=lambda r: (bool(re.search('excluir|remover|finalizar|desativar|apagar', r.rule)), r.rule))
    # Número gigante: o driver do SQLite estoura antes do banco; no Postgres
    # (produção) vira erro do banco, que o app trata.
    sqlite = db.engine.name == 'sqlite'
    textos, jsons = [[v for v in vs if not (sqlite and len(str(v)) in (25, 31))] for vs in (TEXTOS, JSONS)]
    falhas, chamadas = [], 0
    for regra in regras:
        cliente = clientes[PAPEIS.get(regra.endpoint.split('.')[0], 'ana')]
        args = {a: mundo.get(a, 1 if a.endswith('_id') else 'avaliacao' if a == 'tipo' else 'x') for a in regra.arguments}
        with app.test_request_context():
            url = app.url_for(regra.endpoint, **args)
        campos, le_json = _campos(app.view_functions[regra.endpoint], mundo['chave'])
        base = {c: normais[c] for c in campos if c in normais}
        for metodo in regra.methods - {'HEAD', 'OPTIONS'}:
            pedidos = [{}]
            for c in campos:
                if metodo == 'GET':
                    pedidos += [{'query_string': {**base, c: v}} for v in textos]
                else:
                    if le_json:
                        pedidos += [{'data': json.dumps({**base, c: v}), 'content_type': 'application/json'} for v in jsons]
                    else:
                        pedidos += [{'data': {**base, c: v}} for v in textos]
            for p in pedidos:
                chamadas += 1
                status = cliente.open(url, method=metodo, **p).status_code
                if status >= 500 and status != 503:   # 503: provedor externo fora
                    falhas.append(f'{status} {metodo} {regra.rule} {str(p)[:120]}')
    assert not falhas, f'{len(falhas)} de {chamadas}:\n' + '\n'.join(falhas[:30])
    assert chamadas > 2000, chamadas   # se cair, a busca dos campos quebrou

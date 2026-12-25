"""Valor digitado errado: a tela diz o que está errado e não estraga o que
já estava salvo (revisão de 25/12/2026).

Cada teste reproduz uma falha que existia: chat com erro 500, preço de R$ 1.090
por falta da vírgula, CPF errado que a tela não pedia de novo, meta da ficha
que sumia em silêncio, aluno criado com um usuário que não entrava.
"""
import base64
import json

import pytest
import requests

import services.fitbot_service as fitbot
from models import db, AlunoProfessor, ExercicioSistema, ExercicioUsuario, Plano, TreinoVersao, User, VersaoExercicio, VersaoGlobal
from services.billing_service import BillingService
from services.configuracao_service import ConfiguracaoService
from services.privacidade_service import PrivacidadeService
from utils.format_utils import data_atual
from utils.validators import erro_telefone, validar_cep, validar_cpf_cnpj, validar_telefone_br

SENHA = 'SenhaForte123!'


def _user(nome, tipo='aluno', **campos):
    u = User(username=nome, email=f'{nome}@teste.com', tipo_usuario=tipo, nome_completo=nome.title(), **campos)
    u.set_password(SENHA)
    db.session.add(u)
    db.session.commit()
    BillingService.iniciar_trial(u)
    return u.id


def _entrar(client, nome):
    client.post('/auth/login', data={'username': nome, 'password': SENHA})
    _avisos(client)


def _avisos(client):
    with client.session_transaction() as s:
        return ' '.join(m for _, m in s.pop('_flashes', []))


# ------------------------------------------------------------------
# FitBot e contato: corpo fora do formato
# ------------------------------------------------------------------
@pytest.fixture
def ia(app, client, monkeypatch):
    """Usuária que já autorizou a IA; devolve o que foi mandado para ela."""
    enviado = []

    class Resposta:
        status_code = 200

        def json(self):
            return {'choices': [{'message': {'content': 'ok'}}], 'candidates': [{'content': {'parts': [{'text': 'ok'}]}}]}

    monkeypatch.setattr(fitbot._SESSION, 'post', lambda url, **k: enviado.append(k['json']) or Resposta())
    monkeypatch.setattr(PrivacidadeService, 'tem_consentimento_fitbot', staticmethod(lambda uid: True))
    app.config.update(GROQ_API_KEY='x', GEMINI_API_KEY='x', OPENAI_API_KEY='x')
    _user('ana')
    _entrar(client, 'ana')
    return enviado


ESTRANHOS = [True, -1, 1.5, [1], [None], {'a': 1}, [{'a': 1}]]


@pytest.mark.parametrize('campo', ['mensagem', 'imagem_base64', 'historico', 'aluno_id'])
def test_chat_com_tipo_errado_nao_quebra(client, app, ia, campo):
    for valor in ESTRANHOS[:4]:   # 4 por minuto é o limite por pessoa
        r = client.post('/fitbot/chat', json={'mensagem': 'oi', campo: valor})
        assert r.status_code in (200, 400), (campo, valor, r.status_code)
        assert r.get_json()['resposta']


@pytest.mark.parametrize('valor', ESTRANHOS[4:] + [float('inf')])
def test_historico_e_aluno_estranhos(client, ia, valor):
    assert client.post('/fitbot/chat', json={'mensagem': 'oi', 'historico': valor, 'aluno_id': valor}).status_code == 200


def test_historico_enorme_e_cortado_antes_da_ia(client, ia):
    client.post('/fitbot/chat', json={'mensagem': 'oi', 'historico': [{'papel': 'usuario', 'texto': 'x' * 200_000}] * 50})
    assert len(str(ia[0]['messages'])) < 40_000


def test_arquivo_que_nao_e_foto_nao_gasta_chamada(client, ia):
    r = client.post('/fitbot/chat', json={'imagem_base64': base64.b64encode(b'%PDF-1.7 nada').decode()})
    assert 'imagem' in r.get_json()['resposta'] and not ia
    r = client.post('/fitbot/chat', json={'imagem_base64': base64.b64encode(b'\xff\xd8\xff\xe0foto').decode()})
    assert r.status_code == 200 and len(ia) == 1


def test_resposta_vazia_das_duas_ias_vira_aviso(client, ia, monkeypatch):
    class Nada:
        status_code = 200

        def json(self):
            return {'choices': [{'message': {'content': None}}], 'candidates': None}
    monkeypatch.setattr(fitbot._SESSION, 'post', lambda url, **k: Nada())
    foto = base64.b64encode(b'\xff\xd8\xff\xe0foto').decode()
    for corpo in ({'mensagem': 'oi'}, {'imagem_base64': foto}):
        r = client.post('/fitbot/chat', json=corpo)
        assert r.status_code == 503 and r.get_json()['resposta']


def test_muitas_perguntas_no_minuto_explica_em_json(client, ia):
    r = [client.post('/fitbot/chat', json={'mensagem': 'oi'}) for _ in range(5)][-1]
    assert r.status_code == 429 and 'Espere um pouco' in r.get_json()['resposta']


@pytest.mark.parametrize('valor', ESTRANHOS)
def test_contato_com_tipo_errado(client, app, valor):
    _user('ana')
    _entrar(client, 'ana')
    assert client.post('/contato/enviar', json={'mensagem': valor}).status_code in (400, 429)
    assert client.post('/contato/publico/enviar', json={'nome': valor, 'email': valor, 'mensagem': valor}).status_code in (400, 429)


def test_caractere_nulo_e_recusado(client, app):
    _user('ana')
    _entrar(client, 'ana')
    assert client.post('/aluno/exercicio/novo', data={'nome': 'a\x00b', 'musculo': 'Peito'}).status_code == 400
    assert client.get('/api/buscar-musculo?nome=%00').status_code == 400
    r = client.post('/api/criar-exercicio', data=json.dumps({'nome': 'Remada\x00 nova', 'descricao': '\ud83d'}),
                    content_type='application/json')
    assert r.status_code == 200
    assert ExercicioUsuario.query.one().nome == 'Remada nova'


# ------------------------------------------------------------------
# Dados de cobrança
# ------------------------------------------------------------------
@pytest.mark.parametrize('texto,certo', [
    ('529.982.247-25', '52998224725'), ('52998224725', '52998224725'), ('52998224726', None), ('52998227425', None),
    ('11111111111', None), ('5299822472', None), ('', None), (None, None),
    ('11.222.333/0001-81', '11222333000181'), ('11222333000182', None), ('00000000000000', None),
])
def test_cpf_e_cnpj(texto, certo):
    assert validar_cpf_cnpj(texto) == certo


def test_cpf_pega_todo_erro_de_um_digito_e_quase_toda_inversao():
    certo = '52998224725'
    trocas = [certo[:i] + d + certo[i + 1:] for i in range(11) for d in '0123456789' if d != certo[i]]
    assert not any(validar_cpf_cnpj(t) for t in trocas)
    inversoes = [certo[:i] + certo[i + 1] + certo[i] + certo[i + 2:] for i in range(10) if certo[i] != certo[i + 1]]
    assert not any(validar_cpf_cnpj(t) for t in inversoes)


@pytest.mark.parametrize('texto,certo', [
    ('(11) 98765-4321', '11987654321'), ('+55 11 98765-4321', '11987654321'), ('1132654321', '1132654321'),
    ('98765-4321', None), ('11999999999', None), ('00987654321', None), ('11187654321', None), ('abc', None), ('', None),
])
def test_telefone_de_cobranca(texto, certo):
    assert validar_telefone_br(texto) == certo


def test_cep_e_telefone_opcional():
    assert validar_cep('01310-100') == '01310100'
    assert not any(validar_cep(v) for v in ('00000000', '1310100', '013101000', '', None))
    assert not any(erro_telefone(v) for v in ('', None, '(11) 98765-4321', '+351 912 345 678'))
    assert all(erro_telefone(v) for v in ('abc', '1199', '11 98765-4321 ramal 2'))


class TestDadosRecusados:
    CERTOS = {'telefone': '11987654321', 'endereco_cep': '01310100', 'endereco_numero': '10'}

    @pytest.fixture(autouse=True)
    def _tela(self, app, client):
        db.session.add(Plano(codigo='aluno_fit', nome='Plano Fit', tipo_usuario='aluno', preco_centavos=599))
        db.session.commit()
        ConfiguracaoService.set_cobranca_ativa(True)
        app.config['ASAAS_API_KEY'] = 'x'

    def test_cpf_com_digito_trocado_nao_e_salvo(self, client):
        uid = _user('ana', **self.CERTOS)
        _entrar(client, 'ana')
        client.post('/billing/assinar', data={'cpf_cnpj': '52998224726'})
        assert 'CPF/CNPJ' in _avisos(client)
        assert db.session.get(User, uid).cpf_cnpj is None

    def test_quem_ja_ficou_com_cpf_errado_consegue_corrigir(self, client):
        _user('ana', cpf_cnpj='52998224726', **self.CERTOS)
        _entrar(client, 'ana')
        html = client.get('/billing/minha-assinatura').get_data(as_text=True)
        assert 'name="cpf_cnpj"' in html and 'name="telefone"' not in html

    def test_asaas_recusou_mostra_o_motivo_e_pede_de_novo(self, client, monkeypatch):
        uid = _user('ana', cpf_cnpj='52998224725', **self.CERTOS)
        _entrar(client, 'ana')
        resp = requests.Response()
        resp.status_code, resp._content = 400, '{"errors":[{"code":"x","description":"O CPF/CNPJ informado é inválido."}]}'.encode()
        monkeypatch.setattr(requests, 'post', lambda *a, **k: resp)
        client.post('/billing/assinar', data={'forma_pagamento': 'pix'})
        assert 'O CPF/CNPJ informado é inválido.' in _avisos(client)
        db.session.expire_all()
        u = db.session.get(User, uid)
        assert u.cpf_cnpj is None and u.endereco_cep == '01310100'


# ------------------------------------------------------------------
# Admin: preço e cortesia
# ------------------------------------------------------------------
@pytest.fixture
def admin(app, client):
    db.session.add_all([Plano(codigo=c, nome=n, tipo_usuario='professor', preco_centavos=p) for c, n, p in (
        ('aluno_fit', 'Plano Fit', 599), ('professor_pro', 'Plano Pró', 1090), ('professor_premium', 'Plano Premium', 2990))])
    db.session.commit()
    _user('adm', is_admin=True)
    _entrar(client, 'adm')


def _precos():
    db.session.expire_all()
    return {p.codigo: p.preco_centavos for p in Plano.query.all()}


@pytest.mark.parametrize('pro', ['1090', '0,01', '99999999999', '10,905', 'abc', ''])
def test_preco_digitado_errado_nao_muda_nenhum(client, admin, pro):
    antes = _precos()
    client.post('/admin/telas-controladas', data={
        'acao': 'planos', 'preco_aluno_fit': '6,99', 'preco_professor_pro': pro, 'preco_professor_premium': '29,90'})
    assert 'Plano Pró' in _avisos(client) and _precos() == antes


def test_cortesia_com_ano_errado(client, admin):
    uid = _user('ana')
    for ano in ('2206', '9999'):
        client.post(f'/admin/contas/{uid}/cortesia', data={'ate': f'{ano}-12-31'})
        assert 'Confira o ano' in _avisos(client)
    assert not db.session.get(User, uid).assinatura.cortesia_vigente()


# ------------------------------------------------------------------
# Ficha, exercício, aluno, página do professor, perfil
# ------------------------------------------------------------------
@pytest.fixture
def ficha(app, client):
    uid = _user('ana')
    ex = ExercicioSistema(id_original='t1', nome='Supino', modo_registro='carga')
    v = VersaoGlobal(numero_versao=1, descricao='F', divisao='A', user_id=uid, data_inicio=data_atual())
    db.session.add_all([ex, v])
    db.session.flush()
    t = TreinoVersao(versao_id=v.id, codigo='A', nome_treino='A', descricao_treino='A')
    db.session.add(t)
    db.session.flush()
    db.session.add(VersaoExercicio(treino_versao_id=t.id, exercicio_base_id=ex.id, ordem=0,
                                   meta_series=3, meta_reps_min=10, meta_reps_max=10, meta_carga=20))
    db.session.commit()
    _entrar(client, 'ana')
    return f'/aluno/versao/{v.id}/treino/{t.id}', f'/aluno/cadastrar-treinos/{v.id}/treino/{t.id}', f'b_{ex.id}'


@pytest.mark.parametrize('campo,valor', [
    ('reps', '150'), ('reps', '10,5'), ('reps', '1O'), ('reps', '-3'),
    ('carga', '5000'), ('carga', 'abc'), ('carga', '-5'), ('series', '11'), ('series', '3.5')])
def test_meta_errada_avisa_e_mantem_a_que_havia(client, ficha, campo, valor):
    for url in ficha[:2]:
        dados = {'nome_treino': 'A', 'exercicios[]': ficha[2], f'meta_reps_{ficha[2]}': '12',
                 f'meta_carga_{ficha[2]}': '25', f'meta_series_{ficha[2]}': '4', f'meta_{campo}_{ficha[2]}': valor}
        client.post(url, data=dados)
        aviso = _avisos(client)
        assert 'Nada foi salvo' in aviso and valor in aviso and 'sucesso' not in aviso
        db.session.expire_all()
        ve = VersaoExercicio.query.one()
        assert (ve.meta_series, ve.meta_reps_min, float(ve.meta_carga)) == (3, 10, 20.0)


def test_meta_vazia_zero_e_com_virgula(client, ficha):
    url, _, ch = ficha
    client.post(url, data={'nome_treino': 'A', 'exercicios[]': ch, f'meta_carga_{ch}': '14,3', f'meta_reps_{ch}': '0', f'meta_series_{ch}': ''})
    db.session.expire_all()
    ve = VersaoExercicio.query.one()
    assert (ve.meta_series, ve.meta_reps_min, float(ve.meta_carga)) == (None, None, 14.3)


@pytest.mark.parametrize('nome', ['', '   ', 'x' * 201])
def test_exercicio_nao_perde_o_nome_ao_editar(client, app, nome):
    uid = _user('ana')
    ex = ExercicioUsuario(usuario_id=uid, nome='Prancha')
    db.session.add(ex)
    db.session.commit()
    _entrar(client, 'ana')
    client.post(f'/aluno/exercicio/{ex.id}', data={'nome': nome, 'musculo': 'Abdômen'})
    assert 'Nome' in _avisos(client)
    db.session.expire_all()
    assert ExercicioUsuario.query.one().nome == 'Prancha'


@pytest.mark.parametrize('digitado,criado', [('Maria.Silva ', 'maria.silva'), ('joão silva', None), ('ana@x.com', None), ('jo', None)])
def test_aluno_novo_entra_com_o_usuario_que_recebeu(client, app, digitado, criado):
    _user('prof', 'professor')
    _entrar(client, 'prof')
    client.post('/professor/aluno/novo', data={'username': digitado, 'email': 'novo@teste.com', 'password': 'treino bom 77',
                                               'nome_completo': 'Novo', 'telefone': '11987654321'})
    novo = User.query.filter_by(email='novo@teste.com').first()
    assert (novo.username if novo else None) == criado
    if criado:
        r = app.test_client().post('/auth/login', data={'username': digitado, 'password': 'treino bom 77'})
        assert '/auth/login' not in r.headers['Location']
        assert AlunoProfessor.query.filter_by(aluno_id=novo.id).count() == 1


def test_cep_errado_nao_apaga_o_anterior(client, app):
    uid = _user('prof', 'professor', endereco_cep='01310100')
    _entrar(client, 'prof')
    client.post('/professor/pagina/editar', data={'endereco_cep': '0131010', 'bio': 'nova'})
    assert 'Confira o CEP' in _avisos(client)
    client.post('/professor/pagina/editar', data={'endereco_cep': '01310-100', 'instagram': 'fulano de tal'})
    assert 'Confira o Instagram' in _avisos(client)
    db.session.expire_all()
    assert db.session.get(User, uid).endereco_cep == '01310100'


def test_telefone_do_perfil(client, app):
    uid = _user('ana', telefone='ramal 12')
    _entrar(client, 'ana')
    base = {'nome_completo': 'Ana', 'email': 'ana@teste.com'}
    client.post('/auth/profile/update', data={**base, 'telefone': '1199'})
    assert 'Confira o telefone' in _avisos(client)
    client.post('/auth/profile/update', data={**base, 'telefone': 'ramal 12'})   # antigo, sem mudar: não trava
    assert 'sucesso' in _avisos(client)
    assert db.session.get(User, uid).nome_completo == 'Ana'


@pytest.mark.parametrize('url', ['/calendar/api/eventos?ano=-1', '/calendar/api/eventos?ano=99999999999&mes=13',
                                 '/api/progressao-forca?exercicio=base_²'])
def test_filtro_impossivel_nao_quebra(client, app, url):
    _user('ana')
    _entrar(client, 'ana')
    assert client.get(url).status_code in (200, 400)


def test_fitbot_diz_quais_dados_existem(client, ficha):
    assert client.get('/fitbot/dados').get_json() == {'ficha': True, 'treino': False, 'alunos': False}


def test_fitbot_de_quem_nao_tem_nada(client, app):
    _user('novo', 'professor')
    _entrar(client, 'novo')
    assert client.get('/fitbot/dados').get_json() == {'ficha': False, 'treino': False, 'alunos': False}


# ------------------------------------------------------------------
# Desempenho
# ------------------------------------------------------------------
def test_ia_muda_nao_ocupa_o_site_inteiro(app, monkeypatch):
    """Com a IA sem responder, só VAGAS_IA perguntas esperam; as outras são
    recusadas na hora. Antes, 8 paravam o site por 80 s."""
    import threading
    import time
    solta, esperando = threading.Event(), []

    def muda(url, **k):
        esperando.append(url)
        solta.wait(10)
        raise requests.exceptions.ReadTimeout('muda')
    monkeypatch.setattr(fitbot._SESSION, 'post', muda)
    monkeypatch.setattr(fitbot, 'ESPERA_POR_VAGA_SEGUNDOS', 0.1)
    monkeypatch.setattr(fitbot, '_alertar_falha_provedor', lambda *a, **k: None)
    monkeypatch.setattr(fitbot, '_registrar_uso_fitbot', lambda p, t, r, **k: r)
    app.config.update(GEMINI_API_KEY='x', OPENAI_API_KEY='x')
    foto = base64.b64encode(b'\xff\xd8\xff\xe0foto').decode()
    respostas = []

    def perguntar():
        with app.app_context():
            respostas.append(fitbot.FitBotService.get_resposta('oi', imagem_base64=foto))
    presas = [threading.Thread(target=perguntar) for _ in range(fitbot.VAGAS_IA)]
    for t in presas:
        t.start()
    while len(esperando) < fitbot.VAGAS_IA:
        time.sleep(0.01)
    inicio = time.time()
    perguntar()
    assert time.time() - inicio < 1 and respostas == [{'ok': False, 'resposta': fitbot.MENSAGEM_LIMITE_ATINGIDO, 'modo': 'imagem'}]
    solta.set()
    for t in presas:
        t.join()
    assert len(esperando) == 2 * fitbot.VAGAS_IA   # principal e reserva, sem repetir quem já estourou o tempo
    assert fitbot._vagas_ia.acquire(blocking=False)   # as vagas voltaram
    fitbot._vagas_ia.release()


def test_exportar_dados_em_poucas_consultas(client, ficha):
    from sqlalchemy import event
    from models import HistoricoTreino, RegistroTreino
    uid, ve = User.query.filter_by(username='ana').one().id, VersaoExercicio.query.one()
    for _ in range(40):
        r = RegistroTreino(user_id=uid, treino_versao_id=ve.treino_versao_id, versao_id=VersaoGlobal.query.one().id, periodo='x',
                           semana=1, exercicio_base_id=ve.exercicio_base_id, data_registro=data_atual())
        r.series = [HistoricoTreino(carga=10, repeticoes=8, ordem=1)]
        db.session.add(r)
    db.session.commit()
    consultas = []

    def contar(*a):
        consultas.append(a[2])
    event.listen(db.engine, 'before_cursor_execute', contar)
    try:
        dados = client.get('/privacidade/exportar-dados').get_json()
    finally:
        event.remove(db.engine, 'before_cursor_execute', contar)
    registros = next(v for v in _procurar(dados, 'series'))
    assert len(registros) == 40 and registros[0]['exercicio'] == 'Supino' and registros[0]['series'][0]['carga'] == 10
    assert len(consultas) < 40, len(consultas)


def _procurar(dados, chave):
    """Listas de dicionários com `chave`, em qualquer nível."""
    if isinstance(dados, dict):
        for v in dados.values():
            yield from _procurar(v, chave)
    elif isinstance(dados, list) and dados and isinstance(dados[0], dict) and chave in dados[0]:
        yield dados

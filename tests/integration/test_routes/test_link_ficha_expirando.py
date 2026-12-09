"""Link da notificação "Sua ficha de treino está expirando".

Até 12/2026 a notificação apontava para /versao/<id>, que não existe (a rota
é /aluno/versao/<id>): o aluno tocava e caía num 404. Estes testes garantem
que o link novo abre a ficha e que o endereço antigo, ainda gravado nas
notificações do banco, redireciona para ela.
"""
from datetime import date, timedelta

from models import db, Notificacao, User, VersaoGlobal
from services.versao_service import VersaoService


def _criar_aluno(username='aluno_exp'):
    user = User(username=username, email=f'{username}@teste.com',
                tipo_usuario='aluno', nome_completo='Aluno Exp')
    user.set_password('123456')
    db.session.add(user)
    db.session.commit()
    return user


def _criar_versao_expirando(user_id):
    versao = VersaoGlobal(numero_versao=1, descricao='Bloco', divisao='ABC',
                          data_inicio=date.today() - timedelta(days=355),
                          user_id=user_id, validade_meses=12)
    db.session.add(versao)
    db.session.commit()
    return versao


def _login(client, username, password='123456'):
    return client.post('/auth/login', data={'username': username, 'password': password})


def test_notificacao_de_expiracao_aponta_para_rota_existente(app, client):
    aluno = _criar_aluno()
    versao = _criar_versao_expirando(aluno.id)
    assert VersaoService.alertar_expiracoes() == 1
    notif = Notificacao.query.filter_by(destinatario_id=aluno.id).one()
    assert notif.url == f'/aluno/versao/{versao.id}'

    adapter = app.url_map.bind('localhost')
    endpoint, args = adapter.match(notif.url, method='GET')
    assert endpoint == 'aluno.ver_versao'
    assert args == {'versao_id': versao.id}


def test_link_da_notificacao_abre_a_ficha(app, client):
    aluno = _criar_aluno()
    versao = _criar_versao_expirando(aluno.id)
    VersaoService.alertar_expiracoes()
    url = Notificacao.query.filter_by(destinatario_id=aluno.id).one().url

    _login(client, 'aluno_exp')
    resp = client.get(url)
    assert resp.status_code == 200
    assert f'/aluno/versao/{versao.id}' in resp.request.path


def test_endereco_antigo_redireciona_para_a_ficha(app, client):
    resp = client.get('/versao/29')
    assert resp.status_code == 301
    assert resp.headers['Location'].endswith('/aluno/versao/29')

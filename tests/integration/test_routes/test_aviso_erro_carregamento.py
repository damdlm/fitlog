"""Aviso "Não foi possível carregar todos os dados desta tela".

Quando um serviço trata um erro (BaseService.handle_error) e devolve lista
vazia/None, a tela antes aparecia vazia ("nenhuma ficha") como se não
houvesse dados. Agora a página montada nessa requisição mostra um aviso.
"""
from unittest.mock import patch

import pytest

import services.crash_log_service as crash_mod
from models import db, User
from services.base_service import BaseService
from services.versao_service import VersaoService

AVISO = 'Não foi possível carregar todos os dados desta tela'


@pytest.fixture(autouse=True)
def _limpa_intervalo():
    crash_mod._ultimo_tratado.clear()
    yield
    crash_mod._ultimo_tratado.clear()


def _criar_aluno(username='aluno_aviso'):
    user = User(username=username, email=f'{username}@teste.com',
                tipo_usuario='aluno', nome_completo='Aluno Aviso')
    user.set_password('123456')
    db.session.add(user)
    db.session.commit()
    return user


def _login(client, username, password='123456'):
    return client.post('/auth/login', data={'username': username, 'password': password})


def _get_all_com_erro(**kwargs):
    BaseService.handle_error(RuntimeError('conexão perdida'), 'Erro ao buscar versões')
    return []


def test_tela_normal_nao_mostra_aviso(app, client):
    _criar_aluno()
    _login(client, 'aluno_aviso')
    resp = client.get('/aluno/versoes')
    assert resp.status_code == 200
    assert AVISO not in resp.get_data(as_text=True)


def test_erro_tratado_no_servico_mostra_aviso_na_tela(app, client):
    _criar_aluno()
    _login(client, 'aluno_aviso')
    with patch.object(VersaoService, 'get_all', side_effect=_get_all_com_erro):
        resp = client.get('/aluno/versoes')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert AVISO in html
    assert 'data-fl-erro-carregamento' in html


def test_aviso_nao_passa_para_a_requisicao_seguinte(app, client):
    _criar_aluno()
    _login(client, 'aluno_aviso')
    with patch.object(VersaoService, 'get_all', side_effect=_get_all_com_erro):
        client.get('/aluno/versoes')
    resp = client.get('/aluno/versoes')
    assert AVISO not in resp.get_data(as_text=True)

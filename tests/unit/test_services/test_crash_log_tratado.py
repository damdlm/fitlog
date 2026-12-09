"""Erros tratados pelos serviços (BaseService.handle_error) no painel
/admin/crash-logs: antes só iam para o log, e a tela seguia vazia sem
deixar rastro no painel."""
from unittest.mock import patch

import pytest

import services.crash_log_service as crash_mod
from models import db, CrashLog
from services.base_service import BaseService
from services.crash_log_service import CrashLogService
from services.versao_service import VersaoService


@pytest.fixture(autouse=True)
def _limpa_intervalo():
    crash_mod._ultimo_tratado.clear()
    yield
    crash_mod._ultimo_tratado.clear()


def _erro():
    try:
        raise ValueError('coluna inexistente')
    except ValueError as e:
        return e


def test_handle_error_grava_no_painel(app):
    BaseService.handle_error(_erro(), 'Erro ao buscar versões')
    log = CrashLog.query.one()
    assert log.origem == 'backend'
    assert log.tipo == 'tratado'
    assert log.mensagem == 'Erro ao buscar versões: ValueError: coluna inexistente'
    assert 'Traceback' in log.detalhes and 'coluna inexistente' in log.detalhes
    assert log.url is None and log.usuario_id is None   # sem request (cron)


def test_repeticao_do_mesmo_contexto_em_menos_de_um_minuto_vira_um_registro(app):
    for _ in range(5):
        BaseService.handle_error(_erro(), 'Erro ao buscar versão 12')
    # números são normalizados: outra versão conta como o mesmo contexto
    BaseService.handle_error(_erro(), 'Erro ao buscar versão 13')
    assert CrashLog.query.count() == 1

    BaseService.handle_error(_erro(), 'Erro ao salvar registros')
    assert CrashLog.query.count() == 2


def test_contexto_volta_a_gravar_depois_do_intervalo(app):
    with patch.object(crash_mod.time, 'monotonic', side_effect=[1000.0, 1000.0 + crash_mod.INTERVALO_MINIMO_TRATADO_S + 1]):
        BaseService.handle_error(_erro(), 'Erro ao buscar treinos')
        BaseService.handle_error(_erro(), 'Erro ao buscar treinos')
    assert CrashLog.query.count() == 2


def test_falha_ao_gravar_nao_derruba_o_servico(app):
    with patch.object(crash_mod.db.session, 'commit', side_effect=RuntimeError('banco fora')):
        assert CrashLogService.registrar_tratado('Erro ao buscar treinos', _erro()) is None
    # handle_error continua devolvendo None normalmente
    assert BaseService.handle_error(_erro(), 'Erro ao buscar outra coisa') is None


def test_erro_real_de_servico_aparece_no_painel(app):
    with patch('services.versao_service.VersaoGlobal.query') as q:
        q.filter_by.side_effect = RuntimeError('conexão perdida')
        assert VersaoService.get_by_id(1, user_id=1) is None
    log = CrashLog.query.filter_by(tipo='tratado').one()
    assert 'conexão perdida' in log.mensagem


def test_request_preenche_tela_e_usuario(app, client):
    from models import User
    u = User(username='tratado_u', email='tratado_u@teste.com', tipo_usuario='aluno')
    u.set_password('123456')
    db.session.add(u)
    db.session.commit()
    with app.test_request_context('/aluno/versoes'):
        with patch('flask_login.utils._get_user', return_value=u):
            CrashLogService.registrar_tratado('Erro ao buscar versões', _erro())
    log = CrashLog.query.one()
    assert log.url == '/aluno/versoes'
    assert log.usuario_id == u.id


def test_painel_tem_rotulo_do_erro_tratado():
    with open('templates/admin/crash_logs.html', encoding='utf-8') as f:
        assert "'tratado': 'Erro tratado'" in f.read()

"""Resumo dos crash logs (`flask crash-logs-resumo` e CrashLogService.resumo):
agrupa ocorrências do mesmo problema, conta usuários afetados e marca como
NOVO o que não apareceu nos dias anteriores à janela."""

import json
from datetime import datetime, timedelta, timezone

from models import db, CrashLog
from tests.unit.test_services.test_exercicio_service_extra import _criar_usuario
from services.crash_log_service import (
    CrashLogService, _aparelho, _normalizar_mensagem, _normalizar_tela,
    pagina_do_travamento,
)

UA_IPHONE = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 '
             '(KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1')
UA_ANDROID = ('Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36')


def _log(horas_atras, mensagem='Cannot read properties of null', url='https://www.fitlog.vip/aluno/inicio',
         tipo='js_error', origem='frontend', usuario_id=None, ua=UA_IPHONE):
    db.session.add(CrashLog(
        origem=origem, tipo=tipo, mensagem=mensagem, url=url, user_agent=ua,
        usuario_id=usuario_id,
        criado_em=datetime.now(timezone.utc) - timedelta(hours=horas_atras),
    ))
    db.session.commit()


def _invoke(app, *args):
    return app.test_cli_runner().invoke(args=['crash-logs-resumo', *args])


# ------------------------------------------------------------------
# normalização
# ------------------------------------------------------------------

def test_normaliza_numeros_e_ids_da_mensagem():
    a = _normalizar_mensagem('Erro em app.js:120:15 id 3f2a9c1be4d7')
    b = _normalizar_mensagem('Erro em app.js:98:2  id 77aa00ff11bb')
    assert a == b == 'Erro em app.js:#:# id #'


def test_normaliza_tela_sem_dominio_query_e_ids():
    assert _normalizar_tela('https://www.fitlog.vip/aluno/treino/123?x=1') == '/aluno/treino/:id'
    assert _normalizar_tela('/aluno/treino/456') == '/aluno/treino/:id'
    assert _normalizar_tela(None) == '-'


def test_aparelho():
    assert _aparelho(UA_IPHONE) == 'iOS/Safari'
    assert _aparelho(UA_ANDROID) == 'Android/Chrome'
    assert _aparelho(None) is None


# ------------------------------------------------------------------
# serviço
# ------------------------------------------------------------------

def test_agrupa_conta_usuarios_e_marca_novo(app):
    with app.app_context():
        uid = _criar_usuario('crash_resumo_1').id
        # mesmo problema, 3 ocorrências (2 do mesmo usuário + 1 sem login)
        _log(1, 'x is null (linha 10)', usuario_id=uid)
        _log(2, 'x is null (linha 11)', usuario_id=uid, ua=UA_ANDROID)
        _log(3, 'x is null (linha 12)')
        # problema antigo: já existia 3 dias antes da janela
        _log(5, 'Falha antiga', url='/calendario')
        _log(24 * 3, 'Falha antiga', url='/calendario')
        # fora da base (40 dias) não conta como "visto antes"
        _log(5, 'Esquecido', url='/x')
        _log(24 * 40, 'Esquecido', url='/x')

        r = CrashLogService.resumo(horas=24, base_dias=7)
        assert r['total'] == 5  # 3 + 1 + 1 dentro da janela
        por_msg = {g['mensagem']: g for g in r['grupos']}

        g = por_msg['x is null (linha #)']
        assert g['ocorrencias'] == 3
        assert g['usuarios'] == 1
        assert g['anonimos'] == 1
        assert g['novo'] is True
        assert g['tela'] == '/aluno/inicio'
        assert dict(g['aparelhos']) == {'iOS/Safari': 2, 'Android/Chrome': 1}

        assert por_msg['Falha antiga']['novo'] is False
        assert por_msg['Falha antiga']['ocorrencias'] == 1
        assert por_msg['Esquecido']['novo'] is True

        # novos primeiro, depois mais ocorrências
        assert r['grupos'][0]['mensagem'] == 'x is null (linha #)'
        assert r['grupos'][-1]['mensagem'] == 'Falha antiga'


def test_filtra_origem_e_ignora_fora_da_janela(app):
    with app.app_context():
        _log(1, 'ZeroDivisionError: division by zero', origem='backend',
             tipo='ZeroDivisionError', ua=None)
        _log(2, 'front')
        _log(24 * 9, 'muito antigo')
        r = CrashLogService.resumo(horas=24, origem='backend')
        assert [g['tipo'] for g in r['grupos']] == ['ZeroDivisionError']
        assert r['grupos'][0]['aparelhos'] == []
        todos = CrashLogService.resumo(horas=24)
        assert {g['mensagem'] for g in todos['grupos']} == {'ZeroDivisionError: division by zero', 'front'}


# ------------------------------------------------------------------
# comando CLI
# ------------------------------------------------------------------

def test_comando_registrado(app):
    assert 'crash-logs-resumo' in app.cli.commands


def test_comando_sem_travamentos(app):
    with app.app_context():
        res = _invoke(app)
    assert res.exit_code == 0, res.output
    assert 'Nenhum travamento no período.' in res.output


def test_comando_texto(app):
    with app.app_context():
        _log(1, 'x is null')
        _log(2, 'x is null')
        _log(3, 'outro', url='/calendario')
        res = _invoke(app, '--limite', '1')
    assert res.exit_code == 0, res.output
    assert '2 problema(s), 3 ocorrência(s), 2 novo(s)' in res.output
    assert '[NOVO] frontend js_error -- 2x, 0 usuário(s), 2 sem login' in res.output
    assert 'tela: /aluno/inicio' in res.output
    assert 'aparelhos: iOS/Safari 2' in res.output
    assert 'e mais 1 problema(s)' in res.output


def test_comando_json(app):
    with app.app_context():
        _log(1, 'x is null')
        res = _invoke(app, '--json')
    assert res.exit_code == 0, res.output
    dados = json.loads(res.output)
    assert dados['total'] == 1 and dados['novos'] == 1
    assert dados['grupos'][0]['aparelhos'] == ['iOS/Safari 1']


def test_comando_falha_sai_com_codigo_1(app, monkeypatch):
    def _boom(*a, **kw):
        raise RuntimeError('boom')
    monkeypatch.setattr(CrashLogService, 'resumo', staticmethod(_boom))
    with app.app_context():
        res = _invoke(app)
    assert res.exit_code == 1
    assert 'Falha ao gerar o resumo' in res.output

# ------------------------------------------------------------------
# "Crash da sessão anterior": a página que travou vem no fim da mensagem
# ------------------------------------------------------------------

MSG_CRASH = 'A sessão anterior encerrou sem finalização limpa ({s}s atrás), em {url}'


def test_pagina_do_travamento():
    est = 'https://www.fitlog.vip/aluno/estatisticas'
    reg = 'https://www.fitlog.vip/registrar/registrar-treino?treino=3'
    msg = MSG_CRASH.format(s=12, url=reg)
    assert pagina_do_travamento('crash_anterior', msg, est) == (reg, est)
    # navegador não soube a página anterior
    assert pagina_do_travamento('crash_anterior', MSG_CRASH.format(s=3, url='null'), est) == (None, est)
    # mensagem fora do formato: fica com a url do relato
    assert pagina_do_travamento('crash_anterior', 'outra coisa', est) == (est, None)
    # outros tipos: o relato sai da própria página
    assert pagina_do_travamento('js_error', 'x, em https://a/b', est) == (est, None)
    assert pagina_do_travamento('ui_travada', None, None) == (None, None)


def test_resumo_agrupa_crash_anterior_pela_pagina_que_travou(app):
    with app.app_context():
        reg = 'https://www.fitlog.vip/registrar/registrar-treino'
        # mesma página travou; relatos enviados de páginas diferentes
        _log(1, MSG_CRASH.format(s=12, url=reg), url='https://www.fitlog.vip/aluno/estatisticas', tipo='crash_anterior')
        _log(2, MSG_CRASH.format(s=40, url=reg + '?treino=7'), url='https://www.fitlog.vip/', tipo='crash_anterior')
        _log(3, MSG_CRASH.format(s=5, url='https://www.fitlog.vip/aluno/estatisticas'),
             url='https://www.fitlog.vip/', tipo='crash_anterior')

        r = CrashLogService.resumo(horas=24, base_dias=7)
        por_tela = {g['tela']: g for g in r['grupos'] if g['tipo'] == 'crash_anterior'}
        assert set(por_tela) == {'/registrar/registrar-treino', '/aluno/estatisticas'}
        assert por_tela['/registrar/registrar-treino']['ocorrencias'] == 2
        assert por_tela['/aluno/estatisticas']['ocorrencias'] == 1
        assert por_tela['/aluno/estatisticas']['mensagem'] == \
            'A sessão anterior encerrou sem finalização limpa (#s atrás)'

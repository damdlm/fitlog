"""Admin > Funil: contagem de cada passo, por tipo de conta."""
from datetime import date, datetime, timedelta, timezone

from models import PagamentoRecebido, RegistroTreino, User, db
from services.base_service import BaseService
from services.funil_service import FunilService, treinou_3_em_7
from tests.unit.test_services.test_exercicio_service_extra import _criar_exercicio_base, _criar_versao_com_treino

AGORA = datetime.now(timezone.utc)


def _conta(nome, tipo='aluno', dias_atras=1, **extra):
    u = User(username=nome, email=f'{nome}@t.com', tipo_usuario=tipo,
             created_at=AGORA - timedelta(days=dias_atras), **extra)
    u.set_password('123456')
    db.session.add(u)
    db.session.commit()
    return u


def _treinar(u, *dias_atras):
    versao, treino = _criar_versao_com_treino(u.id)
    ex = _criar_exercicio_base(f'Ex {u.username}', 'Peito')
    for d in dias_atras:
        db.session.add(RegistroTreino(treino_versao_id=treino.id, versao_id=versao.id, periodo='Dezembro/2026',
                                      semana=1, exercicio_base_id=ex.id, user_id=u.id,
                                      data_registro=datetime.now() - timedelta(days=d)))
    db.session.commit()


def _pagar(u):
    db.session.add(PagamentoRecebido(usuario_id=u.id, gateway_payment_id=f'pay_{u.id}', forma_pagamento='pix',
                                     valor_bruto_centavos=599, confirmado_em=AGORA))
    db.session.commit()


def _n(passos):
    return [p['n'] for p in passos]


def test_tres_em_sete_dias():
    d = date(2026, 12, 1)
    assert treinou_3_em_7([d, d + timedelta(2), d + timedelta(6)])
    assert not treinou_3_em_7([d, d + timedelta(3), d + timedelta(7)])
    assert not treinou_3_em_7([d, d, d + timedelta(1)])      # mesmo dia conta uma vez
    assert treinou_3_em_7([d + timedelta(40), d, d + timedelta(41), d + timedelta(42)])


def test_alunos(app):
    _conta('fn_parado')
    _criar_versao_com_treino(_conta('fn_ficha').id)
    _treinar(_conta('fn_um'), 1)
    completo = _conta('fn_tres')
    _treinar(completo, 1, 2, 4)
    _pagar(completo)
    _treinar(_conta('fn_antigo', dias_atras=200), 1)
    _conta('fn_admin', is_admin=True)
    _conta('usuario-removido-9', ativo=False)
    passos = FunilService.alunos(30)
    assert _n(passos) == [4, 3, 2, 1, 1]
    assert [p['pct'] for p in passos] == [100, 75, 50, 25, 25]
    assert [p['pararam'] for p in passos] == [0, 1, 1, 1, 0]
    assert _n(FunilService.alunos(0))[0] == 5


def test_professores(app):
    _conta('fn_p0', 'professor')
    p1, p2 = _conta('fn_p1', 'professor'), _conta('fn_p2', 'professor')
    a1, a2 = _conta('fn_a1'), _conta('fn_a2')
    BaseService.vincular_aluno_professor(a1.id, p1.id)
    BaseService.vincular_aluno_professor(a2.id, p2.id)
    _treinar(a2, 1)
    assert _n(FunilService.professores(30)) == [3, 2, 1, 1, 0]


def test_tela_so_para_admin(client, app):
    _conta('fn_chefe', is_admin=True)
    _conta('fn_comum')
    _conta('fn_prof', 'professor')
    for nome in ('fn_comum', 'fn_prof'):
        client.get('/auth/logout')
        client.post('/auth/login', data={'username': nome, 'password': '123456'})
        assert client.get('/admin/funil').status_code in (302, 403)
    client.get('/auth/logout')
    client.post('/auth/login', data={'username': 'fn_chefe', 'password': '123456'})
    for q in ('', '?dias=90', '?dias=0', '?dias=abc', '?dias=-5', '?dias=99999999999'):
        r = client.get('/admin/funil' + q)
        assert r.status_code == 200 and 'Criou a conta' in r.get_data(as_text=True)


def test_sem_nenhuma_conta(app):
    assert _n(FunilService.alunos(30)) == [0] * 5 and _n(FunilService.professores(0)) == [0] * 5

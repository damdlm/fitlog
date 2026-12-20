"""Telas da cortesia: o admin concede/atualiza/encerra em /admin/contas e a
pessoa vê a cortesia em "Minha assinatura" (sem botão de assinar)."""
from datetime import datetime, timedelta

import pytest

from models import db, Assinatura, Plano, User
from services.billing_service import BillingService
from services.configuracao_service import ConfiguracaoService
from utils.format_utils import FUSO_BRASIL


def _user(username, admin=False, tipo='aluno'):
    u = User(username=username, email=f'{username}@teste.com', tipo_usuario=tipo, is_admin=admin,
             nome_completo=f'Nome {username}')
    u.set_password('SenhaForte123!')
    db.session.add(u)
    db.session.commit()
    BillingService.iniciar_trial(u)
    return u.id


def _login(client, username):
    return client.post('/auth/login', data={'username': username, 'password': 'SenhaForte123!'})


def _flashes(client):
    with client.session_transaction() as sess:
        return [m for _, m in sess.get('_flashes', [])]


def _assinatura(uid):
    db.session.expire_all()
    return Assinatura.query.filter_by(usuario_id=uid).one()


@pytest.fixture
def planos(app):
    db.session.add_all([
        Plano(codigo='aluno_fit', nome='Plano Fit', tipo_usuario='aluno', preco_centavos=599),
        Plano(codigo='professor_pro', nome='Plano Pró', tipo_usuario='professor', preco_centavos=1090,
              min_alunos=3, max_alunos=10),
        Plano(codigo='professor_premium', nome='Plano Premium', tipo_usuario='professor', preco_centavos=2990,
              min_alunos=11),
    ])
    db.session.commit()
    ConfiguracaoService.set_cobranca_ativa(True)


@pytest.fixture
def admin(app, client, planos):
    uid = _user('adm_cortesia', admin=True)
    _login(client, 'adm_cortesia')
    return uid


def _amanha():
    return (datetime.now(FUSO_BRASIL) + timedelta(days=1)).date()


class TestAdmin:
    def test_concede_com_data_e_motivo(self, client, admin):
        uid = _user('aluna1')
        resp = client.post(f'/admin/contas/{uid}/cortesia', data={'ate': _amanha().isoformat(), 'motivo': 'parceria'})
        assert resp.status_code == 302 and resp.headers['Location'].endswith('/admin/contas')
        a = _assinatura(uid)
        assert a.cortesia_vigente() and a.cortesia_motivo == 'parceria' and a.cortesia_concedida_por_id == admin
        assert any('Cortesia concedida para Nome aluna1' in m for m in _flashes(client))

    def test_sem_data_e_sem_prazo_e_de_novo_atualiza(self, client, admin):
        uid = _user('aluna2')
        client.post(f'/admin/contas/{uid}/cortesia', data={'ate': '', 'motivo': ''})
        assert _assinatura(uid).cortesia_ate is None and _assinatura(uid).cortesia_motivo is None
        client.post(f'/admin/contas/{uid}/cortesia', data={'ate': _amanha().isoformat()})
        assert _assinatura(uid).cortesia_ate is not None
        assert any('Cortesia atualizada' in m for m in _flashes(client))

    @pytest.mark.parametrize('ate, msg', [('31/12/2030', 'Data de fim inválida'),
                                          ('2000-01-01', 'hoje ou uma data futura')])
    def test_data_ruim_nao_concede(self, client, admin, ate, msg):
        uid = _user(f'aluna_data_{ate[:2]}')
        client.post(f'/admin/contas/{uid}/cortesia', data={'ate': ate})
        assert _assinatura(uid).cortesia_desde is None
        assert any(msg in m for m in _flashes(client))

    def test_conta_inexistente(self, client, admin):
        client.post('/admin/contas/99999/cortesia', data={})
        assert any('Conta não encontrada' in m for m in _flashes(client))
        client.post('/admin/contas/99999/cortesia/revogar')
        assert any('Conta não encontrada' in m for m in _flashes(client))

    def test_falha_no_asaas_avisa_e_nao_muda_nada(self, client, admin, monkeypatch):
        uid = _user('aluna3')

        def falhar(*a, **k):
            raise RuntimeError('Asaas fora do ar')
        monkeypatch.setattr(BillingService, 'cancelar_assinatura', staticmethod(falhar))
        a = _assinatura(uid)
        a.forma_pagamento, a.status, a.gateway_subscription_id = 'cartao', 'active', 'sub_x'
        db.session.commit()
        client.post(f'/admin/contas/{uid}/cortesia', data={})
        assert _assinatura(uid).cortesia_desde is None
        assert any('Nada foi alterado' in m for m in _flashes(client))

    def test_revogar(self, client, admin):
        uid = _user('aluna4')
        client.post(f'/admin/contas/{uid}/cortesia', data={})
        client.post(f'/admin/contas/{uid}/cortesia/revogar')
        assert _assinatura(uid).cortesia_desde is None
        assert any('Cortesia de Nome aluna4 encerrada' in m for m in _flashes(client))
        client.post(f'/admin/contas/{uid}/cortesia/revogar')
        assert any('não tem uma cortesia' in m for m in _flashes(client))

    def test_lista_mostra_badge_botao_e_filtra(self, client, admin):
        com, sem = _user('com_cortesia'), _user('sem_cortesia')
        client.post(f'/admin/contas/{com}/cortesia', data={'ate': _amanha().isoformat(), 'motivo': 'beta'})
        html = client.get('/admin/contas').get_data(as_text=True)
        assert f"Cortesia até {_amanha().strftime('%d/%m/%Y')}" in html
        assert f'/admin/contas/{com}/cortesia/revogar' in html and 'data-motivo="beta"' in html
        assert f'/admin/contas/{sem}/cortesia"' in html and 'id="cortesiaModal"' in html
        filtrado = client.get('/admin/contas/api/lista?situacao=cortesia').get_json()['html']
        assert 'com_cortesia' in filtrado and 'sem_cortesia' not in filtrado

    def test_quem_nao_e_admin_nao_concede(self, client, planos):
        alvo = _user('alvo')
        _user('curioso')
        _login(client, 'curioso')
        resp = client.post(f'/admin/contas/{alvo}/cortesia', data={})
        assert resp.status_code == 302
        client.post(f'/admin/contas/{alvo}/cortesia/revogar')
        assert _assinatura(alvo).cortesia_desde is None


class TestMinhaAssinatura:
    def _com_cortesia(self, client, username, tipo='aluno', ate=None):
        uid = _user(username, tipo=tipo)
        admin = db.session.get(User, _user(f'adm_{username}', admin=True))
        BillingService.conceder_cortesia(db.session.get(User, uid), admin, ate=ate)
        _login(client, username)
        return uid

    def test_aluno_ve_a_cortesia_e_nao_ve_assinar(self, client, planos):
        self._com_cortesia(client, 'aluno_ma', ate=_amanha())
        html = client.get('/billing/minha-assinatura').get_data(as_text=True)
        assert 'Cortesia' in html and 'Plano Fit' in html and _amanha().strftime('%d/%m/%Y') in html
        assert 'id="form-assinar-aluno"' not in html and 'Cancelar assinatura' not in html

    def test_professor_ve_premium_sem_prazo(self, client, planos):
        self._com_cortesia(client, 'prof_ma', tipo='professor')
        html = client.get('/billing/minha-assinatura').get_data(as_text=True)
        assert 'Plano Premium' in html and 'sem prazo de término' in html
        assert 'id="form-assinar-professor"' not in html

    def test_assinar_com_cortesia_nao_gera_cobranca(self, client, planos, monkeypatch):
        self._com_cortesia(client, 'aluno_assina')

        def nao_chamar(*a, **k):
            raise AssertionError('não pode gerar cobrança')
        monkeypatch.setattr(BillingService, 'criar_assinatura_checkout', staticmethod(nao_chamar))
        monkeypatch.setattr(BillingService, 'criar_pagamento_pix_ativacao', staticmethod(nao_chamar))
        resp = client.post('/billing/assinar', data={'plano_codigo': 'aluno_fit', 'forma_pagamento': 'cartao'})
        assert resp.status_code == 302
        assert any('cortesia ativa' in m for m in _flashes(client))

    def test_api_informa_a_cortesia(self, client, planos):
        self._com_cortesia(client, 'aluno_api')
        dados = client.get('/billing/api/minha-assinatura').get_json()
        assert dados['cortesia'] is True and dados['acesso_premium'] is True

    @pytest.mark.parametrize('tipo', ['aluno', 'professor'])
    def test_cartao_cancelado_pela_cortesia_nao_aparece_como_cancelamento(self, client, planos, tipo):
        uid = _user(f'{tipo}_cartao', tipo=tipo)
        a = _assinatura(uid)
        a.status, a.cartao_ultimos_digitos, a.cartao_bandeira = 'active', '4242', 'VISA'
        a.cancelado_em = datetime.now(FUSO_BRASIL)
        a.periodo_atual_fim = datetime.now(FUSO_BRASIL) + timedelta(days=10)
        db.session.commit()
        admin = db.session.get(User, _user(f'adm_{tipo}_cartao', admin=True))
        BillingService.conceder_cortesia(db.session.get(User, uid), admin)
        _login(client, f'{tipo}_cartao')
        html = client.get('/billing/minha-assinatura').get_data(as_text=True)
        assert 'Cortesia' in html
        assert 'Cancelamento agendado' not in html and '4242' not in html
        assert "|| true) return;" in html, 'sem polling de pagamento durante a cortesia'

    def test_sem_cortesia_o_cartao_continua_aparecendo(self, client, planos):
        uid = _user('aluno_cartao_normal')
        a = _assinatura(uid)
        a.status, a.cartao_ultimos_digitos, a.cartao_bandeira = 'active', '4242', 'VISA'
        db.session.commit()
        _login(client, 'aluno_cartao_normal')
        html = client.get('/billing/minha-assinatura').get_data(as_text=True)
        assert '4242' in html and "|| false) return;" in html

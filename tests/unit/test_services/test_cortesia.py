"""Cortesia concedida pelo admin: aluno como Plano Fit pago, professor como
Premium pago, por cima do status real de pagamento. Ver
BillingService.conceder_cortesia / revogar_cortesia / notificar_fim_cortesias
e Assinatura.cortesia_vigente."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from models import db, Assinatura, Notificacao, PagamentoRecebido, User
from services.billing_service import BillingService, CortesiaInvalidaError
from services.configuracao_service import ConfiguracaoService
from utils.format_utils import FUSO_BRASIL

_CAMINHO = Path(__file__).with_name('test_billing_cenarios.py')
_spec = importlib.util.spec_from_file_location('cenarios_billing_cortesia', _CAMINHO)
cen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cen)

asaas = cen.asaas
seed_planos = cen.seed_planos


def _admin():
    u = User(username='admin_cortesia', email='admin_cortesia@t.com', tipo_usuario='aluno', is_admin=True)
    u.set_password('SenhaForte123!')
    db.session.add(u)
    db.session.commit()
    return u


def _avisos(u, tipo=None):
    q = Notificacao.query.filter_by(destinatario_id=u.id)
    if tipo:
        q = q.filter_by(tipo=tipo)
    return q.order_by(Notificacao.id).all()


def _trial_vencido(u):
    cen.expira(u, trial_termina_em=timedelta(days=60))


def _hoje_brt():
    return datetime.now(FUSO_BRASIL).date()


class TestAluno:
    def test_trial_vencido_com_cortesia_sem_prazo_tem_acesso(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        _trial_vencido(u)
        assert not BillingService.usuario_tem_acesso_premium(u)
        r = BillingService.conceder_cortesia(u, admin, motivo='  parceria  ')
        assert r == {'cobranca_cancelada': False, 'atualizada': False}
        a = u.assinatura
        assert a.status == 'trialing', 'a cortesia não mexe no status real'
        assert a.cortesia_vigente() and a.cortesia_ate is None and a.cortesia_motivo == 'parceria'
        assert a.cortesia_concedida_por_id == admin.id
        assert BillingService.usuario_tem_acesso_premium(u)
        s = BillingService.situacao_conta(u)
        assert (s['codigo'], s['rotulo'], s['plano_codigo'], s['inadimplente']) == ('cortesia', 'Cortesia', 'aluno_fit', False)
        aviso = _avisos(u, 'cortesia')
        assert len(aviso) == 1 and 'Plano Fit' in aviso[0].mensagem and 'sem prazo' in aviso[0].mensagem

    def test_com_data_vale_o_dia_inteiro_e_depois_volta_ao_real(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        _trial_vencido(u)
        ultimo = _hoje_brt() + timedelta(days=3)
        BillingService.conceder_cortesia(u, admin, ate=ultimo)
        a = u.assinatura
        fim = Assinatura._aware(a.cortesia_ate).astimezone(FUSO_BRASIL)
        assert (fim.date(), fim.hour, fim.minute) == (ultimo + timedelta(days=1), 0, 0)
        assert BillingService.situacao_conta(u)['rotulo'] == f"Cortesia até {ultimo.strftime('%d/%m/%Y')}"
        assert BillingService.situacao_conta(u)['cortesia_ultimo_dia'] == ultimo.isoformat()
        assert ultimo.strftime('%d/%m/%Y') in _avisos(u, 'cortesia')[0].mensagem
        expira(u, cortesia_ate=timedelta(days=5))
        assert not a.cortesia_vigente() and not BillingService.usuario_tem_acesso_premium(u)
        assert BillingService.situacao_conta(u)['codigo'] == 'trialing'

    def test_hoje_vale_e_ontem_nao(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.conceder_cortesia(u, admin, ate=_hoje_brt())
        assert u.assinatura.cortesia_vigente()
        outro = cen.usuario()
        with pytest.raises(CortesiaInvalidaError, match='hoje ou uma data futura'):
            BillingService.conceder_cortesia(outro, admin, ate=_hoje_brt() - timedelta(days=1))
        assert outro.assinatura.cortesia_desde is None and _avisos(outro) == []

    def test_so_para_aluno_ou_professor(self, asaas, seed_planos):
        admin = _admin()
        outro = User(username='sem_tipo', email='sem_tipo@t.com', tipo_usuario='visitante')
        outro.set_password('SenhaForte123!')
        db.session.add(outro)
        db.session.commit()
        with pytest.raises(CortesiaInvalidaError, match='aluno ou professor'):
            BillingService.conceder_cortesia(outro, admin)

    def test_atualizar_mantem_o_inicio_e_avisa_de_novo(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.conceder_cortesia(u, admin, ate=_hoje_brt() + timedelta(days=10))
        desde = u.assinatura.cortesia_desde
        u.assinatura.cortesia_aviso_fim_em = datetime.now(timezone.utc)
        db.session.commit()
        r = BillingService.conceder_cortesia(u, admin, ate=None)
        assert r['atualizada'] is True
        assert u.assinatura.cortesia_desde == desde and u.assinatura.cortesia_ate is None
        assert u.assinatura.cortesia_aviso_fim_em is None
        assert [n.titulo for n in _avisos(u, 'cortesia')] == ['Você ganhou uma cortesia', 'Cortesia atualizada']

    def test_quem_paga_no_cartao_tem_a_cobranca_cancelada_no_asaas(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        p1 = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)
        cen.webhook('PAYMENT_CONFIRMED', p1)
        assert u.assinatura.status == 'active'
        r = BillingService.conceder_cortesia(u, admin)
        assert r['cobranca_cancelada'] is True
        assert asaas.assinaturas[p1['subscription']]['deleted'] is True
        assert u.assinatura.cancelado_em is not None and u.assinatura.cortesia_vigente()
        assert _avisos(u, 'assinatura_cancelada') == [], 'só o aviso da cortesia'
        assert 'cobrança no seu cartão foi cancelada' in _avisos(u, 'cortesia')[0].mensagem
        # o mês pago acaba, o cron cancela o real, e a cortesia segue valendo
        expira(u, periodo_atual_fim=timedelta(days=40))
        cen.rodar_crons()
        db.session.refresh(u.assinatura)
        assert u.assinatura.status == 'canceled' and BillingService.usuario_tem_acesso_premium(u)

    def test_asaas_fora_do_ar_nao_concede_nada(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        cen.webhook('PAYMENT_CONFIRMED', asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99))
        asaas.fora_do_ar = True
        with pytest.raises(requests.ConnectionError):
            BillingService.conceder_cortesia(u, admin)
        db.session.rollback()
        db.session.refresh(u.assinatura)
        assert u.assinatura.cortesia_desde is None and u.assinatura.cancelado_em is None
        assert _avisos(u, 'cortesia') == []

    def test_pix_que_vence_durante_a_cortesia_nao_manda_plano_expirou(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        cen.gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        BillingService.conceder_cortesia(u, admin)
        expira(u, periodo_atual_fim=timedelta(days=40))
        cen.rodar_crons()
        BillingService.notificar_vencimentos_pendentes()
        db.session.refresh(u.assinatura)
        assert u.assinatura.status in ('past_due', 'blocked'), 'o status real anda normalmente'
        assert BillingService.usuario_tem_acesso_premium(u)
        assert _avisos(u, 'plano_vencido') == []

    def test_pagamento_durante_a_cortesia_vale_depois_da_revogacao(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])   # gerado antes
        BillingService.conceder_cortesia(u, admin)
        with pytest.raises(CortesiaInvalidaError):
            BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        with pytest.raises(CortesiaInvalidaError):
            BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        cen.webhook('PAYMENT_RECEIVED', asaas.pagar_pix(max(asaas.cobrancas)))
        assert u.assinatura.status == 'active' and u.assinatura.cortesia_vigente()
        BillingService.revogar_cortesia(u, admin)
        assert u.assinatura.cortesia_desde is None
        assert BillingService.usuario_tem_acesso_premium(u), 'o Pix pago continua valendo'

    def test_revogar_volta_ao_real_e_avisa(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        _trial_vencido(u)
        BillingService.conceder_cortesia(u, admin, motivo='teste')
        BillingService.revogar_cortesia(u, admin)
        a = u.assinatura
        assert (a.cortesia_desde, a.cortesia_ate, a.cortesia_motivo, a.cortesia_concedida_por_id) == (None, None, None, None)
        assert not BillingService.usuario_tem_acesso_premium(u)
        assert _avisos(u, 'cortesia')[-1].titulo == 'Sua cortesia foi encerrada'
        with pytest.raises(CortesiaInvalidaError):
            BillingService.revogar_cortesia(u, admin)

    def test_cortesia_vencida_nao_pode_ser_revogada_mas_pode_ser_renovada(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.conceder_cortesia(u, admin, ate=_hoje_brt())
        expira(u, cortesia_ate=timedelta(days=2))
        with pytest.raises(CortesiaInvalidaError):
            BillingService.revogar_cortesia(u, admin)
        r = BillingService.conceder_cortesia(u, admin)
        assert r['atualizada'] is False and u.assinatura.cortesia_vigente()

    def test_contestacao_deixa_a_recorrencia_viva_e_a_cortesia_cancela(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        p1 = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)
        cen.webhook('PAYMENT_CONFIRMED', p1)
        asaas.cobrancas[p1['id']]['status'] = 'CHARGEBACK_REQUESTED'
        cen.webhook('PAYMENT_CHARGEBACK_REQUESTED', asaas.cobrancas[p1['id']])
        assert u.assinatura.status == 'canceled' and not asaas.assinaturas[p1['subscription']].get('deleted')
        assert BillingService.conceder_cortesia(u, admin)['cobranca_cancelada'] is True
        assert asaas.assinaturas[p1['subscription']]['deleted'] is True


class TestProfessor:
    def _professor_bloqueado(self, n_alunos=12):
        p = cen.usuario('professor')
        cen.alunos_para(p, n_alunos)
        _trial_vencido(p)
        return p

    def test_vale_como_premium_pago(self, asaas, seed_planos):
        admin, p = _admin(), self._professor_bloqueado()
        assert not BillingService.professor_acesso_alunos_liberado(p)
        assert BillingService.pode_cadastrar_aluno(p)[0] is False
        BillingService.conceder_cortesia(p, admin)
        assert BillingService.professor_acesso_alunos_liberado(p)
        assert BillingService.usuario_tem_acesso_premium(p)
        assert BillingService.pode_cadastrar_aluno(p) == (True, None)
        info = BillingService.limite_alunos_info(p)
        assert info['limite'] is None and info['pode_cadastrar'] is True
        s = BillingService.situacao_conta(p)
        assert (s['codigo'], s['plano_codigo'], s['acesso_alunos_bloqueado']) == ('cortesia', 'professor_premium', False)
        assert 'Plano Premium' in _avisos(p, 'cortesia')[0].mensagem

    def test_respeita_o_limite_do_premium(self, asaas, seed_planos):
        seed_planos['professor_premium'].max_alunos = 12
        db.session.commit()
        admin, p = _admin(), self._professor_bloqueado(11)
        BillingService.conceder_cortesia(p, admin)
        assert BillingService.pode_cadastrar_aluno(p) == (True, None)
        cen.alunos_para(p, 1)
        pode, msg = BillingService.pode_cadastrar_aluno(p)
        assert pode is False and 'cortesia' in msg
        assert BillingService.limite_alunos_info(p)['limite'] == 12

    def test_nao_recebe_cobranca_de_upgrade(self, asaas, seed_planos):
        admin, p = _admin(), self._professor_bloqueado()
        BillingService.conceder_cortesia(p, admin)
        assert BillingService.notificar_professores_tier_desatualizado() == 0
        assert all(m['professor'].id != p.id for m in BillingService.verificar_mudancas_tier_professores())

    def test_fim_da_cortesia_bloqueia_de_novo(self, asaas, seed_planos):
        admin, p = _admin(), self._professor_bloqueado()
        BillingService.conceder_cortesia(p, admin, ate=_hoje_brt())
        expira(p, cortesia_ate=timedelta(days=1))
        assert not BillingService.professor_acesso_alunos_liberado(p)
        assert BillingService.situacao_conta(p)['codigo'] != 'cortesia'

    def test_professor_pro_no_cartao_tem_a_cobranca_cancelada(self, asaas, seed_planos):
        admin, p = _admin(), cen.usuario('professor')
        cen.alunos_para(p, 5)
        BillingService.criar_assinatura_checkout(p, seed_planos['professor_pro'])
        p1 = asaas.checkout_pago(p.assinatura.gateway_customer_id, 10.90)
        cen.webhook('PAYMENT_CONFIRMED', p1)
        assert BillingService.conceder_cortesia(p, admin)['cobranca_cancelada'] is True
        assert asaas.assinaturas[p1['subscription']]['deleted'] is True


class TestAvisoDeFim:
    def test_avisa_uma_vez_7_dias_antes(self, asaas, seed_planos):
        admin = _admin()
        perto, longe, sem_prazo = cen.usuario(), cen.usuario(), cen.usuario()
        BillingService.conceder_cortesia(perto, admin, ate=_hoje_brt() + timedelta(days=5))
        BillingService.conceder_cortesia(longe, admin, ate=_hoje_brt() + timedelta(days=20))
        BillingService.conceder_cortesia(sem_prazo, admin)
        assert BillingService.notificar_fim_cortesias() == 1
        assert BillingService.notificar_fim_cortesias() == 0
        aviso = _avisos(perto, 'cortesia')[-1]
        assert aviso.titulo == 'Sua cortesia está terminando'
        assert (_hoje_brt() + timedelta(days=5)).strftime('%d/%m/%Y') in aviso.mensagem
        assert len(_avisos(longe, 'cortesia')) == 1 and len(_avisos(sem_prazo, 'cortesia')) == 1

    def test_vencida_nao_avisa_e_modo_gratis_nao_avisa(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.conceder_cortesia(u, admin, ate=_hoje_brt() + timedelta(days=2))
        ConfiguracaoService.set_cobranca_ativa(False)
        assert BillingService.notificar_fim_cortesias() == 0
        ConfiguracaoService.set_cobranca_ativa(True)
        expira(u, cortesia_ate=timedelta(days=10))
        assert BillingService.notificar_fim_cortesias() == 0


def expira(u, **deslocar):
    cen.expira(u, **deslocar)


class TestRevisao:
    """Achados da revisão das cortesias (18/12/2026) e cenários misturados."""

    def test_checkout_aberto_antes_e_pago_depois_nao_vira_cobranca_mensal(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])   # link vale 60 min
        BillingService.conceder_cortesia(u, admin)
        p1 = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)       # pagou o link aberto
        cen.webhook('PAYMENT_CONFIRMED', p1)
        a = u.assinatura
        assert a.gateway_subscription_id == p1['subscription'] and a.status == 'active'
        assert asaas.assinaturas[p1['subscription']]['deleted'] is True, 'recorrência nova seguiria cobrando'
        assert a.cancelado_em is not None and a.periodo_atual_fim is not None, 'o mês pago vale'
        assert a.cortesia_vigente()
        assert PagamentoRecebido.query.filter_by(gateway_payment_id=p1['id']).count() == 1
        assert _avisos(u, 'assinatura_cancelada') == []

    def test_asaas_recusa_cancelar_a_recorrencia_nova_avisa_os_admins(self, asaas, seed_planos, monkeypatch):
        admin, u = _admin(), cen.usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        BillingService.conceder_cortesia(u, admin)
        p1 = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)

        def recusar(*a, **k):
            raise requests.ConnectionError('Asaas instável')
        monkeypatch.setattr(cen.billing.requests, 'delete', recusar)
        assert cen.webhook('PAYMENT_CONFIRMED', p1) is True, 'o webhook não pode falhar por isso'
        assert PagamentoRecebido.query.filter_by(gateway_payment_id=p1['id']).count() == 1
        assert u.assinatura.status == 'active' and u.assinatura.cancelado_em is None
        aviso = _avisos(admin, 'cortesia')
        assert len(aviso) == 1 and p1['subscription'] in aviso[0].mensagem

    def test_renovacao_normal_sem_cortesia_nao_e_cancelada(self, asaas, seed_planos):
        u = cen.usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        p1 = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)
        cen.webhook('PAYMENT_CONFIRMED', p1)
        cen.webhook('PAYMENT_CONFIRMED', asaas.cobranca_cartao(p1['subscription']))
        assert not asaas.assinaturas[p1['subscription']].get('deleted')
        assert u.assinatura.cancelado_em is None

    @pytest.mark.parametrize('evento, status', [('PAYMENT_REFUNDED', 'REFUNDED'),
                                                ('PAYMENT_CHARGEBACK_REQUESTED', 'CHARGEBACK_REQUESTED')])
    def test_estorno_ou_contestacao_durante_a_cortesia_nao_corta_o_acesso(self, asaas, seed_planos, evento, status):
        admin, u = _admin(), cen.usuario()
        cen.gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        BillingService.conceder_cortesia(u, admin)
        pid = u.assinatura.gateway_ultimo_pagamento_confirmado_id
        asaas.cobrancas[pid]['status'] = status
        cen.webhook(evento, asaas.cobrancas[pid])
        assert u.assinatura.status == 'canceled' and BillingService.usuario_tem_acesso_premium(u)
        BillingService.revogar_cortesia(u, admin)
        assert not BillingService.usuario_tem_acesso_premium(u), 'sem a cortesia, vale o estorno'

    def test_professor_com_cortesia_e_estorno_continua_gerenciando(self, asaas, seed_planos):
        admin, p = _admin(), cen.usuario('professor')
        cen.alunos_para(p, 5)
        cen.gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        BillingService.conceder_cortesia(p, admin)
        pid = p.assinatura.gateway_ultimo_pagamento_confirmado_id
        asaas.cobrancas[pid]['status'] = 'REFUNDED'
        cen.webhook('PAYMENT_REFUNDED', asaas.cobrancas[pid])
        assert BillingService.professor_acesso_alunos_liberado(p)
        BillingService.revogar_cortesia(p, admin)
        assert not BillingService.professor_acesso_alunos_liberado(p)

    def test_aviso_exatamente_no_limite_de_7_dias(self, asaas, seed_planos):
        admin, u = _admin(), cen.usuario()
        BillingService.conceder_cortesia(u, admin, ate=_hoje_brt() + timedelta(days=7))
        fim = Assinatura._aware(u.assinatura.cortesia_ate)
        assert BillingService.notificar_fim_cortesias(agora=fim - timedelta(days=7, seconds=1)) == 0
        assert BillingService.notificar_fim_cortesias(agora=fim - timedelta(days=7)) == 1

    def test_exclusao_da_conta_com_cortesia(self, asaas, seed_planos):
        from services.privacidade_service import PrivacidadeService
        admin, u = _admin(), cen.usuario()
        BillingService.conceder_cortesia(u, admin, motivo='parceria')
        dados = PrivacidadeService.exportar_dados(u)
        texto = str(dados)
        assert 'cortesia_desde' in texto and 'parceria' in texto
        assert PrivacidadeService.anonimizar_conta(u) is not False
        a = db.session.get(User, u.id).assinatura
        assert a.cortesia_desde is None and a.cortesia_motivo is None and not a.cortesia_vigente()

    def test_reconciliacao_ignora_a_cortesia(self, asaas, seed_planos):
        from services.reconciliacao_asaas_service import ReconciliacaoAsaasService
        admin, u = _admin(), cen.usuario()
        cen.gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        BillingService.conceder_cortesia(u, admin)
        rel = ReconciliacaoAsaasService.reconciliar(_hoje_brt() - timedelta(days=2), executar=True)
        assert rel.confirmados == [] and rel.erros == [] and u.assinatura.cortesia_vigente()

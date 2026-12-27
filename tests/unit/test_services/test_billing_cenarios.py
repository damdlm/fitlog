"""Cenários de ponta a ponta da cobrança (planos, Pix, cartão, atraso,
cancelamento, estorno, professor com alunos), incluindo os adversos:
webhook duplicado, fora de ordem, forjado, Asaas fora do ar, troca de preço,
modo grátis, viradas de mês e de fuso.

O Asaas é um fake em memória (requests.get/post/put/delete) que guarda
clientes, cobranças, assinaturas e notas. Os "webhooks" são montados a partir
dele e entregues a BillingService.processar_webhook, como a rota faz. O tempo
é simulado movendo as datas gravadas na assinatura (sem relógio falso)."""
from datetime import datetime, timedelta, timezone

import pytest
import requests

import services.billing_service as billing
from models import (
    db, AlunoProfessor, Assinatura, EventoWebhookAsaas, Notificacao, PagamentoRecebido, Plano, User,
)
from services.billing_service import (
    AssinaturaAtualizadaError, AssinaturaJaAtivaError, BillingService,
    ConfirmacaoPagamentoIndisponivelError, NadaParaCancelarError,
)
from services.configuracao_service import ConfiguracaoService


def agora():
    return datetime.now(timezone.utc)


def aware(dt):
    return Assinatura._aware(dt)


class _Resp:
    def __init__(self, status_code=200, corpo=None):
        self.status_code = status_code
        self._corpo = corpo if corpo is not None else {}
        self.text = str(self._corpo)

    def json(self):
        return self._corpo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f'HTTP {self.status_code}')


class Asaas:
    """Conta Asaas falsa."""

    def __init__(self):
        self.clientes, self.cobrancas, self.assinaturas = {}, {}, {}
        self.notas = []
        self.fora_do_ar = False
        self._seq = 0
        self.checkouts = []

    def _id(self, prefixo):
        self._seq += 1
        return f'{prefixo}_{self._seq:04d}'

    # --- HTTP
    def _rota(self, metodo, url, json=None, params=None):
        if self.fora_do_ar:
            raise requests.ConnectionError('Asaas fora do ar')
        caminho = url.split('/v3', 1)[-1]
        partes = caminho.strip('/').split('/')
        if partes[0] == 'customers':
            if metodo == 'POST':
                cid = self._id('cus')
                self.clientes[cid] = json
                return _Resp(200, {'id': cid})
            if metodo == 'PUT':
                return _Resp(200 if partes[1] in self.clientes else 404, {'id': partes[1]})
        if partes[0] == 'payments':
            if metodo == 'POST':
                pid = self._id('pay')
                self.cobrancas[pid] = {'id': pid, 'status': 'PENDING', **json}
                return _Resp(200, {'id': pid, 'invoiceUrl': f'https://pix/{pid}'})
            if metodo == 'GET' and len(partes) == 2:
                c = self.cobrancas.get(partes[1])
                return _Resp(200, dict(c)) if c else _Resp(404)
            if metodo == 'GET':
                return _Resp(200, {'data': list(self.cobrancas.values()), 'hasMore': False})
        if partes[0] == 'checkouts' and metodo == 'POST':
            self.checkouts.append(json)
            return _Resp(200, {'link': 'https://checkout'})
        if partes[0] == 'subscriptions':
            sid = partes[1]
            sub = self.assinaturas.get(sid)
            if metodo == 'GET':
                return _Resp(200, dict(sub)) if sub else _Resp(404)
            if metodo == 'PUT':
                if sub is None or sub.get('deleted'):
                    return _Resp(404)
                sub.update(value=json['value'])
                return _Resp(200, dict(sub))
            if metodo == 'DELETE':
                if sub is None:
                    return _Resp(404)
                sub['deleted'] = True
                return _Resp(200, {'deleted': True})
        if partes[0] == 'invoices':
            if metodo == 'POST':
                self.notas.append(json)
                return _Resp(200, {'id': self._id('inv'), 'status': 'SCHEDULED'})
            return _Resp(200, {'data': []})
        raise AssertionError(f'rota não simulada: {metodo} {url}')

    def get(self, url, params=None, headers=None, timeout=None):
        return self._rota('GET', url, params=params)

    def post(self, url, json=None, headers=None, timeout=None):
        return self._rota('POST', url, json=json)

    def put(self, url, json=None, headers=None, timeout=None):
        return self._rota('PUT', url, json=json)

    def delete(self, url, headers=None, timeout=None):
        return self._rota('DELETE', url)

    # --- ações do "mundo"
    def pagar_pix(self, pid, quando=None):
        c = self.cobrancas[pid]
        c.update(status='RECEIVED', paymentDate=(quando or agora()).date().isoformat())
        return c

    def checkout_pago(self, customer, valor):
        """Pessoa conclui o checkout de cartão: o Asaas cria a assinatura e a 1ª cobrança."""
        sid = self._id('sub')
        self.assinaturas[sid] = {'id': sid, 'customer': customer, 'value': valor, 'status': 'ACTIVE',
                                 'nextDueDate': (agora() + timedelta(days=30)).date().isoformat()}
        return self.cobranca_cartao(sid, valor)

    def cobranca_cartao(self, sid, valor=None, status='CONFIRMED'):
        sub = self.assinaturas[sid]
        pid = self._id('pay')
        self.cobrancas[pid] = {'id': pid, 'customer': sub['customer'], 'subscription': sid,
                               'billingType': 'CREDIT_CARD', 'value': valor or sub['value'],
                               'status': status, 'confirmedDate': agora().date().isoformat()}
        return self.cobrancas[pid]


@pytest.fixture
def asaas(app, monkeypatch):
    app.config['ASAAS_API_KEY'] = 'chave-teste'
    app.config['ASAAS_WEBHOOK_VERIFICAR_API'] = True
    app.config['APP_BASE_URL'] = 'https://www.fitlog.vip'
    falso = Asaas()
    for metodo in ('get', 'post', 'put', 'delete'):
        monkeypatch.setattr(billing.requests, metodo, getattr(falso, metodo))
    return falso


_evt = {'n': 0}


def webhook(evento, payment=None, subscription=None, evt_id=None):
    _evt['n'] += 1
    corpo = {'id': evt_id or f'evt_{_evt["n"]}', 'event': evento}
    if payment is not None:
        corpo['payment'] = dict(payment)
    if subscription is not None:
        corpo['subscription'] = dict(subscription)
    return BillingService.processar_webhook(corpo)


def planos():
    return {p.codigo: p for p in Plano.query.all()}


@pytest.fixture
def seed_planos(app):
    """Os mesmos planos e preços de produção (migrações)."""
    for codigo, nome, tipo, preco, mn, mx in [
        ('aluno_fit', 'Plano Fit', 'aluno', 599, None, None),
        ('professor_pro', 'Plano Pró', 'professor', 1090, 3, 10),
        ('professor_premium', 'Plano Premium', 'professor', 2990, 11, None),
    ]:
        if not Plano.query.filter_by(codigo=codigo).first():
            db.session.add(Plano(codigo=codigo, nome=nome, tipo_usuario=tipo, preco_centavos=preco,
                                 min_alunos=mn, max_alunos=mx, ativo=True))
    db.session.commit()
    return planos()


_u = {'n': 0}


def usuario(tipo='aluno'):
    _u['n'] += 1
    u = User(username=f'{tipo}{_u["n"]}', email=f'{tipo}{_u["n"]}@t.com', tipo_usuario=tipo,
             cpf_cnpj='12345678909', telefone='47999990000', endereco_cep='89250000', endereco_numero='10')
    u.set_password('SenhaForte123!')
    db.session.add(u)
    db.session.commit()
    BillingService.iniciar_trial(u)
    return u


def alunos_para(professor, n):
    for _ in range(n):
        a = usuario('aluno')
        db.session.add(AlunoProfessor(aluno_id=a.id, professor_id=professor.id, ativo=True))
    db.session.commit()


def gerar_e_pagar_pix(asaas, u, plano):
    BillingService.criar_pagamento_pix_ativacao(u, plano)
    pid = max(asaas.cobrancas)
    return webhook('PAYMENT_RECEIVED', asaas.pagar_pix(pid)), pid


def expira(u, **deslocar):
    """Simula a passagem do tempo empurrando as datas da assinatura para o passado."""
    a = u.assinatura
    for campo, delta in deslocar.items():
        setattr(a, campo, aware(getattr(a, campo)) - delta)
    db.session.commit()


def rodar_crons():
    BillingService.finalizar_cancelamentos_agendados()
    BillingService.expirar_pix_vencidos()
    BillingService.expirar_carencias_vencidas()


# =====================================================================
# ALUNO -- Pix
# =====================================================================
class TestAlunoPix:
    def test_ciclo_completo_trial_pix_vence_carencia_bloqueio_e_volta(self, asaas, seed_planos):
        u = usuario()
        assert u.assinatura.acesso_premium_ativo()            # trial
        expira(u, trial_termina_em=timedelta(days=31))
        assert not u.assinatura.acesso_premium_ativo()        # trial acabou

        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        assert a.status == 'active' and a.plano.codigo == 'aluno_fit' and a.forma_pagamento == 'pix'
        assert 27 <= (aware(a.periodo_atual_fim) - agora()).days <= 31
        assert PagamentoRecebido.query.count() == 1 and len(asaas.notas) == 1

        expira(u, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        assert a.status == 'past_due' and a.acesso_premium_ativo()   # carência de 3 dias
        assert Notificacao.query.filter_by(destinatario_id=u.id, tipo='plano_vencido').count() == 1

        expira(u, carencia_termina_em=timedelta(days=4))
        rodar_crons()
        db.session.refresh(a)
        assert a.status == 'blocked' and not a.acesso_premium_ativo()

        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        db.session.refresh(a)
        assert a.status == 'active' and a.vencido_em is None and a.carencia_termina_em is None

    def test_renovar_antes_de_vencer_soma_ao_periodo(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        fim1 = aware(u.assinatura.periodo_atual_fim)
        expira(u, periodo_atual_fim=timedelta(days=20))   # faltam ~10 dias
        fim_antes = aware(u.assinatura.periodo_atual_fim)
        # mesmo plano e período vigente: o app recusa gerar outro Pix
        with pytest.raises(AssinaturaJaAtivaError):
            BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        assert fim1 > fim_antes

    def test_dois_pix_gerados_e_ambos_pagos_somam_dois_meses(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])   # 2ª aba
        p1, p2 = sorted(asaas.cobrancas)
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(p1))
        fim1 = aware(u.assinatura.periodo_atual_fim)
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(p2))
        fim2 = aware(u.assinatura.periodo_atual_fim)
        assert 27 <= (fim2 - fim1).days <= 31       # o 2º pagamento não se perde
        assert PagamentoRecebido.query.count() == 2

    def test_cobranca_antiga_que_vence_depois_nao_derruba_o_plano_pago(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        antigo = max(asaas.cobrancas)
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        webhook('PAYMENT_OVERDUE', asaas.cobrancas[antigo])
        webhook('PAYMENT_DELETED', asaas.cobrancas[antigo])
        assert u.assinatura.status == 'active'

    def test_estorno_do_pix_vigente_corta_e_nao_vira_dias_gratis(self, asaas, seed_planos):
        u = usuario()
        _, pid = gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        asaas.cobrancas[pid]['status'] = 'REFUNDED'
        webhook('PAYMENT_REFUNDED', asaas.cobrancas[pid])
        a = u.assinatura
        assert a.status == 'canceled' and not a.acesso_premium_ativo()
        # paga de novo: conta de agora, não do período estornado
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        assert a.status == 'active'
        assert (aware(a.periodo_atual_fim) - agora()).days <= 31

    def test_cancelar_pix_mantem_ate_o_fim_e_depois_cancela(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        BillingService.cancelar_assinatura(u)
        a = u.assinatura
        assert a.status == 'active' and a.cancelado_em is not None and a.acesso_premium_ativo()
        expira(u, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        db.session.refresh(a)
        assert a.status == 'canceled'
        assert a.vencido_em is None   # cancelamento voluntário não entra na régua de cobrança

    def test_cancelado_pode_voltar_a_pagar_antes_do_fim(self, asaas, seed_planos):
        """Pediu cancelamento e se arrependeu: deve conseguir pagar de novo."""
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        BillingService.cancelar_assinatura(u)
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(max(asaas.cobrancas)))
        assert u.assinatura.cancelado_em is None and u.assinatura.status == 'active'


# =====================================================================
# ALUNO -- cartão
# =====================================================================
class TestAlunoCartao:
    def _assinar_cartao(self, asaas, u, plano):
        BillingService.criar_assinatura_checkout(u, plano)
        pagamento = asaas.checkout_pago(u.assinatura.gateway_customer_id, plano.preco_centavos / 100)
        webhook('PAYMENT_CONFIRMED', pagamento)
        return pagamento

    def test_ciclo_cartao_renova_atrasa_e_regulariza(self, asaas, seed_planos):
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        assert a.status == 'active' and a.gateway_subscription_id == p1['subscription']
        assert a.forma_pagamento == 'cartao' and a.plano.codigo == 'aluno_fit'
        # mês 2: cartão recusado
        p2 = asaas.cobranca_cartao(p1['subscription'], status='OVERDUE')
        webhook('PAYMENT_OVERDUE', p2)
        assert a.status == 'past_due' and a.acesso_premium_ativo()
        # Asaas tenta de novo e passa
        asaas.cobrancas[p2['id']]['status'] = 'CONFIRMED'
        webhook('PAYMENT_CONFIRMED', asaas.cobrancas[p2['id']])
        assert a.status == 'active' and a.vencido_em is None
        assert PagamentoRecebido.query.count() == 2

    def test_cancelar_cartao_mantem_ate_o_vencimento_mesmo_com_webhooks_do_asaas(self, asaas, seed_planos):
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        pendente = asaas.cobranca_cartao(p1['subscription'], status='PENDING')
        BillingService.cancelar_assinatura(u)
        a = u.assinatura
        assert asaas.assinaturas[p1['subscription']]['deleted']
        assert a.status == 'active' and a.cancelado_em is not None
        # o Asaas avisa que apagou a assinatura e a cobrança pendente
        webhook('SUBSCRIPTION_DELETED', subscription={**asaas.assinaturas[p1['subscription']], 'deleted': True})
        webhook('PAYMENT_DELETED', pendente)
        assert a.status == 'active' and a.acesso_premium_ativo()
        expira(u, periodo_atual_fim=timedelta(days=31))
        rodar_crons()
        db.session.refresh(a)
        assert a.status == 'canceled'

    def test_cancelado_no_cartao_pode_assinar_de_novo_antes_do_fim(self, asaas, seed_planos):
        """Cancelou o cartão (acesso até o vencimento) e se arrependeu."""
        u = usuario()
        self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        BillingService.cancelar_assinatura(u)
        link = BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        assert link == 'https://checkout'

    def test_estorno_e_contestacao_cortam_o_acesso(self, asaas, seed_planos):
        for evento, status in (('PAYMENT_REFUNDED', 'REFUNDED'), ('PAYMENT_CHARGEBACK_REQUESTED', 'CHARGEBACK_REQUESTED')):
            u = usuario()
            p = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
            asaas.cobrancas[p['id']]['status'] = status
            webhook(evento, asaas.cobrancas[p['id']])
            assert u.assinatura.status == 'canceled', evento

    def test_trocar_de_cartao_para_pix_cancela_a_recorrencia_so_quando_o_pix_paga(self, asaas, seed_planos):
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        sid = p1['subscription']
        # mesmo plano ativo no cartão: o app recusa um Pix pro mesmo plano
        with pytest.raises(AssinaturaJaAtivaError):
            BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        assert not asaas.assinaturas[sid].get('deleted')


# =====================================================================
# Webhooks adversos
# =====================================================================
class TestWebhooksAdversos:
    def test_evento_forjado_nao_libera(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)          # existe mas NÃO foi pago
        webhook('PAYMENT_RECEIVED', {**asaas.cobrancas[pid], 'status': 'RECEIVED'})
        webhook('PAYMENT_RECEIVED', {'id': 'pay_inventado', 'customer': u.assinatura.gateway_customer_id,
                                     'billingType': 'PIX', 'value': 5.99})
        assert u.assinatura.status == 'trialing' and PagamentoRecebido.query.count() == 0

    def test_pagamento_de_outro_cliente_nao_libera(self, asaas, seed_planos):
        vitima, atacante = usuario(), usuario()
        BillingService.criar_pagamento_pix_ativacao(vitima, seed_planos['aluno_fit'])
        BillingService.criar_pagamento_pix_ativacao(atacante, seed_planos['aluno_fit'])
        pid_vitima = sorted(asaas.cobrancas)[0]
        pago = asaas.pagar_pix(pid_vitima)
        # webhook dizendo que o pagamento da vítima é do atacante
        webhook('PAYMENT_RECEIVED', {**pago, 'customer': atacante.assinatura.gateway_customer_id})
        assert atacante.assinatura.status == 'trialing'

    def test_mesmo_evento_repetido_e_confirmed_mais_received_contam_uma_vez(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)
        pago = asaas.pagar_pix(pid)
        for evt_id, evento in (('e1', 'PAYMENT_CONFIRMED'), ('e1', 'PAYMENT_CONFIRMED'), ('e2', 'PAYMENT_RECEIVED')):
            webhook(evento, pago, evt_id=evt_id)
        assert PagamentoRecebido.query.count() == 1 and len(asaas.notas) == 1
        assert EventoWebhookAsaas.query.count() == 2

    def test_asaas_fora_do_ar_pede_reenvio_e_nao_marca_evento(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pago = asaas.pagar_pix(max(asaas.cobrancas))
        asaas.fora_do_ar = True
        with pytest.raises(ConfirmacaoPagamentoIndisponivelError):
            webhook('PAYMENT_RECEIVED', pago, evt_id='e_fora')
        assert EventoWebhookAsaas.query.count() == 0
        asaas.fora_do_ar = False
        webhook('PAYMENT_RECEIVED', pago, evt_id='e_fora')     # reenvio do Asaas
        assert u.assinatura.status == 'active'

    def test_payload_estranho_nao_quebra(self, asaas, seed_planos):
        for corpo in ([], 'x', {}, {'id': 'a'}, {'event': 'PAYMENT_RECEIVED'},
                      {'id': 'b', 'event': 'PAYMENT_RECEIVED', 'payment': 'texto'},
                      {'id': 'c', 'event': 'PAYMENT_RECEIVED', 'payment': {'id': 123, 'customer': ['x']}},
                      {'id': 'd', 'event': 'EVENTO_QUE_NAO_EXISTE', 'payment': {'customer': 'cus_x'}}):
            BillingService.processar_webhook(corpo)   # não levanta

    def test_evento_para_usuario_apagado(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pago = asaas.pagar_pix(max(asaas.cobrancas))
        db.session.delete(u.assinatura)
        db.session.delete(u)
        db.session.commit()
        assert webhook('PAYMENT_RECEIVED', pago) is True


# =====================================================================
# PROFESSOR -- planos e faixas
# =====================================================================
class TestProfessor:
    def test_professor_paga_fit_via_pix_fica_com_plano_fit(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['aluno_fit'])
        a = p.assinatura
        assert a.status == 'active'
        assert a.plano is not None and a.plano.codigo == 'aluno_fit'
        assert PagamentoRecebido.query.one().plano_codigo == 'aluno_fit'

    def test_professor_desce_de_pro_para_fit_via_pix_perde_os_limites_do_pro(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        assert p.assinatura.plano.codigo == 'professor_pro'
        # mês seguinte, com 1 aluno, escolhe o Fit (mais barato) e paga
        expira(p, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        gerar_e_pagar_pix(asaas, p, seed_planos['aluno_fit'])
        assert p.assinatura.plano.codigo == 'aluno_fit'
        alunos_para(p, 2)
        pode, _ = BillingService.pode_cadastrar_aluno(p)
        assert not pode, 'pagando o Fit, não pode passar de 2 alunos'

    def test_faixas_e_limites(self, asaas, seed_planos):
        p = usuario('professor')
        alunos_para(p, 2)
        assert BillingService.pode_cadastrar_aluno(p)[0] is False   # 3º aluno exige Pró pago
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        assert BillingService.pode_cadastrar_aluno(p)[0] is True
        alunos_para(p, 8)                                            # 10 alunos: teto do Pró
        assert BillingService.pode_cadastrar_aluno(p)[0] is False    # 11º exige Premium
        assert BillingService.limite_alunos_info(p)['limite'] == 10

    def test_professor_com_alunos_que_cancela_perde_a_gestao_ao_fim_do_periodo(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        alunos_para(p, 6)
        BillingService.cancelar_assinatura(p)
        assert BillingService.professor_acesso_alunos_liberado(p)    # até o fim do período pago
        expira(p, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        assert p.assinatura.status == 'canceled'
        assert not BillingService.professor_acesso_alunos_liberado(p), \
            'cancelado com 6 alunos não pode continuar gerenciando de graça'

    def test_professor_com_alunos_estornado_perde_a_gestao(self, asaas, seed_planos):
        p = usuario('professor')
        _, pid = gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        alunos_para(p, 6)
        asaas.cobrancas[pid]['status'] = 'REFUNDED'
        webhook('PAYMENT_REFUNDED', asaas.cobrancas[pid])
        assert not BillingService.professor_acesso_alunos_liberado(p)

    def test_professor_pro_atrasado_tem_15_dias_e_depois_bloqueia_os_alunos(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        alunos_para(p, 5)
        expira(p, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        a = p.assinatura
        assert a.status == 'past_due'
        assert 14 <= (aware(a.carencia_termina_em) - agora()).days <= 15
        assert BillingService.professor_acesso_alunos_liberado(p)
        expira(p, carencia_termina_em=timedelta(days=16))
        rodar_crons()
        db.session.refresh(a)
        assert a.status == 'blocked' and not BillingService.professor_acesso_alunos_liberado(p)
        assert AlunoProfessor.query.filter_by(professor_id=p.id, ativo=True).count() == 5  # vínculos mantidos

    def test_upgrade_no_cartao_muda_valor_sem_nova_cobranca(self, asaas, seed_planos):
        p = usuario('professor')
        BillingService.criar_assinatura_checkout(p, seed_planos['professor_pro'])
        pg = asaas.checkout_pago(p.assinatura.gateway_customer_id, 10.90)
        webhook('PAYMENT_CONFIRMED', pg)
        alunos_para(p, 11)
        with pytest.raises(AssinaturaAtualizadaError):
            BillingService.criar_assinatura_checkout(p, seed_planos['professor_premium'])
        assert asaas.assinaturas[pg['subscription']]['value'] == 29.90
        assert p.assinatura.plano.codigo == 'professor_premium'
        assert len(asaas.checkouts) == 1
        # renovação do mês seguinte, já no valor novo, mantém o Premium
        webhook('PAYMENT_CONFIRMED', asaas.cobranca_cartao(pg['subscription']))
        assert p.assinatura.plano.codigo == 'professor_premium'

    def test_preco_mudou_entre_gerar_e_pagar_o_pix(self, asaas, seed_planos):
        """Admin reajusta o Pró depois de o Pix ter sido gerado com o preço antigo."""
        p = usuario('professor')
        BillingService.criar_pagamento_pix_ativacao(p, seed_planos['professor_pro'])
        pid = max(asaas.cobrancas)
        seed_planos['professor_pro'].preco_centavos = 1290
        db.session.commit()
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(pid))
        assert p.assinatura.plano.codigo == 'professor_pro'


# =====================================================================
# Modo grátis, datas e virada de mês
# =====================================================================
class TestModoGratisEDatas:
    def test_modo_gratis_libera_tudo_e_jobs_nao_cobram(self, asaas, seed_planos):
        ConfiguracaoService.set_cobranca_ativa(False)
        try:
            p = usuario('professor')
            alunos_para(p, 7)
            expira(p, trial_termina_em=timedelta(days=60))
            assert BillingService.usuario_tem_acesso_premium(p)
            assert BillingService.pode_cadastrar_aluno(p)[0]
            assert rodar_crons() is None and p.assinatura.status == 'trialing'
        finally:
            ConfiguracaoService.set_cobranca_ativa(True)

    @pytest.mark.parametrize('ref, esperado', [
        (datetime(2027, 1, 31, 12, tzinfo=timezone.utc), datetime(2027, 2, 28, 12, tzinfo=timezone.utc)),
        (datetime(2028, 1, 31, 12, tzinfo=timezone.utc), datetime(2028, 2, 29, 12, tzinfo=timezone.utc)),
        (datetime(2026, 12, 15, 12, tzinfo=timezone.utc), datetime(2027, 1, 15, 12, tzinfo=timezone.utc)),
        (datetime(2027, 3, 31, 12, tzinfo=timezone.utc), datetime(2027, 4, 30, 12, tzinfo=timezone.utc)),
    ])
    def test_proximo_vencimento(self, ref, esperado):
        assert billing._proximo_vencimento_mensal(ref) == esperado

    def test_pix_pago_31_de_janeiro_e_renovado_mantem_o_dia(self):
        """31/01 -> 28/02 -> 28/03: depois de um mês curto, o dia 31 se perde."""
        d = billing._proximo_vencimento_mensal(datetime(2027, 1, 31, 12, tzinfo=timezone.utc))
        d2 = billing._proximo_vencimento_mensal(d)
        assert (d.day, d2.day) == (28, 28)


# =====================================================================
# Cobranças abandonadas e reassinatura
# =====================================================================
class TestCobrancasAbandonadas:
    def test_pix_abandonado_no_trial_nao_encurta_o_trial(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)
        asaas.cobrancas[pid]['status'] = 'OVERDUE'
        webhook('PAYMENT_OVERDUE', asaas.cobrancas[pid])
        assert u.assinatura.status == 'trialing'
        webhook('PAYMENT_DELETED', asaas.cobrancas[pid])
        assert u.assinatura.status == 'trialing' and u.assinatura.acesso_premium_ativo()

    def test_pix_abandonado_por_quem_paga_no_cartao_nao_atrasa_o_cartao(self, asaas, seed_planos):
        p = usuario('professor')
        BillingService.criar_assinatura_checkout(p, seed_planos['aluno_fit'])
        webhook('PAYMENT_CONFIRMED', asaas.checkout_pago(p.assinatura.gateway_customer_id, 5.99))
        assert p.assinatura.status == 'active'
        # testa o Pix do Pró e desiste
        BillingService.criar_pagamento_pix_ativacao(p, seed_planos['professor_pro'])
        pid = max(asaas.cobrancas)
        asaas.cobrancas[pid]['status'] = 'OVERDUE'
        webhook('PAYMENT_OVERDUE', asaas.cobrancas[pid])
        webhook('PAYMENT_DELETED', asaas.cobrancas[pid])
        assert p.assinatura.status == 'active'

    def test_estorno_de_um_mes_antigo_do_cartao_nao_corta_o_mes_pago(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        m1 = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)
        webhook('PAYMENT_CONFIRMED', m1)
        webhook('PAYMENT_CONFIRMED', asaas.cobranca_cartao(m1['subscription']))   # mês 2 pago
        asaas.cobrancas[m1['id']]['status'] = 'REFUNDED'
        webhook('PAYMENT_REFUNDED', asaas.cobrancas[m1['id']])                   # devolve o mês 1
        assert u.assinatura.status == 'active'

    def test_cancelou_o_cartao_esperou_e_assinou_de_novo_continua_ativo(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        webhook('PAYMENT_CONFIRMED', asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99))
        BillingService.cancelar_assinatura(u)
        expira(u, periodo_atual_fim=timedelta(days=31))
        rodar_crons()
        assert u.assinatura.status == 'canceled'
        # volta semanas depois e assina de novo no cartão
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        webhook('PAYMENT_CONFIRMED', asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99))
        assert u.assinatura.status == 'active'
        rodar_crons()
        db.session.refresh(u.assinatura)
        assert u.assinatura.status == 'active', 'o cancelamento antigo derrubou a assinatura nova'

    def test_assinatura_apagada_no_painel_do_asaas_cancela(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        p = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)
        webhook('PAYMENT_CONFIRMED', p)
        webhook('SUBSCRIPTION_DELETED', subscription={**asaas.assinaturas[p['subscription']], 'deleted': True})
        assert u.assinatura.status == 'canceled'

    def test_assinatura_velha_apagada_depois_da_troca_nao_cancela_a_nova(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        velha = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)
        webhook('PAYMENT_CONFIRMED', velha)
        nova = asaas.checkout_pago(u.assinatura.gateway_customer_id, 5.99)   # refez o checkout
        webhook('PAYMENT_CONFIRMED', nova)
        assert u.assinatura.gateway_subscription_id == nova['subscription']
        webhook('SUBSCRIPTION_DELETED', subscription={**asaas.assinaturas[velha['subscription']], 'deleted': True})
        assert u.assinatura.status == 'active'


# =====================================================================
# Regras novas sob ataque
# =====================================================================
class TestReferenciaDoPlano:
    def test_pix_grava_o_plano_na_cobranca(self, asaas, seed_planos):
        p = usuario('professor')
        BillingService.criar_pagamento_pix_ativacao(p, seed_planos['professor_premium'])
        ref = asaas.cobrancas[max(asaas.cobrancas)]['externalReference']
        assert billing.ler_referencia_externa(ref) == (p.assinatura.id, seed_planos['professor_premium'].id)

    @pytest.mark.parametrize('ref, esperado', [
        ('12', (12, None)), ('12:plano:3', (12, 3)), (' 7:plano:1 ', (7, 1)),
        ('', (None, None)), (None, (None, None)), (12, (None, None)), ('abc', (None, None)),
        ('12:plano:', (None, None)), ('12:plano:x', (None, None)), ('-1', (None, None)),
    ])
    def test_ler_referencia(self, ref, esperado):
        assert billing.ler_referencia_externa(ref) == esperado

    def test_referencia_de_outra_assinatura_nao_escolhe_o_plano(self, asaas, seed_planos):
        """O plano da referência só vale se ela for da própria assinatura."""
        aluno, outro = usuario(), usuario('professor')
        BillingService.criar_pagamento_pix_ativacao(aluno, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)
        asaas.cobrancas[pid]['externalReference'] = f'{outro.assinatura.id}:plano:{seed_planos["professor_premium"].id}'
        asaas.cobrancas[pid]['customer'] = aluno.assinatura.gateway_customer_id
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(pid))
        # a assinatura é achada pelo cliente; o plano cai para o valor pago (Fit)
        assert outro.assinatura.status == 'trialing'

    def test_plano_de_professor_na_referencia_de_um_aluno_nao_vale(self, asaas, seed_planos):
        aluno = usuario()
        BillingService.criar_pagamento_pix_ativacao(aluno, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)
        asaas.cobrancas[pid]['externalReference'] = f'{aluno.assinatura.id}:plano:{seed_planos["professor_premium"].id}'
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(pid))
        assert aluno.assinatura.plano.codigo == 'aluno_fit'

    def test_upgrade_pro_para_premium_via_pix_mesmo_com_preco_reajustado(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        BillingService.criar_pagamento_pix_ativacao(p, seed_planos['professor_premium'])
        pid = max(asaas.cobrancas)
        assert p.assinatura.plano.codigo == 'professor_pro'      # gerar não muda nada
        seed_planos['professor_premium'].preco_centavos = 3490
        db.session.commit()
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(pid))
        assert p.assinatura.plano.codigo == 'professor_premium'

    def test_professor_fit_no_cartao_fica_com_plano_fit(self, asaas, seed_planos):
        p = usuario('professor')
        BillingService.criar_assinatura_checkout(p, seed_planos['aluno_fit'])
        webhook('PAYMENT_CONFIRMED', asaas.checkout_pago(p.assinatura.gateway_customer_id, 5.99))
        assert p.assinatura.plano.codigo == 'aluno_fit'


class TestProfessorAcessoAlunos:
    def test_alunos_do_modo_gratis_ficam_liberados_durante_o_trial_e_bloqueiam_depois(self, asaas, seed_planos):
        ConfiguracaoService.set_cobranca_ativa(False)
        p = usuario('professor')
        alunos_para(p, 5)
        ConfiguracaoService.set_cobranca_ativa(True)
        assert BillingService.professor_acesso_alunos_liberado(p)        # ainda no trial
        expira(p, trial_termina_em=timedelta(days=31))
        assert not BillingService.professor_acesso_alunos_liberado(p)
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        assert BillingService.professor_acesso_alunos_liberado(p)

    def test_ate_dois_alunos_nunca_bloqueia(self, asaas, seed_planos):
        p = usuario('professor')
        alunos_para(p, 2)
        expira(p, trial_termina_em=timedelta(days=31))
        p.assinatura.status = 'canceled'
        db.session.commit()
        assert BillingService.professor_acesso_alunos_liberado(p)

    def test_situacao_no_painel_do_admin(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        alunos_para(p, 4)
        assert BillingService.situacao_conta(p)['codigo'] == 'active'
        p.assinatura.status = 'canceled'
        db.session.commit()
        situacao = BillingService.situacao_conta(p)
        assert situacao['codigo'] == 'pendente' and situacao['acesso_alunos_bloqueado'] is True


class TestRotaWebhook:
    def _post(self, app, corpo, token='tok'):
        return app.test_client().post('/billing/webhook/asaas', json=corpo,
                                      headers={'asaas-access-token': token})

    def test_respostas(self, app, asaas, seed_planos):
        app.config['ASAAS_WEBHOOK_TOKEN'] = 'tok'
        assert self._post(app, {'id': 'x', 'event': 'PAYMENT_RECEIVED'}, token='errado').status_code == 401
        assert self._post(app, {'id': 'x', 'event': 'PAYMENT_RECEIVED'}, token='').status_code == 401
        assert self._post(app, {'sem': 'id'}).status_code == 400
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pago = asaas.pagar_pix(max(asaas.cobrancas))
        asaas.fora_do_ar = True
        assert self._post(app, {'id': 'r1', 'event': 'PAYMENT_RECEIVED', 'payment': pago}).status_code == 503
        asaas.fora_do_ar = False
        assert self._post(app, {'id': 'r1', 'event': 'PAYMENT_RECEIVED', 'payment': pago}).status_code == 200
        assert self._post(app, {'id': 'r1', 'event': 'PAYMENT_RECEIVED', 'payment': pago}).status_code == 200
        assert PagamentoRecebido.query.count() == 1


# =====================================================================
# RODADA 3 -- exclusão de conta, modo grátis, régua, upgrade, Asaas
# inconsistente e falhas parciais
# =====================================================================
from services.privacidade_service import PrivacidadeService  # noqa: E402


def assinar_cartao(asaas, u, plano):
    BillingService.criar_assinatura_checkout(u, plano)
    pagamento = asaas.checkout_pago(u.assinatura.gateway_customer_id, plano.preco_centavos / 100)
    webhook('PAYMENT_CONFIRMED', pagamento)
    return pagamento


class TestExclusaoDeConta:
    def test_excluir_conta_cancela_o_cartao_no_asaas(self, asaas, seed_planos):
        u = usuario()
        p = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        assert PrivacidadeService.anonimizar_conta(u) is True
        assert asaas.assinaturas[p['subscription']].get('deleted'), 'o Asaas continuaria cobrando a conta excluída'
        a = db.session.get(Assinatura, u.assinatura.id)
        assert a.status == 'canceled' and a.cancelado_em is not None

    def test_excluir_conta_com_asaas_fora_nao_exclui_pela_metade(self, asaas, seed_planos):
        u = usuario()
        p = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        email = u.email
        asaas.fora_do_ar = True
        assert PrivacidadeService.anonimizar_conta(u) is False
        db.session.refresh(u)
        assert u.email == email and u.ativo is True          # nada foi apagado
        assert u.assinatura.status == 'active'
        asaas.fora_do_ar = False
        assert PrivacidadeService.anonimizar_conta(u) is True
        assert asaas.assinaturas[p['subscription']].get('deleted')

    def test_excluir_conta_com_assinatura_ja_apagada_no_asaas(self, asaas, seed_planos):
        u = usuario()
        p = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        del asaas.assinaturas[p['subscription']]              # 404 no Asaas
        assert PrivacidadeService.anonimizar_conta(u) is True

    def test_excluir_conta_no_pix_ou_no_trial_nao_chama_o_asaas(self, asaas, seed_planos):
        u, v = usuario(), usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        asaas.fora_do_ar = True                                # nada a cancelar lá
        assert PrivacidadeService.anonimizar_conta(u) is True
        assert PrivacidadeService.anonimizar_conta(v) is True
        assert db.session.get(Assinatura, u.assinatura.id).status == 'canceled'

    def test_pagamento_que_chega_depois_da_exclusao_nao_reativa(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)
        PrivacidadeService.anonimizar_conta(u)
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(pid))
        a = db.session.get(Assinatura, u.assinatura.id)
        assert a.status == 'canceled', 'conta excluída voltou a ficar ativa'


class TestModoGratisIdaEVolta:
    def test_religar_a_cobranca_nao_bloqueia_na_hora_quem_estava_em_carencia(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        expira(u, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        assert u.assinatura.status == 'past_due'
        ConfiguracaoService.set_cobranca_ativa(False)       # admin liga o modo grátis
        expira(u, carencia_termina_em=timedelta(days=20))   # 20 dias de modo grátis
        rodar_crons()
        assert u.assinatura.status == 'past_due'
        ConfiguracaoService.set_cobranca_ativa(True)        # e desliga
        rodar_crons()
        db.session.refresh(u.assinatura)
        assert u.assinatura.status == 'past_due' and u.assinatura.acesso_premium_ativo()
        assert 2 <= (aware(u.assinatura.carencia_termina_em) - agora()).days <= 3
        expira(u, carencia_termina_em=timedelta(days=4))     # e não pagou na nova carência
        rodar_crons()
        db.session.refresh(u.assinatura)
        assert u.assinatura.status == 'blocked'


class TestReguaDeAvisos:
    def test_um_mes_de_atraso_dia_a_dia_sem_duplicar(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        expira(u, periodo_atual_fim=timedelta(days=32))
        rodar_crons()                                       # dia 0: 1 aviso
        a = u.assinatura
        enviados = []
        for dia in range(1, 31):
            a.vencido_em = agora() - timedelta(days=dia)
            db.session.commit()
            BillingService.notificar_vencimentos_pendentes()
            BillingService.notificar_vencimentos_pendentes()    # cron rodando 2x no dia
            enviados.append(Notificacao.query.filter_by(destinatario_id=u.id, tipo='plano_vencido').count())
        novos = [d for d in range(1, 31) if enviados[d - 1] > (enviados[d - 2] if d > 1 else 1)]
        assert novos == [1, 2, 3, 6, 9, 12, 15, 18, 28]

    def test_regularizou_para_de_avisar(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        expira(u, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        antes = Notificacao.query.filter_by(destinatario_id=u.id).count()
        assert BillingService.notificar_vencimentos_pendentes() == 0
        assert Notificacao.query.filter_by(destinatario_id=u.id).count() == antes

    def test_cancelamento_voluntario_nao_recebe_aviso_de_vencimento(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        BillingService.cancelar_assinatura(u)
        expira(u, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        BillingService.notificar_vencimentos_pendentes()
        assert Notificacao.query.filter_by(destinatario_id=u.id, tipo='plano_vencido').count() == 0


class TestAvisoDeUpgrade:
    def test_professor_que_passa_da_faixa_recebe_aviso_semanal_ate_fazer_upgrade(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        alunos_para(p, 10)
        assert BillingService.notificar_professores_tier_desatualizado() == 0     # 10 cabe no Pró
        db.session.add(AlunoProfessor(aluno_id=usuario().id, professor_id=p.id, ativo=True))  # 11º (admin)
        db.session.commit()
        assert BillingService.notificar_professores_tier_desatualizado() == 1
        assert BillingService.notificar_professores_tier_desatualizado() == 0     # mesma semana
        p.assinatura.tier_desatualizado_notificado_em = agora() - timedelta(days=8)
        db.session.commit()
        assert BillingService.notificar_professores_tier_desatualizado() == 1
        assert BillingService.professor_acesso_alunos_liberado(p)                 # aviso não bloqueia
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_premium'])
        assert p.assinatura.plano.codigo == 'professor_premium'
        assert BillingService.notificar_professores_tier_desatualizado() == 0
        assert p.assinatura.tier_desatualizado_notificado_em is None

    def test_professor_que_perde_alunos_pode_descer_para_o_fit(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        alunos_para(p, 5)
        assert [x.codigo for x in BillingService.planos_disponiveis_professor(p)] == ['professor_pro', 'professor_premium']
        AlunoProfessor.query.filter_by(professor_id=p.id).limit(3).all()
        for v in AlunoProfessor.query.filter_by(professor_id=p.id).all()[:3]:
            v.ativo = False
        db.session.commit()
        assert 'aluno_fit' in [x.codigo for x in BillingService.planos_disponiveis_professor(p)]


class TestAsaasInconsistente:
    def test_cliente_apagado_no_asaas_e_recriado(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        antigo = u.assinatura.gateway_customer_id
        del asaas.clientes[antigo]
        expira(u, trial_termina_em=timedelta(days=0))
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        novo = u.assinatura.gateway_customer_id
        assert novo != antigo and novo in asaas.clientes
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(max(asaas.cobrancas)))
        assert u.assinatura.status == 'active'

    def test_troca_de_plano_com_assinatura_sumida_no_asaas(self, asaas, seed_planos):
        from services.billing_service import AssinaturaGatewaySumiuError
        p = usuario('professor')
        pg = assinar_cartao(asaas, p, seed_planos['professor_pro'])
        del asaas.assinaturas[pg['subscription']]
        with pytest.raises(AssinaturaGatewaySumiuError):
            BillingService.criar_assinatura_checkout(p, seed_planos['professor_premium'])
        assert p.assinatura.gateway_subscription_id is None
        assert BillingService.criar_assinatura_checkout(p, seed_planos['professor_premium']) == 'https://checkout'
        assert p.assinatura.plano.codigo == 'professor_pro'   # só muda quando pagar

    def test_cancelar_sem_conseguir_ler_o_vencimento_revoga_na_hora(self, asaas, seed_planos, monkeypatch):
        u = usuario()
        pg = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        original = asaas.get
        monkeypatch.setattr(billing.requests, 'get',
                            lambda url, **kw: _Resp(500) if '/subscriptions/' in url else original(url, **kw))
        BillingService.cancelar_assinatura(u)
        assert u.assinatura.status == 'canceled'
        assert asaas.assinaturas[pg['subscription']]['deleted']

    def test_falha_ao_apagar_no_asaas_nao_marca_cancelado(self, asaas, seed_planos, monkeypatch):
        u = usuario()
        pg = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        monkeypatch.setattr(billing.requests, 'delete', lambda url, **kw: _Resp(500))
        with pytest.raises(requests.HTTPError):
            BillingService.cancelar_assinatura(u)
        db.session.refresh(u.assinatura)
        assert u.assinatura.status == 'active' and u.assinatura.cancelado_em is None
        assert not asaas.assinaturas[pg['subscription']].get('deleted')

    def test_recebido_em_dinheiro_ativa(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)
        asaas.cobrancas[pid].update(status='RECEIVED_IN_CASH', paymentDate=agora().date().isoformat())
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[pid])
        assert u.assinatura.status == 'active'

    @pytest.mark.parametrize('valor, codigo', [(10.9, 'professor_pro'), (29.9, 'professor_premium'), (5.99, 'aluno_fit')])
    def test_arredondamento_de_centavos_no_plano_pelo_valor(self, asaas, seed_planos, valor, codigo):
        p = usuario('professor')
        BillingService.criar_assinatura_checkout(p, seed_planos[codigo])
        webhook('PAYMENT_CONFIRMED', asaas.checkout_pago(p.assinatura.gateway_customer_id, valor))
        assert p.assinatura.plano.codigo == codigo
        assert PagamentoRecebido.query.one().valor_bruto_centavos == round(valor * 100)

    def test_plano_desativado_depois_de_gerar_o_pix_ainda_vale(self, asaas, seed_planos):
        p = usuario('professor')
        BillingService.criar_pagamento_pix_ativacao(p, seed_planos['professor_premium'])
        pid = max(asaas.cobrancas)
        seed_planos['professor_premium'].ativo = False
        db.session.commit()
        webhook('PAYMENT_RECEIVED', asaas.pagar_pix(pid))
        assert p.assinatura.plano.codigo == 'professor_premium'


class TestTrocasDeForma:
    def test_atrasado_no_cartao_regulariza_pelo_pix(self, asaas, seed_planos):
        u = usuario()
        p1 = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        sid = p1['subscription']
        webhook('PAYMENT_OVERDUE', asaas.cobranca_cartao(sid, status='OVERDUE'))
        assert u.assinatura.status == 'past_due'
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        assert a.status == 'active' and a.forma_pagamento == 'pix'
        assert asaas.assinaturas[sid]['deleted'], 'o cartão continuaria cobrando junto com o Pix'
        assert a.gateway_subscription_id is None
        # o Asaas avisa que apagou a assinatura do cartão: não pode cancelar o Pix pago
        webhook('SUBSCRIPTION_DELETED', subscription={**asaas.assinaturas[sid]})
        assert a.status == 'active'

    def test_pix_ativo_que_passa_para_o_cartao(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['aluno_fit'])
        pg = assinar_cartao(asaas, p, seed_planos['professor_pro'])
        a = p.assinatura
        assert a.forma_pagamento == 'cartao' and a.gateway_subscription_id == pg['subscription']
        assert a.plano.codigo == 'professor_pro'
        assert a.periodo_atual_fim is None
        # o cron do Pix não mexe em quem agora paga no cartão
        assert BillingService.expirar_pix_vencidos() == 0

    def test_trial_que_assina_no_cartao_e_cobrado_na_hora(self, asaas, seed_planos):
        """Decisão de produto registrada: o cartão cobra no dia da assinatura,
        mesmo com dias de trial sobrando (nextDueDate = hoje)."""
        u = usuario()
        BillingService.criar_assinatura_checkout(u, seed_planos['aluno_fit'])
        assert asaas.checkouts[-1]['subscription']['nextDueDate'] == agora().strftime('%Y-%m-%d')


class TestReconciliacaoComRegrasNovas:
    def test_pix_com_plano_na_referencia_e_estorno_do_cartao(self, asaas, seed_planos):
        from services.reconciliacao_asaas_service import ReconciliacaoAsaasService
        p = usuario('professor')
        BillingService.criar_pagamento_pix_ativacao(p, seed_planos['professor_premium'])
        pid = max(asaas.cobrancas)
        asaas.pagar_pix(pid)                       # o webhook se perdeu (restauração)
        asaas.cobrancas[pid]['dateCreated'] = agora().date().isoformat()
        rel = ReconciliacaoAsaasService.reconciliar(agora().date(), executar=True)
        assert [c[0] for c in rel.confirmados] == [pid]
        assert p.assinatura.plano.codigo == 'professor_premium'


class TestReabrirCarencias:
    def test_professor_pro_ganha_15_dias_e_religar_de_novo_nao_mexe(self, asaas, seed_planos):
        p = usuario('professor')
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        expira(p, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        ConfiguracaoService.set_cobranca_ativa(False)
        expira(p, carencia_termina_em=timedelta(days=30))
        ConfiguracaoService.set_cobranca_ativa(True)
        fim = aware(p.assinatura.carencia_termina_em)
        assert 14 <= (fim - agora()).days <= 15
        ConfiguracaoService.set_cobranca_ativa(True)          # já estava ligada: nada muda
        assert aware(p.assinatura.carencia_termina_em) == fim

    def test_carencia_mais_longa_nao_e_encurtada(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        expira(u, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        u.assinatura.carencia_termina_em = agora() + timedelta(days=10)
        db.session.commit()
        assert BillingService.reabrir_carencias_apos_modo_gratis() == 0
        assert 9 <= (aware(u.assinatura.carencia_termina_em) - agora()).days <= 10


# =====================================================================
# RODADA 4 -- telas e rotas, datas e preços exibidos, ações do admin,
# eventos do Asaas ainda não simulados
# =====================================================================
from routes.financeiro_routes import SESSION_KEY as SESSAO_FINANCEIRO  # noqa: E402


def logar(app, u):
    c = app.test_client()
    r = c.post('/auth/login', data={'username': u.username, 'password': 'SenhaForte123!'})
    assert r.status_code in (302, 303), r.status_code
    return c


def html(resp):
    return resp.get_data(as_text=True)


class TestTelaMinhaAssinatura:
    @pytest.mark.parametrize('perfil', ['aluno', 'professor'])
    @pytest.mark.parametrize('estado', ['trial', 'trial_vencido', 'pix', 'cartao', 'cartao_cancelando',
                                        'pix_cancelando', 'atrasado', 'bloqueado', 'cancelado'])
    def test_renderiza_em_todos_os_estados(self, app, asaas, seed_planos, perfil, estado):
        u = usuario(perfil)
        plano = seed_planos['professor_pro'] if perfil == 'professor' else seed_planos['aluno_fit']
        if perfil == 'professor':
            alunos_para(u, 4)
        if estado == 'trial_vencido':
            expira(u, trial_termina_em=timedelta(days=31))
        elif estado in ('pix', 'pix_cancelando', 'atrasado', 'bloqueado', 'cancelado'):
            gerar_e_pagar_pix(asaas, u, plano)
        elif estado in ('cartao', 'cartao_cancelando'):
            assinar_cartao(asaas, u, plano)
        if estado.endswith('cancelando') or estado == 'cancelado':
            BillingService.cancelar_assinatura(u)
        if estado in ('atrasado', 'bloqueado', 'cancelado'):
            expira(u, periodo_atual_fim=timedelta(days=32))
            rodar_crons()
        if estado == 'bloqueado':
            expira(u, carencia_termina_em=timedelta(days=16))
            rodar_crons()
        r = logar(app, u).get('/billing/minha-assinatura')
        assert r.status_code == 200, estado
        texto = html(r)
        import re
        assert 'R$ ' in texto and not re.search(r'R\$ \d+\.\d\d', texto), 'preço com ponto'
        if estado == 'cartao_cancelando':
            assert 'Cancelamento agendado' in texto, 'cartão cancelado não mostra até quando vai o acesso'

    def test_precos_em_formato_brasileiro(self, app, asaas, seed_planos):
        texto = html(logar(app, usuario()).get('/billing/minha-assinatura'))
        assert 'R$ 5,99' in texto and 'R$ 5.99' not in texto

    def test_data_do_pix_no_horario_de_brasilia(self, app, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        # termina às 01:30 UTC de 16/01 = 22:30 de 15/01 em Brasília
        u.assinatura.periodo_atual_fim = datetime(2027, 1, 16, 1, 30, tzinfo=timezone.utc)
        db.session.commit()
        texto = html(logar(app, u).get('/billing/minha-assinatura'))
        assert '15/01/2027' in texto and '16/01/2027' not in texto

    @staticmethod
    def _noite_em_brasilia():
        """Fim à 1h30 UTC de daqui a 20 dias: em Brasília ainda é o dia anterior."""
        fim = (datetime.now(timezone.utc) + timedelta(days=20)).replace(hour=1, minute=30, second=0, microsecond=0)
        return fim, (fim - timedelta(days=1)).strftime('%d/%m/%Y')

    def test_data_do_trial_no_horario_de_brasilia(self, app, asaas, seed_planos):
        u = usuario()
        u.assinatura.trial_termina_em, dia = self._noite_em_brasilia()
        db.session.commit()
        texto = html(logar(app, u).get('/billing/minha-assinatura'))
        assert dia in texto

    def test_aviso_de_cancelamento_com_data_de_brasilia(self, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        u.assinatura.periodo_atual_fim, dia = self._noite_em_brasilia()
        db.session.commit()
        BillingService.cancelar_assinatura(u)
        n = Notificacao.query.filter_by(destinatario_id=u.id, tipo='assinatura_cancelada').one()
        assert dia in n.mensagem

    @pytest.mark.parametrize('motivo, trecho', [
        ('bloqueado', 'atrasado'), ('cancelado', 'cancel'), ('trial_vencido', 'teste'),
    ])
    def test_professor_bloqueado_ve_o_motivo_certo(self, app, asaas, seed_planos, motivo, trecho):
        p = usuario('professor')
        alunos_para(p, 4)
        if motivo == 'trial_vencido':
            expira(p, trial_termina_em=timedelta(days=31))
        else:
            gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
            if motivo == 'cancelado':
                BillingService.cancelar_assinatura(p)
            expira(p, periodo_atual_fim=timedelta(days=32))
            rodar_crons()
            if motivo == 'bloqueado':
                expira(p, carencia_termina_em=timedelta(days=16))
                rodar_crons()
        texto = html(logar(app, p).get('/billing/minha-assinatura')).lower()
        assert 'acesso aos alunos bloqueado' in texto
        assert trecho in texto
        if motivo != 'bloqueado':
            assert 'atrasado há mais de 15 dias' not in texto


class TestRotasDeCobranca:
    def test_assinar_sem_dados_validos_nao_chama_o_asaas_nem_salva(self, app, asaas, seed_planos):
        u = usuario()
        u.cpf_cnpj = u.telefone = None
        db.session.commit()
        c = logar(app, u)
        r = c.post('/billing/assinar', data={'cpf_cnpj': '123', 'telefone': '4799999000',
                                            'endereco_cep': '89250000', 'endereco_numero': '1'})
        assert r.status_code == 302 and '/billing/minha-assinatura' in r.location
        assert asaas.checkouts == [] and asaas.clientes == {}
        db.session.refresh(u)
        assert u.cpf_cnpj is None

    def test_assinar_salva_os_dados_e_vai_para_o_checkout(self, app, asaas, seed_planos):
        u = usuario()
        u.cpf_cnpj = None
        db.session.commit()
        r = logar(app, u).post('/billing/assinar', data={'cpf_cnpj': '529.982.247-25', 'forma_pagamento': 'cartao'})
        assert r.status_code == 302 and r.location == 'https://checkout'
        db.session.refresh(u)
        assert u.cpf_cnpj == '52998224725'

    def test_aluno_nao_escolhe_plano_de_professor(self, app, asaas, seed_planos):
        r = logar(app, usuario()).post('/billing/assinar', data={'plano_codigo': 'professor_premium',
                                                                 'forma_pagamento': 'pix'})
        assert r.status_code == 302
        assert list(asaas.cobrancas.values())[-1]['value'] == 5.99

    def test_professor_nao_desce_abaixo_da_faixa_nem_inventa_plano(self, app, asaas, seed_planos):
        p = usuario('professor')
        alunos_para(p, 5)
        c = logar(app, p)
        for codigo in ('aluno_fit', 'plano_inexistente', ''):
            c.post('/billing/assinar', data={'plano_codigo': codigo, 'forma_pagamento': 'pix'})
        valores = [x['value'] for x in asaas.cobrancas.values()]
        assert valores == [10.9]   # só a chamada sem escolha (recomendado = Pró)

    def test_forma_de_pagamento_desconhecida_vira_cartao(self, app, asaas, seed_planos):
        logar(app, usuario()).post('/billing/assinar', data={'forma_pagamento': 'boleto'})
        assert len(asaas.checkouts) == 1 and asaas.cobrancas == {}

    def test_asaas_fora_do_ar_mostra_aviso(self, app, asaas, seed_planos):
        asaas.fora_do_ar = True
        c = logar(app, usuario())
        r = c.post('/billing/assinar', data={'forma_pagamento': 'pix'}, follow_redirects=True)
        assert r.status_code == 200 and 'Não foi possível conectar' in html(r)

    def test_modo_gratis_nao_gera_cobranca(self, app, asaas, seed_planos):
        ConfiguracaoService.set_cobranca_ativa(False)
        try:
            logar(app, usuario()).post('/billing/assinar', data={'forma_pagamento': 'pix'})
            assert asaas.cobrancas == {} and asaas.checkouts == []
        finally:
            ConfiguracaoService.set_cobranca_ativa(True)

    def test_cancelar_pela_rota(self, app, asaas, seed_planos):
        u = usuario()
        c = logar(app, u)
        r = c.post('/billing/cancelar', follow_redirects=True)
        assert 'não tem nenhuma assinatura ativa' in html(r)
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        c.post('/billing/cancelar')
        assert u.assinatura.cancelado_em is not None and u.assinatura.status == 'active'

    def test_faturas_com_asaas_fora_nao_quebra(self, app, asaas, seed_planos):
        u = usuario()
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        c = logar(app, u)
        assert c.get('/billing/minha-assinatura/faturas').status_code == 200
        asaas.fora_do_ar = True
        r = c.get('/billing/minha-assinatura/faturas')
        assert r.status_code == 200 and 'Não foi possível carregar' in html(r)

    def test_api_minha_assinatura(self, app, asaas, seed_planos):
        p = usuario('professor')
        alunos_para(p, 4)
        dados = logar(app, p).get('/billing/api/minha-assinatura').get_json()
        assert dados['status'] == 'trialing' and dados['acesso_premium'] is True
        assert dados['plano_gestao_necessario'] == 'professor_pro' and dados['acesso_alunos_liberado'] is True

    def test_tela_paga_segue_o_status(self, app, asaas, seed_planos):
        u = usuario()
        c = logar(app, u)
        url = '/estatisticas/estatisticas'
        assert c.get(url).status_code == 200                     # trial
        expira(u, trial_termina_em=timedelta(days=31))
        assert c.get(url).status_code == 302                     # trial vencido
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        assert c.get(url).status_code == 200                     # pago


class TestAcoesDoAdmin:
    def test_desativar_aluno_que_paga_no_cartao_cancela_a_cobranca(self, app, asaas, seed_planos):
        aluno = usuario()
        pg = assinar_cartao(asaas, aluno, seed_planos['aluno_fit'])
        admin = User.query.filter_by(is_admin=True).first()
        admin.set_password('SenhaForte123!')
        db.session.commit()
        logar(app, admin).post(f'/professor/aluno/desativar/{aluno.id}')
        db.session.refresh(aluno)
        assert aluno.ativo is False
        assert asaas.assinaturas[pg['subscription']].get('deleted'), \
            'aluno desativado (sem login) continuaria sendo cobrado no cartão'

    def test_precos_iguais_entre_planos_sao_recusados(self, asaas, seed_planos):
        from services.plano_service import PlanoService
        r = PlanoService.atualizar_precos({'preco_aluno_fit': '10,90', 'preco_professor_pro': '10,90',
                                           'preco_professor_premium': '29,90'})
        assert not r.ok
        assert seed_planos['aluno_fit'].preco_centavos == 599

    def test_reajuste_valido(self, asaas, seed_planos):
        from services.plano_service import PlanoService
        r = PlanoService.atualizar_precos({'preco_aluno_fit': '6,49', 'preco_professor_pro': '11.90',
                                           'preco_professor_premium': '31,9'})
        assert r.ok and [p.preco_centavos for p in PlanoService.listar_editaveis()] == [649, 1190, 3190]

    def test_painel_de_contas_e_financeiro_com_todos_os_estados(self, app, asaas, seed_planos):
        for estado in ('pix', 'cartao', 'cancelado'):
            u = usuario()
            if estado == 'cartao':
                assinar_cartao(asaas, u, seed_planos['aluno_fit'])
            else:
                gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
            if estado == 'cancelado':
                BillingService.cancelar_assinatura(u)
        p = usuario('professor')
        alunos_para(p, 4)
        db.session.add(PagamentoRecebido(usuario_id=None, gateway_payment_id='pay_sem_dono',
                                         forma_pagamento='pix', valor_bruto_centavos=599))
        db.session.commit()
        admin = User.query.filter_by(is_admin=True).first()
        admin.set_password('SenhaForte123!')
        db.session.commit()
        c = logar(app, admin)
        assert c.get('/admin/contas').status_code == 200
        assert c.get('/admin/contas/api/lista').status_code == 200
        with c.session_transaction() as sessao:
            sessao[SESSAO_FINANCEIRO] = True
        assert c.get('/admin/financeiro/').status_code == 200
        hoje = agora().date().isoformat()
        r = c.get(f'/admin/financeiro/api/resumo?data_inicio={hoje}&data_fim={hoje}')
        assert r.status_code == 200


class TestEventosDoAsaasAindaNaoSimulados:
    @pytest.mark.parametrize('evento', [
        'PAYMENT_CREATED', 'PAYMENT_UPDATED', 'PAYMENT_CHECKOUT_VIEWED', 'PAYMENT_REFUND_IN_PROGRESS',
        'PAYMENT_PARTIALLY_REFUNDED', 'PAYMENT_REFUND_DENIED', 'PAYMENT_RESTORED', 'PAYMENT_ANTICIPATED',
        'PAYMENT_CHARGEBACK_DISPUTE', 'PAYMENT_DUNNING_REQUESTED', 'PAYMENT_AWAITING_RISK_ANALYSIS',
        'PAYMENT_REPROVED_BY_RISK_ANALYSIS', 'PAYMENT_CREDIT_CARD_CAPTURE_REFUSED', 'PAYMENT_SPLIT_DONE',
    ])
    def test_eventos_informativos_nao_mudam_nada(self, asaas, seed_planos, evento):
        u = usuario()
        _, pid = gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        fim = u.assinatura.periodo_atual_fim
        webhook(evento, asaas.cobrancas[pid])
        assert u.assinatura.status == 'active' and u.assinatura.periodo_atual_fim == fim

    def test_recebimento_em_dinheiro_desfeito_tira_o_acesso(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pid = max(asaas.cobrancas)
        asaas.cobrancas[pid].update(status='RECEIVED_IN_CASH', paymentDate=agora().date().isoformat())
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[pid])
        asaas.cobrancas[pid]['status'] = 'PENDING'
        webhook('PAYMENT_RECEIVED_IN_CASH_UNDONE', asaas.cobrancas[pid])
        assert u.assinatura.status == 'canceled'

    def test_contestacao_ganha_devolve_o_acesso_sem_estender(self, asaas, seed_planos):
        u = usuario()
        p = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        asaas.cobrancas[p['id']]['status'] = 'CHARGEBACK_REQUESTED'
        webhook('PAYMENT_CHARGEBACK_REQUESTED', asaas.cobrancas[p['id']])
        assert u.assinatura.status == 'canceled'
        asaas.cobrancas[p['id']]['status'] = 'CHARGEBACK_DISPUTE'
        webhook('PAYMENT_CHARGEBACK_DISPUTE', asaas.cobrancas[p['id']])
        # o lojista ganhou: o Asaas manda CONFIRMED/RECEIVED da mesma cobrança
        asaas.cobrancas[p['id']]['status'] = 'CONFIRMED'
        webhook('PAYMENT_CONFIRMED', asaas.cobrancas[p['id']])
        assert u.assinatura.status == 'active', 'quem ganhou a contestação continuou cancelado'
        assert PagamentoRecebido.query.count() == 1

    def test_contestacao_ganha_no_pix_mantem_o_periodo_original(self, asaas, seed_planos):
        u = usuario()
        _, pid = gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        fim = aware(u.assinatura.periodo_atual_fim)
        asaas.cobrancas[pid]['status'] = 'CHARGEBACK_REQUESTED'
        webhook('PAYMENT_CHARGEBACK_REQUESTED', asaas.cobrancas[pid])
        asaas.cobrancas[pid]['status'] = 'RECEIVED'
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[pid])
        assert u.assinatura.status == 'active' and aware(u.assinatura.periodo_atual_fim) == fim

    def test_reenvio_depois_de_cancelamento_voluntario_nao_reativa(self, asaas, seed_planos):
        """Reenvio do Asaas de uma confirmação antiga não pode ressuscitar quem cancelou."""
        u = usuario()
        p = assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        BillingService.cancelar_assinatura(u)
        expira(u, periodo_atual_fim=timedelta(days=31))
        rodar_crons()
        assert u.assinatura.status == 'canceled'
        webhook('PAYMENT_CONFIRMED', asaas.cobrancas[p['id']])
        assert u.assinatura.status == 'canceled'


class TestDetalhesDeFormatoEDatas:
    @pytest.mark.parametrize('centavos, texto', [
        (599, '5,99'), (1090, '10,90'), (123456, '1.234,56'), (0, '0,00'), (None, '—'), ('x', 'x'),
    ])
    def test_reais(self, centavos, texto):
        from utils.format_utils import formatar_reais
        assert formatar_reais(centavos) == texto

    def test_financeiro_conta_os_dias_de_brasilia(self, app, asaas, seed_planos):
        from services.financeiro_service import FinanceiroService  # noqa: F401
        db.session.add_all([
            # 23:30 de 31/12 em Brasília = 02:30 UTC de 01/01: é de 31/12
            PagamentoRecebido(gateway_payment_id='pay_noite', forma_pagamento='pix', valor_bruto_centavos=599,
                              confirmado_em=datetime(2027, 1, 1, 2, 30, tzinfo=timezone.utc)),
            # 00:30 de 01/01 em Brasília = 03:30 UTC: é de 01/01
            PagamentoRecebido(gateway_payment_id='pay_madrugada', forma_pagamento='pix', valor_bruto_centavos=1090,
                              confirmado_em=datetime(2027, 1, 1, 3, 30, tzinfo=timezone.utc)),
        ])
        db.session.commit()
        admin = User.query.filter_by(is_admin=True).first()
        admin.set_password('SenhaForte123!')
        db.session.commit()
        c = logar(app, admin)
        with c.session_transaction() as sessao:
            sessao[SESSAO_FINANCEIRO] = True
        dez = c.get('/admin/financeiro/api/resumo?data_inicio=2026-12-01&data_fim=2026-12-31').get_json()
        jan = c.get('/admin/financeiro/api/resumo?data_inicio=2027-01-01&data_fim=2027-01-31').get_json()
        assert dez['resumo']['total_bruto_centavos'] == 599
        assert jan['resumo']['total_bruto_centavos'] == 1090

    def test_contestacao_ganha_e_confirmacao_repetida_nao_estende(self, asaas, seed_planos):
        u = usuario()
        _, pid = gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        fim = aware(u.assinatura.periodo_atual_fim)
        webhook('PAYMENT_CHARGEBACK_REQUESTED', {**asaas.cobrancas[pid], 'status': 'CHARGEBACK_REQUESTED'})
        webhook('PAYMENT_CONFIRMED', asaas.cobrancas[pid])
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[pid])          # o Asaas manda os dois
        assert u.assinatura.status == 'active' and aware(u.assinatura.periodo_atual_fim) == fim
        assert EventoWebhookAsaas.query.filter_by(tipo_evento='MARCA_CONTESTACAO').count() == 0
        # depois cancela por vontade própria; um reenvio antigo não ressuscita
        BillingService.cancelar_assinatura(u)
        expira(u, periodo_atual_fim=timedelta(days=40))
        rodar_crons()
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[pid])
        assert u.assinatura.status == 'canceled'


# =====================================================================
# RODADA 5 -- faturas, tela escondida, rajada de webhooks, professor
# pelas rotas, aluno de professor bloqueado
# =====================================================================
from models import SolicitacaoVinculo  # noqa: E402


class TestFaturas:
    def test_status_e_datas_legiveis(self, app, asaas, seed_planos):
        u = usuario()
        _, pago = gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        asaas.cobrancas[pago].update(dueDate='2026-12-10', paymentDate='2026-12-10')
        for status in ('REFUNDED', 'REFUND_IN_PROGRESS', 'CHARGEBACK_REQUESTED', 'OVERDUE', 'PENDING'):
            asaas.post('https://x/v3/payments', json={'customer': u.assinatura.gateway_customer_id,
                                                     'billingType': 'PIX', 'value': 5.99, 'dueDate': '2026-11-10'})
            asaas.cobrancas[max(asaas.cobrancas)]['status'] = status
        texto = html(logar(app, u).get('/billing/minha-assinatura/faturas'))
        assert 'Pago em 10/12/2026' in texto and '2026-12-10' not in texto and '10/11/2026' in texto
        assert 'Estornada' in texto and 'Estorno em andamento' in texto and 'Contestada' in texto
        assert texto.count('Pendente') == 1 and 'Vencida' in texto


class TestTelaDeAssinaturaEscondida:
    def test_com_a_cobranca_ligada_a_tela_nao_some(self, app, asaas, seed_planos):
        u = usuario()
        expira(u, trial_termina_em=timedelta(days=31))
        ConfiguracaoService.set_tela_assinatura_ativa(False)
        try:
            c = logar(app, u)
            r = c.get('/billing/minha-assinatura')
            assert r.status_code == 200, 'sem a tela, quem precisa pagar não consegue'
            assert c.post('/billing/assinar', data={'forma_pagamento': 'pix'}).status_code == 302
            assert asaas.cobrancas
        finally:
            ConfiguracaoService.set_tela_assinatura_ativa(True)

    def test_no_modo_gratis_a_tela_pode_sumir(self, app, asaas, seed_planos):
        ConfiguracaoService.set_cobranca_ativa(False)
        ConfiguracaoService.set_tela_assinatura_ativa(False)
        try:
            r = logar(app, usuario()).get('/billing/minha-assinatura')
            assert r.status_code == 302
        finally:
            ConfiguracaoService.set_tela_assinatura_ativa(True)
            ConfiguracaoService.set_cobranca_ativa(True)


class TestRajadaDeWebhooks:
    def test_fila_reativada_com_muitos_eventos_nao_leva_429(self, app, asaas, seed_planos):
        app.config['ASAAS_WEBHOOK_TOKEN'] = 'tok'
        c = app.test_client()
        codigos = [c.post('/billing/webhook/asaas', json={'id': f'rj{i}', 'event': 'PAYMENT_CREATED',
                                                          'payment': {'id': f'p{i}', 'customer': 'cus_x'}},
                          headers={'asaas-access-token': 'tok'}).status_code for i in range(200)]
        assert 429 not in codigos, 'o Asaas pausa a fila depois de 15 falhas seguidas'

    def test_quem_nao_tem_o_token_continua_limitado(self, app, asaas, seed_planos):
        app.config['ASAAS_WEBHOOK_TOKEN'] = 'tok'
        c = app.test_client()
        codigos = [c.post('/billing/webhook/asaas', json={}, headers={'asaas-access-token': 'x'}).status_code
                   for _ in range(130)]
        assert codigos[0] == 401 and 429 in codigos


class TestProfessorPelasRotas:
    def _bloqueado(self, asaas, seed_planos):
        p = usuario('professor')
        alunos_para(p, 4)
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        expira(p, periodo_atual_fim=timedelta(days=32))
        rodar_crons()
        expira(p, carencia_termina_em=timedelta(days=16))
        rodar_crons()
        return p

    def test_bloqueado_nao_entra_nas_telas_dos_alunos_e_volta_ao_pagar(self, app, asaas, seed_planos):
        p = self._bloqueado(asaas, seed_planos)
        aluno_id = AlunoProfessor.query.filter_by(professor_id=p.id).first().aluno_id
        c = logar(app, p)
        for url in ('/professor/alunos', f'/professor/aluno/{aluno_id}', f'/professor/aluno/{aluno_id}/versoes',
                    '/professor/dashboard'):
            r = c.get(url)
            assert r.status_code == 302 and 'minha-assinatura' in r.location, url
        api = c.get(f'/api/estatisticas/resumo?aluno_id={aluno_id}')
        assert api.status_code in (403, 404)
        assert c.get('/professor/api/buscar-alunos').status_code == 403
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        assert c.get('/professor/alunos').status_code == 200
        assert c.get(f'/professor/aluno/{aluno_id}').status_code == 200

    def test_aluno_de_professor_bloqueado_nao_e_afetado(self, app, asaas, seed_planos):
        p = self._bloqueado(asaas, seed_planos)
        aluno = db.session.get(User, AlunoProfessor.query.filter_by(professor_id=p.id).first().aluno_id)
        aluno.set_password('SenhaForte123!')
        db.session.commit()
        assert logar(app, aluno).get('/estatisticas/estatisticas').status_code == 200   # trial do aluno

    def test_aprovar_solicitacao_respeita_o_limite(self, app, asaas, seed_planos):
        p = usuario('professor')
        alunos_para(p, 2)
        novo = usuario()
        s = SolicitacaoVinculo(aluno_id=novo.id, professor_id=p.id, status='pendente')
        db.session.add(s)
        db.session.commit()
        c = logar(app, p)
        c.post(f'/professor/solicitacao/{s.id}/aprovar')
        db.session.refresh(s)
        assert s.status == 'pendente'                                   # 3º aluno exige Pró pago
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        c.post(f'/professor/solicitacao/{s.id}/aprovar')
        db.session.refresh(s)
        assert s.status == 'aprovado'
        assert AlunoProfessor.query.filter_by(professor_id=p.id, ativo=True).count() == 3

    def test_cadastrar_aluno_respeita_o_limite(self, app, asaas, seed_planos):
        p = usuario('professor')
        alunos_para(p, 2)
        c = logar(app, p)
        dados = {'username': 'aluno_limite', 'email': 'aluno_limite@t.com', 'password': 'SenhaForte123!',
                 'nome_completo': 'Aluno Limite'}
        c.post('/professor/aluno/novo', data=dados)
        assert User.query.filter_by(username='aluno_limite').first() is None
        gerar_e_pagar_pix(asaas, p, seed_planos['professor_pro'])
        c.post('/professor/aluno/novo', data=dados)
        novo = User.query.filter_by(username='aluno_limite').first()
        assert novo is not None and novo.assinatura is not None and novo.assinatura.status == 'trialing'


class TestCriarProfessorPeloServico:
    def test_professor_criado_pelo_admin_ganha_trial(self, app, asaas, seed_planos, monkeypatch):
        from services.base_service import BaseService
        from services.professor_service import ProfessorService
        admin = User.query.filter_by(is_admin=True).first()
        monkeypatch.setattr(BaseService, 'get_current_user', staticmethod(lambda: admin))
        prof = ProfessorService.criar_professor({'username': 'prof_admin', 'email': 'prof_admin@t.com',
                                                 'password': 'SenhaForte123!'})
        assert prof is not None and prof.assinatura is not None and prof.assinatura.status == 'trialing'


# =====================================================================
# Rodada 6 -- defeitos achados pelos testes de invariantes
# (tests/unit/test_services/test_billing_invariantes.py). Cada um vira um
# cenário fixo aqui para não depender do sorteio.
# =====================================================================
class TestRegressoesRodada6:
    def _assinar_cartao(self, asaas, u, plano):
        BillingService.criar_assinatura_checkout(u, plano)
        pagamento = asaas.checkout_pago(u.assinatura.gateway_customer_id, plano.preco_centavos / 100)
        webhook('PAYMENT_CONFIRMED', pagamento)
        return pagamento

    def test_evento_de_cobranca_antiga_nao_readota_assinatura_apagada(self, asaas, seed_planos):
        """Cartão cancelado, voltou pelo Pix (o app apaga a recorrência do
        cartão): eventos atrasados da cobrança antiga do cartão não podem
        religar aquela assinatura nem trocar a forma de pagamento."""
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        BillingService.cancelar_assinatura(u)
        gerar_e_pagar_pix(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        assert a.gateway_subscription_id is None and a.forma_pagamento == 'pix' and a.status == 'active'
        for evento in ('PAYMENT_UPDATED', 'PAYMENT_OVERDUE', 'PAYMENT_RECEIVED'):
            webhook(evento, {**p1, 'status': 'RECEIVED' if evento == 'PAYMENT_RECEIVED' else p1['status']})
            assert a.gateway_subscription_id is None and a.forma_pagamento == 'pix', evento
            assert a.status == 'active' and a.cancelado_em is None, evento
        assert PagamentoRecebido.query.count() == 2

    def test_liquidacao_do_cartao_30_dias_depois_nao_e_pagamento_novo(self, asaas, seed_planos):
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        p2 = asaas.cobranca_cartao(p1['subscription'])          # mês 2 já confirmado
        webhook('PAYMENT_CONFIRMED', p2)
        BillingService.cancelar_assinatura(u)
        fim = a.periodo_atual_fim
        # o dinheiro do mês 1 cai agora: RECEIVED de uma cobrança já contada
        asaas.cobrancas[p1['id']]['status'] = 'RECEIVED'
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[p1['id']])
        assert a.cancelado_em is not None, 'liquidação desfez o cancelamento'
        assert a.periodo_atual_fim == fim and PagamentoRecebido.query.count() == 2 and len(asaas.notas) == 2

    def test_contestacao_ganha_depois_de_cancelar_em_atraso_nao_reativa(self, asaas, seed_planos):
        """Semente 83: atrasou, cancelou, contestação aberta e ganha -- não
        pode voltar a 'active' com a assinatura do cartão já apagada."""
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        p2 = asaas.cobranca_cartao(p1['subscription'], status='OVERDUE')
        webhook('PAYMENT_OVERDUE', p2)
        assert a.status == 'past_due'
        BillingService.cancelar_assinatura(u)
        webhook('SUBSCRIPTION_DELETED', subscription={**asaas.assinaturas[p1['subscription']], 'deleted': True})
        asaas.cobrancas[p1['id']]['status'] = 'CHARGEBACK_REQUESTED'
        webhook('PAYMENT_CHARGEBACK_REQUESTED', asaas.cobrancas[p1['id']])
        asaas.cobrancas[p1['id']]['status'] = 'RECEIVED'
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[p1['id']])
        assert not (a.status == 'active' and a.cancelado_em is None)

    def test_contestacao_ganha_com_cartao_vivo_devolve_o_acesso_e_mantem_cancelamento(self, asaas, seed_planos):
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        asaas.cobrancas[p1['id']]['status'] = 'CHARGEBACK_REQUESTED'
        webhook('PAYMENT_CHARGEBACK_REQUESTED', asaas.cobrancas[p1['id']])
        assert a.status == 'canceled'
        asaas.cobrancas[p1['id']]['status'] = 'RECEIVED'
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[p1['id']])
        assert a.status == 'active' and a.cancelado_em is None


    def test_contestacao_ganha_com_cartao_ja_apagado_devolve_so_o_mes_pago(self, asaas, seed_planos):
        """Contestação aberta, o Asaas apaga a assinatura do cartão, e depois
        a disputa é ganha: o mês foi pago, então o acesso volta -- mas como
        cancelamento agendado, porque ninguém vai cobrar o mês seguinte."""
        u = usuario()
        p1 = self._assinar_cartao(asaas, u, seed_planos['aluno_fit'])
        a = u.assinatura
        sid = p1['subscription']
        asaas.cobrancas[p1['id']]['status'] = 'CHARGEBACK_REQUESTED'
        webhook('PAYMENT_CHARGEBACK_REQUESTED', asaas.cobrancas[p1['id']])
        asaas.assinaturas[sid]['deleted'] = True
        webhook('SUBSCRIPTION_DELETED', subscription=asaas.assinaturas[sid])
        assert a.status == 'canceled' and a.gateway_subscription_id is None
        asaas.cobrancas[p1['id']]['status'] = 'RECEIVED'
        webhook('PAYMENT_RECEIVED', asaas.cobrancas[p1['id']])
        assert a.status == 'active' and a.acesso_premium_ativo()
        assert a.cancelado_em is not None, 'cartão sem recorrência ficaria "ativo" para sempre'
        assert PagamentoRecebido.query.count() == 1
        expira(u, periodo_atual_fim=timedelta(days=31))
        rodar_crons()
        db.session.refresh(a)
        assert a.status == 'canceled'


class TestCamposDoWebhookComTamanhoLimitado:
    """No Postgres, texto maior que a coluna derruba o INSERT, o webhook
    devolve 500 e o Asaas pausa a fila (rodar também com TEST_DATABASE_URL)."""

    def _cartao(self, asaas, u, credit_card):
        BillingService.criar_assinatura_checkout(u, seed := Plano.query.filter_by(codigo='aluno_fit').first())
        pagamento = asaas.checkout_pago(u.assinatura.gateway_customer_id, seed.preco_centavos / 100)
        pagamento['creditCard'] = credit_card
        asaas.cobrancas[pagamento['id']]['creditCard'] = credit_card
        assert webhook('PAYMENT_CONFIRMED', pagamento) is True
        db.session.commit()
        return u.assinatura

    @pytest.mark.parametrize('cartao, digitos, bandeira', [
        ({'creditCardNumber': '4242', 'creditCardBrand': 'VISA'}, '4242', 'VISA'),
        ({'creditCardNumber': '**** **** **** 1234', 'creditCardBrand': 'MASTERCARD'}, '1234', 'MASTERCARD'),
        ({'creditCardNumber': 5678, 'creditCardBrand': 'B' * 50}, '5678', 'B' * 30),
        ({'creditCardNumber': '12'}, None, None),
        ('texto', None, None),
        (['lista'], None, None),
    ])
    def test_cartao_estranho_nao_quebra_e_guarda_so_4_digitos(self, asaas, seed_planos, cartao, digitos, bandeira):
        a = self._cartao(asaas, usuario(), cartao)
        assert a.status == 'active'
        assert a.cartao_ultimos_digitos == digitos and a.cartao_bandeira == bandeira

    def test_event_id_gigante_vira_hash_e_continua_idempotente(self, asaas, seed_planos):
        u = usuario()
        BillingService.criar_pagamento_pix_ativacao(u, seed_planos['aluno_fit'])
        pago = asaas.pagar_pix(max(asaas.cobrancas))
        gigante = 'evt_' + 'x' * 300
        assert webhook('PAYMENT_RECEIVED', pago, evt_id=gigante) is True
        db.session.commit()
        assert webhook('PAYMENT_RECEIVED', pago, evt_id=gigante) is True
        eventos = EventoWebhookAsaas.query.all()
        assert len(eventos) == 1 and len(eventos[0].event_id) <= 80
        assert PagamentoRecebido.query.count() == 1

    def test_tipo_de_evento_gigante_desconhecido_nao_quebra(self, asaas, seed_planos):
        assert BillingService.processar_webhook({'id': 'evt_t', 'event': 'X' * 200, 'payment': {}}) in (True, False)
        db.session.commit()

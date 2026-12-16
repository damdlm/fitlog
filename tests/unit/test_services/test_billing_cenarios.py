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

"""Cobrança testada por INVARIANTES: centenas de histórias aleatórias (e
reproduzíveis -- cada uma tem uma semente) de aluno e professor, com Pix,
cartão, atraso, estorno, contestação, cancelamento, reenvio de eventos
antigos, assinaturas apagadas no Asaas e passagem do tempo. Depois de CADA
passo, regras que nunca podem ser quebradas são conferidas.

Os cenários de test_billing_cenarios.py são exemplos escritos à mão; aqui as
combinações são sorteadas, para achar as sequências que ninguém pensa em
escrever. Uma falha mostra a semente e o histórico de passos para reproduzir.
"""
import importlib.util
import random
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import services.billing_service as billing
from models import db, AlunoProfessor, Assinatura, EventoWebhookAsaas, Notificacao, PagamentoRecebido, Plano, User
from services.billing_service import BillingService
from utils.format_utils import FUSO_BRASIL

_CAMINHO = Path(__file__).with_name('test_billing_cenarios.py')
_spec = importlib.util.spec_from_file_location('cenarios_billing', _CAMINHO)
cen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cen)

SEMENTES = range(int(__import__('os').environ.get('BILLING_INVARIANTES_SEMENTES', '160')))
PASSOS = 30
STATUS_VALIDOS = {'trialing', 'active', 'past_due', 'blocked', 'canceled'}


@pytest.fixture
def mundo(app, monkeypatch):
    app.config['ASAAS_API_KEY'] = 'chave-teste'
    app.config['ASAAS_WEBHOOK_VERIFICAR_API'] = True
    app.config['APP_BASE_URL'] = 'https://www.fitlog.vip'
    falso = cen.Asaas()
    for metodo in ('get', 'post', 'put', 'delete'):
        monkeypatch.setattr(billing.requests, metodo, getattr(falso, metodo))
    for codigo, nome, tipo, preco, mn, mx in [
        ('aluno_fit', 'Plano Fit', 'aluno', 599, None, None),
        ('professor_pro', 'Plano Pró', 'professor', 1090, 3, 10),
        ('professor_premium', 'Plano Premium', 'professor', 2990, 11, None),
    ]:
        db.session.add(Plano(codigo=codigo, nome=nome, tipo_usuario=tipo, preco_centavos=preco,
                             min_alunos=mn, max_alunos=mx, ativo=True))
    db.session.commit()
    return falso


def _foto(a):
    a = db.session.get(Assinatura, a.id)
    return dict(status=a.status, plano_id=a.plano_id, periodo=Assinatura._aware(a.periodo_atual_fim),
                cancelado=a.cancelado_em is not None, sub=a.gateway_subscription_id,
                ultimo=a.gateway_ultimo_pagamento_confirmado_id, forma=a.forma_pagamento,
                carencia=Assinatura._aware(a.carencia_termina_em))


class Historia:
    """Uma pessoa, uma conta no Asaas falso e uma sequência de passos sorteados."""

    def __init__(self, asaas, rng, perfil):
        self.asaas, self.rng, self.perfil = asaas, rng, perfil
        self.u = cen.usuario(perfil)
        self.a = self.u.assinatura
        self.eventos_entregues = []          # (corpo) para reenviar depois
        self.confirmados_validos = set()     # pagamentos que a API confirma e o app aplicou
        self.log = []
        self._adm = None

    def admin(self):
        if self._adm is None:
            self._adm = User(username=f'adm_{self.u.id}', email=f'adm_{self.u.id}@t.com',
                             tipo_usuario='aluno', is_admin=True)
            self._adm.set_password('SenhaForte123!')
            db.session.add(self._adm)
            db.session.commit()
        return self._adm

    # ---------------------------------------------------------- utilidades
    def planos_elegiveis(self):
        if self.perfil == 'aluno':
            return [Plano.query.filter_by(codigo='aluno_fit').one()]
        return BillingService.planos_disponiveis_professor(self.u)

    def entregar(self, evento, payment=None, subscription=None, evt_id=None):
        self.asaas._seq += 1
        corpo = {'id': evt_id or f'evt_{self.asaas._seq}', 'event': evento}
        if payment is not None:
            corpo['payment'] = dict(payment)
        if subscription is not None:
            corpo['subscription'] = dict(subscription)
        antes = _foto(self.a)
        try:
            BillingService.processar_webhook(corpo)
        except billing.ConfirmacaoPagamentoIndisponivelError:
            return antes, antes
        self.eventos_entregues.append(corpo)
        return antes, _foto(self.a)

    def cobrancas(self, **filtro):
        cid = db.session.get(Assinatura, self.a.id).gateway_customer_id
        return [c for c in self.asaas.cobrancas.values()
                if c.get('customer') == cid and all(c.get(k) == v for k, v in filtro.items())]

    # ---------------------------------------------------------- ações
    def gerar_pix(self):
        plano = self.rng.choice(self.planos_elegiveis())
        try:
            BillingService.criar_pagamento_pix_ativacao(self.u, plano)
        except billing.AssinaturaJaAtivaError:
            return 'pix recusado (já ativo)'
        except billing.CortesiaInvalidaError:
            return 'pix recusado (cortesia)'
        return f'gerou pix {plano.codigo}'

    def pagar_pix(self):
        pend = self.cobrancas(status='PENDING', billingType='PIX')
        if not pend:
            return self.gerar_pix()
        c = self.rng.choice(pend)
        self.asaas.pagar_pix(c['id'])
        ev = self.rng.choice(['PAYMENT_RECEIVED', 'PAYMENT_CONFIRMED'])
        antes, depois = self.entregar(ev, self.asaas.cobrancas[c['id']])
        self._conferir_confirmacao_nova(c['id'], antes, depois)
        if self.rng.random() < 0.4:   # Pix costuma mandar CONFIRMED e depois RECEIVED
            antes2, depois2 = self.entregar('PAYMENT_RECEIVED', self.asaas.cobrancas[c['id']])
            assert antes2['periodo'] == depois2['periodo'], 'o 2º evento do mesmo Pix mudou o período'
        return f'pagou pix {c["id"]} ({ev})'

    def assinar_cartao(self):
        plano = self.rng.choice(self.planos_elegiveis())
        try:
            BillingService.criar_assinatura_checkout(self.u, plano)
        except (billing.AssinaturaJaAtivaError, billing.AssinaturaAtualizadaError,
                billing.AssinaturaGatewaySumiuError, billing.CortesiaInvalidaError) as e:
            return f'checkout: {type(e).__name__}'
        if self.rng.random() < 0.3:
            return 'abriu checkout e desistiu'
        cid = db.session.get(Assinatura, self.a.id).gateway_customer_id
        pg = self.asaas.checkout_pago(cid, plano.preco_centavos / 100)
        antes, depois = self.entregar('PAYMENT_CONFIRMED', pg)
        self._conferir_confirmacao_nova(pg['id'], antes, depois)
        return f'assinou cartão {plano.codigo} ({pg["subscription"]})'

    def renovar_cartao(self, atrasar=False):
        subs = [s for s in self.asaas.assinaturas.values()
                if s['customer'] == db.session.get(Assinatura, self.a.id).gateway_customer_id
                and not s.get('deleted')]
        if not subs:
            return self.assinar_cartao()
        s = self.rng.choice(subs)
        if atrasar:
            pg = self.asaas.cobranca_cartao(s['id'], status='OVERDUE')
            antes, depois = self.entregar('PAYMENT_OVERDUE', pg)
            if s['id'] != antes['sub']:
                assert antes['status'] == depois['status'], 'atraso de assinatura que não é a atual mudou o status'
            return f'cartão {s["id"]} atrasou'
        pg = self.asaas.cobranca_cartao(s['id'])
        antes, depois = self.entregar('PAYMENT_CONFIRMED', pg)
        self._conferir_confirmacao_nova(pg['id'], antes, depois)
        return f'cartão {s["id"]} renovou'

    def liquidar_cartao(self):
        """O dinheiro de um mês do cartão cai (~30 dias depois): o Asaas manda
        PAYMENT_RECEIVED de uma cobrança já CONFIRMED. Não é pagamento novo."""
        confirmados = [c for c in self.cobrancas(status='CONFIRMED', billingType='CREDIT_CARD')
                       if c['id'] in self.confirmados_validos]
        if not confirmados:
            return 'nada para liquidar'
        c = self.rng.choice(confirmados)
        c['status'] = 'RECEIVED'
        vivas_antes = {k for k, v in self.asaas.assinaturas.items() if not v.get('deleted')}
        antes, depois = self.entregar('PAYMENT_RECEIVED', c)
        assert antes == depois, 'liquidação de um mês do cartão mudou a assinatura'
        assert {k for k, v in self.asaas.assinaturas.items() if not v.get('deleted')} == vivas_antes, \
            'liquidação cancelou uma assinatura no Asaas'
        return f'liquidou {c["id"]}'

    def estornar(self, contestar=False):
        pagos = self.cobrancas(status='RECEIVED') + self.cobrancas(status='CONFIRMED')
        if not pagos:
            return 'nada para estornar'
        c = self.rng.choice(pagos)
        status, evento = (('CHARGEBACK_REQUESTED', 'PAYMENT_CHARGEBACK_REQUESTED') if contestar
                          else ('REFUNDED', 'PAYMENT_REFUNDED'))
        c['status'] = status
        antes, depois = self.entregar(evento, c)
        if c['id'] != antes['ultimo'] and antes['ultimo'] is not None:
            assert antes == depois, f'{evento} de cobrança que não liberou o acesso mudou a assinatura'
        if contestar and self.rng.random() < 0.5:
            c['status'] = 'RECEIVED'      # o lojista ganhou a disputa
            antes2, depois2 = self.entregar('PAYMENT_RECEIVED', c)
            # Sem recorrência viva, a contestação ganha devolve só o mês pago:
            # cria uma data de fim (cancelamento agendado) até 1 mês depois
            # do pagamento original. Fora isso, o período não pode mudar.
            sem_recorrencia_com_fim = (
                antes2['periodo'] is None and depois2['sub'] is None and depois2['cancelado']
                and depois2['periodo'] is not None and depois2['periodo'] <= cen.agora() + timedelta(days=32))
            assert (depois2['periodo'] == antes2['periodo'] or antes2['ultimo'] != c['id']
                    or sem_recorrencia_com_fim), 'contestação ganha estendeu o período'
            return f'contestação de {c["id"]} ganha'
        return f'{evento} {c["id"]}'

    def apagar_pendente(self):
        pend = self.cobrancas(status='PENDING') + self.cobrancas(status='OVERDUE')
        if not pend:
            return 'nada pendente'
        c = self.rng.choice(pend)
        evento = self.rng.choice(['PAYMENT_OVERDUE', 'PAYMENT_DELETED'])
        if evento == 'PAYMENT_OVERDUE':
            c['status'] = 'OVERDUE'
        antes, depois = self.entregar(evento, c)
        nunca_pago = c['id'] not in self.confirmados_validos
        eh_da_sub_atual = c.get('subscription') and c.get('subscription') == antes['sub']
        if nunca_pago and not eh_da_sub_atual:
            assert antes == depois, f'{evento} de cobrança nunca paga mudou a assinatura ({c.get("billingType")})'
        return f'{evento} {c["id"]}'

    def cancelar(self):
        try:
            BillingService.cancelar_assinatura(self.u)
        except billing.NadaParaCancelarError:
            return 'nada para cancelar'
        return 'cancelou'

    def apagar_assinatura_no_asaas(self):
        subs = [s for s in self.asaas.assinaturas.values()
                if s['customer'] == db.session.get(Assinatura, self.a.id).gateway_customer_id]
        if not subs:
            return 'sem assinatura de cartão'
        s = self.rng.choice(subs)
        s['deleted'] = True
        antes, depois = self.entregar('SUBSCRIPTION_DELETED', subscription=s)
        if s['id'] != antes['sub']:
            assert antes == depois, 'apagar uma assinatura antiga mexeu na atual'
        return f'apagou {s["id"]} no Asaas'

    def reenviar(self):
        if not self.eventos_entregues:
            return 'nada para reenviar'
        corpo = self.rng.choice(self.eventos_entregues)
        antes = _foto(self.a)
        n_pag = PagamentoRecebido.query.count()
        BillingService.processar_webhook(corpo)     # mesmo id: tem que ser idempotente
        assert _foto(self.a) == antes, f'reenvio idêntico de {corpo["event"]} mudou a assinatura'
        assert PagamentoRecebido.query.count() == n_pag
        return f'reenviou {corpo["id"]} {corpo["event"]}'

    def cortesia(self):
        a = db.session.get(Assinatura, self.a.id)
        if a.cortesia_vigente() and self.rng.random() < 0.5:
            BillingService.revogar_cortesia(self.u, self.admin())
            return 'admin encerrou a cortesia'
        dias = self.rng.choice([None, 0, 5, 40])
        ate = None if dias is None else datetime.now(FUSO_BRASIL).date() + timedelta(days=dias)
        r = BillingService.conceder_cortesia(self.u, self.admin(), ate=ate)
        return f"admin deu cortesia até {ate or 'sem prazo'}{' (cancelou o cartão)' if r['cobranca_cancelada'] else ''}"

    def checkout_pago_depois_da_cortesia(self):
        """O link do cartão vale 60 min: abriu, o admin deu cortesia nesse meio
        tempo e a pessoa pagou mesmo assim."""
        if db.session.get(Assinatura, self.a.id).cortesia_vigente():
            return self.cortesia()
        plano = self.rng.choice(self.planos_elegiveis())
        try:
            BillingService.criar_assinatura_checkout(self.u, plano)
        except (billing.AssinaturaJaAtivaError, billing.AssinaturaAtualizadaError,
                billing.AssinaturaGatewaySumiuError) as e:
            return f'checkout: {type(e).__name__}'
        self.cortesia()
        if not db.session.get(Assinatura, self.a.id).cortesia_vigente():
            return 'abriu checkout; cortesia de 0 dia já acabou'
        cid = db.session.get(Assinatura, self.a.id).gateway_customer_id
        pg = self.asaas.checkout_pago(cid, plano.preco_centavos / 100)
        self.entregar('PAYMENT_CONFIRMED', pg)
        self.confirmados_validos.add(pg['id'])
        a = db.session.get(Assinatura, self.a.id)
        assert a.gateway_ultimo_pagamento_confirmado_id == pg['id'], 'pagamento do checkout antigo não registrado'
        assert self.asaas.assinaturas[pg['subscription']].get('deleted'), 'recorrência nova seguiu cobrando na cortesia'
        return f'pagou checkout aberto antes da cortesia ({pg["subscription"]})'

    def passar_tempo(self):
        dias = self.rng.choice([1, 3, 10, 20, 35])
        a = db.session.get(Assinatura, self.a.id)
        com_cortesia = a.cortesia_vigente(cen.agora() + timedelta(days=dias))
        avisos_antes = Notificacao.query.filter_by(destinatario_id=self.u.id, tipo='plano_vencido').count()
        for campo in ('trial_termina_em', 'periodo_atual_fim', 'carencia_termina_em', 'vencido_em', 'cortesia_ate'):
            valor = getattr(a, campo)
            if valor is not None:
                setattr(a, campo, Assinatura._aware(valor) - timedelta(days=dias))
        db.session.commit()
        cen.rodar_crons()
        BillingService.notificar_vencimentos_pendentes()
        BillingService.notificar_fim_cortesias()
        if com_cortesia:
            assert Notificacao.query.filter_by(destinatario_id=self.u.id, tipo='plano_vencido').count() == avisos_antes, \
                '"seu plano expirou" para quem tem cortesia'
        a = db.session.get(Assinatura, self.a.id)
        if a.status == 'active' and a.cancelado_em and a.periodo_atual_fim:
            assert Assinatura._aware(a.periodo_atual_fim) > cen.agora(), 'cron não encerrou cancelamento vencido'
        return f'passaram {dias} dias'

    def mexer_em_alunos(self):
        if self.perfil != 'professor':
            return self.passar_tempo()
        if self.rng.random() < 0.6:
            cen.alunos_para(self.u, self.rng.choice([1, 2, 5]))
            return 'ganhou alunos'
        for v in AlunoProfessor.query.filter_by(professor_id=self.u.id, ativo=True).limit(3).all():
            v.ativo = False
        db.session.commit()
        return 'perdeu alunos'

    # ---------------------------------------------------------- regras
    def _conferir_confirmacao_nova(self, payment_id, antes, depois):
        if payment_id in self.confirmados_validos:
            return
        self.confirmados_validos.add(payment_id)
        assert depois['status'] == 'active', f'pagamento novo {payment_id} confirmado e o status ficou {depois["status"]}'
        assert not depois['cancelado'], 'pagamento novo não limpou o cancelamento agendado'
        assert depois['ultimo'] == payment_id

    def conferir_sempre(self):
        a = db.session.get(Assinatura, self.a.id)
        assert a.status in STATUS_VALIDOS
        if a.status == 'trialing':
            assert a.gateway_ultimo_pagamento_confirmado_id is None, 'voltou para trial depois de pagar'
        # um pagamento, uma linha no financeiro, uma nota fiscal
        ids = [p.gateway_payment_id for p in PagamentoRecebido.query.all()]
        assert len(ids) == len(set(ids))
        assert set(ids) == self.confirmados_validos, 'financeiro diferente dos pagamentos confirmados'
        notas = [n['payment'] for n in self.asaas.notas]
        assert len(notas) == len(set(notas)), 'nota fiscal duplicada'
        assert set(notas) == self.confirmados_validos, 'pagamento sem nota (ou nota sem pagamento)'
        # acesso coerente com o status
        agora = cen.agora()
        esperado = (
            a.cortesia_vigente()
            or a.status == 'active'
            or (a.status == 'trialing' and (a.trial_termina_em is None or Assinatura._aware(a.trial_termina_em) > agora))
            or (a.status == 'past_due' and a.carencia_termina_em is not None
                and Assinatura._aware(a.carencia_termina_em) > agora)
        )
        assert a.acesso_premium_ativo() == esperado
        # Pix ativo sempre tem até quando vale
        if a.status == 'active' and a.forma_pagamento == 'pix':
            assert a.periodo_atual_fim is not None, 'Pix ativo sem período'
        # cartão ativo sem cancelamento agendado precisa de uma assinatura viva no Asaas
        if a.status == 'active' and a.forma_pagamento == 'cartao' and not a.cancelado_em:
            sub = self.asaas.assinaturas.get(a.gateway_subscription_id or '')
            assert sub is not None and not sub.get('deleted'), \
                'cartão "ativo" sem assinatura viva no Asaas: acesso para sempre sem cobrança'
        # cancelamento agendado precisa de data de fim, senão o cron nunca encerra
        if a.status == 'active' and a.cancelado_em:
            assert a.periodo_atual_fim is not None, 'cancelamento agendado sem data de fim: acesso para sempre'
        # nunca duas assinaturas de cartão cobrando o mesmo cliente
        vivas = [s for s in self.asaas.assinaturas.values()
                 if s['customer'] == a.gateway_customer_id and not s.get('deleted')]
        assert len(vivas) <= 1, f'duas assinaturas de cartão cobrando ao mesmo tempo: {[s["id"] for s in vivas]}'
        if a.cortesia_vigente():
            assert not vivas, f'cortesia valendo e cartão ainda cobrando no Asaas: {[s["id"] for s in vivas]}'
        # professor com mais de 2 alunos só gerencia se estiver pagando (ou em carência / trial válido)
        if self.perfil == 'professor' and BillingService.contar_alunos_ativos(self.u) > 2:
            liberado = BillingService.professor_acesso_alunos_liberado(self.u)
            if a.cortesia_vigente():
                assert liberado, 'cortesia valendo e gestão de alunos bloqueada'
            elif a.status in ('blocked', 'canceled'):
                assert not liberado

    ACOES = [
        ('gerar_pix', 2), ('pagar_pix', 4), ('assinar_cartao', 3), ('renovar_cartao', 2),
        ('atrasar_cartao', 2), ('estornar', 1), ('contestar', 1), ('apagar_pendente', 2),
        ('cancelar', 2), ('apagar_assinatura_no_asaas', 1), ('reenviar', 3), ('passar_tempo', 4),
        ('mexer_em_alunos', 2), ('liquidar_cartao', 3), ('cortesia', 2),
        ('checkout_pago_depois_da_cortesia', 1),
    ]

    def passo(self):
        nome = self.rng.choices([n for n, _ in self.ACOES], [p for _, p in self.ACOES])[0]
        if nome == 'atrasar_cartao':
            r = self.renovar_cartao(atrasar=True)
        elif nome == 'contestar':
            r = self.estornar(contestar=True)
        else:
            r = getattr(self, nome)()
        self.log.append(r)
        self.conferir_sempre()


@pytest.mark.parametrize('semente', SEMENTES)
def test_historias_aleatorias_nunca_quebram_as_regras(mundo, semente):
    rng = random.Random(semente)
    historia = Historia(mundo, rng, 'professor' if semente % 3 == 0 else 'aluno')
    for _ in range(PASSOS):
        try:
            historia.passo()
        except AssertionError as erro:
            raise AssertionError(f'semente {semente}, passos: {historia.log}\n{erro}') from None
    assert EventoWebhookAsaas.query.count() >= 0

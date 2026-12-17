"""Reconciliação da cobrança com o Asaas depois de restaurar um backup.

O backup do banco roda 2x por dia (backup_service/). Restaurar volta o banco
para o horário do backup, e o que o webhook do Asaas gravou depois disso se
perde: pagamentos confirmados (liberação de acesso, renovação do Pix, linha em
pagamentos_recebidos) e estornos. O Asaas não reenvia eventos que já entregou,
mas continua tendo cada cobrança na API -- é a fonte para refazer.

O que faz (`flask billing-reconciliar --desde AAAA-MM-DD`):

1. Lista no Asaas as cobranças confirmadas/recebidas desde a data e, para
   cada uma que não está em pagamentos_recebidos, aplica pelo MESMO caminho
   do webhook (BillingService.processar_webhook, que reconsulta o pagamento
   na API antes de liberar acesso). O momento usado é o do pagamento, não o
   da reconciliação: a renovação do Pix e a competência da nota fiscal ficam
   como teriam ficado.
2. Para cada assinatura ativa ou em atraso, consulta o último pagamento que
   a liberou: se ele foi estornado, contestado ou apagado no Asaas, aplica o
   evento correspondente (corta o acesso, como o webhook teria feito).
3. Lista para conferir à mão: pagamentos de clientes sem assinatura no banco
   (ex.: cadastro feito depois do backup), assinaturas de cartão apagadas no
   Asaas e notas fiscais não agendadas (já existiam, ou não deu para
   consultar -- nota duplicada é pior que nota faltando).

Sem --executar é só simulação: nada muda no banco nem no Asaas.
Cada pagamento é uma transação própria e o id do evento é fixo
("reconc:<pagamento>:<evento>"), então rodar de novo não aplica nada duas vezes.
"""
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

import requests
from flask import g

from models import db, Assinatura, EventoWebhookAsaas, PagamentoRecebido
from services.billing_service import (
    REQUEST_TIMEOUT_SECONDS, STATUS_PAGAMENTO_CONFIRMADO, BillingService, _texto, ler_referencia_externa,
)
from utils.format_utils import FUSO_BRASIL

logger = logging.getLogger(__name__)

# Cobranças de cartão são criadas dias antes de serem pagas: a busca no Asaas
# começa este tanto antes da data pedida e filtra pela data do pagamento.
FOLGA_CRIACAO_DIAS = 45
POR_PAGINA = 100

# Status do Asaas do último pagamento confirmado -> evento que o webhook teria mandado.
EVENTO_POR_STATUS_REGRESSIVO = {
    'REFUNDED': 'PAYMENT_REFUNDED',
    'CHARGEBACK_REQUESTED': 'PAYMENT_CHARGEBACK_REQUESTED',
    'CHARGEBACK_DISPUTE': 'PAYMENT_CHARGEBACK_REQUESTED',
    'AWAITING_CHARGEBACK_REVERSAL': 'PAYMENT_CHARGEBACK_REQUESTED',
}


class AsaasIndisponivelError(Exception):
    """Não deu para consultar a API do Asaas: a reconciliação para sem mudar nada."""


@dataclass
class Relatorio:
    executado: bool
    desde: date
    pagamentos_no_asaas: int = 0
    ja_registrados: int = 0
    confirmados: list = field(default_factory=list)      # (payment_id, assinatura_id, valor, data)
    estornos: list = field(default_factory=list)         # (payment_id, assinatura_id, evento)
    orfaos: list = field(default_factory=list)           # (payment_id, customer, valor, data)
    assinaturas_apagadas: list = field(default_factory=list)  # (assinatura_id, subscription_id)
    nfse_puladas: list = field(default_factory=list)     # (payment_id, motivo)
    erros: list = field(default_factory=list)            # (payment_id, mensagem)
    nao_aplicados: list = field(default_factory=list)    # (payment_id, assinatura_id): o app não gravou


def _data_do_pagamento(payment: dict):
    """Data (date) em que o pagamento foi confirmado/pago, ou None."""
    for campo in ('confirmedDate', 'paymentDate', 'clientPaymentDate'):
        valor = payment.get(campo)
        if isinstance(valor, str) and len(valor) >= 10:
            try:
                return date.fromisoformat(valor[:10])
            except ValueError:
                continue
    return None


def _momento(dia: date, agora: datetime) -> datetime:
    """Meio-dia de Brasília do dia do pagamento (o Asaas só informa a data),
    nunca depois de agora."""
    momento = datetime.combine(dia, time(12, 0), tzinfo=FUSO_BRASIL).astimezone(timezone.utc)
    return min(momento, agora)


class ReconciliacaoAsaasService:

    @staticmethod
    def _get(caminho, params=None):
        try:
            resp = requests.get(
                f'{BillingService._base_url()}{caminho}', params=params,
                headers=BillingService._headers(), timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise AsaasIndisponivelError(f'{caminho}: {exc}') from exc
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise AsaasIndisponivelError(f'{caminho}: HTTP {resp.status_code}')
        try:
            dados = resp.json()
        except ValueError as exc:
            raise AsaasIndisponivelError(f'{caminho}: resposta não é JSON') from exc
        return dados if isinstance(dados, dict) else {}

    @staticmethod
    def listar_pagamentos_confirmados(desde: date) -> list:
        """Cobranças confirmadas/recebidas com data de pagamento >= desde
        (GET /payments paginado, por data de criação com folga)."""
        criadas_desde = (desde - timedelta(days=FOLGA_CRIACAO_DIAS)).isoformat()
        encontrados, offset = [], 0
        while True:
            dados = ReconciliacaoAsaasService._get('/payments', {
                'dateCreated[ge]': criadas_desde, 'limit': POR_PAGINA, 'offset': offset,
            }) or {}
            pagina = [p for p in dados.get('data') or [] if isinstance(p, dict)]
            for p in pagina:
                dia = _data_do_pagamento(p)
                if (p.get('status') in STATUS_PAGAMENTO_CONFIRMADO and isinstance(p.get('id'), str)
                        and dia is not None and dia >= desde):
                    encontrados.append(p)
            if not dados.get('hasMore') or not pagina:
                return encontrados
            offset += len(pagina)

    @staticmethod
    def _localizar_assinatura(payment: dict):
        """Mesma ordem e mesma checagem do webhook: assinatura recorrente,
        externalReference, cliente -- e o cliente do pagamento manda. Depois de
        restaurar um backup os ids de assinatura voltam a ser usados: a
        referência de um Pix perdido pode apontar para a assinatura de OUTRA
        pessoa, cadastrada depois da restauração."""
        subscription_id = _texto(payment.get('subscription'))
        external_reference = _texto(payment.get('externalReference'))
        customer_id = _texto(payment.get('customer'))
        assinatura = None
        if subscription_id:
            assinatura = Assinatura.query.filter_by(gateway_subscription_id=subscription_id).first()
        assinatura_id_ref, _ = ler_referencia_externa(external_reference)
        if assinatura is None and assinatura_id_ref:
            assinatura = db.session.get(Assinatura, assinatura_id_ref)
        if assinatura is None and customer_id:
            assinatura = Assinatura.query.filter_by(gateway_customer_id=customer_id).first()
        if assinatura is not None and customer_id and assinatura.gateway_customer_id != customer_id:
            assinatura = Assinatura.query.filter_by(gateway_customer_id=customer_id).first()
        return assinatura

    @staticmethod
    def _aplicar(rel: Relatorio, payment: dict, tipo_evento: str, agora: datetime) -> bool:
        """Aplica um evento pelo caminho do webhook, numa transação própria."""
        payment_id = payment['id']
        event_id = f'reconc:{payment_id}:{tipo_evento}'[:80]
        g.reconciliacao_asaas = {'agora': agora, 'nfse_puladas': rel.nfse_puladas}
        try:
            BillingService.processar_webhook(
                {'id': event_id, 'event': tipo_evento, 'payment': payment}, agora=agora)
            return True
        except Exception as exc:
            db.session.rollback()
            logger.exception('Reconciliação: falha ao aplicar %s do pagamento %s', tipo_evento, payment_id)
            rel.erros.append((payment_id, f'{type(exc).__name__}: {exc}'))
            return False
        finally:
            g.pop('reconciliacao_asaas', None)

    @staticmethod
    def reconciliar(desde: date, executar: bool = False, agora: datetime | None = None) -> Relatorio:
        agora = agora or datetime.now(timezone.utc)
        rel = Relatorio(executado=executar, desde=desde)

        # 1) Pagamentos confirmados que o banco não conhece.
        pagamentos = ReconciliacaoAsaasService.listar_pagamentos_confirmados(desde)
        rel.pagamentos_no_asaas = len(pagamentos)
        for payment in sorted(pagamentos, key=lambda p: (_data_do_pagamento(p), p['id'])):
            payment_id = payment['id']
            if PagamentoRecebido.query.filter_by(gateway_payment_id=payment_id).first():
                rel.ja_registrados += 1
                continue
            dia = _data_do_pagamento(payment)
            assinatura = ReconciliacaoAsaasService._localizar_assinatura(payment)
            if assinatura is None:
                rel.orfaos.append((payment_id, payment.get('customer'), payment.get('value'), dia))
                continue
            tipo = 'PAYMENT_CONFIRMED' if payment.get('status') == 'CONFIRMED' else 'PAYMENT_RECEIVED'
            if executar:
                if not ReconciliacaoAsaasService._aplicar(rel, payment, tipo, _momento(dia, agora)):
                    continue
                if not PagamentoRecebido.query.filter_by(gateway_payment_id=payment_id).first():
                    # O webhook decidiu não aplicar (ver o log): não dizer
                    # "recuperado" sobre um pagamento que ficou de fora.
                    rel.nao_aplicados.append((payment_id, assinatura.id))
                    continue
            rel.confirmados.append((payment_id, assinatura.id, payment.get('value'), dia))

        # 2) Estornos/contestações do pagamento que liberou o acesso atual.
        #    Depois do passo 1, que pode ter trocado esse pagamento.
        candidatas = Assinatura.query.filter(
            Assinatura.status.in_(('active', 'past_due')),
            Assinatura.gateway_ultimo_pagamento_confirmado_id.isnot(None),
        ).order_by(Assinatura.id).all()
        for assinatura in candidatas:
            payment_id = assinatura.gateway_ultimo_pagamento_confirmado_id
            real = ReconciliacaoAsaasService._get(f'/payments/{payment_id}')
            if real is None:
                continue  # 404: não existe mais na conta; não dá para afirmar o que houve
            evento = 'PAYMENT_DELETED' if real.get('deleted') else EVENTO_POR_STATUS_REGRESSIVO.get(real.get('status'))
            if evento is None:
                continue
            if EventoWebhookAsaas.query.filter_by(event_id=f'reconc:{payment_id}:{evento}'[:80]).first():
                continue
            payload = {**real, 'id': payment_id}
            if executar and not ReconciliacaoAsaasService._aplicar(rel, payload, evento, agora):
                continue
            rel.estornos.append((payment_id, assinatura.id, evento))

        # 3) Assinaturas de cartão apagadas no Asaas: só lista (pode ser um
        #    cancelamento pedido pelo próprio usuário; conferir à mão).
        com_cartao = Assinatura.query.filter(
            Assinatura.status.in_(('active', 'past_due')),
            Assinatura.gateway_subscription_id.isnot(None),
        ).order_by(Assinatura.id).all()
        for assinatura in com_cartao:
            sub = ReconciliacaoAsaasService._get(f'/subscriptions/{assinatura.gateway_subscription_id}')
            if sub is None or sub.get('deleted') or sub.get('status') == 'INACTIVE':
                rel.assinaturas_apagadas.append((assinatura.id, assinatura.gateway_subscription_id))
        return rel

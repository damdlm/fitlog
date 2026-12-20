#!/usr/bin/env python3
"""Teste de ponta a ponta da cobrança contra o SANDBOX do Asaas.

Usa as funções reais do app (BillingService, reconciliação) e espera os
webhooks reais do Asaas chegarem num serviço web de teste. Passo a passo
para subir o ambiente, ler o resultado e apagar tudo no fim:
docs/TESTE_SANDBOX_ASAAS.md.

NUNCA roda contra a produção. Recusa (código de saída 2), antes de tocar
em qualquer coisa, se:
  - TESTE_SANDBOX_CONFIRMO não for "sim";
  - ASAAS_ENV não for "sandbox" ou a chave parecer de produção;
  - o banco tiver qualquer usuário que não seja deste teste (prefixo sbx_).
O último item importa porque a etapa da reconciliação APAGA registros de
pagamento de propósito (simula um backup restaurado).

Saída: uma linha "RESULTADO|OK|..." ou "RESULTADO|FALHA|..." por
verificação, "INFO|..." para o que é só observação, e no fim
"FIM|<n> ok, <m> falhas". Código de saída 0 sem falhas, 1 com falhas.

Para rodar só algumas etapas: TESTE_SANDBOX_ETAPAS=e01,e04 (e00 sempre roda).
"""
import os
import random
import sys
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone

PREFIXO = 'sbx_'
BASE_NOVA = 'https://api-sandbox.asaas.com/v3'
CARTAO_OK = '4444444444444444'
CARTAO_RECUSA = '5184019740373151'
TIMEOUT = int(os.getenv('TESTE_SANDBOX_TIMEOUT', '180'))
BRT = timezone(timedelta(hours=-3))


def recusar_se_nao_for_sandbox():
    """Travas que não dependem do banco (rodam antes de importar o app)."""
    motivos = []
    if os.getenv('TESTE_SANDBOX_CONFIRMO') != 'sim':
        motivos.append('TESTE_SANDBOX_CONFIRMO precisa ser "sim"')
    if os.getenv('ASAAS_ENV') != 'sandbox':
        motivos.append('ASAAS_ENV precisa ser "sandbox"')
    chave = os.getenv('ASAAS_API_KEY') or ''
    if not chave:
        motivos.append('ASAAS_API_KEY não definida')
    elif '_prod_' in chave:
        motivos.append('ASAAS_API_KEY parece ser de PRODUÇÃO')
    if motivos:
        print('RECUSADO|' + '; '.join(motivos), flush=True)
        sys.exit(2)


if __name__ == '__main__':
    recusar_se_nao_for_sandbox()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('FLASK_ENV', 'production')

import requests  # noqa: E402

from app import app  # noqa: E402
from models import db, User, Assinatura, Plano, PagamentoRecebido, EventoWebhookAsaas, AlunoProfessor, Notificacao  # noqa: E402
from services.billing_service import BillingService, AssinaturaAtualizadaError  # noqa: E402
from services.configuracao_service import ConfiguracaoService  # noqa: E402

RESULTADOS = []
EVENTOS_WEBHOOK = [
    'PAYMENT_CREATED', 'PAYMENT_UPDATED', 'PAYMENT_CONFIRMED', 'PAYMENT_RECEIVED', 'PAYMENT_OVERDUE',
    'PAYMENT_DELETED', 'PAYMENT_RESTORED', 'PAYMENT_REFUNDED', 'PAYMENT_REFUND_IN_PROGRESS',
    'PAYMENT_RECEIVED_IN_CASH_UNDONE', 'PAYMENT_CHARGEBACK_REQUESTED', 'PAYMENT_CHARGEBACK_DISPUTE',
    'PAYMENT_AWAITING_CHARGEBACK_REVERSAL', 'PAYMENT_CREDIT_CARD_CAPTURE_REFUSED',
    'PAYMENT_REPROVED_BY_RISK_ANALYSIS', 'SUBSCRIPTION_CREATED', 'SUBSCRIPTION_UPDATED',
    'SUBSCRIPTION_DELETED', 'SUBSCRIPTION_INACTIVATED',
    'INVOICE_CREATED', 'INVOICE_UPDATED', 'INVOICE_SYNCHRONIZED', 'INVOICE_AUTHORIZED',
    'INVOICE_PROCESSING_CANCELLATION', 'INVOICE_CANCELED', 'INVOICE_CANCELLATION_DENIED', 'INVOICE_ERROR',
]


# ------------------------------------------------------------------ apoio
def log(texto):
    print(texto, flush=True)


def resultado(ok, nome, detalhe=''):
    RESULTADOS.append((ok, nome, detalhe))
    log(f"RESULTADO|{'OK' if ok else 'FALHA'}|{nome}|{detalhe}")


def info(nome, detalhe):
    log(f'INFO|{nome}|{detalhe}')


def api(metodo, caminho, base_url=None, **kw):
    r = requests.request(metodo, (base_url or BillingService._base_url()) + caminho,
                         headers=BillingService._headers(), timeout=60, **kw)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {'_texto': r.text[:300]}


def sandbox(caminho, **kw):
    """Endpoints só de sandbox: tenta o host que o app usa, depois o novo."""
    st, corpo = api('POST', caminho, **kw)
    if st == 404 or st >= 500:
        st2, corpo2 = api('POST', caminho, base_url=BASE_NOVA, **kw)
        info('sandbox_host', f'{caminho}: host do app={st}, api-sandbox={st2}')
        return st2, corpo2
    return st, corpo


def esperar(cond, timeout=TIMEOUT, passo=4):
    fim = time.time() + timeout
    while time.time() < fim:
        db.session.rollback()
        db.session.expire_all()
        try:
            if cond():
                return True
        except Exception:
            pass
        time.sleep(passo)
    return False


def _aw(d):
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def dias_ate(d):
    return (_aw(d) - datetime.now(timezone.utc)).days if d else None


def hoje():
    return datetime.now(BRT).strftime('%Y-%m-%d')


def cpf():
    n = [random.randint(0, 9) for _ in range(9)]
    for _ in range(2):
        s = sum(v * p for v, p in zip(n, range(len(n) + 1, 1, -1)))
        d = 11 - s % 11
        n.append(0 if d >= 10 else d)
    return ''.join(map(str, n))


def novo_usuario(rotulo, tipo='aluno', trial=True, admin=False):
    sufixo = uuid.uuid4().hex[:6]
    u = User(username=f'{PREFIXO}{rotulo}_{sufixo}', email=f'{PREFIXO}{rotulo}_{sufixo}@example.com',
             tipo_usuario=tipo, nome_completo=f'Sandbox {rotulo}')
    u.set_password(uuid.uuid4().hex)
    u.cpf_cnpj = cpf()
    u.telefone = '11987654321'
    u.endereco_cep = '01310100'
    u.endereco_numero = '100'
    u.email_verificado_em = datetime.now(timezone.utc)
    u.is_admin = admin
    db.session.add(u)
    db.session.commit()
    if trial:
        BillingService.iniciar_trial(u)
    return u


def assinatura(u):
    db.session.rollback()
    db.session.expire_all()
    return Assinatura.query.filter_by(usuario_id=u.id).first()


def plano(codigo):
    return Plano.query.filter_by(codigo=codigo).first()


def ultimo_pagamento(customer):
    _, corpo = api('GET', '/payments', params={'customer': customer, 'limit': 10})
    dados = corpo.get('data') or []
    return dados[0] if dados else None


def cobrancas_da_assinatura(sid):
    _, corpo = api('GET', f'/subscriptions/{sid}/payments', params={'limit': 20})
    return [(p['id'], p['value'], p['status'], p['dueDate']) for p in corpo.get('data') or []]


def cartao_via_api(u, numero, plano_alvo):
    """O que o checkout do Asaas cria quando a pessoa paga: assinatura mensal
    no cartão para o mesmo cliente. (A página do checkout em si não dá para
    automatizar.)"""
    a = assinatura(u)
    return api('POST', '/subscriptions', json={
        'customer': a.gateway_customer_id, 'billingType': 'CREDIT_CARD', 'cycle': 'MONTHLY',
        'value': plano_alvo.preco_centavos / 100, 'nextDueDate': hoje(), 'description': plano_alvo.nome,
        'creditCard': {'holderName': 'SANDBOX TESTE', 'number': numero, 'expiryMonth': '12',
                       'expiryYear': '2030', 'ccv': '123'},
        'creditCardHolderInfo': {'name': u.nome_completo, 'email': u.email, 'cpfCnpj': u.cpf_cnpj,
                                 'postalCode': u.endereco_cep, 'addressNumber': u.endereco_numero,
                                 'phone': u.telefone},
        'remoteIp': '127.0.0.1',
    })


# ------------------------------------------------------------------ etapas
def e00_preparar():
    estranhos = User.query.filter(~User.username.startswith(PREFIXO)).count()
    if estranhos:
        log(f'RECUSADO|o banco tem {estranhos} usuário(s) fora do teste: não é o banco de teste')
        sys.exit(2)
    ConfiguracaoService.set_cobranca_ativa(True)
    st, _ = api('GET', '/customers', params={'limit': 1})
    resultado(st == 200, 'host_do_app_responde', f'{BillingService._base_url()} -> {st}')
    if st != 200:
        return False
    st2, _ = api('GET', '/customers', base_url=BASE_NOVA, params={'limit': 1})
    info('host_novo', f'{BASE_NOVA} -> {st2}')
    url = os.environ['APP_BASE_URL'].rstrip('/') + '/billing/webhook/asaas'
    _, corpo = api('GET', '/webhooks')
    existente = next((w for w in corpo.get('data') or [] if w.get('url') == url), None)
    if existente:
        # A fila pode ter sido interrompida depois que o serviço da última
        # rodada foi apagado: religa, atualiza o token e os eventos.
        st, corpo = api('PUT', f"/webhooks/{existente['id']}", json={
            'enabled': True, 'interrupted': False, 'authToken': os.environ['ASAAS_WEBHOOK_TOKEN'],
            'events': EVENTOS_WEBHOOK})
        resultado(st == 200, 'webhook_religado', f'{st} {str(corpo.get("errors") or "")[:200]}')
        return st == 200
    st, corpo = api('POST', '/webhooks', json={
        'name': 'fitlog-teste-sandbox', 'url': url, 'email': 'teste-webhook@example.com', 'enabled': True,
        'interrupted': False, 'authToken': os.environ['ASAAS_WEBHOOK_TOKEN'], 'sendType': 'SEQUENTIALLY',
        'apiVersion': 3, 'events': EVENTOS_WEBHOOK})
    resultado(st == 200, 'webhook_cadastrado', f'{st} {str(corpo.get("errors") or "")[:200]}')
    return st == 200


def e01_pix_pago():
    u = novo_usuario('pix')
    BillingService.criar_pagamento_pix_ativacao(u, plano('aluno_fit'))
    pag = ultimo_pagamento(assinatura(u).gateway_customer_id)
    info('pix_externalReference', pag.get('externalReference'))
    st, corpo = sandbox(f"/sandbox/payment/{pag['id']}/confirm")
    info('pix_confirmar', f'{st} status={corpo.get("status")}')
    ok = esperar(lambda: assinatura(u).status == 'active')
    a = assinatura(u)
    resultado(ok, 'pix_pago_ativa', f'status={a.status}')
    resultado(a.forma_pagamento == 'pix' and a.plano_id == plano('aluno_fit').id, 'pix_forma_e_plano',
              f'forma={a.forma_pagamento} plano={a.plano_id}')
    dias = dias_ate(a.periodo_atual_fim)
    resultado(dias is not None and 27 <= dias <= 31, 'pix_periodo_um_mes', f'dias={dias}')
    time.sleep(20)  # deixa chegar os eventos extras
    resultado(PagamentoRecebido.query.filter_by(gateway_payment_id=pag['id']).count() == 1,
              'pix_um_registro_no_financeiro', '')
    st, corpo = api('GET', '/invoices', params={'payment': pag['id']})
    info('pix_nfse', f'{st} quantidade={len(corpo.get("data") or [])}')
    return u, pag['id']


def e02_pix_estorno_pedido_por_api(pix):
    """Estorno por API fica aguardando autorização de ação crítica no Asaas:
    enquanto o dinheiro não volta, o acesso tem que continuar."""
    u, pid = pix
    st, corpo = api('POST', f'/payments/{pid}/refund')
    info('pix_estorno', f'{st} status={corpo.get("status")} {str(corpo.get("errors") or "")[:200]}')
    time.sleep(30)
    _, refunds = api('GET', f'/payments/{pid}/refunds')
    status_estorno = [r.get('status') for r in refunds.get('data') or []]
    info('pix_estorno_status', status_estorno)
    if any(s in ('DONE', 'REFUNDED') for s in status_estorno):
        ok = esperar(lambda: assinatura(u).status == 'canceled')
        resultado(ok, 'pix_estornado_cancela', f'status={assinatura(u).status}')
    else:
        resultado(assinatura(u).status == 'active', 'pix_estorno_pendente_mantem_acesso',
                  f'status={assinatura(u).status}')


def e03_pix_abandonado_apagado():
    u = novo_usuario('abandono')
    BillingService.criar_pagamento_pix_ativacao(u, plano('aluno_fit'))
    pag = ultimo_pagamento(assinatura(u).gateway_customer_id)
    st, _ = api('DELETE', f"/payments/{pag['id']}")
    info('pix_apagar', st)
    time.sleep(30)
    resultado(assinatura(u).status == 'trialing', 'pix_abandonado_nao_tira_trial', f'status={assinatura(u).status}')


def e04_cartao_pago():
    u = novo_usuario('cartao')
    link = BillingService.criar_assinatura_checkout(u, plano('aluno_fit'))
    resultado(bool(link) and link.startswith('http'), 'checkout_cria_link', str(link)[:80])
    st, corpo = cartao_via_api(u, CARTAO_OK, plano('aluno_fit'))
    sid = corpo.get('id')
    resultado(st == 200, 'cartao_assinatura_criada', f'{st} {str(corpo.get("errors") or sid)[:200]}')
    ok = esperar(lambda: assinatura(u).status == 'active')
    a = assinatura(u)
    resultado(ok and a.forma_pagamento == 'cartao', 'cartao_pago_ativa', f'status={a.status} forma={a.forma_pagamento}')
    resultado(a.gateway_subscription_id == sid, 'cartao_adota_assinatura', f'{a.gateway_subscription_id} x {sid}')
    resultado(a.cartao_ultimos_digitos == '4444', 'cartao_ultimos_digitos',
              f'{a.cartao_ultimos_digitos!r} bandeira={a.cartao_bandeira!r}')
    pag = ultimo_pagamento(a.gateway_customer_id)
    cc = (pag or {}).get('creditCard')
    info('formato_creditCard', {k: (type(v).__name__, len(str(v))) for k, v in cc.items()}
         if isinstance(cc, dict) else repr(cc)[:80])
    return u, sid


def e05_cartao_cancelado(cartao):
    u, sid = cartao
    BillingService.cancelar_assinatura(u)
    a = assinatura(u)
    resultado(a.status == 'active' and a.cancelado_em is not None, 'cancelar_agenda', f'status={a.status}')
    dias = dias_ate(a.periodo_atual_fim)
    resultado(dias is not None and 27 <= dias <= 31, 'cancelar_mantem_mes_pago', f'dias={dias}')
    st, corpo = api('GET', f'/subscriptions/{sid}')
    resultado(corpo.get('deleted') is True or st == 404, 'cancelar_apaga_no_asaas', f'{st} deleted={corpo.get("deleted")}')
    time.sleep(30)
    a = assinatura(u)
    resultado(a.status == 'active' and a.cancelado_em is not None, 'subscription_deleted_respeita_mes_pago',
              f'status={a.status}')


def e06_cartao_recusado():
    u = novo_usuario('recusa')
    BillingService.criar_assinatura_checkout(u, plano('aluno_fit'))
    st, corpo = cartao_via_api(u, CARTAO_RECUSA, plano('aluno_fit'))
    info('cartao_recusado_resposta', f'{st} {str(corpo.get("errors") or corpo.get("id"))[:200]}')
    time.sleep(30)
    resultado(assinatura(u).status == 'trialing', 'cartao_recusado_nao_ativa', f'status={assinatura(u).status}')


def e07_contestacao():
    """Precisa da permissão CHARGEBACK na chave de API do sandbox."""
    u = novo_usuario('chargeback')
    BillingService.criar_assinatura_checkout(u, plano('aluno_fit'))
    cartao_via_api(u, CARTAO_OK, plano('aluno_fit'))
    if not esperar(lambda: assinatura(u).status == 'active'):
        resultado(False, 'chargeback_preparo', 'o cartão não ativou')
        return
    pag = ultimo_pagamento(assinatura(u).gateway_customer_id)
    st, corpo = sandbox(f"/sandbox/payment/{pag['id']}/chargeback")
    if st != 200:
        resultado(False, 'chargeback_simulacao', f'{st} {str(corpo)[:200]} (a chave tem a permissão CHARGEBACK?)')
        return
    resultado(esperar(lambda: assinatura(u).status == 'canceled'), 'chargeback_corta_acesso',
              f'status={assinatura(u).status}')
    st, corpo = sandbox(f"/sandbox/payment/{pag['id']}/chargeback/dispute")
    info('chargeback_disputa', f'{st} {corpo.get("status")}')
    time.sleep(60)
    a = assinatura(u)
    _, pagamento = api('GET', f"/payments/{pag['id']}")
    resultado(not (a.status == 'active' and pagamento.get('status') in ('CHARGEBACK_REQUESTED', 'CHARGEBACK_DISPUTE',
                                                                        'REFUNDED')),
              'chargeback_em_disputa_continua_cortado', f'app={a.status} asaas={pagamento.get("status")}')


def e08_dinheiro_desfeito():
    u = novo_usuario('dinheiro')
    BillingService.criar_pagamento_pix_ativacao(u, plano('aluno_fit'))
    pag = ultimo_pagamento(assinatura(u).gateway_customer_id)
    st, corpo = api('POST', f"/payments/{pag['id']}/receiveInCash",
                    json={'paymentDate': hoje(), 'value': pag['value'], 'notifyCustomer': False})
    info('dinheiro_receber', f'{st} {corpo.get("status")}')
    resultado(esperar(lambda: assinatura(u).status == 'active'), 'dinheiro_ativa', f'status={assinatura(u).status}')
    st, corpo = api('POST', f"/payments/{pag['id']}/undoReceivedInCash")
    info('dinheiro_desfazer', f'{st} {corpo.get("status")}')
    resultado(esperar(lambda: assinatura(u).status == 'canceled'), 'dinheiro_desfeito_cancela',
              f'status={assinatura(u).status}')


def e09_reconciliacao():
    """Simula o banco restaurado de antes de um pagamento e recupera com a
    reconciliação (flask billing-reconciliar)."""
    from services.reconciliacao_asaas_service import ReconciliacaoAsaasService
    u = novo_usuario('backup')
    BillingService.criar_pagamento_pix_ativacao(u, plano('aluno_fit'))
    pag = ultimo_pagamento(assinatura(u).gateway_customer_id)
    sandbox(f"/sandbox/payment/{pag['id']}/confirm")
    if not esperar(lambda: assinatura(u).status == 'active'):
        resultado(False, 'reconc_preparo', 'o Pix não ativou')
        return
    time.sleep(15)
    a = assinatura(u)
    PagamentoRecebido.query.filter_by(gateway_payment_id=pag['id']).delete()
    a.status, a.periodo_atual_fim, a.gateway_ultimo_pagamento_confirmado_id, a.plano_id = 'trialing', None, None, None
    db.session.commit()
    desde = (datetime.now(timezone.utc) - timedelta(days=1)).date()
    rel = ReconciliacaoAsaasService.reconciliar(desde, executar=False)
    resultado(any(c[0] == pag['id'] for c in rel.confirmados), 'reconc_acha_pagamento_perdido',
              f'confirmados={len(rel.confirmados)} erros={rel.erros}')
    resultado(assinatura(u).status == 'trialing', 'reconc_simulacao_nao_muda_nada', '')
    rel = ReconciliacaoAsaasService.reconciliar(desde, executar=True)
    a = assinatura(u)
    resultado(a.status == 'active' and PagamentoRecebido.query.filter_by(gateway_payment_id=pag['id']).count() == 1,
              'reconc_recupera', f'status={a.status} erros={rel.erros}')
    rel = ReconciliacaoAsaasService.reconciliar(desde, executar=True)
    resultado(not rel.confirmados and not rel.estornos, 'reconc_segunda_vez_nada',
              f'confirmados={len(rel.confirmados)} estornos={len(rel.estornos)}')


def e10_troca_de_plano_professor():
    """Professor no Pró (cartão) cresce para 10 alunos e sobe para o
    Premium: o valor da assinatura muda no Asaas e pagar uma cobrança já
    gerada com o valor antigo não rebaixa o plano."""
    prof = novo_usuario('prof', tipo='professor')
    for i in range(3):
        aluno = novo_usuario(f'aluno{i}', trial=False)
        db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id, ativo=True))
    db.session.commit()
    pro, premium = plano('professor_pro'), plano('professor_premium')
    BillingService.criar_assinatura_checkout(prof, pro)
    st, corpo = cartao_via_api(prof, CARTAO_OK, pro)
    sid = corpo.get('id')
    if not esperar(lambda: assinatura(prof).status == 'active'):
        resultado(False, 'troca_preparo', f'o cartão não ativou: {st}')
        return
    resultado(assinatura(prof).plano_id == pro.id, 'troca_comeca_no_pro', '')
    proximo = datetime.now(timezone.utc) + timedelta(days=62)
    api('GET', f'/subscriptions/{sid}/paymentBook', params={'month': proximo.month, 'year': proximo.year})
    time.sleep(15)  # o carnê gera as cobranças futuras no sandbox
    for i in range(3, 10):
        aluno = novo_usuario(f'aluno{i}', trial=False)
        db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id, ativo=True))
    db.session.commit()
    try:
        BillingService.criar_assinatura_checkout(prof, premium)
        resultado(False, 'troca_faz_put', 'criou checkout novo em vez de atualizar a assinatura')
        return
    except AssinaturaAtualizadaError:
        pass
    _, sub = api('GET', f'/subscriptions/{sid}')
    resultado(sub.get('value') == premium.preco_centavos / 100, 'troca_atualiza_valor_no_asaas', f'valor={sub.get("value")}')
    cobrancas = cobrancas_da_assinatura(sid)
    info('troca_cobrancas_ja_geradas', cobrancas)
    pendentes = sorted((c for c in cobrancas if c[2] == 'PENDING'), key=lambda c: c[3])
    if not pendentes:
        info('troca_sem_cobranca_pendente', 'o carnê não gerou cobranças futuras')
        return
    pid = pendentes[0][0]
    st, _ = sandbox(f'/sandbox/payment/{pid}/confirm')
    if st != 200:
        api('POST', f'/payments/{pid}/receiveInCash',
            json={'paymentDate': hoje(), 'value': pendentes[0][1], 'notifyCustomer': False})
    esperar(lambda: PagamentoRecebido.query.filter_by(gateway_payment_id=pid).count() == 1)
    a = assinatura(prof)
    resultado(a.plano_id == premium.id, 'troca_cobranca_antiga_nao_rebaixa', f'plano={a.plano_id}')
    resultado(BillingService.professor_acesso_alunos_liberado(db.session.get(User, prof.id)),
              'troca_professor_gerencia_alunos', '')


def e12_nota_fiscal():
    """Sem informações fiscais na conta de sandbox (exigem certificado digital
    em Jaraguá do Sul), o Asaas recusa o agendamento: o pagamento vale e os
    admins recebem o aviso no sino. Com elas cadastradas, a nota é agendada,
    sem aviso, e os eventos INVOICE_* que chegarem ficam registrados."""
    st_fiscal, _ = api('GET', '/fiscalInfo/')
    info('nf_informacoes_fiscais', 'cadastradas' if st_fiscal == 200 else f'não cadastradas ({st_fiscal})')
    admin = novo_usuario('admin', trial=False, admin=True)
    u = novo_usuario('nf')
    BillingService.criar_pagamento_pix_ativacao(u, plano('aluno_fit'))
    pag = ultimo_pagamento(assinatura(u).gateway_customer_id)
    sandbox(f"/sandbox/payment/{pag['id']}/confirm")
    resultado(esperar(lambda: assinatura(u).status == 'active'), 'nf_pagamento_vale_mesmo_sem_nota',
              f'status={assinatura(u).status}')
    time.sleep(15)
    db.session.expire_all()
    avisos = Notificacao.query.filter_by(destinatario_id=admin.id, tipo='nota_fiscal_erro').all()
    _, notas = api('GET', '/invoices', params={'payment': pag['id']})
    notas = notas.get('data') or []
    if st_fiscal == 200:
        resultado(len(notas) == 1, 'nf_agendada_uma_vez', f'notas={[n.get("status") for n in notas]}')
        resultado(not avisos, 'nf_sem_aviso_quando_agenda', f'avisos={len(avisos)}')
        time.sleep(60)
        db.session.expire_all()
        info('nf_eventos', sorted({e.tipo_evento for e in EventoWebhookAsaas.query.all()
                                   if e.tipo_evento.startswith('INVOICE_')}))
    else:
        resultado(not notas, 'nf_recusada_sem_nota', f'notas={len(notas)}')
        resultado(len(avisos) == 1 and pag['id'] in avisos[0].mensagem, 'nf_recusa_avisa_admin',
                  avisos[0].mensagem[:150] if avisos else 'nenhum aviso')


def e13_cortesia():
    """Cortesia com o Asaas de verdade: cancela o cartão, aguenta o
    SUBSCRIPTION_DELETED, bloqueia checkout/Pix e trata o checkout aberto
    antes da cortesia e pago depois."""
    from services.billing_service import CortesiaInvalidaError
    admin = novo_usuario('admin_cortesia', trial=False, admin=True)

    # 1) cartão em dia recebe cortesia
    u = novo_usuario('cortesia_cartao')
    BillingService.criar_assinatura_checkout(u, plano('aluno_fit'))
    st, corpo = cartao_via_api(u, CARTAO_OK, plano('aluno_fit'))
    sid = corpo.get('id')
    if not (st == 200 and esperar(lambda: assinatura(u).status == 'active')):
        resultado(False, 'cortesia_preparo_cartao', f'{st} status={assinatura(u).status}')
        return
    r = BillingService.conceder_cortesia(u, admin, motivo='teste sandbox')
    resultado(r['cobranca_cancelada'], 'cortesia_cancela_cobranca', str(r))
    st, corpo = api('GET', f'/subscriptions/{sid}')
    resultado(corpo.get('deleted') is True or st == 404, 'cortesia_apaga_recorrencia_no_asaas',
              f'{st} deleted={corpo.get("deleted")}')
    time.sleep(30)   # SUBSCRIPTION_DELETED chega
    a = assinatura(u)
    resultado(a.cortesia_vigente() and BillingService.usuario_tem_acesso_premium(u),
              'cortesia_sobrevive_ao_subscription_deleted', f'status={a.status} cancelado={a.cancelado_em}')
    for nome, func in (('checkout', BillingService.criar_assinatura_checkout),
                       ('pix', BillingService.criar_pagamento_pix_ativacao)):
        try:
            func(u, plano('aluno_fit'))
            resultado(False, f'cortesia_bloqueia_{nome}', 'gerou cobrança')
        except CortesiaInvalidaError:
            resultado(True, f'cortesia_bloqueia_{nome}', '')
    db.session.rollback()

    # 2) checkout aberto antes da cortesia e pago depois
    u2 = novo_usuario('cortesia_checkout')
    BillingService.criar_assinatura_checkout(u2, plano('aluno_fit'))
    BillingService.conceder_cortesia(u2, admin)
    st, corpo = cartao_via_api(u2, CARTAO_OK, plano('aluno_fit'))
    sid2 = corpo.get('id')
    ok = esperar(lambda: assinatura(u2).gateway_subscription_id == sid2 and assinatura(u2).cancelado_em is not None)
    a2 = assinatura(u2)
    _, corpo = api('GET', f'/subscriptions/{sid2}')
    resultado(ok and corpo.get('deleted') is True, 'cortesia_cancela_checkout_pago_depois',
              f'sub={a2.gateway_subscription_id} x {sid2} deleted={corpo.get("deleted")} status={a2.status}')
    dias = dias_ate(a2.periodo_atual_fim)
    resultado(dias is not None and 27 <= dias <= 31, 'cortesia_checkout_mes_pago_vale', f'dias={dias}')

    # 3) encerrar: vale de novo o que foi pago
    BillingService.revogar_cortesia(u, admin)
    a = assinatura(u)
    resultado(not a.cortesia_vigente() and BillingService.usuario_tem_acesso_premium(u),
              'cortesia_encerrada_mes_pago_continua', f'status={a.status} fim={a.periodo_atual_fim}')


def e11_saude_do_webhook():
    _, corpo = api('GET', '/webhooks')
    url = os.environ['APP_BASE_URL'].rstrip('/') + '/billing/webhook/asaas'
    for w in corpo.get('data') or []:
        if w.get('url') == url:
            info('webhook_estado', {k: w.get(k) for k in ('enabled', 'interrupted', 'penalizedRequestsCount')})
            resultado(not w.get('interrupted'), 'webhook_nao_interrompido', '')
    db.session.expire_all()
    eventos = EventoWebhookAsaas.query.all()
    info('eventos_recebidos', f'total={len(eventos)} maior_id={max((len(e.event_id) for e in eventos), default=0)} '
                              f'tipos={sorted({e.tipo_evento for e in eventos})}')


def rodar(nome, func, *args):
    log(f'===== {nome} =====')
    try:
        return func(*args)
    except Exception as e:
        resultado(False, nome, f'exceção: {e!r}')
        traceback.print_exc()
        db.session.rollback()
        return None


def main():
    escolhidas = {e.strip() for e in os.getenv('TESTE_SANDBOX_ETAPAS', '').split(',') if e.strip()}

    def quer(codigo):
        return not escolhidas or codigo in escolhidas

    with app.app_context():
        if not rodar('e00_preparar', e00_preparar):
            log('FIM|preparo falhou')
            return 1
        pix = rodar('e01_pix_pago', e01_pix_pago) if quer('e01') or quer('e02') else None
        if pix and quer('e02'):
            rodar('e02_pix_estorno_pedido_por_api', e02_pix_estorno_pedido_por_api, pix)
        if quer('e03'):
            rodar('e03_pix_abandonado_apagado', e03_pix_abandonado_apagado)
        cartao = rodar('e04_cartao_pago', e04_cartao_pago) if quer('e04') or quer('e05') else None
        if cartao and quer('e05'):
            rodar('e05_cartao_cancelado', e05_cartao_cancelado, cartao)
        for codigo, nome, func in (('e06', 'e06_cartao_recusado', e06_cartao_recusado),
                                   ('e07', 'e07_contestacao', e07_contestacao),
                                   ('e08', 'e08_dinheiro_desfeito', e08_dinheiro_desfeito),
                                   ('e09', 'e09_reconciliacao', e09_reconciliacao),
                                   ('e10', 'e10_troca_de_plano_professor', e10_troca_de_plano_professor),
                                   ('e12', 'e12_nota_fiscal', e12_nota_fiscal),
                                   ('e13', 'e13_cortesia', e13_cortesia)):
            if quer(codigo):
                rodar(nome, func)
        rodar('e11_saude_do_webhook', e11_saude_do_webhook)
    falhas = [r for r in RESULTADOS if not r[0]]
    log(f'FIM|{len(RESULTADOS) - len(falhas)} ok, {len(falhas)} falhas')
    for _, nome, detalhe in falhas:
        log(f'FALHOU|{nome}|{detalhe}')
    return 1 if falhas else 0


if __name__ == '__main__':
    sys.exit(main())
"""Rotas de cobrança/assinatura (Asaas)."""

import logging
import re
from datetime import timedelta

import requests
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_limiter.util import get_remote_address
from flask_login import current_user, login_required

from extensions import limiter
from models import db, Assinatura, Plano
from services.billing_service import BillingService, AssinaturaAtualizadaError, AssinaturaJaAtivaError, AssinaturaGatewaySumiuError, DadosCobrancaIncompletosError, NadaParaCancelarError, ConfirmacaoPagamentoIndisponivelError
from services.configuracao_service import ConfiguracaoService
from utils.decorators import tela_assinatura_ativa_required
from utils.format_utils import formatar_datahora_br
from utils.validators import corpo_json_objeto, validar_cep, validar_cpf_cnpj, validar_telefone_br

billing_bp = Blueprint('billing', __name__)
logger = logging.getLogger(__name__)


def _chave_rate_limit_webhook():
    """Separa o orçamento de quem tem o token certo (Asaas) do de quem não
    tem. Antes a chave era o IP -- que, atrás do proxy do Railway, é o do
    próprio proxy -- então requisições anônimas com token errado podiam
    esgotar os 120/min e fazer o Asaas receber 429 em eventos reais."""
    if BillingService._validar_token_webhook(request.headers.get('asaas-access-token', '')):
        return 'asaas-webhook-autenticado'
    return f'asaas-webhook-anonimo:{get_remote_address()}'


def _limite_webhook():
    """Quem tem o token (o Asaas) ganha um limite folgado: ao reativar uma
    fila pausada, o Asaas reenvia tudo o que acumulou em sequência, e um 429
    conta como falha -- 15 seguidas pausam a fila de novo. O limite apertado
    continua para quem não tem o token."""
    if _chave_rate_limit_webhook() == 'asaas-webhook-autenticado':
        return "3000 per minute"
    return "120 per minute"


@billing_bp.route('/webhook/asaas', methods=['POST'])
@limiter.limit(_limite_webhook, key_func=_chave_rate_limit_webhook)
def webhook_asaas():
    """Recebe eventos do Asaas. NUNCA exige login nem CSRF (ver
    csrf.exempt aplicado a esta view em routes/__init__.py) -- quem
    chama essa rota é o servidor do Asaas, não o navegador de um
    usuário logado. A autenticidade é garantida só pelo token no header
    'asaas-access-token', comparado em tempo constante -- ver
    BillingService._validar_token_webhook.
    """
    token_recebido = request.headers.get('asaas-access-token', '')
    if not BillingService._validar_token_webhook(token_recebido):
        logger.warning('Webhook Asaas com token inválido/ausente, rejeitado (IP %s)', request.remote_addr)
        return jsonify({'erro': 'token inválido'}), 401

    payload = corpo_json_objeto()
    try:
        ok = BillingService.processar_webhook(payload)
    except ConfirmacaoPagamentoIndisponivelError:
        # API do Asaas fora do ar/instável: 503 faz o Asaas reenviar o
        # evento depois, em vez de liberar acesso sem confirmação.
        logger.exception('Não foi possível confirmar o pagamento na API do Asaas; pedindo reenvio')
        return jsonify({'erro': 'confirmação indisponível'}), 503
    # Sempre 200 quando processado (mesmo se o evento não exigia ação
    # nenhuma) -- devolver erro faria o Asaas ficar reenviando o mesmo
    # evento à toa. Só payload malformado retorna 400.
    return jsonify({'ok': ok}), 200 if ok else 400


@billing_bp.route('/minha-assinatura')
@login_required
@tela_assinatura_ativa_required
def minha_assinatura():
    """Tela de status da assinatura do usuário logado -- uma cobrança
    só (aluno OU professor). Aluno vê trial/ativa/bloqueada do Plano
    Fit. Professor vê o mesmo tipo de status, mas o plano em jogo pode
    ser Fit (até 2 alunos), Pró ou Premium (conforme a quantidade de
    alunos), com o botão de assinar sempre oferecendo o plano certo
    pra situação atual dele."""
    if not (current_user.is_aluno() or current_user.is_professor()):
        return redirect(url_for('main.index'))

    assinatura = current_user.assinatura
    faltando = BillingService.campos_cobranca_faltando(current_user)
    contexto = dict(
        perfil='professor' if current_user.is_professor() else 'aluno',
        assinatura=assinatura,
        acesso_premium=assinatura.acesso_premium_ativo() if assinatura else False,
        cobranca_ativa=ConfiguracaoService.cobranca_ativa(),
        cobranca_falta=faltando,
    )

    if current_user.is_professor():
        contexto['total_alunos'] = BillingService.contar_alunos_ativos(current_user)
        contexto['plano_gestao_necessario'] = BillingService.plano_gestao_necessario(current_user)
        contexto['plano_oferecido'] = BillingService.plano_recomendado_professor(current_user)
        contexto['acesso_alunos_liberado'] = BillingService.professor_acesso_alunos_liberado(current_user)
        # Planos que o professor pode escolher (não só o recomendado
        # automaticamente) -- alimenta o seletor de plano na tela,
        # permitindo upgrade voluntário (ex: adiantar pro Premium) ou
        # trocar entre Pró/Premium quando ambos já cobririam a
        # quantidade atual de alunos.
        contexto['planos_disponiveis'] = BillingService.planos_disponiveis_professor(current_user)
        # Indicador "faltam N alunos pra próxima faixa" -- (None, 0)
        # quando já está na faixa mais alta (Premium).
        proxima_faixa, faltam = BillingService.proxima_faixa_professor(current_user)
        contexto['proxima_faixa'] = proxima_faixa
        contexto['alunos_faltam_proxima_faixa'] = faltam
    else:
        contexto['plano_oferecido'] = Plano.query.filter_by(codigo='aluno_fit', ativo=True).first()

    # Cortesia do admin: mostra até quando vale e esconde assinar/cancelar
    # (não há o que pagar -- ver BillingService.conceder_cortesia).
    contexto['cortesia'] = bool(assinatura and assinatura.cortesia_vigente())
    contexto['cortesia_ultimo_dia'] = None
    if contexto['cortesia']:
        contexto['plano_oferecido'] = None
        if assinatura.cortesia_ate:
            contexto['cortesia_ultimo_dia'] = formatar_datahora_br(
                Assinatura._aware(assinatura.cortesia_ate) - timedelta(seconds=1), '%d/%m/%Y')

    return render_template('billing/minha_assinatura.html', **contexto)


@billing_bp.route('/minha-assinatura/faturas')
@login_required
@tela_assinatura_ativa_required
def minhas_faturas():
    """Histórico de faturas (pagas/pendentes/vencidas) do usuário
    logado -- útil pro profissional que precisa de comprovante pra
    contabilidade. Só chama o Asaas nessa rota específica (não na tela
    principal de assinatura, que continua O(1) sem I/O externo -- ver
    services/billing_service.py)."""
    if not (current_user.is_aluno() or current_user.is_professor()):
        return redirect(url_for('main.index'))

    try:
        faturas = BillingService.listar_faturas(current_user)
    except (RuntimeError, requests.RequestException):
        logger.exception('Falha ao buscar faturas Asaas para usuário %s', current_user.id)
        flash('Não foi possível carregar o histórico de faturas agora. Tente novamente em instantes.', 'danger')
        faturas = []

    return render_template('billing/faturas.html', faturas=faturas)


@billing_bp.route('/api/minha-assinatura')
@login_required
@tela_assinatura_ativa_required
def api_minha_assinatura():
    """Mesma informação da tela acima, em JSON -- pra outras telas do
    front-end que precisam checar o status sem navegar pra cá (ex: um
    badge no menu)."""
    if not (current_user.is_aluno() or current_user.is_professor()):
        return redirect(url_for('main.index'))

    assinatura = current_user.assinatura
    resultado = {
        'status': assinatura.status if assinatura else 'sem_assinatura',
        'acesso_premium': assinatura.acesso_premium_ativo() if assinatura else False,
        'cortesia': bool(assinatura and assinatura.cortesia_vigente()),
        'trial_termina_em': (
            assinatura.trial_termina_em.isoformat()
            if assinatura and assinatura.trial_termina_em else None
        ),
    }
    if current_user.is_professor():
        plano_necessario = BillingService.plano_gestao_necessario(current_user)
        resultado['plano_gestao_necessario'] = plano_necessario.codigo if plano_necessario else None
        resultado['acesso_alunos_liberado'] = BillingService.professor_acesso_alunos_liberado(current_user)

    return jsonify(resultado)


def _dados_recusados(erro):
    """O que o Asaas respondeu ao recusar um dado da pessoa (erro 400), ou ''
    se o problema for outro, que ela não tem como corrigir. Se ele
    apontar o CPF/CNPJ ou o CEP, apaga o campo do cadastro para a tela pedir
    de novo: sem isso a pessoa ficava presa ao número errado."""
    if erro.response is None or erro.response.status_code != 400:
        return ''
    try:
        textos = [str(e.get('description') or '') for e in erro.response.json().get('errors') or []]
    except (ValueError, AttributeError, TypeError):
        return ''
    motivo = ' '.join(t for t in textos if t)[:200]
    if not re.search(r'cpf|cnpj|\bcep\b|telefone|celular|endere[cç]o|e-?mail|\bnome\b', motivo, re.I):
        return ''
    if re.search(r'\b(cpf|cnpj)', motivo, re.I):
        current_user.cpf_cnpj = None
    if re.search(r'\bcep\b', motivo, re.I):
        current_user.endereco_cep = None
    db.session.commit()
    return motivo


@billing_bp.route('/assinar', methods=['POST'])
@login_required
@tela_assinatura_ativa_required
@limiter.limit("10 per minute")
def assinar():
    """Inicia (ou reaproveita) o checkout hospedado do Asaas e
    redireciona o navegador pra lá -- protegido por CSRF normal (essa
    view não está na lista de exceção em routes/__init__.py, só o
    webhook está). Uma assinatura só por usuário: o plano oferecido é
    sempre o certo pra situação atual (Fit pro aluno; Fit, Pró ou
    Premium pro professor, conforme a quantidade de alunos -- ver
    BillingService.plano_recomendado_professor).

    Pede CPF/CNPJ, telefone, CEP e número do endereço antes de tentar o
    checkout -- todos exigidos pelo Asaas pra gerar cobrança de cartão
    recorrente de verdade (confirmado pela própria API, não é chute):
    Receita Federal exige documento; endereço/telefone são exigidos
    especificamente pro checkout RECURRENT+CREDIT_CARD. Nunca pedimos
    isso no cadastro pra não criar fricção -- só na primeira vez que
    tenta assinar; depois fica salvo no usuário."""
    if not ConfiguracaoService.cobranca_ativa():
        # Modo grátis de lançamento (ver ConfiguracaoService) -- não
        # faz sentido nenhum acionar o Asaas pra gerar uma cobrança
        # que ninguém precisa pagar agora.
        flash('O app está gratuito no momento, nenhuma assinatura é necessária.', 'info')
        return redirect(url_for('billing.minha_assinatura'))

    if current_user.assinatura is not None and current_user.assinatura.cortesia_vigente():
        flash('Você tem uma cortesia ativa: não há nada para pagar enquanto ela valer.', 'info')
        return redirect(url_for('billing.minha_assinatura'))

    campos_faltando = BillingService.campos_cobranca_faltando(current_user)
    if campos_faltando:
        cpf_cnpj = validar_cpf_cnpj(request.form.get('cpf_cnpj', '')) if 'cpf_cnpj' in campos_faltando else current_user.cpf_cnpj
        telefone = validar_telefone_br(request.form.get('telefone', '')) if 'telefone' in campos_faltando else current_user.telefone
        cep = validar_cep(request.form.get('endereco_cep', '')) if 'endereco_cep' in campos_faltando else current_user.endereco_cep
        numero = request.form.get('endereco_numero', '').strip()[:20] if 'endereco_numero' in campos_faltando else current_user.endereco_numero

        errados = [nome for nome, valor in (('CPF/CNPJ', cpf_cnpj), ('telefone com DDD', telefone),
                                            ('CEP', cep), ('número do endereço', numero)) if not valor]
        if errados:
            flash(f'Confira: {", ".join(errados)}. São exigidos para gerar a cobrança.', 'warning')
            return redirect(url_for('billing.minha_assinatura'))

        current_user.cpf_cnpj = cpf_cnpj
        current_user.telefone = telefone
        current_user.endereco_cep = cep
        current_user.endereco_numero = numero
        db.session.commit()

    if current_user.is_aluno():
        plano = Plano.query.filter_by(codigo='aluno_fit', ativo=True).first()
    elif current_user.is_professor():
        # Se o professor escolheu um plano específico no seletor (ex:
        # adiantar pro Premium por vontade própria), respeita a
        # escolha -- mas só entre as opções que planos_disponiveis_professor
        # realmente permite pra ele agora (nunca abaixo do piso exigido
        # pela quantidade atual de alunos). Sem escolha explícita (ou
        # escolha inválida/manipulada), cai no comportamento automático
        # de sempre, oferecendo o plano recomendado.
        plano_codigo_escolhido = request.form.get('plano_codigo', '').strip()
        plano = None
        if plano_codigo_escolhido:
            disponiveis = BillingService.planos_disponiveis_professor(current_user)
            plano = next((p for p in disponiveis if p.codigo == plano_codigo_escolhido), None)
            if plano is None:
                flash('Plano selecionado não está disponível para sua quantidade atual de alunos.', 'warning')
                return redirect(url_for('billing.minha_assinatura'))
        else:
            plano = BillingService.plano_recomendado_professor(current_user)
    else:
        return redirect(url_for('main.index'))

    if plano is None:
        logger.error('Nenhum plano encontrado/ativo pra oferecer ao usuário %s -- checar seed de planos', current_user.id)
        flash('Não foi possível iniciar a assinatura agora. Tente novamente em instantes.', 'danger')
        return redirect(url_for('billing.minha_assinatura'))

    # forma_pagamento: 'cartao' (padrão, checkout hospedado com
    # cobrança recorrente automática) ou 'pix' (pagamento avulso que
    # ativa o plano por ~1 mês, sem débito automático -- ver
    # BillingService.criar_pagamento_pix_ativacao). Sempre validado
    # contra valores conhecidos -- nunca repassa direto o que veio do
    # form pra Asaas.
    forma_pagamento = request.form.get('forma_pagamento', 'cartao').strip()
    if forma_pagamento not in ('cartao', 'pix'):
        forma_pagamento = 'cartao'

    try:
        if forma_pagamento == 'pix':
            checkout_url = BillingService.criar_pagamento_pix_ativacao(current_user, plano)
        else:
            checkout_url = BillingService.criar_assinatura_checkout(current_user, plano)
    except AssinaturaAtualizadaError as e:
        # Usuário mudou de plano enquanto já estava ativo (ex: professor
        # cresceu de Pró pra Premium, ou escolheu voluntariamente upgrade/
        # downgrade) -- atualizamos o valor da MESMA assinatura no Asaas,
        # nunca criamos uma segunda cobrança nem cobramos diferença
        # pró-rata: o valor novo só entra na fatura seguinte (decisão do
        # usuário, tanto pra upgrade quanto downgrade voluntários).
        flash(f'Plano atualizado para {e.plano.nome} -- o novo valor entra a partir da sua próxima fatura, nenhuma cobrança foi feita agora.', 'success')
        return redirect(url_for('billing.minha_assinatura'))
    except AssinaturaGatewaySumiuError:
        # A assinatura antiga sumiu do gateway de pagamento (não existe
        # mais no Asaas) -- já limpamos a referência local, então
        # tentar de novo agora vai criar um checkout novo do zero, em
        # vez de repetir o mesmo erro.
        flash('Não encontramos sua assinatura anterior no sistema de pagamento. Clique em assinar novamente para gerar um novo checkout.', 'warning')
        return redirect(url_for('billing.minha_assinatura'))
    except AssinaturaJaAtivaError:
        # Duplo clique, aba duplicada, ou usuário não percebeu que já
        # está em dia -- nunca cria uma segunda cobrança pro mesmo
        # plano. Mensagem tranquilizadora, não é um erro de verdade.
        flash('Você já tem uma assinatura ativa desse plano -- nenhuma cobrança nova foi criada.', 'info')
        return redirect(url_for('billing.minha_assinatura'))
    except DadosCobrancaIncompletosError:
        # Não deveria acontecer (já validamos acima), mas cobre
        # qualquer chamada futura a este método vinda de outro lugar.
        flash('Preencha CPF/CNPJ, telefone, CEP e número do endereço para continuar.', 'warning')
        return redirect(url_for('billing.minha_assinatura'))
    except RuntimeError:
        # ASAAS_API_KEY não configurada -- erro de operação, não do
        # usuário. Já logado dentro de BillingService.
        flash('Cobrança ainda não está disponível. Tente novamente mais tarde.', 'danger')
        return redirect(url_for('billing.minha_assinatura'))
    except requests.RequestException as e:
        logger.exception('Falha ao criar checkout Asaas para usuário %s', current_user.id)
        motivo = _dados_recusados(e)
        if motivo:
            flash(f'O sistema de pagamento não aceitou os dados: {motivo} Corrija e tente de novo.', 'danger')
            return redirect(url_for('billing.minha_assinatura'))
        flash('Não foi possível conectar ao sistema de pagamento agora. Tente novamente.', 'danger')
        return redirect(url_for('billing.minha_assinatura'))

    if not checkout_url:
        logger.error('Asaas não retornou URL de checkout para usuário %s', current_user.id)
        flash('Não foi possível gerar o link de pagamento. Tente novamente.', 'danger')
        return redirect(url_for('billing.minha_assinatura'))

    return redirect(checkout_url)


@billing_bp.route('/cancelar', methods=['POST'])
@login_required
@limiter.limit("10 per minute")
def cancelar():
    """Cancela a assinatura do usuário logado -- protegido por CSRF
    normal, e o template já pede confirmação via diálogo do navegador
    antes de enviar o form (ver templates/billing/minha_assinatura.html).

    Deliberadamente SEM @tela_assinatura_ativa_required -- mesmo com a
    tela escondida (ver ConfiguracaoService.tela_assinatura_ativa),
    cancelar nunca deve ficar bloqueado: seria prender alguém numa
    assinatura paga sem forma de sair pela própria tela. Na prática,
    com a tela de "Minha Assinatura" escondida não existe botão que
    chegue aqui, então isso só importa se as duas flags forem mexidas
    de forma inconsistente.

    NÃO revoga o acesso premium imediatamente: o acesso continua até o
    fim do período já pago (nextDueDate lido do Asaas antes de
    cancelar a recorrência) -- só é revogado na hora se esse prazo não
    puder ser confirmado no Asaas. Ver BillingService.cancelar_assinatura
    pra a lógica completa."""
    try:
        BillingService.cancelar_assinatura(current_user)
    except NadaParaCancelarError:
        flash('Você não tem nenhuma assinatura ativa para cancelar.', 'info')
        return redirect(url_for('billing.minha_assinatura'))
    except RuntimeError:
        flash('Cobrança ainda não está disponível. Tente novamente mais tarde.', 'danger')
        return redirect(url_for('billing.minha_assinatura'))
    except requests.RequestException:
        logger.exception('Falha ao cancelar assinatura no Asaas para usuário %s', current_user.id)
        flash('Não foi possível cancelar agora. Tente novamente em instantes.', 'danger')
        return redirect(url_for('billing.minha_assinatura'))

    flash('Assinatura cancelada. Você não será cobrado novamente.', 'info')
    return redirect(url_for('billing.minha_assinatura'))
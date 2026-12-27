"""Serviço de cobrança/assinaturas (Asaas).

Cada usuário (aluno ou professor) tem NO MÁXIMO uma linha em
`assinaturas` -- nunca duas. O mesmo registro que hoje representa "sem
plano pago" pode depois passar a representar Plano Fit, Pró ou Premium,
conforme o que o usuário assina; um professor nunca paga duas cobranças
simultâneas.

Duas responsabilidades bem separadas de propósito:

1. Cálculo de acesso/tier -- sempre lendo o estado JÁ sincronizado no
   banco (tabela assinaturas), nunca chamando a API do Asaas a cada
   requisição. É o que os decorators e as rotas do dia a dia usam
   (rápido, O(1) via FK única em usuario_id, sem I/O externo).

2. Sincronização com o gateway -- criação de cliente/assinatura no
   Asaas e processamento de webhooks. É o único lugar que fala HTTP
   com o Asaas e o único lugar autorizado a escrever status='active'
   no banco -- nunca a partir de uma resposta direta ao navegador do
   usuário (isso seria falsificável por qualquer um que soubesse a URL).
"""

import calendar
import hashlib
import hmac
import logging
import re
from datetime import datetime, timedelta, timezone

import requests
from flask import current_app, g
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from models import db, AlunoProfessor, Assinatura, EventoWebhookAsaas, PagamentoRecebido, Plano, User
from services.analytics_service import AnalyticsService
from utils.format_utils import FUSO_BRASIL, formatar_datahora_br
from utils.validators import validar_cep, validar_cpf_cnpj, validar_telefone_br

logger = logging.getLogger(__name__)

TRIAL_DIAS = 30
CARENCIA_DIAS_PADRAO = 3
CARENCIA_DIAS_PROFESSOR_GESTAO = 15

# Régua de notificação in-app de plano vencido (ver
# BillingService.notificar_vencimentos_pendentes): dias fixos (desde
# vencido_em) em que sempre notifica -- diário nos 3 primeiros dias, e
# depois a cada 3 dias por mais 15 dias (6, 9, 12, 15, 18). Depois do
# último dia dessa lista, passa a notificar a cada
# DIAS_NOTIFICACAO_VENCIMENTO_INTERVALO_FINAL dias, indefinidamente
# (enquanto continuar sem regularizar).
DIAS_NOTIFICACAO_VENCIMENTO_FIXOS = (1, 2, 3, 6, 9, 12, 15, 18)
DIAS_NOTIFICACAO_VENCIMENTO_INTERVALO_FINAL = 10

# Intervalo mínimo entre lembretes de "tier desatualizado" (professor
# com mais alunos do que o plano de gestão atual cobre) -- ver
# BillingService.notificar_professores_tier_desatualizado. Menos
# urgente que vencimento (o professor não perde acesso por isso, só
# não consegue cadastrar/aprovar MAIS alunos), por isso um intervalo
# fixo simples em vez de uma régua crescente.
INTERVALO_NOTIFICACAO_TIER_DIAS = 7
LIMITE_ALUNOS_GRATIS = 2
REQUEST_TIMEOUT_SECONDS = 10

PLANOS_GESTAO_PROFESSOR = ('professor_pro', 'professor_premium')
# Quantos dias antes do fim da cortesia sai o aviso (notificar_fim_cortesias).
DIAS_AVISO_FIM_CORTESIA = 7
ORDEM_PLANOS_GESTAO = {'professor_pro': 1, 'professor_premium': 2}

# Pix não gera cobrança recorrente automática (ver
# criar_pagamento_pix_ativacao) -- cada pagamento confirmado ativa o
# plano por ~1 mês. DIAS_ATIVACAO_PIX existe só como valor de
# fallback; o padrão é usar _proximo_vencimento_mensal (mesmo dia do
# mês seguinte, com fallback pro último dia quando o mês seguinte for
# mais curto), não um número fixo de dias -- ver essa função.
DIAS_ATIVACAO_PIX_FALLBACK = 30

ASAAS_BASE_URL_SANDBOX = "https://sandbox.asaas.com/api/v3"
ASAAS_BASE_URL_PRODUCAO = "https://api.asaas.com/v3"

# Dados fiscais fixos usados ao agendar a NFS-e de cada pagamento
# confirmado (ver _agendar_nota_fiscal). Espelham o que já está
# cadastrado em Notas Fiscais > Configurações > Serviços no painel da
# Asaas (NBS 1.1103.22.00 -- item 01.05 da LC 116/2003, licenciamento
# de uso de programas de computador -- CST 000 / cClassTrib 000001 /
# indicador de operação 100501, alíquota ISS 0% por a conta ser MEI).
# Mudar aqui exige mudar também no painel da Asaas, e vice-versa --
# não há sincronização automática entre os dois.
# CODIGO_SERVICO_MUNICIPAL_NFSE é o código de serviço da PREFEITURA de
# Jaraguá do Sul/SC (não o NBS, nem o Código de Tributação Nacional --
# são tabelas independentes, sem fórmula de conversão entre elas).
# '01.05.01' é o valor CONFIRMADO em produção: foi testado e a nota foi
# autorizada (informado pelo responsável pelo projeto). Valores já
# rejeitados estão listados no histórico dentro de
# _agendar_nota_fiscal. Se um dia a prefeitura mudar a tabela e o
# Asaas voltar a recusar o código, o valor certo só sai de alguém com
# login em nfse.gov.br (ou no sistema da prefeitura) buscando o serviço
# por descrição.
CODIGO_SERVICO_MUNICIPAL_NFSE = '01.05.01'
DESCRICAO_SERVICO_NFSE = (
    'Licenciamento de uso de aplicativo de gestão e acompanhamento '
    'de treinos físicos (SaaS), disponibilizado por assinatura mensal.'
)

# Ver o aviso completo dentro de _agendar_nota_fiscal. True = emissão
# automática pausada (só loga, não chama a Asaas). Fica False com o
# código de serviço atual confirmado; virar True se o código voltar a
# ser recusado, até ele ser reconfirmado contra o sistema da prefeitura.
PAUSAR_EMISSAO_AUTOMATICA_NFSE = False


def _data_competencia_nfse(agora: datetime | None = None) -> str:
    """Data (YYYY-MM-DD) usada como effectiveDate/competência da NFS-e,
    no fuso America/Sao_Paulo -- o mesmo da empresa (Jaraguá do Sul/SC).

    O servidor roda em UTC: usar a data UTC fazia um pagamento
    confirmado depois das 21h (horário de Brasília) ser datado no dia
    SEGUINTE e, no último dia do mês, cair na competência do mês
    seguinte. `agora` só existe pra teste; sem fuso é tratado como UTC."""
    agora = agora or datetime.now(timezone.utc)
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=timezone.utc)
    return agora.astimezone(FUSO_BRASIL).strftime('%Y-%m-%d')


def _proximo_vencimento_mensal(referencia: datetime) -> datetime:
    """"Mesmo dia do mês seguinte" -- usado pra calcular até quando um
    pagamento Pix confirmado mantém o plano ativo (ver
    criar_pagamento_pix_ativacao e _aplicar_evento). Quando o mês
    seguinte é mais curto e não tem esse dia (ex: dia 31 -> não existe
    31 de fevereiro), cai pro último dia daquele mês -- nunca estoura
    pro mês depois disso."""
    ano = referencia.year + (referencia.month // 12)
    mes = referencia.month % 12 + 1
    ultimo_dia_mes_seguinte = calendar.monthrange(ano, mes)[1]
    dia = min(referencia.day, ultimo_dia_mes_seguinte)
    return referencia.replace(year=ano, month=mes, day=dia)


# Eventos do Asaas que realmente importam pro nosso ciclo de vida.
# Lista completa de eventos: https://docs.asaas.com/docs/webhook-events
# -- conferir contra a documentação atual antes de ativar em produção,
# pois nomes de evento podem mudar entre versões da API.
EVENTOS_CONFIRMACAO_PAGAMENTO = ('PAYMENT_CONFIRMED', 'PAYMENT_RECEIVED')
EVENTOS_ATRASO = ('PAYMENT_OVERDUE',)
# PAYMENT_CHARGEBACK_REQUESTED: o titular contestou a cobrança no banco emissor
# do cartão -- trata como estorno (corta o acesso). Para o Asaas enviar esse
# evento, ele precisa estar marcado na configuração do webhook no painel.
# PAYMENT_RECEIVED_IN_CASH_UNDONE: alguém desfez no painel um "recebido em
# dinheiro" -- o pagamento que liberou o acesso deixou de existir.
EVENTOS_CANCELAMENTO = (
    'PAYMENT_DELETED', 'PAYMENT_REFUNDED', 'PAYMENT_CHARGEBACK_REQUESTED', 'SUBSCRIPTION_DELETED',
    'PAYMENT_RECEIVED_IN_CASH_UNDONE',
)
# Marca (em eventos_webhook_asaas) de que uma cobrança foi contestada e
# cortou o acesso: se o lojista ganhar a disputa, o Asaas manda
# PAYMENT_CONFIRMED/RECEIVED da MESMA cobrança -- sem a marca, isso parecia
# um reenvio e era ignorado (a pessoa ficava cancelada com o dinheiro de volta).
TIPO_MARCA_CONTESTACAO = 'MARCA_CONTESTACAO'
# Mesma marca, para quem já tinha pedido o cancelamento antes da contestação:
# se o lojista ganhar, o cancelamento continua valendo.
TIPO_MARCA_CONTESTACAO_COM_CANCELAMENTO = 'MARCA_CONTESTACAO_COM_CANCELAMENTO'


def _id_marca_contestacao(payment_id: str) -> str:
    return f'contestacao:{payment_id}'[:80]


# externalReference das cobranças Pix: "<assinatura_id>:plano:<plano_id>" --
# o plano escolhido viaja com a cobrança e volta no webhook (e na reconsulta à
# API), em vez de ser adivinhado pelo valor pago. Cobranças antigas trazem só
# "<assinatura_id>"; o checkout de cartão não propaga o campo.
_RE_REFERENCIA_EXTERNA = re.compile(r'^(\d+)(?::plano:(\d+))?$')


def montar_referencia_externa(assinatura_id: int, plano_id: int | None = None) -> str:
    return f'{assinatura_id}:plano:{plano_id}' if plano_id else str(assinatura_id)


def ler_referencia_externa(referencia) -> tuple[int | None, int | None]:
    """(assinatura_id, plano_id) de um externalReference nosso; (None, None)
    se vier vazio ou fora do formato."""
    casou = _RE_REFERENCIA_EXTERNA.match(referencia.strip()) if isinstance(referencia, str) else None
    if not casou:
        return None, None
    return int(casou.group(1)), (int(casou.group(2)) if casou.group(2) else None)


def _texto(valor):
    """Normaliza identificadores vindos do webhook: texto não vazio ou
    inteiro viram str; qualquer outra coisa (dict, lista, None) vira None."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, str) and valor.strip():
        return valor.strip()
    return None


class ConfirmacaoPagamentoIndisponivelError(Exception):
    """Levantada quando não foi possível consultar o pagamento na API do
    Asaas para confirmar um evento de pagamento. A rota do webhook
    responde 503 nesse caso, e o Asaas reenvia o evento depois -- melhor
    atrasar a liberação do que liberar acesso sem confirmação."""


STATUS_PAGAMENTO_CONFIRMADO = ('CONFIRMED', 'RECEIVED', 'RECEIVED_IN_CASH')


class DadosCobrancaIncompletosError(Exception):
    """Levantada por criar_assinatura_checkout quando falta algum dado
    obrigatório pro Asaas gerar a cobrança -- CPF/CNPJ, telefone, CEP
    ou número do endereço. `campos` traz os nomes que faltam (mesmos
    nomes dos campos do User: cpf_cnpj, telefone, endereco_cep,
    endereco_numero), pra rota que chama pedir só o que falta em vez
    de tratar como falha de rede genérica."""
    def __init__(self, campos):
        self.campos = campos
        super().__init__(f'Dados de cobrança incompletos: {", ".join(campos)}')


# Nome antigo mantido como alias -- CpfCnpjNecessarioError virou um
# caso específico de DadosCobrancaIncompletosError quando descobrimos
# que CPF/CNPJ sozinho não bastava (telefone/CEP/número também são
# exigidos pelo Asaas pra checkout de cartão recorrente).
CpfCnpjNecessarioError = DadosCobrancaIncompletosError


class AssinaturaJaAtivaError(Exception):
    """Levantada por criar_assinatura_checkout quando o usuário já tem
    uma assinatura ATIVA para o mesmo plano que está tentando assinar
    de novo -- evita criar uma segunda cobrança recorrente pro mesmo
    cliente por duplo clique, aba duplicada, ou clicar em "Assinar"
    sem perceber que já está em dia."""
    def __init__(self, plano):
        self.plano = plano
        super().__init__(f'Já existe assinatura ativa do plano {plano.codigo}')


class NadaParaCancelarError(Exception):
    """Levantada por cancelar_assinatura quando o usuário não tem
    nenhuma assinatura com gateway_subscription_id pra cancelar (nunca
    assinou, ou já está cancelada)."""
    pass


class AssinaturaAtualizadaError(Exception):
    """Não é um erro de verdade -- sinaliza que criar_assinatura_checkout
    atualizou o VALOR de uma assinatura já ativa em vez de criar um
    checkout novo (usuário mudou de plano, ex: professor que cresceu de
    Pró pra Premium). Quem chama deve tratar como sucesso e mostrar uma
    mensagem de confirmação, não redirecionar pra um link de checkout."""
    def __init__(self, plano):
        self.plano = plano
        super().__init__(f'Assinatura atualizada para o plano {plano.codigo}, sem checkout novo')


# Data de fim além disso é ano digitado errado (2206 no lugar de 2026).
CORTESIA_MAX_ANOS = 5


class CortesiaInvalidaError(Exception):
    """Pedido de cortesia que não pode ser atendido (data no passado,
    conta que não é de aluno/professor, revogar quem não tem cortesia).
    A mensagem vai direto para o admin."""


class AssinaturaGatewaySumiuError(Exception):
    """Levantada por atualizar_valor_assinatura quando o Asaas responde
    404 pra subscription salva (ex: id de sandbox sobrevivendo depois
    da virada pra produção, ou removida manualmente no painel) -- a
    mesma situação que _obter_ou_criar_cliente_asaas já trata pro
    cliente, mas aqui não dá pra "recriar" uma assinatura recorrente:
    quem chama precisa pedir pro usuário tentar de novo, dessa vez
    criando um checkout novo do zero (gateway_subscription_id já foi
    limpo, então a próxima tentativa não cai mais nesse mesmo caminho).
    """
    def __init__(self, plano):
        self.plano = plano
        super().__init__('Assinatura não encontrada mais no gateway de pagamento')


class BillingService:

    @staticmethod
    def campos_cobranca_faltando(usuario: User) -> list[str]:
        """Lista os campos que o Asaas exige pra gerar uma cobrança e que
        estão vazios OU errados no cadastro (CPF com dígito trocado,
        telefone sem DDD): cpf_cnpj, telefone, endereco_cep,
        endereco_numero. Lista vazia = pode prosseguir pro checkout."""
        campos = []
        if not validar_cpf_cnpj(usuario.cpf_cnpj):
            campos.append('cpf_cnpj')
        if not validar_telefone_br(usuario.telefone):
            campos.append('telefone')
        if not validar_cep(usuario.endereco_cep):
            campos.append('endereco_cep')
        if not usuario.endereco_numero:
            campos.append('endereco_numero')
        return campos

    # ================================================================
    # Acesso / tier -- só lê o banco local, sem chamar o gateway
    # ================================================================

    @staticmethod
    def iniciar_trial(usuario: User, commit: bool = True) -> Assinatura:
        """Cria a Assinatura em estado 'trialing' -- vale pra aluno E
        professor (ambos podem treinar por conta própria e usar
        Estatísticas/FitBot). Chamar uma única vez, no fluxo de
        registro (idealmente na mesma transação que cria o User) --
        idempotente por segurança (se já existir, só retorna a
        existente sem duplicar).

        O trial dá acesso a Estatísticas/FitBot, mas NÃO permite ao
        professor gerenciar mais de 2 alunos -- isso sempre exige
        assinatura ATIVA e paga do Pró/Premium (ver pode_cadastrar_aluno).

        commit=False apenas adiciona a Assinatura à sessão sem
        confirmar a transação -- usado pelo cadastro (routes/
        auth_routes.py:register), que precisa que User + Assinatura +
        aceite LGPD sejam confirmados juntos, num commit único."""
        if usuario.assinatura is not None:
            return usuario.assinatura

        assinatura = Assinatura(
            usuario_id=usuario.id,
            status='trialing',
            trial_termina_em=datetime.now(timezone.utc) + timedelta(days=TRIAL_DIAS),
        )
        db.session.add(assinatura)
        if commit:
            db.session.commit()
        logger.info('Trial de %s dias iniciado para usuário %s', TRIAL_DIAS, usuario.id)
        return assinatura

    @staticmethod
    def usuario_tem_acesso_premium(usuario: User) -> bool:
        """Único ponto de verdade para gatear Estatísticas/FitBot --
        vale pra aluno e professor por igual, e não importa qual plano
        está associado (Fit, Pró ou Premium todos liberam essas telas
        enquanto a assinatura estiver com status válido). A exceção de
        admin fica a cargo de quem chama, não daqui.

        Se a cobrança estiver desativada globalmente (modo grátis de
        lançamento -- ver ConfiguracaoService), libera geral sem olhar
        pra assinatura nenhuma."""
        from services.configuracao_service import ConfiguracaoService
        if not ConfiguracaoService.cobranca_ativa():
            return True
        assinatura = usuario.assinatura
        if assinatura is None:
            return False
        return assinatura.acesso_premium_ativo()

    @staticmethod
    def contar_alunos_ativos(professor: User) -> int:
        """Quantidade de alunos ativos vinculados ao professor."""
        ja_contados = getattr(professor, '_alunos_ativos_lidos', None)  # só em listar_contas
        if ja_contados is not None:
            return ja_contados
        return AlunoProfessor.query.filter_by(
            professor_id=professor.id, ativo=True
        ).count()

    @staticmethod
    def _plano_gestao_para_total(total_alunos: int) -> Plano | None:
        """Qual Plano de gestão (Pró/Premium) é exigido pra um professor
        com essa quantidade de alunos ativos. None quando a faixa
        gratuita (até 2 alunos) já cobre."""
        if total_alunos <= LIMITE_ALUNOS_GRATIS:
            return None
        return (
            Plano.query
            .filter(
                Plano.tipo_usuario == 'professor',
                Plano.ativo.is_(True),
                Plano.min_alunos <= total_alunos,
                db.or_(Plano.max_alunos.is_(None), Plano.max_alunos >= total_alunos),
            )
            .first()
        )

    @staticmethod
    def plano_gestao_necessario(professor: User) -> Plano | None:
        """Plano de gestão (Pró/Premium) exigido pela quantidade ATUAL
        de alunos ativos do professor. None = ainda na faixa gratuita
        (até 2 alunos), sem exigência de plano pago pra continuar
        gerenciando os alunos que já tem."""
        return BillingService._plano_gestao_para_total(BillingService.contar_alunos_ativos(professor))

    @staticmethod
    def plano_recomendado_professor(professor: User) -> Plano | None:
        """O plano que o botão "Assinar" do professor deve oferecer:
        Pró/Premium se a quantidade de alunos já exigir, senão o Plano
        Fit (mesma cobrança do aluno -- só destrava Estatísticas/
        FitBot, não muda nada sobre gestão de alunos)."""
        necessario = BillingService.plano_gestao_necessario(professor)
        if necessario is not None:
            return necessario
        return Plano.query.filter_by(codigo='aluno_fit', ativo=True).first()

    @staticmethod
    def planos_disponiveis_professor(professor: User) -> list[Plano]:
        """Planos que o professor pode ESCOLHER assinar (upgrade
        voluntário incluído, não só o mínimo automático). O piso é
        sempre plano_gestao_necessario -- nunca oferece um plano
        abaixo do que a quantidade atual de alunos já exige, pra não
        deixar o professor se auto-rebaixar pra um plano que não cobre
        os alunos que já tem. Acima do piso, todas as faixas de
        professor (Pró/Premium) entram, na ordem Fit -> Pró -> Premium
        -- ex: um professor com 1 aluno (piso = nenhum) pode escolher
        adiantar pro Pró ou Premium se quiser margem de crescimento;
        um professor com 5 alunos (piso = Pró) só pode escolher entre
        Pró e Premium, nunca Fit."""
        necessario = BillingService.plano_gestao_necessario(professor)
        piso = ORDEM_PLANOS_GESTAO.get(necessario.codigo, 0) if necessario else 0

        planos = []
        if piso == 0:
            fit = Plano.query.filter_by(codigo='aluno_fit', ativo=True).first()
            if fit is not None:
                planos.append(fit)
        for codigo in PLANOS_GESTAO_PROFESSOR:
            if ORDEM_PLANOS_GESTAO.get(codigo, 0) >= piso:
                plano = Plano.query.filter_by(codigo=codigo, ativo=True).first()
                if plano is not None:
                    planos.append(plano)
        return planos

    @staticmethod
    def proxima_faixa_professor(professor: User) -> tuple[Plano | None, int]:
        """Pra alimentar o indicador "faltam N alunos pra próxima
        faixa" na tela de assinatura. Retorna (None, 0) quando o
        professor já está na faixa mais alta (Premium) -- não há
        próxima faixa a mostrar. Baseado na faixa ATUAL pela contagem
        de alunos (não pelo plano contratado), então funciona mesmo
        pra quem ainda não assinou nada."""
        total = BillingService.contar_alunos_ativos(professor)
        atual = BillingService._plano_gestao_para_total(total)
        ordem_atual = ORDEM_PLANOS_GESTAO.get(atual.codigo, 0) if atual else 0

        proximo = (
            Plano.query
            .filter(
                Plano.tipo_usuario == 'professor',
                Plano.ativo.is_(True),
                Plano.codigo.in_(PLANOS_GESTAO_PROFESSOR),
                Plano.min_alunos > total,
            )
            .order_by(Plano.min_alunos.asc())
            .first()
        )
        if proximo is None or ORDEM_PLANOS_GESTAO.get(proximo.codigo, 0) <= ordem_atual:
            # Não deveria filtrar nada aqui de fato (min_alunos > total
            # já garante que é uma faixa acima), a checagem de ordem é
            # só uma trava extra contra inconsistência de dados na
            # tabela planos (ex: min_alunos cadastrado fora de ordem).
            if proximo is None:
                return None, 0
        faltam = proximo.min_alunos - total
        return proximo, max(faltam, 0)

    @staticmethod
    def pode_cadastrar_aluno(professor: User) -> tuple[bool, str | None]:
        """Confere ANTES de vincular um novo aluno se o professor pode
        fazer isso agora. Até 2 alunos é sempre livre; passar disso
        exige assinatura ATIVA (paga) do Plano Pró/Premium que já cubra
        o novo total -- trial e Plano Fit NÃO contam pra isso (eles só
        liberam Estatísticas/FitBot, não gestão de mais alunos).

        Retorna (True, None) se pode, ou (False, mensagem) explicando
        pra qual plano o professor precisa fazer upgrade.

        Se a cobrança estiver desativada globalmente (modo grátis de
        lançamento -- ver ConfiguracaoService), libera geral, sem
        limite de alunos."""
        from services.configuracao_service import ConfiguracaoService
        if not ConfiguracaoService.cobranca_ativa():
            return True, None

        novo_total = BillingService.contar_alunos_ativos(professor) + 1
        if novo_total <= LIMITE_ALUNOS_GRATIS:
            return True, None

        assinatura_cortesia = professor.assinatura
        if assinatura_cortesia is not None and assinatura_cortesia.cortesia_vigente():
            # Cortesia do admin: vale como Premium pago (limite do Premium).
            premium = BillingService._plano_da_cortesia(professor)
            if premium is None or premium.max_alunos is None or novo_total <= premium.max_alunos:
                return True, None
            return False, 'Limite de alunos da sua cortesia atingido. Fale com o suporte para ampliar.'

        plano_necessario = BillingService._plano_gestao_para_total(novo_total)
        if plano_necessario is None:
            # Nenhum plano ativo cobre esse total (plano desativado no
            # admin, ou faixa acima do maior plano). Antes estourava
            # AttributeError (500) ao montar a mensagem.
            logger.error('Nenhum plano de gestão ativo cobre %s alunos (professor %s)',
                         novo_total, professor.id)
            return False, 'Limite de alunos atingido. Fale com o suporte para ampliar seu plano.'
        assinatura = professor.assinatura
        plano_atual_codigo = None
        if assinatura is not None and assinatura.status == 'active' and assinatura.plano is not None:
            plano_atual_codigo = assinatura.plano.codigo

        if plano_atual_codigo and ORDEM_PLANOS_GESTAO.get(plano_atual_codigo, 0) >= ORDEM_PLANOS_GESTAO.get(plano_necessario.codigo, 0):
            return True, None

        return False, f'Para cadastrar mais alunos, faça upgrade para o {plano_necessario.nome}.'

    @staticmethod
    def limite_alunos_info(professor: User) -> dict:
        """Pr5: o que o botão "Novo aluno" mostra -- {'total', 'limite'
        (None = sem limite), 'pode_cadastrar', 'mensagem'}. O limite é o
        que cobre o professor hoje: a faixa grátis (até 2) ou o máximo do
        Plano Pró/Premium ativo. pode_cadastrar/mensagem vêm de
        pode_cadastrar_aluno, a mesma regra que barra o cadastro."""
        from services.configuracao_service import ConfiguracaoService
        total = BillingService.contar_alunos_ativos(professor)
        if professor.is_admin or not ConfiguracaoService.cobranca_ativa():
            return {'total': total, 'limite': None, 'pode_cadastrar': True, 'mensagem': None}
        pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
        limite = LIMITE_ALUNOS_GRATIS
        assinatura = professor.assinatura
        if assinatura is not None and assinatura.cortesia_vigente():
            premium = BillingService._plano_da_cortesia(professor)
            limite = premium.max_alunos if premium is not None else None
        elif (assinatura is not None and assinatura.status == 'active' and assinatura.plano is not None
                and assinatura.plano.codigo in PLANOS_GESTAO_PROFESSOR):
            limite = assinatura.plano.max_alunos
        return {'total': total, 'limite': limite, 'pode_cadastrar': pode, 'mensagem': mensagem}

    @staticmethod
    def professor_acesso_alunos_liberado(professor: User) -> bool:
        """True se o professor pode acessar as telas de gerenciamento/
        visualização dos alunos já vinculados. Só fica bloqueado quando
        ele já ultrapassou a faixa gratuita (mais de 2 alunos, exigindo
        Pró/Premium) e a assinatura não está paga: 'blocked' (carência
        de 15 dias de atraso esgotada -- ver CARENCIA_DIAS_PROFESSOR_GESTAO
        e expirar_carencias_vencidas), 'canceled' (cancelou e o período
        pago acabou, ou estorno/contestação) ou trial vencido.
        O vínculo com os alunos nunca é apagado por isso, só o acesso
        às telas. Até 2 alunos, nunca é bloqueado por cobrança.

        Se a cobrança estiver desativada globalmente (modo grátis de
        lançamento -- ver ConfiguracaoService), nunca bloqueia."""
        from services.configuracao_service import ConfiguracaoService
        if not ConfiguracaoService.cobranca_ativa():
            return True
        if BillingService.contar_alunos_ativos(professor) <= LIMITE_ALUNOS_GRATIS:
            return True
        assinatura = professor.assinatura
        if assinatura is not None and assinatura.cortesia_vigente():
            return True
        if assinatura is None:
            # Não deveria acontecer (pode_cadastrar_aluno já teria
            # barrado chegar a mais de 2 alunos sem assinatura), mas
            # não é uma checagem de autorização/IDOR -- é só uma regra
            # de cobrança, então falha aberta aqui não é um risco de
            # segurança, só uma inconsistência de dados a investigar.
            return True
        # Bloqueia também quem cancelou (ao fim do período pago), teve o
        # pagamento estornado/contestado ou está com o trial vencido: antes
        # só 'blocked' bloqueava, e cancelar mantinha a gestão de todos os
        # alunos de graça para sempre. Cancelamento agendado continua
        # 'active' até o fim do período pago, então segue liberado até lá.
        if assinatura.status in ('blocked', 'canceled'):
            return False
        if assinatura.status == 'trialing' and not assinatura.acesso_premium_ativo():
            return False
        return True

    @staticmethod
    def verificar_mudancas_tier_professores() -> list[dict]:
        """Varre todos os professores e retorna os que estão com um
        plano de gestão diferente do exigido agora pela contagem de
        alunos -- SEM aplicar nada. Pensado para rodar como job
        periódico (ex: diário) cujo resultado alimenta um e-mail de
        aviso ("seu plano vai mudar de X para Y") -- a troca de valor
        cobrado só deve ser aplicada depois dessa notificação e nunca
        no mesmo ciclo em que o professor passou a faixa, para não
        surpreendê-lo com uma cobrança diferente sem aviso prévio (CDC,
        art. 6º -- direito à informação clara sobre o serviço).

        A aplicação em si (trocar assinatura.plano_id e sincronizar o
        valor no Asaas) é um passo separado, deliberadamente não
        automático aqui."""
        mudancas = []
        if not BillingService._cobranca_ativa():
            return mudancas  # modo grátis: nenhuma faixa é exigida
        professores = User.query.filter_by(tipo_usuario='professor', ativo=True).all()
        for professor in professores:
            plano_necessario = BillingService.plano_gestao_necessario(professor)
            if plano_necessario is None:
                continue  # faixa gratuita, sem exigência de plano de gestão

            assinatura = professor.assinatura
            if assinatura is not None and assinatura.cortesia_vigente():
                continue  # cortesia vale como Premium: nada a cobrar
            plano_atual = assinatura.plano if assinatura else None
            if plano_atual is not None and plano_atual.id == plano_necessario.id:
                continue

            mudancas.append({
                'professor': professor,
                'tier_atual': plano_atual,
                'tier_novo': plano_necessario,
            })
        return mudancas

    @staticmethod
    def notificar_professores_tier_desatualizado() -> int:
        """Job periódico (ex: diário, junto de billing-verificar-tiers):
        notifica na tela de notificações in-app o professor cujo plano
        de gestão ATUAL não cobre mais a quantidade de alunos que ele
        tem -- só o caso que efetivamente bloqueia (upgrade necessário
        pra continuar cadastrando/aprovando alunos), nunca o caso
        inverso (professor pagando por mais capacidade do que usa não
        é urgente e fica de fora daqui de propósito -- ver
        verificar_mudancas_tier_professores, que reporta os dois casos
        só pra log/auditoria, sem notificar ninguém).

        NÃO aplica nenhuma troca de plano/cobrança sozinho -- só avisa,
        igual o resto dessa régua de notificações. Repete a cada
        INTERVALO_NOTIFICACAO_TIER_DIAS dias enquanto não regularizar,
        e some sozinho quando resolver (upgrade feito, ou perdeu
        alunos e não precisa mais)."""
        from services.notificacao_service import NotificacaoService
        if not BillingService._cobranca_ativa():
            logger.info('Modo grátis: avisos de tier desatualizado pulados')
            return 0
        agora = datetime.now(timezone.utc)
        total = 0
        professores = User.query.filter_by(tipo_usuario='professor', ativo=True).all()
        for professor in professores:
            assinatura = professor.assinatura
            plano_necessario = BillingService.plano_gestao_necessario(professor)
            if assinatura is not None and assinatura.cortesia_vigente():
                plano_atual = BillingService._plano_da_cortesia(professor)
            else:
                plano_atual = (
                    assinatura.plano if (assinatura and assinatura.status == 'active') else None
                )
            ordem_necessaria = ORDEM_PLANOS_GESTAO.get(plano_necessario.codigo, 0) if plano_necessario else 0
            ordem_atual = ORDEM_PLANOS_GESTAO.get(plano_atual.codigo, 0) if plano_atual else 0

            if ordem_necessaria <= ordem_atual:
                # Em dia (ou sobrando capacidade) -- limpa o cooldown
                # pra não deixar uma notificação antiga suprimindo um
                # NOVO desalinhamento por até 7 dias, se voltar a
                # crescer logo depois de resolver o anterior.
                if assinatura and assinatura.tier_desatualizado_notificado_em:
                    assinatura.tier_desatualizado_notificado_em = None
                    db.session.commit()
                continue

            if assinatura is None:
                continue  # mesma nota de professor_acesso_alunos_liberado

            ultima = assinatura.tier_desatualizado_notificado_em
            if ultima is not None:
                if ultima.tzinfo is None:
                    ultima = ultima.replace(tzinfo=timezone.utc)
                if (agora - ultima) < timedelta(days=INTERVALO_NOTIFICACAO_TIER_DIAS):
                    continue

            NotificacaoService._criar(
                destinatario_id=professor.id,
                remetente_id=None,
                tipo='tier_desatualizado',
                titulo='Hora de fazer upgrade',
                mensagem=(
                    f'Você já tem alunos suficientes para o plano {plano_necessario.nome}. '
                    'Faça upgrade para continuar cadastrando novos alunos no FitLog.'
                ),
                url='/billing/minha-assinatura',
            )
            assinatura.tier_desatualizado_notificado_em = agora
            db.session.commit()
            total += 1
        return total

    # ================================================================
    # Painel do admin
    # ================================================================

    @staticmethod
    def situacao_conta(usuario: User) -> dict:
        """Resume a situação de cobrança de um usuário pro painel do
        admin: um código estável pra filtrar, um rótulo pra exibir, se
        está inadimplente, qual plano ocupa hoje e (só relevante pra
        professor) se o acesso aos alunos está bloqueado agora."""
        rotulos = {
            'trialing': 'Em teste',
            'active': 'Ativo',
            'past_due': 'Pagamento atrasado',
            'blocked': 'Bloqueado',
            'canceled': 'Cancelado',
        }
        assinatura = usuario.assinatura

        if assinatura is not None and assinatura.cortesia_vigente():
            plano = BillingService._plano_da_cortesia(usuario)
            fim = Assinatura._aware(assinatura.cortesia_ate)
            return {
                'codigo': 'cortesia',
                'rotulo': f"Cortesia até {formatar_datahora_br(fim - timedelta(seconds=1), '%d/%m/%Y')}" if fim else 'Cortesia',
                'inadimplente': False,
                'plano_codigo': plano.codigo if plano else None,
                'acesso_alunos_bloqueado': False,
                # Para o formulário do admin já vir preenchido.
                'cortesia_ultimo_dia': (fim - timedelta(seconds=1)).astimezone(FUSO_BRASIL).date().isoformat() if fim else '',
                'cortesia_motivo': assinatura.cortesia_motivo or '',
            }

        if usuario.is_professor():
            plano_necessario = BillingService.plano_gestao_necessario(usuario)
            acesso_alunos_bloqueado = not BillingService.professor_acesso_alunos_liberado(usuario)

            if plano_necessario is None:
                # Faixa gratuita de gestão -- a situação relevante aqui
                # é só sobre o Plano Fit pessoal (se aderiu) ou trial.
                if assinatura is None:
                    return {'codigo': 'sem_registro', 'rotulo': 'Sem registro', 'inadimplente': False, 'plano_codigo': None, 'acesso_alunos_bloqueado': False}
                return {
                    'codigo': assinatura.status,
                    'rotulo': rotulos.get(assinatura.status, assinatura.status),
                    'inadimplente': assinatura.status in ('past_due', 'blocked'),
                    'plano_codigo': assinatura.plano.codigo if assinatura.plano else None,
                    'acesso_alunos_bloqueado': False,
                }

            plano_codigo = plano_necessario.codigo
            if assinatura is None or assinatura.status == 'canceled':
                return {'codigo': 'pendente', 'rotulo': 'Pendente de pagamento', 'inadimplente': True, 'plano_codigo': plano_codigo, 'acesso_alunos_bloqueado': acesso_alunos_bloqueado}
            if assinatura.status == 'blocked':
                return {'codigo': 'blocked', 'rotulo': 'Bloqueado (alunos)', 'inadimplente': True, 'plano_codigo': plano_codigo, 'acesso_alunos_bloqueado': True}
            if assinatura.status == 'past_due':
                return {'codigo': 'past_due', 'rotulo': 'Pagamento atrasado', 'inadimplente': True, 'plano_codigo': plano_codigo, 'acesso_alunos_bloqueado': False}
            if assinatura.status == 'active' and assinatura.plano_id != plano_necessario.id:
                return {'codigo': 'desatualizado', 'rotulo': 'Tier desatualizado', 'inadimplente': False, 'plano_codigo': plano_codigo, 'acesso_alunos_bloqueado': False}
            if assinatura.status == 'active':
                return {'codigo': 'active', 'rotulo': 'Ativo', 'inadimplente': False, 'plano_codigo': plano_codigo, 'acesso_alunos_bloqueado': False}
            return {'codigo': assinatura.status, 'rotulo': assinatura.status, 'inadimplente': False, 'plano_codigo': plano_codigo, 'acesso_alunos_bloqueado': False}

        # aluno
        if assinatura is None:
            return {'codigo': 'sem_registro', 'rotulo': 'Sem registro', 'inadimplente': False, 'plano_codigo': None, 'acesso_alunos_bloqueado': False}
        return {
            'codigo': assinatura.status,
            'rotulo': rotulos.get(assinatura.status, assinatura.status),
            'inadimplente': assinatura.status in ('past_due', 'blocked'),
            'plano_codigo': 'aluno_fit' if assinatura.status in ('active', 'past_due', 'blocked') else None,
            'acesso_alunos_bloqueado': False,
        }

    @staticmethod
    def listar_contas(tipo_usuario=None, busca=None, situacao_codigo=None, plano_codigo=None):
        """Lista alunos e professores com a situação de cobrança
        calculada, pro painel /admin/contas. Filtros de tipo/busca vão
        pro SQL; situação/plano são calculados (dependem do tier
        dinâmico do professor) e por isso filtrados em Python -- ok
        pro volume de usuários de um app desse porte."""
        query = User.query.filter(User.tipo_usuario.in_(['aluno', 'professor']))
        if tipo_usuario in ('aluno', 'professor'):
            query = query.filter(User.tipo_usuario == tipo_usuario)
        if busca:
            termo = f'%{busca}%'
            query = query.filter(db.or_(
                User.username.ilike(termo),
                User.email.ilike(termo),
                User.nome_completo.ilike(termo),
            ))

        contas = []
        query = query.options(selectinload(User.assinatura).joinedload(Assinatura.plano))
        # Uma contagem para todos: eram duas consultas por professor.
        alunos_por_professor = dict(
            db.session.query(AlunoProfessor.professor_id, db.func.count())
            .filter(AlunoProfessor.ativo.is_(True)).group_by(AlunoProfessor.professor_id).all())
        for usuario in query.order_by(User.tipo_usuario, User.username).all():
            usuario._alunos_ativos_lidos = alunos_por_professor.get(usuario.id, 0)
            try:
                situacao = BillingService.situacao_conta(usuario)
            finally:
                del usuario._alunos_ativos_lidos
            contas.append({'usuario': usuario, **situacao})

        if situacao_codigo == 'inadimplente':
            contas = [c for c in contas if c['inadimplente']]
        elif situacao_codigo:
            contas = [c for c in contas if c['codigo'] == situacao_codigo]
        if plano_codigo:
            contas = [c for c in contas if c['plano_codigo'] == plano_codigo]

        return contas

    # ================================================================
    # Integração com o gateway (Asaas)
    # ================================================================

    @staticmethod
    def garantir_registro_assinatura(usuario: User) -> Assinatura:
        """Garante que o usuário tenha uma linha em `assinaturas` pra
        anexar IDs do gateway. Idempotente: se já existir, só retorna a
        existente. Normalmente desnecessário chamar diretamente -- todo
        aluno/professor já ganha uma via iniciar_trial no cadastro;
        existe pra cobrir o caso raro de checkout sem trial prévio."""
        if usuario.assinatura is not None:
            return usuario.assinatura
        assinatura = Assinatura(usuario_id=usuario.id, status='canceled')
        db.session.add(assinatura)
        db.session.commit()
        return assinatura

    @staticmethod
    def _base_url() -> str:
        env = current_app.config.get('ASAAS_ENV', 'sandbox')
        return ASAAS_BASE_URL_PRODUCAO if env == 'production' else ASAAS_BASE_URL_SANDBOX

    @staticmethod
    def _headers() -> dict:
        api_key = current_app.config.get('ASAAS_API_KEY')
        if not api_key:
            raise RuntimeError(
                'ASAAS_API_KEY não configurada -- defina a variável de '
                'ambiente antes de chamar a API do Asaas.'
            )
        return {'access_token': api_key, 'Content-Type': 'application/json'}

    @staticmethod
    def _obter_ou_criar_cliente_asaas(usuario: User, assinatura: Assinatura) -> str:
        """Garante o cliente correspondente no Asaas e devolve seu id,
        criando ou atualizando o cadastro conforme necessário. Extraído
        de criar_assinatura_checkout pra ser reaproveitado também pelo
        fluxo de ativação via Pix (criar_pagamento_pix_ativacao), que
        precisa do mesmo cliente mas não passa pelo /checkouts
        hospedado."""
        dados_cliente = {
            'name': usuario.nome_completo or usuario.username,
            'email': usuario.email,
            'cpfCnpj': usuario.cpf_cnpj,
            'phone': validar_telefone_br(usuario.telefone),
            'postalCode': usuario.endereco_cep,
            'addressNumber': usuario.endereco_numero,
        }
        customer_id = assinatura.gateway_customer_id
        if not customer_id:
            resp = requests.post(
                f'{BillingService._base_url()}/customers',
                json=dados_cliente,
                headers=BillingService._headers(),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            BillingService._checar_resposta(resp, 'criar cliente')
            customer_id = resp.json()['id']
            assinatura.gateway_customer_id = customer_id
            db.session.commit()
        else:
            resp = requests.put(
                f'{BillingService._base_url()}/customers/{customer_id}',
                json=dados_cliente,
                headers=BillingService._headers(),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            if resp.status_code == 404:
                # Cliente não existe mais no Asaas (ex: id de sandbox
                # sobrevivendo depois da virada pra produção -- sandbox
                # e produção são bases de clientes separadas -- ou
                # removido manualmente no painel) -- recria do zero em
                # vez de falhar o checkout inteiro.
                resp = requests.post(
                    f'{BillingService._base_url()}/customers',
                    json=dados_cliente,
                    headers=BillingService._headers(),
                    timeout=REQUEST_TIMEOUT_SECONDS,
                )
                BillingService._checar_resposta(resp, 'recriar cliente')
                customer_id = resp.json()['id']
                assinatura.gateway_customer_id = customer_id
                db.session.commit()
            else:
                BillingService._checar_resposta(resp, 'atualizar cliente')
        return customer_id

    @staticmethod
    def criar_pagamento_pix_ativacao(usuario: User, plano: Plano) -> str:
        """Alternativa ao cartão: gera uma cobrança Pix AVULSA (POST
        /payments -- não é uma assinatura recorrente no Asaas, ao
        contrário do fluxo de cartão em criar_assinatura_checkout) que,
        quando confirmada, ativa o plano por ~1 mês (até o mesmo dia do
        mês seguinte -- ver _proximo_vencimento_mensal e o tratamento
        em _aplicar_evento). Não existe débito automático via Pix:
        passado esse período, o acesso cai pra 'past_due' (mesma
        carência de sempre) e a pessoa precisa gerar e pagar um novo
        Pix aqui de novo pra renovar -- ver expirar_pix_vencidos.

        Diferente do cartão, aqui não existe "assinatura ativa no
        gateway" pra atualizar de valor quando o professor troca de
        plano no meio do período -- o plano só muda de fato no próximo
        Pix pago. Por isso: se já tem um período Pix vigente pro MESMO
        plano, recusa com AssinaturaJaAtivaError; se é plano diferente
        (upgrade/downgrade) ou o período já venceu, gera uma cobrança
        nova normalmente -- ao confirmar, ela substitui o plano atual.

        IMPORTANTE -- não testado contra o Asaas (sandbox nem
        produção): implementado seguindo https://docs.asaas.com/reference/criar-nova-cobranca,
        mas o próprio código deste arquivo registra que já foram
        necessárias 3 rodadas de erro 400 pra acertar o fluxo de
        cartão. Testar no sandbox antes de liberar, conferindo
        principalmente o nome do campo com o link/QR Code do Pix na
        resposta (usei 'invoiceUrl', mesmo campo já usado no restante
        do código pro link de checkout de cartão)."""
        if usuario.assinatura is not None and usuario.assinatura.cortesia_vigente():
            # Ninguém com cortesia é cobrado (ver conceder_cortesia).
            raise CortesiaInvalidaError('Você tem uma cortesia ativa: não há nada para pagar enquanto ela valer.')
        faltando = BillingService.campos_cobranca_faltando(usuario)
        if faltando:
            raise DadosCobrancaIncompletosError(faltando)

        assinatura = (
            Assinatura.query
            .filter_by(usuario_id=usuario.id)
            .with_for_update()
            .first()
        )
        if assinatura is None:
            assinatura = BillingService.garantir_registro_assinatura(usuario)

        agora = datetime.now(timezone.utc)
        periodo_vigente = BillingService._periodo_pago_vigente(assinatura, agora) is not None
        # Cartão não usa periodo_atual_fim (só cartão tem gateway_subscription_id
        # com recorrência automática de verdade) -- então "vigente" pra
        # cartão é simplesmente ter uma subscription ativa, não uma data.
        cartao_ativo = (
            assinatura.status == 'active' and assinatura.forma_pagamento == 'cartao'
            and assinatura.gateway_subscription_id
        )
        # Bloqueia pro MESMO plano ainda vigente independente da forma de
        # pagamento atual -- se já está ativo via cartão (cobrança
        # recorrente automática) ou via Pix (periodo_atual_fim no futuro)
        # e a pessoa tenta pagar de novo pro mesmo plano, não faz sentido
        # nenhum gerar uma segunda cobrança: ela já está em dia.
        # Cancelamento agendado (cancelado_em) não conta como "em dia": quem
        # cancelou e se arrependeu pode pagar de novo -- o mês novo conta do
        # fim do período já pago (ver _aplicar_evento).
        if (assinatura.status == 'active' and assinatura.plano_id == plano.id
                and (periodo_vigente or cartao_ativo) and not assinatura.cancelado_em):
            raise AssinaturaJaAtivaError(plano)

        customer_id = BillingService._obter_ou_criar_cliente_asaas(usuario, assinatura)
        valor = plano.preco_centavos / 100

        resp = requests.post(
            f'{BillingService._base_url()}/payments',
            json={
                'customer': customer_id,
                'billingType': 'PIX',
                'value': valor,
                'dueDate': agora.strftime('%Y-%m-%d'),
                'description': f'{plano.nome} -- ativação de ~1 mês',
                # O plano vai junto: é ele que vale quando o Pix confirmar,
                # mesmo que o preço mude no meio do caminho.
                'externalReference': montar_referencia_externa(assinatura.id, plano.id),
            },
            headers=BillingService._headers(),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        BillingService._checar_resposta(resp, 'criar cobrança pix avulsa')
        dados = resp.json()

        # NADA do plano nem da forma de pagamento da assinatura é alterado
        # aqui: gerar a cobrança só cria a cobrança no Asaas. Antes, gravar o
        # plano novo neste ponto (sem pagar) já liberava os limites do plano
        # maior (ex.: o professor gerava o Pix do Premium e cadastrava mais
        # alunos) e trocava a forma para 'pix', o que fazia a cobrança de
        # cartão do mês seguinte cancelar a recorrência. Plano e forma passam
        # a valer quando o pagamento CONFIRMA -- ver _aplicar_evento e
        # _plano_pelo_valor_pago.
        #
        # gateway_subscription_id (e os dados do cartão) também são mantidos:
        # só cancelamos a recorrência de cartão em _aplicar_evento, no momento
        # em que esse Pix REALMENTE confirmar -- se cancelássemos já aqui e o
        # usuário abandonar o Pix sem pagar, ele ficaria sem nenhuma forma de
        # pagamento funcionando, pior do que a situação de origem.
        db.session.commit()

        return dados.get('invoiceUrl')

    @staticmethod
    def listar_faturas(usuario: User, limite: int = 24) -> list[dict]:
        """Histórico de cobranças (pagas, pendentes ou vencidas) do
        usuário, mais recentes primeiro -- pra tela de "Minhas
        Faturas". GET /payments?customer={id} é o endpoint documentado
        em https://docs.asaas.com/reference/listar-cobrancas ; conferir
        contra o sandbox antes de subir (nomes de campo podem variar
        por versão da API). Devolve lista vazia se o usuário nunca
        chegou a ter cliente criado no Asaas (nunca tentou assinar)."""
        assinatura = usuario.assinatura
        if assinatura is None or not assinatura.gateway_customer_id:
            return []
        resp = requests.get(
            f'{BillingService._base_url()}/payments',
            params={
                'customer': assinatura.gateway_customer_id,
                'limit': limite,
                'order': 'desc',
                'sort': 'dueDate',
            },
            headers=BillingService._headers(),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        BillingService._checar_resposta(resp, 'listar faturas')
        faturas = []
        for item in resp.json().get('data', []):
            faturas.append({
                'id': item.get('id'),
                'valor_centavos': round(item.get('value', 0) * 100),
                'status': item.get('status'),
                'vencimento': item.get('dueDate'),
                'pago_em': item.get('paymentDate') or item.get('clientPaymentDate'),
                'forma_pagamento': item.get('billingType'),
                'link': item.get('invoiceUrl'),
            })
        return faturas

    @staticmethod
    def criar_assinatura_checkout(usuario: User, plano: Plano) -> str:
        """Cria (ou reaproveita/atualiza) o cliente no Asaas e um
        Checkout de assinatura recorrente por cartão de crédito,
        retornando o link da página de pagamento hospedada pelo Asaas
        -- o navegador do usuário é redirecionado para lá, e o dado de
        cartão nunca passa pelo nosso servidor (mantém o fitlog em PCI
        SAQ A, o nível mais simples de conformidade).

        Usa POST /checkouts (não /subscriptions diretamente) porque é
        o endpoint que devolve uma página hospedada de pagamento --
        /subscriptions cria a cobrança direto, sem página. Documentação
        de referência (lida por completo antes desta versão, depois de
        3 rodadas de erro 400 corrigindo campo por campo -- não repetir
        esse padrão): https://docs.asaas.com/reference/create-new-checkout
        e https://docs.asaas.com/reference/criar-novo-cliente

        billingTypes é só ['CREDIT_CARD']: a própria API confirmou que
        é o único método aceito quando chargeTypes inclui RECURRENT --
        Pix/boleto não têm suporte a cobrança recorrente automática
        nesse fluxo.

        Exige cpf_cnpj, telefone, endereco_cep e endereco_numero
        preenchidos no usuário -- a API também confirmou (erro
        explícito) que phone/address/addressNumber/postalCode/
        province/city precisam existir no cliente pra criar um
        checkout RECURRENT+CREDIT_CARD. Mandando só o CEP, o próprio
        Asaas preenche address/province/city automaticamente; só
        addressNumber e phone precisam ser enviados à parte. Levanta
        DadosCobrancaIncompletosError se faltar algum -- quem chama
        deve pedir os dados antes de tentar de novo (ver
        routes/billing_routes.py:assinar).

        A assinatura real só é criada pelo Asaas DEPOIS que o pagador
        confirma o pagamento -- por isso ainda não temos
        gateway_subscription_id aqui. Mandamos externalReference, mas
        na prática o Asaas NÃO o propaga pro payment/subscription
        gerados a partir do checkout (confirmado com pagamento real) --
        quem realmente casa o primeiro webhook com este registro é o
        gateway_customer_id (ver processar_webhook), que já sabemos
        certo desde a criação do cliente aqui embaixo.

        Nunca cria um checkout novo pra quem já tem assinatura ATIVA:
        se o plano pedido é o mesmo que já está ativo, levanta
        AssinaturaJaAtivaError (nada a fazer). Se é diferente (ex:
        professor que cresceu de Pró pra Premium), chama
        atualizar_valor_assinatura() -- PUT na assinatura já existente
        no Asaas, nunca cria uma segunda cobrança recorrente pro mesmo
        cliente. Ver https://docs.asaas.com/reference/atualizar-assinatura-existente
        """
        if usuario.assinatura is not None and usuario.assinatura.cortesia_vigente():
            # Ninguém com cortesia é cobrado (ver conceder_cortesia).
            raise CortesiaInvalidaError('Você tem uma cortesia ativa: não há nada para pagar enquanto ela valer.')
        faltando = BillingService.campos_cobranca_faltando(usuario)
        if faltando:
            raise DadosCobrancaIncompletosError(faltando)

        # Trava a linha da Assinatura pra essa checagem + eventual
        # criação serem atômicas -- sem isso, duas requisições quase
        # simultâneas (duplo clique, aba duplicada) poderiam passar as
        # duas pela checagem "não está ativa ainda" antes de qualquer
        # uma commitar, e cada uma criar seu próprio checkout/assinatura
        # no Asaas. SQLite (usado nos testes) ignora o FOR UPDATE sem
        # erro; em produção (Postgres) o lock é real.
        assinatura = (
            Assinatura.query
            .filter_by(usuario_id=usuario.id)
            .with_for_update()
            .first()
        )
        if assinatura is None:
            assinatura = BillingService.garantir_registro_assinatura(usuario)

        # Com cancelamento agendado, a assinatura do Asaas já foi apagada:
        # não há o que atualizar, e quem se arrependeu precisa de um checkout
        # novo (ao confirmar, ele substitui a referência antiga e limpa o
        # cancelamento -- ver _aplicar_evento).
        if assinatura.status == 'active' and assinatura.gateway_subscription_id and not assinatura.cancelado_em:
            if assinatura.plano_id == plano.id and assinatura.forma_pagamento == 'cartao':
                raise AssinaturaJaAtivaError(plano)
            BillingService.atualizar_valor_assinatura(assinatura, plano)
            raise AssinaturaAtualizadaError(plano)

        customer_id = BillingService._obter_ou_criar_cliente_asaas(usuario, assinatura)
        valor = plano.preco_centavos / 100

        callback_url = BillingService._url_minha_assinatura()
        resp = requests.post(
            f'{BillingService._base_url()}/checkouts',
            json={
                # Só CREDIT_CARD é aceito quando chargeTypes inclui
                # RECURRENT -- confirmado pela própria API do Asaas:
                # "O método de pagamento CREDIT_CARD é o único método
                # de pagamento permitido para operações RECURRENT".
                # Pix/boleto não têm suporte a cobrança recorrente
                # automática nesse fluxo de Checkout -- ver
                # criar_pagamento_pix_ativacao pra essa alternativa.
                'billingTypes': ['CREDIT_CARD'],
                'chargeTypes': ['RECURRENT'],
                'minutesToExpire': 60,
                'callback': {
                    'successUrl': callback_url,
                    'cancelUrl': callback_url,
                    'expiredUrl': callback_url,
                },
                'customer': customer_id,
                'externalReference': str(assinatura.id),
                'items': [{
                    'name': plano.nome,
                    'description': f'Assinatura mensal -- {plano.nome}',
                    'quantity': 1,
                    'value': valor,
                }],
                'subscription': {
                    'cycle': 'MONTHLY',
                    'nextDueDate': datetime.now(timezone.utc).strftime('%Y-%m-%d'),
                    'value': valor,
                    'description': plano.nome,
                },
            },
            headers=BillingService._headers(),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        BillingService._checar_resposta(resp, 'criar checkout')
        dados = resp.json()

        # Plano e forma só passam a valer quando o primeiro pagamento
        # confirmar (ver _aplicar_evento / _plano_pelo_valor_pago): abrir o
        # checkout e desistir não pode alterar a assinatura.
        db.session.commit()

        return dados.get('link')

    @staticmethod
    def atualizar_valor_assinatura(assinatura: Assinatura, plano: Plano):
        """Atualiza o VALOR (e plano local) de uma assinatura já ativa
        no Asaas -- usado quando o usuário precisa mudar de plano (ex:
        professor que passou a ter mais alunos) enquanto já está em
        dia. Nunca cria uma assinatura nova nesse caso -- é assim que
        se evita cobrar duas vezes o mesmo cliente. Ver
        https://docs.asaas.com/reference/atualizar-assinatura-existente

        updatePendingPayments=False (padrão da API se omitido) -- só
        cobranças futuras usam o valor novo; qualquer cobrança pendente
        já gerada com o valor antigo não é mexida, pra não surpreender
        o pagador com uma cobrança diferente do que ele já esperava.

        Só é chamado no fluxo de cartão -- Pix agora é pagamento
        avulso (sem assinatura recorrente no Asaas, ver
        criar_pagamento_pix_ativacao), então não há "assinatura no
        gateway" pra atualizar de valor nesse caso; a troca de plano
        via Pix só passa a valer no próximo pagamento confirmado.

        Levanta AssinaturaGatewaySumiuError se o Asaas responder 404
        pra essa subscription -- mesma causa (e mesmo tratamento) do
        404 já coberto em _obter_ou_criar_cliente_asaas pro cliente,
        mas aqui, em vez de recriar (uma assinatura recorrente nova
        precisa passar pelo checkout hospedado de novo, não dá pra só
        recriar via API), limpamos a referência local -- órfã, apontando
        pra algo que não existe mais no gateway -- e devolvemos o
        controle pra quem chamou tentar de novo com um checkout novo.
        Antes disso não havia tratamento nenhum: o usuário ficava preso
        pra sempre nesse mesmo 404, toda vez que tentasse trocar de
        plano (Sentry/logs de produção, usuário 9, 2026-09-25)."""
        resp = requests.put(
            f'{BillingService._base_url()}/subscriptions/{assinatura.gateway_subscription_id}',
            json={
                'billingType': 'CREDIT_CARD',
                'cycle': 'MONTHLY',
                'value': plano.preco_centavos / 100,
                'description': plano.nome,
            },
            headers=BillingService._headers(),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code == 404:
            logger.warning(
                'Assinatura %s (usuario=%s) tinha gateway_subscription_id=%s que o '
                'Asaas não reconhece mais (404) -- limpando referência local pra '
                'próxima tentativa criar um checkout novo em vez de repetir o 404.',
                assinatura.id, assinatura.usuario_id, assinatura.gateway_subscription_id,
            )
            assinatura.gateway_subscription_id = None
            db.session.commit()
            raise AssinaturaGatewaySumiuError(plano)
        BillingService._checar_resposta(resp, 'atualizar valor da assinatura')

        assinatura.plano_id = plano.id
        db.session.commit()
        logger.info(
            'Assinatura %s (usuario=%s) atualizada pro plano %s sem criar cobrança nova',
            assinatura.id, assinatura.usuario_id, plano.codigo,
        )

    @staticmethod
    def cancelar_assinatura(usuario: User, notificar: bool = True):
        """Interrompe a renovação automática da assinatura do usuário
        no Asaas -- DELETE /subscriptions/{id}, que encerra a
        recorrência (cobranças pendentes/vencidas são removidas; as já
        pagas ficam no histórico, sem estorno automático). Ver
        https://docs.asaas.com/reference/remover-assinatura

        NÃO revoga o acesso premium imediatamente: o usuário já pagou
        o ciclo atual, então o acesso continua até a data em que a
        PRÓXIMA cobrança seria feita (nextDueDate, lido do Asaas antes
        de cancelar) -- status continua 'active' até lá (só marca
        cancelado_em como "cancelamento agendado"); quem transforma
        isso em 'canceled' de verdade é
        finalizar_cancelamentos_agendados, rodando junto do cron
        horário de carências. Se não for possível ler o nextDueDate
        (ex: 404, assinatura já removida no Asaas por fora), revoga na
        hora por segurança -- melhor bloquear cedo demais do que
        deixar acesso liberado indefinidamente sem saber até quando.

        Levanta NadaParaCancelarError se não houver nada pra
        cancelar. notificar=False não manda o aviso "Assinatura cancelada"
        (usado ao conceder cortesia, que manda o aviso dela)."""
        assinatura = usuario.assinatura
        agora = datetime.now(timezone.utc)
        eh_pix = assinatura is not None and assinatura.forma_pagamento == 'pix'
        if assinatura is None:
            raise NadaParaCancelarError()
        # Pix é pagamento avulso: não tem assinatura recorrente no Asaas
        # (gateway_subscription_id vazio), mas o período pago ainda
        # precisa poder ser cancelado -- senão o botão não faz nada.
        if not assinatura.gateway_subscription_id and not (eh_pix and assinatura.status == 'active'):
            raise NadaParaCancelarError()

        # Fim do período JÁ PAGO. No Pix a fonte de verdade é o nosso
        # periodo_atual_fim (gravado quando o Pix confirmou) -- o Asaas
        # não conhece "próximo vencimento" de um pagamento avulso, e
        # perguntar a ele era justamente o que fazia o acesso ser
        # revogado na hora (nextDueDate vinha vazio/404).
        proximo_vencimento = BillingService._periodo_pago_vigente(assinatura, agora) if eh_pix else None

        if assinatura.gateway_subscription_id:
            if proximo_vencimento is None:
                resp_get = requests.get(
                    f'{BillingService._base_url()}/subscriptions/{assinatura.gateway_subscription_id}',
                    headers=BillingService._headers(),
                    timeout=REQUEST_TIMEOUT_SECONDS,
                )
                if resp_get.status_code == 200:
                    data_str = resp_get.json().get('nextDueDate')
                    if data_str:
                        # Data do Asaas é dia de Brasília: o acesso vai até o
                        # começo desse dia no fuso de Brasília (meia-noite UTC
                        # caía às 21h do dia anterior e a tela mostrava a véspera).
                        proximo_vencimento = (
                            datetime.strptime(data_str, '%Y-%m-%d').replace(tzinfo=FUSO_BRASIL)
                            .astimezone(timezone.utc)
                        )
                else:
                    logger.warning(
                        'Cancelar assinatura %s (usuario=%s): GET da subscription %s no Asaas respondeu %s '
                        '-- não deu pra ler o nextDueDate',
                        assinatura.id, usuario.id, assinatura.gateway_subscription_id, resp_get.status_code,
                    )

            resp = requests.delete(
                f'{BillingService._base_url()}/subscriptions/{assinatura.gateway_subscription_id}',
                headers=BillingService._headers(),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            # 404 significa que a assinatura já não existe mais no Asaas
            # (ex: já foi removida numa tentativa anterior que falhou antes
            # de atualizarmos o banco local) -- trata como sucesso, já que
            # o resultado desejado (nenhuma cobrança futura) já é realidade.
            if resp.status_code != 404:
                BillingService._checar_resposta(resp, 'cancelar assinatura')

        # Último recurso antes de revogar na hora: se já existe um
        # período pago vigente gravado localmente, é até ele que vai o acesso.
        if proximo_vencimento is None:
            proximo_vencimento = BillingService._periodo_pago_vigente(assinatura, agora)

        assinatura.cancelado_em = agora
        if proximo_vencimento is None:
            assinatura.status = 'canceled'
        else:
            assinatura.periodo_atual_fim = proximo_vencimento
            # status continua 'active' de propósito -- acesso_premium_ativo()
            # já retorna True pra status 'active' sem checar mais nada.
            # finalizar_cancelamentos_agendados vira 'canceled' quando
            # periodo_atual_fim passar.
        db.session.commit()
        logger.info(
            'Assinatura %s (usuario=%s) cancelada pelo usuário -- acesso até %s',
            assinatura.id, usuario.id,
            proximo_vencimento or 'agora -- acesso REVOGADO (sem período pago vigente e sem nextDueDate no Asaas)',
        )

        from services.notificacao_service import NotificacaoService
        if proximo_vencimento is not None:
            mensagem = (
                f'Sua assinatura foi cancelada. Seu acesso continua liberado até '
                f'{formatar_datahora_br(proximo_vencimento, "%d/%m/%Y")}.'
            )
        else:
            mensagem = 'Sua assinatura foi cancelada e o acesso premium foi encerrado.'
        if not notificar:
            return
        NotificacaoService._criar(
            destinatario_id=usuario.id,
            remetente_id=None,
            tipo='assinatura_cancelada',
            titulo='Assinatura cancelada',
            mensagem=mensagem,
            url='/billing/minha-assinatura',
        )

    # ================================================================
    # Cortesias (concedidas pelo admin)
    # ================================================================

    @staticmethod
    def _plano_da_cortesia(usuario: User):
        """O plano que a cortesia equivale a ter pago: Premium para
        professor, Plano Fit para aluno."""
        codigo = 'professor_premium' if usuario.is_professor() else 'aluno_fit'
        return Plano.query.filter_by(codigo=codigo).first()

    @staticmethod
    def conceder_cortesia(usuario: User, admin: User, ate=None, motivo=None, agora=None) -> dict:
        """Concede (ou atualiza) a cortesia de um aluno/professor:
        enquanto vigente, vale como Plano Fit pago (aluno) ou Premium pago
        (professor) -- ver Assinatura.cortesia_vigente. `ate` (date) é o
        último dia da cortesia, no horário de Brasília; None = sem prazo.

        Se a pessoa paga no cartão, a assinatura recorrente é cancelada no
        Asaas ANTES de gravar a cortesia (ninguém com cortesia é cobrado).
        Se o Asaas falhar, nada é gravado e o erro sobe para o admin.

        Devolve {'cobranca_cancelada': bool, 'atualizada': bool}."""
        agora = agora or datetime.now(timezone.utc)
        if not (usuario.is_aluno() or usuario.is_professor()):
            raise CortesiaInvalidaError('Cortesia é só para contas de aluno ou professor.')
        fim = None
        if ate is not None:
            if ate.year > (agora.year + CORTESIA_MAX_ANOS):
                raise CortesiaInvalidaError(f'Confira o ano da data de fim ({ate.year}). '
                                            'Para uma cortesia sem prazo, deixe a data em branco.')
            fim = (datetime(ate.year, ate.month, ate.day, tzinfo=FUSO_BRASIL) + timedelta(days=1)).astimezone(timezone.utc)
            if fim <= agora:
                raise CortesiaInvalidaError('A data de fim da cortesia precisa ser hoje ou uma data futura.')
        motivo = (motivo or '').strip()[:200] or None

        assinatura = BillingService.garantir_registro_assinatura(usuario)
        cobranca_cancelada = False
        if assinatura.gateway_subscription_id:
            if assinatura.status == 'active' and assinatura.cancelado_em is None:
                # Cartão em dia: mesmo caminho de quem cancela (o mês pago
                # continua valendo e o cron encerra no fim).
                BillingService.cancelar_assinatura(usuario, notificar=False)
                cobranca_cancelada = True
                db.session.refresh(assinatura)
            else:
                # Qualquer outro status: a recorrência pode continuar viva no
                # Asaas mesmo assim (uma contestação deixa o status 'canceled'
                # sem apagá-la). Confere e apaga, sem mexer no status local,
                # e esquece o vínculo (como em SUBSCRIPTION_DELETED): nada
                # depois -- nem uma contestação ganha -- pode tratar como
                # "cartão ativo" uma recorrência que ninguém está cobrando.
                cobranca_cancelada = BillingService._apagar_recorrencia_viva(assinatura)
                assinatura.gateway_subscription_id = None

        atualizada = assinatura.cortesia_vigente(agora)
        if not atualizada:
            assinatura.cortesia_desde = agora
        assinatura.cortesia_ate = fim
        assinatura.cortesia_motivo = motivo
        assinatura.cortesia_concedida_por_id = admin.id
        assinatura.cortesia_aviso_fim_em = None
        db.session.commit()
        logger.info('Cortesia %s para usuario=%s por admin=%s até %s (cobrança de cartão cancelada: %s)',
                    'atualizada' if atualizada else 'concedida', usuario.id, admin.id,
                    fim.isoformat() if fim else 'sem prazo', cobranca_cancelada)

        plano = BillingService._plano_da_cortesia(usuario)
        nome_plano = plano.nome if plano else ('Plano Premium' if usuario.is_professor() else 'Plano Fit')
        prazo = f"até {formatar_datahora_br(fim - timedelta(seconds=1), '%d/%m/%Y')}" if fim else 'sem prazo de término'
        mensagem = f'Você recebeu uma cortesia do FitLog: o {nome_plano} está liberado {prazo}, sem nenhuma cobrança.'
        if cobranca_cancelada:
            mensagem += ' A cobrança no seu cartão foi cancelada.'
        from services.notificacao_service import NotificacaoService
        NotificacaoService._criar(
            destinatario_id=usuario.id,
            remetente_id=None,
            tipo='cortesia',
            titulo='Cortesia atualizada' if atualizada else 'Você ganhou uma cortesia',
            mensagem=mensagem,
            url='/billing/minha-assinatura',
        )
        return {'cobranca_cancelada': cobranca_cancelada, 'atualizada': atualizada}

    @staticmethod
    def _cancelar_recorrencia_nova_na_cortesia(assinatura: Assinatura):
        """Cancela (como quem cancela: o mês pago continua valendo) uma
        recorrência de cartão que nasceu durante a cortesia. Roda depois do
        commit do webhook: se o Asaas falhar, o pagamento já está gravado e
        os admins são avisados para cancelar à mão."""
        usuario = assinatura.usuario
        sid = assinatura.gateway_subscription_id
        try:
            BillingService.cancelar_assinatura(usuario, notificar=False)
            logger.info('Recorrência %s nasceu durante a cortesia do usuario=%s: cancelada', sid, usuario.id)
        except Exception:
            db.session.rollback()
            logger.exception('Recorrência %s nasceu durante a cortesia do usuario=%s e não foi cancelada', sid, usuario.id)
            from services.notificacao_service import NotificacaoService
            for admin in User.query.filter_by(is_admin=True).all():
                NotificacaoService._criar(
                    destinatario_id=admin.id,
                    remetente_id=None,
                    tipo='cortesia',
                    titulo='Cancele uma cobrança à mão',
                    mensagem=f'{usuario.nome_completo or usuario.username} tem cortesia, mas pagou um checkout '
                             f'aberto antes dela e o Asaas não aceitou cancelar a recorrência {sid}. '
                             'Cancele em Asaas > Assinaturas.',
                    url='/admin/contas',
                )

    @staticmethod
    def _apagar_recorrencia_viva(assinatura: Assinatura) -> bool:
        """Apaga no Asaas a assinatura de cartão desta conta se ela ainda
        estiver viva. True se apagou; False se já não existia (404 ou
        deleted). Erros do Asaas sobem (quem chama não grava nada)."""
        sid = assinatura.gateway_subscription_id
        resp = requests.get(f'{BillingService._base_url()}/subscriptions/{sid}',
                            headers=BillingService._headers(), timeout=REQUEST_TIMEOUT_SECONDS)
        if resp.status_code == 404:
            return False
        BillingService._checar_resposta(resp, 'consultar assinatura')
        if (resp.json() or {}).get('deleted'):
            return False
        resp = requests.delete(f'{BillingService._base_url()}/subscriptions/{sid}',
                               headers=BillingService._headers(), timeout=REQUEST_TIMEOUT_SECONDS)
        if resp.status_code != 404:
            BillingService._checar_resposta(resp, 'cancelar assinatura')
        logger.info('Recorrência %s da assinatura %s apagada no Asaas (cortesia)', sid, assinatura.id)
        return resp.status_code != 404

    @staticmethod
    def revogar_cortesia(usuario: User, admin: User, agora=None):
        """Encerra a cortesia na hora: volta a valer a situação real de
        pagamento da pessoa (que pode ser trial vencido, cancelada etc.)."""
        agora = agora or datetime.now(timezone.utc)
        assinatura = usuario.assinatura
        if assinatura is None or not assinatura.cortesia_vigente(agora):
            raise CortesiaInvalidaError('Esta conta não tem uma cortesia valendo.')
        assinatura.cortesia_desde = None
        assinatura.cortesia_ate = None
        assinatura.cortesia_motivo = None
        assinatura.cortesia_concedida_por_id = None
        assinatura.cortesia_aviso_fim_em = None
        db.session.commit()
        logger.info('Cortesia do usuario=%s revogada por admin=%s', usuario.id, admin.id)
        from services.notificacao_service import NotificacaoService
        NotificacaoService._criar(
            destinatario_id=usuario.id,
            remetente_id=None,
            tipo='cortesia',
            titulo='Sua cortesia foi encerrada',
            mensagem='Sua cortesia do FitLog foi encerrada. Para continuar com todos os recursos, '
                     'veja os planos em Minha assinatura.',
            url='/billing/minha-assinatura',
        )

    @staticmethod
    def notificar_fim_cortesias(agora=None) -> int:
        """Job diário: avisa uma vez quem tem cortesia terminando nos
        próximos 7 dias. Não roda no modo grátis (lá ninguém perde nada)."""
        if not BillingService._cobranca_ativa():
            return 0
        agora = agora or datetime.now(timezone.utc)
        candidatas = Assinatura.query.filter(
            Assinatura.cortesia_desde.isnot(None),
            Assinatura.cortesia_ate.isnot(None),
            Assinatura.cortesia_ate > agora,
            Assinatura.cortesia_ate <= agora + timedelta(days=DIAS_AVISO_FIM_CORTESIA),
            Assinatura.cortesia_aviso_fim_em.is_(None),
        ).all()
        from services.notificacao_service import NotificacaoService
        total = 0
        for assinatura in candidatas:
            ultimo_dia = Assinatura._aware(assinatura.cortesia_ate) - timedelta(seconds=1)
            NotificacaoService._criar(
                destinatario_id=assinatura.usuario_id,
                remetente_id=None,
                tipo='cortesia',
                titulo='Sua cortesia está terminando',
                mensagem=f"Sua cortesia do FitLog vale até {formatar_datahora_br(ultimo_dia, '%d/%m/%Y')}. "
                         'Para continuar com todos os recursos depois disso, veja os planos em Minha assinatura.',
                url='/billing/minha-assinatura',
            )
            assinatura.cortesia_aviso_fim_em = agora
            db.session.commit()
            total += 1
        return total

    @staticmethod
    def _periodo_pago_vigente(assinatura: Assinatura, agora: datetime):
        """periodo_atual_fim (aware) se ainda está no futuro, senão None."""
        fim = Assinatura._aware(assinatura.periodo_atual_fim)
        return fim if fim is not None and fim > agora else None

    @staticmethod
    def _transicionar(assinatura_id: int, filtros: list, novo_status: str) -> bool:
        """UPDATE atômico e condicional de UMA assinatura: só muda o status
        se a linha AINDA satisfizer `filtros` no momento da escrita. Os
        jobs periódicos carregam candidatas com um SELECT e depois
        escrevem; se um webhook confirmar o pagamento nesse intervalo,
        um save de objeto sobrescreveria 'active' com 'blocked'. Com o
        WHERE no próprio UPDATE, o Postgres espera o lock da linha, relê
        a condição e simplesmente não casa mais. Devolve True se mudou."""
        atualizadas = Assinatura.query.filter(
            Assinatura.id == assinatura_id, *filtros
        ).update({'status': novo_status}, synchronize_session=False)
        return bool(atualizadas)

    @staticmethod
    def finalizar_cancelamentos_agendados() -> int:
        """Vira 'canceled' de vez as assinaturas cujo cancelamento foi
        pedido (cancelado_em setado por cancelar_assinatura) mas cujo
        acesso foi mantido até o fim do período já pago
        (periodo_atual_fim) -- até essa data passar, elas continuam
        'active' de propósito. Rodar junto do cron horário de
        carências (ver app.py: flask billing-expirar-carencias).

        Roda mesmo no modo grátis: é a vontade do usuário (ele pediu
        para cancelar), não cobrança."""
        agora = datetime.now(timezone.utc)
        filtros = [
            Assinatura.status == 'active',
            Assinatura.cancelado_em.isnot(None),
            Assinatura.periodo_atual_fim.isnot(None),
            Assinatura.periodo_atual_fim <= agora,
        ]
        ids = [i for (i,) in db.session.query(Assinatura.id).filter(*filtros).all()]
        total = 0
        for assinatura_id in ids:
            try:
                if BillingService._transicionar(assinatura_id, filtros, 'canceled'):
                    total += 1
                db.session.commit()
            except Exception:
                db.session.rollback()
                logger.exception('Falha ao finalizar cancelamento agendado (assinatura=%s)', assinatura_id)
        return total

    @staticmethod
    def reiniciar_trials(dias: int = TRIAL_DIAS, executar: bool = False) -> int:
        """Reabre o teste grátis de quem está 'trialing': trial_termina_em
        passa a ser agora + `dias` (nunca encurta um trial que já termina
        depois disso). Pensado para rodar UMA vez, na virada do modo grátis
        para cobrança (flask billing-reiniciar-trials) -- quem se cadastrou
        durante o lançamento grátis chegaria ao primeiro dia de cobrança
        com os 30 dias já gastos e perderia o acesso de uma vez, sem aviso.
        Sem `executar`, só conta (dry-run). Devolve quantas assinaturas
        seriam/foram atualizadas."""
        novo_fim = datetime.now(timezone.utc) + timedelta(days=dias)
        filtros = [
            Assinatura.status == 'trialing',
            Assinatura.trial_termina_em.isnot(None),
            Assinatura.trial_termina_em < novo_fim,
        ]
        if not executar:
            return Assinatura.query.filter(*filtros).count()
        atualizadas = Assinatura.query.filter(*filtros).update(
            {'trial_termina_em': novo_fim}, synchronize_session=False)
        db.session.commit()
        logger.info('%d trial(s) reiniciado(s) por %d dias', atualizadas, dias)
        return atualizadas

    @staticmethod
    def _checar_resposta(resp: requests.Response, contexto: str):
        """Substitui resp.raise_for_status() puro -- loga o corpo da
        resposta de erro ANTES de levantar a exceção. O
        requests.HTTPError padrão não inclui o corpo, e o corpo é
        exatamente onde o Asaas explica qual campo está inválido/
        faltando (ex: {"errors":[{"description":"..."}]}) -- sem isso
        só sabíamos "400 Client Error", sem motivo nenhum, toda vez que
        algo dava errado."""
        if resp.status_code >= 400:
            logger.error('Asaas respondeu %s ao %s: %s', resp.status_code, contexto, resp.text[:2000])
        resp.raise_for_status()

    @staticmethod
    def _url_minha_assinatura() -> str:
        """Monta a URL absoluta de /billing/minha-assinatura pra usar
        nos callbacks do checkout (successUrl/cancelUrl/expiredUrl).
        Quando APP_BASE_URL está configurada, concatena direto (nem
        chama url_for -- fora de uma requisição real, url_for exige
        SERVER_NAME configurado, o que não é o caso em todo ambiente).
        Sem APP_BASE_URL, cai no url_for padrão (funciona normalmente
        dentro do request real que chama esta função, mas depende do
        Host recebido -- mesmo trade-off de
        routes/auth_routes.py:_build_trusted_url)."""
        base_url = current_app.config.get('APP_BASE_URL')
        if base_url:
            return base_url.rstrip('/') + '/billing/minha-assinatura'
        from flask import url_for
        return url_for('billing.minha_assinatura', _external=True)

    @staticmethod
    def _validar_token_webhook(token_recebido: str) -> bool:
        """Asaas envia, em cada webhook, o token configurado no painel
        (Integrações > Webhooks) no header 'asaas-access-token'.
        Comparação em tempo constante (hmac.compare_digest) para não
        vazar o valor esperado por timing attack."""
        token_esperado = current_app.config.get('ASAAS_WEBHOOK_TOKEN')
        if not token_esperado or not token_recebido:
            return False
        return hmac.compare_digest(token_esperado, token_recebido)

    @staticmethod
    def processar_webhook(payload: dict, agora: datetime | None = None) -> bool:
        """Processa um evento de webhook do Asaas de forma idempotente.
        A validação do token do header é feita ANTES de chamar este
        método (ver routes/billing_routes.py) -- este método assume que
        o payload já é confiável.

        `agora` só é passado pela reconciliação com o Asaas (ver
        services/reconciliacao_asaas_service.py): o momento em que o
        pagamento foi feito, para a renovação de Pix contar dele e não da
        hora em que a reconciliação rodou. O webhook normal usa o agora real.

        Retorna True se processado (ou já tinha sido processado antes),
        False se o payload não tiver o formato mínimo esperado.
        """
        if not isinstance(payload, dict):
            logger.warning('Webhook Asaas com corpo fora do formato esperado (%s), ignorado', type(payload).__name__)
            return False
        event_id = payload.get('id')
        tipo_evento = payload.get('event')
        if not event_id or not tipo_evento or not isinstance(event_id, str) or not isinstance(tipo_evento, str):
            logger.warning('Webhook Asaas sem id/event no payload, ignorado. Chaves recebidas: %s', sorted(payload.keys()) if isinstance(payload, dict) else type(payload).__name__)
            return False
        # A coluna event_id tem 80 caracteres e tipo_evento 60. Um id maior
        # (formato novo do Asaas, ou lixo) faria o INSERT falhar no Postgres,
        # o webhook responderia 500 e o Asaas reenviaria até pausar a fila
        # -- travando TODOS os pagamentos seguintes. Ids longos viram um hash
        # (estável: o reenvio do mesmo evento gera o mesmo hash, então a
        # idempotência continua valendo).
        if len(event_id) > 80:
            event_id = 'sha256:' + hashlib.sha256(event_id.encode('utf-8')).hexdigest()
        tipo_evento_registro = tipo_evento[:60]

        # Eventos PAYMENT_* trazem os dados em payload['payment'].
        # Eventos SUBSCRIPTION_* (ex: SUBSCRIPTION_DELETED, tratado
        # abaixo em EVENTOS_CANCELAMENTO) trazem em payload['subscription']
        # -- é o próprio 'id' do objeto subscription que identifica a
        # assinatura (não existe um campo 'subscription' aninhado nele,
        # diferente do objeto payment). Sem separar os dois, todo evento
        # de assinatura chegava com os três identificadores vazios e
        # nunca casava com nada no banco.
        # Campos fora do tipo esperado (ex.: externalReference numérico, payment
        # como texto) davam erro 500 -> o Asaas reenviava e, após falhas
        # repetidas, pausava a fila. Aqui viram "ausente".
        payment = payload.get('payment') if isinstance(payload.get('payment'), dict) else {}
        subscription_obj = payload.get('subscription') if isinstance(payload.get('subscription'), dict) else {}

        subscription_id = _texto(payment.get('subscription') or subscription_obj.get('id'))
        external_reference = _texto(payment.get('externalReference') or subscription_obj.get('externalReference'))
        customer_id = _texto(payment.get('customer') or subscription_obj.get('customer'))

        # Sempre em INFO (não DEBUG) -- app.logger está configurado pra
        # INFO em produção (ver app.py), então isso é o que garante dar
        # pra ver no log do Railway exatamente o que o Asaas mandou,
        # mesmo quando o evento não bate com nada que esperávamos.
        logger.info(
            'Webhook Asaas recebido: event=%s id=%s subscription=%s externalReference=%s customer=%s payment.status=%s subscription.status=%s',
            tipo_evento, event_id, subscription_id, external_reference, customer_id,
            payment.get('status'), subscription_obj.get('status'),
        )

        # Idempotência: Asaas reenvia o mesmo evento se não recebeu 200
        # a tempo da tentativa anterior -- processar duas vezes pode
        # gerar dupla liberação de acesso ou dupla baixa de pagamento.
        if EventoWebhookAsaas.query.filter_by(event_id=event_id).first():
            logger.info('Webhook Asaas %s já processado antes, ignorando', event_id)
            return True

        # Eventos de nota fiscal (INVOICE_*) não trazem payment/subscription
        # no nível raiz e não mexem em assinatura: só registramos o
        # resultado (principalmente INVOICE_ERROR) e gravamos o event_id
        # pra manter a idempotência. Sem isto, caíam no aviso "sem
        # Assinatura correspondente" e o erro da nota passava batido.
        if tipo_evento.startswith('INVOICE_'):
            invoice = payload.get('invoice') if isinstance(payload.get('invoice'), dict) else {}
            BillingService._registrar_evento_nota_fiscal(tipo_evento, invoice)
            db.session.add(EventoWebhookAsaas(event_id=event_id, tipo_evento=tipo_evento_registro))
            try:
                db.session.commit()
            except IntegrityError:
                # Mesmo evento em paralelo: a outra requisição já tratou
                # (e já notificou) -- não notifica de novo.
                db.session.rollback()
                if not EventoWebhookAsaas.query.filter_by(event_id=event_id).first():
                    raise
                return True
            # Só depois de gravar o event_id: um reenvio do mesmo evento
            # cai na checagem de idempotência acima e nunca chega aqui.
            if BillingService._nota_com_erro(tipo_evento, invoice):
                BillingService._notificar_admins_erro_nota(invoice)
            return True

        # Defesa em profundidade: o token do header é a única prova de
        # autenticidade do webhook. Antes de LIBERAR acesso por um evento
        # de pagamento confirmado, reconsultamos o pagamento direto na
        # API do Asaas (canal autenticado por nossa chave) e só seguimos
        # se o status e o vínculo (cliente/assinatura) baterem com o que
        # o payload afirmou. Se o token vazar, um evento forjado não
        # libera nada. Se a API estiver fora, levantamos erro -> 503 ->
        # o Asaas reenvia o evento depois.
        pagamento_api = None
        if tipo_evento in EVENTOS_CONFIRMACAO_PAGAMENTO:
            confirmado, pagamento_api = BillingService._consultar_pagamento_na_api(payment)
            if not confirmado:
                return True
            if pagamento_api:
                # A partir daqui valem os identificadores devolvidos pela API
                # do Asaas (canal autenticado pela NOSSA chave), e não os do
                # corpo do webhook: quem localiza a assinatura é o que o
                # Asaas afirma sobre o pagamento.
                payment = {**payment, **{
                    campo: pagamento_api[campo]
                    for campo in ('customer', 'subscription', 'billingType', 'externalReference')
                    if isinstance(pagamento_api.get(campo), str) and pagamento_api.get(campo)
                }}
                valor_api = pagamento_api.get('value')
                if isinstance(valor_api, (int, float)) and not isinstance(valor_api, bool):
                    payment['value'] = valor_api
                subscription_id = _texto(payment.get('subscription')) or subscription_id
                customer_id = _texto(payment.get('customer')) or customer_id
                external_reference = _texto(payment.get('externalReference')) or external_reference

        # Primeira cobrança de uma assinatura criada via /checkouts
        # ainda não tem gateway_subscription_id gravado no nosso banco.
        # Tenta achar por subscription_id primeiro; se não achar, cai
        # pro externalReference -- só que na prática o Asaas NÃO
        # propaga o externalReference mandado na criação do checkout
        # pro payment/subscription gerados a partir dele (confirmado
        # com um pagamento real: chegou com externalReference=None).
        # Por isso o fallback que realmente funciona é achar pelo
        # gateway_customer_id -- esse sim sempre vem preenchido em
        # payment.customer, e nós já sabemos o customer_id certo desde
        # a criação do cliente (ver criar_assinatura_checkout).
        assinatura = None
        if subscription_id:
            assinatura = Assinatura.query.filter_by(gateway_subscription_id=subscription_id).first()
        assinatura_id_ref, _ = ler_referencia_externa(external_reference)
        if assinatura is None and assinatura_id_ref:
            assinatura = db.session.get(Assinatura, assinatura_id_ref)
        if assinatura is None and customer_id:
            assinatura = Assinatura.query.filter_by(gateway_customer_id=customer_id).first()
        if assinatura and pagamento_api:
            cliente_api = pagamento_api.get('customer')
            if cliente_api and assinatura.gateway_customer_id != cliente_api:
                # O cliente confirmado pela API manda: uma referência que aponte
                # para outra assinatura (ou para uma ainda sem cliente no Asaas)
                # não pode receber o pagamento de outra pessoa.
                dona = Assinatura.query.filter_by(gateway_customer_id=cliente_api).first()
                if dona is None:
                    logger.warning(
                        'Webhook Asaas: pagamento %s pertence a outro cliente na API (assinatura %s) -- evento ignorado',
                        payment.get('id'), assinatura.id,
                    )
                    return True
                assinatura = dona

        # True quando este evento apresenta uma assinatura recorrente (cartão)
        # que ainda não era a da conta: é o PRIMEIRO pagamento dela.
        # Pagamento que já está no histórico financeiro não é novo: no cartão o
        # Asaas manda CONFIRMED na cobrança e RECEIVED ~30 dias depois (quando
        # o dinheiro cai), já com outro mês confirmado ou até outra assinatura.
        # Tratar isso como pagamento novo trocava a assinatura atual pela
        # antiga (cancelando no Asaas a que estava cobrando) e desfazia
        # cancelamentos agendados.
        pagamento_conhecido = bool(
            tipo_evento in EVENTOS_CONFIRMACAO_PAGAMENTO and _texto(payment.get('id'))
            and PagamentoRecebido.query.filter_by(gateway_payment_id=_texto(payment.get('id'))).first()
        )
        assinatura_nova = False
        if (assinatura and subscription_id and not assinatura.gateway_subscription_id
                and tipo_evento in EVENTOS_CONFIRMACAO_PAGAMENTO and not pagamento_conhecido):
            # Só um PAGAMENTO CONFIRMADO apresenta a assinatura de cartão
            # nova. Antes, qualquer evento (estorno, atraso, exclusão) de uma
            # cobrança de cartão antiga religava a assinatura já apagada a
            # quem tinha trocado para o Pix ou cancelado -- e aí o atraso ou
            # a exclusão dela derrubava quem estava em dia.
            assinatura.gateway_subscription_id = subscription_id
            assinatura_nova = True
        elif (
            assinatura and subscription_id
            and assinatura.gateway_subscription_id
            and subscription_id != assinatura.gateway_subscription_id
            and tipo_evento in EVENTOS_CONFIRMACAO_PAGAMENTO
            and not pagamento_conhecido
        ):
            # Chegou um pagamento confirmado de uma subscription
            # DIFERENTE da que já tínhamos salva -- acontece quando um
            # usuário past_due/blocked reabre o checkout ("Assinar
            # agora" continua disponível nesses status, de propósito,
            # pra dar chance de regularizar) em vez de esperar o Asaas
            # tentar cobrar de novo: isso cria uma SEGUNDA assinatura
            # recorrente no Asaas pro mesmo cliente. Só sabemos que a
            # nova é de verdade (paga) neste exato momento -- por isso
            # só troca/cancela aqui, nunca num evento de atraso ou
            # qualquer outro (evita destruir a assinatura antiga por
            # causa de um checkout novo que o usuário nem chegou a
            # pagar). Ver BillingService._substituir_gateway_subscription_id.
            BillingService._substituir_gateway_subscription_id(assinatura, subscription_id)
            assinatura_nova = True

        # Quando o payment confirmado veio de cartão, o Asaas costuma
        # incluir um objeto 'creditCard' com os últimos dígitos e a
        # bandeira -- guardamos só isso (nunca o número completo, que
        # nem é enviado) pra poder mostrar "Cartão final 4242" na tela
        # de assinatura. NÃO CONFIRMADO contra um payload real (ver
        # aviso em criar_pagamento_pix_ativacao sobre testar contra o
        # sandbox); se o nome do campo vier diferente, isto
        # simplesmente não preenche nada -- não quebra o resto do
        # processamento do webhook.
        # As colunas têm 4 (dígitos) e 30 (bandeira) caracteres: se o Asaas
        # mandar o número mascarado ("**** **** **** 4242"), um tipo
        # inesperado ou uma bandeira longa, o INSERT falharia no Postgres e o
        # webhook inteiro (inclusive a liberação do acesso) voltaria 500.
        # Guardamos só os 4 últimos dígitos e a bandeira cortada.
        credit_card = payment.get('creditCard')
        if assinatura and isinstance(credit_card, dict):
            digitos = re.sub(r'\D', '', str(credit_card.get('creditCardNumber') or ''))[-4:]
            if len(digitos) == 4:
                assinatura.cartao_ultimos_digitos = digitos
                bandeira = credit_card.get('creditCardBrand')
                assinatura.cartao_bandeira = str(bandeira)[:30] if bandeira else None

        g.pop('nfse_avisos_pendentes', None)
        if assinatura:
            status_antes = assinatura.status
            # Eventos SUBSCRIPTION_* não têm payment: passa a assinatura do
            # Asaas a que se referem, para _aplicar_evento conferir se é a atual.
            dados_evento = payment if payment else {'subscription': subscription_id}
            BillingService._aplicar_evento(assinatura, tipo_evento, dados_evento, assinatura_nova=assinatura_nova,
                                           agora=agora)
            logger.info(
                'Assinatura %s (usuario=%s): status %s -> %s (evento %s)',
                assinatura.id, assinatura.usuario_id, status_antes, assinatura.status, tipo_evento,
            )
            # Analytics ('subscription_started'): só na transição REAL pra
            # 'active' (conversão de verdade), nunca em cada renovação
            # mensal que já estava ativa -- e só depois que o commit logo
            # abaixo confirmar tudo, pra não contar um evento que acabou
            # não sendo persistido. Sem CPF/nome/e-mail/ID de usuário --
            # só valor, moeda e o código do plano (dado de produto, não
            # dado pessoal).
            deve_registrar_conversao = status_antes != 'active' and assinatura.status == 'active'
        else:
            deve_registrar_conversao = False
            # Antes só logava quando subscription_id OU external_reference
            # vinham preenchidos -- se os dois viessem vazios (payload
            # de formato diferente do esperado), passava batido em
            # silêncio total, sem tocar em nenhuma Assinatura e sem
            # deixar rastro nenhum no log pra investigar depois.
            logger.warning(
                'Webhook Asaas (subscription=%s, externalReference=%s, customer=%s) sem Assinatura correspondente no banco',
                subscription_id, external_reference, customer_id,
            )

        db.session.add(EventoWebhookAsaas(event_id=event_id, tipo_evento=tipo_evento_registro))
        try:
            db.session.commit()
        except IntegrityError:
            # O mesmo evento chegou em paralelo e a outra requisição ganhou
            # a corrida: o SELECT de idempotência acima não via nada, mas o
            # INSERT bate na unique de event_id. O rollback desfaz também as
            # alterações na Assinatura feitas por esta requisição (tudo vai
            # na mesma transação), então nada é aplicado duas vezes. Sem este
            # tratamento o Asaas recebia 500 e reenviava à toa.
            db.session.rollback()
            if EventoWebhookAsaas.query.filter_by(event_id=event_id).first():
                logger.info('Webhook Asaas %s processado em paralelo por outra requisição, ignorando', event_id)
                return True
            raise

        # Já com tudo gravado: agora é seguro avisar os admins de nota recusada.
        BillingService._notificar_admins_agendamento_nota()

        # Quem tem cortesia não é cobrado. O checkout do cartão vale 60 min:
        # se a pessoa abriu antes da cortesia e pagou depois, nasce uma
        # recorrência nova que conceder_cortesia não tinha como cancelar. O
        # mês pago vale; as próximas cobranças não.
        if (assinatura is not None and assinatura_nova and assinatura.gateway_subscription_id
                and assinatura.cancelado_em is None and assinatura.cortesia_vigente(agora)):
            BillingService._cancelar_recorrencia_nova_na_cortesia(assinatura)

        if deve_registrar_conversao:
            plano = assinatura.plano
            AnalyticsService.track(
                'subscription_started',
                value=(plano.preco_centavos / 100) if plano else None,
                currency='BRL',
                plano=plano.codigo if plano else None,
            )

        return True

    @staticmethod
    def _consultar_pagamento_na_api(payment: dict):
        """Reconsulta o pagamento direto na API do Asaas antes de liberar
        acesso. Devolve (confirmado, dados_da_api):
          (True, dict)  -> existe, está confirmado/recebido e bate com o evento
          (True, None)  -> verificação desligada/sem chave (testes/dev)
          (False, None) -> evento inconsistente: não aplicar, não reenviar
        Levanta ConfirmacaoPagamentoIndisponivelError se a API não puder ser
        consultada (o Asaas deve reenviar o evento depois)."""
        if not current_app.config.get('ASAAS_WEBHOOK_VERIFICAR_API', True):
            return True, None
        if not current_app.config.get('ASAAS_API_KEY'):
            logger.warning('ASAAS_API_KEY ausente: webhook aceito SEM reconsulta na API do Asaas')
            return True, None

        payment_id = (payment or {}).get('id')
        if not payment_id or not isinstance(payment_id, str) or not payment_id.replace('_', '').isalnum():
            logger.warning('Webhook de pagamento confirmado sem payment.id válido, ignorado')
            return False, None

        try:
            resp = requests.get(
                f'{BillingService._base_url()}/payments/{payment_id}',
                headers=BillingService._headers(),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise ConfirmacaoPagamentoIndisponivelError(str(exc)) from exc

        if resp.status_code == 404:
            logger.warning('Webhook Asaas: pagamento %s NÃO existe na API -- evento ignorado', payment_id)
            return False, None
        if resp.status_code != 200:
            raise ConfirmacaoPagamentoIndisponivelError(f'HTTP {resp.status_code} ao consultar pagamento')

        real = resp.json() or {}
        if real.get('status') not in STATUS_PAGAMENTO_CONFIRMADO:
            logger.warning(
                'Webhook Asaas: pagamento %s está %s na API (não confirmado) -- evento ignorado',
                payment_id, real.get('status'),
            )
            return False, None
        for campo in ('customer', 'subscription'):
            if payment.get(campo) and real.get(campo) != payment.get(campo):
                logger.warning(
                    'Webhook Asaas: pagamento %s divergente da API no campo %s -- evento ignorado',
                    payment_id, campo,
                )
                return False, None
        return True, real

    @staticmethod
    def _planos_elegiveis(usuario: User):
        """Planos que o usuário pode assinar: os do tipo dele e, para o
        professor, também o Plano Fit (cadastrado como plano de aluno, mas
        oferecido ao professor com até 2 alunos -- ver
        planos_disponiveis_professor)."""
        filtro = Plano.tipo_usuario == usuario.tipo_usuario
        if usuario.tipo_usuario == 'professor':
            filtro = db.or_(filtro, Plano.codigo == 'aluno_fit')
        return Plano.query.filter(filtro)

    @staticmethod
    def _plano_da_cobranca(assinatura: Assinatura, payment: dict):
        """Plano que o pagamento confirmado compra: o gravado na cobrança
        Pix (externalReference "<assinatura>:plano:<plano>") ou, sem ele
        (cartão, cobranças antigas), o de preço igual ao valor pago."""
        assinatura_ref, plano_ref = ler_referencia_externa((payment or {}).get('externalReference'))
        if plano_ref and assinatura_ref == assinatura.id:
            usuario = db.session.get(User, assinatura.usuario_id)
            plano = (
                BillingService._planos_elegiveis(usuario).filter(Plano.id == plano_ref).first()
                if usuario is not None else None
            )
            if plano is not None:
                return plano
            logger.warning('Assinatura %s: plano %s da cobrança %s não é elegível; usando o valor pago',
                           assinatura.id, plano_ref, (payment or {}).get('id'))
        return BillingService._plano_pelo_valor_pago(assinatura, payment)

    @staticmethod
    def _plano_pelo_valor_pago(assinatura: Assinatura, payment: dict):
        """Plano (ativo, entre os elegíveis do usuário) cujo preço é
        exatamente o valor do pagamento confirmado. None se o valor não veio
        no payload ou se não houver UM plano com esse preço (então o plano
        atual fica)."""
        valor = (payment or {}).get('value')
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            return None
        usuario = db.session.get(User, assinatura.usuario_id)
        if usuario is None:
            return None
        candidatos = BillingService._planos_elegiveis(usuario).filter(
            Plano.ativo.is_(True), Plano.preco_centavos == int(round(valor * 100)),
        ).all()
        return candidatos[0] if len(candidatos) == 1 else None

    @staticmethod
    def _aplicar_evento(assinatura: Assinatura, tipo_evento: str, payment: dict = None, assinatura_nova: bool = False,
                        agora: datetime | None = None):
        agora = agora or datetime.now(timezone.utc)
        if tipo_evento in EVENTOS_CONFIRMACAO_PAGAMENTO:
            pagamento_id = (payment or {}).get('id')
            if BillingService._conta_excluida(assinatura):
                # Pix gerado antes de excluir a conta e pago depois: o dinheiro
                # entrou (fica no histórico financeiro, com nota), mas a conta
                # não volta a existir -- avaliar o estorno pelo painel do Asaas.
                logger.warning(
                    'Pagamento %s confirmado para a conta EXCLUÍDA (assinatura %s): não reativa; avaliar estorno',
                    pagamento_id, assinatura.id,
                )
                if payment:
                    BillingService._registrar_pagamento_recebido(assinatura, payment)
                return
            if (pagamento_id and pagamento_id == assinatura.gateway_ultimo_pagamento_confirmado_id
                    and assinatura.status == 'canceled'):
                marca = EventoWebhookAsaas.query.filter_by(event_id=_id_marca_contestacao(pagamento_id)).first()
                if marca is not None:
                    # Contestação resolvida a favor do lojista: o acesso volta
                    # como era, sem estender o período (é o mesmo pagamento).
                    db.session.delete(marca)
                    assinatura.status = 'active'
                    sem_recorrencia = assinatura.forma_pagamento == 'cartao' and not assinatura.gateway_subscription_id
                    if sem_recorrencia:
                        # A assinatura de cartão foi apagada no Asaas depois da
                        # contestação: o mês pago volta, mas ninguém vai cobrar
                        # o próximo -- fica como cancelamento agendado e
                        # finalizar_cancelamentos_agendados encerra no fim.
                        # O cartão não guarda periodo_atual_fim (quem sabe a
                        # data é o Asaas) e sem ela o cron nunca encerraria:
                        # o fim é um mês depois da confirmação deste pagamento.
                        assinatura.cancelado_em = assinatura.cancelado_em or agora
                        if assinatura.periodo_atual_fim is None:
                            registro = PagamentoRecebido.query.filter_by(gateway_payment_id=pagamento_id).first()
                            confirmado = Assinatura._aware(registro.confirmado_em) if registro else agora
                            assinatura.periodo_atual_fim = _proximo_vencimento_mensal(confirmado)
                    elif marca.tipo_evento != TIPO_MARCA_CONTESTACAO_COM_CANCELAMENTO:
                        assinatura.cancelado_em = None
                    # (se a pessoa já tinha pedido o cancelamento antes da
                    # contestação, ele continua valendo: a assinatura de cartão
                    # já foi apagada no Asaas e o acesso vai até o fim do período)
                    assinatura.carencia_termina_em = None
                    assinatura.vencido_em = None
                    assinatura.ultima_notificacao_vencimento_dias = None
                    logger.info('Assinatura %s reativada: contestação do pagamento %s resolvida a favor do lojista',
                                assinatura.id, pagamento_id)
                    BillingService._registrar_pagamento_recebido(assinatura, payment)
                    return
            if pagamento_id and (
                pagamento_id == assinatura.gateway_ultimo_pagamento_confirmado_id
                or PagamentoRecebido.query.filter_by(gateway_payment_id=pagamento_id).first() is not None
            ):
                # Este pagamento JÁ foi contabilizado (inclusive um mês antigo
                # do cartão cujo RECEIVED chega ~30 dias depois do CONFIRMED) (Pix dispara CONFIRMED e
                # depois RECEIVED; o Asaas também reenvia eventos, e o painel
                # tem "reenviar"). Reprocessar estendia o período a cada
                # reenvio e reativava assinatura que já tinha vencido.
                logger.info(
                    'Evento %s ignorado p/ assinatura %s: pagamento %s já contabilizado (reenvio)',
                    tipo_evento, assinatura.id, pagamento_id,
                )
                BillingService._registrar_pagamento_recebido(assinatura, payment)
                return
            status_anterior = assinatura.status
            assinatura.status = 'active'
            assinatura.carencia_termina_em = None
            # Regularizou -- para a régua de notificações de vencimento
            # (ver _iniciar_atraso / notificar_vencimentos_pendentes).
            assinatura.vencido_em = None
            assinatura.ultima_notificacao_vencimento_dias = None
            # Pix é pagamento avulso (sem assinatura recorrente no
            # Asaas) -- cada confirmação vale por ~1 mês a partir de
            # AGORA. Cartão não usa periodo_atual_fim -- quem garante a
            # renovação dele é o próprio Asaas.
            # Quem decide é o TIPO DO PAGAMENTO confirmado (billingType), e
            # não o que está gravado na assinatura: gerar um Pix e não pagar
            # já troca forma_pagamento para 'pix', e a cobrança de cartão
            # do mês seguinte era tratada como Pix (cancelava a recorrência
            # do cartão no Asaas).
            tipo_pagamento = (payment or {}).get('billingType')
            if tipo_pagamento:
                eh_pix = tipo_pagamento == 'PIX'
            else:
                eh_pix = assinatura.forma_pagamento == 'pix'
            if eh_pix:
                if assinatura.forma_pagamento != 'pix':
                    assinatura.forma_pagamento = 'pix'
                # Um Pix NOVO foi pago: quem cancelou e voltou a pagar quer
                # continuar -- limpa o cancelamento agendado.
                # O mês novo conta do FIM do período já pago, se ele ainda
                # estiver valendo (ex.: troca de plano no meio do mês) --
                # antes contava de agora e a pessoa perdia os dias que
                # faltavam. Só com a assinatura ativa: estorno/chargeback
                # deixa status 'canceled' com o periodo_atual_fim antigo,
                # que não pode virar dias grátis. Vencido: conta de agora.
                periodo_pago = (
                    BillingService._periodo_pago_vigente(assinatura, agora)
                    if status_anterior == 'active' else None
                )
                assinatura.cancelado_em = None
                assinatura.periodo_atual_fim = _proximo_vencimento_mensal(periodo_pago or agora)
                assinatura.cartao_ultimos_digitos = None
                assinatura.cartao_bandeira = None
                if assinatura.gateway_subscription_id:
                    # Sobrou uma assinatura recorrente de CARTÃO de uma
                    # troca de forma de pagamento pra Pix (ver
                    # criar_pagamento_pix_ativacao) -- só cancela agora,
                    # que esse Pix confirmou de verdade.
                    BillingService._cancelar_subscription_asaas(
                        assinatura.gateway_subscription_id, assinatura.id,
                        motivo='troca de cartão para pix confirmada',
                    )
                    assinatura.gateway_subscription_id = None
            else:
                # Cartão pago: um cancelamento agendado antes (ou já
                # concluído, quando a pessoa volta e assina de novo) deixa
                # de valer -- sem isto, finalizar_cancelamentos_agendados
                # cancelava a assinatura nova na hora seguinte. O período
                # do cartão é controlado pelo Asaas, não por periodo_atual_fim
                # (sobra de Pix ou do cancelamento).
                assinatura.cancelado_em = None
                assinatura.periodo_atual_fim = None
            # O PLANO vale pelo que foi PAGO: gerar checkout não altera nada
            # (ver criar_pagamento_pix_ativacao / criar_assinatura_checkout).
            # Pix é cobrança avulsa -- cada um define o plano. No cartão só o
            # 1º pagamento da assinatura: as renovações seguem o plano atual
            # (que atualizar_valor_assinatura mantém em dia), senão uma fatura
            # antiga, gerada antes de um upgrade, rebaixaria o plano.
            renovacao_cartao = (
                not eh_pix and not assinatura_nova
                and assinatura.gateway_ultimo_pagamento_confirmado_id is not None
            )
            if not renovacao_cartao:
                plano_pago = BillingService._plano_da_cobranca(assinatura, payment)
                if plano_pago is not None and plano_pago.id != assinatura.plano_id:
                    logger.info(
                        'Assinatura %s: plano %s -> %s pelo valor pago (payment=%s)',
                        assinatura.id, assinatura.plano_id, plano_pago.id, (payment or {}).get('id'),
                    )
                    assinatura.plano_id = plano_pago.id
            if (
                not eh_pix
                and tipo_pagamento == 'CREDIT_CARD'
                and assinatura.forma_pagamento != 'cartao'
                and (payment or {}).get('subscription')
                and (payment or {}).get('subscription') == assinatura.gateway_subscription_id
            ):
                # Cobrança recorrente do cartão confirmada enquanto a
                # assinatura estava marcada como 'pix' (Pix gerado e não
                # pago): o cartão segue valendo -- restaura a forma.
                assinatura.forma_pagamento = 'cartao'
            if payment:
                # Marca qual payment foi o responsável por essa
                # ativação -- é contra esse id que um futuro evento de
                # atraso/cancelamento é comparado (ver
                # _deve_ignorar_evento_regressivo), pra não deixar uma
                # cobrança antiga e já substituída derrubar o plano.
                assinatura.gateway_ultimo_pagamento_confirmado_id = payment.get('id')
                BillingService._registrar_pagamento_recebido(assinatura, payment)
        elif tipo_evento in EVENTOS_ATRASO:
            if not BillingService._eh_da_recorrencia_atual(assinatura, payment):
                # Só a cobrança da assinatura de cartão em uso atrasa o plano.
                # Pix é avulso: um Pix gerado e não pago vence no dia seguinte
                # e o Asaas avisa -- isso derrubava quem está no trial ou paga
                # no cartão. O fim de um período Pix é tratado por
                # expirar_pix_vencidos, sem depender de webhook.
                logger.info(
                    'Evento %s ignorado p/ assinatura %s: cobrança %s não é da assinatura de cartão atual (%s)',
                    tipo_evento, assinatura.id, (payment or {}).get('id'), assinatura.gateway_subscription_id,
                )
            elif BillingService._deve_ignorar_evento_regressivo(assinatura, payment):
                logger.info(
                    'Evento %s ignorado p/ assinatura %s: período vigente (periodo_atual_fim=%s) já '
                    'garantido por outro pagamento (payment=%s, último confirmado=%s)',
                    tipo_evento, assinatura.id, assinatura.periodo_atual_fim,
                    (payment or {}).get('id'), assinatura.gateway_ultimo_pagamento_confirmado_id,
                )
            elif assinatura.status in ('blocked', 'canceled'):
                # Evento de atraso (cobrança antiga, reenvio ou outra cobrança
                # do mesmo cliente) NÃO reabre carência de quem já está
                # bloqueado ou cancelado: antes ele voltava a 'past_due' com
                # 3-15 dias de acesso novos a cada evento, sem pagar nada.
                # O acesso só volta com pagamento confirmado (PAYMENT_RECEIVED
                # / PAYMENT_CONFIRMED), que reativa a assinatura normalmente.
                logger.info(
                    'Evento %s ignorado p/ assinatura %s: já está %s e atraso não reabre carência (payment=%s)',
                    tipo_evento, assinatura.id, assinatura.status, (payment or {}).get('id'),
                )
            elif assinatura.status == 'past_due' and assinatura.carencia_termina_em is not None:
                # Já em atraso, com a carência correndo: o evento só confirma
                # o atraso. Não estende o prazo (idempotente se o mesmo evento
                # ou outra cobrança vencida chegar de novo).
                logger.info(
                    'Evento %s ignorado p/ assinatura %s: já está em atraso, carência mantida até %s (payment=%s)',
                    tipo_evento, assinatura.id, assinatura.carencia_termina_em, (payment or {}).get('id'),
                )
            else:
                BillingService._iniciar_atraso(assinatura, agora)
        elif tipo_evento in EVENTOS_CANCELAMENTO:
            motivo_ignorar = BillingService._motivo_ignorar_cancelamento(assinatura, tipo_evento, payment)
            if motivo_ignorar:
                logger.info('Evento %s ignorado p/ assinatura %s: %s (payment=%s)',
                            tipo_evento, assinatura.id, motivo_ignorar, (payment or {}).get('id'))
            elif BillingService._deve_ignorar_evento_regressivo(assinatura, payment):
                logger.info(
                    'Evento %s ignorado p/ assinatura %s: período vigente (periodo_atual_fim=%s) já '
                    'garantido por outro pagamento (payment=%s, último confirmado=%s)',
                    tipo_evento, assinatura.id, assinatura.periodo_atual_fim,
                    (payment or {}).get('id'), assinatura.gateway_ultimo_pagamento_confirmado_id,
                )
            else:
                status_antes = assinatura.status
                cancelamento_ja_pedido = assinatura.cancelado_em is not None
                assinatura.status = 'canceled'
                assinatura.cancelado_em = agora
                if tipo_evento == 'SUBSCRIPTION_DELETED':
                    # A assinatura de cartão não existe mais no Asaas: esquece o
                    # vínculo, para nada (nem uma contestação ganha depois)
                    # tratar como "cartão ativo" algo que ninguém está cobrando.
                    assinatura.gateway_subscription_id = None
                pagamento_id = (payment or {}).get('id')
                # A marca só guarda o que a contestação TIROU: quem já estava
                # cancelado não tem acesso a devolver.
                if (tipo_evento == 'PAYMENT_CHARGEBACK_REQUESTED' and pagamento_id
                        and status_antes in ('active', 'past_due', 'blocked')
                        and not EventoWebhookAsaas.query.filter_by(event_id=_id_marca_contestacao(pagamento_id)).first()):
                    db.session.add(EventoWebhookAsaas(
                        event_id=_id_marca_contestacao(pagamento_id),
                        tipo_evento=(TIPO_MARCA_CONTESTACAO_COM_CANCELAMENTO if cancelamento_ja_pedido
                                     else TIPO_MARCA_CONTESTACAO)))
        else:
            # Antes era logger.debug -- INVISÍVEL em produção, já que
            # app.logger está configurado pra nível INFO (ver app.py).
            # Foi exatamente isso que impediu diagnosticar o webhook
            # que chegou (200 OK) mas não ativou a assinatura: o tipo
            # de evento provavelmente caiu aqui sem deixar rastro nenhum.
            logger.info('Evento Asaas %s sem tratamento específico (assinatura %s inalterada)', tipo_evento, assinatura.id)

    @staticmethod
    def _registrar_pagamento_recebido(assinatura: Assinatura, payment: dict):
        """Grava uma linha em pagamentos_recebidos a partir do payload
        de payment do webhook de confirmação -- alimenta a tela
        financeira do admin (ver services/financeiro_service.py e
        routes/financeiro_routes.py). Idempotente via
        gateway_payment_id (índice único na tabela): se o Asaas mandar
        PAYMENT_CONFIRMED e depois PAYMENT_RECEIVED pra mesma cobrança
        (comum em Pix, que dispara os dois), só o primeiro grava.

        netValue (valor líquido após a taxa do Asaas) só vem preenchido
        em parte dos payloads -- quando ausente, taxa/líquido ficam
        None em vez de um valor inventado; a tela financeira soma só
        o que tiver taxa conhecida e sinaliza o restante (ver
        FinanceiroService.resumo_periodo)."""
        payment_id = payment.get('id')
        valor = payment.get('value')
        if not payment_id or valor is None:
            logger.warning(
                'Webhook Asaas de confirmação sem id/value em payment, pagamento não registrado no histórico financeiro. payment=%s',
                payment,
            )
            return
        if PagamentoRecebido.query.filter_by(gateway_payment_id=payment_id).first():
            return

        # Agenda a NFS-e desse pagamento -- roda uma única vez por
        # pagamento de verdade (não em reenvios do mesmo webhook),
        # já que esse trecho só é alcançado antes do INSERT em
        # PagamentoRecebido logo abaixo, com o dedup já checado acima.
        BillingService._agendar_nota_fiscal(payment_id, valor)

        valor_bruto_centavos = round(valor * 100)
        net_value = payment.get('netValue')
        valor_liquido_centavos = round(net_value * 100) if net_value is not None else None
        taxa_asaas_centavos = (
            valor_bruto_centavos - valor_liquido_centavos
            if valor_liquido_centavos is not None else None
        )

        billing_type = (payment.get('billingType') or '').upper()
        forma_pagamento = 'cartao' if billing_type == 'CREDIT_CARD' else 'pix'

        plano = assinatura.plano
        db.session.add(PagamentoRecebido(
            usuario_id=assinatura.usuario_id,
            plano_id=plano.id if plano else None,
            gateway_payment_id=payment_id,
            plano_codigo=plano.codigo if plano else None,
            tipo_usuario=assinatura.usuario.tipo_usuario if assinatura.usuario else None,
            forma_pagamento=forma_pagamento,
            valor_bruto_centavos=valor_bruto_centavos,
            taxa_asaas_centavos=taxa_asaas_centavos,
            valor_liquido_centavos=valor_liquido_centavos,
        ))

    @staticmethod
    def _nota_fiscal_existente(payment_id: str):
        """True se o pagamento já tem nota fiscal no Asaas (qualquer status
        menos CANCELED), False se não tem, None se não deu para consultar.
        GET /invoices?payment={id} -- https://docs.asaas.com/reference/listar-notas-fiscais
        (a chave da API precisa da permissão INVOICE:READ)."""
        try:
            resp = requests.get(
                f'{BillingService._base_url()}/invoices',
                params={'payment': payment_id, 'limit': 100},
                headers=BillingService._headers(),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            if resp.status_code != 200:
                logger.warning('Asaas respondeu %s ao listar notas do pagamento %s', resp.status_code, payment_id)
                return None
            notas = (resp.json() or {}).get('data') or []
        except (requests.RequestException, ValueError, AttributeError):
            logger.exception('Erro ao listar notas fiscais do pagamento %s', payment_id)
            return None
        return any(isinstance(n, dict) and n.get('status') != 'CANCELED' for n in notas)

    @staticmethod
    def _agendar_nota_fiscal(payment_id: str, valor: float):
        """Agenda a emissão automática da NFS-e de uma cobrança
        confirmada (Pix avulso ou parcela de assinatura por cartão --
        as duas passam por aqui via _registrar_pagamento_recebido,
        chamado de _aplicar_evento em todo evento de confirmação de
        pagamento). Usa POST /v3/invoices vinculado ao payment_id, que
        aproveita o serviço/alíquota já cadastrados em Notas Fiscais >
        Configurações no painel da Asaas -- ver as constantes
        CODIGO_SERVICO_MUNICIPAL_NFSE e DESCRICAO_SERVICO_NFSE acima.
        Documentação: https://docs.asaas.com/reference/agendar-nota-fiscal

        CODIGO_SERVICO_MUNICIPAL_NFSE ('01.05.01') é o valor confirmado
        em produção (ver comentário na constante, acima). Se a Asaas
        voltar a recusar o código ("CodigoServicoMunicipal" não
        localizado / GW000004), veja o histórico de valores já
        rejeitados mais abaixo antes de testar outro palpite.

        Atenção: resposta 2xx aqui só significa que a Asaas ACEITOU o
        agendamento. A emissão no Portal Nacional é assíncrona e pode
        falhar depois (ex: "Falha ao carregar opcao simples nacional",
        instabilidade do portal) sem nenhum erro neste ponto. Esse
        resultado chega por webhook (eventos INVOICE_*, tratados em
        processar_webhook/_registrar_evento_nota_fiscal) -- o webhook
        no painel da Asaas precisa estar inscrito nesses eventos. O id
        e o status da nota são logados aqui pra cruzar com esses
        eventos.

        Falha aqui NUNCA pode derrubar o processamento do webhook --
        só loga. Um pagamento confirmado precisa ficar registrado no
        banco mesmo que a nota falhe; a nota sempre pode ser emitida
        manualmente depois (Notas Fiscais > Cobranças > Emitir nota
        fiscal, mesmo fluxo manual já usado antes de existir isto).
        """
        if PAUSAR_EMISSAO_AUTOMATICA_NFSE:
            # Pausa manual (PAUSAR_EMISSAO_AUTOMATICA_NFSE = True), pra
            # usar se o CODIGO_SERVICO_MUNICIPAL_NFSE voltar a ser
            # recusado (ex: erro GW000004 -- "Código tributação
            # Municipal incorreto. Exemplo: 03.02.01 Informado: ...").
            # O formato exigido pela prefeitura de Jaraguá do Sul
            # (sistema IPM) é um código interno próprio deles --
            # precisa ser reconfirmado direto no Livro Eletrônico de
            # Serviços da prefeitura ou com o contador antes de
            # reativar. Enquanto pausado, emitir manualmente (Notas
            # Fiscais > Cobranças > Emitir nota fiscal). Reativar
            # virando a constante pra False.
            logger.info(
                'Emissão automática de nota fiscal pausada (payment=%s) -- '
                'ver comentário de PAUSAR_EMISSAO_AUTOMATICA_NFSE.',
                payment_id,
            )
            return
        # Reconciliação com o Asaas (depois de restaurar um backup): o
        # pagamento pode ter tido a nota agendada antes da perda de dados.
        # Só agenda se o Asaas confirmar que não há nota para ele; na
        # dúvida (erro ao consultar), não agenda e a reconciliação lista o
        # pagamento para conferir à mão -- nota duplicada é pior que faltar.
        reconciliacao = g.get('reconciliacao_asaas')
        if reconciliacao is not None:
            existe = BillingService._nota_fiscal_existente(payment_id)
            if existe is not False:
                motivo = 'já tem nota no Asaas' if existe else 'não deu para consultar as notas no Asaas'
                logger.info('Reconciliação: nota fiscal do pagamento %s não agendada (%s)', payment_id, motivo)
                reconciliacao.setdefault('nfse_puladas', []).append((payment_id, motivo))
                return
        competencia = reconciliacao.get('agora') if reconciliacao else None
        try:
            resp = requests.post(
                f'{BillingService._base_url()}/invoices',
                json={
                    'payment': payment_id,
                    'value': valor,
                    'serviceDescription': DESCRICAO_SERVICO_NFSE,
                    # Competência no fuso de São Paulo, não em UTC --
                    # ver _data_competencia_nfse.
                    'effectiveDate': _data_competencia_nfse(competencia),
                    'municipalServiceCode': CODIGO_SERVICO_MUNICIPAL_NFSE,
                    'municipalServiceName': DESCRICAO_SERVICO_NFSE,
                    # HISTÓRICO DE VALORES JÁ REJEITADOS (Portal
                    # Nacional, especificamente pra Jaraguá do Sul):
                    # '1.1103.22.00' (o NBS -- errado, tabela diferente)
                    # '1.05', '01.05.00' (variações do item da LC 116
                    # sem o detalhamento municipal)
                    # campo ausente -- erro "Descrição do Serviço vazia"
                    # '010501' (o próprio Código de Tributação Nacional
                    # da conta, usado pela Asaas como fallback quando
                    # nada é enviado -- também rejeitado, o que mostra
                    # que NÃO EXISTE conversão entre Código de
                    # Tributação Nacional e Código de Tributação
                    # Municipal de Jaraguá do Sul)
                    # '01.05.01' foi removido desta lista: é o valor
                    # atual, confirmado em produção (ver
                    # CODIGO_SERVICO_MUNICIPAL_NFSE no topo do arquivo).
                    # Exigido pela Asaas mesmo já havendo alíquota
                    # configurada no painel (confirmado por erro 400
                    # "Necessário informar os impostos da nota fiscal"
                    # na primeira chamada real) -- MEI não recolhe ISS
                    # por nota (embutido no DAS) nem detalha os
                    # federais (PIS/COFINS/CSLL/INSS/IR), por isso
                    # tudo zerado; ver alíquota configurada em Notas
                    # Fiscais > Configurações no painel da Asaas.
                    'taxes': {
                        'retainIss': False,
                        'iss': 0,
                        'cofins': 0,
                        'csll': 0,
                        'inss': 0,
                        'ir': 0,
                        'pis': 0,
                    },
                },
                headers=BillingService._headers(),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            if resp.status_code >= 300:
                logger.error(
                    'Asaas respondeu %s ao agendar nota fiscal do pagamento %s: %s',
                    resp.status_code, payment_id, resp.text,
                )
                BillingService._guardar_aviso_agendamento_nota(
                    payment_id, BillingService._motivo_recusa_asaas(resp),
                )
            else:
                # Só registra o id/status da nota aceita pela Asaas --
                # a emissão no Portal Nacional ainda pode falhar depois
                # (ver docstring); esse id é o que se cruza com os
                # eventos INVOICE_* e com o painel da Asaas.
                try:
                    dados = resp.json()
                except ValueError:
                    dados = {}
                dados = dados if isinstance(dados, dict) else {}
                logger.info(
                    'Nota fiscal agendada no Asaas: invoice=%s status=%s payment=%s',
                    dados.get('id'), dados.get('status'), payment_id,
                )
        except requests.RequestException:
            logger.exception('Erro de rede ao agendar nota fiscal do pagamento %s', payment_id)
            BillingService._guardar_aviso_agendamento_nota(
                payment_id, 'sem resposta do Asaas (erro de rede)',
            )

    @staticmethod
    def _motivo_recusa_asaas(resp) -> str:
        """Texto curto do motivo de uma recusa do Asaas: as descrições de
        `errors[]` quando vierem, senão só o código HTTP."""
        try:
            dados = resp.json()
        except ValueError:
            dados = {}
        erros = dados.get('errors') if isinstance(dados, dict) else None
        descricoes = [
            _texto(erro.get('description'))
            for erro in (erros if isinstance(erros, list) else [])
            if isinstance(erro, dict)
        ]
        descricoes = [d for d in descricoes if d]
        return '; '.join(descricoes) if descricoes else f'HTTP {resp.status_code}'

    @staticmethod
    def _guardar_aviso_agendamento_nota(payment_id, motivo):
        """Só ENFILEIRA o aviso (em flask.g, vale pela requisição). O envio
        real fica para depois do commit do webhook (ver
        _notificar_admins_agendamento_nota): este ponto roda NO MEIO da
        transação que ativa o plano e registra o pagamento, e criar a
        notificação faz commit (e, se falhar, rollback) -- gravaria o plano
        antes do registro de idempotência ou o descartaria."""
        try:
            g.setdefault('nfse_avisos_pendentes', []).append(
                {'payment_id': _texto(payment_id), 'motivo': _texto(motivo)},
            )
        except RuntimeError:
            # Fora de contexto de aplicação: nada a enfileirar (o log já saiu).
            pass

    @staticmethod
    def _notificar_admins_agendamento_nota():
        """Avisa os admins (sino do app) que o Asaas RECUSOU o agendamento
        da nota de um pagamento -- sem isto o erro só ficava no log do
        Railway e ninguém emitia a nota (caso real: a validação de
        PIS/COFINS de 21/10/2026 recusou notas por dias sem ninguém saber).
        Chamado só DEPOIS do commit do webhook. Best effort: nunca levanta."""
        avisos = g.pop('nfse_avisos_pendentes', None) or []
        if not avisos:
            return
        try:
            from services.notificacao_service import NotificacaoService

            admins = User.query.filter_by(is_admin=True).all()
            if not admins:
                logger.warning(
                    'Agendamento de nota recusado (%s), mas não há nenhum usuário admin para notificar',
                    ', '.join(a['payment_id'] for a in avisos),
                )
                return
            for aviso in avisos:
                payment_id = aviso['payment_id']
                mensagem = (
                    f"Motivo: {(aviso['motivo'] or 'sem detalhes')[:150]}. "
                    f"Pagamento {payment_id}. "
                    'Emita a nota manualmente em Asaas > Notas Fiscais > Cobranças.'
                )
                for admin in admins:
                    NotificacaoService.criar_ou_agrupar(
                        destinatario_id=admin.id,
                        remetente_id=None,
                        tipo='nota_fiscal_erro',
                        titulo='Nota fiscal não foi agendada',
                        mensagem=mensagem,
                        chave_agrupamento=f'nfse-agendar:{payment_id}' if payment_id else None,
                    )
        except Exception:
            db.session.rollback()
            logger.exception('Falha ao notificar os admins sobre agendamento de nota recusado')

    @staticmethod
    def _registrar_evento_nota_fiscal(tipo_evento: str, invoice: dict):
        """Loga um evento INVOICE_* do webhook do Asaas (nota fiscal).
        Só observabilidade -- não muda assinatura nem acesso. Erro de
        emissão (INVOICE_ERROR, ex: "Falha ao carregar opcao simples
        nacional") sai em ERROR com a descrição completa pra aparecer
        no log do Railway sem precisar abrir o painel da Asaas."""
        invoice = invoice if isinstance(invoice, dict) else {}
        campos = (
            tipo_evento, invoice.get('id'), invoice.get('status'),
            invoice.get('payment'), invoice.get('number'),
            invoice.get('statusDescription'),
        )
        mensagem = (
            'Nota fiscal Asaas: event=%s invoice=%s status=%s payment=%s '
            'number=%s statusDescription=%s'
        )
        if BillingService._nota_com_erro(tipo_evento, invoice):
            logger.error(mensagem, *campos)
        else:
            logger.info(mensagem, *campos)

    @staticmethod
    def _nota_com_erro(tipo_evento: str, invoice) -> bool:
        """True se o evento INVOICE_* indica que a emissão da nota falhou
        (INVOICE_ERROR, ou qualquer outro evento trazendo status ERROR)."""
        invoice = invoice if isinstance(invoice, dict) else {}
        return tipo_evento == 'INVOICE_ERROR' or invoice.get('status') == 'ERROR'

    @staticmethod
    def _notificar_admins_erro_nota(invoice):
        """Avisa TODOS os admins (sino/tela de notificações do app) que a
        emissão de uma NFS-e falhou, com o motivo devolvido pelo portal.

        Sem isto o erro só aparecia no log do Railway ou, depois, no
        painel da Asaas. Best effort: nunca levanta -- um problema aqui
        não pode derrubar o processamento do webhook (que já gravou o
        event_id antes de chegar neste ponto, então o Asaas não reenvia).

        Erros repetidos da MESMA nota dentro da janela de agrupamento
        (NotificacaoService.JANELA_AGRUPAMENTO_MINUTOS), enquanto a
        notificação ainda não foi lida, viram uma só com contador (Nx), e
        não uma linha por tentativa de emissão."""
        try:
            from services.notificacao_service import NotificacaoService

            invoice = invoice if isinstance(invoice, dict) else {}
            invoice_id = _texto(invoice.get('id'))
            pagamento_id = _texto(invoice.get('payment'))
            motivo = _texto(invoice.get('statusDescription')) or 'sem detalhes no evento'

            admins = User.query.filter_by(is_admin=True).all()
            if not admins:
                logger.warning(
                    'Erro na emissão da nota %s, mas não há nenhum usuário admin para notificar',
                    invoice_id,
                )
                return

            partes = [f'Motivo: {motivo[:150]}.']
            if invoice_id:
                partes.append(f'Nota {invoice_id}.')
            if pagamento_id:
                partes.append(f'Pagamento {pagamento_id}.')
            partes.append('Veja em Asaas > Notas Fiscais e use "Emitir agora".')
            mensagem = ' '.join(partes)

            for admin in admins:
                NotificacaoService.criar_ou_agrupar(
                    destinatario_id=admin.id,
                    remetente_id=None,
                    tipo='nota_fiscal_erro',
                    titulo='Erro na emissão de nota fiscal',
                    mensagem=mensagem,
                    chave_agrupamento=f'nfse:{invoice_id}' if invoice_id else None,
                )
        except Exception:
            db.session.rollback()
            logger.exception('Falha ao notificar os admins sobre erro de nota fiscal')

    @staticmethod
    def _cancelar_subscription_asaas(subscription_id: str, assinatura_id: int, motivo: str) -> bool:
        """DELETE /subscriptions/{id} no Asaas, best-effort: loga e
        retorna False se falhar, mas NUNCA levanta -- quem chama decide
        se isso deve impedir o resto do fluxo (normalmente não deve,
        ver usos em _substituir_gateway_subscription_id e
        criar_pagamento_pix_ativacao). 404 conta como sucesso (já não
        existe mais no Asaas -- nada a fazer)."""
        try:
            resp = requests.delete(
                f'{BillingService._base_url()}/subscriptions/{subscription_id}',
                headers=BillingService._headers(),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            if resp.status_code >= 300 and resp.status_code != 404:
                logger.error(
                    'Falha ao cancelar assinatura %s no Asaas (%s) da assinatura local %s: HTTP %s -- %s',
                    subscription_id, motivo, assinatura_id, resp.status_code, resp.text[:500],
                )
                return False
            logger.info(
                'Assinatura %s cancelada no Asaas (%s) da assinatura local %s',
                subscription_id, motivo, assinatura_id,
            )
            return True
        except requests.RequestException:
            logger.exception(
                'Erro de rede ao cancelar assinatura %s no Asaas (%s) da assinatura local %s -- '
                'pode ficar cobrando em duplicidade, checar manualmente no painel',
                subscription_id, motivo, assinatura_id,
            )
            return False

    @staticmethod
    def _substituir_gateway_subscription_id(assinatura: Assinatura, subscription_id_novo: str):
        """Troca o gateway_subscription_id salvo pelo novo, cancelando
        ANTES a assinatura antiga no Asaas (best-effort -- loga e segue
        mesmo se a chamada falhar, nunca impede a ativação da nova).

        Sem isso, um usuário past_due/blocked que reabre o checkout em
        vez de deixar o Asaas tentar cobrar de novo ficaria com DUAS
        assinaturas recorrentes ativas pro mesmo cliente: a antiga
        (ainda tentando cobrar um cartão que já sabemos que falha) e a
        nova (que acabou de confirmar). Resultado, sem essa troca:
        risco de cobrança duplicada todo mês, e a antiga fica órfã --
        cancelar_assinatura só conhece o id salvo aqui, então o usuário
        nunca consegue cancelar a que ficou pra trás pelo app."""
        antigo = assinatura.gateway_subscription_id
        BillingService._cancelar_subscription_asaas(
            antigo, assinatura.id, motivo=f'substituída por {subscription_id_novo}',
        )
        assinatura.gateway_subscription_id = subscription_id_novo

    @staticmethod
    def _conta_excluida(assinatura: Assinatura) -> bool:
        """Conta anonimizada a pedido do titular (PrivacidadeService.anonimizar_conta)."""
        usuario = db.session.get(User, assinatura.usuario_id)
        return usuario is not None and not usuario.ativo and (usuario.email or '').endswith('@removido.fitlog')

    @staticmethod
    def _eh_da_recorrencia_atual(assinatura: Assinatura, payment: dict = None) -> bool:
        """True se a cobrança pertence à assinatura de cartão em uso."""
        subscription = _texto((payment or {}).get('subscription'))
        return bool(subscription) and subscription == assinatura.gateway_subscription_id

    @staticmethod
    def _motivo_ignorar_cancelamento(assinatura: Assinatura, tipo_evento: str, payment: dict = None):
        """Motivo para NÃO cancelar a assinatura por um evento de
        EVENTOS_CANCELAMENTO, ou None para aplicar.

        - SUBSCRIPTION_DELETED só vale para a assinatura de cartão em uso
          (uma antiga, já substituída por um checkout novo, não derruba a nova).
        - Estorno/contestação/exclusão de cobrança só vale para a cobrança que
          liberou o acesso atual (gateway_ultimo_pagamento_confirmado_id):
          apagar um Pix abandonado ou devolver um mês antigo do cartão não
          cancela o mês pago. Sem esse registro (dados antigos), vale para
          quem está pagando (active/past_due/blocked), nunca para trial."""
        if tipo_evento == 'SUBSCRIPTION_DELETED':
            if not BillingService._eh_da_recorrencia_atual(assinatura, payment):
                return 'não é a assinatura de cartão atual'
            return None
        payment_id = (payment or {}).get('id')
        ultimo = assinatura.gateway_ultimo_pagamento_confirmado_id
        if ultimo:
            return None if payment_id == ultimo else 'não é a cobrança que liberou o acesso atual'
        if assinatura.status in ('active', 'past_due', 'blocked'):
            return None
        return 'nenhuma cobrança confirmada nesta assinatura'

    @staticmethod
    def _deve_ignorar_evento_regressivo(assinatura: Assinatura, payment: dict = None) -> bool:
        """Decide se um evento de atraso/cancelamento (EVENTOS_ATRASO /
        EVENTOS_CANCELAMENTO) deve ser IGNORADO em vez de regredir o
        status da assinatura.

        Motivo: Pix é pagamento avulso -- cada cobrança gerada é um
        `payment` novo no Asaas, mas todas ficam ligadas ao MESMO
        registro de Assinatura (via gateway_customer_id). Se uma
        cobrança antiga nunca foi paga (ou foi cancelada) e o usuário
        já pagou uma cobrança MAIS NOVA que ativou o plano, o webhook
        de vencimento/cancelamento da cobrança antiga pode chegar
        DEPOIS -- o Asaas não garante ordem de entrega. Sem essa
        checagem, esse webhook atrasado derrubava (past_due/canceled)
        um plano que já está pago e dentro do período de 30 dias.

        Só ignora quando:
        1. existe um período pago vigente (periodo_atual_fim no
           futuro -- só é preenchido pelo fluxo Pix; cartão nunca usa
           esse campo, então pra cartão esta função sempre retorna
           False e o evento é aplicado normalmente, como sempre foi); E
        2. o evento não é sobre a cobrança que gerou essa ativação
           (payment.id diferente de gateway_ultimo_pagamento_confirmado_id,
           ou sem id nenhum pra comparar -- neste caso, mais seguro não
           regredir um período que sabemos estar pago).

        Se o evento FOR sobre a própria cobrança vigente (ex: reembolso
        do pagamento que ativou o período atual), aplica normalmente --
        não existe "cobrança antiga" aqui, é a atual sendo revertida."""
        agora = datetime.now(timezone.utc)
        periodo_fim = assinatura.periodo_atual_fim
        # SQLite (usado nos testes) não preserva timezone em colunas
        # DateTime(timezone=True) -- ao reconsultar, o valor volta sem
        # tzinfo. Em produção (Postgres) isso não acontece, mas trata
        # de qualquer forma por segurança: assume UTC (é sempre o que
        # este campo é gravado como, ver agora = datetime.now(timezone.utc)
        # em todo o resto deste arquivo).
        if periodo_fim is not None and periodo_fim.tzinfo is None:
            periodo_fim = periodo_fim.replace(tzinfo=timezone.utc)
        periodo_vigente = periodo_fim and periodo_fim > agora
        if not periodo_vigente:
            return False
        payment_id = (payment or {}).get('id')
        if not payment_id:
            return True
        return payment_id != assinatura.gateway_ultimo_pagamento_confirmado_id

    @staticmethod
    def _cobranca_ativa() -> bool:
        """False = modo grátis de lançamento (ConfiguracaoService). Os jobs
        periódicos que cobram, expiram ou avisam sobre plano consultam isto
        e não fazem nada enquanto a cobrança estiver desligada -- senão
        mandariam "faça upgrade"/"seu plano expirou" para quem hoje usa
        tudo de graça, e a carência de quem não pagou correria à toa."""
        from services.configuracao_service import ConfiguracaoService
        return ConfiguracaoService.cobranca_ativa()

    @staticmethod
    def _marco_notificacao_vencimento(dias: int) -> int | None:
        """Maior marco da régua (DIAS_NOTIFICACAO_VENCIMENTO_FIXOS e,
        depois, a cada DIAS_NOTIFICACAO_VENCIMENTO_INTERVALO_FINAL dias)
        que já foi atingido com `dias` dias de atraso, ou None se ainda
        não chegou no primeiro. Permite recuperar um aviso cujo dia exato
        o cron perdeu (falha/atraso) em vez de pulá-lo para sempre."""
        atingidos = [m for m in DIAS_NOTIFICACAO_VENCIMENTO_FIXOS if m <= dias]
        ultimo_fixo = DIAS_NOTIFICACAO_VENCIMENTO_FIXOS[-1]
        if dias > ultimo_fixo:
            passos = (dias - ultimo_fixo) // DIAS_NOTIFICACAO_VENCIMENTO_INTERVALO_FINAL
            if passos:
                atingidos.append(ultimo_fixo + passos * DIAS_NOTIFICACAO_VENCIMENTO_INTERVALO_FINAL)
        return max(atingidos) if atingidos else None

    @staticmethod
    def _deve_notificar_vencimento(dias: int) -> bool:
        """dias: quantos dias inteiros se passaram desde vencido_em.
        True nos dias fixos da régua (1, 2, 3, 6, 9, 12, 15, 18), e daí
        em diante a cada DIAS_NOTIFICACAO_VENCIMENTO_INTERVALO_FINAL
        dias (28, 38, 48, ...)."""
        if dias in DIAS_NOTIFICACAO_VENCIMENTO_FIXOS:
            return True
        ultimo_fixo = DIAS_NOTIFICACAO_VENCIMENTO_FIXOS[-1]
        if dias > ultimo_fixo:
            return (dias - ultimo_fixo) % DIAS_NOTIFICACAO_VENCIMENTO_INTERVALO_FINAL == 0
        return False

    @staticmethod
    def notificar_vencimentos_pendentes() -> int:
        """Job periódico (1x/dia): notifica na tela de notificações
        in-app quem está past_due ou blocked por atraso de pagamento,
        no ritmo de _deve_notificar_vencimento -- mensagem suave, sem
        tom de cobrança, só lembrando que o plano venceu e como
        regularizar. Para sozinho quando o pagamento confirma de novo
        (vencido_em é zerado em _aplicar_evento) ou quando o usuário
        cancela de propósito (nunca chega a ter vencido_em setado,
        já que isso só acontece via _iniciar_atraso, disparado por
        atraso de pagamento, nunca por cancelamento voluntário).

        Idempotente: se rodar mais de uma vez no mesmo dia, não duplica
        a notificação (ver ultima_notificacao_vencimento_dias)."""
        from services.notificacao_service import NotificacaoService
        if not BillingService._cobranca_ativa():
            logger.info('Modo grátis: notificações de vencimento puladas')
            return 0
        agora = datetime.now(timezone.utc)
        candidatas = Assinatura.query.filter(
            Assinatura.status.in_(('past_due', 'blocked')),
            Assinatura.vencido_em.isnot(None),
        ).all()
        total = 0
        for assinatura in candidatas:
            if assinatura.cortesia_vigente(agora):
                continue  # o acesso segue pela cortesia: "seu plano expirou" não se aplica
            vencido_em = assinatura.vencido_em
            if vencido_em.tzinfo is None:
                vencido_em = vencido_em.replace(tzinfo=timezone.utc)
            dias = (agora.date() - vencido_em.date()).days
            if dias <= 0:
                continue
            marco = BillingService._marco_notificacao_vencimento(dias)
            if marco is None:
                continue
            # Já avisou este marco (ou um posterior)? Não repete. Se o cron
            # perdeu o dia exato de um marco, o aviso sai no próximo run.
            if (assinatura.ultima_notificacao_vencimento_dias or 0) >= marco:
                continue
            NotificacaoService._criar(
                destinatario_id=assinatura.usuario_id,
                remetente_id=None,
                tipo='plano_vencido',
                titulo='Seu plano expirou',
                mensagem=(
                    'Seu plano expirou, faça uma nova assinatura para '
                    'aproveitar todos os recursos do FitLog.'
                ),
                url='/billing/minha-assinatura',
            )
            assinatura.ultima_notificacao_vencimento_dias = marco
            db.session.commit()
            total += 1
        return total

    @staticmethod
    def _iniciar_atraso(assinatura: Assinatura, agora: datetime):
        """Move a assinatura pra 'past_due' e calcula até quando a
        carência aguenta antes de bloquear de vez -- extraído de
        _aplicar_evento (webhook de atraso de cartão) pra ser
        reaproveitado também por expirar_pix_vencidos (fim do período
        de um pagamento Pix avulso, sem nenhum webhook envolvido)."""
        assinatura.status = 'past_due'
        # Professor pagando Pró/Premium tem carência maior (15 dias)
        # antes de perder acesso aos alunos -- o restante (aluno, ou
        # professor no Plano Fit) usa a carência padrão de 3 dias.
        plano_codigo = assinatura.plano.codigo if assinatura.plano else None
        dias_carencia = (
            CARENCIA_DIAS_PROFESSOR_GESTAO if plano_codigo in PLANOS_GESTAO_PROFESSOR
            else CARENCIA_DIAS_PADRAO
        )
        assinatura.carencia_termina_em = agora + timedelta(days=dias_carencia)
        # Marca o dia 0 da régua de notificações de vencimento -- só se
        # ainda não tiver um (não reinicia a contagem por engano se essa
        # função for chamada de novo enquanto já está em atraso), e já
        # dispara a primeira notificação NA HORA (dia 0) -- o resto da
        # régua (dias 1, 2, 3, 6, 9...) é coberta por
        # notificar_vencimentos_pendentes, que roda 1x/dia.
        if not assinatura.vencido_em:
            assinatura.vencido_em = agora
            assinatura.ultima_notificacao_vencimento_dias = 0
            if assinatura.cortesia_vigente(agora):
                return  # o acesso segue pela cortesia: nada a avisar
            from services.notificacao_service import NotificacaoService
            NotificacaoService._criar(
                destinatario_id=assinatura.usuario_id,
                remetente_id=None,
                tipo='plano_vencido',
                titulo='Seu plano expirou',
                mensagem=(
                    'Seu plano expirou, faça uma nova assinatura para '
                    'aproveitar todos os recursos do FitLog.'
                ),
                url='/billing/minha-assinatura',
            )

    @staticmethod
    def reabrir_carencias_apos_modo_gratis() -> int:
        """Chamado quando o admin religa a cobrança (ConfiguracaoService.
        set_cobranca_ativa). No modo grátis os jobs não andam e todo mundo
        tem acesso; quem estava em carência (past_due) chegava à volta da
        cobrança com o prazo vencido há dias e era bloqueado na hora
        seguinte, sem aviso. Aqui a carência recomeça a contar de agora
        (mesmo prazo de sempre: 3 dias, ou 15 para Pró/Premium) -- igual
        aos períodos Pix vencidos no modo grátis, que só entram em carência
        a partir da volta. Nunca encurta uma carência mais longa."""
        agora = datetime.now(timezone.utc)
        total = 0
        for assinatura in Assinatura.query.filter(Assinatura.status == 'past_due').all():
            codigo = assinatura.plano.codigo if assinatura.plano else None
            dias = CARENCIA_DIAS_PROFESSOR_GESTAO if codigo in PLANOS_GESTAO_PROFESSOR else CARENCIA_DIAS_PADRAO
            nova = agora + timedelta(days=dias)
            atual = Assinatura._aware(assinatura.carencia_termina_em)
            if atual is None or atual < nova:
                assinatura.carencia_termina_em = nova
                total += 1
        db.session.commit()
        if total:
            logger.info('%d carência(s) reaberta(s) ao religar a cobrança', total)
        return total

    @staticmethod
    def expirar_carencias_vencidas():
        """Job periódico (ex: a cada hora): move para 'blocked' quem
        esgotou a carência de pagamento atrasado sem regularizar (3 dias
        pro Plano Fit, 15 dias pro Pró/Premium -- o prazo já foi
        calculado em carencia_termina_em quando o atraso foi registrado,
        então este job só compara contra a data, sem recalcular nada).
        Não é feito dentro de acesso_premium_ativo() -- esse método só
        LÊ o status; quem escreve é sempre um processo explícito
        (webhook ou este job), nunca uma leitura incidental.

        Cada assinatura é bloqueada por um UPDATE condicional (ver
        _transicionar): se o webhook reativou a conta entre o SELECT e a
        escrita, ela não é bloqueada. Não faz nada no modo grátis."""
        if not BillingService._cobranca_ativa():
            logger.info('Modo grátis: expiração de carências pulada')
            return 0
        agora = datetime.now(timezone.utc)
        filtros = [
            Assinatura.status == 'past_due',
            Assinatura.carencia_termina_em.isnot(None),
            Assinatura.carencia_termina_em <= agora,
        ]
        ids = [i for (i,) in db.session.query(Assinatura.id).filter(*filtros).all()]
        total = 0
        for assinatura_id in ids:
            try:
                if BillingService._transicionar(assinatura_id, filtros, 'blocked'):
                    total += 1
                db.session.commit()
            except Exception:
                db.session.rollback()
                logger.exception('Falha ao bloquear carência vencida (assinatura=%s)', assinatura_id)
        if total:
            logger.info('%d assinatura(s) movida(s) para blocked por carência vencida', total)
        return total

    @staticmethod
    def expirar_pix_vencidos():
        """Job periódico (ex: a cada hora, junto com
        expirar_carencias_vencidas): Pix não tem débito automático, só
        webhook quando alguém PAGA -- nada avisa quando um período
        Pix simplesmente TERMINA sem ninguém pagar de novo. Por isso
        este job precisa varrer ativamente as assinaturas via Pix cujo
        periodo_atual_fim já passou e iniciar a carência de atraso
        (mesma lógica/prazos de sempre -- ver _iniciar_atraso), como se
        fosse um evento de atraso vindo do gateway.

        Cada assinatura é "reivindicada" por um UPDATE condicional
        (active -> past_due, ver _transicionar) antes de _iniciar_atraso
        rodar; um pagamento confirmado no meio do caminho vence a corrida.
        Não faz nada no modo grátis: a carência só começa a contar quando
        a cobrança for ligada."""
        if not BillingService._cobranca_ativa():
            logger.info('Modo grátis: expiração de períodos Pix pulada')
            return 0
        agora = datetime.now(timezone.utc)
        filtros = [
            Assinatura.status == 'active',
            Assinatura.forma_pagamento == 'pix',
            Assinatura.cancelado_em.is_(None),  # cancelamento agendado vira 'canceled' em finalizar_cancelamentos_agendados, sem carência
            Assinatura.periodo_atual_fim.isnot(None),
            Assinatura.periodo_atual_fim <= agora,
        ]
        ids = [i for (i,) in db.session.query(Assinatura.id).filter(*filtros).all()]
        total = 0
        for assinatura_id in ids:
            try:
                if not BillingService._transicionar(assinatura_id, filtros, 'past_due'):
                    db.session.rollback()
                    continue  # mudou de estado (ex: pagou) desde o SELECT
                assinatura = db.session.get(Assinatura, assinatura_id)
                db.session.refresh(assinatura)
                BillingService._iniciar_atraso(assinatura, agora)
                db.session.commit()
                # NotificacaoService._criar faz rollback da sessão inteira se
                # falhar -- nesse caso a reivindicação some e a assinatura
                # volta a 'active', então o próximo run tenta de novo.
                db.session.refresh(assinatura)
                if assinatura.status == 'past_due' and assinatura.vencido_em is not None:
                    total += 1
                else:
                    logger.error('Pix vencido não pôde ser movido para past_due (assinatura=%s); novo try no próximo run', assinatura_id)
            except Exception:
                db.session.rollback()
                logger.exception('Falha ao iniciar atraso Pix (assinatura=%s)', assinatura_id)
        if total:
            logger.info('%d assinatura(s) Pix movida(s) para past_due por período vencido', total)
        return total
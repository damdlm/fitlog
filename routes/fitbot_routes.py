"""Rotas do FitBot — assistente virtual de treino (chat com IA)"""

import logging

from flask import Blueprint, jsonify
from flask_login import current_user, login_required

from extensions import limiter
from flask import current_app
from services.billing_service import BillingService
from services.fitbot_context_service import FitBotContextService
from services.fitbot_limite_service import FitBotLimiteService
from services.fitbot_service import FitBotService
from services.privacidade_service import PrivacidadeService
from services.tela_controlada_service import TelaControladaService
from utils.validators import corpo_json_objeto, texto_de

fitbot_bp = Blueprint("fitbot", __name__)
logger = logging.getLogger(__name__)

# Tamanho máximo aceito para a imagem em base64 (~1.5 MB).
# A imagem já chega comprimida (~800x800) do front-end; isso aqui é
# só uma trava de segurança contra payloads fora do esperado.
MAX_IMAGEM_BASE64_CHARS = 2_000_000

# Mesmo limite do campo no chat (maxlength em templates/base.html).
MAX_MENSAGEM_CHARS = 1000

# Cada mensagem anterior reenviada como contexto é cortada aqui: ela conta
# como texto pago na IA, e o corpo da requisição aceita até 16 MB.
MAX_HISTORICO_CHARS = 2000


def _historico_valido(historico):
    """Só os itens no formato esperado ({"papel", "texto"}), com o texto
    limitado."""
    if not isinstance(historico, list):
        return []
    return [
        {"papel": item.get("papel"), "texto": texto_de(item, "texto")[:MAX_HISTORICO_CHARS]}
        for item in historico[-20:] if isinstance(item, dict) and texto_de(item, "texto")
    ]


# O Gemini free só libera 15 requisições por minuto NO TOTAL da chave
# de API — ou seja, dividido entre todos os usuários do app ao mesmo
# tempo. Por isso o limite abaixo é aplicado de forma GLOBAL (mesma
# chave para todo mundo), não por usuário/IP, para nunca estourar a
# cota gratuita mesmo com vários alunos usando o FitBot ao mesmo tempo.
def _chave_global_fitbot():
    return "fitbot-chat-global"


# O limite global acima protege a cota da API, mas sozinho não impede
# que um único usuário consuma as 12 requisições/minuto disponíveis
# para todo mundo. Este segundo limite, por usuário, garante que
# ninguém sozinho tome o espaço dos demais -- sem mudar o limite
# global nem nada do comportamento do FitBot em si (modelo, prompt,
# resposta).
def _chave_por_usuario_fitbot():
    return f"fitbot-chat-user-{current_user.id}"


# Antes da autorização, a rota só devolve o pedido dela, sem chamar a IA:
# não gasta uma das mensagens do minuto.
def _sem_autorizacao():
    return not PrivacidadeService.tem_consentimento_fitbot(current_user.id)


@fitbot_bp.route("/dados")
@login_required
def dados_para_sugestoes():
    """O que existe para o FitBot consultar: o chat só sugere pergunta sobre
    a ficha, o último treino ou os alunos de quem tem esse dado."""
    return jsonify(FitBotContextService.dados_disponiveis(current_user))


@fitbot_bp.route("/chat", methods=["POST"])
@login_required
@limiter.limit(lambda: current_app.config.get("FITBOT_LIMITE_GLOBAL", "12 per minute"),
               key_func=_chave_global_fitbot, exempt_when=_sem_autorizacao)
@limiter.limit(lambda: current_app.config.get("FITBOT_LIMITE_USUARIO", "8 per minute"),
               key_func=_chave_por_usuario_fitbot, exempt_when=_sem_autorizacao)
def chat():
    """
    Recebe uma mensagem (e opcionalmente uma foto em base64) e devolve
    a resposta do FitBot.

    Body JSON esperado:
        {
            "mensagem": "texto digitado pelo usuário",
            "imagem_base64": "opcional, já comprimida pelo front-end",
            "historico": [{"papel": "usuario"|"bot", "texto": "..."}],
            "aluno_id": "opcional, só relevante para professores"
        }

    "aluno_id" nunca é usado diretamente como fonte da consulta -- o
    service sempre revalida a permissão (vínculo professor/aluno ativo,
    ou admin) contra a sessão autenticada antes de usar esse valor.
    """
    # Gate de consentimento LGPD: o FitBot manda mensagens/fotos/dados de
    # treino para processamento por IA de terceiros (Groq/Gemini) -- essa
    # é a única operação do app que exige consentimento específico do
    # titular (Art. 7º, I da LGPD), diferente do resto do sistema, que se
    # sustenta em execução de contrato. Sem consentimento ainda registrado
    # (ou já revogado em Meu Perfil), devolve um sinal específico para o
    # front-end mostrar o aviso -- sem custo de request/instalar nada
    # novo, e sem nunca chamar o serviço de IA sem consentimento.
    if not PrivacidadeService.tem_consentimento_fitbot(current_user.id):
        return jsonify({
            "ok": False,
            "consentimento_necessario": True,
            "resposta": (
                "O FitBot usa IA externa (Groq/Google Gemini/OpenAI) para responder -- "
                "suas mensagens, seu nome, os dados de treino e, se você "
                "registra, a evolução do seu peso são enviados para esse "
                "processamento. Você concorda em continuar?"
            ),
        }), 200

    # Gate de assinatura: quem usa o FitBot para si mesmo (aluno OU
    # professor treinando por conta própria) precisa de trial válido ou
    # Plano Fit pessoal ativo -- SE o admin tiver marcado a tela
    # 'fitbot' como bloqueada (ver models.py:TelaControlada); se estiver
    # livre, todo mundo logado usa sem exigir plano. Só admin nunca é
    # bloqueado aqui -- inclusive quando um professor usa o FitBot em
    # nome de um aluno (via aluno_id abaixo), a regra de cobrança que
    # vale é a do PRÓPRIO professor (Plano Fit pessoal dele), não a do
    # aluno consultado -- ver services/billing_service.py:usuario_tem_acesso_premium.
    if (not current_user.is_admin and TelaControladaService.esta_bloqueada('fitbot')
            and not BillingService.usuario_tem_acesso_premium(current_user)):
        return jsonify({
            "ok": False,
            "resposta": "Assine o Plano Fit para continuar conversando com o FitBot.",
        }), 403

    dados = corpo_json_objeto()

    mensagem = texto_de(dados, "mensagem")
    imagem_base64 = texto_de(dados, "imagem_base64")

    aluno_id = dados.get("aluno_id")
    try:
        aluno_id = int(aluno_id) if aluno_id is not None else None
    except (TypeError, ValueError, OverflowError):
        aluno_id = None

    if not mensagem and not imagem_base64:
        return jsonify({"ok": False, "resposta": "Digite uma pergunta ou envie uma foto do equipamento."}), 400

    if len(mensagem) > MAX_MENSAGEM_CHARS:
        return jsonify({"ok": False, "resposta": "Mensagem muito longa. Tenta resumir sua dúvida."}), 400

    if imagem_base64 and len(imagem_base64) > MAX_IMAGEM_BASE64_CHARS:
        return jsonify({"ok": False, "resposta": "Essa imagem ficou grande demais. Tenta novamente."}), 400

    historico = _historico_valido(dados.get("historico"))

    # Cotas diárias por usuário e teto mensal do app (Admin > FitBot). Checado
    # só depois das validações acima, para mensagem inválida não contar, e
    # antes de chamar a IA, para quem passou do limite não gerar custo.
    bloqueio = FitBotLimiteService.verificar(current_user, com_foto=bool(imagem_base64))
    if bloqueio:
        return jsonify({"ok": False, "limite_atingido": bloqueio["motivo"], "resposta": bloqueio["resposta"]}), 429

    resultado = FitBotService.get_resposta(
        mensagem=mensagem,
        imagem_base64=imagem_base64,
        historico=historico,
        aluno_id=aluno_id,
    )

    if resultado.get("ok"):
        # Só resposta entregue conta na cota: falha do provedor de IA não
        # gasta mensagem de ninguém.
        FitBotLimiteService.registrar(current_user.id, modo=resultado.get("modo"))
        saldo = FitBotLimiteService.restantes(current_user)
        if not imagem_base64:
            saldo.pop("fotos_restantes_hoje", None)
        resultado.update(saldo)
        FitBotLimiteService.avisar_se_perto_do_teto()

    status = 200 if resultado.get("ok") else 503
    return jsonify(resultado), status
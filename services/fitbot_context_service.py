"""
FitBotContextService — camada de contexto do FitBot.

Responsabilidade única: dado (mensagem do usuário, user_id), decidir quais
dados reais são necessários e montar um contexto estruturado (dict, pronto
para virar JSON) para o LLM. Nunca busca "tudo" -- só o que a intenção da
pergunta exige.

REGRA DE SEGURANÇA (não negociável):
O `user_id` usado em TODAS as consultas desta camada é sempre recebido
como parâmetro, já resolvido pelo backend a partir da sessão autenticada
(ver BaseService.get_current_user_id() / get_target_user_id() e a rota
/fitbot/chat). Este módulo nunca lê um user_id do texto da mensagem, do
histórico da conversa ou de qualquer outro dado vindo do front-end --
mesmo que a mensagem do usuário peça isso explicitamente ("me mostre os
dados do usuário 15"). O isolamento é garantido aqui pela query, não pelo
prompt.
"""

from services.cardio import volume_da_serie
import logging
import unicodedata
from datetime import datetime, timedelta, timezone

from services.base_service import CacheService
from services.versao_service import VersaoService
from services.registro_service import RegistroService
from services.estatistica_service import EstatisticaService
from services.exercicio_service import ExercicioService
from services.dashboard_service import DashboardService

logger = logging.getLogger(__name__)

# Intenções suportadas (classificação simples por palavra-chave --
# suficiente pro caso de uso; não há necessidade de um classificador
# mais complexo aqui).
TREINO_ATUAL = "TREINO_ATUAL"
HISTORICO = "HISTORICO"
EVOLUCAO = "EVOLUCAO"
ESTATISTICAS = "ESTATISTICAS"
PERFIL = "PERFIL"
PROGNOSTICO_ALUNOS = "PROGNOSTICO_ALUNOS"
DUVIDA_GERAL = "DUVIDA_GERAL"

MAX_EXERCICIOS_POR_TREINO_CONTEXTO = 15
MAX_SESSOES_HISTORICO = 10
MAX_SESSOES_RESUMO = 3
CONTEXTO_CACHE_TTL_SEGUNDOS = 60



def _serie_para_contexto(s):
    """Série para o resumo que o FitBot recebe. Cardio: tempo/km/intensidade."""
    if s.eh_cardio:
        return {
            "cardio": True,
            "minutos": round(s.duracao_segundos / 60, 1),
            "distancia_km": float(s.distancia_km) if s.distancia_km is not None else None,
            "intensidade": s.intensidade,
        }
    return {"carga": float(s.carga), "repeticoes": s.repeticoes}


def _resumo_das_series(series):
    """Resumo de uma sessão de um exercício: maior carga (força) ou
    tempo/distância (cardio, services/cardio.py)."""
    cardio = [s for s in series if s.eh_cardio]
    if cardio:
        return {"cardio": True, **{k: v for k, v in _serie_para_contexto(cardio[0]).items() if k != "cardio"}}
    forca = [s for s in series if s.carga is not None]
    if not forca:
        return {"series": len(series)}
    top = max(forca, key=lambda s: (float(s.carga), s.repeticoes or 0))
    return {
        "series": len(forca),
        "maior_carga": float(top.carga),
        "repeticoes_na_maior_carga": top.repeticoes,
    }

def _normalizar(texto):
    """minúsculas + remove acentos, pra comparar 'Supino Reto' com 'supino'."""
    texto = (texto or "").lower().strip()
    texto = "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )
    return texto


def _formatar_data(dt):
    """Só a data (sem hora) -- é o que importa pro usuário e economiza
    tokens no contexto enviado ao LLM (item 15 da spec)."""
    if not dt:
        return None
    if hasattr(dt, "date"):
        return dt.date().isoformat()
    return str(dt)


class FitBotContextService:
    """Monta o contexto estruturado enviado ao FitBot, por intenção."""

    # ------------------------------------------------------------------
    # Ponto de entrada
    # ------------------------------------------------------------------
    @staticmethod
    def montar_contexto(mensagem, user_id):
        """
        Monta o contexto (dict) para `mensagem`, restrito exclusivamente
        aos dados de `user_id`. Retorna None se não houver dados
        relevantes (o FitBot então responde só com conhecimento geral).

        `user_id` deve ser um valor já validado pelo backend -- nunca
        repasse aqui um id vindo diretamente do front-end sem checar
        permissão antes (ver BaseService.get_target_user_id).
        """
        if not user_id:
            return None

        intencao = FitBotContextService.identificar_intencao(mensagem)

        try:
            if intencao == TREINO_ATUAL:
                dados = FitBotContextService._contexto_treino_atual(user_id)
            elif intencao == HISTORICO:
                dados = FitBotContextService._contexto_historico(mensagem, user_id)
            elif intencao == EVOLUCAO:
                dados = FitBotContextService._contexto_evolucao(mensagem, user_id)
            elif intencao == ESTATISTICAS:
                dados = FitBotContextService._contexto_estatisticas(user_id)
            elif intencao == PERFIL:
                dados = FitBotContextService._contexto_perfil(user_id)
            elif intencao == PROGNOSTICO_ALUNOS:
                dados = FitBotContextService._contexto_prognostico_alunos(user_id)
            else:
                dados = None
        except Exception as e:
            # Falha ao montar contexto nunca deve derrubar a conversa --
            # o FitBot simplesmente segue sem esses dados extras.
            logger.warning(
                "FitBot: falha ao montar contexto (%s) para user_id=%s: %s",
                intencao, user_id, e,
            )
            dados = None

        # Resumo curto que vai em TODA mensagem (ver _contexto_resumo):
        # antes, só uma palavra-chave certa ("evolu", "histórico"...) fazia
        # o FitBot receber dados reais -- "como estou indo no supino?" caía
        # como dúvida geral e era respondida sem olhar o treino do usuário.
        try:
            resumo = FitBotContextService._contexto_resumo(mensagem, user_id)
        except Exception as e:
            logger.warning("FitBot: falha ao montar resumo para user_id=%s: %s", user_id, e)
            resumo = None

        if not dados and not resumo:
            return None

        contexto = {"intencao": intencao}
        if resumo:
            contexto["resumo"] = resumo
        if dados:
            contexto.update(dados)
        return contexto

    @staticmethod
    def dados_disponiveis(usuario):
        """{'ficha', 'treino', 'alunos'}: True para o que há de verdade."""
        from models import db, AlunoProfessor, RegistroTreino, TreinoVersao, VersaoExercicio

        def existe(consulta):
            return bool(db.session.query(consulta.exists()).scalar())

        versao = VersaoService.get_ativa(user_id=usuario.id)
        return {
            "ficha": versao is not None and existe(
                VersaoExercicio.query.join(TreinoVersao, VersaoExercicio.treino_versao_id == TreinoVersao.id)
                .filter(TreinoVersao.versao_id == versao.id)),
            "treino": existe(RegistroTreino.query.filter_by(user_id=usuario.id)),
            "alunos": usuario.is_professor() and existe(
                AlunoProfessor.query.filter_by(professor_id=usuario.id, ativo=True)),
        }

    # ------------------------------------------------------------------
    # Classificação de intenção
    # ------------------------------------------------------------------
    @staticmethod
    def identificar_intencao(mensagem):
        texto = _normalizar(mensagem)

        # Menção a "alunos" (plural) só faz sentido do lado do professor
        # -- nenhuma outra intenção usa essa palavra, então basta ela
        # aparecer (sozinha ou combinada com termos como "prognostico",
        # "panorama", "parados" etc.) pra identificar o pedido de visão
        # agregada, sem depender de bater uma frase exata.
        if "alunos" in texto or "prognostico" in texto:
            return PROGNOSTICO_ALUNOS

        if any(p in texto for p in (
            "evolu", "progred", "progressao", "progresso",
            "melhorei", "piorei", "aumentei", "diminui", "regredi",
            "melhorando", "piorando", "estagn", "como estou indo", "to indo",
        )):
            return EVOLUCAO

        if any(p in texto for p in (
            "quantas vezes", "frequencia", "quantos treinos",
            "qual musculo", "grupo muscular", "mais treinado",
            "estatistica", "resumo do mes", "resumo da semana",
        )):
            return ESTATISTICAS

        if any(p in texto for p in (
            "ultima vez", "ultimo treino", "historico",
            "quando foi", "semana passada", "fiz no", "fiz em",
            "fez no", "fez em", "registrei", "maior carga", "recorde",
            "quanto eu fiz", "quanto fiz", "quanto ele fez", "quanto ela fez",
            "quanto voce fez",
        )):
            return HISTORICO

        if any(p in texto for p in (
            "meu perfil", "meus dados", "meu peso", "minha altura", "meu objetivo",
        )):
            return PERFIL

        if any(p in texto for p in (
            "treino de hoje", "treino atual", "meu treino", "qual treino",
            "que treino e hoje", "o que treino hoje", "meus exercicios de hoje",
        )):
            return TREINO_ATUAL

        return DUVIDA_GERAL

    # ------------------------------------------------------------------
    # PERFIL
    # ------------------------------------------------------------------
    @staticmethod
    def _contexto_perfil(user_id):
        from models import db, User

        usuario = db.session.get(User, user_id)
        if not usuario:
            return None
        return {"usuario": {"nome": usuario.nome_completo or usuario.username}}

    # ------------------------------------------------------------------
    # PROGNOSTICO_ALUNOS (só professor -- visão agregada de todos os
    # alunos vinculados, nunca de um aluno específico)
    # ------------------------------------------------------------------
    @staticmethod
    def _contexto_prognostico_alunos(user_id):
        """
        Contexto agregado dos alunos de um professor, para o FitBot
        montar um prognóstico (quem está indo bem, quem precisa de
        atenção, aderência geral etc.).

        Só faz sentido para professores: `user_id` aqui é sempre o
        próprio usuário autenticado (nunca um `aluno_id` -- não existe
        "prognóstico dos alunos" de outro professor, nem de um aluno
        avulso). Se `user_id` não for de um professor, retorna None e
        o FitBot simplesmente ignora essa intenção, respondendo de
        forma genérica (mesmo comportamento de qualquer outra intenção
        sem dados disponíveis).

        Reaproveita inteiramente DashboardService.dados_professor(), a
        mesma agregação (e o mesmo cache de 60s) que já alimenta o
        dashboard operacional do professor -- nenhuma query nova.
        """
        from models import db, User

        usuario = db.session.get(User, user_id)
        if not usuario or not usuario.is_professor():
            return None

        dashboard = DashboardService.dados_professor(user_id)
        if not dashboard or not dashboard.get("total_alunos"):
            return None

        aderencia = dashboard.get("aderencia") or {}
        atencao = dashboard.get("alunos_atencao") or {}
        revisao = dashboard.get("treinos_revisao") or {}

        return {
            "professor": {"nome": usuario.nome_completo or usuario.username},
            "total_alunos": dashboard.get("total_alunos"),
            "alunos_novos_mes": dashboard.get("alunos_novos_mes"),
            "treinaram_hoje": dashboard.get("treinaram_hoje"),
            "aderencia_pct_ultimos_30_dias": aderencia.get("pct"),
            "aderencia_pct_30_dias_anteriores": aderencia.get("pct_anterior"),
            "alunos_precisando_atencao": {
                # 7+ dias sem treinar (ou nunca treinaram) -- ver
                # DashboardService.DIAS_SEM_TREINAR_ATENCAO.
                "total": atencao.get("total"),
                "detalhe": [
                    {
                        "nome": item["nome"],
                        "dias_sem_treinar": item["dias_parado"],
                        "nunca_treinou": item["nunca_treinou"],
                    }
                    for item in (atencao.get("itens") or [])
                ],
            },
            "planos_de_treino_desatualizados": {
                # versão ativa há 60+ dias sem revisão -- ver
                # DashboardService.DIAS_VERSAO_SEM_REVISAO.
                "total": revisao.get("total"),
                "detalhe": [
                    {
                        "nome": item["nome"],
                        "dias_sem_revisao": item["dias_sem_revisao"],
                        "versao_atual": item["numero_versao"],
                    }
                    for item in (revisao.get("itens") or [])
                ],
            },
        }

    # ------------------------------------------------------------------
    # TREINO ATUAL
    # ------------------------------------------------------------------
    @staticmethod
    def _contexto_treino_atual(user_id):
        from models import db, User

        usuario = db.session.get(User, user_id)
        if not usuario:
            return None

        versao_ativa = VersaoService.get_ativa(user_id=user_id)
        if not versao_ativa:
            return None

        treinos = VersaoService.get_treinos(versao_ativa.id, user_id=user_id)
        if not treinos:
            return None

        # Antes: 1 VersaoService.get_exercicios() por treino dentro do loop
        # (mesmo N+1 do professor/aluno — ver VersaoService.get_exercicios_
        # agrupados_por_treino). Toda mensagem do FitBot passa por aqui,
        # então isso rodava a cada mensagem enviada.
        exercicios_por_treino_id = VersaoService.get_exercicios_agrupados_por_treino(user_id=user_id)

        treinos_ctx = []
        for codigo, dados in treinos.items():
            exercicios = exercicios_por_treino_id.get(dados.get("id"), [])
            if not exercicios:
                continue
            exercicios_ctx = [
                {"nome": ex.nome, "musculo": getattr(ex, "musculo", None)}
                for ex in exercicios[:MAX_EXERCICIOS_POR_TREINO_CONTEXTO]
                if getattr(ex, "nome", None)
            ]
            if not exercicios_ctx:
                continue
            treinos_ctx.append({
                "codigo": codigo,
                "nome": dados.get("nome") or codigo,
                "exercicios": exercicios_ctx,
            })

        if not treinos_ctx:
            return None

        return {
            "usuario": {"nome": usuario.nome_completo or usuario.username},
            "versao_ativa": {
                "numero": versao_ativa.numero_versao,
                "divisao": versao_ativa.divisao,
                "data_inicio": versao_ativa.data_inicio.isoformat() if versao_ativa.data_inicio else None,
            },
            "treino_atual": treinos_ctx,
        }

    # ------------------------------------------------------------------
    # RESUMO (enviado em toda mensagem)
    # ------------------------------------------------------------------
    @staticmethod
    def _contexto_resumo(mensagem, user_id):
        """Visão curta e barata em tokens do usuário: treinos da versão
        ativa (só nomes), último treino feito, frequência recente e, se a
        mensagem citar um exercício dele, as últimas sessões desse
        exercício. A parte que não depende da mensagem fica em cache por
        60s (o FitBot costuma receber várias mensagens seguidas)."""
        cache_key = f"fitbot_context:{user_id}:resumo"
        base = CacheService.get(cache_key)
        if base is None:
            base = FitBotContextService._resumo_base(user_id) or {}
            CacheService.set(cache_key, base, ttl_seconds=CONTEXTO_CACHE_TTL_SEGUNDOS)

        resumo = dict(base)
        exercicio = FitBotContextService._encontrar_exercicio_pela_mensagem(mensagem, user_id)
        if exercicio:
            registros = RegistroService.get_por_exercicio(exercicio.id, limite=MAX_SESSOES_RESUMO, user_id=user_id)
            sessoes = []
            for r in registros:
                series = list(r.series)
                if not series:
                    continue
                sessoes.append({"data": _formatar_data(r.data_registro), **_resumo_das_series(series)})
            resumo["exercicio_citado"] = {
                "nome": exercicio.nome,
                "ultimas_sessoes": sessoes,
            } if sessoes else {
                "nome": exercicio.nome,
                "observacao": "Nenhum registro deste exercício ainda.",
            }
        # Sem treino na versão ativa, sem registro e sem exercício citado,
        # o resumo só teria nome e data -- não ajuda e gasta tokens.
        tem_dados = (
            resumo.get("treinos_da_versao_ativa")
            or resumo.get("ultimo_treino")
            or resumo.get("exercicio_citado")
            or resumo.get("peso_corporal")
        )
        return resumo if tem_dados else None

    @staticmethod
    def _resumo_base(user_id):
        from models import db, RegistroTreino, User
        from sqlalchemy.orm import selectinload

        usuario = db.session.get(User, user_id)
        if not usuario:
            return None

        resumo = {"usuario": usuario.nome_completo or usuario.username}

        versao = VersaoService.get_ativa(user_id=user_id)
        if versao:
            treinos = VersaoService.get_treinos(versao.id, user_id=user_id) or {}
            exercicios_por_treino_id = VersaoService.get_exercicios_agrupados_por_treino(user_id=user_id)
            resumo["treinos_da_versao_ativa"] = [
                {
                    "codigo": codigo,
                    "nome": dados.get("nome") or codigo,
                    "exercicios": [
                        ex.nome for ex in exercicios_por_treino_id.get(dados.get("id"), [])[:MAX_EXERCICIOS_POR_TREINO_CONTEXTO]
                        if getattr(ex, "nome", None)
                    ],
                }
                for codigo, dados in treinos.items()
            ]

        ultimo = (
            RegistroTreino.query.filter(RegistroTreino.user_id == user_id)
            .order_by(RegistroTreino.data_registro.desc())
            .first()
        )
        if ultimo:
            dia = ultimo.data_registro.date()
            do_dia = (
                RegistroTreino.query.options(selectinload(RegistroTreino.series))
                .filter(
                    RegistroTreino.user_id == user_id,
                    db.func.date(RegistroTreino.data_registro) == dia,
                )
                .limit(MAX_EXERCICIOS_POR_TREINO_CONTEXTO)
                .all()
            )
            exercicios = []
            for r in do_dia:
                ex = r.exercicio or r.exercicio_base
                series = list(r.series)
                if not ex or not series:
                    continue
                exercicios.append({"nome": ex.nome, **_resumo_das_series(series)})
            treino_ref = ultimo.treino_ref
            resumo["ultimo_treino"] = {
                "data": dia.isoformat(),
                "treino": f"{treino_ref.codigo} - {treino_ref.nome_treino}" if treino_ref else None,
                "exercicios": exercicios,
            }
            resumo["dias_treinados_ultimos_7_dias"] = FitBotContextService._dias_treinados_desde(user_id, dias=7)
            resumo["dias_treinados_ultimos_30_dias"] = FitBotContextService._dias_treinados_desde(user_id, dias=30)
        else:
            resumo["ultimo_treino"] = None

        # Peso corporal (services/peso_service.py): média de 7 dias e a
        # variação dela em ~4 semanas -- responde "estou emagrecendo?".
        from services.peso_service import PesoService
        tendencia = PesoService.tendencia(user_id, minimo_dias=28)
        if tendencia:
            resumo["peso_corporal"] = {
                "media_7_dias_kg": tendencia["media7"],
                "ultima_pesagem": {"data": tendencia["ultima_data"], "kg": tendencia["ultimo_peso"]},
                "variacao_da_media_kg": tendencia["variacao"],
                "variacao_em_dias": tendencia["dias_comparados"],
                "total_pesagens": tendencia["total_pesagens"],
            }

        # Data local (antes era a de UTC: depois das 21h já dava "amanhã").
        from services.estatistica_service import EstatisticaService
        resumo["data_de_hoje"] = EstatisticaService.hoje_brasil().isoformat()
        return resumo

    # ------------------------------------------------------------------
    # Localizar exercício citado na mensagem (entre os exercícios que
    # o próprio usuário já tem em algum treino/histórico -- nunca busca
    # no catálogo global inteiro pra isso).
    # ------------------------------------------------------------------
    @staticmethod
    def _encontrar_exercicio_pela_mensagem(mensagem, user_id):
        texto = _normalizar(mensagem)
        candidatos = ExercicioService.get_exercicios_dos_treinos(user_id=user_id)

        melhor, melhor_pontuacao = None, 0
        for ex in candidatos:
            nome_norm = _normalizar(ex.nome)
            palavras = [p for p in nome_norm.split() if len(p) > 2]
            if not palavras:
                continue
            pontuacao = sum(1 for p in palavras if p in texto)
            if pontuacao > melhor_pontuacao:
                melhor_pontuacao, melhor = pontuacao, ex

        return melhor if melhor_pontuacao > 0 else None

    # ------------------------------------------------------------------
    # HISTÓRICO
    # ------------------------------------------------------------------
    @staticmethod
    def _contexto_historico(mensagem, user_id):
        exercicio = FitBotContextService._encontrar_exercicio_pela_mensagem(mensagem, user_id)
        if not exercicio:
            return None

        registros = RegistroService.get_por_exercicio(exercicio.id, limite=MAX_SESSOES_HISTORICO, user_id=user_id)
        if not registros:
            return {
                "exercicio": exercicio.nome,
                "sessoes": [],
                "observacao": "Nenhum registro encontrado para este exercício ainda.",
            }

        sessoes = []
        for r in registros:
            series = [_serie_para_contexto(s) for s in r.series]
            if not series:
                continue
            sessoes.append({
                "data": _formatar_data(r.data_registro),
                "series": series,
            })

        return {"exercicio": exercicio.nome, "sessoes": sessoes}

    # ------------------------------------------------------------------
    # EVOLUÇÃO
    # ------------------------------------------------------------------
    @staticmethod
    def _contexto_evolucao(mensagem, user_id):
        exercicio = FitBotContextService._encontrar_exercicio_pela_mensagem(mensagem, user_id)

        if exercicio:
            registros = RegistroService.get_por_exercicio(exercicio.id, limite=MAX_SESSOES_HISTORICO, user_id=user_id)
            if not registros:
                return {
                    "exercicio": exercicio.nome,
                    "observacao": "Ainda não há registros suficientes deste exercício para avaliar evolução.",
                }

            # get_por_exercicio vem do mais recente pro mais antigo;
            # inverte pra comparação cronológica (primeiro -> último).
            pontos = []
            for r in reversed(registros):
                series_cardio = [s for s in r.series if s.eh_cardio]
                if series_cardio:
                    s0 = series_cardio[0]
                    pontos.append({
                        "data": _formatar_data(r.data_registro),
                        "minutos": round(s0.duracao_segundos / 60, 1),
                        "distancia_km": float(s0.distancia_km) if s0.distancia_km is not None else None,
                    })
                    continue
                cargas = [float(s.carga) for s in r.series if s.carga is not None]
                if not cargas:
                    continue
                pontos.append({
                    "data": _formatar_data(r.data_registro),
                    "carga_maxima": max(cargas),
                    "volume": sum(volume_da_serie(s) for s in r.series),
                })

            if not pontos:
                return {
                    "exercicio": exercicio.nome,
                    "observacao": "Ainda não há registros suficientes deste exercício para avaliar evolução.",
                }

            return {
                "exercicio": exercicio.nome,
                "evolucao_por_sessao": pontos,
                "primeira_carga_maxima_registrada": pontos[0]["carga_maxima"],
                "ultima_carga_maxima_registrada": pontos[-1]["carga_maxima"],
            }

        # Sem exercício específico citado -> evolução geral de volume
        # (últimos 30 dias corridos), reaproveitando o mesmo cálculo já
        # usado na tela de estatísticas.
        progresso = EstatisticaService.get_progresso_ultimos_30_dias(user_id=user_id)
        if not progresso:
            return {"observacao": "Ainda não há registros suficientes nos últimos 30 dias para avaliar evolução."}

        dias = [
            {
                "data": str(p.dia),
                "volume_total": float(p.volume_total or 0),
                "carga_media": float(p.carga_media or 0),
            }
            for p in progresso
        ]
        return {"evolucao_volume_ultimos_30_dias": dias}

    # ------------------------------------------------------------------
    # ESTATÍSTICAS
    # ------------------------------------------------------------------
    @staticmethod
    def _contexto_estatisticas(user_id):
        cache_key = f"fitbot_context:{user_id}:estatisticas:30d"
        cache_hit = CacheService.get(cache_key)
        if cache_hit is not None:
            return cache_hit

        por_musculo = EstatisticaService.calcular_por_musculo(user_id=user_id)
        treinos_7_dias = FitBotContextService._dias_treinados_desde(user_id, dias=7)
        treinos_30_dias = FitBotContextService._dias_treinados_desde(user_id, dias=30)

        musculos_ctx = sorted(
            (
                {
                    "musculo": nome,
                    "qtd_registros": dados.get("qtd_registros", 0),
                    "volume_total": dados.get("volume_total", 0),
                }
                for nome, dados in por_musculo.items()
                if dados.get("qtd_registros", 0) > 0
            ),
            key=lambda m: m["volume_total"],
            reverse=True,
        )[:10]

        if not musculos_ctx and not treinos_7_dias and not treinos_30_dias:
            return None

        resultado = {
            "dias_treinados_ultimos_7_dias": treinos_7_dias,
            "dias_treinados_ultimos_30_dias": treinos_30_dias,
            "volume_por_musculo": musculos_ctx,
        }
        CacheService.set(cache_key, resultado, ttl_seconds=CONTEXTO_CACHE_TTL_SEGUNDOS)
        return resultado

    @staticmethod
    def _dias_treinados_desde(user_id, dias):
        """Quantos dias distintos, nos últimos `dias` dias corridos, o
        usuário tem ao menos um RegistroTreino -- usado pra responder
        perguntas de frequência ("quantas vezes treinei essa semana?")."""
        from models import db, RegistroTreino
        from sqlalchemy import func

        limite = datetime.now(timezone.utc) - timedelta(days=dias)
        total = (
            db.session.query(func.count(func.distinct(func.date(RegistroTreino.data_registro))))
            .filter(RegistroTreino.user_id == user_id, RegistroTreino.data_registro >= limite)
            .scalar()
        )
        return total or 0
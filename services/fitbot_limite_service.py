"""Limites de uso e números do FitBot (tela Admin > FitBot).

- Cota diária por usuário (mensagens e fotos) e teto mensal do app inteiro
  (mensagens e US$ estimados), editáveis pelo admin
  (models.py:ConfiguracaoApp.fitbot_*). Admin não tem limite.
- Ao passar de 80% e ao chegar em 100% do teto, os admins são avisados uma
  vez por mês (notificação e e-mail).
- Conta mensagens respondidas com sucesso (models.py:FitBotMensagem) --
  falha do provedor de IA não gasta a cota de ninguém.
- "Hoje" e "este mês" seguem o horário de Brasília, que é como o usuário
  enxerga o dia.
- Custo estimado: tokens já registrados por chamada (FitBotChamada)
  multiplicados pelo preço de cada provedor.
"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, or_, update

from models import db, ConfiguracaoApp, FitBotChamada, FitBotMensagem, User
from utils.format_utils import formatar_datahora_br
from .base_service import CacheService
from .configuracao_service import ConfiguracaoService

logger = logging.getLogger(__name__)

FUSO = ZoneInfo('America/Sao_Paulo')
_CACHE_KEY_LIMITES = 'configuracao_app:fitbot_limites:v2'
_CACHE_TTL_SEGUNDOS = 300

# Preço em US$ por milhão de tokens (entrada, saída), por provedor -- só
# para a estimativa e o teto em US$. Conta como se tudo fosse pago, mesmo o
# que saiu na cota grátis. Os valores padrão são os de 27/12/2026
# para os modelos configurados (Groq gpt-oss-120b, Gemini flash-lite,
# OpenAI gpt-4o-mini); confira na tabela de cada provedor e, se mudarem,
# ajuste pela variável de ambiente FITBOT_PRECOS_JSON, ex.:
#   {"groq": [0.33, 0.71], "gemini": [0.30, 2.50], "openai_reserva": [0.15, 0.60]}
PRECOS_PADRAO_USD_POR_MILHAO = {
    'groq': (0.33, 0.71),
    'gemini': (0.30, 2.50),
    'openai_reserva': (0.15, 0.60),
}

LIMITE_MAXIMO_CONFIGURAVEL = 1_000_000
TETO_USD_MAXIMO = 10_000
AVISAR_COM_PCT = 80
PROVEDORES = ('groq', 'gemini', 'openai_reserva')
_MANTER = object()


def _precos():
    precos = dict(PRECOS_PADRAO_USD_POR_MILHAO)
    bruto = os.getenv('FITBOT_PRECOS_JSON', '').strip()
    if bruto:
        try:
            for provedor, valores in json.loads(bruto).items():
                entrada, saida = float(valores[0]), float(valores[1])
                precos[str(provedor)] = (entrada, saida)
        except (ValueError, TypeError, IndexError, AttributeError):
            logger.warning('FITBOT_PRECOS_JSON inválida; usando os preços padrão.')
    return precos


def _inicio_do_dia_utc(agora=None):
    agora = (agora or datetime.now(timezone.utc)).astimezone(FUSO)
    return agora.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _inicio_do_mes_utc(agora=None):
    agora = (agora or datetime.now(timezone.utc)).astimezone(FUSO)
    return agora.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _normalizar_limite(valor):
    """'' / None / 0 = sem limite. Número inteiro positivo = limite.
    Levanta ValueError para texto inválido ou negativo."""
    if valor is None:
        return None
    if isinstance(valor, str):
        valor = valor.strip()
        if not valor:
            return None
    try:
        numero = int(valor)
    except (TypeError, ValueError):
        raise ValueError('Use um número inteiro (ou deixe em branco para sem limite).')
    if numero < 0 or numero > LIMITE_MAXIMO_CONFIGURAVEL:
        raise ValueError(f'O limite precisa estar entre 0 e {LIMITE_MAXIMO_CONFIGURAVEL}.')
    return numero or None


def _normalizar_teto_usd(valor):
    """'' / None / 0 = sem teto. Aceita "20", "20,50" e "20.50"."""
    texto = str(valor if valor is not None else '').strip().replace('US$', '').strip().replace(',', '.')
    if not texto:
        return None
    try:
        numero = round(float(texto), 2)
    except ValueError:
        raise ValueError('O teto em dólar precisa ser um valor como 20 ou 20,50.')
    if not 0 <= numero <= TETO_USD_MAXIMO:   # recusa também "nan" e "inf"
        raise ValueError(f'O teto em dólar precisa estar entre 0 e {TETO_USD_MAXIMO}.')
    return numero or None


class FitBotLimiteService:

    # ------------------------------------------------------------------
    # Limites (configuração)
    # ------------------------------------------------------------------
    @staticmethod
    def get_limites():
        """{'diario', 'mensal', 'fotos': int|None, 'teto_usd': float|None}.
        Lido a cada mensagem do FitBot, por isso cacheado (muda só quando o
        admin salva)."""
        cache = CacheService.get(_CACHE_KEY_LIMITES)
        if isinstance(cache, dict):
            return cache
        config = ConfiguracaoService._obter_ou_criar()
        limites = {
            'diario': config.fitbot_limite_diario_usuario,
            'mensal': config.fitbot_limite_mensal_total,
            'fotos': config.fitbot_limite_diario_fotos,
            'teto_usd': float(config.fitbot_teto_mensal_usd) if config.fitbot_teto_mensal_usd else None,
        }
        CacheService.set(_CACHE_KEY_LIMITES, limites, ttl_seconds=_CACHE_TTL_SEGUNDOS)
        return limites

    @staticmethod
    def set_limites(diario, mensal, fotos=_MANTER, teto_usd=_MANTER):
        """Salva os limites vindos do formulário do admin. Levanta
        ValueError com mensagem pronta para o usuário se algum for
        inválido (nada é salvo nesse caso)."""
        diario = _normalizar_limite(diario)
        mensal = _normalizar_limite(mensal)
        fotos = fotos if fotos is _MANTER else _normalizar_limite(fotos)
        teto_usd = teto_usd if teto_usd is _MANTER else _normalizar_teto_usd(teto_usd)
        config = ConfiguracaoService._obter_ou_criar()
        antes = (config.fitbot_limite_mensal_total, float(config.fitbot_teto_mensal_usd or 0))
        if fotos is not _MANTER:
            config.fitbot_limite_diario_fotos = fotos
        if teto_usd is not _MANTER:
            config.fitbot_teto_mensal_usd = teto_usd
        config.fitbot_limite_diario_usuario = diario
        config.fitbot_limite_mensal_total = mensal
        db.session.flush()
        tetos = (config.fitbot_limite_mensal_total, float(config.fitbot_teto_mensal_usd or 0))
        if tetos != antes:
            config.fitbot_alerta = None   # com teto novo, os avisos valem de novo
        db.session.commit()
        CacheService.invalidate(_CACHE_KEY_LIMITES)
        limites = FitBotLimiteService.get_limites()
        logger.info('Limites do FitBot alterados pelo admin: %s', limites)
        return limites

    # ------------------------------------------------------------------
    # Cota (usada pela rota /fitbot/chat)
    # ------------------------------------------------------------------
    @staticmethod
    def contar_do_usuario_hoje(user_id, so_fotos=False):
        consulta = db.session.query(func.count(FitBotMensagem.id)).filter(
            FitBotMensagem.user_id == user_id, FitBotMensagem.criado_em >= _inicio_do_dia_utc())
        if so_fotos:
            consulta = consulta.filter(FitBotMensagem.modo == 'imagem')
        return consulta.scalar() or 0

    @staticmethod
    def contar_no_mes():
        return (
            db.session.query(func.count(FitBotMensagem.id))
            .filter(FitBotMensagem.criado_em >= _inicio_do_mes_utc())
            .scalar()
        ) or 0

    @staticmethod
    def verificar(usuario, com_foto=False):
        """None se pode mandar mensagem; senão um dict com a mensagem para
        o usuário e o motivo ('diario' | 'fotos' | 'mensal')."""
        if usuario.is_admin:
            return None
        limites = FitBotLimiteService.get_limites()

        mensal = limites.get('mensal')
        teto_usd = limites.get('teto_usd')
        if ((mensal and FitBotLimiteService.contar_no_mes() >= mensal)
                or (teto_usd and FitBotLimiteService._custo(_inicio_do_mes_utc())[0] >= teto_usd)):
            return {
                'motivo': 'mensal',
                'resposta': (
                    'O FitBot atingiu o limite de uso deste mês e volta no dia 1º. '
                    'Enquanto isso, seus treinos e estatísticas continuam funcionando normalmente. 💪'
                ),
            }

        diario = limites.get('diario')
        if diario and FitBotLimiteService.contar_do_usuario_hoje(usuario.id) >= diario:
            return {
                'motivo': 'diario',
                'resposta': (
                    f'Você usou suas {diario} mensagens de hoje com o FitBot. '
                    'Amanhã tem mais! 💪'
                ),
            }

        fotos = limites.get('fotos')
        if com_foto and fotos and FitBotLimiteService.contar_do_usuario_hoje(usuario.id, so_fotos=True) >= fotos:
            return {
                'motivo': 'fotos',
                'resposta': (
                    f'Você usou suas {fotos} fotos de hoje com o FitBot. '
                    'Ainda dá para perguntar por texto! 💪'
                ),
            }
        return None

    @staticmethod
    def restantes(usuario):
        """O que ainda resta hoje, para o aviso no chat ({} para admin)."""
        if usuario.is_admin:
            return {}
        limites = FitBotLimiteService.get_limites()
        saldo = {}
        if limites.get('diario'):
            saldo['restantes_hoje'] = max(
                limites['diario'] - FitBotLimiteService.contar_do_usuario_hoje(usuario.id), 0)
        if limites.get('fotos'):
            saldo['fotos_restantes_hoje'] = max(
                limites['fotos'] - FitBotLimiteService.contar_do_usuario_hoje(usuario.id, so_fotos=True), 0)
        return saldo

    # ------------------------------------------------------------------
    # Aviso aos admins perto do teto
    # ------------------------------------------------------------------
    @staticmethod
    def avisar_se_perto_do_teto(agora=None):
        """Chamado depois de cada resposta. Best-effort."""
        try:
            agora = agora or datetime.now(timezone.utc)
            limites = FitBotLimiteService.get_limites()
            usos = []
            if limites.get('mensal'):
                n = FitBotLimiteService.contar_no_mes()
                usos.append((100 * n / limites['mensal'], f"{n} de {limites['mensal']} mensagens"))
            if limites.get('teto_usd'):
                custo = FitBotLimiteService._custo(_inicio_do_mes_utc(agora))[0]
                usos.append((100 * custo / limites['teto_usd'],
                             f"US$ {custo:.2f} de US$ {limites['teto_usd']:.2f} estimados".replace('.', ',')))
            pct, uso = max(usos, default=(0, ''))
            if pct < AVISAR_COM_PCT:
                return False
            nivel = f"{agora.astimezone(FUSO):%Y-%m}:{'100' if pct >= 100 else '080'}"
            # Um UPDATE só: com duas respostas juntas, uma única avisa.
            mudou = db.session.execute(update(ConfiguracaoApp).where(
                ConfiguracaoApp.id == 1,
                or_(ConfiguracaoApp.fitbot_alerta.is_(None), ConfiguracaoApp.fitbot_alerta < nivel),
            ).values(fitbot_alerta=nivel)).rowcount
            db.session.commit()
            if not mudou:
                return False

            from services.notificacao_service import NotificacaoService
            from utils.email_utils import enviar_email
            if pct >= 100:
                titulo, texto = 'FitBot parou: teto do mês atingido', f'{uso}. Volta no dia 1º ou se você aumentar o teto.'
            else:
                titulo, texto = f'FitBot em {pct:.0f}% do teto do mês', f'{uso}. Em 100% ele para até o dia 1º.'
            for admin in User.query.filter_by(is_admin=True).all():
                NotificacaoService._criar(admin.id, None, 'fitbot_teto', titulo, texto, url='/admin/fitbot')
                if admin.email:
                    enviar_email(admin.email, f'[FitLog] {titulo}', f'{texto}\n\nAcompanhe em Admin > FitBot.')
            return True
        except Exception:
            db.session.rollback()
            logger.exception('FitBot: falha ao avisar sobre o teto do mês')
            return False

    @staticmethod
    def registrar(user_id, modo='texto'):
        """Grava uma mensagem respondida. Best-effort: nunca derruba a
        resposta que o usuário já recebeu."""
        try:
            db.session.add(FitBotMensagem(user_id=user_id, modo='imagem' if modo == 'imagem' else 'texto'))
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.exception('FitBot: falha ao registrar mensagem do usuário %s', user_id)

    # ------------------------------------------------------------------
    # Números da tela Admin > FitBot
    # ------------------------------------------------------------------
    @staticmethod
    def _custo(desde):
        precos = _precos()
        linhas = (
            db.session.query(
                FitBotChamada.provedor,
                func.coalesce(func.sum(FitBotChamada.tokens_entrada), 0),
                func.coalesce(func.sum(FitBotChamada.tokens_saida), 0),
                func.count(FitBotChamada.id),
            )
            .filter(FitBotChamada.criado_em >= desde)
            .group_by(FitBotChamada.provedor)
            .all()
        )
        por_provedor = []
        total = 0.0
        for provedor, entrada, saida, chamadas in linhas:
            preco_ent, preco_sai = precos.get(provedor, (0.0, 0.0))
            custo = (int(entrada) * preco_ent + int(saida) * preco_sai) / 1_000_000
            total += custo
            por_provedor.append({
                'provedor': provedor,
                'chamadas': chamadas,
                'tokens_entrada': int(entrada),
                'tokens_saida': int(saida),
                'custo_usd': round(custo, 4),
            })
        por_provedor.sort(key=lambda p: p['custo_usd'], reverse=True)
        return round(total, 4), por_provedor

    @staticmethod
    def _consumo_por_ia(hoje, mes):
        """Uma linha por IA (sempre as três): gasto de hoje e do mês e quanto
        da cota grátis já foi."""
        from services.fitbot_rota_service import FitBotRotaService
        vazio = {'chamadas': 0, 'tokens_entrada': 0, 'tokens_saida': 0, 'custo_usd': 0.0}
        hoje, mes = ({p['provedor']: p for p in lista} for lista in (hoje, mes))
        linhas = []
        for nome in PROVEDORES:
            situacao = FitBotRotaService.situacao(nome)
            ate = situacao['pausada_ate']
            linhas.append({
                'provedor': nome, 'hoje': hoje.get(nome, vazio), 'mes': mes.get(nome, vazio),
                'estado': situacao['estado'], 'pct_dia': situacao['pct_dia'],
                'usado': situacao['usado'], 'limites': situacao['limites'],
                'pausada_ate': formatar_datahora_br(ate, '%d/%m %H:%M') if ate else None,
            })
        return linhas

    @staticmethod
    def _consumo_por_usuario(inicio_dia, inicio_mes, limite=50):
        """Quem usou no mês: mensagens, fotos e gasto em cada IA. Inclui quem só
        teve pergunta sem resposta, que também pode custar."""
        foto = func.sum(case((FitBotMensagem.modo == 'imagem', 1), else_=0))
        de_hoje = func.sum(case((FitBotMensagem.criado_em >= inicio_dia, 1), else_=0))
        pessoas = {uid: {'id': uid, 'nome': nome or username, 'qtd': qtd, 'fotos': int(fotos or 0),
                         'hoje': int(hoje or 0), 'custos': dict.fromkeys(PROVEDORES, 0.0), 'custo_usd': 0.0}
                   for uid, nome, username, qtd, fotos, hoje in
                   db.session.query(User.id, User.nome_completo, User.username, func.count(FitBotMensagem.id), foto, de_hoje)
                   .join(FitBotMensagem, User.id == FitBotMensagem.user_id)
                   .filter(FitBotMensagem.criado_em >= inicio_mes)
                   .group_by(User.id, User.nome_completo, User.username)}
        gastaram = [uid for (uid,) in db.session.query(FitBotChamada.user_id).filter(
            FitBotChamada.criado_em >= inicio_mes, FitBotChamada.tokens_entrada > 0,
            FitBotChamada.user_id.isnot(None)).distinct() if uid not in pessoas]
        for uid, nome, username in db.session.query(User.id, User.nome_completo, User.username).filter(User.id.in_(gastaram)):
            pessoas[uid] = {'id': uid, 'nome': nome or username, 'qtd': 0, 'fotos': 0, 'hoje': 0,
                            'custos': dict.fromkeys(PROVEDORES, 0.0), 'custo_usd': 0.0}
        precos = _precos()
        for uid, provedor, entrada, saida in (
                db.session.query(FitBotChamada.user_id, FitBotChamada.provedor,
                                 func.coalesce(func.sum(FitBotChamada.tokens_entrada), 0),
                                 func.coalesce(func.sum(FitBotChamada.tokens_saida), 0))
                .filter(FitBotChamada.criado_em >= inicio_mes, FitBotChamada.user_id.in_(list(pessoas)))
                .group_by(FitBotChamada.user_id, FitBotChamada.provedor)):
            preco_ent, preco_sai = precos.get(provedor, (0.0, 0.0))
            custo = (int(entrada) * preco_ent + int(saida) * preco_sai) / 1_000_000
            pessoas[uid]['custos'][provedor] = custo
            pessoas[uid]['custo_usd'] += custo
        return sorted(pessoas.values(), key=lambda p: (-p['custo_usd'], -p['qtd'], p['nome']))[:limite]

    @staticmethod
    def estatisticas(agora=None):
        agora = agora or datetime.now(timezone.utc)
        inicio_dia = _inicio_do_dia_utc(agora)
        inicio_mes = _inicio_do_mes_utc(agora)
        limites = FitBotLimiteService.get_limites()

        def contar(desde):
            return db.session.query(func.count(FitBotMensagem.id)).filter(FitBotMensagem.criado_em >= desde).scalar() or 0

        def usuarios(desde):
            return db.session.query(func.count(func.distinct(FitBotMensagem.user_id))).filter(
                FitBotMensagem.criado_em >= desde).scalar() or 0

        mensagens_mes = contar(inicio_mes)

        no_limite_hoje = 0
        if limites.get('diario'):
            no_limite_hoje = (
                db.session.query(FitBotMensagem.user_id)
                .filter(FitBotMensagem.criado_em >= inicio_dia)
                .group_by(FitBotMensagem.user_id)
                .having(func.count(FitBotMensagem.id) >= limites['diario'])
                .count()
            )

        # Mensagens por dia nos últimos 30 dias (dia de Brasília). Agrupa
        # em Python para funcionar igual no Postgres e no SQLite dos testes.
        inicio_30 = _inicio_do_dia_utc(agora - timedelta(days=29))
        por_dia = {}
        for (criado_em,) in db.session.query(FitBotMensagem.criado_em).filter(FitBotMensagem.criado_em >= inicio_30):
            if criado_em.tzinfo is None:
                criado_em = criado_em.replace(tzinfo=timezone.utc)
            dia = criado_em.astimezone(FUSO).date()
            por_dia[dia] = por_dia.get(dia, 0) + 1
        hoje_local = agora.astimezone(FUSO).date()
        serie_30_dias = [
            {'dia': (hoje_local - timedelta(days=i)).isoformat(),
             'qtd': por_dia.get(hoje_local - timedelta(days=i), 0)}
            for i in range(29, -1, -1)
        ]

        custo_mes, custo_por_provedor = FitBotLimiteService._custo(inicio_mes)
        custo_hoje, por_provedor_hoje = FitBotLimiteService._custo(inicio_dia)

        return {
            'limites': limites,
            'mensagens_hoje': contar(inicio_dia),
            'mensagens_mes': mensagens_mes,
            'usuarios_hoje': usuarios(inicio_dia),
            'usuarios_mes': usuarios(inicio_mes),
            'usuarios_no_limite_hoje': no_limite_hoje,
            'restante_mes': (max(limites['mensal'] - mensagens_mes, 0) if limites.get('mensal') else None),
            'usuarios_consumo': FitBotLimiteService._consumo_por_usuario(inicio_dia, inicio_mes),
            'ias': FitBotLimiteService._consumo_por_ia(por_provedor_hoje, custo_por_provedor),
            'pct_teto_usd': round(100 * custo_mes / limites['teto_usd']) if limites.get('teto_usd') else None,
            'serie_30_dias': serie_30_dias,
            'custo_hoje_usd': custo_hoje,
            'custo_mes_usd': custo_mes,
            'custo_por_provedor_mes': custo_por_provedor,
            'precos_usd_por_milhao': {k: list(v) for k, v in _precos().items()},
        }

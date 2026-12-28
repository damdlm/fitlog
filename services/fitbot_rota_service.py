"""Qual IA responde cada pergunta do FitBot.

As contas grátis do Groq e do Gemini têm cota por minuto e por dia. Quando
uma chega perto do fim, a próxima pergunta já vai para a outra, em vez de o
usuário receber erro. Ordem:

  1. IAs grátis com folga (texto: Groq, Gemini; foto: só Gemini enxerga)
  2. IAs grátis perto do limite do dia, até acabar
  3. OpenAI, a reserva paga
  4. As que acabaram de falhar (fora do ar ou sem responder)
  5. As que, pelas nossas contas, já acabaram (a conta pode estar errada)

O uso vem de FitBotChamada. Se a IA responder 429 mesmo assim, ela fica
pausada pelo tempo que pedir.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import case, func, or_

from models import db, FitBotChamada
from .base_service import CacheService

logger = logging.getLogger(__name__)

# Cota grátis em 27/12/2026: rpm/rpd = perguntas por minuto/dia, tpm/tpd =
# tokens por minuto/dia. O Google não publica a do Gemini; confira em
# aistudio.google.com e ajuste por FITBOT_LIMITES_GRATIS_JSON se mudar, ex.:
#   {"gemini": {"rpm": 10, "rpd": 500}, "groq": null}   (null = conta paga)
LIMITES_GRATIS = {
    'groq': {'rpm': 10, 'rpd': 100, 'tpm': 8_000, 'tpd': 200_000},
    'gemini': {'rpm': 10, 'rpd': 500, 'tpm': 250_000},
}
PERTO_DO_LIMITE = 0.9
PAUSA_PADRAO_S = 60
INSTAVEL_S = 60          # depois de uma falha, a IA vai para o fim da fila
PAUSA_MAXIMA_S = 24 * 3600
MOTIVO_429 = 'rate limit (429)'
MOTIVO_413 = 'pergunta grande demais (413)'

CHAVES = {'groq': 'GROQ_API_KEY', 'gemini': 'GEMINI_API_KEY', 'openai_reserva': 'OPENAI_API_KEY'}
FUSO_GOOGLE = ZoneInfo('America/Los_Angeles')   # a cota diária do Gemini vira à meia-noite de lá


def _proxima_virada_google(agora):
    amanha = agora.astimezone(FUSO_GOOGLE) + timedelta(days=1)
    return amanha.replace(hour=0, minute=0, second=0, microsecond=0)


class FitBotRotaService:

    @staticmethod
    def limites(provedor):
        """{} = sem cota grátis (conta paga ou a reserva)."""
        limites = {k: dict(v) for k, v in LIMITES_GRATIS.items()}
        definidos = set()   # o que o dono pôs no ambiente vale mais que os cabeçalhos
        bruto = os.getenv('FITBOT_LIMITES_GRATIS_JSON', '').strip()
        if bruto:
            try:
                for nome, valores in json.loads(bruto).items():
                    definidos.add(nome)
                    limites[nome] = {k: int(v) for k, v in (valores or {}).items() if k in ('rpm', 'rpd', 'tpm', 'tpd')}
            except (ValueError, TypeError, AttributeError):
                logger.warning('FITBOT_LIMITES_GRATIS_JSON inválida; usando os limites padrão.')
                limites, definidos = {k: dict(v) for k, v in LIMITES_GRATIS.items()}, set()
        meus = limites.get(provedor) or {}
        # O Groq informa a cota real da conta em cada resposta.
        reais = CacheService.get(f'fitbot_cota_real:{provedor}') if meus and provedor not in definidos else None
        if isinstance(reais, dict):
            if reais.get('tpm', 0) > meus.get('tpm', 0):
                return {k: v for k, v in reais.items() if v}   # conta paga
            meus.update({k: v for k, v in reais.items() if v})
        return meus

    @staticmethod
    def anotar_cota_real(provedor, resp):
        """Lê x-ratelimit-limit-* (no Groq: requests = dia, tokens = minuto)."""
        try:
            cabecalhos = getattr(resp, 'headers', None) or {}
            cota = {'rpd': int(cabecalhos.get('x-ratelimit-limit-requests') or 0),
                    'tpm': int(cabecalhos.get('x-ratelimit-limit-tokens') or 0)}
            if cota['tpm'] and CacheService.get(f'fitbot_cota_real:{provedor}') != cota:
                CacheService.set(f'fitbot_cota_real:{provedor}', cota, ttl_seconds=24 * 3600)
        except (TypeError, ValueError):
            pass

    @staticmethod
    def pausar(provedor, resp=None, agora=None):
        """A IA respondeu 429: não insiste até o prazo que ela deu."""
        agora = agora or datetime.now(timezone.utc)
        cabecalhos = getattr(resp, 'headers', None) or {}
        try:
            segundos = float(cabecalhos.get('retry-after') or 0)
        except (TypeError, ValueError):
            segundos = 0
        if not segundos and provedor == 'gemini' and 'PerDay' in (getattr(resp, 'text', '') or ''):
            segundos = (_proxima_virada_google(agora) - agora).total_seconds()
        segundos = int(min(max(segundos or PAUSA_PADRAO_S, 1), PAUSA_MAXIMA_S))
        CacheService.set(f'fitbot_pausa:{provedor}', (agora + timedelta(seconds=segundos)).isoformat(),
                         ttl_seconds=segundos)
        logger.warning('FitBot: %s chegou no limite; fica %ss sem receber perguntas', provedor, segundos)

    @staticmethod
    def marcar_instavel(provedor):
        """Falhou ou não respondeu: sem isto, cada pergunta seguinte esperava
        os 20 s de novo por uma IA fora do ar."""
        CacheService.set(f'fitbot_instavel:{provedor}', True, ttl_seconds=INSTAVEL_S)

    @staticmethod
    def _pausada_ate(provedor, agora):
        bruto = CacheService.get(f'fitbot_pausa:{provedor}')
        if not isinstance(bruto, str):
            return None
        ate = datetime.fromisoformat(bruto)
        return ate if ate > agora else None

    @staticmethod
    def situacao(provedor, tokens_da_pergunta=0, agora=None):
        """Uso da cota de uma IA agora. `estado`: 'livre' | 'perto' |
        'minuto' (a pergunta não cabe na cota deste minuto) | 'esgotada' | 'pausada' |
        'instavel' (falhou no último minuto) | 'sem_chave'."""
        agora = agora or datetime.now(timezone.utc)
        limites = FitBotRotaService.limites(provedor)
        ate = FitBotRotaService._pausada_ate(provedor, agora)
        desde_dia = agora - timedelta(hours=24)
        if provedor == 'gemini':
            desde_dia = _proxima_virada_google(agora - timedelta(days=1)).astimezone(timezone.utc)
        no_minuto = FitBotChamada.criado_em >= agora - timedelta(seconds=60)
        tokens = func.coalesce(FitBotChamada.tokens_entrada, 0) + func.coalesce(FitBotChamada.tokens_saida, 0)
        rpd, tpd, rpm, tpm = db.session.query(
            func.count(FitBotChamada.id), func.coalesce(func.sum(tokens), 0),
            func.coalesce(func.sum(case((no_minuto, 1), else_=0)), 0),
            func.coalesce(func.sum(case((no_minuto, tokens), else_=0)), 0),
        ).filter(FitBotChamada.provedor == provedor, FitBotChamada.criado_em >= desde_dia,
                 or_(FitBotChamada.motivo_falha.is_(None),
                     FitBotChamada.motivo_falha.notin_((MOTIVO_429, MOTIVO_413)))).one()
        usado = {'rpd': int(rpd), 'tpd': int(tpd), 'rpm': int(rpm), 'tpm': int(tpm)}
        dia = max([usado[k] / limites[k] for k in ('rpd', 'tpd') if limites.get(k)], default=0)

        if not current_app.config.get(CHAVES[provedor]):
            estado = 'sem_chave'
        elif ate:
            estado = 'pausada'
        elif CacheService.get(f'fitbot_instavel:{provedor}'):
            estado = 'instavel'
        elif dia >= 1:
            estado = 'esgotada'
        elif ((limites.get('rpm') and usado['rpm'] >= limites['rpm'])
              or (limites.get('tpm') and usado['tpm'] + tokens_da_pergunta > limites['tpm'])):
            estado = 'minuto'
        else:
            estado = 'perto' if dia >= PERTO_DO_LIMITE else 'livre'
        return {'provedor': provedor, 'estado': estado, 'usado': usado, 'limites': limites,
                'pct_dia': round(100 * dia), 'pausada_ate': ate}

    @staticmethod
    def ordem(modo, caracteres=0):
        """IAs a tentar, na ordem, para 'texto' ou 'imagem'."""
        gratis = ['gemini'] if modo == 'imagem' else ['groq', 'gemini']
        todas = gratis + ['openai_reserva']
        com_chave = [p for p in todas if current_app.config.get(CHAVES[p])]
        try:
            # O Groq reserva o máximo da resposta junto com a pergunta e recusa
            # (413) a que sozinha passa da cota do minuto.
            tokens = int(caracteres / 3.5) + current_app.config.get('FITBOT_MAX_TOKENS', 1500)
            estados = {p: FitBotRotaService.situacao(p, tokens)['estado'] for p in com_chave if p in gratis}
        except Exception:
            db.session.rollback()
            logger.exception('FitBot: falha ao ler o uso das IAs; seguindo a ordem padrão')
            return com_chave

        def em(*nomes):
            return [p for p in gratis if estados.get(p) in nomes]
        reserva = ['openai_reserva'] if 'openai_reserva' in com_chave else []
        return em('livre') + em('perto') + reserva + em('instavel') + em('minuto', 'esgotada')

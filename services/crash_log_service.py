"""Registro e consulta de travamentos da aplicação (frontend e
backend) -- alimenta o painel /admin/crash-logs.

Frontend: static/js/crash-watchdog.js captura erros JS não tratados,
promises rejeitadas sem catch, congelamentos de UI (thread principal
bloqueada por tempo demais) e indícios de que a sessão anterior
encerrou de forma anormal (ex: o processo do PWA sendo morto pelo
sistema por falta de memória -- ver o histórico da "saga do crash" já
resolvida no calendário/modal de exercícios), e reporta via POST
público (sem login) para /admin/crash-logs/api/reportar.

Backend: app.py:erro_500 grava aqui antes de renderizar a página de
erro genérica. Os erros que os serviços capturam e tratam sozinhos
(BaseService.handle_error: devolvem lista vazia/None e a tela segue)
também entram, com tipo 'tratado' -- senão só apareceriam no log.

Tudo gravado em best-effort -- uma falha ao registrar o log NUNCA pode
impedir a recuperação em si (nem o reload do frontend, nem a resposta
500 do backend), por isso todo método aqui engole exceção própria."""

import logging
import re
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from models import db, CrashLog

logger = logging.getLogger(__name__)

# Suficiente pra investigar um problema recorrente sem deixar a tabela
# crescer indefinidamente -- limpeza roda junto do cron semanal de
# notificações (ver app.py, comando `notificacoes-limpar`).
RETENCAO_DIAS = 30

# Erro tratado que se repete em laço (ex: banco fora do ar, uma tela que
# chama o mesmo serviço várias vezes) vira UM registro por minuto por
# contexto em cada worker, em vez de encher a tabela.
INTERVALO_MINIMO_TRATADO_S = 60
_ultimo_tratado = {}

TIPOS_FRONTEND_VALIDOS = {'js_error', 'promise_rejeitada', 'ui_travada', 'crash_anterior', 'robo_parado'}

FUSO_BR = ZoneInfo('America/Sao_Paulo')

# Resumo (comando `flask crash-logs-resumo`): o mesmo erro chega com
# números diferentes (linha:coluna, ids, tempos) -- normaliza pra agrupar.
_RE_HEX_LONGO = re.compile(r'\b[0-9a-f]{8,}(?:-[0-9a-f]{4,})*\b', re.I)
_RE_NUMERO = re.compile(r'\d+')
_RE_ESPACOS = re.compile(r'\s+')


def _normalizar_mensagem(mensagem):
    m = _RE_HEX_LONGO.sub('#', mensagem or '')
    m = _RE_NUMERO.sub('#', m)
    return _RE_ESPACOS.sub(' ', m).strip()[:200] or '(sem mensagem)'


# 'crash_anterior' é enviado pela PRÓXIMA página aberta (o campo url é ela);
# a página que travou vem no fim da mensagem: "…limpa (12s atrás), em
# https://…" -- ver static/js/crash-watchdog.js.
_RE_CRASH_ANTERIOR = re.compile(r'^(?P<texto>.*), em (?P<url>\S*)\s*$', re.S)


def pagina_do_travamento(tipo, mensagem, url):
    """(onde_travou, relatado_de) de um relato.

    Para 'crash_anterior', onde_travou é a página tirada do fim da mensagem
    (None se o navegador não soube) e relatado_de é o campo url. Para os
    outros tipos o relato sai da própria página: (url, None)."""
    if tipo == 'crash_anterior':
        m = _RE_CRASH_ANTERIOR.match(mensagem or '')
        if m:
            onde = m.group('url')
            return (None if onde in ('', 'null', 'undefined') else onde), url
    return url, None


def _texto_do_travamento(tipo, mensagem):
    """Mensagem sem a página no fim (crash_anterior), para agrupar."""
    if tipo == 'crash_anterior':
        m = _RE_CRASH_ANTERIOR.match(mensagem or '')
        if m:
            return m.group('texto')
    return mensagem


def _normalizar_tela(url):
    """Só o caminho, sem domínio/query, com ids trocados por :id --
    /aluno/treino/123?x=1 e /aluno/treino/456 viram a mesma tela."""
    if not url:
        return '-'
    try:
        caminho = urlsplit(url).path or '/'
    except ValueError:
        return '-'
    partes = [':id' if _RE_NUMERO.fullmatch(p) or _RE_HEX_LONGO.fullmatch(p) else p
              for p in caminho.split('/')]
    return '/'.join(partes)[:120]


def _aparelho(user_agent):
    """Resumo grosseiro do user agent: sistema/navegador."""
    ua = user_agent or ''
    if not ua:
        return None
    if 'iPhone' in ua or 'iPad' in ua:
        sistema = 'iOS'
    elif 'Android' in ua:
        sistema = 'Android'
    elif 'Windows' in ua:
        sistema = 'Windows'
    elif 'Mac OS' in ua:
        sistema = 'Mac'
    elif 'Linux' in ua:
        sistema = 'Linux'
    else:
        sistema = 'Outro'
    if 'SamsungBrowser' in ua:
        nav = 'Samsung'
    elif 'Edg/' in ua:
        nav = 'Edge'
    elif 'Firefox/' in ua or 'FxiOS' in ua:
        nav = 'Firefox'
    elif 'CriOS' in ua or 'Chrome/' in ua:
        nav = 'Chrome'
    elif 'Safari/' in ua:
        nav = 'Safari'
    else:
        nav = 'outro'
    return f'{sistema}/{nav}'


def _utc(dt):
    # SQLite (testes) devolve datetime sem fuso; o gravado é sempre UTC.
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


class CrashLogService:

    @staticmethod
    def registrar_frontend(tipo, mensagem, detalhes=None, url=None, user_agent=None, usuario_id=None):
        """Grava um travamento reportado pelo navegador. `tipo` fora da
        lista conhecida cai em 'js_error' em vez de rejeitar -- o
        cliente pode estar rodando uma versão antiga do JS depois de um
        deploy, sem que isso deva perder o relatório."""
        try:
            if tipo not in TIPOS_FRONTEND_VALIDOS:
                tipo = 'js_error'
            log = CrashLog(
                origem='frontend',
                tipo=tipo,
                mensagem=(mensagem or '(sem mensagem)')[:2000],
                detalhes=(detalhes or '')[:8000] or None,
                url=(url or '')[:500] or None,
                user_agent=(user_agent or '')[:300] or None,
                usuario_id=usuario_id,
            )
            db.session.add(log)
            db.session.commit()
            # Também no log do servidor, para revisar sem abrir o painel.
            # Sem nome, id nem endereço completo da pessoa.
            onde, _ = pagina_do_travamento(tipo, log.mensagem, log.url)
            logger.warning("Travamento no navegador: %s | %s | tela %s | %s", tipo,
                           _RE_ESPACOS.sub(' ', _texto_do_travamento(tipo, log.mensagem))[:200],
                           _normalizar_tela(onde), _aparelho(user_agent) or '-')
            return log
        except Exception:
            db.session.rollback()
            logger.exception("CrashLog: falha ao registrar travamento de frontend")
            return None

    @staticmethod
    def registrar_backend(tipo, mensagem, detalhes=None, url=None, usuario_id=None):
        """Grava uma exceção 500 não tratada. Chamado de dentro do
        próprio errorhandler(500) -- ver docstring do módulo."""
        try:
            log = CrashLog(
                origem='backend',
                tipo=(tipo or 'Exception')[:40],
                mensagem=(mensagem or '(sem mensagem)')[:2000],
                detalhes=(detalhes or '')[:8000] or None,
                url=(url or '')[:500] or None,
                usuario_id=usuario_id,
            )
            db.session.add(log)
            db.session.commit()
            return log
        except Exception:
            db.session.rollback()
            logger.exception("CrashLog: falha ao registrar travamento de backend")
            return None

    @staticmethod
    def registrar_tratado(contexto, erro, url=None, usuario_id=None):
        """Grava um erro que o serviço capturou e tratou (devolveu lista
        vazia/None em vez de estourar 500). Chamado por
        BaseService.handle_error, depois do rollback. Sem request (cron),
        url e usuário ficam vazios. Repetições do mesmo contexto em menos
        de INTERVALO_MINIMO_TRATADO_S segundos são ignoradas."""
        try:
            chave = _normalizar_mensagem(contexto)
            agora = time.monotonic()
            ultimo = _ultimo_tratado.get(chave)
            if ultimo is not None and agora - ultimo < INTERVALO_MINIMO_TRATADO_S:
                return None
            _ultimo_tratado[chave] = agora

            if url is None or usuario_id is None:
                try:
                    from flask import has_request_context, request
                    from flask_login import current_user
                    if has_request_context():
                        if url is None:
                            url = request.path
                        if usuario_id is None and current_user.is_authenticated:
                            usuario_id = current_user.id
                except Exception:
                    pass

            detalhes = ''.join(traceback.format_exception(type(erro), erro, erro.__traceback__))
            log = CrashLog(
                origem='backend',
                tipo='tratado',
                mensagem=f'{contexto}: {type(erro).__name__}: {erro}'[:2000],
                detalhes=detalhes[:8000] or None,
                url=(url or '')[:500] or None,
                usuario_id=usuario_id,
            )
            db.session.add(log)
            db.session.commit()
            return log
        except Exception:
            try:
                db.session.rollback()
            except Exception:
                pass
            logger.exception("CrashLog: falha ao registrar erro tratado")
            return None

    @staticmethod
    def listar(origem=None, page=1, per_page=30):
        """Página de travamentos, mais recente primeiro. `origem`
        filtra 'frontend'/'backend'; qualquer outro valor (inclusive
        None) traz os dois."""
        query = CrashLog.query.order_by(CrashLog.criado_em.desc())
        if origem in ('frontend', 'backend'):
            query = query.filter(CrashLog.origem == origem)
        return query.paginate(page=page, per_page=per_page, error_out=False)

    @staticmethod
    def contar_recentes(horas=24):
        """Total de travamentos nas últimas `horas` -- usado no badge
        de destaque do painel."""
        try:
            desde = datetime.now(timezone.utc) - timedelta(hours=horas)
            return CrashLog.query.filter(CrashLog.criado_em >= desde).count()
        except Exception:
            logger.exception("CrashLog: falha ao contar travamentos recentes")
            return None

    @staticmethod
    def limpar_antigas(dias_retencao=RETENCAO_DIAS):
        """Remove travamentos mais antigos que `dias_retencao` dias.
        Chamado pelo comando CLI `notificacoes-limpar` (cron semanal
        já existente -- ver app.py)."""
        try:
            limite = datetime.now(timezone.utc) - timedelta(days=dias_retencao)
            total = CrashLog.query.filter(CrashLog.criado_em < limite).delete()
            db.session.commit()
            return total
        except Exception:
            db.session.rollback()
            logger.exception("CrashLog: falha ao limpar travamentos antigos")
            return None

    @staticmethod
    def resumo(horas=24, base_dias=7, origem=None, agora=None):
        """Agrupa os travamentos das últimas `horas` por problema (origem,
        tipo, mensagem e tela normalizadas) -- uma linha por problema em vez
        de uma por ocorrência. `novo=True` marca o problema que não apareceu
        nos `base_dias` dias anteriores à janela (provável efeito de um
        deploy recente). Ordem: novos primeiro, depois mais ocorrências.

        Só leitura. Devolve dict com 'desde', 'ate', 'total' e 'grupos';
        levanta exceção se o banco falhar (o comando CLI sai com código 1)."""
        agora = agora or datetime.now(timezone.utc)
        desde = agora - timedelta(hours=horas)
        inicio_base = desde - timedelta(days=base_dias)

        query = (db.session.query(CrashLog.origem, CrashLog.tipo, CrashLog.mensagem,
                                  CrashLog.url, CrashLog.user_agent,
                                  CrashLog.usuario_id, CrashLog.criado_em)
                 .filter(CrashLog.criado_em >= inicio_base,
                         CrashLog.criado_em <= agora))
        if origem in ('frontend', 'backend'):
            query = query.filter(CrashLog.origem == origem)

        grupos, vistos_antes = {}, set()
        for org, tipo, msg, url, ua, uid, criado in query.all():
            # crash_anterior: agrupa pela página que travou, não pela que
            # abriu depois e enviou o relato.
            onde, _relatado_de = pagina_do_travamento(tipo, msg, url)
            chave = (org, tipo, _normalizar_mensagem(_texto_do_travamento(tipo, msg)),
                     _normalizar_tela(onde))
            criado = _utc(criado)
            if criado < desde:
                vistos_antes.add(chave)
                continue
            g = grupos.get(chave)
            if g is None:
                g = grupos[chave] = {
                    'origem': org, 'tipo': tipo, 'mensagem': chave[2],
                    'tela': chave[3], 'ocorrencias': 0, 'usuarios': set(),
                    'anonimos': 0, 'aparelhos': Counter(),
                    'primeira': criado, 'ultima': criado,
                }
            g['ocorrencias'] += 1
            if uid is None:
                g['anonimos'] += 1
            else:
                g['usuarios'].add(uid)
            ap = _aparelho(ua)
            if ap:
                g['aparelhos'][ap] += 1
            g['primeira'] = min(g['primeira'], criado)
            g['ultima'] = max(g['ultima'], criado)

        lista = []
        for chave, g in grupos.items():
            g['novo'] = chave not in vistos_antes
            g['usuarios'] = len(g['usuarios'])
            g['aparelhos'] = g['aparelhos'].most_common(3)
            lista.append(g)
        lista.sort(key=lambda g: (not g['novo'], -g['ocorrencias'], -g['usuarios']))
        return {
            'desde': desde, 'ate': agora, 'base_dias': base_dias,
            'total': sum(g['ocorrencias'] for g in lista),
            'grupos': lista,
        }
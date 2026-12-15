from functools import wraps

from flask import Blueprint, g, jsonify, request
from flask_login import login_required, current_user
from datetime import datetime, timedelta, timezone, date
from services.exercicio_service import ExercicioService
from services.versao_service import VersaoService
from services.registro_service import RegistroService
from services.estatistica_service import EstatisticaService
from models import TreinoVersao
from services.treino_service import TreinoService
from utils.decorators import acesso_premium_required
from utils.exercise_utils import buscar_musculo_no_catalogo
from services.geolocalizacao_service import GeolocalizacaoService, ZOOM_MINIMO_PONTOS_INDIVIDUAIS
import logging
from utils.validators import corpo_json_objeto
from utils.format_utils import data_atual

api_bp = Blueprint('api', __name__)
logger = logging.getLogger(__name__)


def estatisticas_do_alvo(f):
    """Pr4: as APIs da tela Progresso servem o usuário logado (exigem o
    plano dele, como sempre) ou, com ?aluno_id=N, um aluno do professor
    logado -- a mesma regra da antiga tela de estatísticas do aluno
    (professor dono do vínculo ou admin, e acesso aos alunos liberado),
    sem exigir plano do professor. Sem permissão: 403 em JSON. O id
    resolvido fica em g.estatisticas_user_id (ver _uid_alvo)."""
    com_plano = acesso_premium_required('estatisticas')(f)

    @wraps(f)
    def wrapper(*args, **kwargs):
        aluno_id = request.args.get('aluno_id', type=int)
        if not aluno_id or aluno_id == current_user.id:
            g.estatisticas_user_id = current_user.id
            return com_plano(*args, **kwargs)
        from models import User, db
        from services.billing_service import BillingService
        aluno = db.session.get(User, aluno_id)
        professor = aluno.get_professor() if aluno else None
        dono = current_user.is_professor() and professor is not None and professor.id == current_user.id
        if not aluno or not (current_user.is_admin or dono):
            return jsonify({'erro': 'Sem permissão para ver este aluno.'}), 403
        if dono and not current_user.is_admin and not BillingService.professor_acesso_alunos_liberado(current_user):
            return jsonify({'erro': 'Acesso aos alunos bloqueado: regularize a assinatura.'}), 403
        g.estatisticas_user_id = aluno.id
        return f(*args, **kwargs)
    return wrapper


def _uid_alvo():
    return getattr(g, 'estatisticas_user_id', None) or current_user.id


# ============================================================================
# PROGRESSO E GRÁFICOS
# ============================================================================

def _inicio_do_dia(dia):
    """Meia-noite do dia (data_registro é gravado como a meia-noite da data
    do treino). "Últimos N dias" = hoje e os N-1 dias anteriores, inteiros:
    antes o início era agora - N dias (com hora), e o treino do 1º dia da
    janela, gravado à meia-noite, ficava de fora -- "7 dias" somava 6 dias
    e não batia com a Evolução do volume, que conta por dia."""
    return datetime.combine(dia, datetime.min.time()).replace(tzinfo=timezone.utc)


def _periodo_da_requisicao():
    """
    Período escolhido no filtro global da tela de Estatísticas, vindo da
    query string: `dias=N` (últimos N dias), `inicio=YYYY-MM-DD&fim=YYYY-MM-DD`
    (intervalo fechado) ou `tudo=1` (histórico inteiro).

    Devolve (periodo, erro):
    - periodo=None: nenhum parâmetro de período -- cada endpoint mantém o
      seu padrão de sempre (quem não manda nada não muda de comportamento);
    - periodo = {'inicio': datetime|None, 'fim': datetime|None, 'dias': int|None,
      'tudo': bool, 'dia_inicio': date|None, 'dia_fim': date|None}, com
      início/fim em UTC (fim inclusivo: 23:59:59 do último dia) e os mesmos
      limites como datas (dia_inicio/dia_fim) pros dados agrupados por dia;
    - erro: resposta 400 pronta quando as datas são inválidas.
    """
    dias = request.args.get('dias', type=int)
    inicio_str = request.args.get('inicio')
    fim_str = request.args.get('fim')

    if dias and dias > 0:
        fim = datetime.now(timezone.utc)
        hoje = EstatisticaService.hoje_brasil()
        dia_inicio = hoje - timedelta(days=dias - 1)
        return {
            'inicio': _inicio_do_dia(dia_inicio), 'fim': fim, 'dias': dias, 'tudo': False,
            'dia_inicio': dia_inicio, 'dia_fim': hoje,
        }, None

    if inicio_str and fim_str:
        try:
            dia_inicio = datetime.strptime(inicio_str, "%Y-%m-%d").date()
            dia_fim = datetime.strptime(fim_str, "%Y-%m-%d").date()
        except ValueError:
            return None, (jsonify({"error": "Datas inválidas, use o formato AAAA-MM-DD"}), 400)
        if dia_inicio > dia_fim:
            return None, (jsonify({"error": "A data inicial não pode ser depois da final"}), 400)
        return {
            'inicio': datetime.combine(dia_inicio, datetime.min.time()).replace(tzinfo=timezone.utc),
            'fim': datetime.combine(dia_fim, datetime.min.time()).replace(tzinfo=timezone.utc)
                   + timedelta(days=1) - timedelta(seconds=1),
            'dias': None, 'tudo': False,
            'dia_inicio': dia_inicio, 'dia_fim': dia_fim,
        }, None

    if request.args.get('tudo'):
        return {'inicio': None, 'fim': None, 'dias': None, 'tudo': True,
                'dia_inicio': None, 'dia_fim': None}, None

    return None, None


@api_bp.route("/progresso")
@login_required
@estatisticas_do_alvo
def api_progresso():
    """
    API de dados de progresso para o gráfico de evolução.
    Retorna apenas os últimos 30 dias corridos (calendário real), com os
    dias sem registro preenchidos em 0 para o gráfico ficar contínuo.
    """
    treino = request.args.get("treino")
    modo = request.args.get("modo")

    if modo in ("semana", "treino"):
        periodo, erro = _periodo_da_requisicao()
        if erro:
            return erro
        return _api_progresso_agregado(treino, modo, periodo, user_id=_uid_alvo())

    vazio = {"semanas": [], "volumes": [], "cargas_medias": []}

    treino_id = None
    if treino and treino != 'todos':
        try:
            treino_id = int(treino)
        except (TypeError, ValueError):
            # treino_versao_id é inteiro no banco -- um valor não numérico
            # aqui geraria "operator does not exist: integer = character
            # varying" no Postgres (SQLite não reclama, por isso passou
            # despercebido em testes locais; ver Sentry d67731792dda).
            return jsonify(vazio)

    versao_id = None
    if treino_id is None:
        # Sem filtro de treino específico: restringe à versão corrente do
        # usuário, senão o gráfico soma o histórico de versões já
        # encerradas junto com a atual (ver EstatisticaService.
        # get_progresso_ultimos_30_dias).
        versao_ativa = VersaoService.get_ativa(user_id=_uid_alvo())
        versao_id = versao_ativa.id if versao_ativa else None
        if versao_id is None:
            # Sem versão ativa no momento -- não há "corrente" pra
            # mostrar (evita voltar a somar o histórico de versões já
            # encerradas, que é justamente o bug sendo corrigido aqui).
            return jsonify(vazio)

    dados = EstatisticaService.get_progresso_ultimos_30_dias(
        treino_id, user_id=_uid_alvo(), versao_id=versao_id
    )

    if not dados:
        # Sem nenhum registro nos últimos 30 dias: mantém a resposta vazia
        # para o front-end mostrar o estado "ainda não há treinos" (em vez
        # de um gráfico com uma linha zerada).
        return jsonify(vazio)

    # dia -> (volume_total, carga_media), vindo do banco (chave pode ser
    # date ou string dependendo do driver/backend do SQLAlchemy)
    por_dia = {}
    for item in dados:
        chave = item.dia if isinstance(item.dia, date) else datetime.strptime(str(item.dia), "%Y-%m-%d").date()
        por_dia[chave] = item

    hoje = data_atual()  # Brasília: em UTC, à noite o último dia do gráfico era amanhã
    dias_janela = [hoje - timedelta(days=i) for i in range(29, -1, -1)]

    semanas = []
    volumes = []
    cargas_medias = []

    for dia in dias_janela:
        item = por_dia.get(dia)
        semanas.append(dia.strftime("%d/%m"))
        volumes.append(float(item.volume_total) if item and item.volume_total else 0)
        cargas_medias.append(float(item.carga_media) if item and item.carga_media else 0)

    return jsonify({
        "semanas": semanas,
        "volumes": volumes,
        "cargas_medias": cargas_medias
    })


def _api_progresso_agregado(treino, modo, periodo=None, user_id=None):
    """
    Gráfico do dashboard agregado (modo='semana' ou 'treino'): volume
    total (peso x repetições x séries) dos últimos 30 dias, somando por
    semana do calendário ou por rodada completa do treino (A+B+C+D).
    Ver EstatisticaService.agregar_progresso. O filtro por treino
    individual continua valendo (só o volume daquele treino, pela letra,
    somando todas as versões da janela).

    `periodo` (ver _periodo_da_requisicao) troca a janela de 30 dias pelo
    intervalo escolhido na tela; sem ele, continuam os últimos 30 dias.

    `user_id` (opcional) calcula para outro usuário -- usado pela tela de
    estatísticas do aluno vista pelo professor (professor.progresso_aluno).
    Sem ele, vale o usuário logado, como sempre. Com ele, o treino
    filtrado precisa ser do próprio usuário (id alheio vira resposta vazia).
    """
    vazio = {"semanas": [], "volumes": [], "cargas_medias": [], "detalhes": [], "sessoes_por_treino": []}

    codigo = None
    if treino and treino != 'todos':
        try:
            treino_id = int(treino)
        except (TypeError, ValueError):
            return jsonify(vazio)
        if user_id is None:
            treino_versao = TreinoVersao.query.filter_by(id=treino_id).first()
        else:
            treino_versao = TreinoService.get_by_id(treino_id, user_id=user_id)
        if not treino_versao:
            return jsonify(vazio)
        codigo = treino_versao.codigo

    versao_ativa = VersaoService.get_ativa(user_id=user_id)
    versao_id = versao_ativa.id if versao_ativa else None

    if periodo is None:
        base = EstatisticaService.get_sessoes_ultimos_30_dias(versao_id, user_id=user_id)
        return jsonify(EstatisticaService.agregar_progresso(
            base['sessoes'], base['treinos'], modo, treino=codigo
        ))

    hoje = EstatisticaService.hoje_brasil()
    # Período que termina no futuro (ex.: fim = fim do mês) é cortado em
    # hoje -- senão o gráfico ganharia semanas vazias que ainda não existem.
    dia_fim = min(periodo['dia_fim'], hoje) if periodo['dia_fim'] else hoje
    base = EstatisticaService.get_sessoes_periodo(
        versao_id=versao_id, user_id=user_id,
        dia_inicio=periodo['dia_inicio'], dia_fim=dia_fim
    )
    # "Tudo": o gráfico começa no primeiro treino registrado.
    dia_inicio = periodo['dia_inicio'] or min(
        (s['dia'] for s in base['sessoes']), default=dia_fim
    )
    return jsonify(EstatisticaService.agregar_progresso(
        base['sessoes'], base['treinos'], modo, treino=codigo,
        hoje=dia_fim, inicio=dia_inicio
    ))


@api_bp.route("/progresso/exercicios")
@login_required
def api_progresso_exercicios():
    """
    Exercícios feitos num treino (pela letra) nos dias informados --
    alimenta o modal que abre ao clicar numa barra do gráfico
    "Evolução do Volume" (ver EstatisticaService.
    get_exercicios_por_treino_e_dias). `dias` vem direto do
    sessoes_por_treino que /api/progresso já devolveu pro ponto clicado.
    """
    codigo = (request.args.get("codigo") or "").strip()
    dias_param = request.args.get("dias") or ""
    dias = [d for d in dias_param.split(",") if d]

    if not codigo or not dias:
        return jsonify([])

    return jsonify(EstatisticaService.get_exercicios_por_treino_e_dias(codigo, dias))


@api_bp.route("/kpis")
@login_required
@estatisticas_do_alvo
def api_kpis():
    """KPIs do período (volume, treinos, séries) com variação % vs. o
    período anterior de mesmo tamanho -- alimenta a faixa de destaque no
    topo das Estatísticas."""
    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    dias = request.args.get('dias', type=int, default=30)
    if periodo is None:
        kpis = EstatisticaService.calcular_kpis_periodo(user_id=_uid_alvo(), dias=dias)
    elif periodo['tudo']:
        kpis = EstatisticaService.calcular_kpis_periodo(user_id=_uid_alvo(), todo_periodo=True)
    elif periodo['dias']:
        kpis = EstatisticaService.calcular_kpis_periodo(user_id=_uid_alvo(), dias=periodo['dias'])
    else:
        kpis = EstatisticaService.calcular_kpis_periodo(
            user_id=_uid_alvo(), data_inicio=periodo['inicio'], data_fim=periodo['fim']
        )
    if not kpis:
        return jsonify({
            "dias": dias, "volume_total": 0, "volume_variacao": None,
            "treinos_realizados": 0, "treinos_variacao": None,
            "total_series": 0, "series_variacao": None
        })
    return jsonify(kpis)


@api_bp.route("/musculo-stats")
@login_required
@estatisticas_do_alvo
def api_musculo_stats():
    """
    Volume total e ranking por músculo, com filtro de período opcional --
    usado pelo quadro "Volume/Ranking por Músculo" na página do
    calendário. Aceita `dias=N` (últimos N dias corridos) OU
    `inicio=YYYY-MM-DD&fim=YYYY-MM-DD` (intervalo fechado). Sem nenhum
    dos dois, retorna o histórico completo.
    """
    dias = request.args.get('dias', type=int)
    inicio_str = request.args.get('inicio')
    fim_str = request.args.get('fim')

    data_inicio = data_fim = None
    if dias and dias > 0:
        data_fim = datetime.now(timezone.utc)
        data_inicio = _inicio_do_dia(EstatisticaService.hoje_brasil() - timedelta(days=dias - 1))
    elif inicio_str and fim_str:
        try:
            data_inicio = datetime.strptime(inicio_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            # fim é inclusivo (o dia inteiro selecionado no filtro), por
            # isso soma quase 24h ao início do dia final em vez de usar a
            # meia-noite do dia seguinte.
            data_fim = datetime.strptime(fim_str, "%Y-%m-%d").replace(tzinfo=timezone.utc) \
                + timedelta(days=1) - timedelta(seconds=1)
        except ValueError:
            return jsonify({"error": "Datas inválidas, use o formato AAAA-MM-DD"}), 400

    musculo_stats = EstatisticaService.calcular_por_musculo(
        user_id=_uid_alvo(), data_inicio=data_inicio, data_fim=data_fim)
    volume_maximo = max((v['volume_total'] for v in musculo_stats.values()), default=0)

    return jsonify({
        "musculos": musculo_stats,
        "volume_maximo": volume_maximo
    })


@api_bp.route("/mapa-muscular")
@login_required
@estatisticas_do_alvo
def api_mapa_muscular():
    """Séries da semana (?semana=0 atual, -1 anterior...; até 52 semanas
    para trás) com a faixa de referência, séries planejadas pela ficha
    ativa, fadiga estimada e força retida por músculo (sempre agora). Ver
    services/mapa_muscular_service.py."""
    from services.mapa_muscular_service import MapaMuscularService
    semana = request.args.get('semana', 0, type=int) or 0
    semana = max(-52, min(0, semana))
    return jsonify(MapaMuscularService.calcular(_uid_alvo(), semana))


@api_bp.route("/nivel-forca")
@login_required
@estatisticas_do_alvo
def api_nivel_forca():
    """Melhor 1RM estimado dos levantamentos com barra e o nível de força
    pelo peso corporal (precisa de User.peso_kg). Ver
    services/mapa_muscular_service.py."""
    from services.mapa_muscular_service import MapaMuscularService
    dados = MapaMuscularService.niveis_forca(_uid_alvo())
    dados['e_o_proprio'] = _uid_alvo() == current_user.id
    return jsonify(dados)


@api_bp.route("/peso-corporal", methods=["POST"])
@login_required
def api_peso_corporal():
    """Salva o peso corporal do próprio usuário (aba Força do mapa muscular:
    libera os níveis de força ali mesmo). Vira a pesagem de hoje no
    histórico (services/peso_service.py). Vazio desfaz a pesagem de hoje
    (o histórico antigo fica; pesagens se apagam no card de peso)."""
    from services.peso_service import PesoService, PesoInvalido
    dados = corpo_json_objeto()
    txt = str(dados.get('peso_kg') if dados.get('peso_kg') is not None else '').strip()
    if not txt:
        PesoService.limpar_peso_atual(current_user.id)
    else:
        try:
            PesoService.registrar(current_user.id, txt, origem='manual')
        except PesoInvalido:
            return jsonify({'erro': 'Peso corporal deve estar entre 30 e 300 kg.'}), 400
    return jsonify({'peso_kg': float(current_user.peso_kg) if current_user.peso_kg is not None else None})


# ----------------------------------------------------------------------------
# Pesagens (histórico de peso corporal)
# ----------------------------------------------------------------------------

def _alvo_pesagem():
    """(usuario_id, None) para quem pode LANÇAR/APAGAR pesagem: o próprio
    usuário (sem exigir plano -- o card do resumo pós-treino é de todos)
    ou, com ?aluno_id=N, o professor dono do vínculo (acesso aos alunos
    liberado) ou admin. Sem permissão: (None, resposta 403)."""
    aluno_id = request.args.get('aluno_id', type=int)
    if not aluno_id or aluno_id == current_user.id:
        return current_user.id, None
    from models import User, db
    from services.billing_service import BillingService
    aluno = db.session.get(User, aluno_id)
    professor = aluno.get_professor() if aluno else None
    dono = current_user.is_professor() and professor is not None and professor.id == current_user.id
    if not aluno or not (current_user.is_admin or dono):
        return None, (jsonify({'erro': 'Sem permissão para este aluno.'}), 403)
    if dono and not current_user.is_admin and not BillingService.professor_acesso_alunos_liberado(current_user):
        return None, (jsonify({'erro': 'Acesso aos alunos bloqueado: regularize a assinatura.'}), 403)
    return aluno.id, None


def _data_da_pesagem(valor):
    """'YYYY-MM-DD' -> date; None/'' -> None (hoje). ValueError se inválida."""
    if not valor:
        return None
    return datetime.strptime(str(valor), '%Y-%m-%d').date()


@api_bp.route("/pesagens/resumo")
@login_required
def api_pesagens_resumo():
    """Card de peso do resumo pós-treino: pesagem de hoje, última e
    tendência. Só do próprio usuário, sem exigir plano."""
    from services.peso_service import PesoService
    return jsonify(PesoService.resumo_para_registro(current_user.id))


@api_bp.route("/pesagens")
@login_required
@estatisticas_do_alvo
def api_pesagens():
    """Gráfico do card "Peso corporal" de Estatísticas (aluno ou professor
    vendo o aluno). Período: os mesmos parâmetros das outras APIs da tela;
    sem nada, 90 dias. Traz também as últimas pesagens, para editar."""
    from services.peso_service import PesoService
    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    hoje = EstatisticaService.hoje_brasil()
    if periodo is None:
        inicio, fim = hoje - timedelta(days=89), hoje
    elif periodo['tudo']:
        inicio, fim = None, hoje
    else:
        inicio, fim = periodo['dia_inicio'], periodo['dia_fim']
    uid = _uid_alvo()
    todos = PesoService.pesagens(uid)
    return jsonify({
        'pontos': PesoService.historico(uid, inicio, fim),
        'tendencia': PesoService.tendencia(uid, todos),
        'recentes': [{'data': d.isoformat(), 'peso': p} for d, p in reversed(todos[-5:])],
        'pode_editar': uid == current_user.id or current_user.is_professor() or current_user.is_admin,
    })


@api_bp.route("/pesagens", methods=["POST"])
@login_required
def api_pesagens_registrar():
    """Lança (ou substitui) a pesagem de um dia. JSON: peso_kg e, opcional,
    data (YYYY-MM-DD, padrão hoje) e origem ('treino' no resumo pós-treino).
    Professor lança para o aluno com ?aluno_id=N.

    nao_substituir=true (modal de Estatísticas): se o dia já tem pesagem,
    devolve 409 com a pesagem existente em vez de trocar sem avisar; o
    modal pergunta e reenvia sem o campo."""
    from models import PesoCorporal
    from services.peso_service import PesoService, PesoInvalido, hoje_brasil
    uid, negado = _alvo_pesagem()
    if negado:
        return negado
    dados = corpo_json_objeto()
    try:
        data = _data_da_pesagem(dados.get('data'))
    except ValueError:
        return jsonify({'erro': 'Data inválida.'}), 400
    if dados.get('nao_substituir') is True:
        existente = PesoCorporal.query.filter_by(usuario_id=uid, data=data or hoje_brasil()).first()
        if existente is not None:
            return jsonify({
                'erro': 'Já existe uma pesagem nesse dia.',
                'existente': {'data': existente.data.isoformat(), 'peso': float(existente.peso_kg)},
            }), 409
    origem = 'professor' if uid != current_user.id else (
        'treino' if dados.get('origem') == 'treino' else 'manual')
    try:
        p = PesoService.registrar(uid, dados.get('peso_kg'), data=data, origem=origem,
                                  registrado_por_id=current_user.id)
    except PesoInvalido as e:
        return jsonify({'erro': str(e)}), 400
    except ValueError as e:
        return jsonify({'erro': str(e)}), 400
    resumo = PesoService.resumo_para_registro(uid)
    resumo['salvo'] = {'data': p.data.isoformat(), 'peso': float(p.peso_kg)}
    return jsonify(resumo)


@api_bp.route("/pesagens/<data>", methods=["DELETE"])
@login_required
def api_pesagens_remover(data):
    """Apaga a pesagem de um dia (próprio usuário ou professor do aluno)."""
    from services.peso_service import PesoService
    uid, negado = _alvo_pesagem()
    if negado:
        return negado
    try:
        dia = _data_da_pesagem(data)
    except ValueError:
        dia = None
    if dia is None:
        return jsonify({'erro': 'Data inválida.'}), 400
    if not PesoService.remover(uid, dia):
        return jsonify({'erro': 'Não há pesagem nesse dia.'}), 404
    return jsonify({'ok': True})


@api_bp.route("/forca-relativa")
@login_required
@estatisticas_do_alvo
def api_forca_relativa():
    """1RM estimado ÷ peso corporal ao longo do tempo, nos exercícios com
    mais sessões do período (aba "Força relativa" do card de peso)."""
    from services.peso_service import PesoService
    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    if periodo is None:
        hoje = EstatisticaService.hoje_brasil()
        inicio, fim = _inicio_do_dia(hoje - timedelta(days=89)), datetime.now(timezone.utc)
    else:
        inicio, fim = periodo['inicio'], periodo['fim']
    return jsonify(PesoService.forca_relativa(_uid_alvo(), inicio, fim))


@api_bp.route("/progressao-forca")
@login_required
@estatisticas_do_alvo
def api_progressao_forca():
    """1RM estimado (Epley) ao longo do tempo para um exercício específico.

    `exercicio` vem no formato "<tipo>_<id>" (tipo 'usuario' ou 'base'),
    o mesmo formato de chave usado na Tabela de Progresso -- necessário
    porque IDs de exercício personalizado e de sistema vêm de sequências
    independentes e podem coincidir em número.
    """
    chave = request.args.get('exercicio', '')
    tipo, _, id_str = chave.partition('_')
    if tipo not in ('usuario', 'base') or not id_str.isdigit():
        return jsonify({"error": "Parâmetro 'exercicio' inválido, use '<usuario|base>_<id>'"}), 400

    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    pontos = EstatisticaService.progressao_forca_exercicio(
        tipo, int(id_str), user_id=_uid_alvo(),
        data_inicio=periodo['inicio'] if periodo else None,
        data_fim=periodo['fim'] if periodo else None
    )
    return jsonify({
        "labels": [p['data'].strftime('%d/%m') for p in pontos],
        "valores": [p['rm_estimado'] for p in pontos]
    })


@api_bp.route("/progressao-forca/exercicios")
@login_required
@estatisticas_do_alvo
def api_progressao_forca_exercicios():
    """Exercícios (chaves '<tipo>_<id>') com treino apontado no período.

    Mesmos parâmetros de período de /api/progressao-forca (dias=N,
    inicio=&fim= ou tudo=1; sem nada, histórico inteiro). Usado pelo
    seletor da seção "Progressão de Força" para oferecer só exercícios
    que têm dados no período escolhido.
    """
    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    chaves = EstatisticaService.exercicios_com_registro_no_periodo(
        user_id=_uid_alvo(), data_inicio=periodo['inicio'] if periodo else None,
        data_fim=periodo['fim'] if periodo else None
    )
    return jsonify({"exercicios": chaves})


@api_bp.route("/recordes-pessoais")
@login_required
@estatisticas_do_alvo
def api_recordes_pessoais():
    """Feed dos PRs (recordes pessoais de 1RM estimado) batidos recentemente."""
    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    if periodo is None:
        recordes = EstatisticaService.calcular_recordes_pessoais(user_id=_uid_alvo())
    else:
        recordes = EstatisticaService.calcular_recordes_pessoais(
            user_id=_uid_alvo(), data_inicio=periodo['inicio'], data_fim=periodo['fim'],
            todo_periodo=periodo['tudo']
        )
    return jsonify([{
        "nome": r['nome'],
        "carga": r['carga'],
        "reps": r['reps'],
        "rm_estimado": round(r['rm'], 1),
        "data": r['data'].strftime('%d/%m/%Y') if r['data'] else None
    } for r in recordes])


@api_bp.route("/atividade-geral")
@login_required
@estatisticas_do_alvo
def api_atividade_geral():
    """
    Números concretos de atividade dos últimos 30 dias: treinos
    realizados, séries, repetições, duração média e horário mais
    comum -- ver EstatisticaService.get_atividade_geral.
    """
    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    if periodo is None:
        dados = EstatisticaService.get_atividade_geral(user_id=_uid_alvo(), dias=30)
    elif periodo['tudo']:
        dados = EstatisticaService.get_atividade_geral(user_id=_uid_alvo(), todo_periodo=True)
    elif periodo['dias']:
        dados = EstatisticaService.get_atividade_geral(user_id=_uid_alvo(), dias=periodo['dias'])
    else:
        dados = EstatisticaService.get_atividade_geral(
            user_id=_uid_alvo(), data_inicio=periodo['inicio'], data_fim=periodo['fim']
        )
    if not dados:
        return jsonify({
            "treinos_realizados": 0,
            "total_series": 0,
            "total_repeticoes": 0,
            "duracao_media_min": None,
            "tempo_total_min": None,
            "horario_mais_comum": None,
            "distribuicao_horario": {}
        })
    return jsonify(dados)


# ============================================================================
# BUSCA DE MÚSCULOS E EXERCÍCIOS
# ============================================================================

@api_bp.route("/buscar-musculo")
@login_required
def api_buscar_musculo():
    """API para buscar músculo de um exercício"""
    nome = request.args.get("nome", "").strip()
    
    if not nome:
        return jsonify({"encontrado": False, "mensagem": "Nome não fornecido"})
    
    musculo = buscar_musculo_no_catalogo(nome)
    
    if musculo:
        return jsonify({
            "encontrado": True, 
            "musculo": musculo,
            "mensagem": f"Músculo encontrado: {musculo}"
        })
    else:
        return jsonify({
            "encontrado": False, 
            "mensagem": "Músculo não encontrado no catálogo"
        })


@api_bp.route("/buscar-exercicios")
@login_required
def api_buscar_exercicios():
    """Busca exercícios no catálogo do sistema (tabela exercicios_sistema,
    importada de data/exercises.json), por nome ou apelido.

    Antes lia storage/exercises-ptbr-full-translation.json, arquivo que não
    existe no repositório nem em produção: a busca de Admin > Gerenciar
    treinos sempre voltava vazia. Agora usa o mesmo catálogo do resto do app.
    """
    from services.catalogo_service import CatalogoService

    termo = request.args.get("termo", "").strip()
    try:
        resultados = CatalogoService.buscar_exercicios(termo=termo or None, limite=200)
        return jsonify([
            {"id": ex["id"], "nome": ex["nome"], "musculo": ex["musculo"]}
            for ex in resultados
        ])
    except Exception:
        logger.exception("Erro ao buscar catálogo")
        return jsonify([])


# ============================================================================
# VERIFICAÇÕES
# ============================================================================

@api_bp.route("/versao-exercicios/<int:versao_id>")
@login_required
def api_versao_exercicios(versao_id):
    """Retorna exercícios de uma versão"""
    exercicios = VersaoService.get_exercicios(versao_id)
    
    resultado = []
    for ex in exercicios:
        musculo_nome = ex.musculo_nome or "Não especificado"
        resultado.append({
            "id": ex.id,
            "nome": ex.nome,
            "musculo": musculo_nome
        })
    
    return jsonify(resultado)


# ============================================================================
# EVOLUÇÃO E ESTATÍSTICAS
# ============================================================================

@api_bp.route("/evolucao/<int:exercicio_id>")
@login_required
def api_evolucao_exercicio(exercicio_id):
    """Dados de evolução de um exercício"""
    exercicio = ExercicioService.get_by_id(exercicio_id)
    
    if not exercicio:
        return jsonify({"error": "Exercício não encontrado"}), 404
    
    registros = RegistroService.get_all({'exercicio_id': exercicio_id}, load_series=True)
    
    dados = []
    for r in registros:
        series_list = []
        for s in r.series:
            if s.carga is None:  # cardio: sem carga/repetições (services/cardio.py)
                continue
            series_list.append({
                "carga": float(s.carga),
                "repeticoes": s.repeticoes
            })
        
        from utils.exercise_utils import calcular_media_series, calcular_volume_total
        media_carga, media_reps = calcular_media_series(series_list)
        volume_total = calcular_volume_total(series_list)
        
        dados.append({
            "sessao": f"{r.periodo} - S{r.semana}",
            "series": series_list,
            "media_carga": media_carga,
            "media_reps": media_reps,
            "volume_total": volume_total,
            "num_series": len(series_list)
        })
    
    return jsonify({
        "exercicio": exercicio.nome,
        "dados": dados
    })


# ============================================================================
# CRIAÇÃO DE EXERCÍCIOS
# ============================================================================

@api_bp.route("/criar-exercicio", methods=["POST"])
@login_required
def api_criar_exercicio():
    """Cria um exercício via API"""
    data = corpo_json_objeto()
    
    if not data or not data.get("nome"):
        return jsonify({"success": False, "error": "Nome é obrigatório"}), 400
    
    novo_exercicio = ExercicioService.criar_exercicio_customizado(
        user_id=current_user.id,
        nome=data["nome"],
        musculo_nome=data.get("musculo", "Outros"),
        descricao=data.get("descricao", "")
    )
    
    if novo_exercicio:
        logger.info(f"Exercício {data['nome']} criado via API")
        return jsonify({"success": True, "id": novo_exercicio.id})
    else:
        return jsonify({"success": False, "error": "Erro ao criar exercício"}), 500


# ============================================================================
# CATÁLOGO DE EXERCÍCIOS
# ============================================================================

@api_bp.route("/catalogo/todos")
@login_required
def api_catalogo_todos():
    """Retorna todos os exercícios do catálogo"""
    from services.catalogo_service import CatalogoService

    # CORREÇÃO seção 14 (hardening de segurança): "limite" vinha direto
    # do cliente sem teto e ia parar num LIMIT de SQL -- um valor
    # gigante (ou negativo) força o banco a preparar/varrer muito mais
    # linhas do que a tela realmente usa. Trava em MAX_LIMITE, validação
    # local O(1), sem custo de query extra.
    MAX_LIMITE = 500
    limite = request.args.get("limite", MAX_LIMITE, type=int) or MAX_LIMITE
    limite = max(1, min(limite, MAX_LIMITE))

    try:
        exercicios = CatalogoService.get_todos_exercicios(limite=limite)
        return jsonify(exercicios)
    except Exception:
        logger.exception("Erro ao buscar catálogo")
        return jsonify([])


@api_bp.route("/catalogo/buscar")
@login_required
def api_catalogo_buscar():
    """Busca exercícios no catálogo"""
    termo = request.args.get("termo", "").strip()
    musculo = request.args.get("musculo", "").strip()
    
    from services.catalogo_service import CatalogoService
    
    try:
        resultados = CatalogoService.buscar_exercicios(
            termo=termo if termo else None,
            musculo=musculo if musculo else None
        )
        return jsonify(resultados)
    except Exception:
        logger.exception("Erro ao buscar no catálogo")
        return jsonify([])


@api_bp.route("/catalogo/musculos")
@login_required
def api_catalogo_musculos():
    """Retorna lista de músculos disponíveis no catálogo"""
    from services.catalogo_service import CatalogoService
    
    try:
        musculos = CatalogoService.get_musculos_disponiveis()
        return jsonify(musculos)
    except Exception:
        logger.exception("Erro ao buscar músculos do catálogo")
        return jsonify([])


# ============================================================================
# REORDENAR EXERCÍCIOS
# ============================================================================

@api_bp.route("/reordenar-exercicios", methods=["POST"])
@login_required
def api_reordenar_exercicios():
    """API para reordenar exercícios de um treino na versão"""
    try:
        data = corpo_json_objeto()
        
        versao_id = data.get('versao_id')
        treino_codigo = data.get('treino_codigo')
        nova_ordem = data.get('nova_ordem')
        
        if not versao_id or not treino_codigo or not nova_ordem:
            return jsonify({
                "success": False, 
                "error": "Dados incompletos"
            }), 400
        
        from services.exercicio_service import ExercicioService
        
        sucesso = ExercicioService.reordenar_exercicios(
            versao_id=versao_id,
            treino_codigo=treino_codigo,
            nova_ordem_ids=nova_ordem,
            user_id=current_user.id
        )
        
        if sucesso:
            return jsonify({"success": True})
        else:
            return jsonify({"success": False, "error": "Erro ao reordenar"}), 500
        
    except Exception:
        logger.exception("Erro na API reordenar-exercicios")
        # CORREÇÃO seção 13 (hardening de segurança): não devolver
        # str(e) ao cliente -- pode vazar detalhes internos (SQL, nomes
        # de tabela/coluna, caminhos do servidor). O detalhe real já foi
        # logado no server acima via logger.exception.
        return jsonify({"success": False, "error": "Não foi possível concluir a operação."}), 500


@api_bp.route("/professores/mapa")
@login_required
def api_professores_mapa():
    """Professores visíveis na área do mapa que o aluno está vendo.
    Zoom afastado -> agrupa em células de grade; zoom próximo (>=
    ZOOM_MINIMO_PONTOS_INDIVIDUAIS) -> sempre pontos individuais.
    Em qualquer um dos dois modos, cada item da resposta já vem
    marcado com "tipo": "ponto" (pino azul, clicável, abre o modal de
    solicitar vínculo) ou "tipo": "cluster" (bolha de contagem, clique
    só aproxima o zoom) -- uma célula da grade com um único professor
    vira "ponto" mesmo com o zoom afastado, em vez de virar bolha, pra
    não obrigar o aluno a ficar dando zoom repetido só pra conseguir
    clicar num professor isolado.
    Coordenadas sempre arredondadas a ~1km (privacidade -- LGPD)."""
    try:
        sul = float(request.args["sul"])
        oeste = float(request.args["oeste"])
        norte = float(request.args["norte"])
        leste = float(request.args["leste"])
        zoom = int(float(request.args["zoom"]))
    except (KeyError, ValueError):
        return jsonify(erro="Parâmetros inválidos"), 400

    if not (-90 <= sul < norte <= 90 and -180 <= oeste < leste <= 180):
        return jsonify(erro="Área inválida"), 400
    zoom = max(1, min(zoom, 19))

    def aproximar(valor):
        return round(valor, 2)

    def professor_para_json(professor):
        return {
            "id": professor.id,
            "nome": professor.nome_completo or professor.username,
            "slug": professor.professor_slug,
            "cidade": professor.professor_cidade,
            "uf": professor.professor_uf,
            "foto": professor.professor_foto_url,
            "foto_posicao": professor.professor_foto_posicao_css,
            "iniciais": professor.professor_iniciais,
        }

    if zoom < ZOOM_MINIMO_PONTOS_INDIVIDUAIS:
        celulas = GeolocalizacaoService.clusters_na_area(sul, oeste, norte, leste, zoom)

        ids_solo = [c["id_se_unico"] for c in celulas if c["total"] == 1]
        professores_solo = {
            p.id: p for p in GeolocalizacaoService.professores_por_id(ids_solo)
        }

        itens = []
        for c in celulas:
            professor = professores_solo.get(c["id_se_unico"]) if c["total"] == 1 else None
            if professor:
                itens.append({
                    "tipo": "ponto",
                    "lat": aproximar(professor.professor_latitude),
                    "lng": aproximar(professor.professor_longitude),
                    "professores": [professor_para_json(professor)],
                })
            else:
                itens.append({
                    "tipo": "cluster",
                    "lat": aproximar(c["lat"]),
                    "lng": aproximar(c["lng"]),
                    "total": c["total"],
                })
        return jsonify(itens=itens)

    pontos = {}
    for professor in GeolocalizacaoService.professores_na_area(sul, oeste, norte, leste):
        chave = (aproximar(professor.professor_latitude), aproximar(professor.professor_longitude))
        pontos.setdefault(chave, []).append(professor_para_json(professor))

    itens = [
        {"tipo": "ponto", "lat": lat, "lng": lng, "professores": lista}
        for (lat, lng), lista in pontos.items()
    ]
    return jsonify(itens=itens)


@api_bp.route("/professores/mapa/buscar-cidade")
@login_required
def api_mapa_buscar_cidade():
    """Sugestões de cidade pro campo de busca do mapa (ver
    static/js/mapa_professores.js) -- lista local dos municípios do
    IBGE (GeolocalizacaoService.buscar_cidades), não depende de
    nenhum professor cadastrado pra "existir" uma cidade; cada
    sugestão já vem marcada com tem_professor pra UI mostrar."""
    texto = (request.args.get("q") or "").strip()
    if len(texto) < 2:
        return jsonify(cidades=[])
    return jsonify(cidades=GeolocalizacaoService.buscar_cidades(texto))
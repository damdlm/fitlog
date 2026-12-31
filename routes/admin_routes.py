from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user
from services.treino_service import TreinoService
from services.exercicio_service import NOME_EXERCICIO_MAX, ExercicioService
from services.musculo_service import MusculoService
from services.versao_service import VersaoService
from services.billing_service import BillingService, CortesiaInvalidaError
from services.monitoring_service import MonitoringService
from services.acesso_tela_service import AcessoTelaService
from services.tela_controlada_service import TelaControladaService
from services.tela_controlada_professor_service import TelaControladaProfessorService
from services.crash_log_service import CrashLogService, pagina_do_travamento
from services.plano_service import PlanoService
from services.configuracao_service import ConfiguracaoService
from services.fitbot_limite_service import FitBotLimiteService
from utils.exercise_utils import buscar_musculo_no_catalogo
from utils.decorators import admin_required
from extensions import limiter
from models import db, User, ExercicioCustomizado, ExercicioUsuario, Musculo, RegistroTreino, HistoricoTreino, ExercicioSistema, TreinoVersao, VersaoExercicio, Plano
from sqlalchemy.orm import joinedload
from sqlalchemy import func
import logging
import re
from datetime import datetime

admin_bp = Blueprint('admin', __name__)
logger = logging.getLogger(__name__)


# =============================================
# GERENCIAR TREINOS E EXERCÍCIOS
# Acessível por admin, professor e aluno
# Cada usuário gerencia apenas seus próprios dados
# =============================================

@admin_bp.route("/gerenciar")
@login_required
def gerenciar():
    """Página de gerenciamento — acessível a todos os usuários logados"""
    treinos = TreinoService.get_all(user_id=current_user.id)

    # Exercícios customizados do usuário
    exercicios_custom = ExercicioCustomizado.query.options(
        joinedload(ExercicioCustomizado.musculo_ref)
    ).filter_by(usuario_id=current_user.id).order_by(ExercicioCustomizado.nome).all()

    # Exercícios da base adicionados pelo usuário
    exercicios_usuario = ExercicioUsuario.query.filter_by(
        usuario_id=current_user.id
    ).order_by(ExercicioUsuario.id).all()

    musculos = MusculoService.get_all_nomes()

    # Mapa exercicio_id -> treino_id, derivado da versão ativa do usuário
    # (ExercicioUsuario/ExercicioCustomizado não têm mais treino_id direto;
    # a associação exercício-treino agora vive em VersaoExercicio, por versão)
    exercicio_treino_map = {}
    versao_ativa = VersaoService.get_ativa(user_id=current_user.id)
    if versao_ativa:
        tv_ids_ativa = [
            tv.id for tv in TreinoVersao.query.filter_by(versao_id=versao_ativa.id).all()
        ]
        if tv_ids_ativa:
            versao_exercicios = VersaoExercicio.query.filter(
                VersaoExercicio.treino_versao_id.in_(tv_ids_ativa)
            ).all()
            for ve in versao_exercicios:
                if ve.exercicio_usuario_id:
                    exercicio_treino_map[ve.exercicio_usuario_id] = ve.treino_versao_id

    # Contagem de exercícios por treino (baseada na versão ativa)
    exercicios_por_treino = {}
    for ex in exercicios_custom:
        t_id = exercicio_treino_map.get(ex.id)
        if t_id:
            exercicios_por_treino[t_id] = exercicios_por_treino.get(t_id, 0) + 1

    # Últimas cargas
    ultimas_cargas = {}
    if exercicios_custom:
        ids_custom = [ex.id for ex in exercicios_custom]
        subq = db.session.query(
            RegistroTreino.exercicio_id,
            func.max(RegistroTreino.data_registro).label('max_data')
        ).filter(
            RegistroTreino.user_id == current_user.id,
            RegistroTreino.exercicio_id.in_(ids_custom)
        ).group_by(RegistroTreino.exercicio_id).subquery()

        cargas_query = db.session.query(
            RegistroTreino.exercicio_id,
            HistoricoTreino.carga
        ).join(
            subq,
            (RegistroTreino.exercicio_id == subq.c.exercicio_id) &
            (RegistroTreino.data_registro == subq.c.max_data)
        ).join(
            HistoricoTreino,
            HistoricoTreino.registro_id == RegistroTreino.id
        ).filter(HistoricoTreino.ordem == 1).all()

        ultimas_cargas = {ex_id: float(carga) for ex_id, carga in cargas_query}

    return render_template(
        "admin/gerenciar_treinos.html",
        treinos=treinos,
        exercicios=exercicios_custom,
        exercicios_usuario=exercicios_usuario,
        musculos=musculos,
        exercicios_por_treino=exercicios_por_treino,
        exercicio_treino_map=exercicio_treino_map,
        ultimas_cargas=ultimas_cargas
    )


# =============================================
# EXERCÍCIOS
# =============================================

@admin_bp.route("/salvar/exercicio", methods=["POST"])
@login_required
def salvar_exercicio():
    """Cria um novo exercício customizado para o usuário atual"""
    nome_exercicio = request.form.get("nome", "").strip()
    musculo = request.form.get("musculo", "").strip()
    descricao = request.form.get("descricao", "").strip()

    if not nome_exercicio:
        flash("Nome do exercício é obrigatório.", "danger")
        return redirect(url_for("admin.gerenciar"))

    # Resolver músculo automaticamente se não informado
    if not musculo:
        musculo_encontrado = buscar_musculo_no_catalogo(nome_exercicio)
        if musculo_encontrado:
            musculo = musculo_encontrado
            flash(f"Músculo '{musculo}' identificado automaticamente!", "info")
        else:
            musculo = "Outros"
            flash("Músculo não identificado, usando 'Outros'.", "warning")

    exercicio = ExercicioService.criar_exercicio_customizado(
        user_id=current_user.id,
        nome=nome_exercicio,
        musculo_nome=musculo,
        descricao=descricao
    )

    if exercicio:
        logger.info(f"Exercício '{nome_exercicio}' criado pelo usuário {current_user.id} ({current_user.tipo_usuario})")
        flash(f"Exercício '{nome_exercicio}' criado com sucesso!", "success")
    else:
        flash("Erro ao criar exercício!", "danger")

    return redirect(url_for("admin.gerenciar"))


@admin_bp.route("/editar/exercicio", methods=["POST"])
@login_required
def editar_exercicio():
    """Edita um exercício do usuário atual (customizado ou da base)"""
    # O template gerenciar_treinos.html chama essa rota via fetch() e
    # espera response.json() com {success, message} -- mas a rota sempre
    # fazia redirect() (resposta HTML), então response.json() sempre
    # lançava um erro de parse no JS e a edição parecia "não fazer nada"
    # silenciosamente. eh_ajax detecta isso pelo header que o próprio JS
    # já envia (X-Requested-With), e só nesse caso responde JSON -- mantém
    # o comportamento antigo (redirect + flash) para qualquer chamador
    # que não seja essa tela.
    eh_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    def responder(sucesso, mensagem, categoria):
        if eh_ajax:
            return jsonify({"success": sucesso, "message": mensagem})
        flash(mensagem, categoria)
        return redirect(url_for("admin.gerenciar"))

    exercicio_id = request.form.get("id", "").strip()
    nome_exercicio = request.form.get("nome", "").strip()
    musculo_nome = request.form.get("musculo", "").strip()
    descricao = request.form.get("descricao", "").strip()

    if not exercicio_id or not nome_exercicio:
        return responder(False, "Dados inválidos para edição.", "danger")

    if not re.fullmatch(r'[0-9]{1,9}', exercicio_id):
        return responder(False, "Dados inválidos para edição.", "danger")
    if len(nome_exercicio) > NOME_EXERCICIO_MAX:
        return responder(False, f"Nome muito longo (máximo {NOME_EXERCICIO_MAX} caracteres).", "danger")
    exercicio_id = int(exercicio_id)

    # Auto-detect músculo se não informado
    musculo_auto_detectado = None
    if not musculo_nome:
        musculo_encontrado = buscar_musculo_no_catalogo(nome_exercicio)
        if musculo_encontrado:
            musculo_nome = musculo_encontrado
            musculo_auto_detectado = musculo_nome
            if not eh_ajax:
                flash(f"Músculo atualizado para '{musculo_nome}'", "info")

    # Resolver/criar músculo no banco
    musculo_obj = None
    if musculo_nome:
        musculo_obj = MusculoService.get_or_create(musculo_nome)

    # Tenta como exercício customizado primeiro
    exercicio = ExercicioCustomizado.query.filter_by(
        id=exercicio_id, usuario_id=current_user.id
    ).first()

    if exercicio:
        exercicio.nome = nome_exercicio
        exercicio.descricao = descricao
        if musculo_obj:
            exercicio.musculo_id = musculo_obj.id
        db.session.commit()
        logger.info(f"Exercício customizado {exercicio_id} atualizado pelo usuário {current_user.id}")
        mensagem = "Exercício atualizado com sucesso!"
        if musculo_auto_detectado:
            mensagem += f" (músculo detectado automaticamente: {musculo_auto_detectado})"
        return responder(True, mensagem, "success")

    # Tenta como exercício da base (personalização)
    exercicio_usuario = ExercicioUsuario.query.filter_by(
        id=exercicio_id, usuario_id=current_user.id
    ).first()

    if exercicio_usuario:
        # BUG encontrado ao escrever teste para este fix: o código
        # gravava em .nome_personalizado/.descricao_personalizada, que
        # não existem no modelo ExercicioUsuario (ele só tem .nome,
        # .descricao, .musculo_id -- ver models.py). Como não são
        # colunas reais, o commit() não dava erro nenhum, só não salvava
        # nada: o usuário editava e a edição desaparecia silenciosamente.
        exercicio_usuario.nome = nome_exercicio
        exercicio_usuario.descricao = descricao
        if musculo_obj:
            exercicio_usuario.musculo_id = musculo_obj.id
        db.session.commit()
        logger.info(f"Exercício usuário {exercicio_id} atualizado pelo usuário {current_user.id}")
        mensagem = "Exercício atualizado com sucesso!"
        if musculo_auto_detectado:
            mensagem += f" (músculo detectado automaticamente: {musculo_auto_detectado})"
        return responder(True, mensagem, "success")

    return responder(False, "Exercício não encontrado ou sem permissão.", "danger")


@admin_bp.route("/excluir/exercicio/<int:exercicio_id>", methods=["POST"])
@login_required
def excluir_exercicio(exercicio_id):
    """Exclui um exercício do usuário atual"""
    # Tenta como customizado primeiro
    sucesso = ExercicioService.delete_exercicio_customizado(exercicio_id, user_id=current_user.id)

    # Tenta como ExercicioUsuario se necessário
    if not sucesso:
        sucesso = ExercicioService.delete_exercicio_usuario(exercicio_id, user_id=current_user.id)

    if sucesso:
        logger.info(f"Exercício {exercicio_id} excluído pelo usuário {current_user.id}")
        flash("Exercício excluído com sucesso!", "success")
    else:
        flash("Não foi possível excluir. O exercício pode estar em uso em uma versão de treino.", "danger")

    return redirect(url_for("admin.gerenciar"))


@admin_bp.route("/exercicio/detalhes/<int:exercicio_id>")
@login_required
def exercicio_detalhes(exercicio_id):
    """Detalhes de um exercício"""
    
    exercicio = None
    # Buscar em ambas as tabelas
    exercicio_usuario = ExercicioUsuario.query.filter_by(
        id=exercicio_id, usuario_id=current_user.id
    ).first()
    
    if exercicio_usuario:
        exercicio = exercicio_usuario
        exercicio.tipo = 'usuario'
    else:
        exercicio_base = db.session.get(ExercicioSistema, exercicio_id)
        if exercicio_base:
            exercicio = exercicio_base
            exercicio.tipo = 'base'
    
    if not exercicio:
        flash("Exercício não encontrado!", "danger")
        return redirect(url_for("admin.gerenciar"))
    
    from utils.version_utils import verificar_exercicio_em_versoes
    versoes = verificar_exercicio_em_versoes(exercicio_id, tipo_exercicio=exercicio.tipo)

    return render_template(
        "admin/exercicios_detalhes.html",
        exercicio=exercicio,
        versoes=versoes
    )


# =============================================
# COBRANÇA -- painel de contas (só admin)
# =============================================

@admin_bp.route("/contas")
@admin_required
def contas():
    """Lista alunos e professores com a situação de cobrança calculada,
    com filtros por tipo de usuário, plano e situação (inclusive
    'inadimplente', que junta past_due/blocked/pendente num filtro só).
    Ver BillingService.listar_contas para a lógica de cálculo."""
    tipo_usuario = request.args.get("tipo", "").strip() or None
    busca = request.args.get("busca", "").strip() or None
    situacao_codigo = request.args.get("situacao", "").strip() or None
    plano_codigo = request.args.get("plano", "").strip() or None

    contas_lista = BillingService.listar_contas(
        tipo_usuario=tipo_usuario,
        busca=busca,
        situacao_codigo=situacao_codigo,
        plano_codigo=plano_codigo,
    )

    total_inadimplentes = sum(1 for c in contas_lista if c["inadimplente"])
    planos = Plano.query.filter_by(ativo=True).order_by(Plano.tipo_usuario, Plano.preco_centavos).all()

    return render_template(
        "admin/contas.html",
        contas=contas_lista,
        total_inadimplentes=total_inadimplentes,
        planos=planos,
        filtro_tipo=tipo_usuario or "",
        filtro_busca=busca or "",
        filtro_situacao=situacao_codigo or "",
        filtro_plano=plano_codigo or "",
    )


@admin_bp.route("/contas/api/lista")
@admin_required
def contas_api():
    """Mesma filtragem de admin.contas, mas devolve só o pedaço de HTML
    das linhas da tabela (via partial admin/_contas_linhas.html) + o
    total de inadimplentes em JSON -- usado pelo filtro ao vivo em
    static/js/admin-contas.js, que troca o <tbody> a cada tecla digitada
    (com debounce) ou troca de select, sem recarregar a página."""
    tipo_usuario = request.args.get("tipo", "").strip() or None
    busca = request.args.get("busca", "").strip() or None
    situacao_codigo = request.args.get("situacao", "").strip() or None
    plano_codigo = request.args.get("plano", "").strip() or None

    contas_lista = BillingService.listar_contas(
        tipo_usuario=tipo_usuario,
        busca=busca,
        situacao_codigo=situacao_codigo,
        plano_codigo=plano_codigo,
    )
    total_inadimplentes = sum(1 for c in contas_lista if c["inadimplente"])

    html = render_template("admin/_contas_linhas.html", contas=contas_lista)
    return jsonify({"html": html, "total_inadimplentes": total_inadimplentes})


@admin_bp.route("/contas/<int:usuario_id>/cortesia", methods=["POST"])
@admin_required
def conceder_cortesia(usuario_id):
    """Concede ou atualiza a cortesia de um aluno/professor (Plano Fit /
    Premium como se estivesse pago). Data de fim opcional (último dia, no
    formato do <input type=date>); vazia = sem prazo. Se a pessoa paga no
    cartão, a cobrança é cancelada no Asaas antes. Ver
    BillingService.conceder_cortesia."""
    usuario = db.session.get(User, usuario_id)
    if usuario is None:
        flash('Conta não encontrada.', 'danger')
        return redirect(url_for('admin.contas'))
    ate = None
    ate_texto = request.form.get('ate', '').strip()
    if ate_texto:
        try:
            ate = datetime.strptime(ate_texto, '%Y-%m-%d').date()
        except ValueError:
            flash('Data de fim inválida.', 'danger')
            return redirect(url_for('admin.contas'))
    nome = usuario.nome_completo or usuario.username
    try:
        resultado = BillingService.conceder_cortesia(usuario, current_user, ate=ate, motivo=request.form.get('motivo'))
    except CortesiaInvalidaError as e:
        flash(str(e), 'danger')
    except Exception:
        db.session.rollback()
        logger.exception('Falha ao conceder cortesia ao usuario=%s', usuario_id)
        flash(f'Não foi possível conceder a cortesia a {nome}: a cobrança no cartão não pôde ser cancelada no Asaas. '
              'Nada foi alterado; tente de novo em alguns minutos.', 'danger')
    else:
        acao = 'atualizada' if resultado['atualizada'] else 'concedida'
        extra = ' A cobrança no cartão foi cancelada no Asaas.' if resultado['cobranca_cancelada'] else ''
        flash(f'Cortesia {acao} para {nome}.{extra}', 'success')
    return redirect(url_for('admin.contas'))


@admin_bp.route("/contas/<int:usuario_id>/cortesia/revogar", methods=["POST"])
@admin_required
def revogar_cortesia(usuario_id):
    """Encerra a cortesia na hora (vale de novo a situação real)."""
    usuario = db.session.get(User, usuario_id)
    if usuario is None:
        flash('Conta não encontrada.', 'danger')
        return redirect(url_for('admin.contas'))
    try:
        BillingService.revogar_cortesia(usuario, current_user)
    except CortesiaInvalidaError as e:
        flash(str(e), 'danger')
    else:
        flash(f'Cortesia de {usuario.nome_completo or usuario.username} encerrada.', 'success')
    return redirect(url_for('admin.contas'))


# =============================================
# MONITORAMENTO -- painel de saúde da aplicação (só admin)
# =============================================

@admin_bp.route("/monitoramento")
@admin_required
def monitoramento():
    """Painel de monitoramento: CPU/memória do processo, saúde do
    banco (Postgres), do cache (Redis) e indicadores rápidos de uso da
    aplicação. Renderiza com os dados já coletados na primeira carga;
    a partir daí, o próprio template atualiza via /admin/api/monitoramento
    (evita servir uma página em branco enquanto o JS carrega)."""
    metricas = MonitoringService.get_all_metrics()
    return render_template("admin/monitoramento.html", metricas=metricas)


@admin_bp.route("/funil")
@admin_required
def funil():
    """Do cadastro ao pagamento, por tipo de conta (services/funil_service.py)."""
    from services.funil_service import PERIODOS, FunilService
    dias = request.args.get("dias", type=int)
    if dias not in PERIODOS:
        dias = PERIODOS[0]
    return render_template("admin/funil.html", dias=dias, periodos=PERIODOS, grupos=[
        ("Alunos", "bi-person", FunilService.alunos(dias)),
        ("Professores", "bi-person-badge", FunilService.professores(dias)),
    ])


@admin_bp.route("/fitbot", methods=["GET", "POST"])
@admin_required
def fitbot():
    """Uso do FitBot (mensagens, usuários, custo estimado) e os limites:
    cota diária por usuário e teto mensal do app -- ver
    services/fitbot_limite_service.py. Os números vêm de FitBotMensagem
    (uma linha por pergunta respondida) e o custo, dos tokens registrados
    em FitBotChamada."""
    if request.method == "POST":
        try:
            limites = FitBotLimiteService.set_limites(
                request.form.get("limite_diario"), request.form.get("limite_mensal"),
                request.form.get("limite_fotos"), request.form.get("teto_usd"),
            )
        except ValueError as e:
            flash(str(e), 'danger')
        else:
            partes = [
                f"{limites['diario']} mensagens por usuário por dia" if limites['diario'] else "sem limite diário por usuário",
                f"{limites['fotos']} fotos por usuário por dia" if limites['fotos'] else "fotos sem limite próprio",
                f"teto de {limites['mensal']} mensagens no mês" if limites['mensal'] else "sem teto de mensagens no mês",
                f"teto de US$ {limites['teto_usd']:.2f} no mês".replace('.', ',') if limites['teto_usd'] else "sem teto em dólar",
            ]
            flash('Limites do FitBot salvos: ' + '; '.join(partes) + '.', 'success')
        return redirect(url_for('admin.fitbot'))

    return render_template("admin/fitbot.html", estat=FitBotLimiteService.estatisticas())


@admin_bp.route("/api/monitoramento")
@admin_required
def api_monitoramento():
    """Mesmo conteúdo da página acima, em JSON -- usado pelo
    auto-refresh no front-end (ver static/js/admin-monitoramento.js)."""
    return jsonify(MonitoringService.get_all_metrics())


@admin_bp.route("/api/monitoramento/historico")
@admin_required
def api_monitoramento_historico():
    """Série histórica (snapshots a cada ~10min, últimas 24h) para os
    gráficos de tendência do painel -- ver
    services/historico_metricas_service.py. Alimentada pelo comando CLI
    `flask monitoramento-capturar-snapshot`, rodado pelo Railway Cron."""
    from services.historico_metricas_service import HistoricoMetricasService
    horas = max(1, min(request.args.get("horas", default=24, type=int), 24 * 90))
    return jsonify(HistoricoMetricasService.obter_serie(horas=horas))


@admin_bp.route("/relatorio-telas")
@admin_required
def relatorio_telas():
    """Relatório de telas mais acessadas -- agregado por papel
    (aluno/professor/admin/anonimo), nunca por usuário específico. Ver
    services/acesso_tela_service.py e models.AcessoTela."""
    dias = request.args.get("dias", default=30, type=int)
    if dias not in (7, 30, 90):
        dias = 30
    relatorio = AcessoTelaService.get_relatorio(dias=dias)
    return render_template("admin/relatorio_telas.html", relatorio=relatorio)


# =============================================
# TELAS CONTROLADAS -- quais telas exigem plano pago, preço dos
# planos, e a chave geral de cobrança ativa/desativada (só admin)
# =============================================

@admin_bp.route("/telas-controladas", methods=["GET", "POST"])
@admin_required
def telas_controladas():
    """Página onde o admin escolhe quais telas ficam livres e quais
    exigem Fit/Pró/Premium ativo pra acessar (ver
    models.py:TelaControlada e utils/decorators.py:acesso_premium_
    required), quais telas de gestão de alunos do professor ficam
    bloqueadas quando ele está inadimplente/com plano vencido (ver
    models.py:TelaControladaProfessor e utils/decorators.py:
    professor_acesso_tela_required -- grupo separado do anterior),
    edita o preço dos planos Fit/Pró/Premium (ver
    services/plano_service.py), liga/desliga a cobrança no app
    inteiro -- modo grátis de lançamento -- e liga/desliga a
    visibilidade da própria tela de assinatura (ver
    services/configuracao_service.py).

    Cinco formulários numa página só, diferenciados pelo campo oculto
    'acao' -- cada um processa e salva só a parte dele, sem mexer nas
    outras."""
    if request.method == "POST":
        acao = request.form.get("acao")

        if acao == "planos":
            resultado = PlanoService.atualizar_precos(request.form)
            if not resultado.ok:
                for erro in resultado.erros:
                    flash(erro, 'danger')
            else:
                flash('Preço dos planos atualizado!', 'success')
            return redirect(url_for('admin.telas_controladas'))

        if acao == "cobranca":
            ativa = request.form.get("cobranca_ativa") == "on"
            ConfiguracaoService.set_cobranca_ativa(ativa)
            if ativa:
                flash('Cobrança reativada -- planos voltam a ser exigidos normalmente.', 'success')
            else:
                flash('Cobrança desativada -- o app está liberado em modo grátis pra todo mundo.', 'warning')
            return redirect(url_for('admin.telas_controladas'))

        if acao == "tela_assinatura":
            ativa = request.form.get("tela_assinatura_ativa") == "on"
            ConfiguracaoService.set_tela_assinatura_ativa(ativa)
            if ativa:
                flash('Tela de assinatura reativada -- volta a aparecer no menu pra todo mundo.', 'success')
            elif ConfiguracaoService.cobranca_ativa():
                flash('Tela de assinatura marcada como desativada, mas ela continua aparecendo enquanto a '
                      'cobrança estiver ligada -- sem ela, quem precisa pagar não teria como. '
                      'Ela some quando o modo grátis for ligado.', 'warning')
            else:
                flash('Tela de assinatura desativada -- escondida do menu e bloqueada pra quem não é admin.', 'warning')
            return redirect(url_for('admin.telas_controladas'))

        if acao == "plano_padrao":
            # versao_padrao_id vazio (opção "Nenhum") desliga o recurso.
            bruto = (request.form.get("versao_padrao_id") or "").strip()
            try:
                versao_id = int(bruto) if bruto else None
            except ValueError:
                flash('Versão inválida.', 'danger')
                return redirect(url_for('admin.telas_controladas'))
            try:
                ConfiguracaoService.set_versao_padrao(versao_id, admin_id=current_user.id)
            except ValueError as e:
                flash(str(e), 'danger')
            else:
                if versao_id is None:
                    flash('Plano padrão desligado -- alunos novos voltam a começar sem versão.', 'warning')
                else:
                    flash('Plano padrão definido! Todo aluno novo (sem professor) receberá uma cópia dele.', 'success')
            return redirect(url_for('admin.telas_controladas'))

        if acao == "telas_professor":
            chaves_marcadas = set(request.form.getlist("bloqueia_professor"))
            TelaControladaProfessorService.atualizar(chaves_marcadas)
            flash('Configuração de telas do professor salva!', 'success')
            return redirect(url_for('admin.telas_controladas'))

        # acao == "telas" (ou ausente, formulário antigo sem o campo)
        chaves_marcadas = set(request.form.getlist("bloqueia"))
        TelaControladaService.atualizar(chaves_marcadas)
        flash('Configuração de telas salva!', 'success')
        return redirect(url_for('admin.telas_controladas'))

    telas = TelaControladaService.listar_todas()
    telas_professor = TelaControladaProfessorService.listar_todas()
    planos = PlanoService.listar_editaveis()
    cobranca_ativa = ConfiguracaoService.cobranca_ativa()
    tela_assinatura_ativa = ConfiguracaoService.tela_assinatura_ativa()

    # Plano padrão: candidatas são as versões do PRÓPRIO admin (é nelas
    # que ele monta os treinos, pela tela "Cadastrar Treinos" de sempre),
    # com contagem de treinos/exercícios pra deixar claro quais já servem.
    versao_padrao_id = ConfiguracaoService.get_versao_padrao_id()
    versoes_admin = []
    for v in VersaoService.get_all(user_id=current_user.id):
        treinos_v = TreinoVersao.query.filter_by(versao_id=v.id).all()
        n_exercicios = sum(len(t.exercicios) for t in treinos_v)
        versoes_admin.append({
            'id': v.id,
            'numero': v.numero_versao,
            'descricao': v.descricao,
            'ativa': v.data_fim is None,
            'n_treinos': len(treinos_v),
            'n_exercicios': n_exercicios,
            'utilizavel': n_exercicios > 0,
        })

    return render_template(
        "admin/telas_controladas.html",
        telas=telas,
        telas_professor=telas_professor,
        planos=planos,
        cobranca_ativa=cobranca_ativa,
        tela_assinatura_ativa=tela_assinatura_ativa,
        versao_padrao_id=versao_padrao_id,
        versoes_admin=versoes_admin,
    )


# =============================================
# CRASH LOGS -- travamentos de frontend e backend (só admin visualiza)
# =============================================

@admin_bp.route("/crash-logs")
@admin_required
def crash_logs():
    """Painel com os travamentos registrados: frontend (erro JS não
    tratado, promise rejeitada, UI travada, ou indício de que a sessão
    anterior morreu sem um encerramento limpo -- ver
    static/js/crash-watchdog.js) e backend (exceção 500 não tratada --
    ver app.py:erro_500). Ver CrashLogService para a lógica."""
    origem = request.args.get("origem", "").strip() or None
    page = request.args.get("page", default=1, type=int)
    paginacao = CrashLogService.listar(origem=origem, page=page, per_page=30)
    total_recentes = CrashLogService.contar_recentes(horas=24)
    # "Crash da sessão anterior": a coluna Onde mostra a página que travou
    # (vem no fim da mensagem), não a que abriu depois e enviou o relato.
    paginas = {log.id: pagina_do_travamento(log.tipo, log.mensagem, log.url)
               for log in paginacao.items}
    return render_template(
        "admin/crash_logs.html",
        paginacao=paginacao,
        logs=paginacao.items,
        paginas=paginas,
        filtro_origem=origem or "",
        total_recentes=total_recentes,
    )


@admin_bp.route("/crash-logs/api/reportar", methods=["POST"])
# Rota anônima que grava no banco: além do limite por minuto, teto por
# dia por usuário/IP e um teto diário global (todos juntos), pra que
# ninguém consiga encher a tabela crash_logs (até ~10 KB por registro).
@limiter.limit("20 per minute;200 per day")
@limiter.limit("2000 per day", key_func=lambda: "crash-logs-global")
def api_reportar_crash():
    """Recebe um travamento reportado pelo navegador (ver
    static/js/crash-watchdog.js) e grava junto dos travamentos de
    backend, pro mesmo painel.

    Sem @login_required/@admin_required de propósito: um travamento
    pode acontecer em qualquer tela, inclusive antes do login (ex: na
    própria tela de login) -- protegido só por CSRF (igual qualquer
    outro POST da aplicação; o token vai como campo de formulário
    'csrf_token' porque o envio usa navigator.sendBeacon, que não
    permite cabeçalho customizado) e por rate limit, pra não virar um
    jeito de floodar a tabela.

    Sempre responde 204: o frontend normalmente usa sendBeacon (que
    nem lê a resposta) e, de qualquer forma, o reload já vai acontecer
    independente do resultado -- não faz sentido o próprio relatório
    de erro poder gerar um novo erro no cliente."""
    mensagem = (request.form.get("mensagem") or "").strip()
    if not mensagem:
        return ("", 204)

    usuario_id = current_user.id if current_user.is_authenticated else None
    CrashLogService.registrar_frontend(
        tipo=(request.form.get("tipo") or "").strip(),
        mensagem=mensagem,
        detalhes=request.form.get("detalhes"),
        url=request.form.get("url"),
        user_agent=request.headers.get("User-Agent"),
        usuario_id=usuario_id,
    )
    return ("", 204)
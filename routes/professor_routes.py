from flask import Blueprint, make_response, render_template, request, redirect, url_for, flash, jsonify, abort, session
from utils.resposta_etag import responder_com_etag, versao_dos_templates
from utils.validators import erro_tamanho_campos, erro_telefone, erros_senha, validar_email, validar_username
from flask_login import login_required, current_user
from models import db, User, AlunoProfessor, RegistroTreino, SolicitacaoVinculo, VersaoGlobal, HistoricoTreino, Notificacao, TreinoVersao
from services.base_service import BaseService
from services.treino_service import TreinoService
from services.exercicio_service import ExercicioService, erro_nome_exercicio
from services.versao_service import VersaoService
from services.estatistica_service import EstatisticaService
from routes.api_routes import _api_progresso_agregado, _periodo_da_requisicao
from services.musculo_service import MusculoService
from services.billing_service import BillingService
from services.dashboard_service import DashboardService
from services.notificacao_service import NotificacaoService
from services.professor_perfil_service import (
    ProfessorPerfilService, ESPECIALIDADES_GRUPOS, ESTILOS_PAGINA,
)
from services.avaliacao_professor_service import AvaliacaoProfessorService
from utils.decorators import professor_acesso_alunos_required, professor_acesso_tela_required
from extensions import limiter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy import func
import logging
from utils.validators import corpo_json_objeto
from services.cardio import volume_da_serie
from utils.ficha_tela import mapas_da_ficha
from utils.date_utils import limitar_data
from utils.meta_treino import parse_meta_form

professor_bp = Blueprint('professor', __name__, url_prefix='/professor')
logger = logging.getLogger(__name__)

# =============================================
# DASHBOARD OPERACIONAL
# =============================================

@professor_bp.route('/dashboard')
@login_required
@professor_acesso_tela_required('professor_dashboard')
def dashboard():
    """Painel operacional do professor: 'o que eu preciso fazer hoje'.

    Todos os números vêm de DashboardService.dados_professor, sempre
    escopados a current_user.id (nunca a um ID vindo do request) --
    mesmo padrão de autorização das demais rotas deste arquivo. Não é
    uma tela premium (não passa por @acesso_premium_required), mas
    fica sujeita ao bloqueio por inadimplência configurável pelo admin
    em "Telas Controladas do Professor" (ver
    professor_acesso_tela_required).
    """
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    dados = DashboardService.dados_professor(current_user.id)
    alertas, alertas_vistos = DashboardService.separar_vistos(current_user.id, dados.get('alertas'))

    hora_atual = datetime.now(ZoneInfo('America/Sao_Paulo')).hour
    if hora_atual < 12:
        saudacao = 'Bom dia'
    elif hora_atual < 18:
        saudacao = 'Boa tarde'
    else:
        saudacao = 'Boa noite'

    from services.billing_service import BillingService
    return render_template('professor/dashboard.html', dados=dados, saudacao=saudacao,
                           alertas=alertas, alertas_vistos=alertas_vistos,
                           limite_alunos=BillingService.limite_alunos_info(current_user))


@professor_bp.route('/alertas/visto', methods=['POST'])
@login_required
@professor_acesso_tela_required('professor_dashboard')
def marcar_alerta_visto():
    """Marca (ou desfaz, com "desfazer": true) um alerta do painel como
    visto. JSON: {aluno_id, tipo, chave}. Só vale para aluno com vínculo
    ativo com o professor logado -- o aluno_id do request é conferido."""
    if not current_user.is_professor():
        return jsonify({'ok': False, 'erro': 'Acesso negado.'}), 403
    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        return jsonify({'ok': False, 'erro': 'Requisição inválida.'}), 400
    try:
        aluno_id = int(dados.get('aluno_id'))
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'erro': 'Aluno inválido.'}), 400
    tipo = str(dados.get('tipo') or '')
    chave = str(dados.get('chave') or '')
    ok = DashboardService.marcar_visto(current_user.id, aluno_id, tipo, chave,
                                       desfazer=bool(dados.get('desfazer')))
    if not ok:
        return jsonify({'ok': False, 'erro': 'Alerta não encontrado.'}), 404
    return jsonify({'ok': True})


# =============================================
# MESMA FICHA PARA VÁRIOS ALUNOS (lote 4)
# =============================================

@professor_bp.route('/fichas/aplicar', methods=['GET', 'POST'])
@login_required
@professor_acesso_tela_required('professor_meus_alunos')
@professor_acesso_alunos_required
@limiter.limit("20 per hour", methods=['POST'], key_func=lambda: f"ficha-varios-{current_user.id}")
def aplicar_ficha_varios():
    """Escolhe uma ficha, marca os alunos e diz como aplicar (agora, quando
    a atual vencer ou como sugestão). O resultado volta aluno por aluno,
    inclusive os ignorados com o motivo."""
    from services.ficha_lote_service import FichaLoteService
    if not current_user.is_professor():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    resultados = None
    form = {'fonte': request.args.get('fonte', ''), 'alunos': [], 'modo': 'agora', 'validade': '__manter__'}
    if request.args.get('aluno', type=int):
        form['alunos'] = [request.args.get('aluno', type=int)]
    if request.method == 'POST':
        form = {'fonte': request.form.get('fonte', ''), 'alunos': request.form.getlist('alunos', type=int),
                'modo': request.form.get('modo', ''), 'validade': request.form.get('validade', '__manter__')}
        validade = form['validade']
        if validade == 'meses':
            validade = request.form.get('validade_meses') or ''
            form['validade_meses'] = validade
        elif validade == 'sem':
            validade = None
        try:
            resultados = FichaLoteService.aplicar(current_user, form['fonte'], form['alunos'], form['modo'],
                                                  validade=validade)
            form['alunos'] = []  # evita reenviar sem querer
        except ValueError as e:
            flash(str(e), 'danger')
    dados = FichaLoteService.dados_tela(current_user.id)
    return render_template('professor/aplicar_ficha_varios.html', dados=dados, form=form,
                           resultados=resultados,
                           pendentes=FichaLoteService.pendentes_do_professor(current_user.id))


@professor_bp.route('/fichas/envio/<int:envio_id>/cancelar', methods=['POST'])
@login_required
@professor_acesso_tela_required('professor_meus_alunos')
def cancelar_envio_ficha(envio_id):
    from services.ficha_lote_service import FichaLoteService
    if FichaLoteService.cancelar(envio_id, current_user.id):
        flash('Envio cancelado.', 'info')
    else:
        flash('Este envio não está mais pendente.', 'warning')
    return redirect(url_for('professor.aplicar_ficha_varios'))


# =============================================
# GERENCIAMENTO DE ALUNOS
# =============================================

@professor_bp.route('/alunos')
@login_required
@professor_acesso_tela_required('professor_meus_alunos')
def listar_alunos():
    """Lista os alunos vinculados e ativos do professor"""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    busca = request.args.get('busca', '').strip()
    
    # Uma única query com joinedload evita o N+1 de buscar cada aluno
    # individualmente (db.session.get dentro do loop).
    vinculos = (AlunoProfessor.query
                .options(joinedload(AlunoProfessor.aluno))
                .filter_by(professor_id=current_user.id, ativo=True)
                .all())
    
    busca_lower = busca.lower()
    alunos_data = []
    for vinculo in vinculos:
        aluno = vinculo.aluno
        if not aluno or not aluno.ativo:
            continue
        if busca_lower and busca_lower not in (aluno.nome_completo or '').lower() \
                and busca_lower not in aluno.username.lower() \
                and busca_lower not in aluno.email.lower():
            continue
        alunos_data.append({'aluno': aluno, 'vinculado_desde': vinculo.data_associacao})
    
    alunos_data.sort(key=lambda d: (d['aluno'].nome_completo or d['aluno'].username).lower())
    
    # Pr3: em vez de "154 registro(s)", quando foi o último treino, a média
    # de treinos por semana (dias treinados nas últimas 4 semanas) e quem
    # está parado. Duas queries para a lista inteira (sem N+1).
    atividade = _atividade_dos_alunos([d['aluno'].id for d in alunos_data])
    for d in alunos_data:
        d.update(atividade.get(d['aluno'].id, {'ultimo': None, 'dias_sem': None, 'dias_4sem': 0,
                                               'por_semana': 0, 'parado': False}))

    from services.billing_service import BillingService
    return render_template('professor/alunos.html',
                         alunos_data=alunos_data,
                         busca=busca,
                         limite_alunos=BillingService.limite_alunos_info(current_user))


# Sem treinar há mais que isso: selo "Parado há N dias" na lista de alunos.
DIAS_PARADO = 7


def _atividade_dos_alunos(aluno_ids):
    """{aluno_id: {'ultimo': date|None, 'dias_sem': int|None,
    'por_semana': float, 'parado': bool}} -- último dia treinado e média
    de dias treinados por semana nas últimas 4 semanas."""
    if not aluno_ids:
        return {}
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    ultimos = dict(db.session.query(RegistroTreino.user_id, func.max(RegistroTreino.data_registro))
                   .filter(RegistroTreino.user_id.in_(aluno_ids))
                   .group_by(RegistroTreino.user_id).all())
    inicio = datetime.combine(hoje - timedelta(days=27), datetime.min.time())
    dias = dict(db.session.query(RegistroTreino.user_id,
                                 func.count(func.distinct(func.date(RegistroTreino.data_registro))))
                .filter(RegistroTreino.user_id.in_(aluno_ids), RegistroTreino.data_registro >= inicio)
                .group_by(RegistroTreino.user_id).all())
    saida = {}
    for aid in aluno_ids:
        ultimo = ultimos.get(aid)
        ultimo_dia = ultimo.date() if hasattr(ultimo, 'date') else ultimo
        dias_sem = (hoje - ultimo_dia).days if ultimo_dia else None
        saida[aid] = {
            'ultimo': ultimo_dia,
            'dias_sem': max(dias_sem, 0) if dias_sem is not None else None,
            'dias_4sem': dias.get(aid) or 0,
            'por_semana': round((dias.get(aid) or 0) / 4, 1),
            'parado': dias_sem is not None and dias_sem > DIAS_PARADO,
        }
    return saida


def _voltar_ao_novo_aluno(*mensagens):
    """Mostra o(s) erro(s) e volta ao formulário mantendo o que o professor
    digitou (menos a senha, que nunca é devolvida ao navegador)."""
    for mensagem in mensagens:
        flash(mensagem, 'danger')
    session['novo_aluno_form'] = {
        campo: request.form.get(campo, '')
        for campo in ('nome_completo', 'username', 'email', 'telefone')
    }
    return redirect(url_for('professor.novo_aluno'))


@professor_bp.route('/aluno/novo', methods=['GET', 'POST'])
@login_required
@professor_acesso_tela_required('professor_novo_aluno')
def novo_aluno():
    """Cadastra um novo aluno e já vincula ao professor"""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    # Valida o limite do plano já ao abrir o formulário (GET), não só ao
    # gravar (POST) -- evita o professor preencher tudo pra só então ser
    # barrado. Mantido também no POST como proteção contra acesso direto.
    if request.method == 'POST':
        # Dois cadastros juntos passavam os dois no limite do plano.
        BaseService.travar_usuario(current_user.id)
    if not current_user.is_admin:
        pode, mensagem = BillingService.pode_cadastrar_aluno(current_user)
        if not pode:
            flash(mensagem, 'warning')
            return redirect(url_for('billing.minha_assinatura'))

    if request.method == 'POST':
        # Mesma regra do perfil. Com espaço no fim ou "@" no nome, o aluno era
        # criado e não conseguia entrar com o usuário que recebeu.
        username = (request.form.get('username') or '').strip().lower()
        email = request.form.get('email')
        password = request.form.get('password')
        nome_completo = request.form.get('nome_completo')
        telefone = request.form.get('telefone')
        
        if not username or not email or not password:
            return _voltar_ao_novo_aluno('Todos os campos são obrigatórios')
        
        ok_username, msg_username = validar_username(username)
        if not ok_username:
            return _voltar_ao_novo_aluno(msg_username)

        email = email.strip()
        ok_email, msg_email = validar_email(email)
        if not ok_email:
            return _voltar_ao_novo_aluno(msg_email)

        erro_tamanho = erro_tamanho_campos(nome_completo=nome_completo, telefone=telefone) or erro_telefone(telefone)
        if erro_tamanho:
            return _voltar_ao_novo_aluno(erro_tamanho)
        
        # Mesma política do cadastro público (8+ caracteres e fora da lista
        # de senhas óbvias -- utils/validators.py:erros_senha).
        erros_da_senha = erros_senha(password, username=username, email=email)
        if erros_da_senha:
            return _voltar_ao_novo_aluno(*erros_da_senha)
        
        if User.username_em_uso(username):
            return _voltar_ao_novo_aluno('Nome de usuário já existe')
        
        if User.buscar_por_email(email):
            return _voltar_ao_novo_aluno('E-mail já cadastrado')
        
        aluno = User(
            username=username,
            email=email,
            tipo_usuario='aluno',
            nome_completo=nome_completo,
            telefone=telefone,
            ativo=True,
            # Conta criada por um professor autenticado: o aluno não passa
            # pela confirmação de e-mail do cadastro público (o professor
            # é quem informa o e-mail e a senha inicial).
            email_verificado_em=datetime.now(timezone.utc),
        )
        aluno.set_password(password, por_terceiro=True)
        
        db.session.add(aluno)
        try:
            db.session.flush()
        except IntegrityError:
            # Outra pessoa pegou o mesmo usuário ou e-mail neste instante.
            db.session.rollback()
            return _voltar_ao_novo_aluno('Nome de usuário ou e-mail já cadastrado')
        
        vinculo = AlunoProfessor(
            aluno_id=aluno.id,
            professor_id=current_user.id,
            data_associacao=datetime.now(timezone.utc),
            ativo=True
        )
        db.session.add(vinculo)

        # Mesmo trial de 30 dias do cadastro público (auth.register) --
        # ver services/billing_service.py:iniciar_trial. Entra na
        # mesma transação (commit único logo abaixo).
        BillingService.iniciar_trial(aluno)

        db.session.commit()
        
        logger.info(f"Professor {current_user.id} cadastrou novo aluno {aluno.id}")
        flash(f'Aluno {nome_completo or username} cadastrado com sucesso!', 'success')
        return redirect(url_for('professor.visualizar_aluno', aluno_id=aluno.id))
    
    return render_template('professor/novo_aluno.html', form=session.pop('novo_aluno_form', {}))


@professor_bp.route('/aluno/<int:aluno_id>')
@login_required
@professor_acesso_alunos_required
def visualizar_aluno(aluno_id):
    """Visualiza detalhes de um aluno específico"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para ver este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    registros = RegistroTreino.query.filter_by(user_id=aluno.id).count()
    
    ultimos_registros = RegistroTreino.query.filter_by(user_id=aluno.id)\
        .options(joinedload(RegistroTreino.exercicio_base), joinedload(RegistroTreino.exercicio),
                 joinedload(RegistroTreino.treino_ref), selectinload(RegistroTreino.series))\
        .order_by(RegistroTreino.data_registro.desc())\
        .limit(10).all()
    
    versao_ativa = VersaoService.get_ativa(user_id=aluno.id)

    from services.peso_service import PesoService
    peso_tendencia = PesoService.tendencia(aluno.id, minimo_dias=21)

    from services.avaliacao_fisica_service import AvaliacaoFisicaService
    # None para o admin: ele abre a página do aluno, mas não a avaliação.
    avaliacao_situacao = AvaliacaoFisicaService.situacao_para_professor(aluno) if _e_o_professor_de(aluno) else None
    return render_template('professor/visualizar_aluno.html',
                         aluno=aluno,
                         avaliacao_situacao=avaliacao_situacao,
                         avaliacao_data=(AvaliacaoFisicaService.data_da_ultima(aluno.id)
                                         if avaliacao_situacao == 'liberada' else None),
                         peso_tendencia=peso_tendencia,
                         registros=registros,
                         ultimos_registros=ultimos_registros,
                         versao_ativa=versao_ativa)


@professor_bp.route('/aluno/desativar/<int:aluno_id>', methods=['POST'])
@login_required
@professor_acesso_alunos_required
def desativar_aluno(aluno_id):
    """Desativa um aluno — ação restrita ao admin"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not current_user.is_admin:
        flash('Você não tem permissão para desativar este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    # Desativado não entra mais no app (nem para cancelar): se paga no cartão,
    # a recorrência é cancelada no Asaas antes, senão seguiria cobrando.
    assinatura = aluno.assinatura
    if (assinatura is not None and assinatura.status == 'active'
            and assinatura.gateway_subscription_id and not assinatura.cancelado_em):
        try:
            BillingService.cancelar_assinatura(aluno)
        except Exception:
            db.session.rollback()
            logger.exception('Desativar aluno %s: falha ao cancelar a assinatura no Asaas', aluno.id)
            flash('Não foi possível cancelar a assinatura do aluno no sistema de pagamento. '
                  'O aluno não foi desativado; tente novamente.', 'danger')
            return redirect(url_for('professor.listar_alunos'))
    aluno.ativo = False
    db.session.commit()
    flash(f'Aluno {aluno.nome_completo or aluno.username} desativado com sucesso!', 'success')
    return redirect(url_for('professor.listar_alunos'))


@professor_bp.route('/aluno/reativar/<int:aluno_id>', methods=['POST'])
@login_required
@professor_acesso_alunos_required
def reativar_aluno(aluno_id):
    """Reativa um aluno — ação restrita ao admin"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not current_user.is_admin:
        flash('Você não tem permissão para reativar este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    aluno.ativo = True
    db.session.commit()
    flash(f'Aluno {aluno.nome_completo or aluno.username} reativado com sucesso!', 'success')
    return redirect(url_for('professor.listar_alunos'))


@professor_bp.route('/aluno/remover-vinculo/<int:aluno_id>', methods=['POST'])
@login_required
@professor_acesso_alunos_required
def remover_vinculo(aluno_id):
    """Remove o vínculo entre professor e aluno"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para remover este vínculo.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    assoc = AlunoProfessor.query.filter_by(aluno_id=aluno_id, ativo=True).first()
    if assoc:
        BaseService.encerrar_vinculo(assoc)
        db.session.commit()
        flash(f'Vínculo com {aluno.nome_completo or aluno.username} removido!', 'success')
    
    return redirect(url_for('professor.listar_alunos'))


@professor_bp.route('/aluno/editar/<int:aluno_id>', methods=['GET', 'POST'])
@login_required
@professor_acesso_alunos_required
def editar_aluno(aluno_id):
    """Edita os dados de um aluno — ação restrita ao admin"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not current_user.is_admin:
        flash('Você não tem permissão para editar este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    if request.method == 'POST':
        nome_completo = request.form.get('nome_completo')
        email = (request.form.get('email') or '').strip()
        telefone = request.form.get('telefone')
        nova_senha = request.form.get('nova_senha')

        if not email:
            flash('Informe o e-mail do aluno.', 'danger')
            return redirect(url_for('professor.editar_aluno', aluno_id=aluno.id))

        ok_email, msg_email = validar_email(email)
        erro_tamanho = None if not ok_email else erro_tamanho_campos(nome_completo=nome_completo, telefone=telefone)
        if ok_email and not erro_tamanho and (telefone or '') != (aluno.telefone or ''):
            erro_tamanho = erro_telefone(telefone)
        if not ok_email or erro_tamanho:
            flash(msg_email if not ok_email else erro_tamanho, 'danger')
            return redirect(url_for('professor.editar_aluno', aluno_id=aluno.id))

        if email != aluno.email:
            existing_user = User.buscar_por_email(email, exceto_id=aluno.id)
            if existing_user:
                flash('Este e-mail já está em uso por outro usuário.', 'danger')
                return redirect(url_for('professor.editar_aluno', aluno_id=aluno.id))
        
        aluno.nome_completo = nome_completo
        aluno.email = email
        aluno.telefone = telefone
        
        if nova_senha:
            # Mesma política do cadastro (8+, letra, número, fora da lista de
            # senhas comuns). Antes bastavam 6 caracteres, e uma senha curta
            # era ignorada em silêncio. Os demais dados continuam sendo salvos.
            erros_da_senha = erros_senha(nova_senha, username=aluno.username, email=email)
            if erros_da_senha:
                flash('Os dados foram salvos, mas a senha NÃO foi alterada: ' + '; '.join(erros_da_senha) + '.', 'warning')
            else:
                aluno.set_password(nova_senha, por_terceiro=True)
                flash('Senha alterada com sucesso!', 'success')
        
        db.session.commit()
        
        logger.info(f"Professor {current_user.id} editou aluno {aluno.id}")
        flash(f'Dados de {aluno.nome_completo or aluno.username} atualizados!', 'success')
        return redirect(url_for('professor.visualizar_aluno', aluno_id=aluno.id))
    
    return render_template('professor/editar_aluno.html', aluno=aluno)


# =============================================
# SOLICITAÇÕES
# =============================================

@professor_bp.route('/solicitacoes')
@login_required
@professor_acesso_tela_required('professor_solicitacoes')
def solicitacoes():
    """Lista todas as solicitações de vínculo pendentes"""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    solicitacoes = SolicitacaoVinculo.query.filter_by(
        professor_id=current_user.id,
        status='pendente'
    ).order_by(SolicitacaoVinculo.data_solicitacao.desc()).all()
    
    return render_template('professor/solicitacoes.html', solicitacoes=solicitacoes)


@professor_bp.route('/solicitacao/<int:solicitacao_id>/aprovar', methods=['POST'])
@login_required
@professor_acesso_tela_required('professor_solicitacoes')
def aprovar_solicitacao(solicitacao_id):
    """Aprova uma solicitação de vínculo.

    Só POST (com CSRF): por GET, um aluno podia mandar ao professor um link
    que aprovava a própria solicitação num clique -- e cada aluno a mais
    pode mudar o plano do professor (Pró/Premium)."""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    solicitacao = db.get_or_404(SolicitacaoVinculo, solicitacao_id)
    
    if solicitacao.professor_id != current_user.id and not current_user.is_admin:
        flash('Você não tem permissão para aprovar esta solicitação.', 'danger')
        return redirect(url_for('professor.solicitacoes'))
    
    # Professor primeiro, aluno depois (sempre nesta ordem): duas aprovações
    # juntas não passam do limite do plano nem repetem o mesmo pedido.
    BaseService.travar_usuario(solicitacao.professor_id)
    db.session.refresh(solicitacao)
    if solicitacao.status != 'pendente':
        flash('Esta solicitação já foi processada.', 'warning')
        return redirect(url_for('professor.solicitacoes'))

    if not current_user.is_admin:
        pode, mensagem = BillingService.pode_cadastrar_aluno(current_user)
        if not pode:
            flash(mensagem, 'warning')
            return redirect(url_for('professor.solicitacoes'))

    # O aluno pode ter pedido a mais de um professor. Quem aprova depois não
    # leva o aluno de quem já o atende: para trocar, ele sai do atual e pede
    # de novo. A trava evita duas aprovações no mesmo instante.
    aluno_id = solicitacao.aluno_id
    BaseService.travar_usuario(aluno_id)
    atual = AlunoProfessor.query.filter_by(aluno_id=aluno_id, ativo=True).first()
    if (atual and atual.professor_id != solicitacao.professor_id) or not solicitacao.aluno.ativo:
        solicitacao.status = 'cancelado'
        solicitacao.data_resposta = datetime.now(timezone.utc)
        db.session.commit()
        flash('Este aluno já está com outro professor. O pedido foi cancelado.' if atual
              else 'A conta deste aluno está desativada. O pedido foi cancelado.', 'warning')
        return redirect(url_for('professor.solicitacoes'))

    solicitacao.status = 'aprovado'
    solicitacao.data_resposta = datetime.now(timezone.utc)

    # O professor do pedido, e não quem clicou (pode ser o admin).
    BaseService.vincular_aluno_professor(aluno_id, solicitacao.professor_id)
    SolicitacaoVinculo.query.filter(
        SolicitacaoVinculo.aluno_id == aluno_id,
        SolicitacaoVinculo.id != solicitacao.id,
        SolicitacaoVinculo.status == 'pendente',
    ).update({'status': 'cancelado', 'data_resposta': datetime.now(timezone.utc)}, synchronize_session=False)

    db.session.commit()
    
    professor = solicitacao.professor
    nome_professor = professor.nome_completo or professor.username
    NotificacaoService.notificar_aluno(
        aluno_id, professor, tipo='vinculo_aprovado', titulo='Seu pedido foi aceito',
        mensagem=f'{nome_professor} agora acompanha seus treinos.', url=url_for('aluno.meu_professor'))

    logger.info(f"Solicitação {solicitacao_id} aprovada pelo professor {current_user.id}")
    flash(f'Solicitação de {solicitacao.aluno.nome_completo or solicitacao.aluno.username} aprovada!', 'success')
    return redirect(url_for('professor.solicitacoes'))


@professor_bp.route('/solicitacao/<int:solicitacao_id>/recusar', methods=['POST'])
@login_required
@professor_acesso_tela_required('professor_solicitacoes')
def recusar_solicitacao(solicitacao_id):
    """Recusa uma solicitação de vínculo"""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    solicitacao = db.get_or_404(SolicitacaoVinculo, solicitacao_id)
    
    if solicitacao.professor_id != current_user.id and not current_user.is_admin:
        flash('Você não tem permissão para recusar esta solicitação.', 'danger')
        return redirect(url_for('professor.solicitacoes'))
    
    # Mesma trava de aprovar: toques repetidos não repetem o aviso ao aluno, e
    # aceitar e recusar ao mesmo tempo não deixam o vínculo com pedido recusado.
    BaseService.travar_usuario(solicitacao.professor_id)
    db.session.refresh(solicitacao)
    if solicitacao.status != 'pendente':
        flash('Esta solicitação já foi processada.', 'warning')
        return redirect(url_for('professor.solicitacoes'))
    
    solicitacao.status = 'recusado'
    solicitacao.data_resposta = datetime.now(timezone.utc)
    db.session.commit()
    
    professor = solicitacao.professor
    nome_professor = professor.nome_completo or professor.username
    NotificacaoService.notificar_aluno(
        solicitacao.aluno_id, professor, tipo='vinculo_recusado', titulo='Seu pedido não foi aceito',
        mensagem=f'{nome_professor} não pôde aceitar seu pedido agora. Você pode procurar outro professor.',
        url=url_for('aluno.buscar_professores'))

    logger.info(f"Solicitação {solicitacao_id} recusada pelo professor {current_user.id}")
    flash('Solicitação recusada.', 'info')
    return redirect(url_for('professor.solicitacoes'))



# =============================================
# GERENCIAMENTO DE EXERCÍCIOS DO ALUNO
# =============================================

@professor_bp.route('/aluno/<int:aluno_id>/exercicios')
@login_required
@professor_acesso_alunos_required
def exercicios_aluno(aluno_id):
    """Lista todos os exercícios do aluno"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para acessar este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    # Só exercícios personalizados do aluno aqui -- get_exercicios_completos
    # sempre traz TODO o catálogo global junto (1300+ itens), o que não faz
    # sentido nessa tela de gestão: Editar/Excluir só funcionam pra
    # exercícios personalizados mesmo (ver editar_exercicio_aluno acima,
    # que recusa exercícios de catálogo com "não pode ser editado").
    exercicios = ExercicioService.get_exercicios_completos(user_id=aluno.id, so_personalizados=True)
    treinos = TreinoService.get_all(user_id=aluno.id)
    
    subq = db.session.query(
        RegistroTreino.exercicio_id,
        func.max(RegistroTreino.data_registro).label('max_data')
    ).filter_by(user_id=aluno.id).group_by(RegistroTreino.exercicio_id).subquery()
    
    cargas_query = db.session.query(
        RegistroTreino.exercicio_id,
        HistoricoTreino.carga
    ).join(subq, (RegistroTreino.exercicio_id == subq.c.exercicio_id) & 
                  (RegistroTreino.data_registro == subq.c.max_data))\
     .join(HistoricoTreino, HistoricoTreino.registro_id == RegistroTreino.id)\
     .filter(HistoricoTreino.ordem == 1).all()
    
    ultimas_cargas = {ex_id: float(carga) for ex_id, carga in cargas_query}
    
    return render_template('professor/exercicios_aluno.html',
                         aluno=aluno,
                         exercicios=exercicios,
                         treinos=treinos,
                         ultimas_cargas=ultimas_cargas)


@professor_bp.route('/aluno/<int:aluno_id>/exercicio/novo', methods=['GET', 'POST'])
@login_required
@professor_acesso_alunos_required
def novo_exercicio_aluno(aluno_id):
    """Cria um novo exercício para o aluno"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para acessar este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    if request.method == 'POST':
        nome = (request.form.get('nome') or '').strip()
        musculo = request.form.get('musculo')
        descricao = request.form.get('descricao', '')

        erro = erro_nome_exercicio(nome)
        if erro:
            flash(erro, 'danger')
            return redirect(url_for('professor.novo_exercicio_aluno', aluno_id=aluno.id))
        
        exercicio = ExercicioService.criar_exercicio_customizado(
            user_id=aluno.id,
            nome=nome,
            musculo_nome=musculo or 'Outros',
            descricao=descricao
        )
        
        if exercicio:
            logger.info(f"Professor {current_user.id} criou exercício {exercicio.id} para aluno {aluno.id}")
            flash(f'Exercício {nome} criado para {aluno.nome_completo or aluno.username}!', 'success')
            return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))
        else:
            flash('Erro ao criar exercício!', 'danger')
    
    treinos = TreinoService.get_all(user_id=aluno.id)
    musculos = MusculoService.get_all_nomes()
    
    return render_template('professor/novo_exercicio_aluno.html',
                         aluno=aluno,
                         treinos=treinos,
                         musculos=musculos)


@professor_bp.route('/aluno/<int:aluno_id>/exercicio/<int:exercicio_id>', methods=['GET', 'POST'])
@login_required
@professor_acesso_alunos_required
def editar_exercicio_aluno(aluno_id, exercicio_id):
    """Edita um exercício do aluno"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para acessar este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    exercicio = ExercicioService.get_by_id(exercicio_id, user_id=aluno.id, load_relations=True)
    
    if not exercicio:
        flash('Exercício não encontrado!', 'danger')
        return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))

    if not (hasattr(exercicio, 'is_custom') and exercicio.is_custom):
        flash('Este exercício faz parte do catálogo geral e não pode ser editado. Crie um exercício personalizado para o aluno se quiser algo diferente.', 'warning')
        return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))
    
    if request.method == 'POST':
        nome = (request.form.get('nome') or '').strip()
        musculo = request.form.get('musculo')
        descricao = request.form.get('descricao', '')

        erro = erro_nome_exercicio(nome)
        if erro:
            flash(erro, 'danger')
            return redirect(url_for('professor.editar_exercicio_aluno', aluno_id=aluno.id, exercicio_id=exercicio_id))

        musculo_obj = MusculoService.get_or_create(musculo)
        exercicio_atualizado = ExercicioService.update_exercicio_customizado(
            exercicio_custom_id=exercicio_id,
            user_id=aluno.id,
            nome=nome,
            descricao=descricao,
            musculo_id=musculo_obj.id if musculo_obj else None
        )
        
        if exercicio_atualizado:
            logger.info(f"Professor {current_user.id} editou exercício {exercicio_id} do aluno {aluno.id}")
            flash('Exercício atualizado!', 'success')
            return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))
        else:
            flash('Erro ao atualizar exercício!', 'danger')
    
    treinos = TreinoService.get_all(user_id=aluno.id)
    musculos = MusculoService.get_all_nomes()
    
    return render_template('professor/editar_exercicio_aluno.html',
                         aluno=aluno,
                         exercicio=exercicio,
                         treinos=treinos,
                         musculos=musculos)


@professor_bp.route('/aluno/<int:aluno_id>/exercicio/<int:exercicio_id>/excluir', methods=['POST'])
@login_required
@professor_acesso_alunos_required
def excluir_exercicio_aluno(aluno_id, exercicio_id):
    """Exclui um exercício do aluno"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para acessar este aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))
    
    exercicio = ExercicioService.get_by_id(exercicio_id, user_id=aluno.id)
    
    if not exercicio:
        flash('Exercício não encontrado!', 'danger')
        return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))

    if not (hasattr(exercicio, 'is_custom') and exercicio.is_custom):
        flash('Este exercício faz parte do catálogo geral e não pode ser excluído.', 'warning')
        return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))
    
    confirmado = request.args.get('confirmar', 'false').lower() == 'true'
    if not confirmado:
        flash(f'⚠️ Clique novamente para confirmar a exclusão de "{exercicio.nome}".', 'warning')
        return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))
    
    sucesso = ExercicioService.delete_exercicio_customizado(exercicio_id, user_id=aluno.id)
    
    if sucesso:
        logger.info(f"Professor {current_user.id} excluiu exercício {exercicio_id} do aluno {aluno.id}")
        flash(f'Exercício "{exercicio.nome}" excluído!', 'success')
    else:
        flash('Erro ao excluir exercício!', 'danger')
    
    return redirect(url_for('professor.exercicios_aluno', aluno_id=aluno.id))


# =============================================
# ESTATÍSTICAS DO ALUNO
# =============================================

@professor_bp.route('/aluno/<int:aluno_id>/estatisticas')
@login_required
@professor_acesso_alunos_required
def estatisticas_aluno(aluno_id):
    """Estatísticas detalhadas de um aluno"""
    aluno = db.get_or_404(User, aluno_id)
    
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para ver as estatísticas deste aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))

    # --- Período (Pr4): o mesmo filtro da tela Progresso -- ?dias=N,
    # ?tudo=1 ou ?inicio=&fim= (padrão: últimos 30 dias). data_registro é
    # DateTime "naive" gravado à meia-noite do dia escolhido (ver
    # RegistroService.buscar_por_data), então os limites aqui também são
    # naive -- comparar com um datetime ciente de timezone quebraria a
    # query no Postgres (produção).
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()

    def _parse_data(valor):
        try:
            return limitar_data(datetime.strptime(valor, '%Y-%m-%d').date()) if valor else None
        except ValueError:
            return None

    data_inicio_sel = _parse_data(request.args.get('inicio'))
    data_fim_sel = _parse_data(request.args.get('fim'))
    if request.args.get('tudo'):
        data_inicio_sel, data_fim_sel = date(2000, 1, 1), hoje
    elif not (data_inicio_sel and data_fim_sel):
        dias = request.args.get('dias', type=int) or 30
        dias = max(1, min(dias, 3650))
        data_inicio_sel, data_fim_sel = hoje - timedelta(days=dias - 1), hoje
    if data_inicio_sel > data_fim_sel:
        data_inicio_sel, data_fim_sel = data_fim_sel, data_inicio_sel

    data_inicio = datetime(data_inicio_sel.year, data_inicio_sel.month, data_inicio_sel.day)
    # fim é inclusivo (o dia inteiro selecionado no filtro) -- mesma
    # convenção de routes/api_routes.py:api_musculo_stats.
    data_fim = datetime(data_fim_sel.year, data_fim_sel.month, data_fim_sel.day) \
        + timedelta(days=1) - timedelta(seconds=1)

    musculo_stats = EstatisticaService.calcular_por_musculo(
        user_id=aluno.id, data_inicio=data_inicio, data_fim=data_fim)

    # --- Filtro de versão (só da seção "Desempenho por Treino") ---
    # Padrão: a versão ativa do aluno (sem data_fim). Se ele não tiver
    # nenhuma ativa, cai na mais recente. ?versao=todas mostra todas; um
    # id que não seja de uma versão do aluno é ignorado (volta ao padrão).
    versoes = VersaoService.get_all(user_id=aluno.id)
    versoes_por_id = {v.id: v for v in versoes}
    versao_ativa = VersaoService.get_ativa(user_id=aluno.id)
    versao_arg = request.args.get('versao', '')
    versao_todas = versao_arg == 'todas'
    versao_sel = None
    if not versao_todas:
        if versao_arg.isdecimal() and int(versao_arg) in versoes_por_id:
            versao_sel = versoes_por_id[int(versao_arg)]
        else:
            versao_sel = versao_ativa or (versoes[0] if versoes else None)

    treinos = TreinoService.get_all(user_id=aluno.id)
    if versao_sel is not None:
        treinos = [t for t in treinos if t.versao_id == versao_sel.id]
    registros = RegistroTreino.query.filter(
        RegistroTreino.user_id == aluno.id,
        RegistroTreino.data_registro >= data_inicio,
        RegistroTreino.data_registro <= data_fim,
    ).options(selectinload(RegistroTreino.series)).all()  # sem isto, uma consulta por registro

    treino_stats = {}
    for t in treinos:
        registros_treino = [r for r in registros if r.treino_versao_id == t.id]
        volume_total = 0
        total_series = 0
        exercicios_ids = set()
        for r in registros_treino:
            # Mesmo cuidado de services/estatistica_service.py: usar o
            # par (usuario_id, base_id) em vez de r.exercicio_id, que
            # colide quando um exercício personalizado e um do catálogo
            # do sistema têm o mesmo número de ID em tabelas diferentes.
            exercicios_ids.add((r.exercicio_usuario_id, r.exercicio_base_id))
            for s in r.series:
                volume_total += volume_da_serie(s)
                total_series += 1

        treino_stats[t.id] = {
            "codigo": t.codigo,
            "versao_numero": versoes_por_id[t.versao_id].numero_versao if t.versao_id in versoes_por_id else None,
            "nome": t.nome,
            "descricao": t.descricao,
            "qtd_exercicios": len(exercicios_ids),
            "qtd_registros": len(registros_treino),
            "volume_total": volume_total,
            "total_series": total_series
        }

    musculo_destaque = None
    if musculo_stats:
        musculos_com_volume = {k: v for k, v in musculo_stats.items() if v['volume_total'] > 0}
        if musculos_com_volume:
            musculo_destaque = max(musculos_com_volume, key=lambda k: musculos_com_volume[k]['volume_total'])

    volume_maximo_musculo = max((v['volume_total'] for v in musculo_stats.values()), default=0)
    
    contexto = dict(aluno=aluno,
                    musculo_stats=musculo_stats,
                    treino_stats=treino_stats,
                    musculo_destaque=musculo_destaque,
                    volume_maximo_musculo=volume_maximo_musculo,
                    data_inicio_sel=data_inicio_sel,
                    data_fim_sel=data_fim_sel,
                    versoes=versoes,
                    versao_sel_id=versao_sel.id if versao_sel else None,
                    versao_todas=versao_todas,
                    versao_ativa_id=versao_ativa.id if versao_ativa else None,
                    # botões de treino do gráfico "Evolução do Volume" (versão ativa)
                    treinos_evolucao=TreinoService.get_da_versao_ativa(user_id=aluno.id))

    # Troca de ficha ou de período no card "Desempenho por Treino": o
    # front pede só o trecho do card (?parcial=1).
    if request.args.get('parcial') == '1':
        return render_template('professor/_desempenho_treino.html', **contexto)

    # Pr4: o professor vê a mesma tela Progresso do aluno, só leitura (as
    # APIs recebem ?aluno_id=, ver api_routes.estatisticas_do_alvo), com o
    # "Desempenho por Treino" no fim.
    from services.cardio import resumo_cardio_semana
    musculo_stats_total = EstatisticaService.calcular_por_musculo(user_id=aluno.id)
    return render_template(
        'aluno/estatisticas.html',
        aluno_alvo=aluno,
        musculo_stats=musculo_stats_total,
        treinos_versao_ativa=TreinoService.get_da_versao_ativa(user_id=aluno.id),
        volume_maximo_musculo=max((v['volume_total'] for v in musculo_stats_total.values()), default=0),
        cardio_semana=resumo_cardio_semana(aluno.id),
        tem_registros=db.session.query(RegistroTreino.id).filter(RegistroTreino.user_id == aluno.id).first() is not None,
        desempenho=contexto,
    )


@professor_bp.route('/aluno/<int:aluno_id>/progresso')
@login_required
@professor_acesso_alunos_required
def progresso_aluno(aluno_id):
    """Dados do gráfico "Evolução do Volume" de um aluno.

    Mesmos parâmetros e mesmo formato de /api/progresso (modo=semana|treino,
    treino=<id>|todos e o período: dias=N, inicio=&fim= ou tudo=1), mas
    para o aluno informado -- /api/progresso só serve o usuário logado.
    O treino filtrado precisa ser do próprio aluno."""
    aluno = db.get_or_404(User, aluno_id)

    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        return jsonify({'erro': 'Sem permissão para ver este aluno.'}), 403

    modo = request.args.get('modo')
    if modo not in ('semana', 'treino'):
        modo = 'semana'

    periodo, erro = _periodo_da_requisicao()
    if erro:
        return erro
    return _api_progresso_agregado(request.args.get('treino'), modo, periodo,
                                   user_id=aluno.id)


def _e_o_professor_de(aluno):
    professor = aluno.get_professor()
    return professor is not None and professor.id == current_user.id


def _aluno_da_avaliacao(aluno_id):
    """Como _aluno_ou_negar, mas sem a exceção do admin: o aluno autoriza
    "só eu e o professor vinculado a mim"."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado or _e_o_professor_de(aluno):
        return aluno, negado
    flash('Só o professor do aluno vê a avaliação física dele.', 'warning')
    return None, redirect(url_for('professor.visualizar_aluno', aluno_id=aluno_id))


@professor_bp.route('/aluno/<int:aluno_id>/avaliacao-fisica')
@login_required
@professor_acesso_alunos_required
def avaliacao_fisica_aluno(aluno_id):
    """Avaliação Física de um aluno, só leitura: a mesma tela dele, sem
    lançar, editar, compartilhar nem mudar a aparência. Só com a permissão
    do aluno (AvaliacaoFisicaService.situacao_para_professor)."""
    from services.avaliacao_fisica_service import AvaliacaoFisicaService
    aluno, negado = _aluno_da_avaliacao(aluno_id)
    if negado:
        return negado
    situacao = AvaliacaoFisicaService.situacao_para_professor(aluno)
    if situacao != 'liberada':
        return render_template('professor/avaliacao_fisica_fechada.html', aluno=aluno, situacao=situacao)
    resposta = make_response(render_template('aluno/avaliacao_fisica.html', aluno_alvo=aluno, dados={
        'usuario': {
            'id': aluno.id,
            'nome': aluno.nome_completo or aluno.username,
            'sexo': aluno.genero.lower(),
            'nasc': aluno.data_nascimento.isoformat(),
            'aparencia': aluno.avatar_aparencia,
        },
        'avaliacoes': AvaliacaoFisicaService.listar(aluno.id),
        'leitura': True,
    }))
    resposta.headers['Cache-Control'] = 'no-store'
    return resposta


@professor_bp.route('/aluno/<int:aluno_id>/avaliacao-fisica/pedir', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit("20 per hour", key_func=lambda: _chave_por_professor())
def pedir_avaliacao_fisica(aluno_id):
    """Avisa o aluno que o professor gostaria de ver a avaliação física.
    Um aviso por semana por aluno."""
    from services.avaliacao_fisica_service import AvaliacaoFisicaService
    aluno, negado = _aluno_da_avaliacao(aluno_id)
    if negado:
        return negado
    situacao = AvaliacaoFisicaService.situacao_para_professor(aluno)
    if situacao in ('sem_uso', 'fechada'):
        recente = Notificacao.query.filter(
            Notificacao.destinatario_id == aluno.id, Notificacao.remetente_id == current_user.id,
            Notificacao.tipo == 'avaliacao_pedida',
            Notificacao.created_at >= datetime.now(timezone.utc) - timedelta(days=7)).first()
        if recente:
            flash('Você já pediu nesta semana. O aluno vê o aviso nas notificações.', 'info')
        else:
            nome = current_user.nome_completo or current_user.username
            NotificacaoService.notificar_aluno(
                aluno.id, current_user, tipo='avaliacao_pedida', titulo='Avaliação física',
                mensagem=(f'{nome} quer acompanhar a sua avaliação física. Toque para permitir.'
                          if situacao == 'fechada' else
                          f'{nome} quer acompanhar a sua avaliação física. Toque para fazer a primeira.'),
                url=url_for('aluno.avaliacao_fisica') + ('?permitir=1' if situacao == 'fechada' else ''))
            flash('Pedido enviado. O aluno recebe um aviso no app.', 'success')
    return redirect(url_for('professor.avaliacao_fisica_aluno', aluno_id=aluno.id))


@professor_bp.route('/aluno/<int:aluno_id>/calendario')
@login_required
@professor_acesso_alunos_required
def calendario_aluno(aluno_id):
    """Calendário de treinos de um aluno específico.

    Reaproveita o template calendar/calendario.html (já preparado para
    receber `aluno` e `eventos_api_url`) em vez de duplicar o HTML —
    só troca a URL da API de eventos para incluir aluno_id, e a própria
    /calendar/api/eventos já valida (via BaseService.get_target_user_id)
    se este professor tem vínculo ativo com o aluno.
    """
    aluno = db.get_or_404(User, aluno_id)

    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para ver o calendário deste aluno.', 'danger')
        return redirect(url_for('professor.listar_alunos'))

    data_atual = datetime.now(timezone.utc)

    return render_template(
        'calendar/calendario.html',
        aluno=aluno,
        data_atual=data_atual,
        eventos_api_url=url_for('calendar.api_eventos', aluno_id=aluno.id),
        # Gráfico "Acompanhe a evolução" do calendário: filtros (A, B, C...)
        # da versão ativa DO ALUNO e a API de progresso dele.
        treinos_grafico=TreinoService.get_da_versao_ativa(user_id=aluno.id),
        progresso_api_url=url_for('professor.progresso_aluno', aluno_id=aluno.id),
    )


# =============================================
# API PARA PROFESSORES
# =============================================

@professor_bp.route('/api/buscar-alunos')
@login_required
def api_buscar_alunos():
    """API para buscar alunos (usado em selects)"""
    termo = request.args.get('termo', '').lower()
    
    if not current_user.is_professor() and not current_user.is_admin:
        return jsonify([])
    if not current_user.is_admin and not BillingService.professor_acesso_alunos_liberado(current_user):
        return jsonify({'erro': 'Acesso aos alunos bloqueado: regularize a assinatura.'}), 403
    
    if current_user.is_admin:
        query = User.query.filter_by(tipo_usuario='aluno', ativo=True)
    else:
        alunos_ids = [assoc.aluno_id for assoc in AlunoProfessor.query.filter_by(professor_id=current_user.id, ativo=True).all()]
        query = User.query.filter(User.id.in_(alunos_ids))
    
    if termo:
        query = query.filter(
            (User.nome_completo.ilike(f'%{termo}%')) |
            (User.username.ilike(f'%{termo}%')) |
            (User.email.ilike(f'%{termo}%'))
        )
    
    alunos = query.limit(20).all()
    
    return jsonify([{
        'id': a.id,
        'nome': a.nome_completo or a.username,
        'username': a.username,
        'email': a.email
    } for a in alunos])


# =============================================
# VERSÕES DO ALUNO (tela compartilhada com routes/aluno/versao.py --
# mesmo VersaoService, mesmos templates aluno/versoes.html e
# aluno/ver_versao.html, só que operando em nome do aluno em vez do
# próprio current_user. Ver templates/aluno/versoes.html e
# templates/aluno/ver_versao.html: eles recebem as URLs prontas por
# parâmetro (voltar_url, ver_versao_url, finalizar_url etc.) em vez de
# montar url_for('aluno....') fixo, exatamente para permitir esse reuso.)
# =============================================

def _aluno_ou_negar(aluno_id):
    """Busca o aluno e garante posse (professor dono ou admin). Retorna
    (aluno, None) se ok, ou (None, redirect) se acesso negado."""
    aluno = db.get_or_404(User, aluno_id)
    if not (current_user.is_admin or (current_user.is_professor() and aluno.get_professor() and aluno.get_professor().id == current_user.id)):
        flash('Você não tem permissão para acessar este aluno.', 'danger')
        return None, redirect(url_for('professor.listar_alunos'))
    return aluno, None


def _chave_por_professor():
    return f"professor-versoes-{current_user.id}"


# Só conta o envio, e não abrir a tela. Eram 10 por hora somando os dois: o
# professor montava a ficha de 5 alunos e era barrado no sexto.
LIMITE_FICHAS_DOS_ALUNOS = "100 per hour"


@professor_bp.route('/aluno/<int:aluno_id>/versoes')
@login_required
@professor_acesso_alunos_required
def versoes_aluno(aluno_id):
    """Lista todas as versões do aluno (ativa + finalizadas), mais recente primeiro."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    todas_versoes = VersaoService.get_all(user_id=aluno.id)
    nome_aluno = aluno.nome_completo or aluno.username
    return render_template(
        'aluno/versoes.html',
        versoes=todas_versoes,
        titulo=f'Fichas de {nome_aluno}',
        voltar_url=url_for('professor.visualizar_aluno', aluno_id=aluno.id),
        voltar_label='Voltar ao aluno',
        vazio_texto=f'{nome_aluno} ainda não tem nenhuma ficha de treino.',
        ver_versao_url=lambda vid: url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=vid),
        pagina_inicial_url=url_for('professor.visualizar_aluno', aluno_id=aluno.id),
        pagina_inicial_label='Voltar ao aluno',
        criar_versao_url=url_for('professor.nova_versao_aluno', aluno_id=aluno.id),
    )


@professor_bp.route('/aluno/<int:aluno_id>/versao/nova', methods=['GET', 'POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit(LIMITE_FICHAS_DOS_ALUNOS, methods=['POST'], key_func=_chave_por_professor)
def nova_versao_aluno(aluno_id):
    """Cria a primeira versão (ou a próxima, após finalizar a anterior)
    de um aluno -- faltava essa rota: as demais (editar/adicionar
    treino/clonar/...) exigem uma versao_id já existente, então um
    aluno sem nenhuma versão ficava sem forma de o professor cadastrar
    uma. Mesma regra de negócio de aluno.cadastrar_treinos_criar_versao
    (VersaoService.create_livre): descrição obrigatória, data de início
    é sempre a data do servidor, e só é permitido se o aluno não tiver
    nenhuma versão ativa no momento."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    versao_ativa = VersaoService.get_ativa(user_id=aluno.id)
    if versao_ativa:
        flash(f'{aluno.nome_completo or aluno.username} já tem uma ficha ativa (v{versao_ativa.numero_versao}). '
              'Finalize-a antes de criar outra.', 'info')
        return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_ativa.id))

    if request.method == 'POST':
        descricao = request.form.get('descricao', '')
        validade_meses = request.form.get('validade_meses') or None
        try:
            nova_versao = VersaoService.create_livre(descricao, user_id=aluno.id, validade_meses=validade_meses)
            flash('Ficha criada!', 'success')
            return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=nova_versao.id))
        except ValueError as e:
            flash(str(e), 'danger')
        except Exception:
            logger.exception(f"Erro inesperado ao criar versão para aluno {aluno_id}")
            flash('Não foi possível concluir a operação.', 'danger')

    return render_template(
        'professor/nova_versao_aluno.html', aluno=aluno,
        fichas_prontas=VersaoService.fichas_prontas_para_tela(),  # E2
        ficha_pronta_url=url_for('professor.ficha_pronta_aluno', aluno_id=aluno.id),
    )


@professor_bp.route('/aluno/<int:aluno_id>/versao/ficha-pronta', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit(LIMITE_FICHAS_DOS_ALUNOS, methods=['POST'], key_func=_chave_por_professor)
def ficha_pronta_aluno(aluno_id):
    """E2: o professor cria a ficha do aluno a partir de um modelo pronto
    (data/fichas_prontas.py) e depois ajusta na tela da ficha."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado
    try:
        versao = VersaoService.criar_de_modelo(request.form.get('modelo'), user_id=aluno.id)
        flash(f'Ficha "{versao.descricao}" criada para {aluno.nome_completo or aluno.username}. '
              'Ajuste exercícios e metas como preferir.', 'success')
        NotificacaoService.notificar_aluno(
            aluno.id, current_user,
            tipo='treino_adicionado',
            titulo='Seu professor criou sua ficha',
            mensagem=f'{current_user.nome_completo or current_user.username} criou a ficha '
                     f'"{versao.descricao}" para você. Já dá para registrar o primeiro treino.',
            url=url_for('aluno.ver_versao', versao_id=versao.id),
            chave_agrupamento=f'versao_add_treino:{versao.id}',
        )
        return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao.id))
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception(f"Erro inesperado ao criar ficha pronta para aluno {aluno_id}")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.nova_versao_aluno', aluno_id=aluno.id))


@professor_bp.route('/aluno/<int:aluno_id>/versao/clonar-minha', methods=['GET', 'POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit(LIMITE_FICHAS_DOS_ALUNOS, methods=['POST'], key_func=_chave_por_professor)
def clonar_minha_versao_aluno(aluno_id):
    """Permite ao professor escolher uma das SUAS PRÓPRIAS versões de
    treino (as que ele usa pra treinar por conta própria, ver
    User.pode_gerenciar_treino_proprio) e clonar a estrutura dela como
    a nova versão ativa de um aluno. Diferente de versao_clonar_aluno
    (que reclona uma versão antiga do PRÓPRIO aluno), aqui a origem é
    sempre uma versão do professor logado."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    versao_ativa = VersaoService.get_ativa(user_id=aluno.id)
    if versao_ativa:
        flash(f'{aluno.nome_completo or aluno.username} já tem uma ficha ativa (v{versao_ativa.numero_versao}). '
              'Finalize-a antes de clonar outra.', 'info')
        return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_ativa.id))

    if request.method == 'POST':
        versao_id = request.form.get('versao_id', type=int)
        # Campo vazio = mantém a validade da versão de origem (ver
        # VersaoService.clonar_versao_de_professor); só sobrescreve se o
        # professor de fato digitou um número pra essa cópia.
        validade_meses = request.form.get('validade_meses') or '__manter__'
        try:
            nova_versao = VersaoService.clonar_versao_de_professor(
                versao_id=versao_id, professor_id=current_user.id, aluno_id=aluno.id,
                validade_meses=validade_meses,
            )
            flash(f'Sua ficha foi clonada para {aluno.nome_completo or aluno.username} como v{nova_versao.numero_versao}!', 'success')
            return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=nova_versao.id))
        except ValueError as e:
            flash(str(e), 'danger')
        except Exception:
            logger.exception(f"Erro inesperado ao clonar versão própria do professor {current_user.id} para o aluno {aluno_id}")
            flash('Não foi possível concluir a operação.', 'danger')

    minhas_versoes = VersaoService.get_all(user_id=current_user.id)
    return render_template(
        'professor/clonar_minha_versao.html',
        aluno=aluno,
        minhas_versoes=minhas_versoes,
    )


@professor_bp.route('/aluno/<int:aluno_id>/catalogo-exercicios/cards')
@login_required
@professor_acesso_alunos_required
def catalogo_cards_aluno(aluno_id):
    """Cartões do catálogo do aluno para o modal "Editar treino" da versão
    dele -- mesmo papel de aluno.catalogo_cards (ver lá), com a checagem
    de posse do aluno. Chamada por fetch: acesso negado vira 403, sem
    redirect/flash."""
    aluno = db.session.get(User, aluno_id)
    if not aluno or not (current_user.is_admin or (
            current_user.is_professor() and aluno.get_professor()
            and aluno.get_professor().id == current_user.id)):
        return '', 403
    return responder_com_etag(
        ('etv', versao_dos_templates('aluno/_etv_cards.html', 'macros/exercicio_tooltip.html'), aluno.id, ExercicioService.assinatura_do_catalogo(aluno.id)),
        lambda: render_template(
            'aluno/_etv_cards.html',
            exercicios_catalogo=ExercicioService.get_exercicios_completos(user_id=aluno.id, com_registros=False),
            novo_exercicio_url=url_for('professor.novo_exercicio_aluno', aluno_id=aluno.id),
        ))


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>')
@login_required
@professor_acesso_alunos_required
def ver_versao_aluno(aluno_id, versao_id):
    """Detalhe de uma versão do aluno (ativa ou finalizada): treinos + exercícios."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    versao = VersaoService.get_by_id(versao_id, user_id=aluno.id, load_relations=True)
    if not versao:
        flash('Ficha não encontrada!', 'danger')
        return redirect(url_for('professor.versoes_aluno', aluno_id=aluno.id))

    treinos_versao = sorted(versao.treinos, key=lambda tv: tv.ordem or 0)
    # T2: mesmo montador da tela do aluno; o catálogo do editor vem à parte
    # (catalogo_url), então não é carregado aqui.
    treino_exercicios_map, treino_observacoes_map, treino_metas_map = mapas_da_ficha(treinos_versao)

    nome_aluno = aluno.nome_completo or aluno.username
    return render_template(
        'aluno/ver_versao.html',
        versao=versao,
        treinos_versao=treinos_versao,
        musculos_catalogo=MusculoService.get_all_nomes(),
        treino_exercicios_map=treino_exercicios_map,
        treino_observacoes_map=treino_observacoes_map,
        treino_metas_map=treino_metas_map,
        max_treinos=VersaoService.MAX_TREINOS_POR_VERSAO,
        titulo_sufixo=f' — {nome_aluno}',
        voltar_url=url_for('professor.versoes_aluno', aluno_id=aluno.id),
        voltar_label=f'Fichas de {nome_aluno}',
        finalizar_url=url_for('professor.versao_finalizar_aluno', aluno_id=aluno.id, versao_id=versao.id),
        clonar_url=url_for('professor.versao_clonar_aluno', aluno_id=aluno.id, versao_id=versao.id),
        excluir_url=url_for('professor.versao_excluir_aluno', aluno_id=aluno.id, versao_id=versao.id),
        editar_descricao_url=url_for('professor.versao_editar_descricao_aluno', aluno_id=aluno.id, versao_id=versao.id),
        adicionar_treino_url=url_for('professor.versao_adicionar_treino_aluno', aluno_id=aluno.id, versao_id=versao.id),
        salvar_treino_url=lambda tv_id: url_for('professor.versao_salvar_treino_aluno', aluno_id=aluno.id, versao_id=versao.id, treino_versao_id=tv_id),
        remover_treino_url=lambda tv_id: url_for('professor.versao_remover_treino_aluno', aluno_id=aluno.id, versao_id=versao.id, treino_versao_id=tv_id),
        novo_exercicio_url=url_for('professor.novo_exercicio_aluno', aluno_id=aluno.id),
        catalogo_url=url_for('professor.catalogo_cards_aluno', aluno_id=aluno.id),
        reordenar_url=url_for('professor.reordenar_exercicios_aluno', aluno_id=aluno.id),
    )


@professor_bp.route('/aluno/<int:aluno_id>/reordenar-exercicios', methods=['POST'])
@login_required
@professor_acesso_alunos_required
def reordenar_exercicios_aluno(aluno_id):
    """Reordena exercícios de um treino do aluno -- espelha
    /api/reordenar-exercicios (routes/api_routes.py), mas resolvendo a
    posse pelo ALUNO (aluno.id), não pelo professor logado. É o mesmo
    bug de fundo que os outros *_aluno abaixo evitam: a versão
    pertence ao aluno, então usar current_user.id (o professor) na
    busca nunca encontra a versão e sempre falha com "Erro ao
    reordenar" -- ver _aluno_ou_negar para a checagem de posse."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return jsonify({"success": False, "error": "Acesso negado"}), 403

    data = corpo_json_objeto()
    versao_id = data.get('versao_id')
    treino_codigo = data.get('treino_codigo')
    nova_ordem = data.get('nova_ordem')

    if not versao_id or not treino_codigo or not nova_ordem:
        return jsonify({"success": False, "error": "Dados incompletos"}), 400

    sucesso = ExercicioService.reordenar_exercicios(
        versao_id=versao_id,
        treino_codigo=treino_codigo,
        nova_ordem_ids=nova_ordem,
        user_id=aluno.id,
    )

    if sucesso:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": "Erro ao reordenar"}), 400


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>/editar', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit("30 per hour", key_func=_chave_por_professor)
def versao_editar_descricao_aluno(aluno_id, versao_id):
    """Edita a descrição de uma versão do aluno -- só permitido se ainda estiver ativa."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    descricao = request.form.get('descricao', '')
    try:
        VersaoService.editar_descricao_livre(
            versao_id, descricao, user_id=aluno.id, permitir_finalizada=False
        )
        flash('Ficha atualizada!', 'success')
        NotificacaoService.notificar_aluno(
            aluno.id, current_user,
            tipo='versao_editada',
            titulo='Seu professor atualizou uma ficha',
            mensagem=f'{current_user.nome_completo or current_user.username} atualizou a descrição de uma ficha de treino.',
            url=url_for('aluno.ver_versao', versao_id=versao_id),
            chave_agrupamento=f'versao_editar:{versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao editar versão do aluno (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_id))


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>/treino', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit("60 per hour", key_func=_chave_por_professor)
def versao_adicionar_treino_aluno(aluno_id, versao_id):
    """Adiciona um treino a uma versão do aluno -- só permitido se ainda estiver ativa."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    nome_treino = request.form.get('nome_treino', '')
    descricao_treino = request.form.get('descricao_treino', '')
    exercicios_raw = request.form.getlist('exercicios[]')
    observacoes = {
        chave: request.form.get(f'observacao_{chave}', '').strip()[:60]
        for chave in exercicios_raw if chave and chave.strip()
    }
    try:
        metas = parse_meta_form(request.form, [c for c in exercicios_raw if c and c.strip()])  # T4
        VersaoService.adicionar_treino_livre(
            versao_id, nome_treino, descricao_treino,
            user_id=aluno.id, permitir_finalizada=False,
            exercicios_raw=exercicios_raw, observacoes=observacoes, metas=metas
        )
        if exercicios_raw:
            flash('Treino adicionado com sucesso!', 'success')
        else:
            flash('Treino adicionado! Agora selecione os exercícios.', 'success')
        NotificacaoService.notificar_aluno(
            aluno.id, current_user,
            tipo='treino_adicionado',
            titulo='Seu professor adicionou um treino',
            mensagem=f'{current_user.nome_completo or current_user.username} adicionou o treino "{nome_treino.strip()}".',
            url=url_for('aluno.ver_versao', versao_id=versao_id),
            chave_agrupamento=f'versao_add_treino:{versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao adicionar treino do aluno (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_id))


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>/treino/<int:treino_versao_id>', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit("120 per hour", key_func=_chave_por_professor)
def versao_salvar_treino_aluno(aluno_id, versao_id, treino_versao_id):
    """Salva nome/descrição/exercícios de um treino do aluno -- só permitido se a versão ainda estiver ativa."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    nome_treino = request.form.get('nome_treino', '')
    descricao_treino = request.form.get('descricao_treino', '')
    exercicios_raw = request.form.getlist('exercicios[]')
    observacoes = {
        chave: request.form.get(f'observacao_{chave}', '').strip()[:60]
        for chave in exercicios_raw if chave and chave.strip()
    }

    # Nomes ANTES de salvar -- usados só pra montar um diff legível na
    # notificação pro aluno (ver NotificacaoService.montar_diff_exercicios).
    nomes_antes = []
    try:
        treino_atual = db.session.get(TreinoVersao, treino_versao_id)
        if treino_atual:
            nomes_antes = [
                (ve.exercicio.nome if ve.exercicio else '?') for ve in treino_atual.exercicios
            ]
    except Exception:
        logger.exception("Falha ao capturar exercícios antes de salvar (diff de notificação)")

    try:
        metas = parse_meta_form(request.form, [c for c in exercicios_raw if c and c.strip()])  # T4
        VersaoService.salvar_treino_livre(
            versao_id, treino_versao_id, nome_treino, descricao_treino,
            exercicios_raw, user_id=aluno.id, observacoes=observacoes, metas=metas,
            permitir_finalizada=False
        )
        flash('Treino salvo com sucesso!', 'success')

        diff = None
        try:
            nomes_depois = ExercicioService.nomes_por_chaves(exercicios_raw, aluno.id)
            diff = NotificacaoService.montar_diff_exercicios(nomes_antes, nomes_depois)
        except Exception:
            logger.exception("Falha ao montar diff de exercícios para notificação")

        mensagem = f'{current_user.nome_completo or current_user.username} atualizou o treino "{nome_treino.strip()}"'
        mensagem += f' -- {diff}.' if diff else '.'

        NotificacaoService.notificar_aluno(
            aluno.id, current_user,
            tipo='treino_editado',
            titulo='Seu professor editou um treino',
            mensagem=mensagem,
            url=url_for('aluno.ver_versao', versao_id=versao_id) + f'#treino-{treino_versao_id}',
            chave_agrupamento=f'treino_editar:{treino_versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao salvar treino do aluno (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_id))


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>/treino/<int:treino_versao_id>/remover', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit("60 per hour", key_func=_chave_por_professor)
def versao_remover_treino_aluno(aluno_id, versao_id, treino_versao_id):
    """Remove um treino de uma versão do aluno -- só permitido se ainda estiver ativa
    (e bloqueado pelo service se já houver histórico de registro para esse treino)."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    try:
        VersaoService.remover_treino_livre(
            versao_id, treino_versao_id, user_id=aluno.id, permitir_finalizada=False
        )
        flash('Treino removido da ficha.', 'success')
        NotificacaoService.notificar_aluno(
            aluno.id, current_user,
            tipo='treino_excluido',
            titulo='Seu professor excluiu um treino',
            mensagem=f'{current_user.nome_completo or current_user.username} removeu um treino de uma ficha.',
            url=url_for('aluno.ver_versao', versao_id=versao_id),
            chave_agrupamento=f'treino_remover:{treino_versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao remover treino do aluno (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_id))


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>/finalizar', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit(LIMITE_FICHAS_DOS_ALUNOS, methods=['POST'], key_func=_chave_por_professor)
def versao_finalizar_aluno(aluno_id, versao_id):
    """Finaliza a versão ativa do aluno."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    try:
        versao = VersaoService.finalizar_livre(versao_id, user_id=aluno.id)
        flash(f'Ficha {versao.numero_versao} finalizada!', 'success')
        NotificacaoService.notificar_aluno(
            aluno.id, current_user,
            tipo='versao_finalizada',
            titulo='Seu professor finalizou uma ficha',
            mensagem=f'{current_user.nome_completo or current_user.username} finalizou a ficha {versao.numero_versao}.',
            url=url_for('aluno.ver_versao', versao_id=versao_id),
            chave_agrupamento=f'versao_finalizar:{versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao finalizar versão do aluno (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_id))


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>/clonar', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit(LIMITE_FICHAS_DOS_ALUNOS, methods=['POST'], key_func=_chave_por_professor)
def versao_clonar_aluno(aluno_id, versao_id):
    """Cria uma nova versão ativa para o aluno copiando a estrutura desta versão."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    try:
        nova_versao = VersaoService.clonar_versao(versao_id, user_id=aluno.id)
        flash(f'Ficha clonada como v{nova_versao.numero_versao}!', 'success')
        return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=nova_versao.id))
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao clonar versão do aluno")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_id))


@professor_bp.route('/aluno/<int:aluno_id>/versao/<int:versao_id>/excluir', methods=['POST'])
@login_required
@professor_acesso_alunos_required
@limiter.limit(LIMITE_FICHAS_DOS_ALUNOS, methods=['POST'], key_func=_chave_por_professor)
def versao_excluir_aluno(aluno_id, versao_id):
    """Exclui uma versão finalizada do aluno sem histórico de registro."""
    aluno, negado = _aluno_ou_negar(aluno_id)
    if negado:
        return negado

    try:
        versao_obj = VersaoGlobal.query.filter_by(id=versao_id, user_id=aluno.id).first()
        numero_versao = versao_obj.numero_versao if versao_obj else None
        VersaoService.excluir_versao(versao_id, user_id=aluno.id)
        flash('Ficha excluída com sucesso!', 'success')
        NotificacaoService.notificar_aluno(
            aluno.id, current_user,
            tipo='versao_excluida',
            titulo='Seu professor excluiu uma ficha',
            mensagem=(
                f'{current_user.nome_completo or current_user.username} excluiu a ficha {numero_versao}.'
                if numero_versao else
                f'{current_user.nome_completo or current_user.username} excluiu uma ficha de treino.'
            ),
            url=url_for('aluno.versoes'),
        )
        return redirect(url_for('professor.versoes_aluno', aluno_id=aluno.id))
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao excluir versão do aluno")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('professor.ver_versao_aluno', aluno_id=aluno.id, versao_id=versao_id))

# =============================================
# PÁGINA PÚBLICA DO PROFESSOR
# =============================================

@professor_bp.route('/pagina/editar', methods=['GET'])
@login_required
def editar_pagina_publica():
    """Tela de edição da página pública (perfil de divulgação) do
    professor -- foto, tagline, sobre mim, CREF, especialidades,
    Instagram e se mostra ou não a média de avaliações."""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    return render_template(
        'professor/editar_pagina_publica.html',
        especialidades_grupos=ESPECIALIDADES_GRUPOS,
        especialidades_selecionadas=set(current_user.professor_especialidades or []),
        estilos_pagina=ESTILOS_PAGINA,
        estilo_pagina_atual=ProfessorPerfilService.resolver_estilo(
            current_user.professor_estilo_pagina
        )[0],
    )


@professor_bp.route('/pagina/editar', methods=['POST'])
@login_required
@limiter.limit("30 per hour", key_func=_chave_por_professor)
def salvar_pagina_publica():
    """Salva os campos de texto da página pública (a foto tem rota
    própria, /pagina/foto, pra permitir preview antes de salvar o
    resto sem perder o que já foi digitado)."""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    ok, mensagem = ProfessorPerfilService.atualizar_perfil(current_user, request.form)
    flash(mensagem, 'success' if ok else 'danger')
    return redirect(url_for('professor.editar_pagina_publica'))


@professor_bp.route('/pagina/foto', methods=['POST'])
@login_required
@limiter.limit("10 per hour", key_func=_chave_por_professor)
def upload_foto_pagina_publica():
    """Upload da foto de perfil exibida na página pública (bucket
    S3-compatível -- ver services/professor_perfil_service.py)."""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    arquivo = request.files.get('foto')
    ok, mensagem = ProfessorPerfilService.salvar_foto(current_user, arquivo)
    flash(mensagem, 'success' if ok else 'danger')
    return redirect(url_for('professor.editar_pagina_publica'))


@professor_bp.route('/pagina/foto/posicao', methods=['POST'])
@login_required
@limiter.limit("60 per hour", key_func=_chave_por_professor)
def salvar_posicao_foto_pagina_publica():
    """Salva o enquadramento (posição X/Y em %) da foto de perfil."""
    if not current_user.is_professor() and not current_user.is_admin:
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    ok, mensagem = ProfessorPerfilService.salvar_posicao_foto(
        current_user, request.form.get('foto_pos_x'), request.form.get('foto_pos_y')
    )
    flash(mensagem, 'success' if ok else 'danger')
    return redirect(url_for('professor.editar_pagina_publica'))


@professor_bp.route('/pagina/<slug>')
def pagina_publica(slug):
    """Página pública de divulgação do professor -- acessível SEM
    login (é o link que ele compartilha com potenciais alunos), mesmo
    padrão de rota pública de main_routes.py/landing e contato_routes.py/
    contato_publico. Retorna 404 se o slug não existir ou pertencer a
    uma conta inativa (nunca revela isso na mensagem).

    ?embed=1 renderiza a versão enxuta (pagina_publica_embed.html),
    sem a navbar/menu do base.html -- usada só dentro do iframe do
    modal "Ver minha página" da tela de edição, pra não duplicar o
    cabeçalho do site dentro do próprio preview."""
    professor = ProfessorPerfilService.get_por_slug(slug)
    if not professor:
        abort(404)

    resumo_avaliacoes = AvaliacaoProfessorService.resumo(professor.id)
    eh_dono = current_user.is_authenticated and current_user.id == professor.id
    nome_exibicao = professor.nome_completo or professor.username
    descricao_curta = professor.professor_tagline or f'Página de {nome_exibicao} no FitLog'
    embed = request.args.get('embed') == '1'

    # ?estilo=<chave> só vale pro próprio dono (prévia do estilo ainda
    # não salvo, no modal "Ver minha página"); pra qualquer outra
    # pessoa, ou com chave desconhecida, vale o estilo salvo.
    estilo_pedido = request.args.get('estilo') if eh_dono else None
    estilo_chave, estilo_info = ProfessorPerfilService.resolver_estilo(
        estilo_pedido if estilo_pedido in ESTILOS_PAGINA else professor.professor_estilo_pagina
    )

    contexto = dict(
        professor=professor,
        nome_exibicao=nome_exibicao,
        descricao_curta=descricao_curta,
        especialidades=ProfessorPerfilService.especialidades_selecionadas(professor),
        servicos=ProfessorPerfilService.servicos_destaque(professor),
        resumo_avaliacoes=resumo_avaliacoes,
        eh_dono=eh_dono,
        embed=embed,
        estilo_pagina=estilo_chave,
        estilo_info=estilo_info,
    )

    if embed:
        return render_template('professor/pagina_publica_embed.html', **contexto)

    return render_template('professor/pagina_publica.html', **contexto)
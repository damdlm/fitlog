from flask import render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from services.base_service import BaseService
from services.ficha_lote_service import FichaLoteService
from . import aluno_bp
from models import db, User, AlunoProfessor, SolicitacaoVinculo, RegistroTreino
from utils.decorators import acesso_premium_required
from services.avaliacao_professor_service import AvaliacaoProfessorService
from datetime import date, datetime, timezone, timedelta

from sqlalchemy import func
from sqlalchemy.orm import selectinload

from services.onboarding_service import passos_comece_por_aqui
from utils.format_utils import formatar_kg
from zoneinfo import ZoneInfo
import logging
import re

logger = logging.getLogger(__name__)

def _resumo_series(series):
    """ "32,5 kg × 8–10 · 3 séries" (mesma leitura do selo "Última" do
    registro); peso corporal/sem carga mostra só as repetições."""
    if not series:
        return ''
    if series[0].eh_cardio:
        return series[0].resumo_cardio
    cargas = [s.carga for s in series if s.carga is not None and s.carga > 0]
    reps = [s.repeticoes for s in series if s.repeticoes is not None]
    faixa = ''
    if reps:
        faixa = str(min(reps)) if min(reps) == max(reps) else f'{min(reps)}–{max(reps)}'
    if len(set(cargas)) == 1:
        texto = formatar_kg(cargas[0]) + (f' × {faixa}' if faixa else '')
    elif cargas:
        texto = f'até {formatar_kg(max(cargas))}'
    else:
        texto = f'{faixa} reps' if faixa else ''
    n = len(series)
    return (texto + ' · ' if texto else '') + f'{n} série' + ('s' if n != 1 else '')


def _nome_sem_codigo(nome, codigo):
    """ "Treino C - Braços" -> "Braços" quando o código já aparece ao lado
    ("Treino C · Braços"); nome igual a "Treino C" -> "" (nada a repetir)."""
    nome = (nome or '').strip()
    if codigo:
        m = re.match(r'^treino\s+' + re.escape(codigo) + r'\b\s*[-–—:·.]?\s*', nome, re.I)
        if m:
            nome = nome[m.end():].strip()
    return nome


def _ultimas_sessoes(user_id, limite=3):
    """As `limite` sessões mais recentes (dia + treino), cada uma com os
    exercícios, o volume (carga × repetições) e o tempo do cronômetro."""
    dia = func.date(RegistroTreino.data_registro)
    chaves = db.session.query(
        dia.label('dia'), RegistroTreino.treino_versao_id, func.max(RegistroTreino.created_at)
    ).filter(
        RegistroTreino.user_id == user_id
    ).group_by(
        dia, RegistroTreino.treino_versao_id
    ).order_by(
        dia.desc(), func.max(RegistroTreino.created_at).desc().nullslast()
    ).limit(limite).all()
    if not chaves:
        return []

    ordem = [(_como_data(d), tv) for d, tv, _ in chaves]
    inicio = min(d for d, _ in ordem)
    fim = max(d for d, _ in ordem) + timedelta(days=1)
    registros = RegistroTreino.query.options(
        selectinload(RegistroTreino.series),
        selectinload(RegistroTreino.exercicio),
        selectinload(RegistroTreino.exercicio_base),
        selectinload(RegistroTreino.treino_ref),
    ).filter(
        RegistroTreino.user_id == user_id,
        RegistroTreino.treino_versao_id.in_({tv for _, tv in ordem}),
        RegistroTreino.data_registro >= datetime.combine(inicio, datetime.min.time()),
        RegistroTreino.data_registro < datetime.combine(fim, datetime.min.time()),
    ).order_by(RegistroTreino.created_at.asc().nullsfirst(), RegistroTreino.id.asc()).all()

    por_sessao = {}
    for r in registros:
        por_sessao.setdefault((r.data_registro.date(), r.treino_versao_id), []).append(r)

    sessoes = []
    for chave in ordem:
        regs = por_sessao.get(chave, [])
        if not regs:
            continue
        treino = regs[0].treino_ref
        volume = 0.0
        tempo = None
        exercicios = []
        for r in regs:
            series = sorted(r.series or [], key=lambda s: (s.ordem or 0))
            for s in series:
                if not s.eh_cardio and s.carga and s.repeticoes:
                    volume += float(s.carga) * s.repeticoes
                if s.tempo_treino and (tempo is None or s.tempo_treino > tempo):
                    tempo = s.tempo_treino
            ex = r.exercicio or r.exercicio_base
            exercicios.append({'nome': ex.nome if ex else 'Exercício', 'resumo': _resumo_series(series)})
        sessoes.append({
            'data': chave[0],
            'codigo': treino.codigo if treino else '',
            'nome': _nome_sem_codigo(treino.nome_treino if treino else '', treino.codigo if treino else ''),
            'exercicios': exercicios,
            'volume': volume,
            'tempo': f"{tempo // 3600:02d}:{(tempo % 3600) // 60:02d}" if tempo else None,
        })
    return sessoes


def _proximo_treino(user_id):
    """Treino sugerido para hoje (R1) na ficha ativa, para o cartão
    "Treino de hoje" do Início: código, nome, exercícios (na ordem da ficha),
    quantos treinos a ficha tem e a descrição dela. None sem ficha ativa
    com treinos."""
    from routes.register_routes import _anotar_sugestao_treino
    from services.versao_service import VersaoService
    from models import VersaoExercicio
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    versao = VersaoService.get_ativa(user_id=user_id)
    if not versao or versao.data_fim:
        return None
    treinos = _anotar_sugestao_treino(VersaoService.get_treinos_para_registro(versao.id), user_id, hoje)
    escolhido = next((t for t in treinos if t.get('sugerido')), treinos[0] if treinos else None)
    if escolhido:
        itens = VersaoExercicio.query.options(
            selectinload(VersaoExercicio.exercicio_base), selectinload(VersaoExercicio.exercicio_usuario)
        ).filter(VersaoExercicio.treino_versao_id == escolhido['id']).order_by(
            VersaoExercicio.ordem, VersaoExercicio.id).all()
        nomes = [(i.exercicio_base or i.exercicio_usuario).nome for i in itens
                 if (i.exercicio_base or i.exercicio_usuario) is not None]
        escolhido = dict(escolhido, nome_curto=_nome_sem_codigo(escolhido.get('nome'), escolhido.get('codigo')),
                         exercicios=nomes, total_treinos=len(treinos), ficha=versao.descricao)
    return escolhido


LETRAS_SEMANA = ('S', 'T', 'Q', 'Q', 'S', 'S', 'D')


def _semana_em_dias(user_id, hoje):
    """Semana atual (segunda a domingo, Brasília) para o cartão "Esta
    semana" do Início: letra, dia, se treinou e se é hoje."""
    segunda = hoje - timedelta(days=hoje.weekday())
    dia = func.date(RegistroTreino.data_registro)
    feitos = {_como_data(d) for (d,) in db.session.query(dia).filter(
        RegistroTreino.user_id == user_id,
        RegistroTreino.data_registro >= datetime.combine(segunda, datetime.min.time()),
        RegistroTreino.data_registro < datetime.combine(segunda + timedelta(days=7), datetime.min.time()),
    ).distinct()}
    return [{'letra': LETRAS_SEMANA[i], 'data': segunda + timedelta(days=i),
             'feito': (segunda + timedelta(days=i)) in feitos, 'hoje': segunda + timedelta(days=i) == hoje}
            for i in range(7)]


def _como_data(valor):
    """func.date() volta date no Postgres e texto no SQLite."""
    return valor if isinstance(valor, date) else date.fromisoformat(str(valor)[:10])


@aluno_bp.route('/dashboard')
@login_required
@acesso_premium_required('dashboard')
def dashboard():
    """Dashboard do aluno (também acessível pelo professor, para seus próprios treinos)"""
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    # Início do aluno: treino de hoje, a semana em dias e os últimos
    # treinos. Datas de São Paulo, como o registro (em UTC, das 21h à
    # meia-noite já seria amanhã).
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    # Últimos treinos (D1): uma sessão = dia + treino (mesma regra da
    # contagem de "Treinos realizados", ver estatistica_service).
    ultimas_sessoes = _ultimas_sessoes(current_user.id, limite=3)
    proximo_treino = _proximo_treino(current_user.id)
    semana = _semana_em_dias(current_user.id, hoje)
    dias_treinados_semana = sum(1 for d in semana if d['feito'])
    treinou_hoje = any(d['feito'] and d['hoje'] for d in semana)
    # meta da semana: quantos treinos a ficha tem (A, B, C = 3), até 7
    meta_semana = min(7, proximo_treino['total_treinos']) if proximo_treino else None

    # Peso de hoje (card do Início): registrar sem estar treinando. Grátis;
    # o link para o gráfico só aparece para quem acessa as Estatísticas.
    from services.peso_service import PesoService
    from services.tela_controlada_service import TelaControladaService
    from services.billing_service import BillingService
    peso_resumo = PesoService.resumo_para_registro(current_user.id)
    from services.avaliacao_fisica_service import AvaliacaoFisicaService
    estatisticas_liberadas = (current_user.is_admin
                              or not TelaControladaService.esta_bloqueada('estatisticas')
                              or BillingService.usuario_tem_acesso_premium(current_user))

    hora_atual = datetime.now(ZoneInfo('America/Sao_Paulo')).hour
    if hora_atual < 12:
        saudacao = 'Bom dia'
    elif hora_atual < 18:
        saudacao = 'Boa tarde'
    else:
        saudacao = 'Boa noite'
    
    return render_template('aluno/dashboard.html',
                         ultimas_sessoes=ultimas_sessoes,
                         proximo_treino=proximo_treino,
                         comece=passos_comece_por_aqui(current_user),
                         semana=semana,
                         dias_treinados_semana=dias_treinados_semana,
                         treinou_hoje=treinou_hoje,
                         meta_semana=meta_semana,
                         sugestoes_ficha=FichaLoteService.sugestoes_pendentes_do_aluno(current_user.id),
                         peso_resumo=peso_resumo,
                         ultima_avaliacao=AvaliacaoFisicaService.data_da_ultima(current_user.id),
                         estatisticas_liberadas=estatisticas_liberadas,
                         saudacao=saudacao)

@aluno_bp.route('/meu-professor')
@login_required
def meu_professor():
    """Visualiza informações do professor vinculado"""
    if not current_user.is_aluno():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    professor = current_user.get_professor()
    resumo_avaliacoes = None
    minha_nota = None
    pode_avaliar = False
    solicitacoes_enviadas = []
    vinculo = None
    if professor:
        resumo_avaliacoes = AvaliacaoProfessorService.resumo(professor.id)
        minha_nota = AvaliacaoProfessorService.nota_do_aluno(current_user.id, professor.id)
        pode_avaliar = AvaliacaoProfessorService.pode_avaliar(current_user.id, professor.id)
        # current_user.professor_associado é uma lista (backref sem
        # uselist=False em models.py), não o registro único -- por isso
        # a data de vínculo não aparecia no template. Buscando direto:
        vinculo = AlunoProfessor.query.filter_by(
            aluno_id=current_user.id, professor_id=professor.id, ativo=True
        ).first()
    else:
        # Sem professor vinculado: mostra as solicitações que o aluno já
        # enviou (pendentes ou recusadas), pra ele não ter a impressão de
        # que nada aconteceu depois de solicitar vínculo com alguém.
        # 'aprovado' fica de fora -- se existisse um registro aprovado e o
        # aluno está aqui sem professor, é porque o vínculo foi desfeito
        # depois (ver remover_vinculo), e reexibir aquele pedido antigo
        # como se estivesse em aberto só confundiria.
        solicitacoes_enviadas = SolicitacaoVinculo.query.filter(
            SolicitacaoVinculo.aluno_id == current_user.id,
            SolicitacaoVinculo.status.in_(['pendente', 'recusado'])
        ).order_by(SolicitacaoVinculo.data_solicitacao.desc()).all()

    return render_template(
        'aluno/meu_professor.html',
        professor=professor,
        resumo_avaliacoes=resumo_avaliacoes,
        minha_nota=minha_nota,
        pode_avaliar=pode_avaliar,
        vinculo=vinculo,
        solicitacoes_enviadas=solicitacoes_enviadas,
    )

@aluno_bp.route('/senha-inicial/agora-nao', methods=['POST'])
@login_required
def dispensar_aviso_senha():
    """"Agora não" no convite para trocar a senha criada por outra pessoa."""
    current_user.senha_de_terceiro = False
    db.session.commit()
    return redirect(url_for('aluno.dashboard'))


@aluno_bp.route('/avaliar-professor', methods=['POST'])
@login_required
def avaliar_professor():
    """Registra (ou atualiza) a nota de 1-5 estrelas do aluno pro seu
    professor vinculado."""
    if not current_user.is_aluno():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    professor = current_user.get_professor()
    if not professor:
        flash('Você não está vinculado a nenhum professor.', 'warning')
        return redirect(url_for('aluno.meu_professor'))

    ok, mensagem = AvaliacaoProfessorService.avaliar(current_user, professor.id, request.form.get('nota'))
    flash(mensagem, 'success' if ok else 'danger')
    return redirect(url_for('aluno.meu_professor'))

@aluno_bp.route('/buscar-professores')
@login_required
def buscar_professores():
    """Página para buscar professores disponíveis"""
    if not current_user.is_aluno():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    termo = request.args.get('busca', '')
    professores = []
    if termo:
        professores = User.query.filter(
            User.tipo_usuario == 'professor',
            User.ativo == True,
            (User.nome_completo.ilike(f'%{termo}%') | User.username.ilike(f'%{termo}%'))
        ).all()
    
    return render_template('aluno/buscar_professores.html', 
                         professores=professores,
                         termo=termo)

@aluno_bp.route('/enviar-solicitacao/<int:professor_id>', methods=['POST'])
@login_required
def enviar_solicitacao(professor_id):
    """Envia solicitação de vínculo para um professor"""
    if not current_user.is_aluno():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    if current_user.get_professor():
        flash('Você já tem um professor vinculado. Para solicitar outro, remova o vínculo atual primeiro.', 'warning')
        return redirect(url_for('aluno.meu_professor'))
    
    professor = db.get_or_404(User, professor_id)
    if professor.tipo_usuario != 'professor' or not professor.ativo:
        flash('Usuário não é um professor válido.', 'danger')
        return redirect(url_for('aluno.buscar_professores'))
    
    BaseService.travar_usuario(current_user.id)  # toque duplo mandava dois pedidos
    solicitacao_existente = SolicitacaoVinculo.query.filter_by(
        aluno_id=current_user.id,
        professor_id=professor_id,
        status='pendente'
    ).first()
    
    if solicitacao_existente:
        flash('Você já possui uma solicitação pendente para este professor.', 'warning')
        return redirect(url_for('aluno.buscar_professores'))
    
    solicitacao = SolicitacaoVinculo(
        aluno_id=current_user.id,
        professor_id=professor_id,
        status='pendente',
        data_solicitacao=datetime.now(timezone.utc)
    )
    db.session.add(solicitacao)
    db.session.commit()

    # Registro de auditoria LGPD: o próprio ato de enviar a solicitação já
    # é a manifestação de vontade do aluno em compartilhar seus dados de
    # treino com este professor específico (ver models.py:ConsentimentoLGPD
    # e services/privacidade_service.py) -- não é a base legal em si (essa
    # é execução de contrato + o vínculo aceito), só evidência adicional.
    from services.privacidade_service import PrivacidadeService, TIPO_COMPARTILHAMENTO_PROFESSOR
    PrivacidadeService.registrar_consentimento(
        current_user.id, TIPO_COMPARTILHAMENTO_PROFESSOR, concedido=True,
        contexto=f"professor_id={professor_id}",
    )

    flash(f'Solicitação enviada para {professor.nome_completo or professor.username}!', 'success')
    return redirect(url_for('aluno.meu_professor'))

@aluno_bp.route('/cancelar-solicitacao/<int:solicitacao_id>', methods=['POST'])
@login_required
def cancelar_solicitacao(solicitacao_id):
    """Cancela uma solicitação de vínculo que o próprio aluno enviou e
    que ainda está pendente (ver tela 'Meu Professor')."""
    if not current_user.is_aluno():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    solicitacao = db.get_or_404(SolicitacaoVinculo, solicitacao_id)

    if solicitacao.aluno_id != current_user.id:
        flash('Você não tem permissão para cancelar esta solicitação.', 'danger')
        return redirect(url_for('aluno.meu_professor'))

    # Mesma trava de aceitar e recusar: sem ela, cancelar no instante em que o
    # professor aceita dizia "cancelada" e o aluno ficava vinculado.
    BaseService.travar_usuario(solicitacao.professor_id)
    db.session.refresh(solicitacao)
    if solicitacao.status != 'pendente':
        flash('Esta solicitação já foi processada e não pode mais ser cancelada.', 'warning')
        return redirect(url_for('aluno.meu_professor'))

    # Mantém o registro (não apaga) para preservar o histórico/auditoria,
    # no mesmo espírito de aprovar/recusar do lado do professor.
    solicitacao.status = 'cancelado'
    solicitacao.data_resposta = datetime.now(timezone.utc)
    db.session.commit()

    logger.info(f"Solicitação {solicitacao_id} cancelada pelo aluno {current_user.id}")
    flash('Solicitação cancelada.', 'info')
    return redirect(url_for('aluno.meu_professor'))

@aluno_bp.route('/remover-vinculo', methods=['POST'])
@login_required
def remover_vinculo():
    """Remove vínculo com o professor atual"""
    if not current_user.is_aluno():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    professor = current_user.get_professor()
    if not professor:
        flash('Você não está vinculado a nenhum professor.', 'warning')
        return redirect(url_for('aluno.meu_professor'))
    
    assoc = AlunoProfessor.query.filter_by(aluno_id=current_user.id, ativo=True).first()
    if assoc:
        BaseService.encerrar_vinculo(assoc)
        db.session.commit()
        flash(f'Vínculo com {professor.nome_completo or professor.username} removido com sucesso!', 'success')
    
    return redirect(url_for('aluno.meu_professor'))
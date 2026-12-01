from flask import render_template, redirect, url_for, flash, jsonify, request
from flask_login import login_required, current_user
from . import aluno_bp
from models import User
from services.estatistica_service import EstatisticaService
from services.treino_service import TreinoService
from services.cardio import resumo_cardio_semana
from utils.decorators import acesso_premium_required
import logging

logger = logging.getLogger(__name__)

def _tem_registros(user_id):
    """E4: sem nenhum treino registrado, o Progresso mostra um aviso só."""
    from models import RegistroTreino, db
    return db.session.query(RegistroTreino.id).filter(RegistroTreino.user_id == user_id).first() is not None


@aluno_bp.route('/estatisticas')
@login_required
@acesso_premium_required('estatisticas')
def estatisticas():
    """Estatísticas detalhadas do aluno"""
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    
    musculo_stats = EstatisticaService.calcular_por_musculo(user_id=current_user.id)

    # Usado só nos pills de filtro da seção "Evolução do Volume". Antes
    # vinha de EstatisticaService.calcular_por_treino() -- uma agregação
    # SQL (GROUP BY + volume/séries) sobre TODO o histórico só para
    # extrair o código de cada treino, e ainda trazia treinos de versões
    # antigas/encerradas que não fazem mais parte da grade atual do
    # usuário. get_da_versao_ativa() é mais barato (sem agregação) e já
    # nasce restrito à versão vigente.
    treinos_versao_ativa = TreinoService.get_da_versao_ativa(user_id=current_user.id)

    volume_maximo_musculo = max((v['volume_total'] for v in musculo_stats.values()), default=0)

    return render_template('aluno/estatisticas.html',
                         musculo_stats=musculo_stats,
                         treinos_versao_ativa=treinos_versao_ativa,
                         volume_maximo_musculo=volume_maximo_musculo,
                         cardio_semana=resumo_cardio_semana(current_user.id),
                         tem_registros=_tem_registros(current_user.id))

@aluno_bp.route('/api/buscar-professores')
@login_required
def api_buscar_professores():
    """API para buscar professores (usado em selects)"""
    termo = request.args.get('termo', '').lower()
    query = User.query.filter_by(tipo_usuario='professor', ativo=True)
    if termo:
        query = query.filter((User.nome_completo.ilike(f'%{termo}%')) | (User.username.ilike(f'%{termo}%')) | (User.email.ilike(f'%{termo}%')))
    
    professores = query.limit(20).all()
    return jsonify([{'id': p.id, 'nome': p.nome_completo or p.username, 'username': p.username, 'email': p.email} for p in professores])
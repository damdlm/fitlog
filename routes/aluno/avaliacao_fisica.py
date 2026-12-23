"""Avaliação Física do aluno: medidas do corpo e boneco 3D.

- GET    /aluno/avaliacao-fisica                -> tela (ou a primeira visita)
- POST   /aluno/avaliacao-fisica/comecar        -> autoriza e completa o cadastro
- POST   /aluno/api/avaliacoes-fisicas          -> grava a avaliação de uma data
- DELETE /aluno/api/avaliacoes-fisicas/<id>     -> apaga uma avaliação
- PUT    /aluno/api/avaliacao-fisica/aparencia  -> guarda a aparência do corpo

Regras: services/avaliacao_fisica_service.py. Tela: frontend/avaliacao3d/
(fonte) e static/js/avaliacao-fisica.min.js (gerado).
"""
from datetime import timedelta

from flask import flash, jsonify, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import aluno_bp
from extensions import limiter
from models import PesoCorporal
from services.avaliacao_fisica_service import AvaliacaoExistente, AvaliacaoFisicaService, AvaliacaoInvalida
from services.peso_service import hoje_brasil
from utils.decorators import acesso_premium_required
from utils.validators import corpo_json_objeto


@aluno_bp.route('/avaliacao-fisica')
@login_required
@acesso_premium_required('avaliacao_fisica')
def avaliacao_fisica():
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    if not AvaliacaoFisicaService.pronto(current_user):
        return render_template('aluno/avaliacao_fisica_inicio.html',
                               nascimento_max=(hoje_brasil() - timedelta(days=3653)).isoformat())
    peso_hoje = PesoCorporal.query.filter_by(usuario_id=current_user.id, data=hoje_brasil()).first()
    resposta = make_response(render_template('aluno/avaliacao_fisica.html', dados={
        'usuario': {
            'id': current_user.id,
            'nome': current_user.nome_completo or current_user.username,
            'sexo': current_user.genero.lower(),
            'nasc': current_user.data_nascimento.isoformat(),
            'aparencia': current_user.avatar_aparencia,
        },
        'avaliacoes': AvaliacaoFisicaService.listar(current_user.id),
        'peso': float(current_user.peso_kg) if current_user.peso_kg is not None else None,
        'peso_hoje': float(peso_hoje.peso_kg) if peso_hoje else None,
    }))
    # Medidas do corpo não ficam guardadas no aparelho (botão voltar depois de sair da conta).
    resposta.headers['Cache-Control'] = 'no-store'
    return resposta


@aluno_bp.route('/avaliacao-fisica/comecar', methods=['POST'])
@login_required
@acesso_premium_required('avaliacao_fisica')
def avaliacao_fisica_comecar():
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    if request.form.get('autorizo') != '1':
        flash('Marque a autorização para continuar.', 'warning')
        return redirect(url_for('aluno.avaliacao_fisica'))
    try:
        AvaliacaoFisicaService.comecar(
            current_user, genero=request.form.get('genero'), nascimento=request.form.get('nascimento'))
    except AvaliacaoInvalida as e:
        flash(str(e), 'warning')
    return redirect(url_for('aluno.avaliacao_fisica'))


def _negado():
    """Resposta 403 se o usuário não pode gravar; None se pode."""
    if not current_user.pode_gerenciar_treino_proprio():
        return jsonify({'erro': 'Acesso negado.'}), 403
    if not AvaliacaoFisicaService.consentiu(current_user.id):
        return jsonify({'erro': 'Atualize a página e autorize o uso das medidas para continuar.'}), 403
    return None


@aluno_bp.route('/api/avaliacoes-fisicas', methods=['POST'])
@login_required
@acesso_premium_required('avaliacao_fisica')
@limiter.limit('60 per hour')
def api_avaliacao_fisica_salvar():
    """JSON: data, peso, alt e as medidas opcionais (chaves de COLUNAS).
    Data já usada: 409, a não ser com substituir=true."""
    negado = _negado()
    if negado:
        return negado
    dados = corpo_json_objeto()
    try:
        a = AvaliacaoFisicaService.registrar(current_user.id, dados, substituir=dados.get('substituir') is True,
                                             registrado_por_id=current_user.id)
    except AvaliacaoExistente as e:
        # a gravada vai junto: a tela mostra e pergunta antes de trocar
        return jsonify({'erro': str(e), 'campo': 'data',
                        'existente': AvaliacaoFisicaService.para_tela(e.avaliacao)}), 409
    except AvaliacaoInvalida as e:
        return jsonify({'erro': str(e), 'campo': e.campo}), 400
    return jsonify({'avaliacao': AvaliacaoFisicaService.para_tela(a)})


@aluno_bp.route('/api/avaliacoes-fisicas/<int:avaliacao_id>', methods=['DELETE'])
@login_required
@acesso_premium_required('avaliacao_fisica')
def api_avaliacao_fisica_remover(avaliacao_id):
    negado = _negado()
    if negado:
        return negado
    if not AvaliacaoFisicaService.remover(current_user.id, avaliacao_id):
        return jsonify({'erro': 'Avaliação não encontrada.'}), 404
    return jsonify({'ok': True})


@aluno_bp.route('/api/avaliacao-fisica/aparencia', methods=['PUT'])
@login_required
@acesso_premium_required('avaliacao_fisica')
@limiter.limit('120 per hour')
def api_avaliacao_fisica_aparencia():
    negado = _negado()
    if negado:
        return negado
    try:
        aparencia = AvaliacaoFisicaService.salvar_aparencia(current_user, corpo_json_objeto())
    except AvaliacaoInvalida as e:
        return jsonify({'erro': str(e)}), 400
    return jsonify({'aparencia': aparencia})

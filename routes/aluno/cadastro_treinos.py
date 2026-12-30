"""
Rotas da tela "Cadastrar Treinos" -- fluxo unificado que substitui as
antigas telas separadas de "Nova Versão" (aluno.nova_versao) e
"Adicionar Treino à Versão" (aluno.novo_treino_versao):

- Cria a versão sem pedir data de início (usa a data do servidor) nem
  divisão fixa ABC/ABCD/ABCDE (o usuário escolhe quantos treinos quiser,
  até o limite de VersaoService.MAX_TREINOS_POR_VERSAO).
- Não pede data de fim: ela só é gravada quando o usuário finaliza a
  versão explicitamente, com a data real da finalização.
- Na mesma tela: cria treinos dentro da versão e adiciona/edita os
  exercícios de cada treino.

Toda a lógica de validação/posse (IDOR) fica nos métodos novos de
VersaoService (create_livre, adicionar_treino_livre, salvar_treino_livre,
remover_treino_livre, finalizar_livre) -- as rotas aqui só traduzem
request -> service e cuidam de flash/redirect, seguindo o mesmo padrão
já usado no restante do blueprint aluno.
"""

import logging

from flask import render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user

from . import aluno_bp
from extensions import limiter
from services.versao_service import VersaoService
from services.exercicio_service import ExercicioService
from services.notificacao_service import NotificacaoService
from models import db, TreinoVersao
from utils.meta_treino import parse_meta_form

logger = logging.getLogger(__name__)


def _chave_por_usuario():
    return f"cadastrar-treinos-{current_user.id}"


def avisar_troca_de_ficha(anterior, nova):
    """Professor fica sabendo que o aluno trocou de ficha sozinho. Devolve
    False se não houve troca (sem ficha antes, ou toque duplo)."""
    if anterior is None or anterior[0] == nova.id:
        return False
    NotificacaoService.notificar_professor(
        current_user,
        tipo='versao_finalizada',
        titulo='Aluno trocou de ficha',
        mensagem=f'{current_user.nome_completo or current_user.username} trocou a ficha '
                 f'"{anterior[1][:60]}" por "{nova.descricao[:60]}".',
        url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=nova.id),
        chave_agrupamento=f'versao_troca:{nova.id}',
    )
    return True


def ficha_a_trocar():
    """(trocar, (id, nome) da ficha atual ou None), pelo ?trocar=1 do pedido."""
    if request.args.get('trocar') != '1':
        return False, None
    atual = VersaoService.get_ativa(user_id=current_user.id)
    return True, (atual.id, atual.descricao) if atual else None


@aluno_bp.route('/cadastrar-treinos')
@login_required
def cadastrar_treinos():
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    versao_ativa = VersaoService.get_ativa(user_id=current_user.id)
    trocando = versao_ativa is not None and request.args.get('trocar') == '1'
    if versao_ativa and not trocando:
        # T2: com ficha ativa, é a mesma tela de "Minhas fichas" > ficha
        # (ver_versao.html), com as ações voltando para cá.
        from .versao import render_ficha_aluno
        versao_ativa = VersaoService.get_by_id(
            versao_ativa.id, user_id=current_user.id, load_relations=True
        )
        return render_ficha_aluno(versao_ativa, na_ficha_ativa=True)

    # Sem ficha ativa, ou trocando a atual por outra num passo só: fichas
    # prontas (E2) e "Montar do zero".
    extra = {'trocar': 1} if trocando else {}
    return render_template(
        'aluno/cadastrar_treinos.html',
        fichas_prontas=VersaoService.fichas_prontas_para_tela(),
        ficha_pronta_url=url_for('aluno.cadastrar_treinos_ficha_pronta', **extra),
        criar_url=url_for('aluno.cadastrar_treinos_criar_versao', **extra),
        ficha_atual=versao_ativa if trocando else None,
        ficha_para_voltar=None if trocando else VersaoService.ficha_para_voltar(current_user.id),
    )


@aluno_bp.route('/cadastrar-treinos/ficha-pronta', methods=['POST'])
@login_required
@limiter.limit("20 per hour", key_func=_chave_por_usuario)
def cadastrar_treinos_ficha_pronta():
    """E2: cria a ficha a partir de um modelo pronto (data/fichas_prontas.py)."""
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))
    try:
        trocar, anterior = ficha_a_trocar()
        versao = VersaoService.criar_de_modelo(request.form.get('modelo'), user_id=current_user.id, trocar=trocar)
        flash(f'Ficha "{versao.descricao}" criada! Já dá para registrar o primeiro treino, '
              'e você pode trocar exercícios e metas quando quiser.', 'success')
        if not avisar_troca_de_ficha(anterior, versao):
            NotificacaoService.notificar_professor(
                current_user,
                tipo='treino_adicionado',
                titulo='Aluno criou uma ficha pronta',
                mensagem=f'{current_user.nome_completo or current_user.username} começou a ficha '
                         f'"{versao.descricao}" a partir de um modelo do FitLog.',
                url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=versao.id),
                chave_agrupamento=f'versao_add_treino:{versao.id}',
            )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao criar ficha pronta")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))


@aluno_bp.route('/cadastrar-treinos/versao', methods=['POST'])
@login_required
@limiter.limit("20 per hour", key_func=_chave_por_usuario)
def cadastrar_treinos_criar_versao():
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    descricao = request.form.get('descricao', '')
    validade_meses = request.form.get('validade_meses') or None
    try:
        trocar, anterior = ficha_a_trocar()
        versao = VersaoService.create_livre(descricao, user_id=current_user.id, validade_meses=validade_meses,
                                            trocar=trocar)
        flash('Ficha criada! Agora adicione os treinos.', 'success')
        avisar_troca_de_ficha(anterior, versao)
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao criar versão (cadastro livre)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))


@aluno_bp.route('/cadastrar-treinos/<int:versao_id>/editar', methods=['POST'])
@login_required
@limiter.limit("30 per hour", key_func=_chave_por_usuario)
def cadastrar_treinos_editar_versao(versao_id):
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    descricao = request.form.get('descricao', '')
    try:
        VersaoService.editar_descricao_livre(versao_id, descricao, user_id=current_user.id)
        flash('Ficha atualizada!', 'success')
        NotificacaoService.notificar_professor(
            current_user,
            tipo='versao_editada',
            titulo='Aluno editou uma ficha de treino',
            mensagem=f'{current_user.nome_completo or current_user.username} atualizou a descrição de uma ficha de treino.',
            url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=versao_id),
            chave_agrupamento=f'versao_editar:{versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao editar versão (cadastro livre)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))


@aluno_bp.route('/cadastrar-treinos/<int:versao_id>/treino', methods=['POST'])
@login_required
@limiter.limit("60 per hour", key_func=_chave_por_usuario)
def cadastrar_treinos_adicionar_treino(versao_id):
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    nome_treino = request.form.get('nome_treino', '')
    descricao_treino = request.form.get('descricao_treino')
    # exercicios[]/observacao_<chave>: opcionais -- o modal "Adicionar treino"
    # reaproveita o mesmo modal de edição (modalExercicios), então o form já
    # pode vir com exercícios selecionados desde a criação. Mesmo formato
    # usado em cadastrar_treinos_salvar_treino.
    exercicios_raw = request.form.getlist('exercicios[]')
    observacoes = {
        chave: request.form.get(f'observacao_{chave}', '').strip()[:60]
        for chave in exercicios_raw if chave and chave.strip()
    }
    try:
        metas = parse_meta_form(request.form, [c for c in exercicios_raw if c and c.strip()])  # T4
        VersaoService.adicionar_treino_livre(
            versao_id, nome_treino, descricao_treino, user_id=current_user.id,
            exercicios_raw=exercicios_raw, observacoes=observacoes, metas=metas
        )
        if exercicios_raw:
            flash('Treino adicionado com sucesso!', 'success')
        else:
            flash('Treino adicionado! Agora selecione os exercícios.', 'success')
        NotificacaoService.notificar_professor(
            current_user,
            tipo='treino_adicionado',
            titulo='Aluno adicionou um treino',
            mensagem=f'{current_user.nome_completo or current_user.username} adicionou o treino "{nome_treino.strip()}".',
            url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=versao_id),
            chave_agrupamento=f'versao_add_treino:{versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao adicionar treino (cadastro livre)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))


@aluno_bp.route('/cadastrar-treinos/<int:versao_id>/treino/<int:treino_versao_id>', methods=['POST'])
@login_required
@limiter.limit("120 per hour", key_func=_chave_por_usuario)
def cadastrar_treinos_salvar_treino(versao_id, treino_versao_id):
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    nome_treino = request.form.get('nome_treino', '')
    descricao_treino = request.form.get('descricao_treino')
    exercicios_raw = request.form.getlist('exercicios[]')
    # Observação por exercício (campo observacao_<chave>, até 60 chars) --
    # mesmo padrão usado em aluno.editar_treino_versao.
    observacoes = {
        chave: request.form.get(f'observacao_{chave}', '').strip()[:60]
        for chave in exercicios_raw if chave and chave.strip()
    }

    # Nomes ANTES de salvar -- usados só pra montar um diff legível na
    # notificação pro professor (ver NotificacaoService.montar_diff_exercicios).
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
            exercicios_raw, user_id=current_user.id, observacoes=observacoes, metas=metas
        )
        flash('Treino salvo com sucesso!', 'success')

        diff = None
        try:
            nomes_depois = ExercicioService.nomes_por_chaves(exercicios_raw, current_user.id)
            diff = NotificacaoService.montar_diff_exercicios(nomes_antes, nomes_depois)
        except Exception:
            logger.exception("Falha ao montar diff de exercícios para notificação")

        mensagem = f'{current_user.nome_completo or current_user.username} atualizou o treino "{nome_treino.strip()}"'
        mensagem += f' -- {diff}.' if diff else '.'

        NotificacaoService.notificar_professor(
            current_user,
            tipo='treino_editado',
            titulo='Aluno editou um treino',
            mensagem=mensagem,
            url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=versao_id) + f'#treino-{treino_versao_id}',
            chave_agrupamento=f'treino_editar:{treino_versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao salvar treino (cadastro livre)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))


@aluno_bp.route('/cadastrar-treinos/<int:versao_id>/treino/<int:treino_versao_id>/remover', methods=['POST'])
@login_required
@limiter.limit("60 per hour", key_func=_chave_por_usuario)
def cadastrar_treinos_remover_treino(versao_id, treino_versao_id):
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    try:
        VersaoService.remover_treino_livre(versao_id, treino_versao_id, user_id=current_user.id)
        flash('Treino removido da ficha.', 'success')
        NotificacaoService.notificar_professor(
            current_user,
            tipo='treino_excluido',
            titulo='Aluno excluiu um treino',
            mensagem=f'{current_user.nome_completo or current_user.username} removeu um treino de uma ficha.',
            url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=versao_id),
            chave_agrupamento=f'treino_remover:{treino_versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao remover treino (cadastro livre)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))


@aluno_bp.route('/cadastrar-treinos/<int:versao_id>/finalizar', methods=['POST'])
@login_required
@limiter.limit("10 per hour", key_func=_chave_por_usuario)
def cadastrar_treinos_finalizar(versao_id):
    if not current_user.pode_gerenciar_treino_proprio():
        flash('Acesso negado.', 'danger')
        return redirect(url_for('main.index'))

    try:
        versao = VersaoService.finalizar_livre(versao_id, user_id=current_user.id)
        flash(f'Ficha {versao.numero_versao} finalizada! Crie uma nova ficha quando quiser.', 'success')
        NotificacaoService.notificar_professor(
            current_user,
            tipo='versao_finalizada',
            titulo='Aluno finalizou uma ficha',
            mensagem=f'{current_user.nome_completo or current_user.username} finalizou a ficha {versao.numero_versao}.',
            url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=versao_id),
            chave_agrupamento=f'versao_finalizar:{versao_id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao finalizar versão (cadastro livre)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))
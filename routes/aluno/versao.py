"""
Rotas de "Minhas Versões" -- histórico de versões do aluno (ativa e
finalizadas), reconstruída após a remoção da tabela `treinos`
compartilhada (ver migration e1f2a3b4c5d6).

Diferente da tela "Cadastrar Treinos" (routes/aluno/cadastro_treinos.py),
que só enxerga a versão ATIVA, aqui o aluno pode ver QUALQUER versão sua,
inclusive as já finalizadas -- mas só pode EDITAR (descrição, treinos,
exercícios) enquanto a versão estiver ativa. Uma vez finalizada, a versão
vira histórico somente-leitura (só restam as ações Clonar/Excluir). As
travas de posse (IDOR) e de integridade de histórico (RegistroTreino)
continuam aplicadas pelo service independente disso.
"""

import logging

from flask import render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user

from . import aluno_bp
from .cadastro_treinos import avisar_troca_de_ficha, ficha_a_trocar
from extensions import limiter
from services.versao_service import VersaoService
from services.exercicio_service import ExercicioService
from services.musculo_service import MusculoService
from services.notificacao_service import NotificacaoService
from models import db, VersaoGlobal, TreinoVersao
from utils.ficha_tela import mapas_da_ficha
from utils.meta_treino import parse_meta_form
from utils.resposta_etag import responder_com_etag, versao_dos_templates

logger = logging.getLogger(__name__)


def _chave_por_usuario():
    return f"minhas-versoes-{current_user.id}"


def _acesso_negado():
    flash('Acesso negado.', 'danger')
    return redirect(url_for('main.index'))


@aluno_bp.route('/versoes')
@login_required
def versoes():
    """Lista todas as versões do aluno (ativa + finalizadas), mais recente primeiro."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    todas_versoes = VersaoService.get_all(user_id=current_user.id)
    return render_template(
        'aluno/versoes.html',
        versoes=todas_versoes,
        titulo='Minhas Fichas',
        voltar_url=url_for('aluno.cadastrar_treinos'),
        voltar_label='Cadastrar Treinos',
        ver_versao_url=lambda vid: url_for('aluno.ver_versao', versao_id=vid),
    )


@aluno_bp.route('/versao/<int:versao_id>')
@login_required
def ver_versao(versao_id):
    """Detalhe de uma versão (ativa ou finalizada): treinos + exercícios."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    versao = VersaoService.get_by_id(versao_id, user_id=current_user.id, load_relations=True)
    if not versao:
        flash('Ficha não encontrada!', 'danger')
        return redirect(url_for('aluno.versoes'))
    return render_ficha_aluno(versao, na_ficha_ativa=False)


def render_ficha_aluno(versao, na_ficha_ativa):
    """Tela da ficha do aluno (T2: uma tela só para ver e editar).

    na_ficha_ativa=True: aberta por "Cadastrar treinos" (/cadastrar-treinos)
    -- as ações voltam para lá. False: aberta por "Minhas fichas"
    (/versao/<id>) -- as ações voltam para a própria ficha. Fora isso é a
    mesma tela; editar só vale para a ficha ativa (o service confere)."""
    treinos_versao = sorted(versao.treinos, key=lambda tv: tv.ordem or 0)
    treino_exercicios_map, treino_observacoes_map, treino_metas_map = mapas_da_ficha(treinos_versao)
    # Clonar uma antiga com outra em uso: troca num passo só.
    ficha_em_uso = VersaoService.get_ativa(user_id=current_user.id) if versao.data_fim else None

    if na_ficha_ativa:
        acoes = dict(
            finalizar_url=url_for('aluno.cadastrar_treinos_finalizar', versao_id=versao.id),
            editar_descricao_url=url_for('aluno.cadastrar_treinos_editar_versao', versao_id=versao.id),
            adicionar_treino_url=url_for('aluno.cadastrar_treinos_adicionar_treino', versao_id=versao.id),
            salvar_treino_url=lambda tv_id: url_for(
                'aluno.cadastrar_treinos_salvar_treino', versao_id=versao.id, treino_versao_id=tv_id),
            remover_treino_url=lambda tv_id: url_for(
                'aluno.cadastrar_treinos_remover_treino', versao_id=versao.id, treino_versao_id=tv_id),
        )
    else:
        acoes = dict(
            finalizar_url=url_for('aluno.versao_finalizar', versao_id=versao.id),
            editar_descricao_url=url_for('aluno.versao_editar_descricao', versao_id=versao.id),
            adicionar_treino_url=url_for('aluno.versao_adicionar_treino', versao_id=versao.id),
            salvar_treino_url=lambda tv_id: url_for(
                'aluno.versao_salvar_treino', versao_id=versao.id, treino_versao_id=tv_id),
            remover_treino_url=lambda tv_id: url_for(
                'aluno.versao_remover_treino', versao_id=versao.id, treino_versao_id=tv_id),
        )

    return render_template(
        'aluno/ver_versao.html',
        versao=versao,
        treinos_versao=treinos_versao,
        musculos_catalogo=MusculoService.get_all_nomes(),
        treino_exercicios_map=treino_exercicios_map,
        treino_observacoes_map=treino_observacoes_map,
        treino_metas_map=treino_metas_map,
        max_treinos=VersaoService.MAX_TREINOS_POR_VERSAO,
        na_ficha_ativa=na_ficha_ativa,
        voltar_url=url_for('aluno.versoes'),
        voltar_label='Minhas Fichas',
        clonar_url=url_for('aluno.versao_clonar', versao_id=versao.id, **({'trocar': 1} if ficha_em_uso else {})),
        ficha_em_uso=ficha_em_uso,
        trocar_url=url_for('aluno.cadastrar_treinos', trocar=1),
        ficha_para_voltar=None if versao.data_fim else VersaoService.ficha_para_voltar(current_user.id),
        excluir_url=url_for('aluno.versao_excluir', versao_id=versao.id),
        novo_exercicio_url=url_for('aluno.novo_exercicio'),
        catalogo_url=url_for('aluno.catalogo_cards'),
        reordenar_url=url_for('api.api_reordenar_exercicios'),
        **acoes,
    )


@aluno_bp.route('/catalogo-exercicios/cards')
@login_required
def catalogo_cards():
    """Cartões do catálogo para o modal "Editar treino" (ficha ativa e
    detalhe de versão). Vem à parte porque são ~1.350 exercícios: as
    telas abrem sem eles e o navegador busca esta lista em segundo
    plano (static/js/editar-treino-versao.js)."""
    if not current_user.pode_gerenciar_treino_proprio():
        return '', 403  # chamada por fetch: sem redirect/flash
    return responder_com_etag(
        ('etv', versao_dos_templates('aluno/_etv_cards.html', 'macros/exercicio_tooltip.html'), current_user.id, ExercicioService.assinatura_do_catalogo(current_user.id)),
        lambda: render_template(
            'aluno/_etv_cards.html',
            exercicios_catalogo=ExercicioService.get_exercicios_completos(user_id=current_user.id, com_registros=False),
            novo_exercicio_url=url_for('aluno.novo_exercicio'),
        ))


@aluno_bp.route('/versao/<int:versao_id>/editar', methods=['POST'])
@login_required
@limiter.limit("30 per hour", key_func=_chave_por_usuario)
def versao_editar_descricao(versao_id):
    """Edita a descrição de uma versão -- só permitido se ainda estiver ativa."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    descricao = request.form.get('descricao', '')
    try:
        VersaoService.editar_descricao_livre(
            versao_id, descricao, user_id=current_user.id, permitir_finalizada=False
        )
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
        logger.exception("Erro inesperado ao editar versão (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.ver_versao', versao_id=versao_id))


@aluno_bp.route('/versao/<int:versao_id>/treino', methods=['POST'])
@login_required
@limiter.limit("60 per hour", key_func=_chave_por_usuario)
def versao_adicionar_treino(versao_id):
    """Adiciona um treino a uma versão -- só permitido se ainda estiver ativa."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    nome_treino = request.form.get('nome_treino', '')
    descricao_treino = request.form.get('descricao_treino')
    # exercicios[]/observacao_<chave>: opcionais -- mesmo esquema de
    # versao_salvar_treino, já que ver_versao.html agora reaproveita o
    # mesmo modal (modalExercicios) tanto pra adicionar quanto editar.
    exercicios_raw = request.form.getlist('exercicios[]')
    observacoes = {
        chave: request.form.get(f'observacao_{chave}', '').strip()[:60]
        for chave in exercicios_raw if chave and chave.strip()
    }
    try:
        metas = parse_meta_form(request.form, [c for c in exercicios_raw if c and c.strip()])  # T4
        VersaoService.adicionar_treino_livre(
            versao_id, nome_treino, descricao_treino,
            user_id=current_user.id, permitir_finalizada=False,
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
        logger.exception("Erro inesperado ao adicionar treino (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.ver_versao', versao_id=versao_id))


@aluno_bp.route('/versao/<int:versao_id>/treino/<int:treino_versao_id>', methods=['POST'])
@login_required
@limiter.limit("120 per hour", key_func=_chave_por_usuario)
def versao_salvar_treino(versao_id, treino_versao_id):
    """Salva nome/descrição/exercícios de um treino -- só permitido se a versão ainda estiver ativa."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    nome_treino = request.form.get('nome_treino', '')
    descricao_treino = request.form.get('descricao_treino')
    exercicios_raw = request.form.getlist('exercicios[]')
    observacoes = {
        chave: request.form.get(f'observacao_{chave}', '').strip()[:60]
        for chave in exercicios_raw if chave and chave.strip()
    }

    # Nomes ANTES de salvar -- usados só pra montar um diff legível na
    # notificação pro professor (ver NotificacaoService.montar_diff_exercicios).
    # Best effort: se falhar por qualquer motivo, segue sem o diff.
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
            exercicios_raw, user_id=current_user.id, observacoes=observacoes, metas=metas,
            permitir_finalizada=False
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
        logger.exception("Erro inesperado ao salvar treino (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.ver_versao', versao_id=versao_id))


@aluno_bp.route('/versao/<int:versao_id>/treino/<int:treino_versao_id>/remover', methods=['POST'])
@login_required
@limiter.limit("60 per hour", key_func=_chave_por_usuario)
def versao_remover_treino(versao_id, treino_versao_id):
    """Remove um treino de uma versão -- só permitido se ainda estiver ativa
    (e bloqueado pelo service se já houver histórico de registro para esse treino)."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    try:
        VersaoService.remover_treino_livre(
            versao_id, treino_versao_id, user_id=current_user.id, permitir_finalizada=False
        )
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
        logger.exception("Erro inesperado ao remover treino (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.ver_versao', versao_id=versao_id))


@aluno_bp.route('/versao/<int:versao_id>/finalizar', methods=['POST'])
@login_required
@limiter.limit("10 per hour", key_func=_chave_por_usuario)
def versao_finalizar(versao_id):
    """Finaliza a versão ativa (mesma regra de negócio de cadastrar_treinos_finalizar)."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    try:
        versao = VersaoService.finalizar_livre(versao_id, user_id=current_user.id)
        flash(f'Ficha {versao.numero_versao} finalizada!', 'success')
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
        logger.exception("Erro inesperado ao finalizar versão (histórico)")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.ver_versao', versao_id=versao_id))


@aluno_bp.route('/versao/<int:versao_id>/clonar', methods=['POST'])
@login_required
@limiter.limit("10 per hour", key_func=_chave_por_usuario)
def versao_clonar(versao_id):
    """Cria uma nova versão ativa copiando a estrutura de treinos desta versão."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    try:
        trocar, anterior = ficha_a_trocar()
        nova_versao = VersaoService.clonar_versao(versao_id, user_id=current_user.id, trocar=trocar)
        flash(f'Ficha clonada como v{nova_versao.numero_versao}!', 'success')
        avisar_troca_de_ficha(anterior, nova_versao)
        return redirect(url_for('aluno.ver_versao', versao_id=nova_versao.id))
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao clonar versão")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.ver_versao', versao_id=versao_id))


@aluno_bp.route('/versao/<int:versao_id>/voltar', methods=['POST'])
@login_required
@limiter.limit("20 per hour", key_func=_chave_por_usuario)
def versao_voltar(versao_id):
    """Desfaz a troca de ficha: reativa a anterior, sem criar cópia."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    try:
        versao = VersaoService.voltar_para_ficha(versao_id, user_id=current_user.id)
        flash(f'Pronto! "{versao.descricao}" voltou a ser sua ficha.', 'success')
        NotificacaoService.notificar_professor(
            current_user,
            tipo='versao_editada',
            titulo='Aluno voltou para a ficha anterior',
            mensagem=f'{current_user.nome_completo or current_user.username} voltou para a ficha '
                     f'"{versao.descricao[:60]}".',
            url=url_for('professor.ver_versao_aluno', aluno_id=current_user.id, versao_id=versao.id),
            chave_agrupamento=f'versao_voltar:{versao.id}',
        )
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao voltar para a ficha anterior")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.cadastrar_treinos'))


@aluno_bp.route('/versao/<int:versao_id>/excluir', methods=['POST'])
@login_required
@limiter.limit("10 per hour", key_func=_chave_por_usuario)
def versao_excluir(versao_id):
    """Exclui uma versão finalizada sem histórico de registro."""
    if not current_user.pode_gerenciar_treino_proprio():
        return _acesso_negado()

    try:
        versao_obj = VersaoGlobal.query.filter_by(id=versao_id, user_id=current_user.id).first()
        numero_versao = versao_obj.numero_versao if versao_obj else None
        VersaoService.excluir_versao(versao_id, user_id=current_user.id)
        flash('Ficha excluída com sucesso!', 'success')
        NotificacaoService.notificar_professor(
            current_user,
            tipo='versao_excluida',
            titulo='Aluno excluiu uma ficha',
            mensagem=(
                f'{current_user.nome_completo or current_user.username} excluiu a ficha '
                f'{numero_versao}.' if numero_versao else
                f'{current_user.nome_completo or current_user.username} excluiu uma ficha de treino.'
            ),
            url=url_for('professor.versoes_aluno', aluno_id=current_user.id),
        )
        return redirect(url_for('aluno.versoes'))
    except ValueError as e:
        flash(str(e), 'danger')
    except Exception:
        logger.exception("Erro inesperado ao excluir versão")
        flash('Não foi possível concluir a operação.', 'danger')
    return redirect(url_for('aluno.ver_versao', versao_id=versao_id))

# ------------------------------------------------------------------
# Ficha sugerida pelo professor (lote 4: "Enviar como sugestão")
# ------------------------------------------------------------------

@aluno_bp.route('/ficha-sugerida/<int:envio_id>')
@login_required
def ficha_sugerida(envio_id):
    """Prévia da ficha que o professor sugeriu, com Aceitar / Manter a atual."""
    from services.ficha_lote_service import FichaLoteService
    envio = FichaLoteService.sugestao_do_aluno(envio_id, current_user.id)
    if not envio:
        flash('Sugestão não encontrada.', 'warning')
        return redirect(url_for('aluno.dashboard'))
    return render_template('aluno/ficha_sugerida.html', envio=envio,
                           treinos=FichaLoteService.previa(envio),
                           ativa=VersaoService.get_ativa(user_id=current_user.id))


@aluno_bp.route('/ficha-sugerida/<int:envio_id>/responder', methods=['POST'])
@login_required
@limiter.limit("20 per hour", key_func=_chave_por_usuario)
def responder_ficha_sugerida(envio_id):
    from services.ficha_lote_service import FichaLoteService
    aceitar = request.form.get('resposta') == 'aceitar'
    try:
        nova = FichaLoteService.responder_sugestao(envio_id, current_user, aceitar)
    except ValueError as e:
        motivo = str(e)   # em minúscula: também é gravado como motivo do envio
        flash(motivo[:1].upper() + motivo[1:], 'warning')
        return redirect(url_for('aluno.dashboard'))
    except Exception:
        logger.exception(f'Erro ao responder a sugestão {envio_id}')
        flash('Não foi possível concluir. Tente de novo.', 'danger')
        return redirect(url_for('aluno.ficha_sugerida', envio_id=envio_id))
    if nova:
        flash(f'Pronto! "{nova.descricao}" agora é a sua ficha.', 'success')
        return redirect(url_for('aluno.ver_versao', versao_id=nova.id))
    flash('Combinado, você continua com a ficha atual. Seu professor foi avisado.', 'info')
    return redirect(url_for('aluno.dashboard'))

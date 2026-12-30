from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user
from datetime import datetime
from services.versao_service import VersaoService
from services.exercicio_service import ExercicioService
from services.registro_service import RegistroService
from services.notificacao_service import NotificacaoService
from services.cardio import MODO_TEMPO, cardio_inicial, formatar_duracao, ler_cardio_do_formulario, opcoes_tipo_cardio, erro_cardio_do_formulario
from utils.date_utils import data_para_periodo, data_para_semana, validar_data
from utils.format_utils import data_atual_iso, _agora_brasil
from utils.resposta_etag import responder_com_etag, versao_dos_templates
from utils.validators import SERIES_TREINO_MAX, ler_carga_e_reps, ler_numero
import logging

register_bp = Blueprint('register', __name__)
logger = logging.getLogger(__name__)


def _versao_finalizada_para(versao, data_obj):
    """True se a versão já foi finalizada e `data_obj` cai NO dia da
    finalização ou depois dele.

    VersaoService.get_ativa_por_data compara `data_fim >= data`, então uma
    versão finalizada hoje ainda "casa" com a data de hoje e a tela de
    registro continuava oferecendo treinos/exercícios como se ela
    estivesse ativa. Aqui o dia da finalização já conta como encerrado:
    não dá pra COMEÇAR um registro novo a partir dele. Datas anteriores à
    finalização continuam aceitas (lançamento retroativo dentro do
    período da versão). Editar o que já foi registrado, pelo calendário,
    é liberado em salvar_registro (ver _versao_da_sessao_editada).
    """
    return (
        versao is not None
        and versao.data_fim is not None
        and data_obj >= versao.data_fim
    )


def _versao_da_sessao_editada(veio_do_calendario, data_original, treino_id):
    """Ficha da sessão que o POST está editando (pelo modal do calendário),
    ou None se não é edição de uma sessão JÁ registrada: precisa vir com
    data_original e existirem registros desse treino naquela data.

    Só o campo data_original não basta: sem checar que a sessão existe, ele
    serviria de atalho para registrar treino novo numa versão finalizada.
    """
    if not veio_do_calendario:
        return None
    data_ok, data_original_obj = validar_data(data_original)
    if not data_ok:
        return None
    return VersaoService.get_da_sessao(treino_id, data_original_obj)


def _msg_versao_finalizada(versao):
    return (
        f"A ficha {versao.numero_versao} foi finalizada em "
        f"{versao.data_fim.strftime('%d/%m/%Y')}"
    )

def _cardios_fora_da_ficha(exercicios, registros_map, chaves_oficiais):
    """Cardio já salvo neste dia em exercício FORA da ficha (tipo trocado no
    combo da linha, ou cardio avulso do "+ Cardio"). Diferente dos avulsos
    de força, ele volta na tela ao reabrir o dia -- senão um novo "Salvar"
    (que substitui a sessão inteira) apagaria esse cardio sem aviso.

    1) Linha de cardio da ficha sem registro próprio fica com o primeiro
       desses registros (mesma regra do editar pelo calendário) -- o combo
       já abre no tipo salvo (ex.cardio_tipo_salvo).
    2) O que sobrar volta como lista para o JS recriar linhas avulsas.
    """
    extras = []
    for chave, reg in registros_map.items():
        if chave in chaves_oficiais or not reg.series:
            continue
        serie = reg.series[0]
        if serie.duracao_segundos is None:
            continue
        ex_reg = reg.exercicio or reg.exercicio_base
        extras.append((chave, ex_reg.nome if ex_reg else 'Cardio', reg, serie))

    for ex in exercicios:
        chave_ex = f"{ex.prefixo}{ex.id}"
        if ex.modo_registro != MODO_TEMPO or chave_ex in registros_map or not extras:
            continue
        chave, nome, reg, _serie = extras.pop(0)
        registros_map[chave_ex] = reg
        ex.cardio_tipo_salvo = chave
        ex.cardio_tipo_nome = nome

    return [
        {
            'tipo': chave,
            'nome': nome,
            'duracao_min': round(serie.duracao_segundos / 60, 2),
            'duracao_txt': formatar_duracao(serie.duracao_segundos),
            'distancia_km': float(serie.distancia_km) if serie.distancia_km is not None else None,
            'intensidade': serie.intensidade or '',
        }
        for chave, nome, _reg, serie in extras
    ]


def _mapa_registros(registros):
    """Registros do dia indexados pela chave prefixada do exercício
    ("u_5"/"b_5"): exercicios_usuario e exercicios_sistema têm sequências
    de ID independentes, então o ID puro colidiria entre as duas tabelas."""
    mapa = {}
    for r in registros:
        if r.exercicio_usuario_id is not None:
            mapa[f"u_{r.exercicio_usuario_id}"] = r
        elif r.exercicio_base_id is not None:
            mapa[f"b_{r.exercicio_base_id}"] = r
    return mapa


@register_bp.route("/catalogo-avulso", methods=["GET"])
@login_required
def catalogo_avulso():
    """Lista do "+ Exercício" (catálogo completo: próprios + globais),
    buscada pelo modal só quando ele abre. Antes vinha embutida em toda
    tela de registro (~900 KB de HTML, ~1.350 itens) mesmo sem ninguém
    tocar no botão."""
    return responder_com_etag(
        ('avulso', versao_dos_templates('register/_avulso_lista.html'), current_user.id, ExercicioService.assinatura_do_catalogo(current_user.id)),
        lambda: render_template(
            "register/_avulso_lista.html",
            exercicios_catalogo=ExercicioService.get_exercicios_completos(user_id=current_user.id, com_registros=False),
        ))


@register_bp.route("/linha-avulsa", methods=["GET"])
@login_required
def linha_avulsa():
    """Card de UM exercício avulso, para o "+ Exercício" inserir na lista
    sem recarregar a página (antes recarregava com ?avulso=<chave>, e no
    modo treino parecia que o app fechava e abria de novo). Mesmas regras
    da página: versão ativa na data, treino dessa versão e exercício do
    próprio usuário ou do catálogo (buscar_por_chaves)."""
    data_valida, data_obj = validar_data(request.args.get("data") or data_atual_iso())
    if not data_valida:
        return "", 400
    treino_id = request.args.get("treino", "")
    chave = request.args.get("chave", "")

    versao_ativa = VersaoService.get_ativa_por_data(data_obj)
    if not versao_ativa or _versao_finalizada_para(versao_ativa, data_obj):
        return "", 404
    treinos = VersaoService.get_treinos_para_registro(versao_ativa.id)
    if not any(str(t["id"]) == str(treino_id) for t in treinos):
        return "", 404

    ex = ExercicioService.buscar_por_chaves([chave], current_user.id).get(chave)
    if ex is None:
        return "", 404

    registros = RegistroService.get_by_data(treino_id=treino_id, versao_id=versao_ativa.id, data=data_obj)
    historico_series = ExercicioService.get_ultima_sessao_series_em_lote([ex], versao_id=versao_ativa.id)
    return render_template(
        "register/_linha_exercicio.html",
        ex=ex,
        registros=_mapa_registros(registros),
        historico_series=historico_series,
        historico_melhor=ExercicioService.get_melhor_sessao_series_em_lote([ex], antes_de=data_obj),
        recordes=ExercicioService.get_recordes_em_lote([ex]),
        opcoes_cardio=opcoes_tipo_cardio(),
    )


def _anotar_sugestao_treino(treinos, user_id, data_obj):
    """R1: marca em cada treino da ficha quando foi feito por último e qual
    é o sugerido para hoje -- o seguinte ao último feito, na ordem dos
    códigos (A, B, C, volta ao A). Nunca feito nenhum: sugere o primeiro.
    Considera sessões até a data escolhida (inclusive): quem já fez o A
    hoje vê o B sugerido e o A marcado como "hoje". Só anota; a escolha
    continua livre."""
    if not treinos:
        return treinos
    from datetime import timedelta
    from sqlalchemy import func
    from models import RegistroTreino, db

    ids = [t['id'] for t in treinos]
    limite = datetime.combine(data_obj + timedelta(days=1), datetime.min.time())
    linhas = (
        db.session.query(RegistroTreino.treino_versao_id, RegistroTreino.data_registro,
                         func.max(RegistroTreino.created_at))
        .filter(RegistroTreino.user_id == user_id,
                RegistroTreino.treino_versao_id.in_(ids),
                RegistroTreino.data_registro < limite)
        .group_by(RegistroTreino.treino_versao_id, RegistroTreino.data_registro)
        .all()
    )
    # por treino: (dia da sessão mais recente, hora em que foi registrada)
    ultimos = {}
    for treino_id, quando, criado in linhas:
        chave = (quando.date(), criado.timestamp() if criado else -1.0)
        if treino_id not in ultimos or chave > ultimos[treino_id]:
            ultimos[treino_id] = chave

    idx_ultimo, chave_ultimo = None, None
    for i, t in enumerate(treinos):
        chave = ultimos.get(t['id'])
        t['sugerido'] = False
        t['ultimo_texto'] = None
        if chave is None:
            continue
        dias = (data_obj - chave[0]).days
        t['ultimo_texto'] = 'hoje' if dias <= 0 else ('ontem' if dias == 1 else f'há {dias} dias')
        # o mais recente; dois no mesmo dia: o registrado por último (sem
        # hora de registro, o de código maior)
        if chave_ultimo is None or chave >= chave_ultimo:
            idx_ultimo, chave_ultimo = i, chave

    proximo = 0 if idx_ultimo is None else (idx_ultimo + 1) % len(treinos)
    if len(treinos) > 1 or idx_ultimo is None:
        treinos[proximo]['sugerido'] = True
    return treinos


@register_bp.route("/registrar-treino", methods=["GET"])
@login_required
def registrar_treino():
    """
    Página de registro de treino - Nova versão com seleção por data
    Agora os treinos são filtrados pela versão ativa na data selecionada
    """
    data_selecionada_str = request.args.get("data") or data_atual_iso()
    treino_selecionado = request.args.get("treino")
    
    exercicios = []
    registros_map = {}
    historico_series = {}
    historico_melhor = {}
    recordes = {}
    treino_ja_registrado = False
    tempo_salvo = 0
    versao_info = None
    erro_versao = None
    treinos_disponiveis = []
    cardios_salvos = []
    extras_salvos = []
    
    # Validar a data e converter para objeto date
    data_valida, data_obj = validar_data(data_selecionada_str)
    if not data_valida:
        flash(data_obj, "danger")
        data_obj = _agora_brasil().date()
        data_selecionada_str = data_obj.strftime("%Y-%m-%d")
    else:
        data_obj = data_obj
    
    # Buscar versão ativa na data
    versao_ativa = VersaoService.get_ativa_por_data(data_obj)
    
    if _versao_finalizada_para(versao_ativa, data_obj):
        erro_versao = _msg_versao_finalizada(versao_ativa)
        logger.warning(
            f"Tentativa de registro na versão finalizada {versao_ativa.id} para data {data_obj}"
        )
        versao_ativa = None
    elif not versao_ativa:
        erro_versao = f"Não há ficha ativa para {data_obj.strftime('%d/%m/%Y')}"
        logger.warning(f"Tentativa de registro sem versão ativa para data {data_obj}")
    else:
        # Buscar treinos disponíveis nesta versão
        treinos_disponiveis = _anotar_sugestao_treino(
            VersaoService.get_treinos_para_registro(versao_ativa.id), current_user.id, data_obj)
        
        versao_info = {
            'id': versao_ativa.id,
            'numero': versao_ativa.numero_versao,
            'descricao': versao_ativa.descricao,
            'divisao': versao_ativa.divisao
        }
        
        # Se um treino foi selecionado, carregar seus exercícios
        if treino_selecionado:
            # Verificar se o treino selecionado está na versão ativa
            treino_valido = False
            treino_codigo = None
            for t in treinos_disponiveis:
                if str(t['id']) == str(treino_selecionado):
                    treino_valido = True
                    treino_codigo = t['codigo']  # ← PEGA O CÓDIGO (A, B, C...)
                    break
            
            if not treino_valido:
                flash("Treino não encontrado na ficha ativa para esta data!", "warning")
                treino_selecionado = None
            else:
                # Buscar exercícios do treino nesta versão usando o CÓDIGO
                exercicios = VersaoService.get_exercicios(versao_ativa.id, treino_codigo)
                for ex in exercicios:
                    ex.avulso = False
                
                logger.info(f"Buscando exercícios para versão {versao_ativa.id}, treino {treino_codigo}")
                logger.info(f"Encontrados {len(exercicios)} exercícios")
                
                # Buscar registros existentes para esta data
                registros = RegistroService.get_by_data(
                    treino_id=treino_selecionado,  # ← USA ID (correto para registros)
                    versao_id=versao_ativa.id,
                    data=data_obj
                )
                # ⚠️ Chave prefixada (ex: "u_5", "b_5") em vez do ID puro: exercicios_usuario
                # e exercicios_base têm sequências de ID independentes, então o mesmo número
                # pode existir nas duas tabelas — usar só o ID causava colisão entre exercícios
                # diferentes (dados de um "vazando"/sobrescrevendo o outro).
                registros_map = _mapa_registros(registros)
                # Treino já registrado nesta data: a tela pergunta se é para
                # editar e abre com o tempo salvo, parado (ver o pré-início).
                treino_ja_registrado = bool(registros_map)
                tempo_salvo = max(
                    (s.tempo_treino or 0 for r in registros for s in (r.series or [])),
                    default=0,
                )

                # Exercícios AVULSOS: lançados nesta sessão específica (ver
                # Exercícios AVULSOS: lançados só nesta sessão específica
                # (ver botão "Adicionar exercício" / ExercicioService.
                # buscar_por_chaves), sem fazer parte da lista oficial do
                # treino. Entram os de ?avulso=u_5 na URL (o botão manda pra
                # lá) e, desde 30/12/2026, os já salvos NESTE dia: quem
                # reabre o treino vê tudo o que fez. Em outro dia não
                # aparecem. extras_salvos vai no formulário para o servidor
                # saber que a tela mostrou -- se a pessoa tirar, sai mesmo.
                chaves_oficiais = {f"{ex.prefixo}{ex.id}" for ex in exercicios}
                cardios_salvos = _cardios_fora_da_ficha(exercicios, registros_map, chaves_oficiais)
                salvos_fora = [
                    chave for chave, reg in registros_map.items()
                    if chave not in chaves_oficiais and reg.series and not reg.series[0].eh_cardio
                ]
                # dict em vez de set: mantém a ordem, sem repetir
                chaves_avulsas = [
                    chave for chave in dict.fromkeys(salvos_fora + request.args.getlist("avulso"))
                    if chave not in chaves_oficiais
                ]
                if chaves_avulsas:
                    avulsos_map = ExercicioService.buscar_por_chaves(chaves_avulsas, current_user.id)
                    exercicios = exercicios + [avulsos_map[c] for c in chaves_avulsas if c in avulsos_map]
                    # O que mudou de carga para tempo abre vazio: não conta como mostrado.
                    extras_salvos = [c for c in salvos_fora
                                     if c in avulsos_map and avulsos_map[c].modo_registro != MODO_TEMPO]
                
                # Buscar histórico da ÚLTIMA sessão completa (carga, reps E
                # número real de séries -- não uma janela fixa que pode
                # misturar sessões diferentes, ver get_ultima_sessao_series).
                # Em lote: antes, 1 chamada (2 queries) por exercício —
                # medido em 26 queries pra 8 exercícios. Agora 1 chamada
                # pra todos de uma vez.
                historico_series = ExercicioService.get_ultima_sessao_series_em_lote(
                    exercicios,
                    versao_id=versao_ativa.id
                )
                # Opção "Melhor treino" do pré-início: melhor sessão de cada
                # exercício (a tela aplica no lugar da última ao iniciar).
                historico_melhor = ExercicioService.get_melhor_sessao_series_em_lote(
                    exercicios, antes_de=data_obj)
                # Recordes de todo o histórico: aviso de valor digitado
                # errado (static/js/modules/valor-suspeito.js).
                recordes = ExercicioService.get_recordes_em_lote(exercicios)

                # O catálogo do "+ Exercício" não vem mais aqui: o modal
                # busca a lista quando abre (catalogo_avulso, abaixo).
    
    opcoes_cardio = opcoes_tipo_cardio() if treino_selecionado else []
    return render_template(
        "register/registrar_treino.html",
        treinos_disponiveis=treinos_disponiveis,
        treino_selecionado=treino_selecionado,
        data_selecionada=data_obj,  # ← AGORA É OBJETO DATE
        data_selecionada_str=data_selecionada_str,  # ← STRING PARA INPUT
        exercicios=exercicios,
        registros=registros_map,
        historico_series=historico_series,
        historico_melhor=historico_melhor,
        recordes=recordes,
        treino_ja_registrado=treino_ja_registrado,
        tempo_salvo=tempo_salvo,
        eh_hoje=(data_obj == _agora_brasil().date()),
        versao_info=versao_info,
        erro_versao=erro_versao,
        # Combo "tipo de cardio" e modal "Cardio" (services/cardio.py).
        opcoes_cardio=opcoes_cardio,
        # Linha nova do "+ Cardio" já vem preenchida (último cardio ou padrão).
        cardio_inicial=cardio_inicial(current_user.id, opcoes_cardio) if opcoes_cardio else None,
        cardios_salvos=cardios_salvos,
        extras_salvos=extras_salvos,
    )


@register_bp.route("/registrar-treino", methods=["POST"])
@login_required
def salvar_registro():
    """
    Salva o treino do dia
    """
    treino_id = request.form.get("treino")
    data_registro = request.form.get("data")
    # Presente só quando o formulário vem do modal de edição do calendário
    # (ver templates/calendar/calendario.html) -- é a data com que a sessão
    # já estava salva antes da edição, usada abaixo para descartar a sessão
    # antiga caso o usuário tenha mudado a data. Também é o sinal de que
    # "salvar" deve devolver a pessoa pro calendário (ver _redirect_apos_salvar
    # logo abaixo), em vez do fluxo normal de registro.
    data_original = request.form.get("data_original")
    veio_do_calendario = bool(data_original)

    # Treino reenviado pela fila offline (static/js/modules/fila-offline.js):
    # o campo diz quem registrou. Se quem está logado agora for outra
    # pessoa (aparelho compartilhado), não salva na conta errada.
    dono_fila_offline = request.form.get("fila_offline_user_id")
    if dono_fila_offline and dono_fila_offline != str(current_user.id):
        logger.warning(
            "Fila offline: treino do usuário %s recusado na sessão do usuário %s",
            dono_fila_offline, current_user.id,
        )
        flash("Este treino foi registrado por outra conta neste aparelho e não foi salvo.", "danger")
        return redirect(url_for("register.registrar_treino"))

    def _redirect_apos_salvar(sucesso, data_para_exibir=None):
        """
        Pra onde ir depois de tentar salvar -- sucesso ou erro. Quando o
        formulário veio do modal de edição do calendário, sempre volta pra
        lá (?data=... reaproveita o deep-link que a página já tem pra
        abrir o evento daquele dia, ver dataParaAbrirAutomaticamente em
        calendario.html) em vez do fluxo normal de registro (tela de
        registrar treino / dashboard).
        """
        if veio_do_calendario:
            data_alvo = data_para_exibir or data_original
            return redirect(url_for("calendar.calendario", data=data_alvo))
        if sucesso:
            return redirect(url_for("main.index"))
        return redirect(url_for("register.registrar_treino",
                                 treino=treino_id,
                                 data=data_registro))

    # Tempo total do treino (cronômetro do topo), em segundos
    tempo_treino_raw = request.form.get("tempo_treino")
    try:
        tempo_treino = int(float(tempo_treino_raw)) if tempo_treino_raw else None
        if tempo_treino is not None and tempo_treino < 0:
            tempo_treino = None
    except (ValueError, TypeError, OverflowError):
        tempo_treino = None
    
    # Validações básicas
    if not treino_id or not data_registro:
        flash("Treino e data são obrigatórios", "danger")
        return _redirect_apos_salvar(sucesso=False)
    
    # Validar data
    data_valida, data_obj = validar_data(data_registro)
    if not data_valida:
        flash(data_obj, "danger")
        return _redirect_apos_salvar(sucesso=False)
    
    # Descobrir versão ativa na data. Editando uma sessão que já existe, vale
    # a ficha DELA enquanto a data couber no período dessa ficha: se a ficha
    # foi trocada no mesmo dia, a ativa da data já é outra.
    versao_da_sessao = _versao_da_sessao_editada(veio_do_calendario, data_original, treino_id)
    if versao_da_sessao is not None and versao_da_sessao.data_inicio <= data_obj \
            and (versao_da_sessao.data_fim is None or data_obj <= versao_da_sessao.data_fim):
        versao_ativa = versao_da_sessao
    else:
        versao_ativa = VersaoService.get_ativa_por_data(data_obj)
        if not veio_do_calendario:
            # Ficha trocada com o treino em andamento (o professor usou
            # "Substituir agora") ou esperando internet para enviar: o que foi
            # feito é da ficha antiga. Sem isto, Salvar perdia o treino.
            trocada = VersaoService.get_trocada_no_dia(treino_id, data_obj)
            if trocada is not None and versao_ativa is not None and versao_ativa.id != trocada.id:
                versao_ativa = versao_da_sessao = trocada
    
    if not versao_ativa:
        flash(f"Não há ficha ativa para {data_obj.strftime('%d/%m/%Y')}", "danger")
        return _redirect_apos_salvar(sucesso=False, data_para_exibir=data_obj.isoformat())
    
    # Versão finalizada bloqueia só o registro NOVO. Editar pelo calendário
    # uma sessão que já existe (mesmo treino, mesma versão, na data
    # original) é sempre permitido, inclusive no dia da finalização.
    if versao_da_sessao is None \
            and _versao_finalizada_para(versao_ativa, data_obj):
        flash(f"{_msg_versao_finalizada(versao_ativa)}. Cadastre uma nova ficha para registrar treinos.", "danger")
        return _redirect_apos_salvar(sucesso=False, data_para_exibir=data_obj.isoformat())
    
    # Verificar se o treino pertence à versão ativa
    treinos_disponiveis = VersaoService.get_treinos_para_registro(versao_ativa.id)
    treino_valido = False
    treino_codigo = None
    treino_nome = None
    for t in treinos_disponiveis:
        if str(t['id']) == str(treino_id):
            treino_valido = True
            treino_codigo = t['codigo']
            treino_nome = t['nome']
            break
    
    if not treino_valido:
        flash("Treino não encontrado na ficha ativa!", "danger")
        return _redirect_apos_salvar(sucesso=False, data_para_exibir=data_obj.isoformat())
    
    # Calcular período e semana a partir da data
    periodo = data_para_periodo(data_obj)
    semana = data_para_semana(data_obj)
    
    # Buscar exercícios do treino nesta versão usando o CÓDIGO
    exercicios = VersaoService.get_exercicios(versao_ativa.id, treino_codigo)

    # Valor preenchido que não serve (ex.: "3o", 99999 kg, tempo de 99 h):
    # recusa o treino inteiro com o motivo e não toca no que já estava
    # salvo. Antes o exercício era descartado em silêncio, com mensagem de
    # sucesso -- e, numa edição, isso apagava o que estava gravado.
    erros = []

    def _extrair_cardio(chave, tipo, exercicio_id, nome='Cardio'):
        """Linha de CARDIO (exercício com modo_registro='tempo'): tempo,
        distância e intensidade em vez de carga/repetições. Se o combo
        "tipo de cardio" da linha (cardio_tipo_<chave>) apontar para outro
        exercício de cardio (ex.: trocou Esteira por Bike), grava nele."""
        erro = erro_cardio_do_formulario(request.form, chave)
        if erro:
            erros.append(f'{nome}: {erro}')
            return None
        cardio = ler_cardio_do_formulario(request.form, chave)
        if not cardio:
            return None
        chave_tipo = (request.form.get(f"cardio_tipo_{chave}") or '').strip()
        if chave_tipo and chave_tipo != f"{'u_' if tipo == 'usuario' else 'b_'}{exercicio_id}":
            escolhido = ExercicioService.buscar_por_chaves([chave_tipo], current_user.id).get(chave_tipo)
            if escolhido is None or getattr(escolhido, 'modo_registro', None) != MODO_TEMPO:
                return None
            tipo, exercicio_id = escolhido.tipo, escolhido.id
        return {
            'cardio': True,
            'carga': None,
            'repeticoes': None,
            'num_series': 1,
            'tipo': tipo,
            'exercicio_id': exercicio_id,
            'data_registro': data_obj,
            **cardio,
        }

    def _extrair_dados_exercicio(chave, tipo, exercicio_id, modo_registro=None, nome='Exercício'):
        """Lê carga/repetições/séries (uniforme ou individual por série) de
        um único exercício do formulário, pelo prefixo da chave ("u_5",
        "b_12"). Mesma lógica tanto pros exercícios oficiais do treino
        quanto pros avulsos (ver avulso_exercicios[] mais abaixo) -- só
        muda de onde vem o (tipo, exercicio_id). Cardio: _extrair_cardio."""
        if modo_registro == MODO_TEMPO:
            return _extrair_cardio(chave, tipo, exercicio_id, nome)
        carga = request.form.get(f"carga_{chave}")
        reps = request.form.get(f"reps_{chave}")
        if not (carga and reps and carga.strip() and reps.strip()):
            return None
        carga_float, reps_int, erro = ler_carga_e_reps(carga, reps)
        if erro:
            erros.append(f'{nome}: {erro}')
            return None
        if reps_int == 0:
            return None  # 0 repetições = não fez (o calendário manda 0/0/0)
        num_series = ler_numero(request.form.get(f"num_series_{chave}", 3))
        if num_series is None or num_series != int(num_series) or not 1 <= num_series <= SERIES_TREINO_MAX:
            erros.append(f'{nome}: escolha de 1 a {SERIES_TREINO_MAX} séries')
            return None
        num_series = int(num_series)

        dado = {
            'carga': carga_float,
            'repeticoes': reps_int,
            'num_series': num_series,
            'tipo': tipo,
            'exercicio_id': exercicio_id,
            'data_registro': data_obj
        }

        # Séries com valores individuais (lançadas pela tabela de séries da
        # tela de registro): cada uma com sua carga e repetições, em vez do
        # mesmo valor `num_series` vezes. Campo vazio herda o do card.
        if request.form.get(f"modo_series_{chave}") == "individual":
            series_individuais = []
            for i in range(1, num_series + 1):
                carga_serie = (request.form.get(f"carga_{chave}_{i}") or '').strip() or carga_float
                reps_serie = (request.form.get(f"reps_{chave}_{i}") or '').strip() or reps_int
                c, r, erro = ler_carga_e_reps(carga_serie, reps_serie)
                if erro:
                    erros.append(f'{nome}, série {i}: {erro}')
                    return None
                series_individuais.append({'carga': c, 'repeticoes': r})
            dado['series_individuais'] = series_individuais

        return dado

    # Processar dados dos exercícios
    dados_exercicios = {}
    
    for ex in exercicios:
        chave = f"{ex.prefixo}{ex.id}"  # ex: "u_5" ou "b_5" — evita colisão entre as duas tabelas
        dado = _extrair_dados_exercicio(chave, ex.tipo, ex.id, getattr(ex, 'modo_registro', None), ex.nome)
        if dado:
            dados_exercicios[chave] = dado

    # Exercícios AVULSOS: lançados só nesta sessão (botão "Adicionar
    # exercício" na tela de registro, ver .btn-adicionar-exercicio-avulso),
    # sem fazer parte da lista oficial do treino (nunca tocam
    # VersaoExercicio). O formulário manda uma chave por avulso em
    # avulso_exercicios[] -- os campos carga_/reps_/num_series_/
    # modo_series_ seguem exatamente a mesma convenção dos oficiais.
    # IDOR: chave "u_*" só é aceita se o exercício realmente pertencer a
    # este usuário -- sem isso, dava pra registrar um treino apontando pro
    # exercício customizado de qualquer outra pessoa só sabendo o ID.
    chaves_avulsas_form = request.form.getlist("avulso_exercicios[]")
    if chaves_avulsas_form:
        avulsos_validos = ExercicioService.buscar_por_chaves(chaves_avulsas_form, current_user.id)
        for chave in chaves_avulsas_form:
            ex_avulso = avulsos_validos.get(chave)
            if not ex_avulso:
                continue  # chave inexistente, ou "u_*" que não pertence a este usuário
            dado = _extrair_dados_exercicio(chave, ex_avulso.tipo, ex_avulso.id,
                                            getattr(ex_avulso, 'modo_registro', None), ex_avulso.nome)
            if dado:
                dados_exercicios[chave] = dado

    # CARDIO AVULSO: botão "+ Cardio" cria a linha na própria tela (sem
    # recarregar), com chave própria ("cardio1", "cardio2"...) listada em
    # avulso_cardio[]; o exercício vem do combo cardio_tipo_<chave> (sempre
    # um exercício de cardio -- validado em _extrair_cardio). Chave própria
    # permite, ex., a Esteira da ficha E mais uma Esteira avulsa.
    for chave in request.form.getlist("avulso_cardio[]")[:20]:
        if not (chave.startswith('cardio') and chave[6:].isdecimal()):
            continue
        dado = _extrair_cardio(chave, None, None)
        if dado and dado.get('exercicio_id'):
            dados_exercicios[chave] = dado
    
    if erros:
        mais = f' (e mais {len(erros) - 2})' if len(erros) > 2 else ''
        flash(f"Nada foi salvo. Corrija: {'; '.join(erros[:2])}{mais}.", "danger")
        return _redirect_apos_salvar(sucesso=False, data_para_exibir=data_original)

    if dados_exercicios:
        # Se a data foi alterada (edição pelo calendário), a sessão é
        # identificada no banco por período/semana -- valores derivados da
        # data, não pela data em si (ver RegistroService.salvar_registros).
        # Sem isto, mudar a data criaria uma sessão nova na data nova e
        # deixaria a sessão antiga órfã, duplicada, na data de origem.
        # Como treino_id (TreinoVersao) pertence a uma única versão fixa, e
        # o treino já foi validado acima contra a versão ativa da data NOVA,
        # sabemos que versao_ativa.id também é a versão da sessão antiga.
        # Ordem: salva na data nova e SÓ DEPOIS apaga a antiga -- se o
        # salvamento falhar, a sessão original continua lá (antes apagava
        # primeiro, com commit próprio, e uma falha perdia o treino).
        data_original_obj = None
        if data_original and data_original != data_registro:
            data_original_valida, data_original_obj = validar_data(data_original)
            if not data_original_valida:
                data_original_obj = None
            else:
                # O modal do calendário não manda tempo_treino: sem isto, a
                # sessão movida perdia a duração (na data nova não há sessão
                # anterior de onde _resolver_tempo_treino herdar o tempo).
                registros_antigos = RegistroService.get_by_data(treino_id, versao_ativa.id, data_original_obj)
                if registros_antigos and RegistroService.get_by_data(treino_id, versao_ativa.id, data_obj):
                    # Mover por cima apagaria o treino que já está lá.
                    flash(f"Você já tem este treino em {data_obj.strftime('%d/%m/%Y')}. "
                          "Escolha outra data ou exclua o de lá antes de mover.", "danger")
                    return _redirect_apos_salvar(sucesso=False, data_para_exibir=data_original)
                tempo_antigo = max(
                    (s.tempo_treino or 0 for r in registros_antigos for s in (r.series or [])),
                    default=0,
                ) or None
                tempo_treino = RegistroService._resolver_tempo_treino(tempo_treino, tempo_antigo)

        # O que já estava salvo e não aparece na tela continua salvo.
        mantidos = RegistroService.manter_fora_da_tela(
            RegistroService.get_by_data(treino_id, versao_ativa.id, data_original_obj or data_obj),
            dados_exercicios,
            chaves_na_tela=None if veio_do_calendario else
            {f"{ex.prefixo}{ex.id}" for ex in exercicios} | set(chaves_avulsas_form)
            | set(request.form.getlist("extras_mostrados[]")),
        )

        if RegistroService.salvar_registros(
            treino_id=treino_id,
            versao_id=versao_ativa.id,
            periodo=periodo,
            semana=semana,
            dados_exercicios=dados_exercicios,
            tempo_treino=tempo_treino
        ):
            if data_original_obj is not None:
                RegistroService.excluir_por_treino_data(
                    treino_id=treino_id,
                    versao_id=versao_ativa.id,
                    data=data_original_obj,
                )
            logger.info(f"Treino {treino_id} salvo para {data_registro} (versão {versao_ativa.numero_versao})")
            aviso = ''
            if mantidos and veio_do_calendario:
                aviso = ' O registro antigo de exercício que mudou de tipo continua salvo.'
            elif mantidos:
                aviso = (' O exercício extra deste dia continua salvo (para mudar, use o Calendário).' if mantidos == 1
                         else f' Os {mantidos} exercícios extras deste dia continuam salvos (para mudar, use o Calendário).')
            flash(f"✅ Treino salvo para {data_obj.strftime('%d/%m/%Y')}!{aviso}", "success")
            NotificacaoService.notificar_professor(
                current_user,
                tipo='treino_finalizado',
                titulo='Aluno finalizou um treino',
                mensagem=(
                    f'{current_user.nome_completo or current_user.username} finalizou o treino '
                    f'"{treino_nome or treino_codigo}" em {data_obj.strftime("%d/%m/%Y")}.'
                ),
                url=url_for('professor.calendario_aluno', aluno_id=current_user.id, data=data_obj.isoformat()),
                chave_agrupamento=f'registro:{treino_id}:{data_obj.isoformat()}',
            )
            return _redirect_apos_salvar(sucesso=True, data_para_exibir=data_obj.isoformat())
        else:
            flash("❌ Erro ao salvar registros!", "danger")
    else:
        flash("⚠️ Nenhum dado válido para salvar!", "warning")
    
    return _redirect_apos_salvar(sucesso=False, data_para_exibir=data_obj.isoformat())


@register_bp.route("/api/treinos-por-data")
@login_required
def api_treinos_por_data():
    """
    API para buscar treinos disponíveis em uma data específica
    Retorna os treinos da versão ativa na data
    """
    data_str = request.args.get("data")
    
    if not data_str:
        return jsonify({"success": False, "error": "Data não fornecida"}), 400
    
    try:
        data_obj = datetime.strptime(data_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({"success": False, "error": "Data inválida"}), 400

    try:
        versao_ativa = VersaoService.get_ativa_por_data(data_obj)
        
        if not versao_ativa:
            return jsonify({
                "success": False, 
                "error": f"Não há ficha ativa para {data_obj.strftime('%d/%m/%Y')}"
            }), 404

        if _versao_finalizada_para(versao_ativa, data_obj):
            return jsonify({
                "success": False,
                "error": f"{_msg_versao_finalizada(versao_ativa)}. Cadastre uma nova ficha para registrar treinos."
            }), 404
        
        # Buscar treinos disponíveis nesta versão
        treinos_disponiveis = VersaoService.get_treinos_para_registro(versao_ativa.id)
        
        return jsonify({
            "success": True,
            "versao": {
                "id": versao_ativa.id,
                "numero": versao_ativa.numero_versao,
                "descricao": versao_ativa.descricao,
                "divisao": versao_ativa.divisao
            },
            "treinos": treinos_disponiveis
        })
        
    except Exception:
        logger.exception("Erro na API treinos-por-data")
        # CORREÇÃO seção 13 (hardening de segurança): idem -- não
        # devolver str(e) ao cliente.
        return jsonify({"success": False, "error": "Não foi possível concluir a operação."}), 500
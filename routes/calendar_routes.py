from flask import Blueprint, render_template, jsonify, request
from flask_login import login_required, current_user
from services.registro_service import RegistroService
from services.cardio import eh_cardio, formatar_duracao, serie_para_dict, volume_da_serie
from services.treino_service import TreinoService
from utils.decorators import acesso_premium_required
from datetime import datetime, timezone, timedelta
import logging

calendar_bp = Blueprint('calendar', __name__)
logger = logging.getLogger(__name__)

# Cor única para os dias com treino registrado (mesma cor da marca).
# Antes variava por volume (verde/amarelo/laranja/vermelho); simplificado
# para um único indicador, sem precisar de legenda explicando níveis.
COR_TREINO = '#F28C33'

@calendar_bp.route("/calendario")
@login_required
@acesso_premium_required('calendario')
def calendario():
    """Página do calendário de treinos"""
    treinos = TreinoService.get_all()

    # Treinos da versão ativa -- alimentam os filtros (A, B, C...) do
    # gráfico "Acompanhe sua evolução", que antes ficava na página
    # inicial. `treinos` acima traz todas as versões (inclusive as
    # encerradas), o que não serve para filtrar o gráfico.
    treinos_grafico = TreinoService.get_da_versao_ativa()

    # 👇 PASSAR A DATA ATUAL PARA O TEMPLATE
    data_atual = datetime.now(timezone.utc)

    return render_template(
        "calendar/calendario.html",
        treinos=treinos,
        treinos_grafico=treinos_grafico,
        data_atual=data_atual  # 👈 ADICIONADO
    )


@calendar_bp.route("/api/eventos")
@login_required
@acesso_premium_required('calendario')
def api_eventos():
    """API para retornar os eventos do calendário"""
    try:
        from services.base_service import BaseService

        # Parâmetros opcionais de filtro
        ano = request.args.get('ano', type=int)
        mes = request.args.get('mes', type=int)
        aluno_id = request.args.get('aluno_id', type=int)
        # Ano ou mês impossível: sem o filtro, como se não tivesse vindo.
        ano = ano if ano and 2000 <= ano <= 2100 else None
        mes = mes if mes and 1 <= mes <= 12 else None

        # get_target_user_id já valida: se aluno_id não pertencer a este
        # professor (nem for admin), cai de volta para o próprio usuário.
        target_user_id = BaseService.get_target_user_id(aluno_id)

        # Buscar registros do usuário (ou do aluno, se professor consultando).
        # Quando ano/mes são passados, filtra no banco por intervalo de data
        # (usa o índice idx_registro_user_data), em vez de carregar todo o
        # histórico e filtrar em Python. Hoje o frontend do calendário busca
        # tudo de uma vez de propósito (ver comentário em calendario.html:
        # permite navegar entre meses sem nova requisição), então isto não
        # muda o comportamento atual — só evita carregar histórico inteiro
        # quando algum chamador (ex: app mobile futuro, professor filtrando
        # aluno por mês específico) passar ano/mes.
        data_inicio = data_fim_exclusiva = None
        if ano and mes:
            data_inicio = datetime(ano, mes, 1, tzinfo=timezone.utc)
            data_fim_exclusiva = datetime(ano + 1, 1, 1, tzinfo=timezone.utc) if mes == 12 \
                else datetime(ano, mes + 1, 1, tzinfo=timezone.utc)
        elif ano and not mes:
            data_inicio = datetime(ano, 1, 1, tzinfo=timezone.utc)
            data_fim_exclusiva = datetime(ano + 1, 1, 1, tzinfo=timezone.utc)
        # "mes" sem "ano" é ambíguo (mesmo mês em anos diferentes) — mantém
        # comportamento antigo (filtro em Python) só para esse caso raro.

        registros = RegistroService.get_all(
            user_id=target_user_id,
            load_series=True,
            data_inicio=data_inicio,
            data_fim=data_fim_exclusiva,
        )

        # Buscar os treinos do usuário uma única vez (evita repetir a query
        # dentro do loop de registros abaixo — antes TreinoService.get_all()
        # era chamado a cada iteração).
        treinos_por_id = {t.id: t for t in TreinoService.get_all(user_id=target_user_id)}

        # Ordem "oficial" de cada exercício dentro do seu treino (a mesma
        # que a tela de registro usa, ver VersaoService.get_exercicios).
        # Sem isso, os exercícios apareciam na ordem em que o REGISTRO foi
        # inserido no banco -- que fica desatualizada se alguém reordena o
        # treino depois de já ter sessões registradas com a ordem antiga.
        from models import VersaoExercicio
        ordem_exercicio = {}
        if treinos_por_id:
            for ve in VersaoExercicio.query.filter(
                VersaoExercicio.treino_versao_id.in_(treinos_por_id.keys())
            ).all():
                chave = (ve.treino_versao_id, 'u', ve.exercicio_usuario_id) if ve.exercicio_usuario_id \
                    else (ve.treino_versao_id, 'b', ve.exercicio_base_id)
                ordem_exercicio[chave] = ve.ordem

        eventos = []
        volumes_por_dia = {}
        
        for r in registros:
            # Usar data_registro se disponível, senão estimar a partir do período
            if r.data_registro:
                data = r.data_registro.date() if hasattr(r.data_registro, 'date') else r.data_registro
            else:
                # Estimar data a partir do período e semana
                data = _estimar_data(r.periodo, r.semana)
                if not data:
                    continue
            
            # Filtrar por ano/mês se especificado
            if ano and data.year != ano:
                continue
            if mes and data.month != mes:
                continue
            
            # Calcular volume total do treino
            volume_total = 0
            for serie in r.series:
                volume_total += volume_da_serie(serie)
            
            # Agrupar por data
            data_str = data.strftime('%Y-%m-%d')
            if data_str not in volumes_por_dia:
                volumes_por_dia[data_str] = {
                    'data': data,
                    'volume_total': 0,
                    'treinos': [],
                    'exercicios': 0,
                    # tempo_treino é o cronômetro do topo da tela, salvo
                    # repetido em toda série da mesma sessão -- por isso
                    # não pode ser somado por registro/exercício (contaria
                    # a mesma sessão várias vezes). Guardamos só um valor
                    # por treino_versao_id e somamos esses no final, pro
                    # caso raro de duas sessões distintas no mesmo dia.
                    '_tempo_por_versao': {}
                }
            
            volumes_por_dia[data_str]['volume_total'] += volume_total
            volumes_por_dia[data_str]['exercicios'] += 1

            tempo_registro = 0
            for s in r.series:
                if s.tempo_treino:
                    tempo_registro = max(tempo_registro, s.tempo_treino)
            if tempo_registro:
                tempos_versao = volumes_por_dia[data_str]['_tempo_por_versao']
                tempos_versao[r.treino_versao_id] = max(tempo_registro, tempos_versao.get(r.treino_versao_id, 0))
            
            # Adicionar detalhe do treino
            treino = treinos_por_id.get(r.treino_versao_id)
            
            # Nome do exercício (pode ser do catálogo do usuário ou global)
            exercicio_obj = r.exercicio if r.exercicio_usuario_id else r.exercicio_base
            exercicio_nome = exercicio_obj.nome if exercicio_obj else 'Exercício'
            
            series_detalhe = [serie_para_dict(s) for s in r.series]
            
            volumes_por_dia[data_str]['treinos'].append({
                'id': r.id,
                'treino_id': r.treino_versao_id,
                'treino_codigo': treino.codigo if treino else '?',
                'treino_nome': treino.nome if treino else 'Treino',
                'exercicio_nome': exercicio_nome,
                'series': series_detalhe,
                'volume': volume_total,
                'exercicios': len(list(r.series)) if r.series else 0,
                'ordem': ordem_exercicio.get(
                    (r.treino_versao_id, 'u', r.exercicio_usuario_id) if r.exercicio_usuario_id
                    else (r.treino_versao_id, 'b', r.exercicio_base_id),
                    9999  # exercício removido do treino depois de registrado -- vai pro fim
                )
            })
        
        # Criar eventos para o calendário
        for data_str, dados in volumes_por_dia.items():
            # Mesma ordem da tela de registro (ver ordem_exercicio acima) --
            # sem isso, a lista seguia a ordem de inserção do registro no
            # banco, que não necessariamente bate com a ordem atual do
            # treino se ele foi reordenado depois.
            dados['treinos'].sort(key=lambda t: t['ordem'])

            # Título resumido
            titulo = f"{dados['exercicios']} ex • {dados['volume_total']:.0f}kg"
            
            # Descrição detalhada para o tooltip
            descricao = f"<strong>{data_str}</strong><br>"
            descricao += f"Total: {dados['volume_total']:.0f}kg<br>"
            descricao += f"Exercícios: {dados['exercicios']}<br><br>"
            
            for t in dados['treinos']:
                descricao += f"🏋️ {t['treino_codigo']} · {t['exercicio_nome']}: {t['volume']:.0f}kg<br>"
            
            eventos.append({
                'title': titulo,
                'start': data_str,
                'end': data_str,
                'color': COR_TREINO,
                'textColor': '#ffffff',
                'extendedProps': {
                    'volume': dados['volume_total'],
                    'exercicios': dados['exercicios'],
                    'treinos': dados['treinos'],
                    'descricao': descricao,
                    'tempoTreinoSegundos': sum(dados['_tempo_por_versao'].values())
                }
            })
        
        return jsonify(eventos)
        
    except Exception:
        logger.exception("Erro ao gerar eventos")
        return jsonify([])


@calendar_bp.route("/api/evento/<int:registro_id>")
@login_required
@acesso_premium_required('calendario')
def api_evento_detalhe(registro_id):
    """Retorna detalhes de um evento (um exercício registrado) específico"""
    from models import db, RegistroTreino
    from services.base_service import BaseService

    registro = db.session.get(RegistroTreino, registro_id)
    if not registro:
        return jsonify({"error": "Registro não encontrado"}), 404

    # Dono do registro, admin, ou professor vinculado ao dono podem ver
    pode_acessar = (
        registro.user_id == current_user.id
        or current_user.is_admin
        or BaseService.get_target_user_id(registro.user_id) == registro.user_id
    )
    if not pode_acessar:
        return jsonify({"error": "Registro não encontrado"}), 404

    # Buscar treino
    treino = None
    for t in TreinoService.get_all(user_id=registro.user_id):
        if t.id == registro.treino_versao_id:
            treino = t
            break

    # Buscar exercício (do catálogo do usuário ou global) e suas séries
    exercicio_obj = registro.exercicio if registro.exercicio_usuario_id else registro.exercicio_base
    musculo_nome = exercicio_obj.musculo_nome if exercicio_obj and hasattr(exercicio_obj, 'musculo_nome') else (
        exercicio_obj.musculo_ref.nome_exibicao if exercicio_obj and exercicio_obj.musculo_ref else None
    )

    exercicios = []
    for serie in registro.series:
        exercicios.append({
            'nome': exercicio_obj.nome if exercicio_obj else 'Desconhecido',
            'musculo': musculo_nome or 'N/A',
            **serie_para_dict(serie),
            'volume': volume_da_serie(serie),
        })
    
    return jsonify({
        'id': registro.id,
        'data': registro.data_registro.strftime('%d/%m/%Y') if registro.data_registro else 'N/A',
        'treino': {
            'id': treino.id if treino else None,
            'codigo': treino.codigo if treino else 'N/A',
            'nome': treino.nome if treino else 'N/A'
        },
        'exercicios': exercicios,
        'total_volume': sum(e['volume'] for e in exercicios)
    })


@calendar_bp.route("/api/evento/<int:registro_id>/excluir", methods=["POST"])
@login_required
@acesso_premium_required('calendario')
def api_evento_excluir(registro_id):
    """Exclui a sessão inteira (todos os exercícios registrados) do
    treino daquele dia -- a partir de UM registro qualquer daquele dia,
    resolve treino_versao_id/versao_id/data e apaga tudo que pertence à
    mesma sessão (mesma lógica de RegistroService.salvar_registros, que
    trata treino_versao_id+versao_id+periodo+semana como "uma sessão").

    Só o dono do registro pode excluir (não professor/admin -- exclusão
    é mais sensível que visualização, e o dono pode preferir pedir pro
    aluno mesmo ajustar em vez do professor apagar o histórico dele)."""
    from models import db, RegistroTreino

    registro = db.session.get(RegistroTreino, registro_id)
    if not registro:
        return jsonify({"ok": False, "erro": "Registro não encontrado."}), 404

    if registro.user_id != current_user.id:
        return jsonify({"ok": False, "erro": "Registro não encontrado."}), 404

    sucesso = RegistroService.excluir_por_treino_data(
        treino_id=registro.treino_versao_id,
        versao_id=registro.versao_id,
        data=registro.data_registro,
        user_id=registro.user_id,
    )
    if not sucesso:
        return jsonify({"ok": False, "erro": "Não foi possível excluir. Tente novamente."}), 500

    return jsonify({"ok": True})


@calendar_bp.route("/api/evento/dados-edicao")
@login_required
@acesso_premium_required('calendario')
def api_evento_dados_edicao():
    """Dados para o modal de edição de um treino já registrado: lista de
    exercícios do treino (mesmos da tela de registro) + valores já salvos
    (carga/repetições/séries) pra pré-preencher o formulário.

    Não inclui tempo_treino de propósito -- o modal não tem cronômetro,
    e omitir o campo faz RegistroService._resolver_tempo_treino manter o
    tempo original da sessão em vez de zerar."""
    from services.versao_service import VersaoService
    from services.exercicio_service import ExercicioService
    from utils.date_utils import validar_data

    data_str = request.args.get("data")
    treino_id = request.args.get("treino")
    if not data_str or not treino_id:
        return jsonify({"erro": "Dados incompletos."}), 400

    data_valida, data_obj = validar_data(data_str)
    if not data_valida:
        return jsonify({"erro": data_obj}), 400

    versao_ativa = VersaoService.get_da_sessao(treino_id, data_obj) \
        or VersaoService.get_ativa_por_data(data_obj)
    if not versao_ativa:
        return jsonify({"erro": f"Não há ficha ativa para {data_obj.strftime('%d/%m/%Y')}."}), 404

    treinos_disponiveis = VersaoService.get_treinos_para_registro(versao_ativa.id)
    treino_codigo = None
    treino_nome = None
    for t in treinos_disponiveis:
        if str(t['id']) == str(treino_id):
            treino_codigo = t['codigo']
            treino_nome = t.get('nome')
            break
    if not treino_codigo:
        return jsonify({"erro": "Treino não encontrado na ficha ativa para esta data."}), 404

    exercicios = VersaoService.get_exercicios(versao_ativa.id, treino_codigo)

    registros = RegistroService.get_by_data(treino_id, versao_ativa.id, data_obj)

    def _chave_do_registro(r):
        if r.exercicio_usuario_id is not None:
            return f"u_{r.exercicio_usuario_id}"
        if r.exercicio_base_id is not None:
            return f"b_{r.exercicio_base_id}"
        return None

    # Cardio (services/cardio.py) pode ter MAIS DE UM registro do mesmo
    # exercício na sessão (a Esteira da ficha + uma Esteira avulsa do
    # "+ Cardio"): indexar só por exercício perderia um deles ao salvar.
    # O 1º registro de cardio de um exercício OFICIAL de cardio preenche a
    # linha dele; os demais viram cardio avulso com chave própria.
    chaves_cardio_oficiais = {
        f"{ex.prefixo}{ex.id}" for ex in exercicios if eh_cardio(ex)
    }
    registros_map = {}
    cardios_avulsos = []
    for r in registros:
        chave_r = _chave_do_registro(r)
        if chave_r is None:
            continue
        if r.series and r.series[0].eh_cardio:
            if chave_r in chaves_cardio_oficiais and chave_r not in registros_map:
                registros_map[chave_r] = r
            else:
                cardios_avulsos.append((chave_r, r))
            continue
        registros_map[chave_r] = r

    # Exercícios AVULSOS (ver botão "Adicionar exercício" na tela de
    # registro): não fazem parte da lista oficial do treino, então sem
    # isso aqui o registro deles existia no banco mas nunca aparecia
    # pra editar -- essa rota só olhava pra `exercicios` (lista oficial).
    # Qualquer chave em registros_map que não esteja nos oficiais é um
    # avulso; busca os dados (nome etc.) pra montar o card dele também.
    chaves_oficiais = {f"{ex.prefixo}{ex.id}" for ex in exercicios}
    chaves_avulsas = [c for c in registros_map if c not in chaves_oficiais]
    if chaves_avulsas:
        avulsos_map = ExercicioService.buscar_por_chaves(chaves_avulsas, current_user.id)
        exercicios = exercicios + list(avulsos_map.values())

    exercicios_json = []
    for ex in exercicios:
        chave = f"{ex.prefixo}{ex.id}"
        registro = registros_map.get(chave)
        series = list(registro.series) if registro else []
        # Exercício sem nenhum registro ainda (ou apontado com carga/reps
        # zerados) entra com 0 explícito -- pedido pra manter todos os
        # exercícios do treino visíveis no modal, na mesma ordem, mesmo
        # os que a pessoa ainda não apontou nada.
        # Lista completa de séries (não só a primeira) -- pro modal de
        # séries individuais (mesmo componente da tela de registro, ver
        # templates/register/registrar_treino.html) poder pré-preencher
        # carga/reps por série ao reabrir a edição. modo_series usa a
        # mesma regra de lá: "individual" só quando os valores realmente
        # variam entre séries, senão "uniforme" (cai no campo único).
        series_json = [
            {
                'carga': float(s.carga) if s.carga is not None else 0,
                'repeticoes': s.repeticoes if s.repeticoes is not None else 0,
            }
            for s in series
        ]
        cargas_distintas = {s['carga'] for s in series_json}
        reps_distintas = {s['repeticoes'] for s in series_json}
        modo_series = 'individual' if series_json and (len(cargas_distintas) > 1 or len(reps_distintas) > 1) else 'uniforme'
        if eh_cardio(ex):
            exercicios_json.append(_cardio_json(chave, ex.nome, chave, registro, getattr(ex, 'avulso', False)))
            continue
        exercicios_json.append({
            'chave': chave,
            'nome': ex.nome,
            'carga': float(series[0].carga) if series and series[0].carga is not None else 0,
            'repeticoes': series[0].repeticoes if series and series[0].repeticoes is not None else 0,
            'num_series': len(series) if series else 0,
            'series': series_json,
            'modo_series': modo_series,
            'avulso': getattr(ex, 'avulso', False),
        })

    if cardios_avulsos:
        exercicios_cardio = ExercicioService.buscar_por_chaves(
            list({c for c, _r in cardios_avulsos}), current_user.id)
        for indice, (chave_tipo, registro) in enumerate(cardios_avulsos, start=1):
            ex_cardio = exercicios_cardio.get(chave_tipo)
            if ex_cardio is None:
                continue
            item = _cardio_json(f"cardio{indice}", ex_cardio.nome, chave_tipo, registro, True)
            item['cardio_avulso'] = True
            exercicios_json.append(item)

    return jsonify({
        'treino_codigo': treino_codigo,
        'treino_nome': treino_nome,
        'exercicios': exercicios_json,
    })


def _cardio_json(chave, nome, chave_tipo, registro, avulso):
    """Linha de cardio do modal de edição do calendário."""
    serie = registro.series[0] if (registro and registro.series) else None
    return {
        'chave': chave,
        'nome': nome,
        'cardio': True,
        'cardio_tipo': chave_tipo,
        'duracao_min': round(serie.duracao_segundos / 60, 1) if serie and serie.duracao_segundos else '',
        'duracao_txt': formatar_duracao(serie.duracao_segundos) if serie and serie.duracao_segundos else '',
        'distancia_km': float(serie.distancia_km) if serie and serie.distancia_km is not None else '',
        'intensidade': (serie.intensidade or '') if serie else '',
        'avulso': avulso,
    }


def _estimar_data(periodo, semana):
    """Estima uma data a partir do período e semana"""
    try:
        from utils.date_utils import MESES
        if '/' in periodo:
            mes_nome, ano_str = periodo.split('/')
            mes_num = MESES.get(mes_nome.lower())
            ano = int(ano_str)
            
            if mes_num:
                # Primeiro dia do mês + (semana-1)*7 dias
                data_base = datetime(ano, mes_num, 1).date()
                dias = (semana - 1) * 7
                return data_base + timedelta(days=dias)
    except (ValueError, TypeError, KeyError):
        # Entrada de "periodo" mal formada (ex: mês inválido, ano não
        # numérico) -- comportamento já era cair pra None; só deixamos
        # de engolir QUALQUER exceção (bare except) e passamos a pegar
        # só os erros esperados de parsing, sem mascarar bugs futuros.
        pass
    return None
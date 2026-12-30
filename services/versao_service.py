"""Serviço para operações com versões de treino"""

from models import db, VersaoGlobal, TreinoVersao, VersaoExercicio, Musculo, RegistroTreino
from sqlalchemy import func
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import set_committed_value
from .base_service import BaseService, SEGUNDOS_TOQUE_DUPLO
from utils.date_utils import converter_periodo_para_data
from utils.format_utils import data_atual
import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)


class VersaoService(BaseService):
    """Gerencia operações relacionadas a versões"""

    # Tela "Cadastrar Treinos" (fluxo unificado, sem divisão fixa ABC/ABCD/ABCDE):
    # limite superior de treinos por versão -- não é uma regra de negócio do
    # usuário, é uma trava de consistência/anti-abuso (evita uma versão com
    # centenas de treinos por engano ou script malicioso). Bem acima de
    # qualquer uso real (a maior divisão fixa que existia era ABCDE = 5).
    MAX_TREINOS_POR_VERSAO = 10

    # Mesma trava anti-abuso usada tanto ao criar quanto ao editar um treino
    # (nenhuma regra de negócio pediu esse número -- é só um teto sensato
    # bem acima de qualquer uso real, pra um POST malicioso não conseguir
    # associar milhares de linhas de uma vez).
    MAX_EXERCICIOS_POR_TREINO = 40

    # Códigos (letras) atribuídos automaticamente aos treinos da versão
    # "livre", na ordem em que são criados -- nunca aceitos do cliente,
    # para não colidir com o unique_treino_por_usuario (user_id, codigo).
    _CODIGOS_AUTO = [chr(c) for c in range(ord('A'), ord('Z') + 1)]
    
    @staticmethod
    def get_all(user_id=None):
        """Retorna todas as versões do usuário"""
        try:
            user_id = user_id or BaseService.get_current_user_id()
            if not user_id:
                return []
            return VersaoGlobal.query.filter_by(user_id=user_id)\
                .order_by(VersaoGlobal.numero_versao.desc()).all()
        except Exception as e:
            BaseService.handle_error(e, "Erro ao buscar versões")
            return []
    
    @staticmethod
    def get_by_id(versao_id, user_id=None, load_relations=False):
        """Retorna versão por ID"""
        try:
            user_id = user_id or BaseService.get_current_user_id()
            if not user_id:
                return None
            query = VersaoGlobal.query.filter_by(id=versao_id, user_id=user_id)
            if load_relations:
                exercicios = joinedload(VersaoGlobal.treinos).joinedload(TreinoVersao.exercicios)
                query = query.options(
                    exercicios.selectinload(VersaoExercicio.exercicio_base),
                    exercicios.selectinload(VersaoExercicio.exercicio_usuario),
                )
            return query.first()
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar versão {versao_id}")
            return None
    
    @staticmethod
    def get_ativa(periodo=None, user_id=None):
        """Retorna versão ativa para um período"""
        try:
            user_id = user_id or BaseService.get_current_user_id()
            if not user_id:
                return None
            if periodo:
                data_periodo = converter_periodo_para_data(periodo)
                return VersaoGlobal.query.filter(
                    VersaoGlobal.user_id == user_id,
                    VersaoGlobal.data_inicio <= data_periodo,
                    (VersaoGlobal.data_fim.is_(None) | (VersaoGlobal.data_fim >= data_periodo))
                ).order_by(
                    VersaoGlobal.data_fim.is_(None).desc(),
                    VersaoGlobal.data_inicio.desc()
                ).first()
            else:
                return VersaoGlobal.query.filter_by(user_id=user_id, data_fim=None)\
                    .order_by(VersaoGlobal.data_inicio.desc()).first()
        except Exception as e:
            BaseService.handle_error(e, "Erro ao buscar versão ativa")
            return None
    
    DIAS_ANTES_DA_PRIMEIRA_FICHA = 7

    @staticmethod
    def get_ativa_por_data(data, user_id=None):
        """Retorna a versão ativa em uma data específica. Até
        DIAS_ANTES_DA_PRIMEIRA_FICHA antes do início da PRIMEIRA ficha vale
        ela mesma: quem começa hoje pode lançar o treino de ontem."""
        try:
            from datetime import datetime
            user_id = user_id or BaseService.get_current_user_id()
            if not user_id:
                return None
            if isinstance(data, str):
                data = datetime.strptime(data, '%Y-%m-%d').date()
            versao = VersaoGlobal.query.filter(
                VersaoGlobal.user_id == user_id,
                VersaoGlobal.data_inicio <= data,
                (VersaoGlobal.data_fim.is_(None) | (VersaoGlobal.data_fim >= data))
            ).order_by(
                VersaoGlobal.data_fim.is_(None).desc(),
                VersaoGlobal.data_inicio.desc()
            ).first()
            if versao is None:
                primeira = VersaoGlobal.query.filter_by(user_id=user_id).order_by(
                    VersaoGlobal.data_inicio, VersaoGlobal.id).first()
                folga = timedelta(days=VersaoService.DIAS_ANTES_DA_PRIMEIRA_FICHA)
                if primeira and primeira.data_inicio - folga <= data < primeira.data_inicio:
                    versao = primeira
            return versao
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar versão ativa para data {data}")
            return None
    
    @staticmethod
    def get_da_sessao(treino_id, data, user_id=None):
        """Ficha à qual pertence um treino JÁ registrado nesta data, ou None.

        Não é o mesmo que get_ativa_por_data: quando a ficha é trocada no dia
        do treino (o aluno finaliza e cria outra, ou o professor usa
        "Substituir agora"), a ativa da data já é a nova, e o treino feito de
        manhã na antiga não podia mais ser editado."""
        user_id = user_id or BaseService.get_current_user_id()
        try:
            treino_id = int(treino_id)
        except (TypeError, ValueError):
            return None
        if not user_id:
            return None
        inicio = datetime(data.year, data.month, data.day)
        return (VersaoGlobal.query
                .join(RegistroTreino, RegistroTreino.versao_id == VersaoGlobal.id)
                .filter(VersaoGlobal.user_id == user_id,
                        RegistroTreino.user_id == user_id,
                        RegistroTreino.treino_versao_id == treino_id,
                        RegistroTreino.data_registro >= inicio,
                        RegistroTreino.data_registro < inicio + timedelta(days=1))
                .first())

    @staticmethod
    def get_trocada_no_dia(treino_id, data, user_id=None):
        """Ficha do aluno que tem este treino e foi encerrada exatamente
        nesta data, ou None."""
        user_id = user_id or BaseService.get_current_user_id()
        try:
            treino_id = int(treino_id)
        except (TypeError, ValueError):
            return None
        return (VersaoGlobal.query.join(TreinoVersao, TreinoVersao.versao_id == VersaoGlobal.id)
                .filter(VersaoGlobal.user_id == user_id, TreinoVersao.id == treino_id,
                        VersaoGlobal.data_inicio <= data, VersaoGlobal.data_fim == data)
                .first())

    @staticmethod
    def get_treinos(versao_id, user_id=None):
        """Retorna treinos de uma versão com prefixo nos IDs"""
        try:
            versao = VersaoService.get_by_id(versao_id, user_id, load_relations=True)
            if not versao:
                return {}
            
            resultado = {}
            for tv in versao.treinos:
                exercicios_com_prefixo = []
                for ve in tv.exercicios:
                    if ve.exercicio_usuario_id is not None:
                        exercicios_com_prefixo.append(f"u_{ve.exercicio_usuario_id}")
                    elif ve.exercicio_base_id is not None:
                        exercicios_com_prefixo.append(f"b_{ve.exercicio_base_id}")

                resultado[tv.codigo] = {
                    "id": tv.id,
                    "codigo": tv.codigo,
                    "nome": tv.nome_treino,
                    "descricao": tv.descricao_treino,
                    "exercicios": exercicios_com_prefixo,
                    "ordem": tv.ordem if hasattr(tv, 'ordem') else 0
                }
            
            resultado = dict(sorted(resultado.items(), key=lambda item: item[1].get('ordem', 0)))
            return resultado
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar treinos da versão {versao_id}")
            return {}

    @staticmethod
    def get_exercicios(versao_id, treino_codigo=None, user_id=None):
        """Retorna exercícios de uma versão (para registro de treino) - UNIFICADO"""
        try:
            from models import ExercicioCustomizado, ExercicioSistema
            from sqlalchemy.orm import joinedload
            
            user_id = user_id or BaseService.get_current_user_id()
            if not user_id:
                return []

            # IDOR: TreinoVersao não tem coluna user_id própria (só
            # versao_id), então sem este check qualquer usuário autenticado
            # podia passar um versao_id de outro usuário e ver a estrutura
            # dessa versão (treinos/exercícios). Confirma que a versão
            # pertence a user_id antes de buscar seus treinos/exercícios.
            versao_pertence_ao_usuario = VersaoGlobal.query.filter_by(
                id=versao_id, user_id=user_id
            ).first()
            if not versao_pertence_ao_usuario:
                return []

            query_tv = TreinoVersao.query.filter_by(versao_id=versao_id)
            if treino_codigo:
                query_tv = query_tv.filter_by(codigo=treino_codigo.upper())
            
            treinos_versao = query_tv.all()
            if not treinos_versao:
                if treino_codigo:
                    # Não silenciar: se o treino não existe pra essa versão,
                    # o correto é não retornar nada, nunca "todos os treinos".
                    logger.warning(
                        f"Treino '{treino_codigo}' não encontrado na versão {versao_id} "
                        f"(usuário {user_id})"
                    )
                return []
            
            tv_ids = [tv.id for tv in treinos_versao]
            
            ve_list = VersaoExercicio.query.filter(
                VersaoExercicio.treino_versao_id.in_(tv_ids)
            ).order_by(VersaoExercicio.ordem).all()
            
            if not ve_list:
                return []
            
            usuario_ids = []
            base_ids = []
            ordem_map = {}
            observacao_map = {}
            meta_map = {}  # T4: (series, reps_min, reps_max, carga) da ficha
            
            for idx, ve in enumerate(ve_list):
                if ve.exercicio_usuario_id is not None:
                    usuario_ids.append(ve.exercicio_usuario_id)
                    ordem_map[('usuario', ve.exercicio_usuario_id)] = idx
                    observacao_map[('usuario', ve.exercicio_usuario_id)] = ve.observacao
                    meta_map[('usuario', ve.exercicio_usuario_id)] = (ve.meta_series, ve.meta_reps_min, ve.meta_reps_max, ve.meta_carga)
                elif ve.exercicio_base_id is not None:
                    base_ids.append(ve.exercicio_base_id)
                    ordem_map[('base', ve.exercicio_base_id)] = idx
                    observacao_map[('base', ve.exercicio_base_id)] = ve.observacao
                    meta_map[('base', ve.exercicio_base_id)] = (ve.meta_series, ve.meta_reps_min, ve.meta_reps_max, ve.meta_carga)
            
            exercicios = []

            # "musculo_nome" é property real (baseada em musculo_principal) — atribuir aqui
            # dentro de uma leitura marca o objeto como sujo e o autoflush da
            # próxima query tenta gravar isso no catálogo global, disputando
            # locks com outras requisições (ver correção equivalente em
            # ExercicioService.get_exercicios_completos). no_autoflush +
            # expunge garantem que essa listagem nunca gera escrita.
            with db.session.no_autoflush:
                if usuario_ids:
                    ex_usuario = ExercicioCustomizado.query.filter(
                        ExercicioCustomizado.id.in_(usuario_ids),
                        ExercicioCustomizado.usuario_id == user_id
                    ).options(joinedload(ExercicioCustomizado.musculo_ref)).all()

                    # Templates (ex: professor/treinos_aluno.html) leem
                    # exercicio.registros|length. É lazy, então o expunge()
                    # abaixo quebraria essa leitura com DetachedInstanceError
                    # (ver mesma correção em ExercicioService.get_exercicios_completos).
                    registros_usuario_map = {}
                    if usuario_ids:
                        regs = RegistroTreino.query.filter(
                            RegistroTreino.user_id == user_id,
                            RegistroTreino.exercicio_usuario_id.in_(usuario_ids)
                        ).all()
                        for r in regs:
                            registros_usuario_map.setdefault(r.exercicio_usuario_id, []).append(r)

                    for ex in ex_usuario:
                        ex.tipo = 'usuario'
                        ex.prefixo = 'u_'
                        ex.musculo_nome = ex.musculo_ref.nome_exibicao if ex.musculo_ref else 'N/A'
                        ex.musculo = ex.musculo_nome
                        ex.observacao_treino = observacao_map.get(('usuario', ex.id))
                        ex.meta_treino = meta_map.get(('usuario', ex.id), (None, None, None, None))
                        # Normalizado com ex_base abaixo para o tooltip da tela de
                        # registrar treino: descricao_completa junta o texto livre
                        # cadastrado; exercícios de usuário não têm músculos
                        # secundários cadastrados (só o principal, via musculo_id).
                        ex.descricao_completa = (ex.descricao or '').strip()
                        ex.musculos_secundarios_lista = []
                        set_committed_value(ex, 'registros', registros_usuario_map.get(ex.id, []))
                        db.session.expunge(ex)
                        exercicios.append(ex)

                if base_ids:
                    ex_base = ExercicioSistema.query.filter(
                        ExercicioSistema.id.in_(base_ids)
                    ).all()

                    # Idem: filtrado por user_id — exercicios_sistema é
                    # catálogo global, sem o filtro contaria registros de
                    # todos os usuários.
                    registros_base_map = {}
                    if base_ids:
                        regs = RegistroTreino.query.filter(
                            RegistroTreino.user_id == user_id,
                            RegistroTreino.exercicio_base_id.in_(base_ids)
                        ).all()
                        for r in regs:
                            registros_base_map.setdefault(r.exercicio_base_id, []).append(r)

                    for ex in ex_base:
                        ex.tipo = 'base'
                        ex.prefixo = 'b_'
                        # musculo_nome já é property (= musculo_principal)
                        ex.musculo = ex.musculo_principal or 'N/A'
                        ex.observacao_treino = observacao_map.get(('base', ex.id))
                        ex.meta_treino = meta_map.get(('base', ex.id), (None, None, None, None))
                        # instrucao_pt é o texto livre de descrição do exercício
                        # (equivalente ao "descricao" de ExercicioUsuario);
                        # musculos_secundarios já vem como lista no JSON.
                        ex.descricao_completa = (ex.instrucao_pt or '').strip()
                        ex.musculos_secundarios_lista = ex.musculos_secundarios or []
                        set_committed_value(ex, 'registros', registros_base_map.get(ex.id, []))
                        db.session.expunge(ex)
                        exercicios.append(ex)

            exercicios.sort(key=lambda x: ordem_map.get((x.tipo, x.id), 999))

            return exercicios
            
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar exercícios da versão {versao_id}")
            return []

    @staticmethod
    def get_exercicios_agrupados_por_treino(user_id=None):
        """
        Retorna {treino_id: [exercicios]} para TODOS os treinos da versão
        ativa do usuário, em uma quantidade fixa de queries — independente
        do número de treinos.

        Usada para evitar N+1 nas telas que hoje fazem, para cada treino:
            for treino in treinos:
                exercicios_por_treino[treino.id] = ExercicioService.get_by_treino(treino.id, ...)
        (cada chamada de get_by_treino já dispara ~6-8 queries próprias —
        ver ExercicioService.get_by_treino). Medido na prática: uma tela
        com 5 treinos x 4 exercícios caiu de 82 para 9 queries ao trocar
        o loop por esta função.

        Mantém o mesmo shape de dados que get_by_treino retornava por
        treino (mesmos atributos: tipo, prefixo, musculo, musculo_nome,
        registros), então os templates não precisam mudar.
        """
        try:
            from models import ExercicioCustomizado, ExercicioSistema
            from sqlalchemy.orm import joinedload
            from datetime import datetime as _dt

            user_id = user_id or BaseService.get_current_user_id()
            if not user_id:
                return {}

            versao_ativa = VersaoService.get_ativa_por_data(_dt.now().date(), user_id=user_id)
            if not versao_ativa:
                return {}

            treinos_versao = TreinoVersao.query.filter_by(versao_id=versao_ativa.id).all()
            if not treinos_versao:
                return {}

            tv_ids = [tv.id for tv in treinos_versao]

            ve_list = VersaoExercicio.query.filter(
                VersaoExercicio.treino_versao_id.in_(tv_ids)
            ).order_by(VersaoExercicio.ordem).all()

            resultado = {tv.id: [] for tv in treinos_versao}
            if not ve_list:
                return resultado

            usuario_ids, base_ids = [], []
            # ('usuario'|'base', exercicio_id) -> {treino_versao_id: posição}. O
            # mesmo exercício pode estar em mais de um treino (A e C): com um
            # treino só por exercício, ele sumia de todos menos do último.
            posicoes = {}
            for idx, ve in enumerate(ve_list):
                if ve.exercicio_usuario_id is not None:
                    chave = ('usuario', ve.exercicio_usuario_id)
                    usuario_ids.append(ve.exercicio_usuario_id)
                elif ve.exercicio_base_id is not None:
                    chave = ('base', ve.exercicio_base_id)
                    base_ids.append(ve.exercicio_base_id)
                else:
                    continue
                posicoes.setdefault(chave, {})[ve.treino_versao_id] = idx

            with db.session.no_autoflush:
                if usuario_ids:
                    ex_usuario = ExercicioCustomizado.query.filter(
                        ExercicioCustomizado.id.in_(usuario_ids),
                        ExercicioCustomizado.usuario_id == user_id
                    ).options(joinedload(ExercicioCustomizado.musculo_ref)).all()

                    regs = RegistroTreino.query.filter(
                        RegistroTreino.user_id == user_id,
                        RegistroTreino.exercicio_usuario_id.in_(usuario_ids)
                    ).all()
                    registros_usuario_map = {}
                    for r in regs:
                        registros_usuario_map.setdefault(r.exercicio_usuario_id, []).append(r)

                    for ex in ex_usuario:
                        ex.tipo = 'usuario'
                        ex.prefixo = 'u_'
                        ex.musculo_nome = ex.musculo_ref.nome_exibicao if ex.musculo_ref else 'N/A'
                        ex.musculo = ex.musculo_nome
                        set_committed_value(ex, 'registros', registros_usuario_map.get(ex.id, []))
                        db.session.expunge(ex)
                        for t_id in posicoes.get(('usuario', ex.id), ()):
                            resultado[t_id].append(ex)

                if base_ids:
                    ex_base = ExercicioSistema.query.filter(
                        ExercicioSistema.id.in_(base_ids)
                    ).all()

                    regs = RegistroTreino.query.filter(
                        RegistroTreino.user_id == user_id,
                        RegistroTreino.exercicio_base_id.in_(base_ids)
                    ).all()
                    registros_base_map = {}
                    for r in regs:
                        registros_base_map.setdefault(r.exercicio_base_id, []).append(r)

                    for ex in ex_base:
                        ex.tipo = 'base'
                        ex.prefixo = 'b_'
                        ex.musculo = ex.musculo_principal or 'N/A'
                        set_committed_value(ex, 'registros', registros_base_map.get(ex.id, []))
                        db.session.expunge(ex)
                        for t_id in posicoes.get(('base', ex.id), ()):
                            resultado[t_id].append(ex)

            for t_id, exs in resultado.items():
                exs.sort(key=lambda x: posicoes[(x.tipo, x.id)][t_id])

            return resultado

        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar exercícios agrupados por treino (usuário {user_id})")
            return {}

    @staticmethod
    @staticmethod
    def adicionar_exercicios_a_treino_versao(treino_versao_id, usuarios_ids, bases_ids, observacoes=None, ordem_chaves=None,
                                             metas=None):
        """
        Substitui todos os exercícios de um treino na versão.

        observacoes: dict opcional {"u_<id>": "texto", "b_<id>": "texto"}
        com a observação de cada exercício dentro deste treino (até 60
        caracteres -- truncado aqui como segunda garantia, além do
        maxlength no formulário).

        ordem_chaves: opcional, lista de chaves 'u_<id>'/'b_<id>' na ordem
        desejada (ver chaves_na_ordem_enviada). Sem ela, mantém o
        comportamento antigo: exercícios do usuário primeiro, depois os da base.
        """
        from models import VersaoExercicio, db
        
        usuarios_ids = usuarios_ids or []
        bases_ids = bases_ids or []
        observacoes = observacoes or {}
        metas = metas or {}  # T4: {chave: (series, reps_min, reps_max, carga)} já validado (parse_meta_form)
        
      #  if not usuarios_ids and not bases_ids:
      #      raise ValueError("Pelo menos um exercício é obrigatório")
        
        VersaoExercicio.query.filter_by(treino_versao_id=treino_versao_id).delete()
        db.session.flush()
        
        itens = [('u', i) for i in usuarios_ids] + [('b', i) for i in bases_ids]
        if ordem_chaves:
            posicao = {c: n for n, c in enumerate(ordem_chaves)}
            # sorted é estável: quem não está em ordem_chaves fica no fim
            itens.sort(key=lambda it: posicao.get(f"{it[0]}_{it[1]}", len(posicao)))

        if metas:
            # Cardio registra tempo e distância: meta de séries × reps não vale.
            from models import ExercicioSistema, ExercicioUsuario
            com_meta = {}
            for chave in metas:
                t, _, i = chave.partition('_')
                if i.isdecimal():
                    com_meta.setdefault(t, []).append(int(i))
            cardio = set()
            for t, modelo in (('b', ExercicioSistema), ('u', ExercicioUsuario)):
                if com_meta.get(t):
                    cardio |= {f"{t}_{i}" for (i,) in db.session.query(modelo.id).filter(
                        modelo.id.in_(com_meta[t]), modelo.modo_registro == 'tempo')}
            metas = {k: v for k, v in metas.items() if k not in cardio}

        for ordem, (tipo, ex_id) in enumerate(itens):
            obs = (observacoes.get(f"{tipo}_{ex_id}") or '').strip()[:60] or None
            ve = VersaoExercicio()
            ve.treino_versao_id = treino_versao_id
            ve.exercicio_usuario_id = ex_id if tipo == 'u' else None
            ve.exercicio_base_id = ex_id if tipo == 'b' else None
            ve.ordem = ordem
            ve.observacao = obs
            ve.meta_series, ve.meta_reps_min, ve.meta_reps_max, ve.meta_carga = (
                tuple(metas.get(f"{tipo}_{ex_id}", ())) + (None, None, None, None))[:4]
            db.session.add(ve)
        
        db.session.flush()
        logger.info(f"Adicionados {len(usuarios_ids)} exercícios de usuário e {len(bases_ids)} da base ao treino {treino_versao_id}")

    @staticmethod
    def get_treinos_para_registro(versao_id, user_id=None):
        """Retorna lista de treinos disponíveis em uma versão para o formulário de registro"""
        try:
            from models import TreinoVersao, VersaoGlobal
            user_id = user_id or BaseService.get_current_user_id()
            if not user_id:
                return []
            resultados = db.session.query(
                TreinoVersao.id,
                TreinoVersao.codigo,
                TreinoVersao.nome_treino,
                TreinoVersao.descricao_treino,
            ).join(
                VersaoGlobal, TreinoVersao.versao_id == VersaoGlobal.id
            ).filter(
                TreinoVersao.versao_id == versao_id,
                VersaoGlobal.user_id == user_id
            ).order_by(TreinoVersao.codigo).all()
            treinos_disponiveis = []
            for treino_versao_id, codigo, nome_treino, descricao_treino in resultados:
                treinos_disponiveis.append({
                    "id": treino_versao_id,
                    "codigo": codigo,
                    "nome": nome_treino,
                    "descricao": descricao_treino
                })
            return treinos_disponiveis
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar treinos para registro na versão {versao_id}")
            return []

    @staticmethod
    def processar_exercicios_formulario(exercicios_raw, user_id):
        """Processa a lista de exercícios vindos do formulário"""
        from models import ExercicioCustomizado, ExercicioSistema
        
        usuarios_ids = []
        bases_ids = []
        
        for item in exercicios_raw:
            if not item or not item.strip():
                continue
            item = item.strip()
            
            if item.startswith('u_'):
                try:
                    ex_id = int(item[2:])
                    usuarios_ids.append(ex_id)
                except ValueError:
                    pass
            elif item.startswith('b_'):
                try:
                    ex_id = int(item[2:])
                    bases_ids.append(ex_id)
                except ValueError:
                    pass
        
        # dict.fromkeys remove duplicados MANTENDO a ordem em que o aluno
        # enviou (list(set(...)) embaralhava).
        usuarios_ids = list(dict.fromkeys(usuarios_ids))
        bases_ids = list(dict.fromkeys(bases_ids))
        
        usuarios_ids_validos = []
        if usuarios_ids:
            existentes = {ex.id for ex in ExercicioCustomizado.query.filter(
                ExercicioCustomizado.id.in_(usuarios_ids),
                ExercicioCustomizado.usuario_id == user_id
            ).all()}
            usuarios_ids_validos = [i for i in usuarios_ids if i in existentes]
        
        bases_ids_validos = []
        if bases_ids:
            existentes = {ex.id for ex in ExercicioSistema.query.filter(
                ExercicioSistema.id.in_(bases_ids)
            ).all()}
            bases_ids_validos = [i for i in bases_ids if i in existentes]
        
        return usuarios_ids_validos, bases_ids_validos

    @staticmethod
    def chaves_na_ordem_enviada(exercicios_raw):
        """Chaves 'u_<id>'/'b_<id>' únicas, na ordem em que vieram do
        formulário (ordem do arrasto). Usada para gravar `ordem` respeitando
        a intercalação entre exercícios do usuário e da base."""
        chaves = []
        for item in exercicios_raw or []:
            item = (item or '').strip()
            if item[:2] in ('u_', 'b_') and item[2:].isdecimal() and item not in chaves:
                chaves.append(item)
        return chaves

    # ==========================================================
    # TELA "CADASTRAR TREINOS" -- fluxo unificado (versão sem
    # divisão fixa + treinos + exercícios em um único lugar).
    #
    # Todos os métodos abaixo levantam ValueError com uma mensagem
    # segura para exibir direto ao usuário -- erros
    # inesperados são logados e relançados como ValueError genérico,
    # nunca com str(exception) original (não vazar detalhes internos).
    # ==========================================================

    # Limite superior de validade aceito, em meses -- evita valores
    # absurdos digitados por engano (ex: 999) sem precisar de uma regra
    # de negócio mais sofisticada.
    VALIDADE_MESES_MAXIMO = 24

    @staticmethod
    def _validar_validade_meses(validade_meses):
        """Normaliza e valida o prazo de validade em meses vindo de um
        formulário: '' ou None vira None (sem prazo, comportamento de
        sempre). Caso contrário, precisa ser um inteiro entre 1 e
        VALIDADE_MESES_MAXIMO."""
        if validade_meses in (None, ''):
            return None
        try:
            validade_meses = int(validade_meses)
        except (TypeError, ValueError):
            raise ValueError("Validade deve ser um número inteiro de meses.")
        if validade_meses <= 0 or validade_meses > VersaoService.VALIDADE_MESES_MAXIMO:
            raise ValueError(
                f"Validade deve ser entre 1 e {VersaoService.VALIDADE_MESES_MAXIMO} meses."
            )
        return validade_meses

    @staticmethod
    def _liberar_ficha_atual(user_id, trocar, nova_descricao, acao='criar'):
        """Antes de criar uma ficha (chamar já com travar_usuario). Sem ficha
        ativa, não faz nada. Com `trocar`, encerra a ativa hoje, sem commit:
        quem chama grava tudo junto. Só apaga a que está vazia E nunca teve
        treino registrado: a ficha pode ter sido esvaziada depois de usada, e
        apagá-la levaria o histórico junto (cascade).
        Sem `trocar`, recusa.

        Devolve (ficha igual criada agora há pouco, id da que foi encerrada).
        A primeira só vem em toque duplo: sem isso o segundo toque encerraria
        a que acabou de nascer."""
        atual = VersaoService.get_ativa(user_id=user_id)
        if not atual:
            return None, None
        if not trocar:
            raise ValueError(
                f"Já existe uma ficha ativa (v{atual.numero_versao} - "
                f"{atual.descricao}). Finalize-a antes de {acao} outra."
            )
        if VersaoGlobal.query.filter(
                VersaoGlobal.id == atual.id, VersaoGlobal.descricao == nova_descricao,
                VersaoGlobal.created_at >= datetime.now(timezone.utc) - timedelta(seconds=SEGUNDOS_TOQUE_DUPLO)).first():
            return atual, None
        encerrada_id = None
        for v in VersaoGlobal.query.filter_by(user_id=user_id, data_fim=None).all():
            usada = db.session.query(RegistroTreino.id).filter_by(versao_id=v.id).first() is not None
            if VersaoService.ficha_vazia(v.id) and not usada:
                db.session.delete(v)
            else:
                v.data_fim = data_atual()
                encerrada_id = v.id
        db.session.flush()
        return None, encerrada_id

    @staticmethod
    def create_livre(descricao, user_id=None, validade_meses=None, trocar=False):
        """
        Cria uma nova versão "livre" (sem campo de divisão, sem data de
        início/fim informados pelo usuário):
        - data_inicio = data atual do SERVIDOR (nunca aceita do cliente,
          pra não permitir versão retroativa/futura forjada) -- é a
          partir dela que a validade (validade_meses) é contada;
        - data_fim = None (só é preenchida ao finalizar, com a data real
          de finalização);
        - validade_meses: prazo de validade opcional, em meses (None =
          sem prazo, igual ao comportamento de sempre);
        - só é permitida se o usuário não tiver nenhuma versão ativa no
          momento (nunca fecha silenciosamente a versão anterior --
          diferente de create(), que fazia isso; aqui exigimos que o
          usuário finalize explicitamente antes de criar outra, ou que
          peça a troca: trocar=True, ver _liberar_ficha_atual).
        """
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        descricao = (descricao or '').strip()
        if not descricao:
            raise ValueError("Descrição da ficha é obrigatória.")
        if len(descricao) > 200:
            raise ValueError("Descrição deve ter no máximo 200 caracteres.")

        validade_meses = VersaoService._validar_validade_meses(validade_meses)

        BaseService.travar_usuario(user_id)
        repetida, substituiu_id = VersaoService._liberar_ficha_atual(user_id, trocar, descricao)
        if repetida:
            return repetida

        try:
            data_inicio = data_atual()
            ultima_versao = db.session.query(func.max(VersaoGlobal.numero_versao)) \
                .filter_by(user_id=user_id).scalar() or 0
            nova_versao = VersaoGlobal(
                numero_versao=ultima_versao + 1,
                descricao=descricao,
                divisao='LIVRE',
                data_inicio=data_inicio,
                data_fim=None,
                user_id=user_id,
                validade_meses=validade_meses,
                substituiu_id=substituiu_id,
            )
            db.session.add(nova_versao)
            db.session.commit()
            logger.info(f"Versão livre {nova_versao.numero_versao} criada para usuário {user_id}")
            return nova_versao
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao criar versão livre para usuário {user_id}")
            raise ValueError("Não foi possível criar a ficha.")

    # ------------------------------------------------------------------
    # Fichas prontas (lote 6c, E2) -- modelos em data/fichas_prontas.py
    # ------------------------------------------------------------------
    @staticmethod
    def _catalogo_dos_modelos(com_nome=False):
        """id_original -> id (ou (id, nome)) dos exercícios usados pelos
        modelos, numa consulta só. Cardio fica de fora (os modelos não
        usam, mas o catálogo pode mudar)."""
        from models import ExercicioSistema
        from data.fichas_prontas import FICHAS_PRONTAS
        ids = {e[0] for f in FICHAS_PRONTAS for t in f['treinos'] for e in t['exercicios']}
        linhas = db.session.query(
            ExercicioSistema.id_original, ExercicioSistema.id, ExercicioSistema.nome
        ).filter(
            ExercicioSistema.id_original.in_(ids),
            ExercicioSistema.modo_registro != 'tempo',
        ).all()
        return {o: ((i, n) if com_nome else i) for o, i, n in linhas}

    @staticmethod
    def fichas_prontas_para_tela():
        """Modelos com o nome de cada exercício e a meta formatada, para a
        prévia ("Ver exercícios"). Exercício fora do catálogo não aparece;
        modelo sem nenhum exercício válido também não."""
        from data.fichas_prontas import FICHAS_PRONTAS
        from utils.meta_treino import formatar_meta
        catalogo = VersaoService._catalogo_dos_modelos(com_nome=True)
        fichas = []
        for modelo in FICHAS_PRONTAS:
            treinos = []
            for treino in modelo['treinos']:
                exercicios = [
                    {'nome': catalogo[o][1], 'meta': formatar_meta(s, rmin, rmax)}
                    for o, s, rmin, rmax in treino['exercicios'] if o in catalogo
                ]
                if exercicios:
                    treinos.append({
                        'codigo': VersaoService._CODIGOS_AUTO[len(treinos)],
                        'nome': treino['nome'],
                        'exercicios': exercicios,
                    })
            if treinos:
                fichas.append({
                    'slug': modelo['slug'], 'nome': modelo['nome'],
                    'detalhe': modelo['detalhe'], 'resumo': modelo['resumo'],
                    'treinos': treinos,
                })
        return fichas

    @staticmethod
    def criar_de_modelo(slug, user_id, trocar=False):
        """Cria a ficha ativa do usuário a partir de um modelo pronto:
        ficha, treinos (A, B, C...), exercícios e metas, tudo numa
        transação só (ou nada fica criado). Mesmas regras de create_livre:
        início hoje (Brasília) e só sem ficha ativa. Devolve a ficha."""
        from data.fichas_prontas import FICHAS_POR_SLUG
        from utils.meta_treino import normalizar_meta

        if not user_id:
            raise ValueError("Usuário não autenticado.")
        modelo = FICHAS_POR_SLUG.get(slug or '')
        if not modelo:
            raise ValueError("Ficha pronta não encontrada.")

        BaseService.travar_usuario(user_id)
        repetida, substituiu_id = VersaoService._liberar_ficha_atual(user_id, trocar, modelo['nome'])
        if repetida:
            return repetida

        catalogo = VersaoService._catalogo_dos_modelos()
        treinos = []
        for treino in modelo['treinos']:
            itens = [(catalogo[o], s, rmin, rmax) for o, s, rmin, rmax in treino['exercicios'] if o in catalogo]
            if itens:
                treinos.append((treino['nome'], itens[:VersaoService.MAX_EXERCICIOS_POR_TREINO]))
        if not treinos:
            raise ValueError("Não foi possível montar esta ficha agora. Tente montar do zero.")

        try:
            ultima_versao = db.session.query(func.max(VersaoGlobal.numero_versao)) \
                .filter_by(user_id=user_id).scalar() or 0
            versao = VersaoGlobal(
                numero_versao=ultima_versao + 1,
                descricao=modelo['nome'],
                divisao='LIVRE',
                data_inicio=data_atual(),
                data_fim=None,
                user_id=user_id,
                substituiu_id=substituiu_id,
            )
            db.session.add(versao)
            db.session.flush()
            for ordem, (nome_treino, itens) in enumerate(treinos[:VersaoService.MAX_TREINOS_POR_VERSAO]):
                tv = TreinoVersao(
                    versao_id=versao.id,
                    codigo=VersaoService._CODIGOS_AUTO[ordem],
                    nome_treino=nome_treino,
                    descricao_treino='',
                    ordem=ordem,
                )
                db.session.add(tv)
                db.session.flush()
                for pos, (ex_id, s, rmin, rmax) in enumerate(itens):
                    meta_s, meta_min, meta_max = normalizar_meta(s, rmin, rmax)
                    db.session.add(VersaoExercicio(
                        treino_versao_id=tv.id, exercicio_base_id=ex_id, ordem=pos,
                        meta_series=meta_s, meta_reps_min=meta_min, meta_reps_max=meta_max,
                    ))
            db.session.commit()
            logger.info(f"Ficha pronta '{slug}' criada (v{versao.numero_versao}) para usuário {user_id}")
            return versao
        except Exception:
            db.session.rollback()
            # Dois toques quase juntos (workers diferentes): o banco aceita só
            # um (numero_versao único por usuário). Quem perdeu vê a ficha
            # criada pelo outro envio, então avisa isso em vez de "erro".
            if VersaoService.get_ativa(user_id=user_id):
                raise ValueError("A ficha já foi criada.")
            logger.exception(f"Erro ao criar ficha pronta '{slug}' para usuário {user_id}")
            raise ValueError("Não foi possível criar a ficha.")

    @staticmethod
    def _get_versao_editavel(versao_id, user_id, permitir_finalizada=False):
        """Busca a versão garantindo posse (IDOR) e, por padrão, que ainda
        não foi finalizada. Levanta ValueError com mensagem segura em
        qualquer caso inválido -- usado por todas as mutações da tela
        "Cadastrar Treinos" abaixo.

        permitir_finalizada=True: usado pela tela "Ver Versão" (histórico),
        que permite editar também versões já arquivadas -- ex: corrigir o
        nome de um treino antigo. As travas de integridade que dependem de
        RegistroTreino (remover_treino_livre) continuam se aplicando
        independente deste parâmetro."""
        versao = VersaoGlobal.query.filter_by(id=versao_id, user_id=user_id).first()
        if not versao:
            raise ValueError("Ficha não encontrada.")
        if versao.data_fim is not None and not permitir_finalizada:
            raise ValueError("Esta ficha já foi finalizada e não pode mais ser alterada.")
        return versao

    @staticmethod
    def editar_descricao_livre(versao_id, nova_descricao, user_id=None, permitir_finalizada=False):
        """Atualiza só a descrição de uma versão "livre" ainda em edição.
        Não mexe em numero_versao/data_inicio/divisao -- esses são
        definidos na criação e não fazem sentido editar depois."""
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        versao = VersaoService._get_versao_editavel(versao_id, user_id, permitir_finalizada=permitir_finalizada)

        nova_descricao = (nova_descricao or '').strip()
        if not nova_descricao:
            raise ValueError("Descrição da ficha é obrigatória.")
        if len(nova_descricao) > 200:
            raise ValueError("Descrição deve ter no máximo 200 caracteres.")

        try:
            versao.descricao = nova_descricao
            db.session.commit()
            logger.info(f"Descrição da versão {versao_id} editada (cadastro livre) pelo usuário {user_id}")
            return versao
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao editar descrição da versão {versao_id}")
            raise ValueError("Não foi possível salvar a descrição.")

    @staticmethod
    def _treino_repetido(versao_id, nome_treino, exercicios_raw):
        """O mesmo treino (nome e exercícios) criado há poucos segundos é
        toque duplo: devolve o que já existe em vez de criar "B" igual ao
        "A". Depois disso, repetir de propósito continua podendo."""
        limite = datetime.now(timezone.utc) - timedelta(seconds=SEGUNDOS_TOQUE_DUPLO)
        chaves = {c.strip() for c in exercicios_raw or [] if c and c.strip()}
        for tv in TreinoVersao.query.filter(TreinoVersao.versao_id == versao_id,
                                            TreinoVersao.nome_treino == nome_treino,
                                            TreinoVersao.created_at >= limite).all():
            if chaves == {f'u_{ve.exercicio_usuario_id}' if ve.exercicio_usuario_id
                          else f'b_{ve.exercicio_base_id}' for ve in tv.exercicios}:
                return tv
        return None

    @staticmethod
    def adicionar_treino_livre(versao_id, nome_treino, descricao_treino, user_id=None,
                                permitir_finalizada=False, exercicios_raw=None, observacoes=None, metas=None):
        """
        Adiciona um novo treino à versão "livre", sem pedir letra/código
        do usuário: o código (A, B, C...) é escolhido automaticamente pelo
        servidor, olhando só os códigos já usados NESTA versão. O código
        vive diretamente em TreinoVersao (por versão) -- o mesmo código
        pode aparecer em versões diferentes do mesmo usuário sem qualquer
        relação entre eles.

        exercicios_raw/observacoes: opcionais -- mesmo formato aceito por
        salvar_treino_livre. Quando informados, os exercícios já são
        associados na mesma transação da criação (usado pelo modal
        "Adicionar treino", que reaproveita o modal de edição e permite
        selecionar exercícios no mesmo passo). Quando omitidos, o treino
        nasce sem exercícios, como antes.
        """
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        VersaoService._get_versao_editavel(versao_id, user_id, permitir_finalizada=permitir_finalizada)

        nome_treino = (nome_treino or '').strip()
        descricao_treino = (descricao_treino or '').strip()
        if not nome_treino:
            raise ValueError("Nome do treino é obrigatório.")
        if len(nome_treino) > 100:
            raise ValueError("Nome do treino deve ter no máximo 100 caracteres.")
        if len(descricao_treino) > 200:
            raise ValueError("Descrição do treino deve ter no máximo 200 caracteres.")

        BaseService.travar_usuario(user_id)
        repetido = VersaoService._treino_repetido(versao_id, nome_treino, exercicios_raw)
        if repetido:
            return repetido

        treinos_atuais = TreinoVersao.query.filter_by(versao_id=versao_id).count()
        if treinos_atuais >= VersaoService.MAX_TREINOS_POR_VERSAO:
            raise ValueError(
                f"Limite de {VersaoService.MAX_TREINOS_POR_VERSAO} treinos por ficha atingido."
            )

        codigos_em_uso = {
            linha[0] for linha in
            db.session.query(TreinoVersao.codigo).filter_by(versao_id=versao_id).all()
        }

        proximo_codigo = next(
            (c for c in VersaoService._CODIGOS_AUTO if c not in codigos_em_uso), None
        )
        if not proximo_codigo:
            raise ValueError("Não há mais códigos disponíveis para novos treinos.")

        # Validado ANTES de abrir a transação de escrita (mesma ordem usada
        # em salvar_treino_livre): se vier exercício inválido/em excesso,
        # falha limpo sem ter criado o treino pela metade.
        usuarios_ids_validos, bases_ids_validos = ([], [])
        if exercicios_raw:
            usuarios_ids_validos, bases_ids_validos = VersaoService.processar_exercicios_formulario(
                exercicios_raw, user_id
            )
            total_exercicios = len(usuarios_ids_validos) + len(bases_ids_validos)
            if total_exercicios > VersaoService.MAX_EXERCICIOS_POR_TREINO:
                raise ValueError(f"Máximo de {VersaoService.MAX_EXERCICIOS_POR_TREINO} exercícios por treino.")

        try:
            treino_versao = TreinoVersao(
                versao_id=versao_id,
                codigo=proximo_codigo,
                nome_treino=nome_treino,
                descricao_treino=descricao_treino,
                ordem=treinos_atuais
            )
            db.session.add(treino_versao)
            if usuarios_ids_validos or bases_ids_validos:
                db.session.flush()  # garante treino_versao.id antes de associar exercícios
                VersaoService.adicionar_exercicios_a_treino_versao(
                    treino_versao.id, usuarios_ids_validos, bases_ids_validos, observacoes=observacoes,
                    ordem_chaves=VersaoService.chaves_na_ordem_enviada(exercicios_raw), metas=metas,
                )
            db.session.commit()
            logger.info(
                f"Treino {proximo_codigo} adicionado (cadastro livre) à versão {versao_id} "
                f"do usuário {user_id} com {len(usuarios_ids_validos) + len(bases_ids_validos)} exercício(s)"
            )
            return treino_versao
        except ValueError:
            db.session.rollback()
            raise
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao adicionar treino livre à versão {versao_id}")
            raise ValueError("Não foi possível adicionar o treino.")

    @staticmethod
    def _get_treino_versao_editavel(versao_id, treino_versao_id, user_id, permitir_finalizada=False):
        """Garante que o treino_versao_id realmente pertence à versao_id,
        que por sua vez pertence ao user_id, e que a versão não está
        finalizada (a menos que permitir_finalizada=True). Sem este check,
        um usuário autenticado poderia tentar editar/remover um
        treino_versao_id de OUTRO usuário só adivinhando o ID (IDOR)."""
        versao = VersaoService._get_versao_editavel(versao_id, user_id, permitir_finalizada=permitir_finalizada)
        treino_versao = TreinoVersao.query.filter_by(
            id=treino_versao_id, versao_id=versao_id
        ).first()
        if not treino_versao:
            raise ValueError("Treino não encontrado nesta ficha.")
        return versao, treino_versao

    @staticmethod
    def salvar_treino_livre(versao_id, treino_versao_id, nome_treino, descricao_treino,
                             exercicios_raw, user_id=None, observacoes=None, permitir_finalizada=False, metas=None):
        """Atualiza nome/descrição de um treino da versão e substitui a
        lista de exercícios associados (mesma semântica de
        adicionar_exercicios_a_treino_versao: a lista enviada substitui a
        anterior por completo).

        observacoes: dict opcional {"u_<id>": "texto", "b_<id>": "texto"}
        -- mesma convenção usada em editar_treino_versao (aluno), repassado
        direto pra adicionar_exercicios_a_treino_versao, que já trunca em
        60 caracteres."""
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        _, treino_versao = VersaoService._get_treino_versao_editavel(
            versao_id, treino_versao_id, user_id, permitir_finalizada=permitir_finalizada
        )

        nome_treino = (nome_treino or '').strip()
        # None = o formulário não tem mais o campo "Descrição do treino":
        # mantém a que já estava gravada em vez de apagá-la.
        if descricao_treino is None:
            descricao_treino = treino_versao.descricao_treino or ''
        descricao_treino = descricao_treino.strip()
        if not nome_treino:
            raise ValueError("Nome do treino é obrigatório.")
        if len(nome_treino) > 100:
            raise ValueError("Nome do treino deve ter no máximo 100 caracteres.")
        if len(descricao_treino) > 200:
            raise ValueError("Descrição do treino deve ter no máximo 200 caracteres.")

        usuarios_ids_validos, bases_ids_validos = VersaoService.processar_exercicios_formulario(
            exercicios_raw or [], user_id
        )

        total_exercicios = len(usuarios_ids_validos) + len(bases_ids_validos)
        if total_exercicios > VersaoService.MAX_EXERCICIOS_POR_TREINO:
            raise ValueError(f"Máximo de {VersaoService.MAX_EXERCICIOS_POR_TREINO} exercícios por treino.")

        try:
            treino_versao.nome_treino = nome_treino
            treino_versao.descricao_treino = descricao_treino
            VersaoService.adicionar_exercicios_a_treino_versao(
                treino_versao.id, usuarios_ids_validos, bases_ids_validos, observacoes=observacoes,
                ordem_chaves=VersaoService.chaves_na_ordem_enviada(exercicios_raw), metas=metas,
            )
            db.session.commit()
            logger.info(f"Treino {treino_versao.id} (versão {versao_id}) salvo via cadastro livre")
            return treino_versao
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao salvar treino {treino_versao_id} da versão {versao_id}")
            raise ValueError("Não foi possível salvar o treino.")

    @staticmethod
    def remover_treino_livre(versao_id, treino_versao_id, user_id=None, permitir_finalizada=False):
        """Remove um treino (e seus exercícios, via cascade) da versão.

        Bloqueia a remoção se já existir histórico de registro (RegistroTreino)
        para esse treino -- ao contrário dos exercícios da versão (que não têm
        histórico próprio), aqui excluir apagaria dados de treino já registrados
        pelo usuário, então pedimos confirmação fora de banda (a mensagem
        explica o motivo) em vez de perder o histórico silenciosamente. Essa
        trava vale independente de permitir_finalizada -- não existe caso em
        que apagar um treino já registrado é seguro.
        """
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        _, treino_versao = VersaoService._get_treino_versao_editavel(
            versao_id, treino_versao_id, user_id, permitir_finalizada=permitir_finalizada
        )

        tem_registros = db.session.query(RegistroTreino.id).filter_by(
            treino_versao_id=treino_versao_id
        ).first() is not None
        if tem_registros:
            raise ValueError(
                "Esse treino já tem registros salvos e não pode ser removido. "
                "Você pode editar o nome/descrição ou trocar os exercícios, "
                "mas a exclusão não é permitida para não perder seu histórico."
            )

        try:
            db.session.delete(treino_versao)
            db.session.commit()
            logger.info(f"Treino {treino_versao_id} removido da versão {versao_id} (cadastro livre)")
            return True
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao remover treino {treino_versao_id} da versão {versao_id}")
            raise ValueError("Não foi possível remover o treino.")

    @staticmethod
    def finalizar_livre(versao_id, user_id=None):
        """
        Finaliza a versão gravando a data de HOJE (servidor) como
        data_fim -- nunca aceita do cliente.

        Regra de consistência: só permite finalizar se houver pelo menos
        1 treino, e cada treino tiver pelo menos 1 exercício -- do
        contrário a versão ficaria "ativa" mas inutilizável na tela de
        registro diário (RegistroTreino), que depende de
        VersaoService.get_treinos_para_registro/get_exercicios.
        """
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        versao = VersaoService._get_versao_editavel(versao_id, user_id)

        treinos = TreinoVersao.query.filter_by(versao_id=versao_id).all()
        if not treinos:
            raise ValueError("Adicione pelo menos um treino antes de finalizar a ficha.")

        treinos_sem_exercicio = [
            t.codigo for t in treinos if not t.exercicios
        ]
        if treinos_sem_exercicio:
            raise ValueError(
                "Todos os treinos precisam ter pelo menos um exercício antes de finalizar. "
                f"Faltando em: {', '.join(sorted(treinos_sem_exercicio))}."
            )

        try:
            versao.data_fim = data_atual()
            db.session.commit()
            logger.info(f"Versão {versao_id} finalizada (cadastro livre) pelo usuário {user_id}")
            return versao
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao finalizar versão {versao_id}")
            raise ValueError("Não foi possível finalizar a ficha.")

    @staticmethod
    def clonar_versao(versao_id, user_id=None, trocar=False):
        """Cria uma nova versão ATIVA copiando a estrutura (treinos +
        exercícios, com suas observações) de uma versão existente do
        mesmo usuário -- ativa ou finalizada. Não copia nenhum histórico
        de registro (RegistroTreino/HistoricoTreino): a cópia começa
        "zerada", só com a estrutura de treinos.

        Segue a mesma regra de create_livre: só é permitido se o usuário
        não tiver nenhuma versão ativa no momento, ou com trocar=True.
        """
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        origem = VersaoGlobal.query.filter_by(id=versao_id, user_id=user_id).first()
        if not origem:
            raise ValueError("Ficha não encontrada.")

        BaseService.travar_usuario(user_id)
        descricao_clone = f"{origem.descricao} (cópia)"[:200]
        repetida, substituiu_id = VersaoService._liberar_ficha_atual(user_id, trocar, descricao_clone, acao='clonar')
        if repetida:
            return repetida

        try:
            data_inicio = data_atual()
            ultima_versao = db.session.query(func.max(VersaoGlobal.numero_versao)) \
                .filter_by(user_id=user_id).scalar() or 0

            nova_versao = VersaoGlobal(
                numero_versao=ultima_versao + 1,
                descricao=descricao_clone,
                divisao='LIVRE',
                data_inicio=data_inicio,
                data_fim=None,
                user_id=user_id,
                # A validade da cópia acompanha a da versão de origem --
                # data_inicio já reinicia agora, então o prazo (se
                # houver) volta a contar do zero a partir de hoje.
                validade_meses=origem.validade_meses,
                substituiu_id=substituiu_id,
            )
            db.session.add(nova_versao)
            db.session.flush()

            treinos_origem = TreinoVersao.query.filter_by(versao_id=origem.id) \
                .options(joinedload(TreinoVersao.exercicios)) \
                .order_by(TreinoVersao.ordem).all()

            for tv in treinos_origem:
                novo_tv = TreinoVersao(
                    versao_id=nova_versao.id,
                    codigo=tv.codigo,
                    nome_treino=tv.nome_treino,
                    descricao_treino=tv.descricao_treino,
                    ordem=tv.ordem,
                )
                db.session.add(novo_tv)
                db.session.flush()
                for ve in tv.exercicios:
                    db.session.add(VersaoExercicio(
                        treino_versao_id=novo_tv.id,
                        exercicio_usuario_id=ve.exercicio_usuario_id,
                        exercicio_base_id=ve.exercicio_base_id,
                        ordem=ve.ordem,
                        observacao=ve.observacao,
                        meta_series=ve.meta_series,
                        meta_reps_min=ve.meta_reps_min,
                        meta_reps_max=ve.meta_reps_max,
                        meta_carga=ve.meta_carga,
                    ))

            db.session.commit()
            logger.info(f"Versão {versao_id} clonada como {nova_versao.id} (usuário {user_id})")
            return nova_versao
        except ValueError:
            db.session.rollback()
            raise
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao clonar versão {versao_id}")
            raise ValueError("Não foi possível clonar a ficha.")

    @staticmethod
    def clonar_versao_de_professor(versao_id, professor_id, aluno_id, validade_meses='__manter__'):
        """Cria uma nova versão ATIVA para o aluno, copiando a estrutura
        (treinos + exercícios, com observações) de uma versão que
        pertence ao PRÓPRIO PROFESSOR -- diferente de clonar_versao,
        que só clona entre versões do mesmo usuário.

        Regras:
        - a versão de origem precisa pertencer a professor_id;
        - o aluno não pode ter nenhuma versão ativa no momento
          (mesma regra de create_livre/clonar_versao);
        - exercícios do catálogo (exercicio_base_id) são reaproveitados
          direto, por serem compartilhados;
        - exercícios personalizados do professor (exercicio_usuario_id)
          são remapeados para a CÓPIA que o aluno já tem desse mesmo
          exercício (criada automaticamente quando o professor cadastra
          um exercício -- ver ExercicioService._propagar_exercicio_para_alunos).
          Se por algum motivo o aluno ainda não tiver essa cópia (ex:
          exercício criado antes do vínculo profesor/aluno existir), ela
          é criada agora, na hora do clone, seguindo a mesma lógica.
        - validade_meses: prazo de validade (em meses) pra versão do
          aluno, contado a partir de hoje (data da clonagem). Por padrão
          (sentinela '__manter__') acompanha a validade da versão de
          origem do professor; passe um número pra definir um prazo
          diferente pra esse aluno, ou None pra deixar sem prazo.

        Não copia nenhum histórico de registro: a versão clonada começa
        zerada, só com a estrutura de treinos.
        """
        if not professor_id or not aluno_id:
            raise ValueError("Professor e aluno são obrigatórios.")

        origem = VersaoGlobal.query.filter_by(id=versao_id, user_id=professor_id).first()
        if not origem:
            raise ValueError("Ficha não encontrada.")

        if validade_meses == '__manter__':
            validade_meses = origem.validade_meses
        else:
            validade_meses = VersaoService._validar_validade_meses(validade_meses)

        BaseService.travar_usuario(aluno_id)
        versao_atual_aluno = VersaoService.get_ativa(user_id=aluno_id)
        if versao_atual_aluno:
            raise ValueError(
                f"O aluno já tem uma ficha ativa (v{versao_atual_aluno.numero_versao} - "
                f"{versao_atual_aluno.descricao}). Finalize-a antes de clonar outra."
            )

        try:
            data_inicio = data_atual()
            ultima_versao = db.session.query(func.max(VersaoGlobal.numero_versao)) \
                .filter_by(user_id=aluno_id).scalar() or 0

            descricao_clone = origem.descricao[:200]

            nova_versao = VersaoGlobal(
                numero_versao=ultima_versao + 1,
                descricao=descricao_clone,
                divisao='LIVRE',
                data_inicio=data_inicio,
                data_fim=None,
                user_id=aluno_id,
                validade_meses=validade_meses,
            )
            db.session.add(nova_versao)
            db.session.flush()

            treinos_origem = TreinoVersao.query.filter_by(versao_id=origem.id) \
                .options(joinedload(TreinoVersao.exercicios)) \
                .order_by(TreinoVersao.ordem).all()

            # Cache local pra não repetir a busca/criação da cópia do
            # aluno quando o mesmo exercício do professor aparece em
            # mais de um treino da versão clonada.
            cache_exercicio_aluno = {}

            for tv in treinos_origem:
                novo_tv = TreinoVersao(
                    versao_id=nova_versao.id,
                    codigo=tv.codigo,
                    nome_treino=tv.nome_treino,
                    descricao_treino=tv.descricao_treino,
                    ordem=tv.ordem,
                )
                db.session.add(novo_tv)
                db.session.flush()
                for ve in tv.exercicios:
                    exercicio_usuario_id_aluno = None
                    if ve.exercicio_usuario_id is not None:
                        exercicio_usuario_id_aluno = VersaoService._resolver_exercicio_do_aluno(
                            ve.exercicio_usuario_id, professor_id, aluno_id, cache_exercicio_aluno
                        )
                        if exercicio_usuario_id_aluno is None:
                            # Exercício de origem sumiu ou não pôde ser
                            # copiado -- pula esse item em vez de deixar
                            # a versão inteira falhar.
                            continue

                    db.session.add(VersaoExercicio(
                        treino_versao_id=novo_tv.id,
                        exercicio_usuario_id=exercicio_usuario_id_aluno,
                        exercicio_base_id=ve.exercicio_base_id,
                        ordem=ve.ordem,
                        observacao=ve.observacao,
                        meta_series=ve.meta_series,
                        meta_reps_min=ve.meta_reps_min,
                        meta_reps_max=ve.meta_reps_max,
                        meta_carga=ve.meta_carga,
                    ))

            db.session.commit()
            logger.info(
                f"Versão {versao_id} do professor {professor_id} clonada como "
                f"{nova_versao.id} para o aluno {aluno_id}"
            )
            return nova_versao
        except ValueError:
            db.session.rollback()
            raise
        except Exception:
            db.session.rollback()
            logger.exception(
                f"Erro ao clonar versão {versao_id} do professor {professor_id} para o aluno {aluno_id}"
            )
            raise ValueError("Não foi possível clonar a ficha para o aluno.")

    @staticmethod
    def _resolver_exercicio_do_aluno(exercicio_professor_id, professor_id, aluno_id, cache):
        """Retorna o id do ExercicioUsuario do ALUNO equivalente a
        exercicio_professor_id (que pertence ao professor). Reaproveita
        a cópia já existente (copiado_de_exercicio_id) ou cria uma nova,
        na mesma linha do que ExercicioService._propagar_exercicio_para_alunos
        já faz quando o professor cadastra um exercício."""
        from models import ExercicioUsuario

        if exercicio_professor_id in cache:
            return cache[exercicio_professor_id]

        exercicio_professor = db.session.get(ExercicioUsuario, exercicio_professor_id)
        if not exercicio_professor or exercicio_professor.usuario_id != professor_id:
            cache[exercicio_professor_id] = None
            return None

        copia = ExercicioUsuario.query.filter_by(
            usuario_id=aluno_id,
            copiado_de_professor_id=professor_id,
            copiado_de_exercicio_id=exercicio_professor_id,
        ).first()

        if not copia:
            copia = ExercicioUsuario.query.filter(
                ExercicioUsuario.usuario_id == aluno_id,
                func.lower(ExercicioUsuario.nome) == exercicio_professor.nome.lower(),
            ).first()

        if not copia:
            copia = ExercicioUsuario(
                usuario_id=aluno_id,
                nome=exercicio_professor.nome,
                descricao=exercicio_professor.descricao,
                musculo_id=exercicio_professor.musculo_id,
                observacoes=exercicio_professor.observacoes,
                modo_registro=exercicio_professor.modo_registro,  # cardio continua cardio
                copiado_de_professor_id=professor_id,
                copiado_de_exercicio_id=exercicio_professor_id,
            )
            db.session.add(copia)
            db.session.flush()

        elif (copia.copiado_de_exercicio_id == exercicio_professor_id
              and copia.modo_registro != exercicio_professor.modo_registro
              and not RegistroTreino.query.filter_by(exercicio_usuario_id=copia.id).first()):
            # Cópias feitas até 30/12/2026 nasciam sempre como "carga". Com
            # treino registrado não muda: o histórico é daquele tipo.
            copia.modo_registro = exercicio_professor.modo_registro

        cache[exercicio_professor_id] = copia.id
        return copia.id

    @staticmethod
    def aplicar_plano_padrao_ao_aluno(aluno_id):
        """Dá ao usuário recém-cadastrado (aluno ou professor -- o professor
        também treina por conta própria) uma cópia do PLANO PADRÃO definido
        pelo admin (ConfiguracaoApp.versao_padrao_id): uma nova versão
        ATIVA com os mesmos treinos, exercícios e observações do modelo.

        A cópia é totalmente independente do modelo: depois dela o aluno
        edita treinos/exercícios pelas telas de sempre ("Cadastrar
        Treinos"), sem afetar o modelo nem outros alunos, e mudanças
        futuras no modelo NÃO chegam a quem já recebeu a cópia.
        - exercícios do catálogo (exercicio_base_id) são reaproveitados
          direto, por serem compartilhados;
        - exercícios personalizados do admin (exercicio_usuario_id) viram
          exercícios próprios do aluno, SEM vínculo com o original
          (copiado_de_* fica vazio -- não é professor, então nenhuma
          propagação de edição se aplica).

        Feita para rodar DENTRO da transação do cadastro: usa flush +
        SAVEPOINT, nunca commit -- quem chama (auth_routes.register)
        confirma tudo de uma vez. NUNCA levanta exceção: se não houver
        plano padrão configurado, ou qualquer coisa falhar, o cadastro
        segue normalmente e o aluno só começa sem versão (como sempre
        foi). Retorna a nova VersaoGlobal, ou None se nada foi aplicado.
        """
        from models import ExercicioUsuario
        from services.configuracao_service import ConfiguracaoService

        try:
            versao_padrao_id = ConfiguracaoService.get_versao_padrao_id()
            if not versao_padrao_id:
                return None

            origem = db.session.get(VersaoGlobal, versao_padrao_id)
            if not origem:
                return None

            # Nunca cria uma segunda versão ativa por cima de uma existente
            # (mesma regra de create_livre/clonar_versao*).
            if VersaoService.get_ativa(user_id=aluno_id):
                return None

            treinos_origem = TreinoVersao.query.filter_by(versao_id=origem.id) \
                .options(joinedload(TreinoVersao.exercicios)) \
                .order_by(TreinoVersao.ordem).all()
            if not any(tv.exercicios for tv in treinos_origem):
                logger.warning(
                    f"Plano padrão (versão {origem.id}) sem exercícios -- "
                    f"aluno {aluno_id} começa sem versão"
                )
                return None

            with db.session.begin_nested():
                ultima_versao = db.session.query(func.max(VersaoGlobal.numero_versao)) \
                    .filter_by(user_id=aluno_id).scalar() or 0

                nova_versao = VersaoGlobal(
                    numero_versao=ultima_versao + 1,
                    descricao=origem.descricao[:200],
                    divisao='LIVRE',
                    data_inicio=data_atual(),
                    data_fim=None,
                    user_id=aluno_id,
                    validade_meses=origem.validade_meses,
                )
                db.session.add(nova_versao)
                db.session.flush()

                # Mesmo exercício do admin em mais de um treino -> uma
                # única cópia do aluno, reaproveitada.
                copias_do_aluno = {}

                def _exercicio_do_aluno(exercicio_admin_id):
                    if exercicio_admin_id in copias_do_aluno:
                        return copias_do_aluno[exercicio_admin_id]
                    ex_admin = db.session.get(ExercicioUsuario, exercicio_admin_id)
                    if not ex_admin or ex_admin.usuario_id != origem.user_id:
                        copias_do_aluno[exercicio_admin_id] = None
                        return None
                    copia = ExercicioUsuario(
                        usuario_id=aluno_id,
                        nome=ex_admin.nome,
                        descricao=ex_admin.descricao,
                        musculo_id=ex_admin.musculo_id,
                        observacoes=ex_admin.observacoes,
                        modo_registro=ex_admin.modo_registro,
                    )
                    db.session.add(copia)
                    db.session.flush()
                    copias_do_aluno[exercicio_admin_id] = copia.id
                    return copia.id

                for tv in treinos_origem:
                    novo_tv = TreinoVersao(
                        versao_id=nova_versao.id,
                        codigo=tv.codigo,
                        nome_treino=tv.nome_treino,
                        descricao_treino=tv.descricao_treino,
                        ordem=tv.ordem,
                    )
                    db.session.add(novo_tv)
                    db.session.flush()
                    for ve in tv.exercicios:
                        exercicio_usuario_id_aluno = None
                        if ve.exercicio_usuario_id is not None:
                            exercicio_usuario_id_aluno = _exercicio_do_aluno(ve.exercicio_usuario_id)
                            if exercicio_usuario_id_aluno is None:
                                continue  # exercício de origem sumiu -- pula só este item
                        db.session.add(VersaoExercicio(
                            treino_versao_id=novo_tv.id,
                            exercicio_usuario_id=exercicio_usuario_id_aluno,
                            exercicio_base_id=ve.exercicio_base_id,
                            ordem=ve.ordem,
                            observacao=ve.observacao,
                            meta_series=ve.meta_series,  # T4: a meta vem junto
                            meta_reps_min=ve.meta_reps_min,
                            meta_reps_max=ve.meta_reps_max,
                            meta_carga=ve.meta_carga,
                        ))

            logger.info(
                f"Plano padrão (versão {origem.id}) aplicado ao aluno {aluno_id} "
                f"como versão {nova_versao.id}"
            )
            return nova_versao
        except Exception:
            # begin_nested() já reverteu o SAVEPOINT; o resto da transação
            # do cadastro (usuário, trial, aceite) continua intacto.
            logger.exception(f"Erro ao aplicar plano padrão ao aluno {aluno_id}")
            return None

    @staticmethod
    def ficha_vazia(versao_id):
        """True se nenhum treino da ficha tem exercício (ou não há treinos)."""
        return db.session.query(VersaoExercicio.id).join(
            TreinoVersao, TreinoVersao.id == VersaoExercicio.treino_versao_id
        ).filter(TreinoVersao.versao_id == versao_id).first() is None

    @staticmethod
    def excluir_versao(versao_id, user_id=None):
        """Exclui uma versão inteira (e seus treinos/exercícios, via
        cascade). Só é permitido para versão já FINALIZADA (a versão
        ativa precisa ser finalizada antes) ou para a ativa que ainda está
        vazia -- finalizar exige exercícios, então uma ficha criada por
        engano não tinha saída: nem finalizava, nem excluía, nem deixava
        criar outra. Em qualquer caso, somente se não existir nenhum RegistroTreino vinculado:
        histórico de treino já registrado nunca é apagado por aqui.
        """
        user_id = user_id or BaseService.get_current_user_id()
        if not user_id:
            raise ValueError("Usuário não autenticado.")

        versao = VersaoGlobal.query.filter_by(id=versao_id, user_id=user_id).first()
        if not versao:
            raise ValueError("Ficha não encontrada.")

        if versao.data_fim is None and not VersaoService.ficha_vazia(versao_id):
            raise ValueError("Não é possível excluir a ficha ativa. Finalize-a primeiro.")

        tem_registros = db.session.query(RegistroTreino.id).filter_by(
            versao_id=versao_id
        ).first() is not None
        if tem_registros:
            raise ValueError(
                "Esta ficha tem treinos já registrados e não pode ser excluída, "
                "para não perder seu histórico."
            )

        try:
            db.session.delete(versao)
            db.session.commit()
            logger.info(f"Versão {versao_id} excluída pelo usuário {user_id}")
            return True
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao excluir versão {versao_id}")
            raise ValueError("Não foi possível excluir a ficha.")

    DIAS_PARA_VOLTAR_A_FICHA = 7

    @staticmethod
    def ficha_para_voltar(user_id):
        """Ficha encerrada que ainda dá para reativar (desfazer a troca), ou
        None. É a última encerrada, há até DIAS_PARA_VOLTAR_A_FICHA. Com outra
        ficha ativa, só se foi a própria pessoa que trocou esta por ela
        (substituiu_id) e ela não tem treino registrado: voltar apaga a nova,
        e isso não pode custar histórico nem o trabalho do professor."""
        anterior = VersaoGlobal.query.filter(
            VersaoGlobal.user_id == user_id, VersaoGlobal.data_fim.isnot(None),
        ).order_by(VersaoGlobal.data_fim.desc(), VersaoGlobal.id.desc()).first()
        if anterior is None or anterior.data_fim < data_atual() - timedelta(days=VersaoService.DIAS_PARA_VOLTAR_A_FICHA):
            return None
        for nova in VersaoGlobal.query.filter_by(user_id=user_id, data_fim=None).all():
            if nova.substituiu_id != anterior.id or RegistroTreino.query.filter_by(versao_id=nova.id).first():
                return None
        return anterior

    @staticmethod
    def voltar_para_ficha(versao_id, user_id):
        """Desfaz a troca: a ficha volta a ser a ativa (a mesma, sem cópia) e a
        que entrou no lugar é apagada. Recebe o id, e não "a anterior", para
        um toque repetido não desfazer também a troca de antes."""
        BaseService.travar_usuario(user_id)
        versao = VersaoGlobal.query.filter_by(id=versao_id, user_id=user_id).first()
        if versao is None:
            raise ValueError("Ficha não encontrada.")
        if versao.data_fim is None:
            return versao   # toque duplo: já voltou
        permitida = VersaoService.ficha_para_voltar(user_id)
        if permitida is None or permitida.id != versao.id:
            raise ValueError("Não dá mais para voltar para esta ficha. Você pode clonar ela em Minhas fichas.")
        try:
            for nova in VersaoGlobal.query.filter_by(user_id=user_id, data_fim=None).all():
                db.session.delete(nova)
            versao.data_fim = None
            db.session.commit()
            logger.info(f"Ficha {versao_id} reativada pelo usuário {user_id} (troca desfeita)")
            return versao
        except Exception:
            db.session.rollback()
            logger.exception(f"Erro ao reativar a ficha {versao_id}")
            raise ValueError("Não foi possível voltar para a ficha.")

    # Quantos dias antes do vencimento o alerta de expiração dispara
    # (ver alertar_expiracoes). Uma janela só, não é obrigatório rodar o
    # cron diariamente pra pegar a versão -- ver alerta_expiracao_
    # enviado_em, que evita alertar a mesma expiração mais de uma vez.
    LIMIAR_DIAS_ALERTA_EXPIRACAO = 15

    @staticmethod
    def alertar_expiracoes():
        """Varre todas as versões ATIVAS com validade definida
        (data_fim IS NULL, validade_meses preenchido) ainda não
        alertadas (alerta_expiracao_enviado_em IS NULL) e que já
        entraram na janela de alerta (LIMIAR_DIAS_ALERTA_EXPIRACAO) --
        inclusive se já passou do prazo (dias_para_expirar negativo),
        pra cobrir o caso do cron não ter rodado bem na hora certa.

        Notifica o próprio dono da versão (aluno, ou o professor quando
        a versão é dele mesmo) e, se houver um professor vinculado,
        notifica o professor também sobre o aluno. Marca
        alerta_expiracao_enviado_em pra nunca repetir o alerta da mesma
        expiração.

        Pensado pra rodar 1x por dia via Railway Cron (comando CLI
        "versoes-alertar-expiracao", ver app.py). Retorna quantas
        versões foram alertadas.
        """
        from services.notificacao_service import NotificacaoService

        candidatas = VersaoGlobal.query.filter(
            VersaoGlobal.data_fim.is_(None),
            VersaoGlobal.validade_meses.isnot(None),
            VersaoGlobal.alerta_expiracao_enviado_em.is_(None),
        ).all()

        total_alertadas = 0
        for versao in candidatas:
            dias = versao.dias_para_expirar
            if dias is None or dias > VersaoService.LIMIAR_DIAS_ALERTA_EXPIRACAO:
                continue

            dono = versao.usuario
            if not dono:
                continue

            if dias > 1:
                prazo_txt = f"vence em {dias} dias"
            elif dias == 1:
                prazo_txt = "vence amanhã"
            elif dias == 0:
                prazo_txt = "vence hoje"
            else:
                prazo_txt = f"venceu há {abs(dias)} dia(s)"

            nome_dono = dono.nome_completo or dono.username
            url_versao = f"/aluno/versao/{versao.id}"

            try:
                # Sempre notifica o dono da versão (aluno auto-gerido ou
                # professor treinando por conta própria).
                NotificacaoService.criar_ou_agrupar(
                    destinatario_id=dono.id,
                    remetente_id=None,
                    tipo='versao_expirando',
                    titulo='Sua ficha de treino está expirando',
                    mensagem=f"Sua ficha v{versao.numero_versao} ({versao.descricao}) {prazo_txt}.",
                    url=url_versao,
                    chave_agrupamento=f"versao_expirando:{versao.id}",
                )

                # E, se houver um professor vinculado a esse dono, avisa
                # o professor também -- ele que definiu/acompanha o
                # plano do aluno.
                professor = BaseService.get_professor_do_aluno(dono.id)
                if professor:
                    NotificacaoService.criar_ou_agrupar(
                        destinatario_id=professor.id,
                        remetente_id=None,
                        tipo='versao_expirando',
                        titulo='Ficha de um aluno está expirando',
                        mensagem=f"A ficha v{versao.numero_versao} de {nome_dono} {prazo_txt}.",
                        url=f"/professor/aluno/{dono.id}/versao/{versao.id}",
                        chave_agrupamento=f"versao_expirando_professor:{versao.id}",
                    )

                versao.alerta_expiracao_enviado_em = datetime.now(timezone.utc)
                db.session.commit()
                total_alertadas += 1
            except Exception:
                db.session.rollback()
                logger.exception(f"Erro ao alertar expiração da versão {versao.id}")

        return total_alertadas
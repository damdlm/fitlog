"""Serviço para operações com exercícios - Versão com tabelas base compartilhadas"""

from models import db, ExercicioSistema, ExercicioUsuario, ExercicioCustomizado, Musculo, VersaoExercicio, RegistroTreino
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy import func, or_
from .base_service import BaseService, SEGUNDOS_TOQUE_DUPLO   # ← importação direta
from services.cardio import MODO_CARGA, MODOS_REGISTRO
from services.musculo_service import MusculoService
from utils.format_utils import _agora_brasil
import logging
import re
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

NOME_EXERCICIO_MAX = 200  # exercicios_usuario.nome


def erro_nome_exercicio(nome):
    """Mensagem se o nome não serve para um exercício, ou None. Editar
    aceitava nome em branco: o exercício ficava sem nome nas fichas."""
    if not (nome or '').strip():
        return 'Nome do exercício é obrigatório!'
    if len(nome.strip()) > NOME_EXERCICIO_MAX:
        return f'Nome muito longo (máximo {NOME_EXERCICIO_MAX} caracteres).'
    return None


class ExercicioService(BaseService):
    """Gerencia operações relacionadas a exercícios com tabelas base compartilhadas"""
    
    # =============================================
    # MÉTODOS PARA EXERCÍCIOS BASE (CATÁLOGO GLOBAL)
    # =============================================
    
    @staticmethod
    def buscar_por_chaves(chaves, user_id):
        """Busca exercícios por chave prefixada ("u_5", "b_12", ...), pra
        uso em exercícios AVULSOS -- lançados só numa sessão específica de
        registro de treino, sem fazer parte da lista oficial do treino
        (ver VersaoExercicio/get_exercicios). Retorna um dict {chave: ex},
        já com os mesmos atributos extras que get_exercicios() adiciona
        (tipo/prefixo/musculo/descricao_completa/musculos_secundarios_lista)
        pra reaproveitar o mesmo card Jinja da tela de registro sem
        precisar de um template à parte -- só que aqui marcados como
        avulso=True, pro template saber que pode mostrar o botão de
        remover (não faz sentido num exercício oficial do treino).

        IDOR: chave "u_*" só resolve se o exercício pertencer a user_id
        (mesma validação que get_exercicios faz pros oficiais) -- chave
        "b_*" é catálogo global, sem dono, não precisa desse check.
        """
        resultado = {}
        if not chaves:
            return resultado

        usuario_ids = []
        base_ids = []
        for chave in chaves:
            # chave vem de request.args/form (usuário pode digitar
            # qualquer coisa na URL) -- ignora silenciosamente qualquer
            # coisa que não seja "u_<número>"/"b_<número>" em vez de
            # deixar o int() explodir e derrubar a página inteira com
            # um 500.
            if not chave or not isinstance(chave, str):
                continue
            if chave.startswith('u_') and chave[2:].isdecimal():
                usuario_ids.append(int(chave[2:]))
            elif chave.startswith('b_') and chave[2:].isdecimal():
                base_ids.append(int(chave[2:]))

        with db.session.no_autoflush:
            if usuario_ids:
                ex_usuario = ExercicioUsuario.query.filter(
                    ExercicioUsuario.id.in_(usuario_ids),
                    ExercicioUsuario.usuario_id == user_id
                ).options(joinedload(ExercicioUsuario.musculo_ref)).all()
                for ex in ex_usuario:
                    ex.tipo = 'usuario'
                    ex.prefixo = 'u_'
                    ex.musculo_nome = ex.musculo_ref.nome_exibicao if ex.musculo_ref else 'N/A'
                    ex.musculo = ex.musculo_nome
                    ex.observacao_treino = None
                    ex.meta_treino = (None, None, None, None)  # avulso: fora da ficha, sem meta
                    ex.descricao_completa = (ex.descricao or '').strip()
                    ex.musculos_secundarios_lista = []
                    ex.avulso = True
                    db.session.expunge(ex)
                    resultado[f'u_{ex.id}'] = ex

            if base_ids:
                ex_base = ExercicioSistema.query.filter(
                    ExercicioSistema.id.in_(base_ids)
                ).all()
                for ex in ex_base:
                    ex.tipo = 'base'
                    ex.prefixo = 'b_'
                    ex.musculo = ex.musculo_principal or 'N/A'
                    ex.observacao_treino = None
                    ex.meta_treino = (None, None, None, None)  # avulso: fora da ficha, sem meta
                    ex.descricao_completa = (ex.instrucao_pt or '').strip()
                    ex.musculos_secundarios_lista = ex.musculos_secundarios or []
                    ex.avulso = True
                    db.session.expunge(ex)
                    resultado[f'b_{ex.id}'] = ex

        return resultado

    # =============================================
    # MÉTODOS PARA EXERCÍCIOS DO USUÁRIO (CATÁLOGO PESSOAL)
    # =============================================
    
    @staticmethod
    def get_by_id(exercicio_id, user_id=None, load_relations=False):
        """
        Retorna um exercício pelo ID.
        Busca primeiro em ExercicioBase (global), depois em ExercicioUsuario (do usuário).
        """
        try:
            if user_id is None:
                user_id = BaseService.get_current_user_id()
    
            # Buscar no catálogo global
            query_base = ExercicioSistema.query
            
            with db.session.no_autoflush:
                exercicio_base = query_base.get(exercicio_id)

                if exercicio_base:
                    exercicio_base.tipo = 'base'
                    exercicio_base.prefixo = 'b_'
                    exercicio_base.is_custom = False
                    # músculo principal = alvo do catálogo (ver ExercicioSistema.musculo_principal)
                    exercicio_base.musculo = exercicio_base.musculo_principal or 'Não especificado'
                    db.session.expunge(exercicio_base)
                    return exercicio_base

                # Buscar nos exercícios do usuário
                if user_id:
                    query_usuario = ExercicioUsuario.query.filter_by(
                        id=exercicio_id, usuario_id=user_id
                    )
                    if load_relations:
                        query_usuario = query_usuario.options(joinedload(ExercicioUsuario.musculo_ref))

                    exercicio_usuario = query_usuario.first()

                    if exercicio_usuario:
                        exercicio_usuario.tipo = 'usuario'
                        exercicio_usuario.prefixo = 'u_'
                        exercicio_usuario.is_custom = True
                        if exercicio_usuario.musculo_ref:
                            exercicio_usuario.musculo_nome = exercicio_usuario.musculo_ref.nome_exibicao
                            exercicio_usuario.musculo = exercicio_usuario.musculo_nome
                        return exercicio_usuario
    
            return None
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar exercício {exercicio_id}")
            return None

    @staticmethod
    def nomes_por_chaves(chaves, user_id):
        """[nome, ...] na ordem das chaves ("b_12", "u_5"); chave que não
        resolve volta como veio. Lê só os exercícios pedidos."""
        achados = ExercicioService.buscar_por_chaves(chaves, user_id)
        return [achados[c].nome if c in achados else c for c in chaves]

    @staticmethod
    def assinatura_do_catalogo(user_id):
        """Muda quando muda qualquer coisa que as listas do catálogo mostram
        (ver utils/resposta_etag.py). Só colunas, sem montar objetos."""
        B, U = ExercicioSistema, ExercicioUsuario
        base = db.session.query(B.id, B.nome, B.nicknames, B.alvo, B.grupo_muscular, B.modo_registro,
                                B.gif_url, B.instrucao_pt).order_by(B.id).all()
        proprios = db.session.query(U).options(joinedload(U.musculo_ref)).filter_by(usuario_id=user_id).order_by(U.id).all()
        return ([tuple(b) for b in base],
                [(u.id, u.nome, u.descricao, u.modo_registro, u.musculo_id,
                  u.musculo_ref.nome_exibicao if u.musculo_ref else None) for u in proprios])

    @staticmethod
    def get_exercicios_completos(user_id=None, com_registros=True, so_personalizados=False):
        """Catálogo + exercícios próprios. `com_registros=False` quando a tela
        não mostra a contagem de registros (evita ler todo o histórico do
        aluno); `so_personalizados=True` deixa o catálogo de fora."""
        try:
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return []
    
            from models import Musculo  # ← CORRIGIDO (era Muscolo)

            # IMPORTANTE: esta função é só leitura (monta uma listagem para a
            # tela), mas "musculo_nome" (em ExercicioBase) e "musculo_ref"
            # (nos dois modelos) são coluna/relacionamento REAIS do banco.
            # Atribuir valores a eles marcava o objeto como "sujo" na sessão
            # do SQLAlchemy. Como essa função roda a cada carregamento de
            # página, isso acumulava um lote de UPDATEs pendentes no catálogo
            # global — e a query seguinte (.all()) disparava um autoflush que
            # tentava gravá-los todos de uma vez, disputando locks com outras
            # requisições simultâneas até estourar o timeout do worker
            # (era exatamente esse o crash: WORKER TIMEOUT dentro do
            # get_exercicios_completos).
            #
            # A correção: continuamos calculando o nome de exibição do
            # músculo do mesmo jeito (sem mudar o que aparece na tela), mas
            # damos expunge() nos objetos assim que terminamos de montá-los.
            # Isso os desliga da sessão — os atributos continuam acessíveis
            # normalmente nos templates, só que o SQLAlchemy nunca mais tenta
            # gravar essas mudanças no banco.
            with db.session.no_autoflush:
                # Exercícios base (catálogo global — exercicios_sistema)
                exercicios_base = [] if so_personalizados else \
                    ExercicioSistema.query.order_by(ExercicioSistema.nome).all()

                # Templates fazem exercicio.registros|length. Como isso é lazy,
                # o expunge() logo abaixo quebraria essa leitura com
                # DetachedInstanceError. Carregamos aqui manualmente, já
                # filtrado por user_id — importante para exercicios_base, que
                # é catálogo global: sem esse filtro, exercicio.registros
                # contaria registros de TODOS os usuários, não só deste.
                base_ids = [ex.id for ex in exercicios_base]
                registros_base_map = {}
                if base_ids and com_registros:
                    regs = RegistroTreino.query.filter(
                        RegistroTreino.user_id == user_id,
                        RegistroTreino.exercicio_base_id.in_(base_ids)
                    ).all()
                    for r in regs:
                        registros_base_map.setdefault(r.exercicio_base_id, []).append(r)

                for ex in exercicios_base:
                    ex.tipo = 'base'
                    ex.prefixo = 'b_'
                    ex.is_custom = False
                    # musculo_nome já é property (= musculo_principal); só setamos "musculo"
                    ex.musculo = ex.musculo_principal or 'Não especificado'
                    if com_registros:
                        set_committed_value(ex, 'registros', registros_base_map.get(ex.id, []))
                    db.session.expunge(ex)

                # Exercícios do usuário (customizados)
                exercicios_usuario = ExercicioUsuario.query.options(
                    joinedload(ExercicioUsuario.musculo_ref)
                ).filter_by(usuario_id=user_id).order_by(ExercicioUsuario.nome).all()

                usuario_ids = [ex.id for ex in exercicios_usuario]
                registros_usuario_map = {}
                if usuario_ids and com_registros:
                    regs = RegistroTreino.query.filter(
                        RegistroTreino.user_id == user_id,
                        RegistroTreino.exercicio_usuario_id.in_(usuario_ids)
                    ).all()
                    for r in regs:
                        registros_usuario_map.setdefault(r.exercicio_usuario_id, []).append(r)

                for ex in exercicios_usuario:
                    ex.tipo = 'usuario'
                    ex.prefixo = 'u_'
                    ex.is_custom = True
                    musculo_ref = ex.musculo_ref
                    if not musculo_ref and ex.musculo_id:
                        musculo_ref = db.session.get(Musculo, ex.musculo_id)
                    ex.musculo_nome = musculo_ref.nome_exibicao if musculo_ref else 'Não especificado'
                    ex.musculo = ex.musculo_nome
                    if com_registros:
                        set_committed_value(ex, 'registros', registros_usuario_map.get(ex.id, []))
                    db.session.expunge(ex)

            resultado = exercicios_base + exercicios_usuario
            resultado.sort(key=lambda x: x.nome.lower())
            return resultado
        except Exception as e:
            BaseService.handle_error(e, "Erro ao buscar exercícios completos")
            return []

    @staticmethod
    def get_exercicios_dos_treinos(user_id=None):
        """
        Retorna somente os exercícios que estão de fato associados a algum
        treino do usuário (via versao_exercicios / treinos_versao), em
        qualquer versão já criada.

        Diferente de get_exercicios_completos(), que retorna TODO o
        catálogo global (exercicios_base) + catálogo pessoal, esta função
        evita trazer exercícios que nunca foram adicionados a um treino.
        Usada pela Tabela de Progresso.
        """
        try:
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return []

            from models import Musculo, VersaoGlobal, TreinoVersao

            # Todas as associações exercício <-> treino do usuário,
            # em todas as versões (para manter o histórico completo),
            # da mais recente para a mais antiga.
            ve_rows = (
                db.session.query(VersaoExercicio, TreinoVersao)
                .join(TreinoVersao, VersaoExercicio.treino_versao_id == TreinoVersao.id)
                .join(VersaoGlobal, TreinoVersao.versao_id == VersaoGlobal.id)
                .filter(VersaoGlobal.user_id == user_id)
                .order_by(VersaoGlobal.data_inicio.desc())
                .all()
            )

            # Mantém o treino_versao mais recente de cada exercício (um
            # exercício pode ter mudado de treino entre versões diferentes)
            usuario_map = {}
            base_map = {}
            treinos_by_id = {}
            for ve, treino_versao in ve_rows:
                treinos_by_id[treino_versao.id] = treino_versao
                if ve.exercicio_usuario_id is not None:
                    usuario_map.setdefault(ve.exercicio_usuario_id, treino_versao.id)
                elif ve.exercicio_base_id is not None:
                    base_map.setdefault(ve.exercicio_base_id, treino_versao.id)

            exercicios = []

            # Mesmo cuidado de get_exercicios_completos: leitura não pode
            # mutar coluna/relacionamento reais (musculo_nome em
            # ExercicioBase, musculo_ref nos dois modelos) sem depois dar
            # expunge — senão o autoflush da próxima query tenta gravar tudo
            # isso no catálogo global e trava sob concorrência.
            with db.session.no_autoflush:
                if usuario_map:
                    ex_usuario = ExercicioUsuario.query.filter(
                        ExercicioUsuario.id.in_(usuario_map.keys())
                    ).options(joinedload(ExercicioUsuario.musculo_ref)).all()

                    for ex in ex_usuario:
                        ex.tipo = 'usuario'
                        ex.prefixo = 'u_'
                        ex.is_custom = True
                        ex.treino_id = usuario_map.get(ex.id, "")
                        ex.treino_ref = treinos_by_id.get(ex.treino_id)
                        musculo_ref = ex.musculo_ref
                        if not musculo_ref and ex.musculo_id:
                            musculo_ref = db.session.get(Musculo, ex.musculo_id)
                        ex.musculo_nome = musculo_ref.nome_exibicao if musculo_ref else 'Não especificado'
                        ex.musculo = ex.musculo_nome
                        db.session.expunge(ex)
                        exercicios.append(ex)

                if base_map:
                    ex_base = ExercicioSistema.query.filter(
                        ExercicioSistema.id.in_(base_map.keys())
                    ).all()

                    for ex in ex_base:
                        ex.tipo = 'base'
                        ex.prefixo = 'b_'
                        ex.is_custom = False
                        ex.treino_id = base_map.get(ex.id, "")
                        ex.treino_ref = treinos_by_id.get(ex.treino_id)
                        ex.musculo = ex.musculo_principal or 'Não especificado'
                        db.session.expunge(ex)
                        exercicios.append(ex)

            exercicios.sort(key=lambda x: x.nome.lower())
            return exercicios
        except Exception as e:
            BaseService.handle_error(e, "Erro ao buscar exercícios dos treinos")
            return []

    @staticmethod
    def get_by_treino(treino_id, user_id=None):
        """
        Retorna os exercícios de um treino na VERSÃO ATIVA do usuário
        """
        try:
            from services.versao_service import VersaoService
            from services.treino_service import TreinoService
            from datetime import datetime
            
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                logger.warning("Tentativa de buscar exercícios sem usuário logado")
                return []
            
            # Buscar o treino para obter o código (A, B, C...)
            treino = TreinoService.get_by_id(treino_id, user_id=user_id)
            if not treino:
                logger.warning(f"Treino {treino_id} não encontrado para usuário {user_id}")
                return []
            
            # Buscar a versão ativa na data atual
            versao_ativa = VersaoService.get_ativa_por_data(
                _agora_brasil().date(),
                user_id=user_id
            )
            
            if not versao_ativa:
                logger.info(f"Usuário {user_id} não tem versão ativa")
                return []
            
            # Buscar exercícios do treino APENAS na versão ativa
            exercicios = VersaoService.get_exercicios(
                versao_ativa.id,
                treino_codigo=treino.codigo,  # ← usa o código do treino (A, B, C...)
                user_id=user_id
            )
            
            logger.debug(f"Encontrados {len(exercicios)} exercícios para treino {treino.codigo} na versão ativa")
            return exercicios
            
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao buscar exercícios do treino {treino_id}")
            return []

    # =============================================
    # MÉTODOS PARA ADICIONAR/REMOVER EXERCÍCIOS DO USUÁRIO
    # =============================================
    
    @staticmethod
    def criar_exercicio_customizado(user_id, nome, musculo_nome, descricao='', modo_registro=None):
        """
        Cria um novo exercício customizado para o usuário.

        Se quem está criando é um PROFESSOR, o mesmo exercício também é
        copiado automaticamente pra cada aluno vinculado a ele (ativo),
        pra que os alunos possam usar o mesmo exercício nos treinos
        deles -- ver copiado_de_professor_id. As cópias são
        independentes: viram exercícios normais do próprio aluno,
        editáveis/removíveis por ele sem afetar o exercício original do
        professor (e vice-versa).
        """
        try:
            nome = nome.strip()[:NOME_EXERCICIO_MAX]
            modo = modo_registro if modo_registro in MODOS_REGISTRO else MODO_CARGA
            BaseService.travar_usuario(user_id)
            musculo = MusculoService.get_or_create(musculo_nome)
            # Toque duplo: o mesmo exercício criado há poucos segundos já é a resposta.
            repetido = ExercicioCustomizado.query.filter(
                ExercicioCustomizado.usuario_id == user_id, ExercicioCustomizado.nome == nome,
                ExercicioCustomizado.musculo_id == musculo.id, ExercicioCustomizado.modo_registro == modo,
                ExercicioCustomizado.created_at >= datetime.now(timezone.utc) - timedelta(seconds=SEGUNDOS_TOQUE_DUPLO),
            ).first()
            if repetido:
                return repetido

            exercicio = ExercicioCustomizado(
                usuario_id=user_id,
                nome=nome,
                descricao=descricao,
                musculo_id=musculo.id,
                modo_registro=modo,
            )
            db.session.add(exercicio)
            db.session.flush()

            ExercicioService._propagar_exercicio_para_alunos(
                professor_id=user_id, exercicio_professor=exercicio, musculo=musculo
            )

            db.session.commit()
            
            logger.info(f"Exercício customizado '{nome}' criado para usuário {user_id}")
            return exercicio
        except Exception as e:
            BaseService.handle_error(e, "Erro ao criar exercício customizado")
            return None

    @staticmethod
    def _propagar_exercicio_para_alunos(professor_id, exercicio_professor, musculo):
        """
        Copia exercicio_professor pra cada aluno ativo vinculado a
        professor_id, marcando a origem em copiado_de_professor_id.

        Não faz nada se professor_id não pertencer a um professor (ex:
        um aluno comum criando um exercício próprio) -- get_alunos() já
        retorna lista vazia nesse caso, então o loop simplesmente não
        roda. Pula alunos que já têm um exercício com esse nome (mesmo
        músculo, sem diferenciar maiúsculas/acentos exatos) pra não
        duplicar se o professor cadastrar o mesmo exercício mais de uma
        vez, ou se o aluno já tivesse criado um igual por conta própria.
        """
        from models import User

        professor = db.session.get(User, professor_id)
        if not professor or not professor.is_professor():
            return

        for aluno in professor.get_alunos():
            ja_existe = ExercicioCustomizado.query.filter(
                ExercicioCustomizado.usuario_id == aluno.id,
                func.lower(ExercicioCustomizado.nome) == exercicio_professor.nome.lower()
            ).first()
            if ja_existe:
                continue

            copia = ExercicioCustomizado(
                usuario_id=aluno.id,
                nome=exercicio_professor.nome,
                descricao=exercicio_professor.descricao,
                modo_registro=exercicio_professor.modo_registro or MODO_CARGA,
                musculo_id=musculo.id,
                copiado_de_professor_id=professor_id,
                copiado_de_exercicio_id=exercicio_professor.id
            )
            db.session.add(copia)

    @staticmethod
    def _propagar_edicao_para_alunos(exercicio_professor):
        """
        Reflete uma edição de exercício do professor em todas as cópias
        já existentes dos alunos vinculados (as que apontam pra este
        exercício via copiado_de_exercicio_id).

        Sincronização direta -- sobrescreve nome/descrição/músculo da
        cópia com o valor atual do exercício do professor, mesmo que o
        aluno tenha personalizado a própria cópia antes. É o
        comportamento pedido: a alteração do professor deve valer pros
        alunos vinculados. O que continua independente é a direção
        contrária -- o aluno editar a cópia dele não afeta o exercício
        original do professor (ver _propagar_exercicio_para_alunos e o
        teste test_copias_sao_independentes_do_original).

        Não propaga pra alunos com vínculo inativo (mesmo critério da
        propagação inicial em _propagar_exercicio_para_alunos) -- se o
        vínculo foi desfeito, a cópia já existente do ex-aluno fica como
        está, sem novas sincronizações.
        """
        from models import User

        professor = db.session.get(User, exercicio_professor.usuario_id)
        if not professor or not professor.is_professor():
            return

        ids_alunos_ativos = {aluno.id for aluno in professor.get_alunos()}
        if not ids_alunos_ativos:
            return

        copias = ExercicioCustomizado.query.filter_by(
            copiado_de_exercicio_id=exercicio_professor.id
        ).all()

        for copia in copias:
            if copia.usuario_id not in ids_alunos_ativos:
                continue
            copia.nome = exercicio_professor.nome
            copia.descricao = exercicio_professor.descricao
            copia.modo_registro = exercicio_professor.modo_registro or MODO_CARGA
            copia.musculo_id = exercicio_professor.musculo_id

    @staticmethod
    def update_exercicio_customizado(exercicio_custom_id, user_id=None, **kwargs):
        """
        Atualiza um exercício customizado.

        Se quem edita é um PROFESSOR e o exercício já foi propagado pra
        alunos vinculados (ver criar_exercicio_customizado), a edição
        também é refletida em cada cópia -- ver
        _propagar_edicao_para_alunos.
        """
        try:
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return None
            
            exercicio = ExercicioCustomizado.query.filter_by(
                id=exercicio_custom_id,
                usuario_id=user_id
            ).first()
            
            if not exercicio:
                logger.warning(f"Exercício customizado {exercicio_custom_id} não encontrado")
                return None
            
            # Atualizar campos
            if 'nome' in kwargs:
                exercicio.nome = kwargs['nome']
            if 'descricao' in kwargs:
                exercicio.descricao = kwargs['descricao']
            if 'musculo_id' in kwargs:
                exercicio.musculo_id = kwargs['musculo_id']
            if kwargs.get('modo_registro') in MODOS_REGISTRO:
                exercicio.modo_registro = kwargs['modo_registro']

            ExercicioService._propagar_edicao_para_alunos(exercicio)

            db.session.commit()
            logger.info(f"Exercício customizado {exercicio_custom_id} atualizado")
            return exercicio
        except Exception as e:
            BaseService.handle_error(e, "Erro ao atualizar exercício customizado")
            return None
    
    @staticmethod
    def delete_exercicio_usuario(exercicio_usuario_id, user_id=None):
        """
        Remove um exercício da tabela exercicios_usuario (não exclui da base)
        """
        try:
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return False
            
            exercicio = ExercicioUsuario.query.filter_by(
                id=exercicio_usuario_id,
                usuario_id=user_id
            ).first()
            
            if not exercicio:
                logger.warning(f"Exercício usuário {exercicio_usuario_id} não encontrado")
                return False
            
            # Verificar se está sendo usado em versões -- BUG REAL
            # encontrado ao escrever os testes: esta query usava
            # VersaoExercicio.exercicio_id, uma coluna que não existe
            # (o model tem exercicio_usuario_id/exercicio_base_id
            # separados, ver models.py). Isso levantava
            # InvalidRequestError, caía no except abaixo e a função
            # SEMPRE retornava False -- ou seja, nenhum usuário jamais
            # conseguia excluir um exercício próprio (rota real:
            # routes/aluno/exercicio.py), mesmo quando ele não estava
            # em uso em nenhum treino.
            em_uso = VersaoExercicio.query.filter_by(exercicio_usuario_id=exercicio.id).first()
            if em_uso:
                logger.warning(f"Exercício usuário {exercicio_usuario_id} está em uso em versões")
                return False
            
            db.session.delete(exercicio)
            db.session.commit()
            
            logger.info(f"Exercício usuário {exercicio_usuario_id} removido")
            return True
        except Exception as e:
            BaseService.handle_error(e, "Erro ao remover exercício usuário")
            return False
    
    @staticmethod
    def delete_exercicio_customizado(exercicio_custom_id, user_id=None):
        """
        Exclui um exercício customizado
        """
        try:
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return False
            
            exercicio = ExercicioCustomizado.query.filter_by(
                id=exercicio_custom_id,
                usuario_id=user_id
            ).first()
            
            if not exercicio:
                logger.warning(f"Exercício customizado {exercicio_custom_id} não encontrado")
                return False
            
            # Mesmo bug/correção do delete_exercicio_usuario acima --
            # ExercicioCustomizado É ExercicioUsuario (alias, ver
            # models.py), então a FK certa também é exercicio_usuario_id.
            em_uso = VersaoExercicio.query.filter_by(exercicio_usuario_id=exercicio.id).first()
            if em_uso:
                logger.warning(f"Exercício customizado {exercicio_custom_id} está em uso em versões")
                return False
            
            db.session.delete(exercicio)
            db.session.commit()
            
            logger.info(f"Exercício customizado {exercicio_custom_id} excluído")
            return True
        except Exception as e:
            BaseService.handle_error(e, "Erro ao excluir exercício customizado")
            return False
    
    # =============================================
    # MÉTODOS PARA DADOS DE TREINO (ÚLTIMAS CARGAS, ETC)
    # =============================================
    
    @staticmethod
    def get_ultima_sessao_series(exercicio_id, tipo=None, versao_id=None, user_id=None):
        """
        Retorna TODAS as séries (carga/repetições) do último treino
        registrado para este exercício -- ou seja, todas as linhas de
        HistoricoTreino que pertencem a um único RegistroTreino (o mais
        recente).

        Diferença para a antiga get_ultimas_series (removida): aquele método pegava uma janela
        de N linhas de HistoricoTreino ordenadas por data, o que mistura
        sessões diferentes sempre que a sessão mais recente teve menos
        séries que N (ex: pediu 3, a última sessão só tinha 2 séries --
        a 3ª linha vem de um dia anterior). Isso é inofensivo pra sugerir
        só a carga/reps da 1ª série, mas dá um número de séries errado se
        usado para preencher "quantas séries fazer hoje". Este método
        busca primeiro o RegistroTreino mais recente e retorna TODAS as
        suas séries, então a contagem sempre reflete a sessão real.
        """
        try:
            from models import RegistroTreino

            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return []

            query = RegistroTreino.query.filter(RegistroTreino.user_id == user_id)

            if tipo == 'usuario':
                query = query.filter(RegistroTreino.exercicio_usuario_id == exercicio_id)
            elif tipo == 'base':
                query = query.filter(RegistroTreino.exercicio_base_id == exercicio_id)
            else:
                # Compatibilidade com chamadas antigas sem `tipo` informado
                query = query.filter(RegistroTreino.exercicio_id == exercicio_id)

            if versao_id:
                query = query.filter(RegistroTreino.versao_id == versao_id)

            ultimo_registro = query.order_by(RegistroTreino.data_registro.desc()).first()
            if not ultimo_registro:
                return []

            series_ordenadas = sorted(ultimo_registro.series, key=lambda s: (s.ordem or 0))

            return [ExercicioService._serie_para_dict(s) for s in series_ordenadas]
        except Exception:
            logger.exception("Erro ao buscar última sessão de séries")
            return []

    @staticmethod
    def _serie_para_dict(s):
        """Série do histórico para a tela de registro. Cardio
        (services/cardio.py) tem carga/repetições vazias e tempo/distância/
        intensidade -- float(None) aqui derrubava o histórico de TODOS os
        exercícios da tela (a exceção era engolida e voltava {})."""
        if s.duracao_segundos is None:
            return {'carga': float(s.carga) if s.carga is not None else None, 'repeticoes': s.repeticoes}
        return {
            'carga': None,
            'repeticoes': None,
            'duracao_segundos': s.duracao_segundos,
            'distancia_km': float(s.distancia_km) if s.distancia_km is not None else None,
            'intensidade': s.intensidade,
        }

    @staticmethod
    def get_ultima_sessao_series_em_lote(exercicios, versao_id, user_id=None):
        """
        Versão em lote de get_ultima_sessao_series(): busca a última sessão
        de TODOS os exercícios passados em poucas queries, em vez de uma
        chamada (2 queries: registro + series) por exercício.

        Usada em routes/register_routes.py (tela de registrar treino) —
        medido na prática: 8 exercícios = 26 queries antes, virou ~5 depois.

        Retorna dict {f"{prefixo}{id}": [{'carga':..., 'repeticoes':...}, ...]}
        — mesmo shape que o chamador já espera (historico_series[f"{ex.prefixo}{ex.id}"]).
        """
        try:
            from models import RegistroTreino, HistoricoTreino

            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return {}

            usuario_ids = [ex.id for ex in exercicios if ex.tipo == 'usuario']
            base_ids = [ex.id for ex in exercicios if ex.tipo == 'base']
            if not usuario_ids and not base_ids:
                return {}

            query = RegistroTreino.query.filter(RegistroTreino.user_id == user_id)
            if versao_id:
                query = query.filter(RegistroTreino.versao_id == versao_id)

            condicoes = []
            if usuario_ids:
                condicoes.append(RegistroTreino.exercicio_usuario_id.in_(usuario_ids))
            if base_ids:
                condicoes.append(RegistroTreino.exercicio_base_id.in_(base_ids))
            query = query.filter(or_(*condicoes))

            # Mais recente primeiro: o primeiro registro encontrado por
            # (tipo, exercicio_id) já é o "último" que queremos.
            registros = query.order_by(RegistroTreino.data_registro.desc()).all()

            ultimo_registro_por_chave = {}
            for r in registros:
                if r.exercicio_usuario_id is not None:
                    chave = ('usuario', r.exercicio_usuario_id)
                else:
                    chave = ('base', r.exercicio_base_id)
                if chave not in ultimo_registro_por_chave:
                    ultimo_registro_por_chave[chave] = r

            if not ultimo_registro_por_chave:
                return {}

            registro_ids = [r.id for r in ultimo_registro_por_chave.values()]
            series = HistoricoTreino.query.filter(
                HistoricoTreino.registro_id.in_(registro_ids)
            ).order_by(HistoricoTreino.ordem).all()

            series_por_registro_id = {}
            for s in series:
                series_por_registro_id.setdefault(s.registro_id, []).append(s)

            resultado = {}
            for ex in exercicios:
                chave = (ex.tipo, ex.id)
                registro = ultimo_registro_por_chave.get(chave)
                if not registro:
                    continue
                series_do_registro = sorted(
                    series_por_registro_id.get(registro.id, []),
                    key=lambda s: (s.ordem or 0)
                )
                if series_do_registro:
                    resultado[f"{ex.prefixo}{ex.id}"] = [
                        ExercicioService._serie_para_dict(s) for s in series_do_registro
                    ]

            return resultado
        except Exception:
            logger.exception("Erro ao buscar última sessão de séries em lote")
            return {}

    @staticmethod
    def get_recordes_em_lote(exercicios, user_id=None):
        """Maior carga e maior número de repetições já registrados pelo
        usuário em cada exercício, em TODAS as fichas (não só a ativa, ao
        contrário da "última vez"). Usado pelo aviso de valor digitado
        errado na tela de registrar treino (static/js/modules/
        valor-suspeito.js): um número muito fora do recorde vira a
        referência do próximo treino e um recorde falso no ranking.

        Séries de cardio (duracao_segundos preenchido) ficam de fora.
        Uma consulta agregada só, para todos os exercícios.

        Retorna {f"{prefixo}{id}": {'carga': float|None, 'reps': int|None}};
        exercício nunca registrado não aparece.
        """
        try:
            from models import HistoricoTreino

            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return {}
            usuario_ids = [ex.id for ex in exercicios if ex.tipo == 'usuario']
            base_ids = [ex.id for ex in exercicios if ex.tipo == 'base']
            if not usuario_ids and not base_ids:
                return {}

            condicoes = []
            if usuario_ids:
                condicoes.append(RegistroTreino.exercicio_usuario_id.in_(usuario_ids))
            if base_ids:
                condicoes.append(RegistroTreino.exercicio_base_id.in_(base_ids))
            linhas = (
                db.session.query(
                    RegistroTreino.exercicio_usuario_id,
                    RegistroTreino.exercicio_base_id,
                    func.max(HistoricoTreino.carga),
                    func.max(HistoricoTreino.repeticoes),
                )
                .join(HistoricoTreino, HistoricoTreino.registro_id == RegistroTreino.id)
                .filter(RegistroTreino.user_id == user_id)
                .filter(or_(*condicoes))
                .filter(HistoricoTreino.duracao_segundos.is_(None))
                .group_by(RegistroTreino.exercicio_usuario_id, RegistroTreino.exercicio_base_id)
                .all()
            )
            resultado = {}
            for usuario_id, base_id, carga, reps in linhas:
                chave = f"u_{usuario_id}" if usuario_id is not None else f"b_{base_id}"
                atual = resultado.setdefault(chave, {'carga': None, 'reps': None})
                if carga is not None:
                    atual['carga'] = max(float(carga), atual['carga'] or 0.0)
                if reps is not None:
                    atual['reps'] = max(int(reps), atual['reps'] or 0)
            return resultado
        except Exception:
            logger.exception("Erro ao buscar recordes em lote")
            return {}

    @staticmethod
    def get_melhor_sessao_series_em_lote(exercicios, user_id=None, antes_de=None):
        """Melhor sessão de cada exercício, para a opção "Melhor treino" da
        tela de pré-início (o padrão é a última sessão,
        get_ultima_sessao_series_em_lote). Analisada exercício a exercício,
        em TODAS as fichas, como os recordes: a sessão com a maior carga;
        empate, mais repetições nessa carga; empate, mais volume; empate, a
        mais recente. Cardio fica de fora. `antes_de` (date) ignora as
        sessões dessa data em diante (o próprio dia que está sendo lançado).

        Custo: o banco faz as contas (índices idx_registro_user_data e
        idx_historico_registro) e só voltam poucas linhas, não o histórico
        inteiro -- 3 consultas pequenas:
          1. maior carga de cada exercício (agregada, como os recordes);
          2. só as sessões que chegaram nessa carga, já resumidas
             (reps nessa carga e volume), uma linha por sessão;
          3. as séries das sessões vencedoras (uma por exercício).

        Retorna o mesmo formato da última sessão:
        {f"{prefixo}{id}": [{'carga':..., 'repeticoes':...}, ...]} na ordem
        das séries; exercício sem histórico não aparece.
        """
        try:
            from models import HistoricoTreino
            from sqlalchemy import and_

            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return {}
            usuario_ids = [ex.id for ex in exercicios if ex.tipo == 'usuario']
            base_ids = [ex.id for ex in exercicios if ex.tipo == 'base']
            if not usuario_ids and not base_ids:
                return {}

            condicoes = []
            if usuario_ids:
                condicoes.append(RegistroTreino.exercicio_usuario_id.in_(usuario_ids))
            if base_ids:
                condicoes.append(RegistroTreino.exercicio_base_id.in_(base_ids))
            filtros = [
                RegistroTreino.user_id == user_id,
                or_(*condicoes),
                HistoricoTreino.duracao_segundos.is_(None),
            ]
            if antes_de is not None:
                filtros.append(RegistroTreino.data_registro < datetime.combine(antes_de, datetime.min.time()))

            def chave_de(u_id, b_id):
                return f"u_{u_id}" if u_id is not None else f"b_{b_id}"

            # 1. Maior carga de cada exercício.
            topos = {}
            for u_id, b_id, carga in (
                db.session.query(RegistroTreino.exercicio_usuario_id, RegistroTreino.exercicio_base_id,
                                 func.max(HistoricoTreino.carga))
                .join(HistoricoTreino, HistoricoTreino.registro_id == RegistroTreino.id)
                .filter(*filtros)
                .group_by(RegistroTreino.exercicio_usuario_id, RegistroTreino.exercicio_base_id)
                .all()
            ):
                if carga is not None:
                    topos[(u_id, b_id)] = carga
            if not topos:
                return {}

            # 2. Sessões que chegaram na maior carga do exercício, resumidas:
            #    reps máximas nessa carga e volume da sessão inteira.
            no_topo = or_(*[
                and_(
                    RegistroTreino.exercicio_usuario_id.is_(None) if u_id is None else RegistroTreino.exercicio_usuario_id == u_id,
                    RegistroTreino.exercicio_base_id.is_(None) if b_id is None else RegistroTreino.exercicio_base_id == b_id,
                    HistoricoTreino.carga == carga,
                )
                for (u_id, b_id), carga in topos.items()
            ])
            candidatas = (
                db.session.query(HistoricoTreino.registro_id)
                .join(RegistroTreino, HistoricoTreino.registro_id == RegistroTreino.id)
                .filter(*filtros)
                .filter(no_topo)
            )
            linhas = (
                db.session.query(
                    RegistroTreino.id,
                    RegistroTreino.exercicio_usuario_id,
                    RegistroTreino.exercicio_base_id,
                    RegistroTreino.data_registro,
                    HistoricoTreino.carga,
                    func.max(HistoricoTreino.repeticoes),
                )
                .join(HistoricoTreino, HistoricoTreino.registro_id == RegistroTreino.id)
                .filter(*filtros)
                .filter(RegistroTreino.id.in_(candidatas))
                .group_by(RegistroTreino.id, RegistroTreino.exercicio_usuario_id,
                          RegistroTreino.exercicio_base_id, RegistroTreino.data_registro, HistoricoTreino.carga)
                .all()
            )
            sessoes = {}  # registro_id -> dict
            for reg_id, u_id, b_id, data_reg, carga, reps in linhas:
                sessao = sessoes.setdefault(reg_id, {'ex': (u_id, b_id), 'data': data_reg, 'reps_topo': 0, 'volume': 0.0})
                if carga is not None and carga == topos.get((u_id, b_id)):
                    sessao['reps_topo'] = max(sessao['reps_topo'], reps or 0)
            volumes = dict(
                db.session.query(
                    HistoricoTreino.registro_id,
                    func.sum(func.coalesce(HistoricoTreino.carga, 0) * func.coalesce(HistoricoTreino.repeticoes, 0)),
                )
                .filter(HistoricoTreino.registro_id.in_(list(sessoes) or [-1]))
                .filter(HistoricoTreino.duracao_segundos.is_(None))
                .group_by(HistoricoTreino.registro_id)
                .all()
            ) if sessoes else {}

            vencedora = {}  # (u_id, b_id) -> (criterio, registro_id)
            for reg_id, sessao in sessoes.items():
                criterio = (sessao['reps_topo'], float(volumes.get(reg_id) or 0), sessao['data'] or datetime.min, reg_id)
                atual = vencedora.get(sessao['ex'])
                if atual is None or criterio > atual[0]:
                    vencedora[sessao['ex']] = (criterio, reg_id)
            if not vencedora:
                return {}

            # 3. Séries das sessões vencedoras.
            series_por_registro = {}
            for s in (HistoricoTreino.query
                      .filter(HistoricoTreino.registro_id.in_([r for _, r in vencedora.values()]))
                      .filter(HistoricoTreino.duracao_segundos.is_(None))
                      .order_by(HistoricoTreino.registro_id, HistoricoTreino.ordem).all()):
                series_por_registro.setdefault(s.registro_id, []).append({
                    'carga': float(s.carga) if s.carga is not None else None,
                    'repeticoes': s.repeticoes,
                })

            melhor = {chave_de(*ex): series_por_registro.get(reg_id, []) for ex, (_, reg_id) in vencedora.items()}
            resultado = {}
            for ex in exercicios:
                series = melhor.get(f"{'u' if ex.tipo == 'usuario' else 'b'}_{ex.id}")
                if series:
                    resultado[f"{ex.prefixo}{ex.id}"] = series
            return resultado
        except Exception:
            logger.exception("Erro ao buscar melhor sessão de séries em lote")
            return {}
    
    # =============================================
    # MÉTODOS DE UTILIDADE
    # =============================================
    
    @staticmethod
    def reordenar_exercicios(versao_id, treino_codigo, nova_ordem_ids, user_id=None):
        """
        Reordena os exercícios de um treino dentro de uma versão
        
        Args:
            versao_id: ID da versão
            treino_codigo: Código do treino (A, B, C...)
            nova_ordem_ids: Lista de IDs dos exercícios na nova ordem (com prefixo u_ ou b_)
            user_id: ID do usuário (opcional)
        
        Returns:
            bool: True se sucesso
        """
        try:
            from models import TreinoVersao, VersaoExercicio, db
            
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                logger.warning("Tentativa de reordenar sem usuário logado")
                return False
            
            # Buscar versão
            from services.versao_service import VersaoService
            if not re.fullmatch(r'[0-9]{1,9}', str(versao_id)):
                return False
            versao_id = int(versao_id)
            versao = VersaoService.get_by_id(versao_id, user_id)
            if not versao:
                logger.warning(f"Versão {versao_id} não encontrada")
                return False
            
            # Buscar treino_versao diretamente pelo código (único dentro da versão)
            treino_versao = TreinoVersao.query.filter_by(
                versao_id=versao_id,
                codigo=str(treino_codigo or '')[:10].upper()
            ).first()
            
            if not treino_versao:
                logger.warning(f"Treino {treino_codigo} não encontrado na versão {versao_id}")
                return False
            
            # Processar lista de IDs (remover prefixos u_ e b_)
            ids_sem_prefixo = []
            for item in nova_ordem_ids if isinstance(nova_ordem_ids, list) else []:
                chave = re.fullmatch(r'([ub])_([0-9]{1,9})', item) if isinstance(item, str) else None
                if chave:
                    ids_sem_prefixo.append(('usuario' if chave[1] == 'u' else 'base', int(chave[2])))
            if not ids_sem_prefixo:
                return False
            
            # Atualizar ordem de cada exercício
            for ordem, (tipo, ex_id) in enumerate(ids_sem_prefixo):
                if tipo == 'usuario':
                    ve = VersaoExercicio.query.filter_by(
                        treino_versao_id=treino_versao.id,
                        exercicio_usuario_id=ex_id
                    ).first()
                else:  # base
                    ve = VersaoExercicio.query.filter_by(
                        treino_versao_id=treino_versao.id,
                        exercicio_base_id=ex_id
                    ).first()
                
                if ve:
                    ve.ordem = ordem
            
            db.session.commit()
            logger.info(f"Exercícios reordenados no treino {treino_codigo} (versão {versao_id})")
            return True
            
        except Exception as e:
            BaseService.handle_error(e, "Erro ao reordenar exercícios")
            return False

    @staticmethod
    def get_estatisticas_exercicio(exercicio_id, user_id=None):
        """Retorna estatísticas de um exercício"""
        try:
            from models import RegistroTreino
            
            if user_id is None:
                user_id = BaseService.get_current_user_id()
            if not user_id:
                return {}
            
            # Buscar todos os registros do exercício
            registros = RegistroTreino.query.filter_by(
                exercicio_id=exercicio_id,
                user_id=user_id
            ).all()
            
            if not registros:
                return {}
            
            total_registros = len(registros)
            total_series = 0
            soma_cargas = 0
            soma_repeticoes = 0
            maior_carga = 0
            maior_volume = 0
            
            for r in registros:
                for s in r.series:
                    if s.carga is None:  # cardio (services/cardio.py): sem carga/repetições
                        continue
                    total_series += 1
                    soma_cargas += float(s.carga)
                    soma_repeticoes += s.repeticoes or 0
                    
                    if float(s.carga) > maior_carga:
                        maior_carga = float(s.carga)
                    
                    volume = float(s.carga) * s.repeticoes
                    if volume > maior_volume:
                        maior_volume = volume
            
            return {
                'total_registros': total_registros,
                'total_series': total_series,
                'media_carga': soma_cargas / total_series if total_series > 0 else 0,
                'media_repeticoes': soma_repeticoes / total_series if total_series > 0 else 0,
                'maior_carga': maior_carga,
                'maior_volume': maior_volume
            }
        except Exception as e:
            BaseService.handle_error(e, f"Erro ao calcular estatísticas do exercício {exercicio_id}")
            return {}
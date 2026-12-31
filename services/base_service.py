"""Classe base para todos os serviços com suporte a acesso de professores"""

from flask_login import current_user
from models import db, User, AlunoProfessor
import logging
from functools import wraps

from extensions import cache as flask_cache

logger = logging.getLogger(__name__)


# Dois pedidos iguais dentro deste prazo são o mesmo toque repetido.
SEGUNDOS_TOQUE_DUPLO = 10


class CacheService:
    """Wrapper sobre Flask-Caching — funciona com Redis (prod) ou SimpleCache (dev).

    O cache é uma OTIMIZAÇÃO, nunca uma dependência: se o Redis cair,
    reiniciar ou ficar lento, get() devolve None (= cache miss, quem
    chamou busca no banco) e set()/invalidate() viram no-op. Antes, a
    exceção do redis-py subia até o context processor do menu
    (ConfiguracaoService.tela_assinatura_ativa) e TODA página dava 500
    -- inclusive a própria página de erro 500, que também renderiza o
    menu. Foi o que aconteceu em 02/11/2026 ~12:04 (restart do Redis
    no Railway, ~3 min de site fora do ar).
    """

    @classmethod
    def get(cls, key: str):
        try:
            return flask_cache.get(key)
        except Exception:
            logger.warning("CacheService.get falhou (cache indisponível?) key=%s", key, exc_info=True)
            return None

    @classmethod
    def set(cls, key: str, value, ttl_seconds: int = 300):
        try:
            flask_cache.set(key, value, timeout=ttl_seconds)
        except Exception:
            logger.warning("CacheService.set falhou (cache indisponível?) key=%s", key, exc_info=True)

    @classmethod
    def invalidate(cls, key: str):
        try:
            flask_cache.delete(key)
        except Exception:
            # Se o Redis está fora, a chave antiga também não está sendo
            # servida; quando ele voltar, o TTL curto das chaves cuida do
            # resto.
            logger.warning("CacheService.invalidate falhou (cache indisponível?) key=%s", key, exc_info=True)

    @classmethod
    def invalidate_pattern(cls, pattern: str):
        """
        Invalida todas as chaves que contêm `pattern`.

        Não está em uso em nenhum lugar do projeto hoje (só
        estatísticas do FitBot são cacheadas, com TTL curto e chave
        única — não precisam de invalidação por padrão). Mesmo assim,
        corrigido pra não virar uma armadilha se alguém vier a usar:
        a versão antiga acessava `flask_cache.cache._cache.keys()` —
        além de depender de um atributo privado do Flask-Caching, em
        produção (RedisCache) isso executa um KEYS * sem padrão no
        Redis inteiro, o que pode bloquear o servidor com muitas
        chaves (ver docs do Redis sobre KEYS vs SCAN). Usa SCAN
        (iteração, não bloqueante) quando o backend é Redis de
        verdade; para SimpleCache (dev/testes) usa o dict interno,
        que é local e barato.
        """
        try:
            redis_client = getattr(getattr(flask_cache, 'cache', None), '_write_client', None) \
                or getattr(getattr(flask_cache, 'cache', None), '_read_client', None)
            if redis_client is not None:
                chaves_para_apagar = [
                    k for k in redis_client.scan_iter(match=f"*{pattern}*", count=100)
                ]
                if chaves_para_apagar:
                    redis_client.delete(*chaves_para_apagar)
                return

            # SimpleCache (dev/testes): dict local, sem risco de bloquear nada.
            cache_interno = getattr(getattr(flask_cache, 'cache', None), '_cache', None)
            if cache_interno is not None:
                flask_cache.delete_many(*[k for k in cache_interno.keys() if pattern in str(k)])
        except Exception:
            logger.warning("CacheService.invalidate_pattern falhou para pattern=%s", pattern, exc_info=True)


def cached(ttl_seconds: int = 300, key_prefix: str = ''):
    """Decorator de cache — delega ao Flask-Caching."""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            key = f"{key_prefix}_{f.__name__}_{args}_{kwargs}"
            result = CacheService.get(key)
            if result is None:
                result = f(*args, **kwargs)
                CacheService.set(key, result, ttl_seconds=ttl_seconds)
            return result
        return decorated_function
    return decorator


class BaseService:
    """Classe base para todos os serviços"""
    
    @staticmethod
    def get_current_user():
        """Retorna o usuário atual"""
        return current_user if current_user and current_user.is_authenticated else None
    
    @staticmethod
    def get_current_user_id():
        """Retorna ID do usuário atual"""
        user = BaseService.get_current_user()
        return user.id if user else None
    
    @staticmethod
    def get_target_user_id(target_user_id=None):
        """
        Retorna o ID do usuário alvo considerando permissões do professor
        
        Se target_user_id for fornecido e o usuário atual for professor,
        verifica se pode acessar dados do aluno.
        Caso contrário, retorna o ID do usuário atual.
        
        Args:
            target_user_id: ID do usuário alvo (opcional)
        
        Returns:
            int: ID do usuário que deve ser usado na consulta
        """
        current_user = BaseService.get_current_user()
        if not current_user:
            return None
        
        # Se não especificou alvo, retorna próprio ID
        if not target_user_id:
            return current_user.id
        
        # Admin pode acessar qualquer usuário
        if current_user.is_admin:
            return target_user_id
        
        # Professor pode acessar dados de seus alunos
        if current_user.is_professor():
            # Verifica se o alvo é aluno deste professor
            assoc = AlunoProfessor.query.filter_by(
                aluno_id=target_user_id,
                professor_id=current_user.id,
                ativo=True
            ).first()
            if assoc:
                return target_user_id
            logger.warning(f"Professor {current_user.id} tentou acessar dados do aluno {target_user_id} sem permissão")
            return current_user.id
        
        # Aluno só pode acessar próprios dados
        return current_user.id
    
    @staticmethod
    def filter_by_user(query, target_user_id=None):
        """
        Aplica filtro de usuário à query considerando permissões
        
        Args:
            query: Query SQLAlchemy
            target_user_id: ID do usuário alvo (opcional)
        
        Returns:
            Query filtrada
        """
        user_id = BaseService.get_target_user_id(target_user_id)
        if user_id:
            return query.filter_by(user_id=user_id)
        return query
    
    @staticmethod
    def handle_error(e, message="Erro na operação"):
        """Tratamento padronizado de erros"""
        logger.error(f"{message}: {str(e)}", exc_info=True)
        db.session.rollback()
        # Também no painel /admin/crash-logs: a tela segue (lista vazia,
        # None), então sem isto o erro só existiria no log.
        from services.crash_log_service import CrashLogService
        CrashLogService.registrar_tratado(message, e)
        # A tela que estiver sendo montada mostra o aviso de erro de
        # carregamento (app.py:_aviso_erro_carregamento e base.html). A
        # marca fica no próprio request: some sozinha na requisição seguinte.
        from flask import has_request_context, request
        if has_request_context():
            request.environ['fitlog.erro_tratado'] = True
        return None
    
    @staticmethod
    def get_alunos_do_professor(professor_id=None):
        """
        Retorna lista de alunos de um professor
        
        Args:
            professor_id: ID do professor (usa atual se None)
        
        Returns:
            list: Lista de objetos User (alunos)
        """
        if not professor_id:
            professor = BaseService.get_current_user()
            if not professor or not professor.is_professor():
                return []
            professor_id = professor.id
        
        return (User.query
                .join(AlunoProfessor, AlunoProfessor.aluno_id == User.id)
                .filter(
                    AlunoProfessor.professor_id == professor_id,
                    AlunoProfessor.ativo == True,
                    User.ativo == True,
                )
                .order_by(User.nome_completo)
                .all())
    
    @staticmethod
    def get_professor_do_aluno(aluno_id=None):
        """
        Retorna o professor de um aluno
        
        Args:
            aluno_id: ID do aluno (usa atual se None)
        
        Returns:
            User: Objeto professor ou None
        """
        if not aluno_id:
            aluno = BaseService.get_current_user()
            if not aluno or not aluno.is_aluno():
                return None
            aluno_id = aluno.id
        
        return (User.query
                .join(AlunoProfessor, AlunoProfessor.professor_id == User.id)
                .filter(
                    AlunoProfessor.aluno_id == aluno_id,
                    AlunoProfessor.ativo == True,
                )
                .first())

    @staticmethod
    def travar_usuario(user_id):
        """Uma operação por vez para esta pessoa, até o commit/rollback.

        Para todo "confere e depois grava" (só uma ficha ativa, limite de
        alunos do plano, pedido já enviado): com toque duplo ou dois
        aparelhos, os dois pedidos passavam na conferência e os dois
        gravavam. Chame ANTES de conferir. O SQLite (testes) ignora."""
        from models import db, User
        db.session.query(User.id).filter_by(id=user_id).with_for_update(key_share=True).first()

    @staticmethod
    def encerrar_vinculo(vinculo):
        """Desativa o vínculo e cancela as fichas que esse professor deixou
        agendadas ou sugeridas para o aluno: sem isso, o ex-aluno ainda podia
        aceitar uma ficha de quem não o atende mais. A permissão para ver a
        Avaliação Física também acaba aqui. Não dá commit."""
        from datetime import datetime, timezone
        from models import FichaEnviada
        from services.avaliacao_fisica_service import AvaliacaoFisicaService

        vinculo.ativo = False
        AvaliacaoFisicaService.encerrar_permissao(vinculo.aluno_id)
        FichaEnviada.query.filter_by(
            aluno_id=vinculo.aluno_id, professor_id=vinculo.professor_id, status='pendente',
        ).update({'status': 'cancelada', 'motivo': 'o aluno não está mais vinculado',
                  'respondida_em': datetime.now(timezone.utc)}, synchronize_session=False)

    @staticmethod
    def vincular_aluno_professor(aluno_id, professor_id):
        """Cria ou reativa o vínculo entre um aluno e um professor.

        AlunoProfessor.aluno_id tem constraint UNIQUE no banco -- um
        aluno só pode ter UMA linha na tabela, mesmo com ativo=False
        (ex: aluno que já foi desvinculado de outro professor antes).
        Por isso, ao vincular, é preciso REAPROVEITAR essa linha se ela
        já existir (reativando e trocando o professor_id), nunca criar
        uma linha nova sem checar -- senão o INSERT quebra com
        IntegrityError (foi exatamente o bug do 500 em "aprovar
        solicitação" pra um aluno que já tinha sido desvinculado antes).

        Adiciona à sessão mas não dá commit -- quem chama decide quando
        commitar, junto do resto da transação (ex: marcar a solicitação
        como aprovada). Retorna a linha (nova ou reaproveitada).
        """
        from models import db, AlunoProfessor
        from datetime import datetime, timezone

        vinculo = AlunoProfessor.query.filter_by(aluno_id=aluno_id).first()
        if vinculo:
            if vinculo.ativo and vinculo.professor_id != professor_id:
                BaseService.encerrar_vinculo(vinculo)
            vinculo.professor_id = professor_id
            vinculo.ativo = True
            vinculo.data_associacao = datetime.now(timezone.utc)
        else:
            vinculo = AlunoProfessor(
                aluno_id=aluno_id,
                professor_id=professor_id,
                data_associacao=datetime.now(timezone.utc),
                ativo=True,
            )
            db.session.add(vinculo)
        return vinculo
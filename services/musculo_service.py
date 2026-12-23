"""Serviço para operações com músculos — usa Musculo (tabela unificada)"""

from models import db, Musculo
from sqlalchemy import or_
from .base_service import BaseService
import logging

logger = logging.getLogger(__name__)

# Nomes do catálogo (data/exercises.json, já com a tradução de
# models.ALVO_PARA_MUSCULO) + os genéricos dos exercícios personalizados.
MUSCULOS_OFICIAIS = frozenset((
    'Abdominais', 'Abdutores', 'Abdômen', 'Adutores', 'Antebraços', 'Bíceps', 'Cardio', 'Core', 'Costas',
    'Costas superiores', 'Deltoides', 'Estabilizadores do tornozelo', 'Extensores de punho',
    'Flexores de punho', 'Flexores do quadril', 'Glúteos', 'Grande dorsal', 'Isquiotibiais', 'Lombar',
    'Manguito rotador', 'Mãos', 'Oblíquos', 'Ombros', 'Outros', 'Panturrilhas', 'Peito', 'Pernas', 'Punhos',
    'Quadríceps', 'Romboides', 'Sóleo', 'Tornozelos', 'Trapézio', 'Tríceps',
))

class MusculoService(BaseService):
    """Gerencia operações relacionadas a músculos"""

    @staticmethod
    def get_all():
        """Retorna todos os músculos"""
        try:
            return Musculo.query.order_by(Musculo.nome_exibicao).all()
        except Exception:
            logger.exception("Erro ao buscar músculos")
            return []

    @staticmethod
    def get_all_nomes():
        """Retorna lista com nomes de exibição dos músculos"""
        try:
            return [m.nome_exibicao for m in MusculoService.get_all()]
        except Exception:
            logger.exception("Erro ao buscar nomes dos músculos")
            return []

    @staticmethod
    def get_by_id(musculo_id):
        """Retorna músculo por ID"""
        try:
            return db.session.get(Musculo, musculo_id)
        except Exception:
            logger.exception("Erro ao buscar músculo {musculo_id}")
            return None

    @staticmethod
    def get_by_nome_exibicao(nome_exibicao):
        """Retorna músculo pelo nome de exibição"""
        try:
            return Musculo.query.filter_by(nome_exibicao=nome_exibicao).first()
        except Exception:
            logger.exception("Erro ao buscar músculo {nome_exibicao}")
            return None

    @staticmethod
    def get_by_nome(nome):
        """Retorna músculo pelo nome (lowercase)"""
        try:
            return Musculo.query.filter_by(nome=nome.lower()).first()
        except Exception:
            logger.exception("Erro ao buscar músculo {nome}")
            return None

    @staticmethod
    def get_or_create(nome_exibicao):
        """Músculo escolhido num formulário de exercício (quem chama faz o
        commit). A tabela é uma só para todo mundo: cada linha vira opção nas
        telas de todos. Por isso só cria os nomes de MUSCULOS_OFICIAIS;
        qualquer outro texto cai em "Outros"."""
        nome = str(nome_exibicao or '').strip()
        for tentativa in (nome, 'Outros'):
            if not tentativa:
                continue
            musculo = Musculo.query.filter(or_(Musculo.nome_exibicao == tentativa,
                                               Musculo.nome == tentativa.lower())).first()
            if not musculo and tentativa in MUSCULOS_OFICIAIS:
                musculo = Musculo(nome=tentativa.lower(), nome_exibicao=tentativa)
                db.session.add(musculo)
                db.session.flush()
                logger.info("Músculo criado: %s", tentativa)
            if musculo:
                return musculo

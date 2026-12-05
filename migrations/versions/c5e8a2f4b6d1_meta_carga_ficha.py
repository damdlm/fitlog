"""Carga na meta do exercício da ficha

A meta tinha só séries e repetições; o cadastro passa a ter Carga,
Repetições e Séries, como no registro do treino. Coluna opcional em
versao_exercicios (mesmo tipo da carga registrada, historico_treino.carga).
Nula por padrão: metas existentes seguem iguais.

Revision ID: c5e8a2f4b6d1
Revises: a7c3e9f1b5d2
Create Date: 2026-12-04 20:30:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'c5e8a2f4b6d1'
down_revision = 'a7c3e9f1b5d2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('versao_exercicios') as batch:
        batch.add_column(sa.Column('meta_carga', sa.Numeric(5, 1), nullable=True))


def downgrade():
    with op.batch_alter_table('versao_exercicios') as batch:
        batch.drop_column('meta_carga')

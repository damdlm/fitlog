"""Preferência da tela Progresso: simples (padrão) ou com análises avançadas

Revision ID: a7c3e9f1b5d2
Revises: d2f6a8c4e0b3
Create Date: 2026-11-30 15:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'a7c3e9f1b5d2'
down_revision = 'd2f6a8c4e0b3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('estatisticas_avancadas', sa.Boolean(), nullable=False,
                                   server_default=sa.false()))


def downgrade():
    with op.batch_alter_table('users') as batch:
        batch.drop_column('estatisticas_avancadas')

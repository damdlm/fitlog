"""Aparência do corpo 3D guardada na conta (users.avatar_aparencia)

Antes ficava só no aparelho. Coluna nova e vazia; nenhum dado existente muda.

Revision ID: a6c4e8b2d5f7
Revises: f5b9d3a7c2e4
Create Date: 2026-12-22 17:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'a6c4e8b2d5f7'
down_revision = 'f5b9d3a7c2e4'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('avatar_aparencia', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('users') as batch:
        batch.drop_column('avatar_aparencia')

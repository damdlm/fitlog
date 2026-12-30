"""Fichas: qual ficha a nova substituiu, para "Desfazer troca"

- versoes_globais.substituiu_id: preenchida só quando a própria pessoa troca
  de ficha; as fichas que já existem ficam vazias (sem "Desfazer")

Revision ID: c8e6a0d4f7b9
Revises: b7d5f9c3e6a8
Create Date: 2026-12-30 09:30:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'c8e6a0d4f7b9'
down_revision = 'b7d5f9c3e6a8'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('versoes_globais') as batch:
        batch.add_column(sa.Column('substituiu_id', sa.Integer(), nullable=True))
        batch.create_foreign_key('fk_versoes_globais_substituiu_id', 'versoes_globais', ['substituiu_id'], ['id'],
                                 ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('versoes_globais') as batch:
        batch.drop_constraint('fk_versoes_globais_substituiu_id', type_='foreignkey')
        batch.drop_column('substituiu_id')

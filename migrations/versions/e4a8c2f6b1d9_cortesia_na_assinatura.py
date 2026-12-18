"""Cortesia concedida pelo admin na assinatura

Campos novos em assinaturas: cortesia_desde, cortesia_ate (None = sem
prazo), cortesia_motivo, cortesia_concedida_por_id e cortesia_aviso_fim_em.
Ver BillingService.conceder_cortesia. Nenhum dado existente muda.

Revision ID: e4a8c2f6b1d9
Revises: d3f7a1c9e5b2
Create Date: 2026-12-17 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'e4a8c2f6b1d9'
down_revision = 'd3f7a1c9e5b2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('assinaturas') as batch:
        batch.add_column(sa.Column('cortesia_desde', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('cortesia_ate', sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column('cortesia_motivo', sa.String(200), nullable=True))
        batch.add_column(sa.Column('cortesia_concedida_por_id', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('cortesia_aviso_fim_em', sa.DateTime(timezone=True), nullable=True))
        batch.create_foreign_key('fk_assinaturas_cortesia_concedida_por', 'users',
                                 ['cortesia_concedida_por_id'], ['id'], ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('assinaturas') as batch:
        batch.drop_constraint('fk_assinaturas_cortesia_concedida_por', type_='foreignkey')
        batch.drop_column('cortesia_aviso_fim_em')
        batch.drop_column('cortesia_concedida_por_id')
        batch.drop_column('cortesia_motivo')
        batch.drop_column('cortesia_ate')
        batch.drop_column('cortesia_desde')

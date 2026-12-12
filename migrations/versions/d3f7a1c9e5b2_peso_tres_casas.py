"""Peso corporal com 3 casas decimais

pesos_corporais.peso_kg e users.peso_kg passam de NUMERIC(5,1) para
NUMERIC(6,3) (ex.: 81,150 kg). Os valores atuais são mantidos (81,1 vira
81,100). No downgrade os valores são arredondados para 1 casa.

Revision ID: d3f7a1c9e5b2
Revises: b8d4f2a6c1e3
Create Date: 2026-12-12 09:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'd3f7a1c9e5b2'
down_revision = 'b8d4f2a6c1e3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('pesos_corporais') as batch:
        batch.alter_column('peso_kg', existing_type=sa.Numeric(5, 1),
                           type_=sa.Numeric(6, 3), existing_nullable=False)
    with op.batch_alter_table('users') as batch:
        batch.alter_column('peso_kg', existing_type=sa.Numeric(5, 1),
                           type_=sa.Numeric(6, 3), existing_nullable=True)


def downgrade():
    with op.batch_alter_table('users') as batch:
        batch.alter_column('peso_kg', existing_type=sa.Numeric(6, 3),
                           type_=sa.Numeric(5, 1), existing_nullable=True)
    with op.batch_alter_table('pesos_corporais') as batch:
        batch.alter_column('peso_kg', existing_type=sa.Numeric(6, 3),
                           type_=sa.Numeric(5, 1), existing_nullable=False)

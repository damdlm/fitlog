"""FitBot: cota de fotos, teto em dólar, aviso de 80% e consumo por usuário

- configuracao_app.fitbot_limite_diario_fotos (começa em 10) e
  fitbot_teto_mensal_usd (começa em 20); vazio = sem limite
- configuracao_app.fitbot_alerta: último aviso de teto enviado aos admins
- fitbot_chamadas.user_id: quem fez a pergunta (as antigas ficam vazias)

Revision ID: b7d5f9c3e6a8
Revises: a6c4e8b2d5f7
Create Date: 2026-12-27 14:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'b7d5f9c3e6a8'
down_revision = 'a6c4e8b2d5f7'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('configuracao_app') as batch:
        batch.add_column(sa.Column('fitbot_limite_diario_fotos', sa.Integer(), nullable=True, server_default='10'))
        batch.add_column(sa.Column('fitbot_teto_mensal_usd', sa.Numeric(8, 2), nullable=True, server_default='20'))
        batch.add_column(sa.Column('fitbot_alerta', sa.String(12), nullable=True))
    with op.batch_alter_table('fitbot_chamadas') as batch:
        batch.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
        batch.create_foreign_key('fk_fitbot_chamadas_user_id', 'users', ['user_id'], ['id'], ondelete='SET NULL')
        batch.create_index('ix_fitbot_chamadas_user_id', ['user_id'])


def downgrade():
    with op.batch_alter_table('fitbot_chamadas') as batch:
        batch.drop_index('ix_fitbot_chamadas_user_id')
        batch.drop_constraint('fk_fitbot_chamadas_user_id', type_='foreignkey')
        batch.drop_column('user_id')
    with op.batch_alter_table('configuracao_app') as batch:
        batch.drop_column('fitbot_alerta')
        batch.drop_column('fitbot_teto_mensal_usd')
        batch.drop_column('fitbot_limite_diario_fotos')

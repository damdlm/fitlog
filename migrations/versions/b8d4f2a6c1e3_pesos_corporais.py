"""Histórico de peso corporal (pesos_corporais)

Uma pesagem por usuário por dia, lançada no resumo depois de salvar o
treino, em Estatísticas, no perfil ou pelo professor do aluno. Alimenta o
card "Peso corporal" de Estatísticas, a força relativa, o alerta de
variação de peso do painel do professor e o FitBot.

users.peso_kg continua sendo o peso atual (o da pesagem mais recente).
Quem já tinha peso no perfil ganha uma pesagem com esse valor na data da
migração (origem 'perfil'), para o histórico começar dele.

Revision ID: b8d4f2a6c1e3
Revises: c5e8a2f4b6d1
Create Date: 2026-12-11 09:00:00.000000
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa

revision = 'b8d4f2a6c1e3'
down_revision = 'c5e8a2f4b6d1'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'pesos_corporais',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('data', sa.Date(), nullable=False),
        sa.Column('peso_kg', sa.Numeric(5, 1), nullable=False),
        sa.Column('origem', sa.String(length=15), server_default='manual', nullable=False),
        sa.Column('registrado_por_id', sa.Integer(), nullable=True),
        sa.Column('criado_em', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('peso_kg >= 30 AND peso_kg <= 300', name='ck_peso_corporal_faixa'),
        sa.ForeignKeyConstraint(['usuario_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['registrado_por_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('usuario_id', 'data', name='uq_peso_corporal_usuario_data'),
    )

    # Peso que já estava no perfil vira a primeira pesagem.
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    op.execute(
        sa.text(
            "INSERT INTO pesos_corporais (usuario_id, data, peso_kg, origem, criado_em) "
            "SELECT id, :hoje, peso_kg, 'perfil', CURRENT_TIMESTAMP FROM users "
            "WHERE peso_kg IS NOT NULL AND peso_kg >= 30 AND peso_kg <= 300"
        ).bindparams(hoje=hoje)
    )


def downgrade():
    op.drop_table('pesos_corporais')

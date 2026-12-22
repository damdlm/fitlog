"""Avaliação física (avaliacoes_fisicas)

Medidas do corpo por data (peso, altura, circunferências e dobras), da
tela Avaliação Física do aluno. Cria também a linha da tela em
telas_controladas, livre (o admin pode passar a exigir plano). Nenhum
dado existente muda.

Revision ID: f5b9d3a7c2e4
Revises: e4a8c2f6b1d9
Create Date: 2026-12-22 13:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'f5b9d3a7c2e4'
down_revision = 'e4a8c2f6b1d9'
branch_labels = None
depends_on = None

MEDIDAS = (
    'torax_cm', 'cintura_cm', 'abdomen_cm', 'quadril_cm', 'coxa_cm', 'panturrilha_cm', 'braco_cm', 'antebraco_cm',
    'dobra_peitoral_mm', 'dobra_abdominal_mm', 'dobra_coxa_mm', 'dobra_triceps_mm', 'dobra_suprailiaca_mm',
)


def upgrade():
    op.create_table(
        'avaliacoes_fisicas',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('data', sa.Date(), nullable=False),
        sa.Column('peso_kg', sa.Numeric(6, 3), nullable=False),
        sa.Column('altura_cm', sa.Numeric(4, 1), nullable=False),
        *[sa.Column(nome, sa.Numeric(4, 1), nullable=True) for nome in MEDIDAS],
        sa.Column('registrado_por_id', sa.Integer(), nullable=True),
        sa.Column('criado_em', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('peso_kg >= 30 AND peso_kg <= 300', name='ck_avaliacao_fisica_peso'),
        sa.CheckConstraint('altura_cm >= 120 AND altura_cm <= 230', name='ck_avaliacao_fisica_altura'),
        sa.ForeignKeyConstraint(['usuario_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['registrado_por_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('usuario_id', 'data', name='uq_avaliacao_fisica_usuario_data'),
    )
    op.execute(
        "INSERT INTO telas_controladas (chave, nome_exibicao, bloqueia_sem_plano) "
        "SELECT 'avaliacao_fisica', 'Avaliação Física', false "
        "WHERE NOT EXISTS (SELECT 1 FROM telas_controladas WHERE chave = 'avaliacao_fisica')"
    )


def downgrade():
    op.execute("DELETE FROM telas_controladas WHERE chave = 'avaliacao_fisica'")
    op.drop_table('avaliacoes_fisicas')

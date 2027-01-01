"""Usuários: senha escolhida por outra pessoa

- users.senha_de_terceiro: o Início convida o aluno a trocar a senha
- Alunos que já foram cadastrados pelo professor e nunca trocaram a senha
  também recebem o convite. São os que nasceram já vinculados (o cadastro
  grava a conta e o vínculo no mesmo instante).

Revision ID: d9f7b1e5a8c0
Revises: c8e6a0d4f7b9
Create Date: 2027-01-01 08:00:00.000000
"""
from datetime import timedelta

from alembic import op
import sqlalchemy as sa

revision = 'd9f7b1e5a8c0'
down_revision = 'c8e6a0d4f7b9'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('senha_de_terceiro', sa.Boolean(), nullable=False, server_default=sa.false()))

    users = sa.table('users', sa.column('id', sa.Integer), sa.column('created_at', sa.DateTime(timezone=True)),
                     sa.column('tipo_usuario', sa.String), sa.column('session_version', sa.Integer),
                     sa.column('senha_de_terceiro', sa.Boolean))
    vinculos = sa.table('aluno_professor', sa.column('aluno_id', sa.Integer),
                        sa.column('data_associacao', sa.DateTime(timezone=True)))
    bind = op.get_bind()
    linhas = bind.execute(
        sa.select(users.c.id, users.c.created_at, vinculos.c.data_associacao)
        .join(vinculos, vinculos.c.aluno_id == users.c.id)
        # set_password soma 1: até 1, a senha é a do cadastro
        .where(users.c.tipo_usuario == 'aluno', users.c.session_version <= 1)).all()
    ids = [i for i, criado, vinculado in linhas
           if criado and vinculado and abs(vinculado - criado) <= timedelta(seconds=10)]
    if ids:
        bind.execute(users.update().where(users.c.id.in_(ids)).values(senha_de_terceiro=True))


def downgrade():
    with op.batch_alter_table('users') as batch:
        batch.drop_column('senha_de_terceiro')

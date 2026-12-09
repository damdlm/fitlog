"""Base: tabelas que já existiam antes da primeira migração

As tabelas originais do FitLog (users, registros_treino, historico_treino
etc.) foram criadas por db.create_all(), antes de o projeto usar o Alembic;
a primeira migração (a1b2c3d4e5f6) já supunha que elas existiam. Sem esta
base, "alembic upgrade head" num banco vazio falhava e não havia como
recriar o banco (ou testar as migrações no CI) só com o histórico.

Estrutura = a de antes de a1b2c3d4e5f6: models atuais menos tudo o que as
migrações seguintes acrescentam, mais o que elas removeram (tabela treinos,
coluna treino_id). Conferido no CI: upgrade do zero até a head termina com
o mesmo schema dos models (tests/migracoes/test_migracoes_postgres.py).

Produção NÃO executa esta migração: o banco já está registrado numa revisão
posterior, e o Alembic considera esta base como aplicada.

Revision ID: 0a0b0c0d0e0f
Revises:
Create Date: 2026-12-09 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '0a0b0c0d0e0f'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('username', sa.String(length=80), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=False),
        sa.Column('password_hash', sa.String(length=200), nullable=False),
        sa.Column('tipo_usuario', sa.String(length=20), nullable=False),
        sa.Column('nome_completo', sa.String(length=200), nullable=True),
        sa.Column('telefone', sa.String(length=20), nullable=True),
        sa.Column('data_nascimento', sa.Date(), nullable=True),
        sa.Column('ativo', sa.Boolean(), nullable=True),
        sa.Column('is_admin', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_login', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('email'),
        sa.UniqueConstraint('username')
    )
    op.create_table(
        'musculos',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('nome', sa.String(length=50), nullable=False),
        sa.Column('nome_exibicao', sa.String(length=50), nullable=False),
        sa.Column('descricao', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('nome')
    )
    op.create_table(
        'exercicios_sistema',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('id_original', sa.String(length=50), nullable=False),
        sa.Column('nome', sa.String(length=200), nullable=False),
        sa.Column('categoria', sa.String(length=100), nullable=True),
        sa.Column('parte_corpo', sa.String(length=100), nullable=True),
        sa.Column('equipamento', sa.String(length=100), nullable=True),
        sa.Column('instrucao_pt', sa.Text(), nullable=True),
        sa.Column('passos_pt', sa.JSON(), nullable=True),
        sa.Column('grupo_muscular', sa.String(length=100), nullable=True),
        sa.Column('musculos_secundarios', sa.JSON(), nullable=True),
        sa.Column('alvo', sa.String(length=100), nullable=True),
        sa.Column('imagem', sa.String(length=300), nullable=True),
        sa.Column('gif_url', sa.String(length=300), nullable=True),
        sa.Column('media_id', sa.String(length=50), nullable=True),
        sa.Column('data_criacao_original', sa.DateTime(timezone=True), nullable=True),
        sa.Column('atribuicao', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('id_original')
    )
    op.create_index('idx_exercicios_sistema_categoria', 'exercicios_sistema', ['categoria'], unique=False)
    op.create_index('idx_exercicios_sistema_grupo_muscular', 'exercicios_sistema', ['grupo_muscular'], unique=False)
    op.create_table(
        'exercicios_usuario',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('nome', sa.String(length=200), nullable=False),
        sa.Column('descricao', sa.Text(), nullable=True),
        sa.Column('musculo_id', sa.Integer(), nullable=True),
        sa.Column('observacoes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['musculo_id'], ['musculos.id']),
        sa.ForeignKeyConstraint(['usuario_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_exercicio_usuario_musculo', 'exercicios_usuario', ['musculo_id'], unique=False)
    op.create_index('idx_exercicio_usuario_usuario', 'exercicios_usuario', ['usuario_id'], unique=False)
    op.create_table(
        'aluno_professor',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('aluno_id', sa.Integer(), nullable=False),
        sa.Column('professor_id', sa.Integer(), nullable=False),
        sa.Column('data_associacao', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ativo', sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(['aluno_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['professor_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('aluno_id')
    )
    op.create_index('idx_aluno_professor_aluno', 'aluno_professor', ['aluno_id'], unique=False)
    op.create_index('idx_aluno_professor_professor', 'aluno_professor', ['professor_id'], unique=False)
    op.create_table(
        'solicitacoes_vinculo',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('aluno_id', sa.Integer(), nullable=False),
        sa.Column('professor_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('data_solicitacao', sa.DateTime(timezone=True), nullable=True),
        sa.Column('data_resposta', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['aluno_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['professor_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_solicitacao_professor', 'solicitacoes_vinculo', ['professor_id'], unique=False)
    op.create_index('idx_solicitacao_status', 'solicitacoes_vinculo', ['status'], unique=False)
    op.create_table(
        'versoes_globais',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('numero_versao', sa.Integer(), nullable=False),
        sa.Column('descricao', sa.String(length=200), nullable=False),
        sa.Column('divisao', sa.String(length=10), nullable=False),
        sa.Column('data_inicio', sa.Date(), nullable=False),
        sa.Column('data_fim', sa.Date(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'numero_versao', name='unique_versao_por_usuario')
    )
    op.create_index('idx_versao_user_data', 'versoes_globais', ['user_id', 'data_inicio', 'data_fim'], unique=False)
    # Tabela "treinos" (A/B/C por usuário), removida em e1f2a3b4c5d6 --
    # mesma definição que o downgrade daquela migração recria.
    op.create_table(
        'treinos',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('codigo', sa.String(length=1), nullable=False),
        sa.Column('nome', sa.String(length=100), nullable=False),
        sa.Column('descricao', sa.String(length=100), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'codigo', name='unique_treino_por_usuario')
    )
    op.create_index('idx_treino_user', 'treinos', ['user_id'], unique=False)
    op.create_index('idx_treino_codigo', 'treinos', ['codigo'], unique=False)
    op.create_table(
        'treinos_versao',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('versao_id', sa.Integer(), nullable=False),
        sa.Column('treino_id', sa.Integer(), nullable=False),
        sa.Column('nome_treino', sa.String(length=100), nullable=False),
        sa.Column('descricao_treino', sa.String(length=200), nullable=True),
        sa.Column('ordem', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['versao_id'], ['versoes_globais.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['treino_id'], ['treinos.id'], name='treinos_versao_treino_id_fkey', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('versao_id', 'treino_id', name='unique_treino_na_versao')
    )
    op.create_index('idx_treino_versao_treino', 'treinos_versao', ['treino_id'], unique=False)
    op.create_index('idx_treino_versao_versao', 'treinos_versao', ['versao_id'], unique=False)
    op.create_table(
        'versao_exercicios',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('treino_versao_id', sa.Integer(), nullable=False),
        sa.Column('exercicio_usuario_id', sa.Integer(), nullable=True),
        sa.Column('exercicio_base_id', sa.Integer(), nullable=True),
        sa.Column('ordem', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['exercicio_usuario_id'], ['exercicios_usuario.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['treino_versao_id'], ['treinos_versao.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('treino_versao_id', 'exercicio_base_id', name='unique_exercicio_base_na_versao'),
        sa.UniqueConstraint('treino_versao_id', 'exercicio_usuario_id', name='unique_exercicio_usuario_na_versao')
    )
    op.create_index('idx_versao_exercicio_treino', 'versao_exercicios', ['treino_versao_id'], unique=False)
    op.create_table(
        'registros_treino',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('treino_id', sa.Integer(), nullable=False),
        sa.Column('versao_id', sa.Integer(), nullable=False),
        sa.Column('periodo', sa.String(length=50), nullable=False),
        sa.Column('semana', sa.Integer(), nullable=False),
        sa.Column('exercicio_usuario_id', sa.Integer(), nullable=True),
        sa.Column('exercicio_base_id', sa.Integer(), nullable=True),
        sa.Column('data_registro', sa.DateTime(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['exercicio_usuario_id'], ['exercicios_usuario.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['versao_id'], ['versoes_globais.id']),
        sa.ForeignKeyConstraint(['treino_id'], ['treinos.id'], name='registros_treino_treino_id_fkey'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_registro_busca', 'registros_treino', ['user_id', 'treino_id', 'periodo', 'semana'], unique=False)
    op.create_index('idx_registro_exercicio_base', 'registros_treino', ['exercicio_base_id'], unique=False)
    op.create_index('idx_registro_exercicio_usuario', 'registros_treino', ['exercicio_usuario_id'], unique=False)
    op.create_index('idx_registro_periodo_semana', 'registros_treino', ['periodo', 'semana'], unique=False)
    op.create_index('idx_registro_user_data', 'registros_treino', ['user_id', 'data_registro'], unique=False)
    op.create_index('idx_registro_versao', 'registros_treino', ['versao_id'], unique=False)
    op.create_table(
        'historico_treino',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('registro_id', sa.Integer(), nullable=False),
        sa.Column('carga', sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column('repeticoes', sa.Integer(), nullable=False),
        sa.Column('ordem', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['registro_id'], ['registros_treino.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_historico_carga', 'historico_treino', ['carga'], unique=False)
    op.create_index('idx_historico_registro', 'historico_treino', ['registro_id'], unique=False)


def downgrade():
    for tabela in ('historico_treino', 'registros_treino', 'versao_exercicios', 'treinos_versao',
                   'treinos', 'versoes_globais', 'solicitacoes_vinculo', 'aluno_professor',
                   'exercicios_usuario', 'exercicios_sistema', 'musculos', 'users'):
        op.drop_table(tabela)

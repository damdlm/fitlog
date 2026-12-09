"""Migrações do Alembic num Postgres de verdade (job "postgres" do CI).

Só roda com MIGRACOES_DATABASE_URL apontando para um banco DESCARTÁVEL: o
teste apaga o schema public inteiro. Sem a variável, é pulado (SQLite não
serve: as migrações usam SQL do Postgres).

O que garante:
- o banco nasce do zero só com as migrações (upgrade head num banco vazio);
- o schema que elas montam é igual ao dos models -- coluna, tipo, índice
  ou restrição criada no model sem migração (ou o contrário) quebra aqui,
  e não no deploy;
- a migração mais recente desce e sobe de novo (downgrade -1 / upgrade);
- o histórico inteiro desce até a base e sobe de novo;
- um banco já na última revisão (como o de produção) não executa nada.
"""
import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

URL = os.environ.get('MIGRACOES_DATABASE_URL', '')

pytestmark = pytest.mark.skipif(
    not URL.startswith('postgresql'),
    reason='defina MIGRACOES_DATABASE_URL (Postgres descartável) para testar as migrações',
)

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(scope='module')
def alembic_cfg():
    # migrations/env.py lê DATABASE_URL do ambiente.
    anterior = os.environ.get('DATABASE_URL')
    os.environ['DATABASE_URL'] = URL
    cfg = Config(os.path.join(RAIZ, 'alembic.ini'))
    cfg.set_main_option('script_location', os.path.join(RAIZ, 'migrations'))
    yield cfg
    if anterior is None:
        os.environ.pop('DATABASE_URL', None)
    else:
        os.environ['DATABASE_URL'] = anterior


@pytest.fixture(scope='module')
def motor():
    e = create_engine(URL)
    with e.begin() as c:
        c.execute(text('DROP SCHEMA public CASCADE'))
        c.execute(text('CREATE SCHEMA public'))
    yield e
    e.dispose()


def _diferencas_com_models(motor):
    import models
    with motor.connect() as c:
        ctx = MigrationContext.configure(c, opts={'compare_type': True})
        return compare_metadata(ctx, models.db.metadata)


def _revisao_atual(motor):
    with motor.connect() as c:
        return MigrationContext.configure(c).get_current_revision()


def _tabelas(motor):
    return set(inspect(motor).get_table_names()) - {'alembic_version'}


def test_uma_unica_head(alembic_cfg):
    heads = ScriptDirectory.from_config(alembic_cfg).get_heads()
    assert len(heads) == 1, f'mais de uma head (migrações em paralelo?): {heads}'


def test_banco_do_zero_ate_a_head_igual_aos_models(alembic_cfg, motor):
    command.upgrade(alembic_cfg, 'head')
    head = ScriptDirectory.from_config(alembic_cfg).get_current_head()
    assert _revisao_atual(motor) == head
    assert _diferencas_com_models(motor) == []


def test_ultima_migracao_desce_e_sobe(alembic_cfg, motor):
    command.downgrade(alembic_cfg, '-1')
    command.upgrade(alembic_cfg, 'head')
    assert _diferencas_com_models(motor) == []


def test_historico_inteiro_desce_e_sobe(alembic_cfg, motor):
    command.downgrade(alembic_cfg, 'base')
    assert _tabelas(motor) == set()
    command.upgrade(alembic_cfg, 'head')
    assert _diferencas_com_models(motor) == []


def test_banco_na_head_nao_executa_nada(alembic_cfg, motor):
    """Produção já está registrada na head: um novo upgrade não pode criar
    nem alterar nada -- inclusive a migração base 0a0b0c0d0e0f, anterior a
    todas. Simula com um banco vazio só com alembic_version na head."""
    with motor.begin() as c:
        c.execute(text('DROP SCHEMA public CASCADE'))
        c.execute(text('CREATE SCHEMA public'))
    command.stamp(alembic_cfg, 'head')
    command.upgrade(alembic_cfg, 'head')
    assert _tabelas(motor) == set()

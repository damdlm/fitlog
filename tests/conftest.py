import os
import time

# O app grava/compara datas em UTC (datetime.now(timezone.utc).date()), mas os
# testes usam date.today(), que segue o fuso da MÁQUINA. Rodando no Brasil
# (UTC-3), entre 21h e meia-noite as duas datas diferem e testes de "data de
# hoje" falham sem haver bug. Fixar UTC aqui deixa o resultado igual em
# qualquer máquina (o CI do GitHub já roda em UTC).
os.environ['TZ'] = 'UTC'
if hasattr(time, 'tzset'):
    time.tzset()

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from app import create_app
from models import db as _db
from config import Config

class TestConfig(Config):
    TESTING = True
    # TEST_DATABASE_URL (opcional) roda os testes num Postgres de verdade --
    # usado pelo job "postgres" do CI, que pega diferenças entre o SQLite
    # dos testes e o Postgres da produção. Sem ela, SQLite em memória.
    # ATENÇÃO: cada teste apaga todas as tabelas no fim (drop_all); nunca
    # aponte para um banco com dados.
    SQLALCHEMY_DATABASE_URI = os.environ.get('TEST_DATABASE_URL') or 'sqlite:///:memory:'
    if SQLALCHEMY_DATABASE_URI.startswith('postgresql'):
        # Sessão em UTC, como o Postgres de produção (o serviço no Railway
        # não define fuso): datas gravadas em colunas sem fuso não mudam de
        # dia conforme a máquina onde o teste roda.
        SQLALCHEMY_ENGINE_OPTIONS = {**Config.SQLALCHEMY_ENGINE_OPTIONS,
                                     'connect_args': {'options': '-c timezone=UTC'}}
    WTF_CSRF_ENABLED = False
    # Testes criam usuários direto no banco, sem confirmar e-mail; os testes
    # de verificação de e-mail ligam esta flag explicitamente.
    EMAIL_VERIFICACAO_OBRIGATORIA = False


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    """Habilita a checagem/aplicação de FOREIGN KEY no SQLite dos testes.

    O SQLite não aplica `ondelete='CASCADE'` (nem qualquer outra
    constraint de FK) a menos que `PRAGMA foreign_keys=ON` seja
    executado por conexão -- diferente do Postgres (produção), onde o
    cascade é sempre aplicado no nível do banco. Sem isso, um
    `Query.delete()` em massa não apaga as linhas filhas (ex.:
    historico_treino ao deletar registro_treino), e como o SQLite
    reaproveita o menor ID livre, um INSERT seguinte pode reaproveitar
    o ID do registro apagado e "herdar" as linhas órfãs antigas --
    mascarando bugs e fazendo os testes divergirem do comportamento
    real de produção.
    """
    if dbapi_connection.__class__.__module__.startswith('sqlite3'):
        cursor = dbapi_connection.cursor()
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.close()


_EM_POSTGRES = TestConfig.SQLALCHEMY_DATABASE_URI.startswith('postgresql')

if _EM_POSTGRES:
    # Começa de um banco limpo (sobra de uma execução interrompida).
    # As tabelas são criadas uma vez (create_all do create_app) e
    # esvaziadas depois de cada teste: criar e apagar as 30 tabelas por
    # teste, como no SQLite em memória, deixava a suíte ~10x mais lenta.
    from sqlalchemy import create_engine as _create_engine
    _motor = _create_engine(TestConfig.SQLALCHEMY_DATABASE_URI)
    _db.metadata.drop_all(_motor)
    _motor.dispose()


def _esvaziar_tabelas_postgres():
    # Cada teste cria um app (e um pool de conexões) novo; conexões de
    # testes anteriores que ficaram abertas -- às vezes no meio de uma
    # transação -- travariam o TRUNCATE. Num banco só de testes, derrubar
    # todas as outras conexões é o jeito determinístico de seguir.
    _db.session.execute(text(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid()"
    ))
    nomes = ', '.join(f'"{t.name}"' for t in _db.metadata.sorted_tables)
    _db.session.execute(text(f'TRUNCATE {nomes} RESTART IDENTITY CASCADE'))
    _db.session.commit()
    _db.session.remove()
    _db.engine.dispose()


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        _db.create_all()
        _seed_telas_controladas()
        _seed_telas_controladas_professor()
        yield app
        _db.session.remove()
        if _EM_POSTGRES:
            _esvaziar_tabelas_postgres()
        else:
            _db.drop_all()


def _seed_telas_controladas():
    """Espelha o seed da migration a1b2c3d4e5f6 -- os testes precisam
    ver o mesmo estado inicial que a aplicação real tem em produção
    (db.create_all() não roda migrations, só cria o schema vazio)."""
    from models import TelaControlada
    _db.session.bulk_save_objects([
        TelaControlada(chave='estatisticas', nome_exibicao='Estatísticas', bloqueia_sem_plano=True),
        TelaControlada(chave='tabela_progresso', nome_exibicao='Tabela de Progresso', bloqueia_sem_plano=True),
        TelaControlada(chave='fitbot', nome_exibicao='FitBot', bloqueia_sem_plano=True),
        TelaControlada(chave='calendario', nome_exibicao='Calendário', bloqueia_sem_plano=False),
        TelaControlada(chave='ranking', nome_exibicao='Ranking', bloqueia_sem_plano=False),
        TelaControlada(chave='dashboard', nome_exibicao='Dashboard', bloqueia_sem_plano=False),
        TelaControlada(chave='avaliacao_fisica', nome_exibicao='Avaliação Física', bloqueia_sem_plano=False),
    ])
    _db.session.commit()


def _seed_telas_controladas_professor():
    """Espelha o seed da migration d5e6f7a8b9c0 (telas_controladas_
    professor) -- mesmo motivo de _seed_telas_controladas acima."""
    from models import TelaControladaProfessor
    _db.session.bulk_save_objects([
        TelaControladaProfessor(chave='professor_dashboard', nome_exibicao='Painel', bloqueia_sem_plano=True),
        TelaControladaProfessor(chave='professor_meus_alunos', nome_exibicao='Meus Alunos', bloqueia_sem_plano=True),
        TelaControladaProfessor(chave='professor_novo_aluno', nome_exibicao='Novo Aluno', bloqueia_sem_plano=True),
        TelaControladaProfessor(chave='professor_solicitacoes', nome_exibicao='Solicitações', bloqueia_sem_plano=True),
    ])
    _db.session.commit()

@pytest.fixture
def client(app):
    return app.test_client()

@pytest.fixture
def db(app):
    return _db


@pytest.fixture(autouse=True)
def _lgpd_aceite_bypass_por_padrao(request, monkeypatch):
    """A grande maioria dos testes cria usuários direto no banco (não
    passa por auth.register), então nunca teria um aceite de Termos/
    Política registrado -- e cairia sempre na tela de reaceite
    (app.py:_exigir_aceite_lgpd_atual) por um motivo que não tem nada a
    ver com o que o teste está validando.

    Por padrão, portanto, esse gate fica desligado nos testes. Quem
    precisa testar o fluxo de aceite de verdade usa
    @pytest.mark.lgpd_aceite (ver tests/test_privacidade.py), que pula
    este bypass e deixa a checagem real acontecer.
    """
    if request.node.get_closest_marker('lgpd_aceite'):
        return
    import services.privacidade_service as priv
    monkeypatch.setattr(
        priv.PrivacidadeService, 'precisa_aceitar_algum',
        staticmethod(lambda usuario_id: False),
    )

@pytest.fixture
def auth_client(client):
    """Cliente com usuário logado"""
    from models import User
    
    with client.application.app_context():
        user = User(username='teste', email='teste@teste.com', is_admin=True)
        user.set_password('123456')
        _db.session.add(user)
        _db.session.commit()
        
        client.post('/auth/login', data={
            'username': 'teste',
            'password': '123456'
        })
    
    return client



# ---------------------------------------------------------------------------
# Divisão da suíte em partes (CI): PYTEST_PARTE="i/n" roda só a parte i
# (0..n-1). A divisão é por ARQUIVO (fixtures de módulo continuam juntas) e
# estável (crc32 do caminho), então um teste novo cai sozinho numa das partes
# e a soma das n partes é sempre a suíte inteira. Sem a variável, roda tudo.
# Motivo: os runners do GitHub deste repositório têm 1 CPU, então paralelizar
# dentro do job (pytest-xdist) não ajuda; mais jobs, sim.
# ---------------------------------------------------------------------------
def pytest_collection_modifyitems(config, items):
    parte = os.environ.get('PYTEST_PARTE', '').strip()
    if not parte:
        return
    import zlib
    i, n = (int(x) for x in parte.split('/'))
    if not 0 <= i < n:
        raise ValueError(f'PYTEST_PARTE inválido: {parte!r} (use "i/n" com 0 <= i < n)')
    ficam, saem = [], []
    for item in items:
        arquivo = item.nodeid.split('::', 1)[0]
        (ficam if zlib.crc32(arquivo.encode()) % n == i else saem).append(item)
    items[:] = ficam
    config.hook.pytest_deselected(items=saem)
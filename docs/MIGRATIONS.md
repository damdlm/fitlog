# Estratégia de schema do banco

O FitLog usa uma estratégia **híbrida** para o schema do banco — importante
entender isso antes de mexer em `models.py` ou em `migrations/`.

## 1. Banco novo

- **Testes e dev local** → `db.create_all()` (boot da app em dev e
  fixtures de `tests/conftest.py`): rápido, a partir de `models.py`.
- **Qualquer banco que vai durar** (outro ambiente no Railway, banco
  recriado do zero) → `alembic upgrade head`. Desde 12/2026 isso funciona
  num banco vazio: a migração base `0a0b0c0d0e0f` cria as tabelas que já
  existiam antes de o projeto usar o Alembic (antes, a primeira migração
  supunha essas tabelas criadas por `create_all()` e o upgrade do zero
  falhava).

A base é história congelada: nunca é editada. Mudança de schema é sempre
uma migração nova (seção 2). Produção não executa a base -- o banco já
está registrado numa revisão posterior.

## 2. Banco existente (produção) → migrações incrementais do Alembic

`db.create_all()` não altera tabelas existentes. Qualquer mudança de
schema -- coluna, tabela, índice, tipo -- **precisa** de uma migração:

```bash
# depois de alterar models.py
alembic revision --autogenerate -m "descricao da mudanca"
# revisar o arquivo gerado em migrations/versions/ antes de commitar
alembic upgrade head
```

Encadeie no `down_revision` da última migração (uma única head).

## 3. O CI confere migrações e models (job "postgres")

`tests/migracoes/test_migracoes_postgres.py`, num Postgres 18 igual ao de
produção:

- `upgrade head` num banco vazio e comparação com os models
  (`alembic.autogenerate.compare_metadata`): coluna, índice ou restrição
  no model sem migração -- ou o contrário -- falha o CI e segura o deploy;
- `downgrade -1` + `upgrade head` (a migração nova desce e sobe);
- `downgrade base` + `upgrade head` (o histórico inteiro);
- banco já na head (como produção) não executa nada.

Para rodar localmente, num banco **descartável** (o teste apaga o schema):

```bash
MIGRACOES_DATABASE_URL=postgresql+psycopg://usuario@localhost/descartavel \
    python -m pytest tests/migracoes --no-cov
```

O mesmo job roda `tests/integration` no Postgres (`TEST_DATABASE_URL`).

O job só roda quando o commit mexe em código Python, `migrations/`,
`data/`, testes, requirements ou no CI (job "mudancas"); commit só de
CSS/JS/template/imagem o pula.

## Regra prática ao alterar `models.py`

- Toda mudança de schema em `models.py` vai junto com a migração
  correspondente, no mesmo commit -- sem ela o job "postgres" do CI falha
  (e o Railway não faz o deploy). O `alembic upgrade head` de produção roda
  no Pre-Deploy do serviço web.

## Verificando estado atual

```bash
alembic current       # revisão aplicada no banco
alembic history       # todas as revisões conhecidas
```
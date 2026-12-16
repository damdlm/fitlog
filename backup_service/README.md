# Backup do Postgres (backup_service)

`pg_dump` diário do banco de produção, enviado para um bucket do Railway.
Substitui os backups de volume e o PITR do plano Pro, que não existem no
Hobby. Protege contra perda de dados, mas volta só para o horário do último
backup (não minuto a minuto como o PITR): no pior caso, perde-se ~12 horas.

Fica num serviço separado porque o `pg_dump` precisa ser da mesma versão do
servidor (Postgres 18), e a imagem do app não traz o cliente do Postgres.
O Dockerfile parte de `postgres:18-alpine`: **ao atualizar a versão do
Postgres no Railway, atualize a tag aqui também.**

## O que é guardado

| Pasta no bucket | Quando | Quantos ficam |
|---|---|---|
| `postgres/diario/` | 2x por dia, 05:17 e 17:17 UTC (02:17 e 14:17 BRT) | 14 = 7 dias (`BACKUP_MANTER_DIARIOS`) |
| `postgres/semanal/` | primeiro backup de cada semana ISO | 5 (`BACKUP_MANTER_SEMANAIS`) |
| `postgres/mensal/` | primeiro backup de cada mês | 6 (`BACKUP_MANTER_MENSAIS`) |

Formato: `pg_dump --format=custom` (já comprimido). Antes de enviar, o script
confere o arquivo com `pg_restore --list`; depois de enviar, confere o tamanho
no bucket. A limpeza dos antigos só roda se o backup do dia deu certo, e só
mexe em arquivos `fitlog_*.dump` (um dump manual com outro nome fica lá).
O sha256 vai nos metadados de cada arquivo.

Depois de cada backup, o script confere o espaço do Postgres e manda um
**aviso ao Sentry** (sem marcar a execução como falha) quando:

- o banco (`pg_database_size`) passa de **3 GB** (`BACKUP_ALERTA_BANCO_GB`);
- o WAL acumulado em `pg_wal` passa de **500 MB** (`BACKUP_ALERTA_WAL_MB`;
  o normal é ~170 MB);
- o arquivamento do WAL do PITR tem uma falha mais recente que o último
  envio com sucesso.

Limite 0 desliga o aviso. No Hobby o volume do Postgres tem no máximo 5 GB
e não há monitores do Railway. O PITR (recurso do Pro) continuou ligado
depois do downgrade; se o Railway cortar o envio, o Postgres guarda o WAL
no volume (até ~2,3 GB pela configuração do pgBackRest) e o volume pode
encher. Os avisos de WAL e de arquivamento existem para isso: ao recebê-los,
confira os logs do Postgres (`archive-push`) e, se o PITR parou, desligue-o.

Falhou? O comando sai com código 1 (o Railway mostra a execução como falha)
e o erro vai para o Sentry, se `SENTRY_DSN` estiver definido.

## Railway

1. Bucket **`fitlog-backups`** (separado do `fitlog-media`, região `iad`, a
   mais próxima do banco).
2. Serviço **`fitlog-cron-backup-postgres`**, deste repositório, com
   **Root Directory = `backup_service`**. O `railway.json` daqui define o
   Dockerfile, a agenda do cron e o watch path (só rebuilda quando esta
   pasta muda).
3. Variáveis do serviço:

```
DATABASE_URL=${{Postgres.DATABASE_URL}}
BACKUP_S3_ENDPOINT=${{fitlog-backups.ENDPOINT}}
BACKUP_S3_BUCKET=${{fitlog-backups.BUCKET}}
BACKUP_S3_REGION=${{fitlog-backups.REGION}}
BACKUP_S3_ACCESS_KEY_ID=${{fitlog-backups.ACCESS_KEY_ID}}
BACKUP_S3_SECRET_ACCESS_KEY=${{fitlog-backups.SECRET_ACCESS_KEY}}
SENTRY_DSN=${{fitlog.SENTRY_DSN}}
```

Para rodar fora de hora: no serviço, **Cron → Run now**.

## Restaurar

Sempre num banco **novo/vazio** primeiro, para conferir; só depois trocar o
`DATABASE_URL` do app (ou restaurar por cima, com o app parado).

```bash
# 1. Baixar o dump: Railway > fitlog-backups > Files > o arquivo > Download
#    (ou com o aws cli e as credenciais do bucket)

# 2. Conferir o conteúdo
pg_restore --list fitlog_2026-12-15T0517Z.dump | head

# 3. Restaurar num banco vazio (pg_restore 18 ou mais novo)
createdb -h HOST -p PORTA -U USUARIO fitlog_restaurado
pg_restore --no-owner --no-privileges --exit-on-error \
  -d "postgresql://USUARIO:SENHA@HOST:PORTA/fitlog_restaurado" \
  fitlog_2026-12-15T0517Z.dump

# 4. Conferir: versão das migrações e contagens
psql "postgresql://.../fitlog_restaurado" -c "select version_num from alembic_version" \
  -c "select count(*) from users" -c "select count(*) from exercicios_sistema"
```

Restaurar por cima do banco de produção (último caso, com o app e os crons
parados): acrescente `--clean --if-exists` ao `pg_restore`.

### Depois de restaurar: refazer a cobrança a partir do Asaas

O banco volta para o horário do backup, mas os pagamentos feitos depois disso
continuam no Asaas (o Asaas não reenvia webhooks que já entregou). Com o app
já apontando para o banco restaurado, rode a reconciliação a partir do **dia
do backup** (o Asaas só informa a data dos pagamentos):

```bash
# 1. Simulação: mostra o que seria aplicado e o que conferir à mão
railway run flask billing-reconciliar --desde 2026-12-15

# 2. Aplica
railway run flask billing-reconciliar --desde 2026-12-15 --executar
```

Ela aplica, pelo mesmo caminho do webhook, os pagamentos confirmados que o
banco não tem (liberação de acesso, renovação do Pix contando da data do
pagamento, histórico financeiro e nota fiscal, sem duplicar nota que já
existe) e os estornos/contestações do pagamento que liberou cada acesso. Pode
rodar mais de uma vez: o que já foi aplicado não é aplicado de novo.
Detalhes em `docs/CRONS_COBRANCA.md`.

## Local

```bash
pip install boto3
DATABASE_URL=... BACKUP_S3_ENDPOINT=... BACKUP_S3_BUCKET=... \
BACKUP_S3_ACCESS_KEY_ID=... BACKUP_S3_SECRET_ACCESS_KEY=... \
python3 backup_service/backup.py
```

Testes: `tests/unit/test_backup_postgres.py`.
# Backup diário do Postgres (Railway Cron). Ver backup_service/README.md.
# A imagem do Postgres traz pg_dump/pg_restore da MESMA versão do servidor (18);
# a do app não tem cliente do Postgres. Ao atualizar o Postgres, atualize a tag.
FROM postgres:18-alpine

ENV PYTHONUNBUFFERED=1

RUN apk add --no-cache python3 py3-pip \
    && pip install --no-cache-dir --break-system-packages \
       boto3==1.35.0 sentry-sdk==2.17.0 \
    && pg_dump --version

WORKDIR /app
COPY backup.py .

# Sem o entrypoint do Postgres: este container não sobe banco nenhum.
ENTRYPOINT []
CMD ["python3", "/app/backup.py"]

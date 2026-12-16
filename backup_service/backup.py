#!/usr/bin/env python3
"""Backup diário do Postgres do FitLog para um bucket S3 (Railway Cron).

Roda como serviço próprio (`backup_service/`, imagem postgres:18-alpine) porque
o `pg_dump` precisa ser da mesma versão do servidor (ou mais nova), e a imagem
do app não traz o cliente do Postgres. Ver backup_service/README.md.

O que faz, a cada execução:
Roda duas vezes por dia (05:17 e 17:17 UTC), então perde-se no máximo
~12 horas de dados numa restauração.

1. `pg_dump --format=custom` (já comprimido) para um arquivo temporário,
   com até 3 tentativas (a rede privada pode demorar a responder no início).
2. Confere o arquivo com `pg_restore --list`: tem que ter dados de tabela.
3. Envia para `<prefixo>diario/fitlog_AAAA-MM-DDTHHMMZ.dump`, com o sha256
   nos metadados.
4. Promove a cópia: se ainda não existe o backup da semana ISO
   (`semanal/fitlog_AAAA-Www.dump`) ou do mês (`mensal/fitlog_AAAA-MM.dump`),
   copia o de hoje para lá. Assim, se o cron falhar num domingo ou no dia 1,
   a semana/o mês ainda ganham o seu backup no dia seguinte.
5. Retenção: em cada pasta, mantém os N mais recentes e apaga o resto.
   Só chega aqui se o backup de hoje subiu e foi conferido.
6. Mede o tamanho do banco e avisa o Sentry se passar de
   BACKUP_ALERTA_BANCO_GB. No Hobby o volume do Postgres é de no máximo
   5 GB e o plano não tem monitores; este é o aviso para agir antes de
   encher. Esse aviso nunca marca o backup como falha.

Termina com código 1 se qualquer etapa falhar (o Railway mostra a execução
como falha) e avisa o Sentry, se SENTRY_DSN estiver definido.

Variáveis de ambiente:
    DATABASE_URL                    obrigatória (${{Postgres.DATABASE_URL}})
    BACKUP_S3_ENDPOINT              obrigatória (${{fitlog-backups.ENDPOINT}})
    BACKUP_S3_BUCKET                obrigatória (${{fitlog-backups.BUCKET}})
    BACKUP_S3_ACCESS_KEY_ID         obrigatória
    BACKUP_S3_SECRET_ACCESS_KEY     obrigatória
    BACKUP_S3_REGION                opcional (padrão "auto")
    BACKUP_PREFIXO                  opcional (padrão "postgres/")
    BACKUP_MANTER_DIARIOS           opcional (padrão 14 = 7 dias, 2 por dia)
    BACKUP_MANTER_SEMANAIS          opcional (padrão 5)
    BACKUP_MANTER_MENSAIS           opcional (padrão 6)
    BACKUP_ALERTA_BANCO_GB          opcional (padrão 3; 0 desliga o aviso)
    SENTRY_DSN                      opcional
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

NOME = 'fitlog'
OBRIGATORIAS = ('DATABASE_URL', 'BACKUP_S3_ENDPOINT', 'BACKUP_S3_BUCKET',
                'BACKUP_S3_ACCESS_KEY_ID', 'BACKUP_S3_SECRET_ACCESS_KEY')


def log(msg):
    print(f'[backup] {msg}', flush=True)


# --------------------------------------------------------------------------- #
# Nomes das chaves
# --------------------------------------------------------------------------- #
def chaves_do_dia(agora, prefixo):
    """(diario, semanal, mensal) para o instante `agora` (UTC)."""
    ano_iso, semana_iso, _ = agora.isocalendar()
    return (
        f'{prefixo}diario/{NOME}_{agora:%Y-%m-%dT%H%MZ}.dump',
        f'{prefixo}semanal/{NOME}_{ano_iso}-W{semana_iso:02d}.dump',
        f'{prefixo}mensal/{NOME}_{agora:%Y-%m}.dump',
    )


# --------------------------------------------------------------------------- #
# Dump e conferência
# --------------------------------------------------------------------------- #
def gerar_dump(database_url, destino, tentativas=3, executar=subprocess.run, esperar=time.sleep):
    """Roda o pg_dump para `destino`. Levanta RuntimeError se todas falharem."""
    cmd = ['pg_dump', '--format=custom', '--no-password', f'--file={destino}',
           f'--dbname={database_url}']
    ultimo = ''
    for i in range(1, tentativas + 1):
        r = executar(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            return
        # Nunca mostrar a URL (tem a senha): só o stderr do pg_dump.
        ultimo = (r.stderr or '').strip()[-500:]
        log(f'pg_dump falhou (tentativa {i}/{tentativas}): {ultimo}')
        if i < tentativas:
            esperar(10 * i)
    raise RuntimeError(f'pg_dump falhou {tentativas} vezes: {ultimo}')


def conferir_dump(caminho, executar=subprocess.run):
    """Confere o arquivo com `pg_restore --list`. Devolve quantas tabelas têm
    dados no dump; levanta RuntimeError se o arquivo estiver vazio/ilegível."""
    if not os.path.isfile(caminho) or os.path.getsize(caminho) == 0:
        raise RuntimeError('arquivo de dump vazio ou inexistente')
    r = executar(['pg_restore', '--list', caminho], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f'pg_restore --list falhou: {(r.stderr or "").strip()[-500:]}')
    tabelas = sum(1 for linha in r.stdout.splitlines()
                  if not linha.startswith(';') and ' TABLE DATA ' in linha)
    if tabelas == 0:
        raise RuntimeError('o dump não tem dados de nenhuma tabela')
    return tabelas


def sha256_de(caminho):
    h = hashlib.sha256()
    with open(caminho, 'rb') as f:
        for bloco in iter(lambda: f.read(1024 * 1024), b''):
            h.update(bloco)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# Bucket
# --------------------------------------------------------------------------- #
def existe(cliente, bucket, chave):
    try:
        cliente.head_object(Bucket=bucket, Key=chave)
        return True
    except Exception as e:  # botocore ClientError 404 / NoSuchKey
        codigo = str(getattr(e, 'response', {}).get('Error', {}).get('Code', ''))
        if codigo in ('404', 'NoSuchKey', 'NotFound'):
            return False
        raise


def listar_chaves(cliente, bucket, prefixo):
    chaves = []
    for pagina in cliente.get_paginator('list_objects_v2').paginate(Bucket=bucket, Prefix=prefixo):
        chaves.extend(o['Key'] for o in pagina.get('Contents', []))
    return chaves


def aplicar_retencao(cliente, bucket, pasta, manter, proteger=()):
    """Apaga os backups mais antigos de `pasta`, mantendo os `manter` mais
    recentes (os nomes têm data, então a ordem alfabética é a cronológica).
    Só considera arquivos `.dump` com o nosso nome; nunca apaga `proteger`.
    Devolve as chaves apagadas."""
    if manter < 1:
        raise ValueError('a retenção precisa manter pelo menos 1 backup')
    nossas = sorted(k for k in listar_chaves(cliente, bucket, pasta)
                    if k[len(pasta):].startswith(f'{NOME}_') and k.endswith('.dump')
                    and '/' not in k[len(pasta):])
    apagar = [k for k in nossas[:-manter] if k not in proteger]
    for chave in apagar:
        cliente.delete_object(Bucket=bucket, Key=chave)
        log(f'retenção: apagado {chave}')
    return apagar


def _cliente_s3():
    import boto3
    from botocore.config import Config
    return boto3.client(
        's3', endpoint_url=os.environ['BACKUP_S3_ENDPOINT'],
        aws_access_key_id=os.environ['BACKUP_S3_ACCESS_KEY_ID'],
        aws_secret_access_key=os.environ['BACKUP_S3_SECRET_ACCESS_KEY'],
        region_name=os.getenv('BACKUP_S3_REGION') or 'auto',
        config=Config(signature_version='s3v4', retries={'max_attempts': 5, 'mode': 'standard'}))


def _avisar_sentry(exc=None, mensagem=None):
    if not os.getenv('SENTRY_DSN'):
        return
    try:
        import sentry_sdk
        sentry_sdk.init(dsn=os.environ['SENTRY_DSN'], environment='production')
        if exc is not None:
            sentry_sdk.capture_exception(exc)
        else:
            sentry_sdk.capture_message(mensagem, level='warning')
        sentry_sdk.flush(timeout=5)
    except Exception as e:  # o aviso nunca pode esconder a falha original
        log(f'não consegui avisar o Sentry: {e}')


def conferir_espaco(database_url, limite_gb, executar=subprocess.run):
    """Mede o banco com pg_database_size e avisa (log + Sentry) se passar
    de `limite_gb`. Devolve o tamanho em GB, ou None se não deu para medir.
    Nunca levanta exceção: o backup já está feito, o aviso é um extra."""
    try:
        r = executar(['psql', '--no-password', '--tuples-only', '--no-align',
                      f'--dbname={database_url}', '--command',
                      'select pg_database_size(current_database())'],
                     capture_output=True, text=True)
        if r.returncode != 0:
            log(f'não consegui medir o banco: {(r.stderr or "").strip()[-300:]}')
            return None
        tamanho_gb = int(r.stdout.strip()) / 1024 ** 3
    except Exception as e:
        log(f'não consegui medir o banco: {type(e).__name__}: {e}')
        return None
    log(f'tamanho do banco: {tamanho_gb:.2f} GB (aviso acima de {limite_gb:g} GB)')
    if limite_gb and tamanho_gb > limite_gb:
        msg = (f'Banco do FitLog com {tamanho_gb:.2f} GB, acima do aviso de {limite_gb:g} GB '
               f'(o volume do Postgres no Hobby tem no máximo 5 GB)')
        log('ALERTA: ' + msg)
        _avisar_sentry(mensagem=msg)
    return tamanho_gb


def _inteiro(nome, padrao):
    valor = os.getenv(nome)
    return int(valor) if valor else padrao


# --------------------------------------------------------------------------- #
# Execução
# --------------------------------------------------------------------------- #
def executar(cliente, bucket, database_url, agora=None, prefixo='postgres/',
             manter=(14, 5, 6), pasta_temp=None, executar_cmd=subprocess.run,
             esperar=time.sleep):
    """Faz o backup completo. Devolve um dict com o resumo; levanta exceção
    se algo falhar."""
    agora = agora or datetime.now(timezone.utc)
    k_diario, k_semanal, k_mensal = chaves_do_dia(agora, prefixo)
    inicio = time.monotonic()

    with tempfile.TemporaryDirectory(dir=pasta_temp) as tmp:
        arquivo = os.path.join(tmp, 'fitlog.dump')
        gerar_dump(database_url, arquivo, executar=executar_cmd, esperar=esperar)
        tabelas = conferir_dump(arquivo, executar=executar_cmd)
        tamanho = os.path.getsize(arquivo)
        sha = sha256_de(arquivo)
        log(f'dump ok: {tamanho / 1024 / 1024:.1f} MB, {tabelas} tabelas com dados, sha256 {sha[:12]}…')

        def enviar(chave):
            cliente.upload_file(arquivo, bucket, chave, ExtraArgs={
                'Metadata': {'sha256': sha, 'tabelas': str(tabelas)},
                'ContentType': 'application/octet-stream'})
            # Confere que chegou inteiro antes de seguir.
            enviado = cliente.head_object(Bucket=bucket, Key=chave)
            if int(enviado['ContentLength']) != tamanho:
                raise RuntimeError(f'{chave}: tamanho no bucket ({enviado["ContentLength"]}) '
                                   f'!= local ({tamanho})')
            log(f'enviado: {chave}')

        enviar(k_diario)

        # Envia de novo (em vez de copy_object) para não depender de o bucket
        # aceitar cópia no servidor; o arquivo tem poucos MB.
        promovidos = []
        for destino in (k_semanal, k_mensal):
            if not existe(cliente, bucket, destino):
                enviar(destino)
                promovidos.append(destino)

    apagados = []
    for pasta, n in zip(('diario/', 'semanal/', 'mensal/'), manter):
        apagados += aplicar_retencao(cliente, bucket, prefixo + pasta, n,
                                     proteger={k_diario, k_semanal, k_mensal})

    resumo = {'chave': k_diario, 'tamanho': tamanho, 'tabelas': tabelas, 'sha256': sha,
              'promovidos': promovidos, 'apagados': apagados,
              'segundos': round(time.monotonic() - inicio, 1)}
    log(f'concluído em {resumo["segundos"]}s')
    return resumo


def main():
    faltam = [v for v in OBRIGATORIAS if not os.getenv(v)]
    if faltam:
        log('faltam variáveis de ambiente: ' + ', '.join(faltam))
        return 1
    try:
        executar(
            _cliente_s3(), os.environ['BACKUP_S3_BUCKET'], os.environ['DATABASE_URL'],
            prefixo=os.getenv('BACKUP_PREFIXO') or 'postgres/',
            manter=(_inteiro('BACKUP_MANTER_DIARIOS', 14),
                    _inteiro('BACKUP_MANTER_SEMANAIS', 5),
                    _inteiro('BACKUP_MANTER_MENSAIS', 6)))
    except Exception as exc:
        log(f'FALHOU: {type(exc).__name__}: {exc}')
        _avisar_sentry(exc)
        return 1
    conferir_espaco(os.environ['DATABASE_URL'], float(os.getenv('BACKUP_ALERTA_BANCO_GB') or 3))
    return 0


if __name__ == '__main__':
    sys.exit(main())

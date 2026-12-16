"""backup_service/backup.py: backup diário do Postgres para o bucket.
Cliente S3 falso em memória e pg_dump/pg_restore simulados -- sem rede,
sem boto3 e sem Postgres."""
import importlib.util
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

CAMINHO = Path(__file__).resolve().parents[2] / 'backup_service' / 'backup.py'
spec = importlib.util.spec_from_file_location('backup_postgres', CAMINHO)
bk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bk)

DUMP = b'PGDMP-conteudo-falso'
LISTA_OK = (';\n; Archive created at ...\n;\n'
            '215; 1259 16390 TABLE public user postgres\n'
            '3601; 0 16390 TABLE DATA public user postgres\n'
            '3602; 0 16400 TABLE DATA public treino postgres\n')


class ErroS3(Exception):
    def __init__(self, codigo):
        super().__init__(codigo)
        self.response = {'Error': {'Code': codigo}}


class ClienteFalso:
    """Imita o mínimo do boto3: upload_file, head_object, list, delete."""

    def __init__(self, objetos=None, truncar=False, erro_head=None):
        self.objetos = dict(objetos or {})   # {chave: bytes}
        self.truncar = truncar
        self.erro_head = erro_head
        self.enviados, self.apagados = [], []

    def upload_file(self, Filename, Bucket, Key, ExtraArgs=None):
        dados = Path(Filename).read_bytes()
        self.objetos[Key] = dados[:1] if self.truncar else dados
        self.enviados.append(Key)

    def head_object(self, Bucket, Key):
        if self.erro_head:
            raise ErroS3(self.erro_head)
        if Key not in self.objetos:
            raise ErroS3('404')
        return {'ContentLength': len(self.objetos[Key])}

    def delete_object(self, Bucket, Key):
        del self.objetos[Key]
        self.apagados.append(Key)

    def get_paginator(self, nome):
        assert nome == 'list_objects_v2'
        objetos = self.objetos

        class Pag:
            def paginate(self, Bucket, Prefix=''):
                itens = [{'Key': k} for k in sorted(objetos) if k.startswith(Prefix)]
                for i in range(0, max(len(itens), 1), 2):  # páginas de 2 itens
                    yield {'Contents': itens[i:i + 2]}
        return Pag()


def comandos(falhas_dump=0, lista=LISTA_OK, lista_rc=0, dump=DUMP):
    """Simula subprocess.run para pg_dump (grava o arquivo) e pg_restore."""
    chamadas = []

    def run(cmd, capture_output, text):
        chamadas.append(cmd)
        if cmd[0] == 'pg_dump':
            if sum(1 for c in chamadas if c[0] == 'pg_dump') <= falhas_dump:
                return subprocess.CompletedProcess(cmd, 1, '', 'could not translate host name')
            destino = next(a for a in cmd if a.startswith('--file=')).split('=', 1)[1]
            Path(destino).write_bytes(dump)
            return subprocess.CompletedProcess(cmd, 0, '', '')
        assert cmd[:2] == ['pg_restore', '--list']
        return subprocess.CompletedProcess(cmd, lista_rc, lista, 'erro' if lista_rc else '')
    run.chamadas = chamadas
    return run


AGORA = datetime(2026, 12, 15, 5, 17, tzinfo=timezone.utc)   # terça, semana 51
URL = 'postgresql://u:SENHA_SECRETA@postgres.railway.internal:5432/railway'


def _rodar(cli, **kw):
    kw.setdefault('executar_cmd', comandos())
    return bk.executar(cli, 'bkt', URL, agora=AGORA, esperar=lambda s: None, **kw)


class TestChaves:
    def test_nomes_por_dia_semana_iso_e_mes(self):
        assert bk.chaves_do_dia(AGORA, 'postgres/') == (
            'postgres/diario/fitlog_2026-12-15T0517Z.dump',
            'postgres/semanal/fitlog_2026-W51.dump',
            'postgres/mensal/fitlog_2026-12.dump')

    def test_semana_iso_na_virada_do_ano(self):
        # 01/01/2027 é sexta e pertence à semana 53 de 2026
        _, semanal, mensal = bk.chaves_do_dia(datetime(2027, 1, 1, tzinfo=timezone.utc), 'p/')
        assert semanal == 'p/semanal/fitlog_2026-W53.dump'
        assert mensal == 'p/mensal/fitlog_2027-01.dump'


class TestExecutar:
    def test_primeiro_backup_envia_diario_semanal_e_mensal(self):
        cli = ClienteFalso()
        r = _rodar(cli)
        assert cli.enviados == ['postgres/diario/fitlog_2026-12-15T0517Z.dump',
                                'postgres/semanal/fitlog_2026-W51.dump',
                                'postgres/mensal/fitlog_2026-12.dump']
        assert all(v == DUMP for v in cli.objetos.values())
        assert r['tabelas'] == 2 and r['tamanho'] == len(DUMP) and r['apagados'] == []
        assert len(r['sha256']) == 64

    def test_semana_e_mes_ja_com_backup_so_envia_o_diario(self):
        cli = ClienteFalso({'postgres/semanal/fitlog_2026-W51.dump': b'x',
                            'postgres/mensal/fitlog_2026-12.dump': b'y'})
        r = _rodar(cli)
        assert cli.enviados == ['postgres/diario/fitlog_2026-12-15T0517Z.dump']
        assert r['promovidos'] == []

    def test_retencao_mantem_os_mais_recentes_e_ignora_arquivos_alheios(self):
        antigos = {f'postgres/diario/fitlog_2026-12-{d:02d}T0517Z.dump': b'a' for d in range(1, 15)}
        antigos['postgres/diario/manual-nao-mexer.dump'] = b'm'
        antigos['postgres/diario/sub/fitlog_2020-01-01T0000Z.dump'] = b's'
        antigos.update({f'postgres/mensal/fitlog_2026-{m:02d}.dump': b'm' for m in range(1, 12)})
        cli = ClienteFalso(antigos)
        r = _rodar(cli, manter=(3, 5, 6))
        diarios = sorted(k for k in cli.objetos if k.startswith('postgres/diario/fitlog_'))
        assert diarios == ['postgres/diario/fitlog_2026-12-13T0517Z.dump',
                           'postgres/diario/fitlog_2026-12-14T0517Z.dump',
                           'postgres/diario/fitlog_2026-12-15T0517Z.dump']
        assert 'postgres/diario/manual-nao-mexer.dump' in cli.objetos
        assert 'postgres/diario/sub/fitlog_2020-01-01T0000Z.dump' in cli.objetos
        mensais = sorted(k for k in cli.objetos if k.startswith('postgres/mensal/'))
        assert mensais[0] == 'postgres/mensal/fitlog_2026-07.dump' and len(mensais) == 6
        assert len(r['apagados']) == 12 + 6  # (14 + hoje) - 3 e (11 + este mês) - 6

    def test_pg_dump_tenta_de_novo_e_nao_expoe_a_senha(self, capsys):
        run = comandos(falhas_dump=2)
        _rodar(ClienteFalso(), executar_cmd=run)
        assert sum(1 for c in run.chamadas if c[0] == 'pg_dump') == 3
        assert 'SENHA_SECRETA' not in capsys.readouterr().out

    def test_pg_dump_sempre_falhando_nao_envia_nem_apaga_nada(self, capsys):
        cli = ClienteFalso({'postgres/diario/fitlog_2026-01-01T0000Z.dump': b'a'})
        with pytest.raises(RuntimeError, match='pg_dump falhou 3 vezes'):
            _rodar(cli, executar_cmd=comandos(falhas_dump=9), manter=(1, 1, 1))
        assert cli.enviados == [] and cli.apagados == []
        assert 'SENHA_SECRETA' not in capsys.readouterr().out

    @pytest.mark.parametrize('kw, msg', [
        ({'dump': b''}, 'vazio'),
        ({'lista_rc': 1}, 'pg_restore --list falhou'),
        ({'lista': ';\n215; 1259 16390 TABLE public user postgres\n'}, 'nenhuma tabela'),
    ])
    def test_dump_invalido_nao_sobe(self, kw, msg):
        cli = ClienteFalso()
        with pytest.raises(RuntimeError, match=msg):
            _rodar(cli, executar_cmd=comandos(**kw))
        assert cli.enviados == []

    def test_envio_truncado_falha_antes_da_retencao(self):
        cli = ClienteFalso({'postgres/diario/fitlog_2026-01-01T0000Z.dump': b'a'}, truncar=True)
        with pytest.raises(RuntimeError, match='tamanho no bucket'):
            _rodar(cli, manter=(1, 1, 1))
        assert cli.apagados == []

    def test_erro_inesperado_no_head_object_propaga(self):
        assert bk.existe(ClienteFalso(), 'b', 'x') is False
        with pytest.raises(ErroS3):
            bk.existe(ClienteFalso(erro_head='403'), 'b', 'x')

    def test_retencao_exige_manter_pelo_menos_um(self):
        with pytest.raises(ValueError):
            bk.aplicar_retencao(ClienteFalso(), 'b', 'p/', 0)


class TestMain:
    VARS = {'DATABASE_URL': URL, 'BACKUP_S3_ENDPOINT': 'https://s3', 'BACKUP_S3_BUCKET': 'bkt',
            'BACKUP_S3_ACCESS_KEY_ID': 'k', 'BACKUP_S3_SECRET_ACCESS_KEY': 's'}

    def _env(self, monkeypatch, **extra):
        for k in list(self.VARS) + ['SENTRY_DSN', 'BACKUP_MANTER_DIARIOS']:
            monkeypatch.delenv(k, raising=False)
        for k, v in {**self.VARS, **extra}.items():
            monkeypatch.setenv(k, v)

    def test_sem_variaveis_sai_com_1(self, monkeypatch, capsys):
        monkeypatch.delenv('BACKUP_S3_BUCKET', raising=False)
        assert bk.main() == 1
        assert 'BACKUP_S3_BUCKET' in capsys.readouterr().out

    def test_retencao_padrao_guarda_7_dias_com_2_backups_por_dia(self, monkeypatch):
        self._env(monkeypatch)
        recebido = {}
        monkeypatch.setattr(bk, '_cliente_s3', lambda: 'cli')
        monkeypatch.setattr(bk, 'executar', lambda cli, b, url, **kw: recebido.update(kw))
        monkeypatch.setattr(bk, 'conferir_espaco', lambda url, lim, wal: recebido.update(limite=lim, wal=wal))
        assert bk.main() == 0
        assert recebido['manter'] == (14, 5, 6)
        assert recebido['limite'] == 3.0 and recebido['wal'] == 500.0

    def test_sucesso_sai_com_0_e_le_a_retencao(self, monkeypatch):
        self._env(monkeypatch, BACKUP_MANTER_DIARIOS='2')
        recebido = {}
        monkeypatch.setattr(bk, '_cliente_s3', lambda: 'cli')
        monkeypatch.setattr(bk, 'executar', lambda cli, b, url, **kw: recebido.update(kw, cli=cli, b=b))
        monkeypatch.setattr(bk, 'conferir_espaco', lambda url, lim, wal: None)
        assert bk.main() == 0
        assert recebido['manter'] == (2, 5, 6)  # diários vem da variável and recebido['prefixo'] == 'postgres/'
        assert recebido['cli'] == 'cli' and recebido['b'] == 'bkt'

    def test_falha_sai_com_1_e_avisa_o_sentry(self, monkeypatch, capsys):
        self._env(monkeypatch, SENTRY_DSN='https://x@sentry.invalid/1')
        avisos = []
        monkeypatch.setattr(bk, '_cliente_s3', lambda: None)

        def quebrar(*a, **kw):
            raise RuntimeError('deu ruim')
        monkeypatch.setattr(bk, 'executar', quebrar)
        import sentry_sdk
        monkeypatch.setattr(sentry_sdk, 'init', lambda **kw: None)
        monkeypatch.setattr(sentry_sdk, 'capture_exception', avisos.append)
        monkeypatch.setattr(sentry_sdk, 'flush', lambda timeout: None)
        assert bk.main() == 1
        assert 'FALHOU: RuntimeError: deu ruim' in capsys.readouterr().out
        assert len(avisos) == 1

    def test_falha_no_sentry_nao_esconde_a_falha(self, monkeypatch, capsys):
        self._env(monkeypatch, SENTRY_DSN='https://x@sentry.invalid/1')
        import sentry_sdk

        def init_quebrado(**kw):
            raise OSError('sem rede')
        monkeypatch.setattr(sentry_sdk, 'init', init_quebrado)
        bk._avisar_sentry(RuntimeError('x'))
        assert 'não consegui avisar o Sentry' in capsys.readouterr().out

    def test_falha_no_backup_nao_mede_o_banco(self, monkeypatch):
        self._env(monkeypatch)
        monkeypatch.setattr(bk, '_cliente_s3', lambda: None)

        def quebrar(*a, **kw):
            raise RuntimeError('x')
        monkeypatch.setattr(bk, 'executar', quebrar)
        monkeypatch.setattr(bk, 'conferir_espaco', lambda *a: pytest.fail('não devia medir'))
        assert bk.main() == 1

    def test_sem_sentry_dsn_nao_tenta_avisar(self, monkeypatch):
        monkeypatch.delenv('SENTRY_DSN', raising=False)
        bk._avisar_sentry(RuntimeError('x'))  # não levanta

    def test_cliente_s3_usa_as_variaveis(self, monkeypatch):
        self._env(monkeypatch)
        boto3 = pytest.importorskip('boto3')
        criado = {}
        monkeypatch.setattr(boto3, 'client', lambda *a, **kw: criado.update(kw) or 'cli')
        assert bk._cliente_s3() == 'cli'
        assert criado['endpoint_url'] == 'https://s3' and criado['region_name'] == 'auto'


GB, MB = 1024 ** 3, 1024 ** 2


def _psql(banco=int(0.5 * GB), wal=170 * MB, falha_ha=-1, erro=None, rc_wal=0):
    """Simula o psql respondendo pela consulta: tamanho do banco, soma do
    pg_wal e segundos desde a última falha de arquivamento."""
    chamadas = []

    def run(cmd, capture_output, text):
        chamadas.append(cmd)
        if erro:
            raise erro
        sql = cmd[-1]
        if 'pg_database_size' in sql:
            return subprocess.CompletedProcess(cmd, 0, f'{banco}\n', '')
        if 'pg_ls_waldir' in sql:
            if rc_wal:
                return subprocess.CompletedProcess(cmd, 1, '', 'permission denied for function pg_ls_waldir')
            return subprocess.CompletedProcess(cmd, 0, f'{wal}\n', '')
        assert 'pg_stat_archiver' in sql
        return subprocess.CompletedProcess(cmd, 0, f'{falha_ha}\n', '')
    run.chamadas = chamadas
    return run


@pytest.fixture
def avisos(monkeypatch):
    lista = []
    monkeypatch.setattr(bk, '_avisar_sentry', lambda **kw: lista.append(kw['mensagem']))
    return lista


class TestEspaco:
    def test_tudo_normal_so_registra(self, avisos, capsys):
        run = _psql()
        m = bk.conferir_espaco(URL, 3, 500, executar=run)
        assert m['banco_gb'] == pytest.approx(0.5) and m['wal_mb'] == pytest.approx(170)
        assert m['arquivamento_ok'] is True and avisos == []
        assert all(c[0] == 'psql' for c in run.chamadas) and len(run.chamadas) == 3
        out = capsys.readouterr().out
        assert '0.50 GB' in out and '170 MB' in out and 'em dia' in out
        assert 'SENHA_SECRETA' not in out

    def test_banco_acima_do_limite_avisa(self, avisos):
        bk.conferir_espaco(URL, 3, 500, executar=_psql(banco=int(3.2 * GB)))
        assert len(avisos) == 1 and '3.20 GB' in avisos[0]

    def test_wal_acumulado_avisa(self, avisos):
        bk.conferir_espaco(URL, 3, 500, executar=_psql(wal=800 * MB))
        assert len(avisos) == 1 and '800 MB' in avisos[0] and 'PITR' in avisos[0]

    def test_arquivamento_falhando_avisa(self, avisos):
        m = bk.conferir_espaco(URL, 3, 500, executar=_psql(falha_ha=1800))
        assert m['arquivamento_ok'] is False
        assert len(avisos) == 1 and 'há 30 min' in avisos[0]

    def test_tudo_errado_manda_os_tres_avisos(self, avisos):
        bk.conferir_espaco(URL, 3, 500, executar=_psql(banco=4 * GB, wal=2 * GB, falha_ha=60))
        assert len(avisos) == 3

    def test_limites_zero_desligam_os_avisos_de_tamanho(self, avisos):
        bk.conferir_espaco(URL, 0, 0, executar=_psql(banco=10 * GB, wal=3 * GB))
        assert avisos == []

    def test_sem_permissao_no_pg_wal_mede_o_resto(self, avisos, capsys):
        m = bk.conferir_espaco(URL, 3, 500, executar=_psql(rc_wal=1))
        assert 'wal_mb' not in m and 'banco_gb' in m and 'arquivamento_ok' in m
        assert 'permission denied' in capsys.readouterr().out

    @pytest.mark.parametrize('erro', [FileNotFoundError('psql'), OSError('x')])
    def test_erro_ao_medir_nao_levanta(self, erro, avisos, capsys):
        assert bk.conferir_espaco(URL, 3, 500, executar=_psql(erro=erro)) == {}
        assert 'consulta falhou' in capsys.readouterr().out

    def test_saida_inesperada_nao_levanta(self, capsys):
        def run(cmd, capture_output, text):
            return subprocess.CompletedProcess(cmd, 0, 'lixo', '')
        assert bk.conferir_espaco(URL, 3, 500, executar=run) == {}

    def test_aviso_por_mensagem_usa_capture_message(self, monkeypatch):
        monkeypatch.setenv('SENTRY_DSN', 'https://x@sentry.invalid/1')
        import sentry_sdk
        msgs = []
        monkeypatch.setattr(sentry_sdk, 'init', lambda **kw: None)
        monkeypatch.setattr(sentry_sdk, 'capture_message', lambda m, level: msgs.append((m, level)))
        monkeypatch.setattr(sentry_sdk, 'flush', lambda timeout: None)
        bk._avisar_sentry(mensagem='cheio')
        assert msgs == [('cheio', 'warning')]
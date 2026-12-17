"""scripts/teste_sandbox_asaas.py: as travas que impedem o roteiro de rodar
contra a produção (ele cria usuários e, na reconciliação, apaga registros de
pagamento de propósito). O roteiro em si só roda contra o sandbox real do
Asaas -- ver docs/TESTE_SANDBOX_ASAAS.md."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from models import db, User

CAMINHO = Path(__file__).resolve().parents[2] / 'scripts' / 'teste_sandbox_asaas.py'


def _rodar(**env_extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ('TESTE_SANDBOX_CONFIRMO', 'ASAAS_ENV', 'ASAAS_API_KEY')}
    env.update(env_extra)
    return subprocess.run([sys.executable, str(CAMINHO)], env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize('env, motivo', [
    ({'ASAAS_ENV': 'sandbox', 'ASAAS_API_KEY': '$aact_hmlg_x'}, 'TESTE_SANDBOX_CONFIRMO'),
    ({'TESTE_SANDBOX_CONFIRMO': 'sim', 'ASAAS_ENV': 'production', 'ASAAS_API_KEY': '$aact_hmlg_x'}, 'ASAAS_ENV'),
    ({'TESTE_SANDBOX_CONFIRMO': 'sim', 'ASAAS_API_KEY': '$aact_hmlg_x'}, 'ASAAS_ENV'),
    ({'TESTE_SANDBOX_CONFIRMO': 'sim', 'ASAAS_ENV': 'sandbox', 'ASAAS_API_KEY': '$aact_prod_x'}, 'PRODUÇÃO'),
    ({'TESTE_SANDBOX_CONFIRMO': 'sim', 'ASAAS_ENV': 'sandbox'}, 'ASAAS_API_KEY'),
])
def test_recusa_antes_de_carregar_o_app(env, motivo):
    r = _rodar(**env)
    assert r.returncode == 2
    assert 'RECUSADO|' in r.stdout and motivo in r.stdout
    assert 'FitLog iniciado' not in r.stdout + r.stderr  # nem chegou a importar o app


def test_recusa_banco_com_usuario_de_verdade(app, monkeypatch):
    spec = importlib.util.spec_from_file_location('teste_sandbox_asaas', CAMINHO)
    roteiro = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(roteiro)

    def sem_rede(*a, **k):
        raise AssertionError('não pode chamar o Asaas antes de conferir o banco')
    monkeypatch.setattr(roteiro.requests, 'request', sem_rede)

    u = User(username='maria', email='maria@exemplo.com', tipo_usuario='aluno')
    u.set_password('SenhaForte123!')
    db.session.add(u)
    db.session.commit()
    with pytest.raises(SystemExit) as saida:
        roteiro.e00_preparar()
    assert saida.value.code == 2

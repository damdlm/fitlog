"""Mídia pública sem cookie de sessão (para o Cloudflare guardar em cache) e
teto de volume no relatório anônimo de travamentos."""
import pytest

from extensions import limiter
from models import db, User, CrashLog

MIDIA = '/exercicios-media/videos/0001-teste.gif'
FOTO = '/professores-media/professores/1-1.jpg'
REPORTAR = '/admin/crash-logs/api/reportar'


@pytest.fixture(autouse=True)
def _limiter_limpo(app):
    limiter.reset()
    yield
    limiter.reset()


def _logar(client, app, nome='midia'):
    with app.app_context():
        u = User(username=nome, email=f'{nome}@teste.com', tipo_usuario='aluno', ativo=True)
        u.set_password('SenhaForte123!')
        db.session.add(u)
        db.session.commit()
    client.post('/auth/login', data={'username': nome, 'password': 'SenhaForte123!'}, follow_redirects=True)


def _vary_cookie(resp):
    return 'cookie' in (resp.headers.get('Vary') or '').lower()


class TestMidiaSemSessao:
    @pytest.mark.parametrize('caminho', [MIDIA, FOTO])
    def test_midia_logado_sai_sem_vary_cookie_e_sem_set_cookie(self, app, client, caminho):
        _logar(client, app)
        resp = client.get(caminho)
        assert not _vary_cookie(resp)
        assert 'Set-Cookie' not in resp.headers

    def test_controle_pagina_continua_com_sessao(self, app, client):
        # sem este controle, o teste acima passaria mesmo se a sessão nunca
        # fosse lida
        _logar(client, app, 'controle')
        resp = client.get('/privacidade/termos')
        assert _vary_cookie(resp)


class TestTetoCrashLog:
    def _relogio(self, monkeypatch):
        """Relógio falso para o armazenamento em memória do limiter: permite
        "passar" minutos sem esperar de verdade."""
        import limits.storage.memory as mem
        import time as _time
        agora = [_time.time()]

        class _Relogio:
            @staticmethod
            def time():
                return agora[0]

        monkeypatch.setattr(mem, 'time', _Relogio)
        return agora

    def _enviar(self, client, agora, n, ip='10.0.0.1'):
        codigos = []
        for i in range(n):
            if i and i % 20 == 0:
                agora[0] += 61  # sai da janela de 20 por minuto
            codigos.append(client.post(REPORTAR, data={'mensagem': f'erro {i}'},
                                       environ_base={'REMOTE_ADDR': ip}).status_code)
        return codigos

    def test_teto_diario_por_ip(self, app, client, monkeypatch):
        agora = self._relogio(monkeypatch)
        codigos = self._enviar(client, agora, 220)
        assert codigos.count(204) == 200
        assert codigos[-1] == 429
        with app.app_context():
            assert CrashLog.query.count() == 200

    def test_teto_global_diario(self, app, client, monkeypatch):
        agora = self._relogio(monkeypatch)
        total = 0
        for ip in range(11):  # 11 IPs x 200 = 2.200 tentativas
            total += self._enviar(client, agora, 200, ip=f'10.0.1.{ip}').count(204)
        assert total == 2000

    def test_limite_por_minuto_continua(self, client):
        codigos = [client.post(REPORTAR, data={'mensagem': 'x'}).status_code for _ in range(22)]
        assert codigos.count(204) == 20
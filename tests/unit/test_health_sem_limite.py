"""O /health não pode entrar no limite de requisições.

O Railway consulta a rota a cada 30 s, o que passa do limite geral por dia:
respondendo 429, o app era reiniciado e o deploy novo, recusado.
"""
from app import create_app
from config import TestingConfig
from extensions import limiter


class _ComLimite(TestingConfig):
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = 'memory://'


def test_health_responde_sempre_e_as_outras_rotas_seguem_limitadas():
    antes = limiter.enabled
    app = create_app(_ComLimite)
    try:
        limiter.enabled = True
        limiter.reset()
        cliente = app.test_client()
        assert {cliente.get('/health').status_code for _ in range(320)} == {200}
        assert cliente.get('/robots.txt').status_code == 200
        assert 429 in {cliente.get('/robots.txt').status_code for _ in range(320)}
    finally:
        limiter.reset()
        limiter.enabled = antes

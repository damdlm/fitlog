"""Conversor <int:...> das rotas, limitado ao INTEGER do Postgres.

As chaves primárias são INTEGER (até 2.147.483.647). Um id maior na URL
chegava à consulta e o Postgres recusava com "integer out of range": erro
500 e uma linha no painel de travamentos. Id que não cabe na coluna não
existe, então a rota simplesmente não casa (404).
"""
from werkzeug.routing import IntegerConverter

INT_MAX = 2_147_483_647


class IdConverter(IntegerConverter):
    def __init__(self, url_map, fixed_digits=0, min=None, max=None, signed=False):
        super().__init__(url_map, fixed_digits, min, INT_MAX if max is None else max, signed)

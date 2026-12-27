"""Resposta que o navegador guarda e só confere se mudou (ETag).

Para listas grandes que quase nunca mudam (o catálogo de exercícios tem
~2,7 MB de HTML, 160 KB comprimido): na segunda vez o servidor responde
304 em milissegundos, sem montar a lista nem gastar os dados do celular.
"""
import hashlib
from functools import lru_cache

from flask import current_app, make_response, request


def responder_com_etag(assinatura, gerar):
    """`assinatura`: qualquer valor que mude quando o conteúdo muda.
    `gerar`: função que monta o corpo, só chamada quando precisa."""
    etag = hashlib.sha256(repr(assinatura).encode('utf-8')).hexdigest()[:32]
    # O Flask-Compress acrescenta o algoritmo ao ETag ("abc:br").
    conhecido = next((e for e in request.if_none_match.as_set() if e.split(':')[0] == etag), None)
    resp = make_response('', 304) if conhecido else make_response(gerar())
    resp.set_etag(conhecido or etag)
    # private + no-cache: guarda só neste navegador e sempre confere antes de usar.
    resp.headers['Cache-Control'] = 'private, no-cache'
    return resp


@lru_cache(maxsize=None)
def versao_dos_templates(*nomes):
    """Muda quando um deploy muda o HTML (o processo reinicia e relê)."""
    env = current_app.jinja_env
    return hashlib.sha256(''.join(env.loader.get_source(env, n)[0] for n in nomes).encode('utf-8')).hexdigest()[:16]

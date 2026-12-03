"""Imagens de compartilhar -- montadas em services/arte_compartilhar.py.

POST /compartilhar/arte/<tipo>?tema=claro|tech|rock   -> HTML da arte; o
    celular do aluno mostra a prévia e desenha o JPEG
    (static/js/fitlog-share.js + SnapDOM). É o caminho em uso.
POST /compartilhar/imagem/<tipo>?tema=...             -> PNG pronto, pelo
    serviço de imagens (render_service/), se RENDER_URL estiver configurada.
    Alternativa desligada (sem RENDER_URL responde 503); nenhuma tela chama.
corpo: os dados que a tela já monta (os mesmos de FitLogShare.compartilharX).
"""
import logging

from flask import Blueprint, Response, jsonify, request
from flask_login import current_user, login_required

from extensions import limiter
from services import arte_compartilhar as arte
from utils.validators import corpo_json_objeto

logger = logging.getLogger(__name__)

compartilhar_bp = Blueprint('compartilhar', __name__)

# Mapa muscular manda os dois desenhos do corpo (SVG) -- o resto é pequeno.
TAMANHO_MAXIMO_CORPO = 700 * 1024


def _validar(tipo):
    if tipo not in arte.TIPOS:
        return jsonify(erro='Imagem desconhecida.'), 404
    if (request.content_length or 0) > TAMANHO_MAXIMO_CORPO:
        return jsonify(erro='Dados grandes demais para a imagem.'), 413
    return None


@compartilhar_bp.route('/arte/<tipo>', methods=['POST'])
@login_required
@limiter.limit('60 per minute', key_func=lambda: f'arte-compartilhar-html-{current_user.id}')
def arte_html(tipo):
    erro = _validar(tipo)
    if erro:
        return erro
    html = arte.montar_html(tipo, corpo_json_objeto(), arte.tema_valido(request.args.get('tema')), embutir=False)
    resposta = Response(html, mimetype='text/html')
    resposta.headers['Cache-Control'] = 'no-store'
    return resposta


@compartilhar_bp.route('/imagem/<tipo>', methods=['POST'])
@login_required
@limiter.limit('40 per minute', key_func=lambda: f'arte-compartilhar-{current_user.id}')
def imagem(tipo):
    erro = _validar(tipo)
    if erro:
        return erro
    tema = arte.tema_valido(request.args.get('tema'))
    try:
        png = arte.gerar_png(tipo, corpo_json_objeto(), tema)
    except arte.ArteIndisponivel as erro:
        logger.warning('Erro ao gerar imagem de compartilhar (%s/%s): %s', tipo, tema, erro)
        return jsonify(erro='Não consegui gerar a imagem agora. Tenta de novo em instantes.'), 503
    resposta = Response(png, mimetype='image/png')
    resposta.headers['Cache-Control'] = 'no-store'
    return resposta

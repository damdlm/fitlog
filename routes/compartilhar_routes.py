"""Imagens de compartilhar (PNG) -- montadas em services/arte_compartilhar.py
e desenhadas pelo serviço de imagens (render_service/).

POST /compartilhar/imagem/<tipo>?tema=rock|tech|claro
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


@compartilhar_bp.route('/imagem/<tipo>', methods=['POST'])
@login_required
@limiter.limit('40 per minute', key_func=lambda: f'arte-compartilhar-{current_user.id}')
def imagem(tipo):
    if tipo not in arte.TIPOS:
        return jsonify(erro='Imagem desconhecida.'), 404
    if (request.content_length or 0) > TAMANHO_MAXIMO_CORPO:
        return jsonify(erro='Dados grandes demais para a imagem.'), 413
    tema = arte.tema_valido(request.args.get('tema'))
    try:
        png = arte.gerar_png(tipo, corpo_json_objeto(), tema)
    except arte.ArteIndisponivel as erro:
        logger.warning('Erro ao gerar imagem de compartilhar (%s/%s): %s', tipo, tema, erro)
        return jsonify(erro='Não consegui gerar a imagem agora. Tenta de novo em instantes.'), 503
    resposta = Response(png, mimetype='image/png')
    resposta.headers['Cache-Control'] = 'no-store'
    return resposta

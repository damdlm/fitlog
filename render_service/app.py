"""Serviço de imagens do FitLog: recebe um HTML autocontido e devolve o PNG.

Usado pelo web (services/arte_compartilhar.py) para as imagens de
compartilhar. Roda separado no Railway (Chromium usa bastante memória) e só
é chamado pela rede privada do projeto.

POST /render   cabeçalho X-Render-Token; corpo {"html", "largura", "altura"}
GET  /saude    200 quando o Chromium está de pé

Segurança: a página desenhada não tem JavaScript nem rede (toda requisição
http/https é abortada); o HTML já chega com imagens embutidas (data:).
"""
import asyncio
import hmac
import logging
import os

from aiohttp import web
from playwright.async_api import async_playwright

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('render')

TOKEN = os.environ.get('RENDER_TOKEN', '')
CONCORRENCIA = int(os.environ.get('RENDER_CONCORRENCIA', '2'))
TAMANHO_MAXIMO = 8 * 1024 * 1024
LADO_MAXIMO = 2400


class Navegador:
    """Um Chromium aberto para o processo todo; reabre se cair."""

    def __init__(self):
        self.playwright = None
        self.browser = None
        self.trava = asyncio.Lock()

    async def obter(self):
        async with self.trava:
            if self.browser is None or not self.browser.is_connected():
                if self.playwright is None:
                    self.playwright = await async_playwright().start()
                self.browser = await self.playwright.chromium.launch(args=['--disable-dev-shm-usage'])
                log.info('Chromium iniciado')
            return self.browser

    async def fechar(self):
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()


async def _bloquear_rede(rota):
    await rota.abort()


async def render(request):
    if not TOKEN or not hmac.compare_digest(request.headers.get('X-Render-Token', ''), TOKEN):
        return web.json_response({'erro': 'não autorizado'}, status=401)
    if (request.content_length or 0) > TAMANHO_MAXIMO:
        return web.json_response({'erro': 'corpo grande demais'}, status=413)
    try:
        corpo = await request.json()
        html = str(corpo['html'])
        largura = max(1, min(LADO_MAXIMO, int(corpo.get('largura', 1080))))
        altura = max(1, min(LADO_MAXIMO, int(corpo.get('altura', 1920))))
    except (ValueError, KeyError, TypeError):
        return web.json_response({'erro': 'corpo inválido'}, status=400)

    app = request.app
    async with app['limite']:
        contexto = None
        try:
            browser = await app['navegador'].obter()
            contexto = await browser.new_context(viewport={'width': largura, 'height': altura},
                                                 device_scale_factor=1, java_script_enabled=False)
            await contexto.route('**/*', _bloquear_rede)
            pagina = await contexto.new_page()
            await pagina.set_content(html, wait_until='load', timeout=15000)
            png = await pagina.screenshot(type='png', timeout=15000)
        except Exception:  # noqa: BLE001 -- responde 500 e o web mostra "tente de novo"
            log.exception('Erro ao renderizar')
            return web.json_response({'erro': 'falha ao renderizar'}, status=500)
        finally:
            if contexto is not None:
                await contexto.close()
    return web.Response(body=png, content_type='image/png')


async def saude(request):
    try:
        await request.app['navegador'].obter()
    except Exception:  # noqa: BLE001
        return web.json_response({'ok': False}, status=503)
    return web.json_response({'ok': True})


async def _iniciar(app):
    app['navegador'] = Navegador()
    app['limite'] = asyncio.Semaphore(CONCORRENCIA)
    await app['navegador'].obter()


async def _encerrar(app):
    await app['navegador'].fechar()


def criar_app():
    app = web.Application(client_max_size=TAMANHO_MAXIMO)
    app.router.add_post('/render', render)
    app.router.add_get('/saude', saude)
    app.on_startup.append(_iniciar)
    app.on_cleanup.append(_encerrar)
    return app


if __name__ == '__main__':
    if not TOKEN:
        raise SystemExit('Defina RENDER_TOKEN')
    # '::' = IPv4 e IPv6 (a rede privada do Railway é IPv6); HOST=0.0.0.0 em
    # máquina sem IPv6
    web.run_app(criar_app(), host=os.environ.get('HOST', '::'), port=int(os.environ.get('PORT', '8080')))

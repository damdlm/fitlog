"""O robô do chat (static/js/modules/fitbot-robo.js) num navegador de verdade.

Uso:
    python -m tests.ux.fitbot             # todas
    python -m tests.ux.fitbot sem_rede    # só esta

A IA nunca é chamada: a rota /fitbot/chat é respondida pelo teste. Sai com
código 1 se algo falhar. Roda no CI junto de tests/ux/avaliacao_fisica.py.
"""
import sys

from tests.ux import avaliacao_fisica as rodador
from tests.ux.harness import Sessao

CENA = '() => FitBotRobo.estado().cena'
PARADO = '() => { const e = FitBotRobo.estado(); return e.presente && !e.ocupado && e.y === 0; }'
VIDEOS_PARADOS = "[...document.querySelectorAll('#fitbotCena video')].every(v => v.paused)"


class Chat:
    def __init__(self, s, reduzido=False):
        self.s, self.pg, self.pendentes, self.sem_rede = s, s.entrar('ana'), [], False
        if reduzido:
            self.pg.emulate_media(reduced_motion='reduce')
        self.pg.context.route('**/fitbot/chat', lambda r: self.pendentes.append(r))
        self.pg.context.route('**/videos/fitbot/**', lambda r: r.abort() if self.sem_rede else r.continue_())
        self.pg.goto(s.url('/aluno/dashboard'))

    def abrir(self, espera=True):
        self.pg.evaluate("bootstrap.Modal.getOrCreateInstance(document.getElementById('fitbotModal')).show()")
        if espera:
            self.cena('alo', 'tchau', 'saudacao')
            self.no_lugar()

    def fechar(self):
        self.pg.evaluate("bootstrap.Modal.getOrCreateInstance(document.getElementById('fitbotModal')).hide()")

    def cena(self, *nomes, limite=12000):
        """Espera o robô estar fazendo uma destas cenas; devolve qual."""
        self.pg.wait_for_function(f'n => n.includes(({CENA})())', arg=list(nomes), timeout=limite)
        return self.pg.evaluate(CENA)

    def no_lugar(self):
        self.pg.wait_for_function(PARADO, timeout=12000)

    def estado(self):
        return self.pg.evaluate('FitBotRobo.estado()')

    def meio(self):
        b = self.pg.locator('#fitbotRobo').bounding_box()
        return b['x'] + b['width'] * .46, b['y'] + b['height'] * .3

    def perguntar(self, texto):
        self.pg.fill('#fitbotTextarea', texto)
        self.pg.click('#fitbotSendBtn')
        for _ in range(50):
            if self.pendentes:
                return
            self.pg.wait_for_timeout(50)
        raise AssertionError('a pergunta não foi enviada')

    def responder(self, dados=None):
        self.pendentes.pop(0).fulfill(json=dados or {'ok': True, 'resposta': 'Certo!'})

    def conferir(self):
        erros = [e for e in self.s.erros(self.pg) if 'ERR_FAILED' not in e]
        assert not erros, erros


def conversa():
    """Entra, pensa enquanto espera, responde com a cena do assunto e trata erro"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.abrir()
        c.perguntar('Como faço AGACHAMENTO?')
        c.cena('pensando')
        c.no_lugar()
        c.responder()
        c.cena('Agachamento')
        c.no_lugar()
        c.perguntar('to com dor no joelho no agachamento')
        c.cena('pensando')
        c.responder()
        c.cena('mao')
        c.perguntar('e agora?')
        c.responder({'ok': False, 'resposta': 'Falhou.'})
        c.cena('duvida')
        c.perguntar('valeu')
        c.pendentes.pop(0).abort()
        c.pg.wait_for_selector('.fitbot-msg.from-error:last-of-type')
        c.conferir()


def assuntos():
    """Cada assunto cai na cena certa; dor nunca vira dança ou beijo"""
    with Sessao('cel') as s:
        c = Chat(s)
        for texto, cenas in {
            'Obrigado!': ['piscadinha', 'beijo'], 'levantamento terra': ['terra'], 'quanto tempo de descanso?': ['pulso'],
            'devo beber água no treino?': ['agua'], 'Oi': ['alo'], 'bati meu recorde': ['danca', 'fortao'],
            'obrigado, mas tenho uma lesão': ['mao'], 'meu professor falou que sim': ['saudacao', 'mao'],
            '': ['saudacao', 'mao'], 'monta minha ficha': ['prancheta'],
            'Machuquei o ombro no supino': ['mao'], 'joelho dolorido no agachamento': ['mao'], 'tendinite no braço, faço rosca?': ['mao'],
            'fisgada nas costas no terra': ['mao'], 'passei mal no treino, bebi água': ['mao'], 'meu avô morreu, valeu pela força': ['mao'],
            'barra de proteína engorda?': ['saudacao', 'mao'], 'treino na barra': ['arremesso'],
        }.items():
            for _ in range(6):
                r = c.pg.evaluate('t => FitBotRobo.cenaDoAssunto(t)', texto)
                assert r in cenas, (texto, r)


def toque():
    """Tocar faz falar e reagir; insistir faz cruzar os braços; pensando, pede calma"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.abrir()
        for _ in range(4):
            c.pg.click('#fitbotRobo')
            c.pg.wait_for_timeout(150)
        c.pg.wait_for_selector('#fitbotBalao.is-visible')
        c.cena('bracos')
        assert not c.pg.locator('#fitbotRobo .fl-ripple').count(), 'a onda dos botões cobre o robô'
        c.pg.wait_for_timeout(6000)
        c.perguntar('oi')
        c.pg.click('#fitbotRobo')
        assert 'pensando' in s.texto(c.pg, '#fitbotBalao')
        c.pg.wait_for_selector('#fitbotBalao.is-visible', state='hidden')
        c.responder()
        c.conferir()


def sem_rede():
    """Sem internet o chat funciona e o robô entra quando ela volta"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.sem_rede = True
        c.abrir(espera=False)
        c.pg.wait_for_timeout(1500)
        assert not c.estado()['presente']
        c.perguntar('oi')
        c.responder()
        c.pg.wait_for_selector('.fitbot-msg.from-bot >> text=Certo!')
        c.sem_rede = False
        c.pg.wait_for_function('() => FitBotRobo.estado().presente', timeout=15000)
        c.no_lugar()
        c.conferir()


def abrir_e_fechar():
    """Abrir e fechar depressa não trava; fechado, nenhum vídeo toca"""
    with Sessao('cel') as s:
        c = Chat(s)
        for i in range(8):
            c.abrir(espera=False)
            c.pg.wait_for_timeout(120 + i * 110)
            c.fechar()
            c.pg.wait_for_timeout(60 + i * 90)
        c.pg.wait_for_timeout(800)
        c.fechar()
        c.pg.wait_for_selector('#fitbotModal', state='hidden')
        assert c.pg.evaluate(VIDEOS_PARADOS)
        c.abrir()
        c.perguntar('oi')
        c.cena('pensando')
        c.fechar()   # fecha com a pergunta no ar
        c.pg.wait_for_selector('#fitbotModal', state='hidden')
        c.responder()
        c.pg.wait_for_timeout(600)
        assert c.pg.evaluate(VIDEOS_PARADOS)
        c.abrir()
        c.conferir()


def passeio():
    """Sem nada acontecendo, troca de cena e anda pelo palco sem parar fora dele"""
    with Sessao('escuro') as s:
        c = Chat(s)
        c.pg.evaluate("sessionStorage.setItem('fitbot:conversa:' + document.querySelector('meta[name=fitlog-user-id]').content, JSON.stringify("
                      "{historico: [{papel: 'usuario', texto: 'oi'}], mensagens: [{papel: 'user', texto: 'oi'}]}))")   # fora da recepção
        for sorte in (.1, .4, .9):   # atravessa; espia pela beirada; vai a outro ponto
            c.pg.goto(s.url('/aluno/dashboard'))
            c.pg.evaluate("s => { const d = Date.now; let mais = 0; Date.now = () => d() + mais; window._ir = () => { mais += 60000; Math.random = () => s; }; }", sorte)
            c.abrir()
            c.pg.evaluate("() => { const r = Math.random; _ir(); setTimeout(() => { Math.random = r; }, 9000); }")
            if sorte == .9:   # .9 também decide não passear: só confere a troca de cena
                antes = c.pg.evaluate(CENA)
                c.pg.wait_for_function(f'a => ({CENA})() !== a', arg=antes, timeout=12000)
                continue
            c.cena('andar')
            c.pg.wait_for_function('() => { const e = FitBotRobo.estado(); return e.x >= e.total || e.x <= -e.largura; }', timeout=8000)
            c.no_lugar()
            e = c.estado()
            assert e['minX'] - 1 <= e['x'] <= e['maxX'] + 1, e
        c.conferir()


def arrastar():
    """Pegar, balançar e soltar: cai no palco de pé, no lugar em que foi solto"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.abrir()
        for dx, dy in ((-150, 200), (60, -40), (-400, 30)):   # sobre as mensagens; no ar; além da beirada
            x, y = c.meio()
            c.pg.mouse.move(x, y)
            c.pg.mouse.down()
            for i in range(12):
                c.pg.mouse.move(x + dx * i / 11, y + dy * i / 11)
                c.pg.wait_for_timeout(16)
            assert c.estado()['ocupado']
            c.pg.mouse.up()
            c.no_lugar()
            e = c.estado()
            assert e['minX'] - 1 <= e['x'] <= e['maxX'] + 1, e
        x, y = c.meio()   # fechar com ele na mão
        c.pg.mouse.move(x, y)
        c.pg.mouse.down()
        c.pg.mouse.move(x + 40, y + 60)
        c.fechar()
        c.pg.wait_for_selector('#fitbotModal', state='hidden')
        c.pg.mouse.up()
        c.abrir()
        c.conferir()


def recepcao():
    """Sem conversa: robô no centro, nome e sugestões; a primeira pergunta leva ao chat e ao canto"""
    vazio = "document.getElementById('fitbotWidget').classList.contains('is-recepcao')"
    for cenario in ('cel', 'desk'):
        with Sessao(cenario) as s:
            c = Chat(s)
            c.abrir()
            c.pg.wait_for_timeout(600)
            e = c.estado()
            assert abs(e['x'] + e['largura'] * .46 - e['total'] / 2) < 3, ('devia estar no centro', e)
            grande = e['largura']
            assert 'Ana' in s.texto(c.pg, '.fitbot-recepcao-titulo'), s.texto(c.pg, '.fitbot-recepcao-titulo')
            assert not c.pg.locator('.fitbot-msg').count()
            assert c.pg.locator('.fitbot-sugestao').count() == 3
            assert c.pg.evaluate("(() => { const m = document.getElementById('fitbotMessages'); return m.scrollWidth <= m.clientWidth; })()")
            c.fechar()   # reabrir sem conversar: continua na recepção
            c.pg.wait_for_selector('#fitbotModal', state='hidden')
            c.abrir()
            assert c.pg.evaluate(vazio)
            c.pg.fill('#fitbotTextarea', 'rascunho')   # tocar na sugestão não apaga o que estava escrito
            texto = c.pg.locator('.fitbot-sugestao').first.inner_text().strip()
            c.pg.locator('.fitbot-sugestao').first.click()
            c.cena('pensando')
            assert c.pg.input_value('#fitbotTextarea') == 'rascunho'
            assert c.pendentes[0].request.post_data_json['mensagem'] == texto
            assert not c.pg.evaluate(vazio) and not c.pg.locator('.fitbot-sugestao').first.is_visible()
            c.responder()
            c.pg.wait_for_selector('.fitbot-msg.from-bot >> text=Certo!')
            c.pg.wait_for_function('() => { const e = FitBotRobo.estado(); return !e.ocupado && Math.abs(e.x - e.maxX) < 2; }', timeout=20000)
            assert c.estado()['largura'] < grande
            c.pg.goto(s.url('/aluno/dashboard'))   # conversa em andamento: sem recepção
            c.abrir()
            assert not c.pg.evaluate(vazio)
            assert c.pg.locator('.fitbot-msg').count() >= 2
            c.conferir()


def desenho():
    """O robô aparece recortado, com e sem aceleração gráfica"""
    conta = """() => { const t = document.getElementById('fitbotTela'), c = document.createElement('canvas');
        c.width = 100; c.height = 150; const x = c.getContext('2d');
        return new Promise(r => requestAnimationFrame(() => setTimeout(() => { x.drawImage(t, 0, 0, 100, 150);
            const d = x.getImageData(0, 0, 100, 150).data; let cheio = 0; for (let i = 3; i < d.length; i += 4) cheio += d[i] > 128;
            r([cheio / 15000, d[3]]); }))); }"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.pg.context.add_init_script("""const g = HTMLCanvasElement.prototype.getContext;
            HTMLCanvasElement.prototype.getContext = function (t, o) { return /webgl/.test(t) ? (window._semGL ? null :
                g.call(this, t, Object.assign({}, o, { preserveDrawingBuffer: true }))) : g.call(this, t, o); };""")
        for sem_gl in (False, True):
            c.pg.goto(s.url('/aluno/dashboard'))
            c.pg.evaluate('v => { window._semGL = v; }', sem_gl)
            c.abrir()
            cheio, canto = c.pg.evaluate(conta)
            assert .15 < cheio < .6 and canto == 0, (sem_gl, cheio, canto)
        c.conferir()


def segundo_plano():
    """Volta a se mexer depois de o app ir para segundo plano ou perder a placa de vídeo"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.abrir()
        c.pg.evaluate("document.querySelectorAll('#fitbotCena video').forEach(v => v.pause())")
        c.pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        c.pg.wait_for_function(f"() => !({VIDEOS_PARADOS})", timeout=3000)
        c.pg.evaluate("""() => { const e = document.getElementById('fitbotTela').getContext('webgl').getExtension('WEBGL_lose_context');
            e.loseContext(); setTimeout(() => e.restoreContext(), 500); }""")
        c.pg.wait_for_timeout(1200)
        assert not c.pg.evaluate("document.getElementById('fitbotTela').getContext('webgl').isContextLost()")
        antes = c.pg.evaluate(CENA)
        c.pg.wait_for_function(f'a => ({CENA})() !== a', arg=antes, timeout=12000)
        c.conferir()


def video_bloqueado():
    """Aparelho que recusa tocar vídeo (pouca energia): ele aparece parado e o chat segue"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.pg.context.add_init_script("HTMLMediaElement.prototype.play = function () { return Promise.reject(new DOMException('não', 'NotAllowedError')); };")
        c.pg.goto(s.url('/aluno/dashboard'))
        c.abrir()
        c.perguntar('agachamento')
        c.cena('pensando')
        c.responder()
        c.cena('Agachamento')
        c.no_lugar()
        c.conferir()


def menos_movimento():
    """Quem pede menos movimento no aparelho não vê pulos nem mergulhos"""
    with Sessao('cel') as s:
        c = Chat(s, reduzido=True)
        c.abrir()
        e = c.estado()
        assert abs(e['x'] + e['largura'] * .46 - e['total'] / 2) < 3, ('devia já aparecer no lugar', e)
        c.perguntar('oi')
        e = c.estado()
        assert abs(e['x'] - e['maxX']) < 2, ('devia já estar no canto', e)
        assert c.pg.evaluate("document.getElementById('fitbotPalco').getAnimations().length") == 0
        c.cena('pensando')
        c.responder()
        c.conferir()


TECLADO_FALSO = """
    const vv = new EventTarget();
    Object.assign(vv, { scale: 1, offsetTop: 0, height: innerHeight });
    Object.defineProperty(window, 'visualViewport', { value: vv, configurable: true });
    window.teclado = (altura, empurrao) => {   // como no iPhone: cobre e empurra, sem encolher a página
        vv.height = innerHeight - altura; vv.offsetTop = empurrao;
        vv.dispatchEvent(new Event('resize')); vv.dispatchEvent(new Event('scroll'));
    };
"""


def teclado():
    """Com o teclado aberto, o robô, a conversa e o campo ficam na parte visível da tela"""
    def visivel(c, topo, base):
        c.pg.wait_for_timeout(700)
        r, i = (c.pg.locator(q).bounding_box() for q in ('#fitbotRobo', '.fitbot-input-area'))
        assert r['y'] >= topo and r['height'] > 90, ('o robô saiu da tela', r, topo)
        assert abs(i['y'] + i['height'] - base) < 2, ('o campo devia ficar logo acima do teclado', i, base)
        assert i['y'] - (r['y'] + r['height']) > 40, ('sem espaço para a conversa', r, i)

    with Sessao('cel') as s:
        c = Chat(s)
        c.pg.add_init_script(TECLADO_FALSO)
        c.pg.goto(s.url('/aluno/dashboard'))
        c.abrir()
        tela = c.pg.evaluate('innerHeight')
        antes = c.pg.locator('#fitbotRobo').bounding_box()['height']
        for conversando in (False, True):
            if conversando:
                c.perguntar('oi')
                c.responder()
                c.pg.wait_for_selector('.fitbot-msg.from-bot >> text=Certo!')
                c.pg.locator('#fitbotTextarea').blur()
                c.pg.wait_for_timeout(300)
            c.pg.locator('#fitbotTextarea').focus()
            c.pg.evaluate('teclado(300, 180)')
            visivel(c, 180, 180 + tela - 300)
            c.pg.evaluate('teclado(300, 0)')
            visivel(c, 0, tela - 300)
            c.pg.locator('#fitbotTextarea').blur()
            c.pg.evaluate('teclado(0, 0)')
            c.pg.wait_for_timeout(700)
            assert not c.pg.evaluate("document.getElementById('fitbotModal').style.height"), 'devia voltar à tela inteira'
            if not conversando:
                assert abs(c.pg.locator('#fitbotRobo').bounding_box()['height'] - antes) < 2
        # Já sabe a altura do teclado: abre espaço antes de ele subir...
        c.pg.locator('#fitbotTextarea').focus()
        assert c.pg.evaluate("document.getElementById('fitbotModal').style.height") == f'{tela - 300}px'
        # ...e desfaz se ele não vier (teclado físico).
        c.pg.wait_for_timeout(1000)
        assert not c.pg.evaluate("document.getElementById('fitbotModal').style.height")
        # Fechar com o teclado aberto não deixa resto.
        c.pg.evaluate('teclado(300, 100)')
        c.fechar()
        c.pg.wait_for_selector('#fitbotModal', state='hidden')
        c.pg.wait_for_function("() => !document.getElementById('fitbotModal').style.height")
        c.conferir()


def sugestoes():
    """Só sugere o que o FitBot responde: nada de comida, e pergunta pessoal só para quem tem o dado"""
    ficha, treino, alunos = 'Qual é o meu treino de hoje?', 'Como foi meu último treino?', 'Quais alunos precisam de atenção?'
    with Sessao('cel') as s:
        for usuario, pode, nao_pode in (('ana', {ficha, treino}, {alunos}), ('dani', {ficha}, {treino, alunos}),
                                        ('novo', set(), {ficha, treino, alunos}), ('prof', {alunos}, {ficha, treino})):
            for sem_dados in (False, True):
                pg = s.entrar(usuario)
                if sem_dados:   # sem internet: só as gerais
                    pg.context.route('**/fitbot/dados', lambda r: r.abort())
                vistas = set()
                pg.goto(s.url('/'))
                for _ in range(1 if sem_dados else 12):
                    pg.evaluate("bootstrap.Modal.getOrCreateInstance(document.getElementById('fitbotModal')).show()")
                    pg.wait_for_function("() => document.querySelectorAll('.fitbot-sugestao').length === 3")
                    vistas |= {t.strip() for t in pg.locator('.fitbot-sugestao').all_inner_texts()}
                    pg.wait_for_timeout(700)
                    pg.evaluate("bootstrap.Modal.getOrCreateInstance(document.getElementById('fitbotModal')).hide()")
                    pg.wait_for_selector('#fitbotModal', state='hidden')
                assert not vistas & (nao_pode | (pode if sem_dados else set())), (usuario, vistas)
                assert sem_dados or pode <= vistas, (usuario, vistas)
                assert not [v for v in vistas if any(p in v.lower() for p in ('comer', 'dieta', 'suplement', 'aliment'))], vistas


def falhas_do_servidor():
    """Limite, sessão expirada, servidor fora ou mudo: diz o motivo, devolve a pergunta e deixa tentar de novo"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.pg.add_init_script("const st = window.setTimeout; window.setTimeout = (f, t, ...a) => st(f, t === 60000 ? 1500 : t, ...a);")
        c.pg.goto(s.url('/aluno/dashboard'))
        c.abrir()
        html = {'content_type': 'text/html', 'body': '<h1>x</h1>'}
        for resposta, motivo, volta in (
                ({'status': 429, 'json': {'ok': False, 'resposta': 'Muitos pedidos.'}}, 'Muitos pedidos', True),
                ({'status': 429, 'json': {'ok': False, 'limite_atingido': 'diario', 'resposta': 'Acabou por hoje.'}}, 'Acabou por hoje', False),
                ({'status': 401, **html}, 'sessão expirou', True),
                ({'status': 502, **html}, 'fora do ar', True),
                (None, 'demorou demais', True)):
            c.perguntar('como treinar costas?')
            pedido = c.pendentes.pop(0)
            assert pedido.request.post_data_json['historico'] == [], 'pergunta sem resposta foi repetida no histórico'
            if resposta:
                pedido.fulfill(**resposta)
            c.pg.wait_for_function("t => { const m = [...document.querySelectorAll('.fitbot-msg')].pop(); return m && m.innerText.includes(t); }", arg=motivo, timeout=8000)
            assert not c.pg.evaluate("document.getElementById('fitbotWidget').classList.contains('is-thinking')")
            assert c.pg.input_value('#fitbotTextarea') == ('como treinar costas?' if volta else ''), motivo
        c.perguntar('oi')
        c.responder()
        c.pg.wait_for_selector('.fitbot-msg.from-bot >> text=Certo!')


def foto():
    """Tocar na câmera abre a escolha de foto, que vai na pergunta; iPhone mostra o menu, Android vai direto à câmera"""
    import struct
    import zlib

    def parte(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    png = b'\x89PNG\r\n\x1a\n' + parte(b'IHDR', struct.pack('>IIBBBBB', 8, 8, 8, 2, 0, 0, 0)) + \
        parte(b'IDAT', zlib.compress((b'\0' + b'\xf0\x80\x30' * 8) * 8)) + parte(b'IEND', b'')
    with Sessao('cel') as s:
        for iphone in (False, True):
            c = Chat(s)
            if iphone:
                c.pg.add_init_script("Object.defineProperty(navigator, 'userAgent', { get: () => 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)' });")
                c.pg.goto(s.url('/aluno/dashboard'))
            c.abrir()
            assert c.pg.locator('#fitbotImageInput').get_attribute('capture') == (None if iphone else 'environment')
            for digitando in (False, True):
                if digitando:
                    c.pg.locator('#fitbotTextarea').focus()
                b = c.pg.locator('#fitbotImageBtn').bounding_box()
                with c.pg.expect_file_chooser(timeout=5000) as escolha:
                    c.pg.touchscreen.tap(b['x'] + b['width'] / 2, b['y'] + b['height'] / 2)
                # Com a câmera por cima, o robô não segura vídeo nem placa de vídeo.
                c.pg.wait_for_timeout(1500)
                assert c.pg.evaluate("[...document.querySelectorAll('#fitbotCena video')].every(v => v.paused && !v.getAttribute('src'))")
                assert c.pg.evaluate("document.getElementById('fitbotTela').getContext('webgl').isContextLost()")
                assert not c.pg.evaluate("FitBotRobo.estado().presente")
                if digitando:   # desistiu da foto
                    c.pg.evaluate("document.getElementById('fitbotImageInput').dispatchEvent(new Event('cancel'))")
                    c.pg.wait_for_function("() => FitBotRobo.estado().presente", timeout=15000)
                escolha.value.set_files({'name': 'supino.png', 'mimeType': 'image/png', 'buffer': png})
                c.pg.wait_for_selector('#fitbotImagePreview.is-visible')
                c.pg.wait_for_function("() => FitBotRobo.estado().presente", timeout=15000)
                assert not c.pg.evaluate("document.getElementById('fitbotTela').getContext('webgl').isContextLost()")
                c.perguntar('o que é isso?')
                assert c.pendentes[0].request.post_data_json['imagem_base64'].startswith('/9j/')
                c.responder()
                c.pg.wait_for_function("() => !document.getElementById('fitbotWidget').classList.contains('is-thinking')")
            c.conferir()


def limite_de_letras():
    """Texto colado acima do limite: corta em 1.000 e avisa"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.abrir()
        c.pg.locator('#fitbotTextarea').focus()
        assert not c.pg.locator('#fitbotLimite').is_visible()
        c.pg.keyboard.insert_text('x' * 1500)
        assert len(c.pg.input_value('#fitbotTextarea')) == 1000 and c.pg.locator('#fitbotLimite').is_visible()
        c.pg.keyboard.press('Backspace')
        assert not c.pg.locator('#fitbotLimite').is_visible()
        c.conferir()


def consentimento():
    """Autorização da IA: uma pergunta por vez, e erro ao salvar deixa tentar de novo"""
    pede = {'ok': False, 'consentimento_necessario': True, 'resposta': 'Concorda?'}
    with Sessao('cel') as s:
        c = Chat(s)
        situacao = {'status': 500}
        c.pg.context.route('**/privacidade/fitbot-consentimento', lambda r: r.fulfill(json={'ok': True}, **situacao))
        c.abrir()
        concordo = c.pg.get_by_text('Concordo, continuar')
        for texto in ('primeira', 'segunda'):
            c.perguntar(texto)
            c.responder(pede)
            concordo.wait_for()
        assert concordo.count() == 1
        concordo.click()
        c.pg.wait_for_selector('.fitbot-msg.from-error >> text=Não consegui salvar')
        assert concordo.count() == 1 and not c.pendentes
        situacao['status'] = 200
        concordo.click()
        c.pg.wait_for_function("() => document.getElementById('fitbotWidget').classList.contains('is-thinking')")
        c.pg.wait_for_timeout(300)
        assert [p.request.post_data_json['mensagem'] for p in c.pendentes] == ['segunda']
        c.responder()
        c.pg.wait_for_selector('.fitbot-msg.from-bot >> text=Certo!')
        assert not concordo.count()


SITUACOES = [foto, sugestoes, falhas_do_servidor, limite_de_letras, consentimento, conversa, assuntos, toque, arrastar, recepcao, teclado, passeio, sem_rede, abrir_e_fechar, desenho, segundo_plano, video_bloqueado, menos_movimento]


if __name__ == '__main__':
    rodador.SITUACOES = SITUACOES
    rodador.main()

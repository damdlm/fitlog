"""O robô do chat (static/js/modules/fitbot-robo.js) num navegador de verdade.

Uso:
    python -m tests.ux.fitbot             # todas
    python -m tests.ux.fitbot sem_rede    # só esta
    python -m tests.ux.fitbot --parte 0/2 # metade delas (CI)

O robô tem dois jeitos de desenhar (ver fitbot-robo.js): num worker ("fora") e
na página ("página", reserva para aparelho antigo). As situações que dependem
do desenho rodam nos dois: `sem_rede` e `sem_rede_na_pagina`.

A IA nunca é chamada: a rota /fitbot/chat é respondida pelo teste. Sai com
código 1 se algo falhar. Roda no CI junto de tests/ux/avaliacao_fisica.py.
"""
import sys

from tests.ux import avaliacao_fisica as rodador
from tests.ux.harness import Sessao

CENA = '() => FitBotRobo.estado().cena'
PARADO = '() => { const e = FitBotRobo.estado(); return e.presente && !e.ocupado && e.y === 0; }'
VIDEOS_PARADOS = "(FitBotRobo.estado().parado && [...document.querySelectorAll('#fitbotCena video')].every(v => v.paused))"
SEM_FORA = 'delete window.VideoDecoder;'
DESENHO = 'fora'


class Chat:
    def __init__(self, s, reduzido=False):
        self.s, self.pg, self.pendentes, self.sem_rede = s, s.entrar('ana'), [], False
        if DESENHO == 'página':
            self.pg.context.add_init_script(SEM_FORA)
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
            assert self.estado()['desenho'] == DESENHO, self.estado()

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


def recorte(c):
    """Quanto do robô está desenhado e se o canto ficou transparente (funciona com o desenho no worker)."""
    return c.pg.evaluate("""() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => {
        const c = document.createElement('canvas'); c.width = 100; c.height = 150; const x = c.getContext('2d');
        x.drawImage(document.getElementById('fitbotTela'), 0, 0, 100, 150);
        const d = x.getImageData(0, 0, 100, 150).data; let cheio = 0; for (let i = 3; i < d.length; i += 4) cheio += d[i] > 128;
        r([cheio / 15000, d[3]]); })))""")


def desenho():
    """O robô aparece recortado: no worker e, na página, com e sem aceleração gráfica"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.pg.context.add_init_script("""const g = HTMLCanvasElement.prototype.getContext;
            HTMLCanvasElement.prototype.getContext = function (t, o) { return /webgl/.test(t) ? (window._semGL ? null :
                g.call(this, t, Object.assign({}, o, { preserveDrawingBuffer: true }))) : g.call(this, t, o); };""")
        for sem_gl in (False,) if DESENHO == 'fora' else (False, True):
            c.pg.goto(s.url('/aluno/dashboard'))
            c.pg.evaluate('v => { window._semGL = v; }', sem_gl)
            c.abrir()
            c.pg.wait_for_timeout(300)
            cheio, canto = recorte(c)
            assert .12 < cheio < .6 and canto == 0, (sem_gl, cheio, canto)
        c.conferir()


def segundo_plano():
    """Volta a se mexer depois de o app ir para segundo plano ou perder a placa de vídeo"""
    oculta = "v => { Object.defineProperty(document, 'hidden', { get: () => v, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); }"
    with Sessao('cel') as s:
        c = Chat(s)
        c.abrir()
        for _ in range(3):
            if DESENHO == 'página':   # o iPhone pausa os <video> por conta própria
                c.pg.evaluate("document.querySelectorAll('#fitbotCena video').forEach(v => v.pause())")
            c.pg.evaluate(oculta, True)
            c.pg.wait_for_timeout(400)
            assert c.pg.evaluate(VIDEOS_PARADOS)
            c.pg.evaluate(oculta, False)
            c.pg.wait_for_function(f"() => !({VIDEOS_PARADOS})", timeout=3000)
        if DESENHO == 'página':
            c.pg.evaluate("""() => { const e = document.getElementById('fitbotTela').getContext('webgl').getExtension('WEBGL_lose_context');
                e.loseContext(); setTimeout(() => e.restoreContext(), 500); }""")
            c.pg.wait_for_timeout(1200)
            assert not c.pg.evaluate("document.getElementById('fitbotTela').getContext('webgl').isContextLost()")
        antes = c.pg.evaluate(CENA)
        c.pg.wait_for_function(f'a => ({CENA})() !== a', arg=antes, timeout=20000)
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


def muitas_mensagens():
    """Limite por minuto: um aviso só, com contagem; o envio volta sozinho e a pergunta fica no campo"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.abrir()
        botao = c.pg.locator('#fitbotSendBtn')
        bolhas = "() => [...document.querySelectorAll('.fitbot-msg:not(.fitbot-typing)')].map(m => m.innerText)"
        # Recusa logo na primeira pergunta: a recepção continua lá.
        for com_conversa in (False, True):
            if com_conversa:
                c.perguntar('oi')
                c.responder()
                c.pg.wait_for_selector('.fitbot-msg.from-bot >> text=Certo!')
            antes = c.pg.evaluate(bolhas)
            for _ in range(2):
                c.perguntar('Bora')
                c.pendentes.pop(0).fulfill(status=429, json={'ok': False, 'resposta': 'Muitos pedidos.', 'espere_s': 3})
                c.pg.wait_for_selector('#fitbotEspera >> text=/Espere [123] segundo/')
                assert botao.is_disabled() and c.pg.input_value('#fitbotTextarea') == 'Bora'
                assert c.pg.evaluate(bolhas) == antes, 'a recusa virou balão'
                # Enter e sugestão também esperam.
                c.pg.evaluate("document.getElementById('fitbotForm').requestSubmit()")
                if not com_conversa:
                    c.pg.locator('.fitbot-sugestao').first.click()
                c.pg.wait_for_timeout(300)
                assert not c.pendentes and c.pg.evaluate(bolhas) == antes
                c.pg.wait_for_selector('#fitbotEspera', state='hidden', timeout=5000)
                assert botao.is_enabled()
            assert c.pg.locator('#fitbotRecepcao').is_visible() != com_conversa
        # Já escrevia outra coisa: não perde nem uma nem outra.
        c.perguntar('primeira')
        c.pg.fill('#fitbotTextarea', 'segunda')
        c.pendentes.pop(0).fulfill(status=429, json={'ok': False, 'resposta': 'x', 'espere_s': 1})
        c.pg.wait_for_selector('#fitbotEspera', state='visible')
        assert c.pg.input_value('#fitbotTextarea') == 'segunda' and c.pg.evaluate(bolhas)[-1] == 'primeira'
        c.pg.wait_for_selector('#fitbotEspera', state='hidden', timeout=5000)
        c.pg.click('#fitbotSendBtn')
        c.pg.wait_for_timeout(300)
        assert [h['texto'] for h in c.pendentes[0].request.post_data_json['historico']] == ['oi', 'Certo!']
        c.responder()
        assert not [e for e in s.erros(c.pg) if 'status of 429' not in e], s.erros(c.pg)


def resposta_longa():
    """Resposta maior que a tela aparece do começo, abaixo do robô; a curta segue no fim da conversa"""
    longa = '\n'.join(f'- Passo {i}: desça a barra devagar até o peito e suba sem travar os cotovelos.' for i in range(1, 25))
    medir = """() => { const m = document.getElementById('fitbotMessages'), a = m.getBoundingClientRect(),
        b = [...m.querySelectorAll('.fitbot-msg.from-bot')].pop().getBoundingClientRect();
        return [Math.round(b.top - a.top - parseFloat(getComputedStyle(m).paddingTop)), Math.round(m.scrollHeight - m.scrollTop - m.clientHeight)]; }"""
    for tela in ('cel', 'desk'):
        with Sessao(tela) as s:
            c = Chat(s)
            c.abrir()
            for extra in ({}, {'restantes_hoje': 2}):   # com o aviso de cota depois dela
                c.perguntar('supino')
                c.pg.wait_for_timeout(600)
                c.responder({'ok': True, 'resposta': longa, **extra})
                c.pg.wait_for_timeout(1200)
                topo, resto = c.pg.evaluate(medir)
                assert abs(topo) <= 4 and resto > 100, (tela, extra, topo, resto)
            c.perguntar('oi')
            c.responder()
            c.pg.wait_for_timeout(1200)
            assert c.pg.evaluate(medir)[1] <= 4
            # Reabrir, na mesma página ou em outra, volta à última mensagem.
            for nova_pagina in (False, True):
                if nova_pagina:
                    c.pg.goto(s.url('/aluno/dashboard'))
                else:
                    c.fechar()
                    c.pg.wait_for_selector('#fitbotModal', state='hidden')
                c.abrir(espera=False)
                c.pg.wait_for_timeout(700)
                assert c.pg.evaluate(medir)[1] <= 4, (tela, nova_pagina, c.pg.evaluate(medir))
            c.conferir()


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
                assert c.estado()['desenho'] is None if DESENHO == 'fora' else \
                    c.pg.evaluate("document.getElementById('fitbotTela').getContext('webgl').isContextLost()")
                assert not c.pg.evaluate("FitBotRobo.estado().presente")
                if digitando:   # desistiu da foto
                    c.pg.evaluate("document.getElementById('fitbotImageInput').dispatchEvent(new Event('cancel'))")
                    c.pg.wait_for_function("() => FitBotRobo.estado().presente", timeout=15000)
                escolha.value.set_files({'name': 'supino.png', 'mimeType': 'image/png', 'buffer': png})
                c.pg.wait_for_selector('#fitbotImagePreview.is-visible')
                c.pg.wait_for_function("() => FitBotRobo.estado().presente", timeout=15000)
                assert c.estado()['desenho'] == 'fora' if DESENHO == 'fora' else \
                    not c.pg.evaluate("document.getElementById('fitbotTela').getContext('webgl').isContextLost()")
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


# ---- Falhas do desenho fora da página ----
# O código do worker é servido com um trecho antes, que finge o defeito.
TRAVA_10S = "const fim = Date.now() + 10000; while (Date.now() < fim) {}"
NO_WORKER = "if (typeof document === 'undefined') { %s }\n"


def com_defeito(c, defeito, **resposta):
    c.pg.context.unroute('**/fitbot-tela.js*')
    codigo = open('static/js/modules/fitbot-tela.js', encoding='utf-8').read()
    pedidos = []

    def servir(r):
        pedidos.append(1)   # o 1º é da página; os outros, do worker
        r.fulfill(**(resposta if resposta and len(pedidos) > 1 else {'content_type': 'text/javascript', 'body': NO_WORKER % defeito + codigo}))
    c.pg.context.route('**/fitbot-tela.js*', servir)
    c.pg.goto(c.s.url('/aluno/dashboard'))


def conversar(c):
    """O chat responde, em qualquer estado do robô."""
    c.perguntar('oi')
    antes = c.pg.locator('.fitbot-msg.from-bot').count()
    c.responder()
    c.pg.wait_for_function("n => document.querySelectorAll('.fitbot-msg.from-bot').length > n", arg=antes, timeout=3000)


def aparelho_sem_suporte():
    """Aparelho que não aceita o desenho fora da página cai no jeito da página, sem erro"""
    casos = {
        'sem VideoDecoder no worker': 'delete self.VideoDecoder;',
        'formato recusado': 'VideoDecoder.isConfigSupported = async () => ({ supported: false });',
        'conferência dá erro': "VideoDecoder.isConfigSupported = async () => { throw new Error('x'); };",
        'conferência nunca responde': 'VideoDecoder.isConfigSupported = () => new Promise(() => {});',
        'sem WebGL no worker': 'OffscreenCanvas.prototype.getContext = () => null;',
        'WebGL some na hora de desenhar': 'const g = OffscreenCanvas.prototype.getContext; let n = 0; OffscreenCanvas.prototype.getContext = function (...a) { return n++ ? null : g.apply(this, a); };',
        'worker quebra ao abrir': "throw new Error('defeito de teste');",
        'decodificador recusa sempre': "VideoDecoder.prototype.configure = () => { throw new DOMException('não', 'NotSupportedError'); };",
        'decodificador nunca devolve imagem': 'VideoDecoder.prototype.decode = () => {};',
    }
    with Sessao('cel') as s:
        c = Chat(s)
        for caso, defeito in casos.items():
            com_defeito(c, defeito)
            c.abrir(espera=False)
            conversar(c)
            c.pg.wait_for_function("() => FitBotRobo.estado().presente && FitBotRobo.estado().desenho === 'página'", timeout=20000)
            c.no_lugar()
            c.fechar()
            c.pg.wait_for_selector('#fitbotModal', state='hidden')
            assert not [e for e in s.erros(c.pg) if 'defeito de teste' not in e], (caso, s.erros(c.pg))
            c.pg.evaluate('sessionStorage.clear()')
        # Nem a página recebeu o arquivo do desenho.
        c.pg.context.unroute('**/fitbot-tela.js*')
        c.pg.context.route('**/fitbot-tela.js*', lambda r: r.abort())
        c.pg.goto(s.url('/aluno/dashboard'))
        c.abrir(espera=False)
        c.pg.wait_for_function("() => FitBotRobo.estado().presente && FitBotRobo.estado().desenho === 'página'", timeout=20000)
        conversar(c)
        # O arquivo do worker não chega (internet caiu entre a página e o chat).
        com_defeito(c, '', status=503, body='')
        c.abrir(espera=False)
        c.pg.wait_for_function("() => FitBotRobo.estado().presente && FitBotRobo.estado().desenho === 'página'", timeout=20000)


def decodificador_cai():
    """O iPhone toma o decodificador no meio: o robô se refaz; se insistir, passa a desenhar na página"""
    cai = """const D = VideoDecoder.prototype.decode; let n = 0;
        VideoDecoder.prototype.decode = function (x) { if (%s) { this.close(); throw new DOMException('tomado', 'QuotaExceededError'); } return D.call(this, x); };"""
    with Sessao('cel') as s:
        c = Chat(s)
        com_defeito(c, cai % '++n === 150')
        c.abrir()
        for _ in range(3):
            antes = c.pg.evaluate(CENA)
            c.pg.wait_for_function(f'a => ({CENA})() !== a', arg=antes, timeout=25000)
        assert c.estado()['desenho'] == 'fora'
        com_defeito(c, cai % '++n % 120 === 0')
        c.abrir()
        c.pg.wait_for_function("() => FitBotRobo.estado().desenho === 'página' && FitBotRobo.estado().presente", timeout=90000)
        conversar(c)
        c.conferir()


def desenho_preso():
    """O desenho prende por 10 s: o chat responde na hora, o robô sai de cena e o caso é relatado"""
    prende = """const G = WebGLRenderingContext.prototype.texImage2D; let n = 0;
        WebGLRenderingContext.prototype.texImage2D = function (...a) { if (++n === %d) { %s } return G.apply(this, a); };"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.pg.add_init_script("window.__relatos = []; navigator.sendBeacon = (u, fd) => { __relatos.push([fd.get('tipo'), fd.get('detalhes')]); return true; };")
        for quando in (1, 40, 130):   # ao entrar; na primeira cena; depois
            com_defeito(c, prende % (quando, TRAVA_10S))
            c.pg.evaluate("""() => { window._pior = 0; let u = performance.now();
                (function f() { requestAnimationFrame(f); const a = performance.now(); _pior = Math.max(_pior, a - u); u = a; })(); }""")
            c.abrir(espera=False)
            c.pg.wait_for_function("() => __relatos.some(r => r[0] === 'robo_parado')", timeout=30000)
            conversar(c)
            assert not c.estado()['presente'] and c.estado()['desenho'] is None
            c.fechar()
            c.pg.wait_for_selector('#fitbotModal', state='hidden')
            c.abrir(espera=False)
            conversar(c)
            c.pg.wait_for_timeout(1000)
            assert not c.estado()['presente'], 'devia ficar sem robô até recarregar'
            pior, relatos = c.pg.evaluate('[_pior, __relatos]')
            assert pior < 1500, ('a página parou junto', pior)
            assert [r[0] for r in relatos] == ['robo_parado'] and 'chat: mensagem' in relatos[0][1] or quando == 1, relatos
        c.conferir()


def video_ruim():
    """Arquivo pela metade, página no lugar do vídeo ou resposta 500: tenta de novo e entra quando melhora"""
    with Sessao('cel') as s:
        c = Chat(s)
        inteiro = open('static/videos/fitbot/alo.mp4', 'rb').read()
        for ruim in ({'body': inteiro[:200000]}, {'body': b'<html>login</html>' * 50}, {'body': b''}, {'status': 500, 'body': b'x'}):
            estragado = [True]
            c.pg.context.route('**/videos/fitbot/**', lambda r: r.fulfill(**ruim) if estragado[0] else r.continue_())
            c.pg.goto(s.url('/aluno/dashboard'))
            c.abrir(espera=False)
            c.pg.wait_for_timeout(2500)
            assert not c.estado()['presente']
            conversar(c)
            estragado[0] = False
            c.pg.wait_for_function('() => FitBotRobo.estado().presente', timeout=20000)
            assert c.estado()['desenho'] == 'fora'
            c.pg.evaluate('sessionStorage.clear()')


def passo_do_travamento():
    """Se a página travar, o relato diz qual passo a segurou, sem levar o texto da conversa"""
    with Sessao('cel') as s:
        c = Chat(s)
        c.pg.add_init_script("window.__relatos = []; navigator.sendBeacon = (u, fd) => { __relatos.push([fd.get('tipo'), fd.get('detalhes')]); return true; };")
        c.pg.goto(s.url('/aluno/dashboard'))
        c.abrir()
        trava = "() => { const f = performance.now() + 6800; while (performance.now() < f) {} }"
        c.pg.evaluate("""() => { const o = Node.prototype.appendChild; Node.prototype.appendChild = function (e) {
            if (e.className === 'fitbot-msg from-user') { Node.prototype.appendChild = o; (%s)(); }
            return o.call(this, e); }; }""" % trava)
        c.pg.fill('#fitbotTextarea', 'segredo meu')
        c.pg.click('#fitbotSendBtn')
        c.pg.wait_for_function('() => __relatos.length', timeout=15000)
        tipo, detalhes = c.pg.evaluate('__relatos[0]')
        assert tipo == 'ui_travada' and 'Passo que segurou a página: chat: mensagem de user (6,' in detalhes, detalhes
        assert 'segredo' not in detalhes
        c.pg.goto(s.url('/aluno/dashboard'))
        c.abrir()
        c.pg.evaluate(trava)
        c.pg.wait_for_function('() => __relatos.length', timeout=15000)
        assert 'Nenhum passo anotado' in c.pg.evaluate('__relatos[0][1]')


def _na_pagina(situacao):
    def rodar():
        global DESENHO
        DESENHO = 'página'
        try:
            situacao()
        finally:
            DESENHO = 'fora'
    rodar.__name__ = situacao.__name__ + '_na_pagina'
    rodar.__doc__ = 'Desenho na página: ' + situacao.__doc__
    return rodar


# As que dependem do jeito de desenhar.
DE_DESENHO = [conversa, toque, arrastar, passeio, sem_rede, abrir_e_fechar, desenho, segundo_plano, video_bloqueado, menos_movimento, foto]
SITUACOES = [foto, sugestoes, falhas_do_servidor, muitas_mensagens, resposta_longa, limite_de_letras, consentimento, conversa, assuntos, toque, arrastar, recepcao, teclado, passeio, sem_rede, abrir_e_fechar, desenho, segundo_plano, video_bloqueado, menos_movimento,
             aparelho_sem_suporte, decodificador_cai, desenho_preso, video_ruim, passo_do_travamento] + [_na_pagina(f) for f in DE_DESENHO]


if __name__ == '__main__':
    rodador.SITUACOES = SITUACOES
    rodador.main()

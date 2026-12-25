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

CENA = """() => { const v = document.querySelector('.fitbot-avatar-frame video.is-active');
    return v ? v.src.split('/').pop().split('.')[0] : null; }"""
LUGAR = """() => { const q = document.getElementById('fitbotRobo').getBoundingClientRect(),
    p = document.getElementById('fitbotPalco').getBoundingClientRect();
    return [Math.round((p.x - q.x) / q.width * 100), Math.round((p.y - q.y) / q.height * 100)]; }"""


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
        self.pg.wait_for_function(f'() => ({LUGAR})().every(x => Math.abs(x) <= 1)', timeout=5000)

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
        assert c.pg.evaluate(CENA) is None
        c.perguntar('oi')
        c.responder()
        c.pg.wait_for_selector('.fitbot-msg.from-bot >> text=Certo!')
        c.sem_rede = False
        c.pg.wait_for_function(f'() => ({CENA})()', timeout=15000)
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
        assert c.pg.evaluate("[...document.querySelectorAll('.fitbot-avatar-frame video')].every(v => v.paused)")
        c.abrir()
        c.perguntar('oi')
        c.cena('pensando')
        c.fechar()   # fecha com a pergunta no ar
        c.pg.wait_for_selector('#fitbotModal', state='hidden')
        c.responder()
        c.pg.wait_for_timeout(600)
        assert c.pg.evaluate("[...document.querySelectorAll('.fitbot-avatar-frame video')].every(v => v.paused)")
        c.abrir()
        c.conferir()


def espiada():
    """Sem nada acontecendo, troca de vídeo sozinho; às vezes sai, espia e volta"""
    with Sessao('escuro') as s:
        c = Chat(s)
        c.pg.evaluate("""() => { const agora = Date.now, r = Math.random; let soma = 0;
            Date.now = () => agora() + soma; window._adiantar = () => { soma += 60000; Math.random = () => .1; }; window._normal = () => { Math.random = r; }; }""")
        c.abrir()
        c.pg.evaluate('_adiantar()')
        c.pg.wait_for_function(f'() => ({LUGAR})()[0] > 100', timeout=12000)
        c.pg.evaluate('_normal()')
        c.pg.wait_for_function(f'() => {{ const x = ({LUGAR})()[0]; return x > 40 && x < 75; }}', timeout=4000)
        c.no_lugar()
        antes = c.pg.evaluate(CENA)
        c.pg.wait_for_function(f'a => {{ const x = ({CENA})(); return x && x !== a; }}', arg=antes, timeout=12000)
        c.conferir()


def menos_movimento():
    """Quem pede menos movimento no aparelho não vê pulos nem mergulhos"""
    with Sessao('cel') as s:
        c = Chat(s, reduzido=True)
        c.abrir()
        c.perguntar('oi')
        c.pg.wait_for_timeout(1500)
        assert c.pg.evaluate("document.getElementById('fitbotPalco').getAnimations().length") == 0
        c.cena('pensando')
        c.responder()
        c.conferir()


SITUACOES = [conversa, assuntos, toque, sem_rede, abrir_e_fechar, espiada, menos_movimento]


if __name__ == '__main__':
    rodador.SITUACOES = SITUACOES
    rodador.main()

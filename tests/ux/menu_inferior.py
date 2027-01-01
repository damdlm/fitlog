"""Toque no celular, num navegador de verdade. Menu inferior: o ícone fica
marcado na hora e a tela só escurece se a página demorar
(static/js/page-transition.js). Meu Perfil: a aba abre mesmo sem o clique.

Uso:
    python -m tests.ux.menu_inferior          # todas
    python -m tests.ux.menu_inferior demora
"""
import json
import time
from fnmatch import fnmatch

from tests.ux import avaliacao_fisica as rodador
from tests.ux.harness import Sessao

ESTADO = """() => ({
    ativo: [...document.querySelectorAll('.bottom-nav-item.active')].map(x => x.innerText.trim().split(/\\s/)[0]),
    cheios: [...document.querySelectorAll('.bottom-nav [data-fl-icone]')]
        .filter(x => x.className.includes('-fill')).map(x => x.dataset.flIcone),
    escura: !!document.querySelector('.fl-loader-overlay.fl-loader-visible'),
})"""

# Com uma navegação pendente, o Playwright só volta a responder na tela
# seguinte. Por isso a própria página toca e anota o que está mostrando.
ROTEIRO = """passos => {
    const estado = %s;
    sessionStorage.removeItem('visto');
    const visto = [];
    const anotar = () => { visto.push(estado()); sessionStorage.setItem('visto', JSON.stringify(visto)); };
    const tocar = alvo => {
        // o navegador devolvendo, no "voltar", a tela guardada como ela ficou
        if (alvo === 'voltar') return dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
        const no_menu = [...document.querySelectorAll('.bottom-nav a')]
            .find(a => (a.getAttribute('aria-label') || a.innerText).trim().startsWith(alvo));
        (no_menu || document.querySelector(alvo)).click();
    };
    for (const [ms, alvo] of passos) {
        const passo = () => { if (alvo) tocar(alvo); anotar(); };
        if (ms) setTimeout(passo, ms); else passo();
    }
}""" % ESTADO


def _lenta(s, caminho, segundos=2):
    """Rede lenta: o servidor demora a responder essa página."""
    original = s.app.wsgi_app

    def app(environ, start_response):
        if environ['PATH_INFO'] == caminho:
            time.sleep(segundos)
        return original(environ, start_response)
    s.app.wsgi_app = app


def _tocar(pg, destino, passos):
    """Faz os toques [(ms, alvo ou None)] e devolve o que a tela mostrou em cada passo."""
    pg.evaluate(ROTEIRO, passos)
    for _ in range(100):  # wait_for_url falha quando o segundo toque cancela o primeiro
        if fnmatch(pg.url, destino):
            break
        pg.wait_for_timeout(100)
    pg.wait_for_url(destino)
    return json.loads(pg.evaluate("sessionStorage.getItem('visto')"))


def demora():
    """Ícone marcado na hora; a tela só escurece depois de 0,3 s; o segundo toque vale"""
    with Sessao('cel') as s:
        pg = s.entrar('ana')
        pg.goto(s.url('/aluno/dashboard'))
        _lenta(s, '/calendar/calendario')
        _lenta(s, '/aluno/estatisticas')
        calendario = {'ativo': ['Calendário'], 'cheios': ['calendar'], 'escura': False}
        visto = _tocar(pg, '**/calendar/**', [(0, 'Calendário'), (150, None), (900, None)])
        assert visto == [calendario, calendario, {**calendario, 'escura': True}], visto
        assert pg.evaluate(ESTADO)['escura'] is False

        pg.goto(s.url('/aluno/dashboard'))
        visto = _tocar(pg, '**/aluno/estatisticas', [(0, 'Calendário'), (150, 'Estatísticas')])
        assert visto == [calendario, {'ativo': ['Estatísticas'], 'cheios': [], 'escura': False}], visto


def rapida():
    """Página que chega logo abre com o item certo, e voltar também mostra o certo"""
    with Sessao('cel') as s:
        pg = s.entrar('ana')
        pg.goto(s.url('/aluno/dashboard'))
        for nome, destino in (('Calendário', '**/calendar/**'), ('Estatísticas', '**/aluno/estatisticas'),
                              ('Início', '**/aluno/dashboard')):
            _tocar(pg, destino, [(0, nome)])
            estado = pg.evaluate(ESTADO)
            assert estado['ativo'] == [nome] and not estado['escura'], estado
        pg.go_back()
        pg.wait_for_url('**/aluno/estatisticas')
        estado = pg.evaluate(ESTADO)
        assert estado['ativo'] == ['Estatísticas'] and not estado['escura'], estado
        assert not s.erros(pg), s.erros(pg)


def voltar_restaura():
    """Página guardada pelo navegador (voltar no iPhone): item original e sem película"""
    with Sessao('cel') as s:
        pg = s.entrar('ana')
        pg.goto(s.url('/aluno/dashboard'))
        _lenta(s, '/calendar/calendario')
        visto = _tocar(pg, '**/calendar/**', [(0, 'Calendário'), (900, None), (950, 'voltar')])
        assert visto[1:] == [{'ativo': ['Calendário'], 'cheios': ['calendar'], 'escura': True},
                             {'ativo': ['Início'], 'cheios': ['house'], 'escura': False}], visto


def mais_e_outros_links():
    """O "+" não deixa ninguém marcado; fora do menu, a tela escurece na hora como antes"""
    with Sessao('cel') as s:
        pg = s.entrar('ana')
        pg.goto(s.url('/aluno/dashboard'))
        visto = _tocar(pg, '**/registrar**', [(0, 'Registrar treino')])
        assert visto == [{'ativo': [], 'cheios': [], 'escura': False}], visto
        pg.goto(s.url('/aluno/dashboard'))
        visto = _tocar(pg, '**/registrar**', [(0, '.ini-comecar')])
        assert visto == [{'ativo': ['Início'], 'cheios': ['house'], 'escura': True}], visto


def professor_e_admin():
    """O mesmo nas barras do professor e do admin"""
    for usuario, tela, nome, destino, cheios in (
            ('prof', '/professor/dashboard', 'Alunos', '/professor/alunos', ['people']),
            ('adm', '/admin/contas', 'Monitor', '/admin/monitoramento', [])):
        with Sessao('cel') as s:
            pg = s.entrar(usuario)
            pg.goto(s.url(tela))
            visto = _tocar(pg, f'**{destino}**', [(0, nome)])
            assert visto == [{'ativo': [nome], 'cheios': cheios, 'escura': False}], visto


def abas_do_perfil():
    """Meu Perfil: a aba abre mesmo quando o iPhone não entrega o clique; arrastar não abre"""
    aberta = "[...document.querySelectorAll('#profileTabContent .active')].map(x => x.id).join()"
    # o toque como o iPhone entregou: pointerdown e pointerup, sem click
    toque = """([id, desvio]) => {
        const aba = document.querySelector(id);
        const r = aba.getBoundingClientRect();
        const evento = (tipo, dy) => aba.dispatchEvent(new PointerEvent(tipo,
            {pointerType: 'touch', bubbles: true, clientX: r.x + 20, clientY: r.y + 20 + dy}));
        evento('pointerdown', 0);
        evento('pointerup', desvio);
    }"""
    with Sessao('cel') as s:
        pg = s.entrar('ana')
        pg.goto(s.url('/auth/profile'))
        pg.evaluate(toque, ['#senha-tab', 40])
        pg.wait_for_timeout(500)
        assert pg.evaluate(aberta) == 'dados', 'arrastar abriu a aba'
        pg.evaluate(toque, ['#senha-tab', 2])
        pg.wait_for_timeout(600)
        assert pg.evaluate(aberta) == 'senha'
        pg.tap('#dados-tab')  # toque comum, com o clique
        pg.wait_for_timeout(600)
        assert pg.evaluate(aberta) == 'dados'
        pg.evaluate(toque, ['#profileTabs a', 2])
        pg.wait_for_url('**/privacidade/**')
        assert not s.erros(pg), s.erros(pg)


def toque_sem_clique():
    """App todo: toque que para no "passou por cima" vira um clique só; rolar e segurar, nenhum
    (static/js/modules/toque-sem-clique.js)"""
    with Sessao('cel') as s:
        pg = s.entrar('ana')
        pg.goto(s.url('/aluno/dashboard'))
        pg.evaluate("""() => {
            const b = document.createElement('button');
            b.id = 'prova'; b.textContent = 'prova';
            b.style.cssText = 'position:fixed;left:50px;top:300px;width:200px;height:80px;z-index:9999';
            window.cliques = 0;
            b.addEventListener('click', () => window.cliques++);
            document.body.append(b);
        }""")

        def tocar(segurar=0, mexer=0, passou=True):
            pg.mouse.move(5, 5)
            pg.evaluate("""([segurar, mexer]) => new Promise(r => {
                const evento = (tipo, dy) => document.getElementById('prova').dispatchEvent(new PointerEvent(tipo,
                    {pointerType: 'touch', isPrimary: true, bubbles: true, clientX: 100, clientY: 340 + dy}));
                window.cliques = 0;
                evento('pointerdown', 0);
                setTimeout(() => { evento('pointerup', mexer); r(); }, segurar);
            })""", [segurar, mexer])
            if passou:
                pg.mouse.move(100, 340)

        def cliques():
            pg.wait_for_timeout(500)
            return pg.evaluate('window.cliques')

        tocar()
        assert cliques() == 1, 'o toque se perdeu'
        pg.mouse.click(100, 340)  # o clique do Safari, atrasado
        assert cliques() == 1, 'valeu por dois'
        tocar(passou=False)
        assert cliques() == 0, 'parar a rolagem com o dedo clicou'
        tocar(mexer=40)
        assert cliques() == 0, 'arrastar clicou'
        tocar(segurar=700)
        assert cliques() == 0, 'segurar clicou'
        pg.wait_for_timeout(300)
        pg.evaluate('window.cliques = 0')
        pg.tap('#prova')
        assert cliques() == 1, 'o toque comum tem de valer um'
        assert not s.erros(pg), s.erros(pg)


SITUACOES = [demora, rapida, voltar_restaura, mais_e_outros_links, professor_e_admin, abas_do_perfil,
             toque_sem_clique]


if __name__ == '__main__':
    rodador.SITUACOES = SITUACOES
    rodador.main()

"""Detector de quedas (static/js/crash-watchdog.js) e a tela Travamentos do admin,
num navegador de verdade.

Uso:
    python -m tests.ux.travamentos          # todas
    python -m tests.ux.travamentos detalhe
"""
from tests.ux import avaliacao_fisica as rodador
from tests.ux.harness import Sessao

# O navegador do teste não vai para segundo plano: a página é avisada como o
# iPhone avisa.
ESCONDER = """oculta => {
    Object.defineProperty(document, 'hidden', {configurable: true, get: () => oculta});
    document.dispatchEvent(new Event('visibilitychange'));
}"""


def queda():
    """App morto em segundo plano não é queda; morto aberto, ou depois de voltar, é"""
    for nome, passos, esperado in (
            ('aberto', [], 1),
            ('em segundo plano', [True], 0),
            ('depois de voltar', [True, False], 1)):
        with Sessao('cel') as s:
            pg = s.entrar('ana')
            # antes do detector: app morto pelo aparelho não avisa a saída de jeito nenhum
            pg.add_init_script("""['pagehide', 'beforeunload', 'visibilitychange'].forEach(t => window.addEventListener(t,
                e => { if (window.morto) e.stopImmediatePropagation(); }, true))""")
            relatos = []
            pg.on('request', lambda r: relatos.append(r.post_data or '') if 'crash-logs/api/reportar' in r.url else None)
            pg.goto(s.url('/aluno/dashboard'))
            pg.wait_for_timeout(1200)
            for oculta in passos:
                pg.evaluate(ESCONDER, oculta)
                pg.wait_for_timeout(300)
            pg.evaluate('window.morto = true')
            pg.goto(s.url('/calendar/calendario'))
            pg.wait_for_timeout(600)
            quedas = [r for r in relatos if 'crash_anterior' in r]
            assert len(quedas) == esperado, f'{nome}: {len(quedas)} relato(s), esperado {esperado}'
            # a saída normal seguinte não relata nada
            pg.goto(s.url('/aluno/dashboard'))
            pg.wait_for_timeout(600)
            assert len([r for r in relatos if 'crash_anterior' in r]) == esperado, f'{nome}: saída normal virou queda'


def detalhe():
    """No celular, a lista e o detalhe de um travamento cabem na tela, sem cortar palavra no meio"""
    def preparar(db, m):
        db.session.add(m.CrashLog(
            origem='frontend', tipo='crash_anterior',
            mensagem='A sessão anterior encerrou sem finalização limpa (372s atrás), em https://fitlog.vip/aluno/dashboard',
            url='https://fitlog.vip/calendar/calendario',
            user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 '
                       '(KHTML, like Gecko) Version/27.2 Mobile/15E148 Safari/604.1'))
    for cenario in ('cel', 'escuro'):
        with Sessao(cenario, preparar=preparar) as s:
            pg = s.entrar('adm')
            pg.goto(s.url('/admin/crash-logs'))
            pg.locator('.crash-toggle-btn').first.click()
            pg.wait_for_timeout(300)
            medida = pg.evaluate("""() => {
                const corpo = [...document.querySelectorAll('.crash-detalhes-corpo')].find(x => x.offsetParent);
                const caixa = corpo.closest('.table-responsive').getBoundingClientRect();
                const r = document.createRange(); r.selectNodeContents(corpo);
                return {texto: Math.max(...[...r.getClientRects()].map(x => x.right)), caixa: caixa.right};
            }""")
            assert medida['texto'] <= medida['caixa'], medida
            partidas = pg.evaluate("""() => {
                const corpo = [...document.querySelectorAll('.crash-detalhes-corpo')].find(x => x.offsetParent);
                const andar = document.createTreeWalker(corpo, NodeFilter.SHOW_TEXT), ruins = [];
                for (let no; (no = andar.nextNode());) {
                    for (const p of no.data.matchAll(/[\\p{L}\\d.]+/gu)) {
                        const r = document.createRange();
                        r.setStart(no, p.index); r.setEnd(no, p.index + p[0].length);
                        if (new Set([...r.getClientRects()].map(x => Math.round(x.top))).size > 1) ruins.push(p[0]);
                    }
                }
                return ruins;
            }""")
            assert not partidas, f'palavras cortadas no meio: {partidas}'
            sobra = pg.evaluate("(() => { const t = document.querySelector('.table-responsive');"
                                " return t.scrollWidth - t.clientWidth; })()")
            assert sobra <= 0, f'a lista sai {sobra} pontos da tela'
            assert not s.erros(pg), s.erros(pg)


SITUACOES = [queda, detalhe]


if __name__ == '__main__':
    rodador.SITUACOES = SITUACOES
    rodador.main()

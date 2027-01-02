"""Varredura automática das telas: procura erros de JavaScript.

Entra como aluno, professor e admin (base realista de tests/ux/seed.py),
passa por todas as telas que o usuário alcança (rotas GET sem parâmetro +
links encontrados nas páginas), abre e fecha cada modal que tem botão
visível e roda os fluxos principais. Qualquer erro de JavaScript, promessa
rejeitada sem tratamento ou recurso próprio que não carregou vira um achado.

Uso:
    python -m tests.ux.varredura                 # cel e desk, todos os usuários
    python -m tests.ux.varredura --cenarios cel --usuarios ana
    python -m tests.ux.varredura --json /tmp/achados.json

Sai com código 1 se encontrar algum erro (usado no CI).
"""
import argparse
import json
import re
import sys
import time
from collections import OrderedDict
from urllib.parse import urlsplit

from tests.ux.harness import Sessao

USUARIOS = ('ana', 'prof', 'adm')

# Caminhos que não devem ser visitados: saem da sessão, mexem em dados,
# baixam arquivo ou não são telas.
PULAR = re.compile(
    r'(logout|sair|excluir|remover|deletar|apagar|cancelar-assinatura|checkout|'
    r'download|exportar|export|\.pdf|\.csv|\.xlsx|\.zip|^/static/|^/exercicios-media/|'
    r'^/professores-media/|/api/|^/health|^/sitemap|^/robots|webhook|/sw\.js|manifest|favicon|'
    r'/admin/crash-logs/api|/linha-avulsa|/compartilhar/imagem|/compartilhar/arte|/auth/login|/auth/register)',
    re.I)

# Erros que não são do app: requisições externas que o harness bloqueia.
IGNORAR = re.compile(r'net::ERR_FAILED|net::ERR_ABORTED|ERR_BLOCKED_BY_CLIENT|'
                     r'net::ERR_INTERNET_DISCONNECTED|'  # o navegador avisando que está sem rede
                     r'Failed to load resource: WebKit encountered an internal error', re.I)  # o mesmo, no Safari

# Promessa rejeitada sem tratamento vira um console.error que o harness coleta.
CAPTURA_PROMESSAS = """
window.addEventListener('unhandledrejection', function (e) {
    var r = e.reason;
    console.error('PROMESSA SEM TRATAMENTO: ' + (r && (r.stack || r.message) || r));
});
"""

MAX_PAGINAS = 150
MAX_MODAIS_POR_PAGINA = 20


def _rotas_sem_parametro(app):
    rotas = []
    for regra in app.url_map.iter_rules():
        if 'GET' not in regra.methods or regra.arguments or regra.endpoint == 'static':
            continue
        if PULAR.search(regra.rule):
            continue
        rotas.append(regra.rule)
    return sorted(set(rotas))


def _normalizar(href, origem):
    if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:', 'whatsapp:')):
        return None
    partes = urlsplit(href)
    if partes.netloc and partes.netloc != origem:
        return None
    caminho = partes.path or '/'
    if PULAR.search(caminho):
        return None
    return caminho + (('?' + partes.query) if partes.query else '')


def _chave(url):
    # mesma tela com outro id = mesma chave (não visita 40 alunos iguais)
    caminho, _, query = url.partition('?')
    caminho = re.sub(r'/\d+(?=/|$)', '/N', caminho)
    chaves = ','.join(sorted(p.split('=')[0] for p in query.split('&') if p)) if query else ''
    return caminho + ('?' + chaves if chaves else '')


def _novos_erros(pg, desde):
    return [e for e in pg._erros[desde:] if not IGNORAR.search(e)]


def _esperar(pg, ms=700):
    try:
        pg.wait_for_load_state('load', timeout=15000)
    except Exception:
        pass
    pg.wait_for_timeout(ms)


def _abrir_modais(pg, achados, tela):
    gatilhos = pg.evaluate("""() => {
        const vistos = new Set(), lista = [];
        document.querySelectorAll('[data-bs-toggle="modal"]').forEach((b, i) => {
            const alvo = b.getAttribute('data-bs-target') || b.getAttribute('href');
            if (!alvo || vistos.has(alvo)) return;
            const r = b.getBoundingClientRect();
            if (!r.width || !r.height || getComputedStyle(b).visibility === 'hidden') return;
            vistos.add(alvo);
            b.setAttribute('data-varredura', String(i));
            lista.push([String(i), alvo]);
        });
        return lista;
    }""")
    for idx, alvo in gatilhos[:MAX_MODAIS_POR_PAGINA]:
        inicio = len(pg._erros)
        try:
            pg.evaluate("(i) => document.querySelector('[data-varredura=\"' + i + '\"]').click()", idx)
            pg.wait_for_timeout(700)
            pg.evaluate("""() => document.querySelectorAll('.modal.show').forEach(m => {
                const inst = bootstrap.Modal.getInstance(m); if (inst) inst.hide(); })""")
            pg.wait_for_timeout(600)
        except Exception as exc:  # a página navegou ou o botão sumiu
            achados.append({'tela': tela, 'acao': f'abrir modal {alvo}', 'erro': f'falha ao clicar: {str(exc)[:120]}'})
            continue
        for erro in _novos_erros(pg, inicio):
            achados.append({'tela': tela, 'acao': f'abrir/fechar modal {alvo}', 'erro': erro})


def varrer_usuario(s, usuario, achados, com_modais=True):
    pg = s.entrar(usuario)
    pg.add_init_script(CAPTURA_PROMESSAS)
    origem = urlsplit(s.url('/')).netloc
    fila = ['/'] + _rotas_sem_parametro(s.app)
    vistos, visitadas = set(), 0
    while fila and visitadas < MAX_PAGINAS:
        url = fila.pop(0)
        chave = _chave(url)
        if chave in vistos:
            continue
        vistos.add(chave)
        inicio = len(pg._erros)
        try:
            resp = pg.goto(s.url(url), timeout=20000)
        except Exception as exc:
            achados.append({'tela': url, 'acao': 'abrir', 'erro': f'não carregou: {str(exc)[:120]}'})
            continue
        tipo = (resp.headers.get('content-type', '') if resp is not None else '')
        if resp is not None and 'text/html' not in tipo:
            # rota de dados (JSON) ou fragmento, não é tela: um 400/404 ao
            # abrir direto, sem os parâmetros, não é erro do app
            if resp.status >= 500:
                achados.append({'tela': url, 'acao': 'abrir', 'erro': f'HTTP {resp.status}'})
            continue
        _esperar(pg)
        visitadas += 1
        final = urlsplit(pg.url)
        tela = final.path + (('?' + final.query) if final.query else '')
        if resp is not None and resp.status >= 500:
            achados.append({'tela': url, 'acao': 'abrir', 'erro': f'HTTP {resp.status}'})
        for erro in _novos_erros(pg, inicio):
            achados.append({'tela': tela, 'acao': 'abrir', 'erro': erro})
        if final.netloc != origem or PULAR.search(final.path):
            continue
        if com_modais:
            _abrir_modais(pg, achados, tela)
        try:
            links = pg.evaluate("[...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))")
        except Exception:
            links = []
        for href in links:
            n = _normalizar(href, origem)
            if n and _chave(n) not in vistos:
                fila.append(n)
    pg.context.close()
    return visitadas


def _passo(pg, achados, tela, acao, fn):
    """Executa um passo de um fluxo e registra os erros de JS que ele gerar."""
    inicio = len(pg._erros)
    try:
        fn()
        pg.wait_for_timeout(500)
    except Exception as exc:
        achados.append({'tela': tela, 'acao': acao, 'erro': f'passo falhou: {str(exc)[:140]}'})
        return
    for erro in _novos_erros(pg, inicio):
        achados.append({'tela': tela, 'acao': acao, 'erro': erro})


def _clicar_todos(pg, seletor, limite=6):
    """Toca em cada elemento visível do seletor (até `limite`), um por vez."""
    for i in range(limite):
        clicou = pg.evaluate("""([s, i]) => {
            const el = [...document.querySelectorAll(s)].filter(e => e.offsetParent !== null)[i];
            if (!el) return false;
            el.click();
            return true;
        }""", [seletor, i])
        if not clicou:
            break
        pg.wait_for_timeout(350)


def fluxos_aluno(s, achados):
    """Fluxos do dia a dia do aluno, online e sem internet."""
    pg = s.entrar('ana')
    pg.add_init_script(CAPTURA_PROMESSAS)
    p = lambda f: f  # noqa: E731  (só para deixar os passos legíveis)

    # Registrar treino: escolhe o treino, inicia, mexe nos campos, abre os
    # modais da linha, minimiza, volta pela barra e cancela.
    pg.goto(s.url('/registrar/registrar-treino')); _esperar(pg)
    tid = pg.evaluate("(document.querySelector('[data-treino-id]') || {dataset: {}}).dataset.treinoId")
    tela = f'/registrar/registrar-treino?treino={tid}'
    _passo(pg, achados, tela, 'abrir treino', p(lambda: (pg.goto(s.url(tela)), _esperar(pg))))
    _passo(pg, achados, tela, 'iniciar treino', p(lambda: pg.click('#preInicioBtnPlay')))
    _passo(pg, achados, tela, 'preencher e marcar feito', p(lambda: pg.evaluate("""() => {
        document.querySelectorAll('.exercise-row:not(.exercise-row--cardio)').forEach((r, i) => {
            const c = r.querySelector('.carga-input'), rp = r.querySelector('.reps-input');
            if (c) { c.value = 20 + i; c.dispatchEvent(new Event('input', {bubbles: true})); }
            if (rp) { rp.value = 10; rp.dispatchEvent(new Event('input', {bubbles: true})); }
        }); }""")))
    _passo(pg, achados, tela, 'marcar exercícios como feitos',
           p(lambda: _clicar_todos(pg, '.btn-check-exercicio, .exercise-check, .btn-feito', 3)))
    _passo(pg, achados, tela, 'minimizar treino', p(lambda: (pg.click('#btnMinimizarTreino'), _esperar(pg))))
    _passo(pg, achados, pg.url, 'navegar com treino minimizado',
           p(lambda: (pg.goto(s.url('/aluno/estatisticas')), _esperar(pg))))
    _passo(pg, achados, '/aluno/estatisticas', 'voltar pela barra do treino',
           p(lambda: (pg.click('#flTreinoMin'), _esperar(pg)) if pg.locator('#flTreinoMin').count() else None))
    _passo(pg, achados, tela, 'cancelar treino', p(lambda: (
        pg.evaluate("document.getElementById('btnCancelarTreino') && document.getElementById('btnCancelarTreino').click()"),
        pg.wait_for_timeout(600),
        pg.evaluate("document.getElementById('btnConfirmarCancelamentoSim') && document.getElementById('btnConfirmarCancelamentoSim').click()"),
        _esperar(pg))))

    # Estatísticas: filtros de período e dias do cardio.
    pg.goto(s.url('/aluno/estatisticas')); _esperar(pg)
    _passo(pg, achados, '/aluno/estatisticas', 'filtros de período',
           p(lambda: _clicar_todos(pg, '#filtroPeriodoGlobal .est-pill:not([data-dias="custom"])')))
    _passo(pg, achados, '/aluno/estatisticas', 'filtros da evolução',
           p(lambda: _clicar_todos(pg, '#filtrosEvolucao .est-pill:not([data-dias="custom"])')))
    _passo(pg, achados, '/aluno/estatisticas', 'dias do cardio', p(lambda: _clicar_todos(pg, '.est-cardio-dia', 7)))

    # Calendário: abre um dia com treino e o editar.
    pg.goto(s.url('/calendar/calendario')); _esperar(pg, 1200)
    _passo(pg, achados, '/calendar/calendario', 'abrir dia do calendário',
           p(lambda: pg.evaluate("(() => { const e = [...document.querySelectorAll('.fc-event')].pop(); if (e) e.click(); })()")))
    _passo(pg, achados, '/calendar/calendario', 'editar treino do dia', p(lambda: pg.evaluate(
        "(() => { const b = document.querySelector('#eventoDetalhes [data-acao=\"editar\"], #btnEditarRegistro, .btn-editar-registro'); if (b) b.click(); })()")))

    # Editar treino (ficha): abre, busca, marca/desmarca, abre a meta.
    pg.goto(s.url('/aluno/cadastrar-treinos')); _esperar(pg)
    tela = '/aluno/cadastrar-treinos'
    _passo(pg, achados, tela, 'abrir editar treino', p(lambda: (
        pg.evaluate("document.querySelector('.ct-btn-editar-exercicios').click()"),
        pg.wait_for_selector('.etv-card.is-selected', timeout=15000))))
    _passo(pg, achados, tela, 'buscar exercício', p(lambda: pg.fill('#modalExercicios input[type=search], #etvBusca', 'supino')))
    _passo(pg, achados, tela, 'limpar busca', p(lambda: pg.fill('#modalExercicios input[type=search], #etvBusca', '')))
    _passo(pg, achados, tela, 'abrir e fechar a meta', p(lambda: _clicar_todos(pg, '.etv-card.is-selected .etv-obs-toggle', 4)))

    # Sem internet: telas já abertas que buscam dados ao tocar num filtro.
    # Sem rede o fetch rejeita; tem que virar mensagem, não erro solto.
    for tela, seletor in (('/aluno/estatisticas', '#filtroPeriodoGlobal .est-pill:not([data-dias="custom"])'),
                          ('/aluno/estatisticas', '#filtrosEvolucao .est-pill:not([data-dias="custom"])'),
                          ('/calendar/calendario', '.fc-event')):
        pg.goto(s.url(tela)); _esperar(pg, 1200)
        pg.context.set_offline(True)
        _passo(pg, achados, tela, f'sem internet: tocar em {seletor}', p(lambda: (
            pg.evaluate("(s) => { const l = [...document.querySelectorAll(s)]; (l[1] || l[0] || {click(){}}).click(); }", seletor),
            pg.wait_for_timeout(1500))))
        pg.context.set_offline(False)
    pg.context.close()


def fluxo_travamento(s, achados):
    """O detector separa página travada de app pausado pelo aparelho."""
    pg = s.entrar('ana')
    pg.add_init_script("window.__relatos = []; navigator.sendBeacon = (u, fd) => { __relatos.push(fd.get('mensagem')); return true; };")
    travar = "() => { const fim = performance.now() + 6800; while (performance.now() < fim) {} }"
    for caso, pausado in (('página travada', False), ('app pausado', True)):
        # Pausado: o relógio de fora também para (aqui, um que não bate).
        pg.context.unroute('**/crash-watchdog-pulso.js*')
        if pausado:
            pg.context.route('**/crash-watchdog-pulso.js*', lambda r: r.fulfill(
                content_type='text/javascript', body="self.onmessage = e => { if (e.data === 'conferir') postMessage(0); };"))
        pg.goto(s.url('/aluno/dashboard'))
        _esperar(pg, 1500)
        pg.evaluate(travar)
        pg.wait_for_timeout(1500)
        relatos = pg.evaluate('__relatos')
        if len(relatos) != (0 if pausado else 1):
            achados.append({'tela': '/aluno/dashboard', 'acao': 'detector: ' + caso, 'erro': f'relatos: {relatos}'})


def fluxos_professor(s, achados):
    """Professor: estatísticas de um aluno (online e sem internet) e notificações."""
    pg = s.entrar('prof')
    pg.add_init_script(CAPTURA_PROMESSAS)
    pg.goto(s.url('/professor/alunos'))
    _esperar(pg)
    aluno = pg.evaluate("(() => { const a = [...document.querySelectorAll('a[href]')]"
                        ".map(x => x.getAttribute('href')).find(h => /\\/professor\\/aluno\\/\\d+/.test(h));"
                        " return a ? a.match(/\\/professor\\/aluno\\/\\d+/)[0] : null; })()")
    if not aluno:
        achados.append({'tela': '/professor/alunos', 'acao': 'achar aluno', 'erro': 'passo falhou: nenhum aluno na lista'})
    else:
        tela = aluno + '/estatisticas'
        pg.goto(s.url(tela))
        _esperar(pg, 1200)
        filtros = '.est-pill:not([data-dias="custom"])'
        _passo(pg, achados, tela, 'filtros do aluno', lambda: _clicar_todos(pg, filtros))
        pg.context.set_offline(True)
        _passo(pg, achados, tela, 'sem internet: filtros do aluno',
               lambda: (_clicar_todos(pg, filtros, 3), pg.wait_for_timeout(1200)))
        pg.context.set_offline(False)
    # sino de notificações sem internet
    pg.goto(s.url('/'))
    _esperar(pg)
    pg.context.set_offline(True)
    _passo(pg, achados, '/', 'sem internet: abrir notificações', lambda: (
        pg.evaluate("(() => { const b = document.getElementById('notificacoesDropdownToggle'); if (b) b.click(); })()"),
        pg.wait_for_timeout(1500)))
    pg.context.set_offline(False)
    pg.context.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--cenarios', default='cel,desk')
    ap.add_argument('--usuarios', default=','.join(USUARIOS))
    ap.add_argument('--sem-modais', action='store_true')
    ap.add_argument('--sem-fluxos', action='store_true')
    ap.add_argument('--so-fluxos', action='store_true')
    ap.add_argument('--json')
    args = ap.parse_args(argv)
    todos = []
    for cenario in args.cenarios.split(','):
        with Sessao(cenario) as s:
            for usuario in ([] if args.so_fluxos else args.usuarios.split(',')):
                achados = []
                t0 = time.time()
                n = varrer_usuario(s, usuario, achados, com_modais=not args.sem_modais)
                for a in achados:
                    a.update(cenario=cenario, usuario=usuario)
                todos.extend(achados)
                print(f'{cenario:6} {usuario:5} {n:3} telas, {len(achados)} erro(s), {time.time() - t0:.0f}s', flush=True)
            if not args.sem_fluxos:
                achados = []
                fluxos_aluno(s, achados)
                fluxos_professor(s, achados)
                fluxo_travamento(s, achados)
                for a in achados:
                    a.update(cenario=cenario, usuario='fluxos')
                todos.extend(achados)
                print(f'{cenario:6} fluxos: {len(achados)} erro(s)', flush=True)
    # agrupa erros iguais (mesma mensagem) para o relatório
    grupos = OrderedDict()
    for a in todos:
        msg = re.sub(r'http://127\.0\.0\.1:\d+', '', a['erro'])
        g = grupos.setdefault(msg, [])
        g.append(f"{a['cenario']}/{a['usuario']} {a['tela']} ({a['acao']})")
    print(f'\n{len(grupos)} erro(s) diferente(s):')
    for msg, onde in grupos.items():
        print(f'\n- {msg}')
        for o in onde[:6]:
            print(f'    {o}')
        if len(onde) > 6:
            print(f'    ... e mais {len(onde) - 6}')
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(todos, f, ensure_ascii=False, indent=1)
    return 1 if grupos else 0


if __name__ == '__main__':
    sys.exit(main())

"""Situações da tela Avaliação Física num navegador de verdade.

Uso:
    python -m tests.ux.avaliacao_fisica            # todas
    python -m tests.ux.avaliacao_fisica rede sem3d # só estas
    python -m tests.ux.avaliacao_fisica --parte 0/2 # metade delas, sem os cliques aleatórios (CI)

Cada situação usa uma base nova (tests/ux/harness.py). Sai com código 1 se
alguma falhar. Roda no job "varredura" do CI. O que não depende de navegador
fica em tests/integration/test_routes/test_avaliacao_fisica.py e em
frontend/avaliacao3d/testes/.
"""
import os
import random
import sys
import traceback
from datetime import date, timedelta

from tests.ux.harness import Sessao

API = '**/aluno/api/avaliacoes-fisicas*'
HOJE = date.today()
FICHA = dict(peso_kg=62, altura_cm=164, torax_cm=87, cintura_cm=68, abdomen_cm=76, quadril_cm=95,
             coxa_cm=52, panturrilha_cm=36, braco_cm=26.5, antebraco_cm=22)


def preparar(quantas=2, genero='F', nascimento=date(1994, 3, 2), passo=30, extras=None):
    """Ana autorizada, com `quantas` avaliações de `passo` em `passo` dias até hoje - passo."""
    def montar(db, m):
        u = m.User.query.filter_by(username='ana').one()
        u.genero, u.data_nascimento = genero, nascimento
        db.session.add(m.ConsentimentoLGPD(usuario_id=u.id, tipo='avaliacao_fisica', concedido=True))
        for i in range(quantas):
            v = dict(FICHA, peso_kg=62 - i % 5 * .4, cintura_cm=68 - i % 5 * .5, **(extras(i) if extras else {}))
            db.session.add(m.AvaliacaoFisica(usuario_id=u.id, data=HOJE - timedelta(days=passo * (quantas - i)), **v))
    return montar


class Tela:
    def __init__(self, sessao, usuario='ana', abrir=True, movimento=False):
        self.s = sessao
        self.pg = sessao.entrar(usuario)
        if not movimento:   # sem GPU, a animação contínua deixa o teste lento
            self.pg.emulate_media(reduced_motion='reduce')
        if abrir:
            self.abrir()

    def abrir(self):
        self.pg.goto(self.s.url('/aluno/avaliacao-fisica'))
        self.pg.wait_for_selector('#painel > *')

    def js(self, codigo):
        return self.pg.evaluate(codigo)

    def esperar(self, codigo, segundos=20):
        """wait_for_function usa eval, que a CSP do app bloqueia."""
        for _ in range(segundos * 10):
            if self.js(codigo):
                return
            self.pg.wait_for_timeout(100)
        raise AssertionError('não aconteceu: ' + codigo)

    def clicar(self, sel):
        self.pg.locator(sel).first.evaluate('e => e.click()')

    def digitar(self, **campos):
        for k, v in campos.items():
            self.pg.fill(f'#f_{k}', v)
        self.pg.wait_for_timeout(450)

    def nova(self, **campos):
        self.clicar('[data-nova]')
        self.pg.wait_for_selector('#fAv')
        self.digitar(**campos)

    def salvar(self):
        self.clicar('#btSalvar')
        self.pg.wait_for_timeout(500)

    def texto(self, sel):
        return self.s.texto(self.pg, sel)

    def pontos(self):
        return self.pg.locator('#linha .pt').count()

    def corpo_pronto(self):
        self.esperar("!document.querySelector('#carrega')", 60)

    def sem_erros(self, ignorar=()):
        e = [x for x in self.s.erros(self.pg) if not any(i in x for i in ignorar)]
        assert not e, e


def digitacao():
    """Sugestão de vírgula, campo trocado e conferência antes de salvar."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s)
        t.nova(peso='615')
        assert 'Usar 61,5' in t.texto('#e_peso'), t.texto('#e_peso')
        t.clicar('#e_peso .sug')
        assert t.pg.input_value('#f_peso') == '61,5'
        t.digitar(alt='1,64')
        assert 'Usar 164' in t.texto('#e_alt')
        t.clicar('#e_alt .sug')
        t.digitar(br='22', an='26,5', ci='86')
        t.salvar()
        aviso = t.texto('#conferencia')
        assert 'Antebraço (26,5) maior que braço (22)' in aviso and 'Cintura 86' in aviso, aviso
        assert t.texto('#btSalvar') == 'Está certo, salvar' and t.pg.locator('#fAv').count()
        t.digitar(br='26,5', an='22', ci='67')          # corrigiu: volta ao normal e salva direto
        assert t.texto('#btSalvar') == 'Salvar avaliação' and not t.texto('#conferencia')
        t.salvar()
        assert t.pontos() == 3
        for ruim, erro in (('abc', 'só o número'), ('6,1,5', 'só o número'), ('-60', 'só o número'), ('5', 'vírgula'), ('700', 'vírgula'), ('9999', 'entre 30')):
            t.nova(peso=ruim)
            t.salvar()
            assert erro in t.texto('#e_peso'), (ruim, t.texto('#e_peso'))
            t.clicar('[data-cancelar]')
        t.sem_erros()


def mesma_data():
    """Data já usada: avisa, junta com a que existe e não perde medida."""
    with Sessao('cel', preparar=preparar(passo=10)) as s:
        t = Tela(s)
        dia = (HOJE - timedelta(days=10)).isoformat()
        t.nova(data=dia, peso='61,2')
        t.salvar()
        assert 'Já existe uma avaliação nessa data' in t.texto('#conferencia')
        t.salvar()
        assert t.pontos() == 2 and '61,2' in t.texto('.dois')
        assert 'Coxa 52 cm' in t.texto('.meds'), 'perdeu as medidas em branco'
        t.sem_erros()


def dois_aparelhos():
    """Outro aparelho gravou a mesma data (409) e apagou uma avaliação."""
    with Sessao('cel', preparar=preparar()) as s:
        a, b = Tela(s), Tela(s)
        a.nova(peso='61', ci='66')
        a.salvar()
        b.nova(peso='61', qd='94')
        b.salvar()
        b.esperar("document.querySelector('#conferencia').innerText.includes('Já existe')")
        b.salvar()
        assert b.pontos() == 3 and 'Cintura 66 cm' in b.texto('.meds') and 'Quadril 94 cm' in b.texto('.meds')
        a.clicar('[data-excluir]')
        a.pg.wait_for_timeout(500)
        b.clicar('[data-excluir]')              # já não existe no servidor: some sem erro
        b.pg.wait_for_timeout(500)
        assert a.pontos() == b.pontos() == 2
        a.sem_erros()
        b.sem_erros(['404', '409'])


def rede():
    """Sem internet ao salvar, ao desfazer e ao baixar o corpo."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s, abrir=False)
        t.pg.route('**/corpo-*.json*', lambda r: r.abort())
        t.abrir()
        t.pg.wait_for_selector('#bt3d', timeout=30000)
        assert t.pontos() == 2
        t.pg.unroute('**/corpo-*.json*')
        t.clicar('#bt3d')
        t.corpo_pronto()
        t.pg.route(API, lambda r: r.abort())
        t.nova(peso='61')
        t.salvar()
        assert 'Sem conexão' in t.texto('#erroGeral') and t.pg.input_value('#f_peso') == '61'
        t.pg.unroute(API)
        t.salvar()
        assert t.pontos() == 3
        t.clicar('[data-excluir]')
        t.pg.wait_for_timeout(400)
        t.pg.route(API, lambda r: r.abort())
        t.clicar('#toast button')
        t.pg.wait_for_timeout(500)
        assert 'Sem conexão' in t.js("document.querySelector('#toast').textContent")
        t.pg.unroute(API)
        t.clicar('#toast button')               # o Desfazer continua disponível
        t.pg.wait_for_timeout(500)
        assert t.pontos() == 3
        t.sem_erros(['ERR_FAILED', 'Failed to load resource'])


def sessao_expirada():
    """Sessão cai no meio: não finge que salvou e devolve o que foi digitado."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s)
        t.nova(peso='61,3', ci='66,5')
        t.pg.context.clear_cookies()
        t.salvar()
        t.esperar("document.querySelector('#erroGeral').innerText.includes('sessão expirou')")
        t.clicar('#erroGeral a')
        t.pg.wait_for_selector('#loginUsername')
        t.pg.fill('#loginUsername', 'ana')
        t.pg.fill('#loginPassword', 'senha forte 1')
        with t.pg.expect_navigation():
            t.pg.click('button[type=submit]')
        t.abrir()
        assert t.pg.input_value('#f_peso') == '61,3' and t.pg.input_value('#f_ci') == '66,5'
        t.salvar()
        assert t.pontos() == 3
        t.abrir()
        assert not t.pg.locator('#fAv').count(), 'rascunho voltou depois de salvar'
        t.sem_erros(['400'])


def recarregar():
    """Recarregar no meio da digitação e cancelar a edição de uma antiga."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s)
        t.clicar('#linha .pt')                  # a mais antiga
        t.clicar('[data-editar]')
        t.digitar(ci='70,5')
        t.pg.reload()
        t.pg.wait_for_selector('#fAv')
        assert t.pg.input_value('#f_ci') == '70,5' and t.pg.is_disabled('#f_data')
        t.clicar('[data-cancelar]')
        t.pg.reload()
        t.pg.wait_for_selector('.abas')
        assert not t.pg.locator('#fAv').count()
        t.clicar('#linha .pt')
        t.clicar('[data-editar]')
        t.clicar('[data-cancelar]')
        assert t.js("document.querySelector('#linha .pt').classList.contains('on')"), 'saiu da avaliação que estava aberta'
        t.sem_erros()


def sem3d():
    """Aparelho sem WebGL: lista, formulário e gráficos continuam."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s, abrir=False)
        t.pg.add_init_script("HTMLCanvasElement.prototype.getContext=(g=>function(t){return /webgl/.test(t)?null:g.apply(this,arguments)})(HTMLCanvasElement.prototype.getContext)")
        t.abrir()
        assert 'não abriu o 3D' in t.texto('#carrega')
        for sel in ('[data-ang="0"]', '#btShare', '#btAp', '[data-aba=comp]', '[data-aba=evo]', '#btComp', '#btComp', '#tocar', '[data-aba=medidas]'):
            t.clicar(sel)
        t.nova(peso='61')
        t.salvar()
        assert t.pontos() == 3
        t.sem_erros(['THREE.WebGLRenderer', 'WebGL'])


def perde_contexto():
    """O sistema descarta o 3D (app em segundo plano) e devolve depois."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s)
        t.corpo_pronto()
        t.clicar('#btPausa')
        t.clicar('[data-ang="0"]')
        t.pg.wait_for_timeout(2500)
        media = """(()=>{const c=document.querySelector('.palco canvas'),x=document.createElement('canvas');x.width=x.height=60;
            const g=x.getContext('2d');g.drawImage(c,0,0,60,60);const d=g.getImageData(0,0,60,60).data;let s=0,n=0;
            for(let i=0;i<d.length;i+=4)if(d[i+3]>200){s+=d[i]+d[i+1]+d[i+2];n++}return n?s/n/3:0})()"""
        antes = t.js(media)
        t.js("window._x=document.querySelector('.palco canvas').getContext('webgl2').getExtension('WEBGL_lose_context');_x.loseContext()")
        t.pg.wait_for_timeout(400)
        t.js('_x.restoreContext()')
        t.pg.wait_for_timeout(2500)
        depois = t.js(media)
        assert antes > 20 and abs(depois - antes) < 8, f'brilho {antes:.0f} -> {depois:.0f}'
        t.sem_erros(['Context Lost', 'Context Restored'])


def muitas():
    """300 avaliações: linha do tempo no fim, gráfico legível, sem estourar."""
    with Sessao('cel', preparar=preparar(300, passo=12)) as s:
        t = Tela(s)
        t.corpo_pronto()
        assert t.pontos() == 300
        assert t.js("(()=>{const a=document.querySelector('#linha .on').getBoundingClientRect(),l=document.querySelector('#linha').getBoundingClientRect();return a.left>=l.left-1&&a.right<=l.right+1})()"), 'a atual não aparece'
        t.clicar('[data-aba=evo]')
        sobre = t.js("""(()=>{const r=[...document.querySelectorAll('.graf .vl')].map(e=>e.getBoundingClientRect());
            let n=0;r.forEach((a,i)=>r.forEach((b,j)=>{if(j>i&&a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom)n++}));return [r.length,n]})()""")
        assert sobre[0] >= 3 and sobre[1] == 0, f'textos sobrepostos no gráfico: {sobre}'
        assert s.largura(t.pg) <= 390
        t.sem_erros()


def metodos_de_gordura():
    """Dobras em uma avaliação e não na outra: a evolução não mistura métodos."""
    dobras = dict(dobra_triceps_mm=14, dobra_suprailiaca_mm=13, dobra_coxa_mm=21)
    with Sessao('cel', preparar=preparar(4, extras=lambda i: dobras if i >= 2 else {})) as s:
        t = Tela(s)
        t.clicar('[data-aba=evo]')
        t.clicar('[data-met=gord]')
        assert t.pg.locator('.graf .pg').count() == 2 and '2 avaliações ficaram de fora' in t.texto('#painel')
        t.clicar('[data-met=peso]')
        assert t.pg.locator('.graf .pg').count() == 4
        t.sem_erros()


def menor_de_idade():
    """Menor de 18: roupa esportiva, sem poses e sem faixas de adulto."""
    with Sessao('cel', preparar=preparar(nascimento=date(HOJE.year - 14, 1, 1))) as s:
        t = Tela(s, abrir=False)
        t.pg.goto(s.url('/aluno/dashboard'))
        t.abrir()
        t.corpo_pronto()
        assert not t.pg.locator('[data-pose]').count() and not t.pg.locator('[data-ap=modo]').count()
        t.clicar('[data-aba=comp]')
        assert 'não é calculado para menores' in t.texto('#painel') and not t.pg.locator('#painel .chip').count()
        t.sem_erros()


def preferencia_estranha():
    """Aparência guardada corrompida ou de quando o perfil tinha outro gênero."""
    for guardado in ('{"ap":{"modo":2,"estilo":9,"pele":-1,"tec":"x","cab":99}}', 'null', '{oi', '[]', '{"ap":7,"metrica":"zzz"}'):
        with Sessao('cel', preparar=preparar(genero='M')) as s:
            t = Tela(s, abrir=False)
            uid = t.js("document.querySelector('meta[name=fitlog-user-id]').content")
            t.js(f"localStorage.setItem('fitlog:avaliacao3d:{uid}', {guardado!r})")
            t.abrir()
            t.corpo_pronto()
            t.clicar('#btAp')
            t.clicar('[data-ap=modo][data-i="0"]')
            t.clicar('[data-aba=evo]')
            t.sem_erros()


def aparencia():
    """A aparência escolhida fica na conta: vale em outro aparelho, e volta se o envio falhar."""
    escolhida = "document.querySelector('[data-ap=pele][aria-pressed=true]').dataset.i"
    with Sessao('cel', preparar=preparar()) as s:
        a, b = Tela(s), Tela(s, abrir=False)
        a.clicar('[data-ap=pele][data-i="4"]')
        a.pg.wait_for_timeout(1300)
        b.abrir()
        assert b.js(escolhida) == '4'
        b.pg.route('**/aparencia', lambda r: r.abort())
        b.clicar('[data-ap=pele][data-i="2"]')
        b.pg.wait_for_timeout(1300)
        b.pg.unroute('**/aparencia')
        b.abrir()                                # reenvia o que ficou pendente
        assert b.js(escolhida) == '2'
        b.pg.wait_for_timeout(1300)
        a.abrir()
        assert a.js(escolhida) == '2'
        a.sem_erros()
        b.sem_erros(['ERR_FAILED', 'Failed to load resource'])


def larguras():
    """Nenhuma rolagem lateral, do celular pequeno ao monitor."""
    with Sessao('desk', preparar=preparar(3)) as s:
        t = Tela(s)
        for w, h in ((320, 568), (360, 740), (390, 844), (768, 1024), (992, 700), (1200, 800), (1920, 1080)):
            t.pg.set_viewport_size({'width': w, 'height': h})
            for passo in ('[data-aba=medidas]', '[data-aba=comp]', '[data-aba=evo]', '#btComp', '#btComp', '[data-nova]', '[data-cancelar]'):
                if passo == '[data-nova]':
                    t.clicar('[data-aba=medidas]')
                t.clicar(passo)
                t.pg.wait_for_timeout(80)
                larg = s.largura(t.pg)
                assert larg <= w, f'{w}px em {passo}: {larg}px'
        t.sem_erros()


def _macaco(cliques, semente):
    r = random.Random(semente)
    with Sessao('cel', preparar=preparar(4)) as s:
        t = Tela(s, movimento=True)
        t.corpo_pronto()
        for _ in range(cliques):
            n = t.js("window._b=[...document.querySelectorAll('#avf button, #avf .pg, #avf select, #avf input')].filter(e=>e.id!=='btShare'&&!e.disabled&&e.offsetParent!==null||e.classList.contains('pg'));_b.length")
            i, v = r.randrange(n), r.choice(['', '6', '61,5', '164', '615', 'x', '2026-01-10', '9999', '70'])
            t.pg.evaluate("""([i, v]) => { const e = _b[i];
                if (e.tagName === 'INPUT') { e.focus(); e.value = v; e.dispatchEvent(new Event(e.type === 'date' ? 'change' : 'input', { bubbles: true })); }
                else if (e.tagName === 'SELECT') { e.selectedIndex = Math.floor(Math.random() * e.options.length); e.dispatchEvent(new Event('change', { bubbles: true })); }
                else e.dispatchEvent(new MouseEvent('click', { bubbles: true })); }""", [i, v])
            if r.random() < .3:
                t.pg.wait_for_timeout(r.randrange(400))
        t.pg.wait_for_timeout(800)
        t.sem_erros(['409', '404'])
        assert t.pg.locator('#painel > *').count()


def macaco_a():
    """Cliques e digitação aleatórios, primeira metade: nenhum erro de JavaScript."""
    _macaco(250, semente=5)


def macaco_b():
    """Cliques e digitação aleatórios, segunda metade: nenhum erro de JavaScript."""
    _macaco(250, semente=6)


def compartilhar():
    """Compartilhar: a arte sai com o corpo e as medidas nos três temas, sozinha e no Comparar."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s)
        t.corpo_pronto()
        for comparar in (False, True):
            if comparar:
                t.clicar('#btComp')
                t.pg.wait_for_timeout(1500)
            t.clicar('#btShare')
            t.pg.wait_for_selector('#fitlogShareModal.show')
            for tema in ('claro', 'tech', 'rock'):
                quadro = f'document.querySelector(\'.fl-share-slide[data-tema="{tema}"]:not([data-copia]) iframe\').contentDocument'
                t.esperar(f"{quadro} && {quadro}.querySelector('.av-corpo img') && {quadro}.querySelector('.av-corpo img').naturalWidth > 0", 40)
                t.esperar(f"{quadro}.fonts.status === 'loaded'", 40)   # medir antes da fonte carregar dá corte falso
                texto = t.js(f"{quadro}.querySelector('.arte').innerText")
                assert 'Cintura' in texto and '67,5' in texto, texto
                assert ('Antes e depois' in texto) == comparar and ('−0,5' in texto) == comparar, texto
                corte = t.js(f"[...{quadro}.querySelectorAll('.av-linha,.av-linha b')].filter(e=>e.getBoundingClientRect().bottom>e.closest('.av-medidas').getBoundingClientRect().bottom+1||e.scrollWidth>e.clientWidth+1||e.scrollHeight>e.clientHeight+3).map(e=>[e.className||e.tagName,e.innerText,e.scrollWidth,e.clientWidth,e.scrollHeight,e.clientHeight].join(' '))")
                assert not corte, f'{tema}: texto cortado: {corte}'
            t.esperar("!document.getElementById('fitlogShareBaixar').disabled", 60)
            t.js("bootstrap.Modal.getInstance(document.getElementById('fitlogShareModal')).hide()")
            t.pg.wait_for_timeout(600)
        t.clicar('#btComp')
        t.clicar('[data-nova]')
        assert not t.pg.locator('#btShare').is_visible(), 'compartilhar no meio da digitação'
        t.sem_erros()


def seios():
    """P, M e G: muda o corpo, vale na conta e aparece junto do Tórax só para mulher adulta."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s)
        t.corpo_pronto()
        t.clicar('[data-nova]')
        assert t.js("document.querySelector('.seios [aria-pressed=true]').textContent") == 'M'
        with t.pg.expect_response('**/avaliacao-fisica/aparencia') as r:
            t.clicar('.seios [data-i="2"]')
        assert r.value.ok and r.value.json()['aparencia']['seios'] == 2
        assert t.js("document.querySelector('.seios [aria-pressed=true]').textContent") == 'G'
        assert t.js("document.querySelector('#fAv') !== null"), 'fechou o formulário'
        t.abrir()
        t.corpo_pronto()
        t.clicar('#btAp')
        assert t.js("document.querySelector('#aparencia [data-ap=seios][aria-pressed=true]').textContent") == 'G'
        assert t.js("[...document.querySelectorAll('#aparencia [data-ap=modo]')].map(b=>b.textContent).join()") == 'Biquíni,Conjunto 1,Conjunto 2'
        t.sem_erros()
    with Sessao('cel', preparar=preparar(genero='M')) as s:
        t = Tela(s)
        assert not t.js("document.querySelectorAll('[data-ap=seios]').length")


def nomes():
    """Celular: tocar no nome da medida, dentro do quadro, mostra o valor no corpo; some no Comparar e no formulário."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s)
        t.corpo_pronto()
        assert t.js("[...document.querySelectorAll('#nomes button')].map(b=>b.textContent).join()") == \
            'Tórax,Cintura,Abdômen,Quadril,Coxa,Panturrilha,Braço,Antebraço'
        for chave, valor in (('qd', '95 cm'), ('br', '26,5 cm'), ('ci', '67,5 cm')):
            t.clicar(f'#nomes [data-m={chave}]')
            # espera o quadro novo ser desenhado (sem GPU pode passar de 1 s)
            t.esperar(f"document.querySelector('.rval')&&document.querySelector('.rval').innerText.trim()==='{valor}'", 20)
            t.esperar("""(()=>{const p=document.querySelector('.palco').getBoundingClientRect(),r=document.querySelector('.rval').getBoundingClientRect(),
                n=Math.min(...[...document.querySelectorAll('#nomes button')].map(b=>b.getBoundingClientRect().left));
                return r.left>=p.left&&r.right<n})()""", 20)
        t.clicar('#btComp')
        t.pg.wait_for_selector('#nomes', state='hidden')
        t.clicar('#btComp')
        t.pg.wait_for_selector('#nomes', state='visible')
        t.clicar('[data-nova]')
        t.pg.wait_for_selector('#nomes', state='hidden')
        t.sem_erros()
    with Sessao('desk', preparar=preparar()) as s:
        assert not Tela(s).pg.locator('#nomes').is_visible()


def macarena():
    """Dança: começa só quando escolhida, mexe o corpo, para no Pausar, e os nomes das poses seguem o gênero."""
    with Sessao('cel', preparar=preparar()) as s:
        t = Tela(s, movimento=True)
        t.corpo_pronto()
        nomes_f = t.js("[...document.querySelectorAll('[data-pose]')].map(b=>b.textContent).join()")
        assert nomes_f == 'Automática,Natural,Descontraída,Mãos na cintura,Perfil,Costas,Força,Macarena', nomes_f
        t.clicar('[data-pose=macarena]')
        assert t.js("document.querySelector('[data-pose=macarena]').getAttribute('aria-pressed')") == 'true'
        quadro = "document.querySelector('.palco canvas').toDataURL('image/jpeg',.5)"
        t.pg.wait_for_timeout(4000)
        fotos = set()
        for _ in range(4):
            fotos.add(t.js(quadro))
            t.pg.wait_for_timeout(900)
        assert len(fotos) == 4, 'a dança não mexe'
        t.clicar('#btShare')   # a arte sai com o corpo de frente, sem parar a dança
        t.pg.wait_for_selector('#fitlogShareModal.show')
        t.pg.keyboard.press('Escape')
        t.pg.wait_for_selector('#fitlogShareModal', state='hidden')
        t.clicar('#btPausa')
        t.pg.wait_for_timeout(600)
        parado = t.js(quadro)
        t.pg.wait_for_timeout(900)
        assert t.js(quadro) == parado, 'Pausar não parou a dança'
        t.clicar('#btComp')
        t.clicar('[data-pose=macarena]')
        t.pg.wait_for_timeout(2500)
        t.clicar('#btComp')
        t.clicar('[data-pose=natural]')
        t.sem_erros()


SITUACOES = [digitacao, mesma_data, dois_aparelhos, rede, sessao_expirada, recarregar, sem3d, perde_contexto, muitas,
             metodos_de_gordura, menor_de_idade, preferencia_estranha, aparencia, larguras,
             compartilhar, seios, nomes, macarena, macaco_a, macaco_b]
# As mais demoradas (3 a 12 min os 500 cliques, conforme a máquina): cada uma
# tem o seu job no CI ("toques"), fora do --parte.
EM_JOB_PROPRIO = [macaco_a, macaco_b]


def main():
    pedidas, lista = sys.argv[1:], SITUACOES
    if pedidas[:1] == ['--parte']:
        i, n = map(int, pedidas[1].split('/'))
        pedidas, lista = [], [f for f in SITUACOES if f not in EM_JOB_PROPRIO][i::n]
    falhas = 0
    for f in lista:
        if pedidas and f.__name__ not in pedidas:
            continue
        # Navegador sem GPU em máquina compartilhada oscila: quem falha roda
        # de novo. Só reprova o que falha nas duas; a primeira vira aviso no
        # CI (::warning/::error aparecem no resumo da execução, sem abrir o log).
        for vez in (1, 2):
            try:
                f()
                print(f'ok     {f.__name__}: {f.__doc__}', flush=True)
                break
            except Exception as e:
                motivo = f'{type(e).__name__}: {str(e)[:600]}'
                print(f'FALHA  {f.__name__} ({vez}a vez): {f.__doc__}\n       {motivo}', flush=True)
                if os.environ.get('GITHUB_ACTIONS'):
                    print(f"::{'warning' if vez == 1 else 'error'} title={f.__name__}::" + motivo.replace('%', '%25').replace('\n', '%0A'), flush=True)
                if not isinstance(e, AssertionError):
                    traceback.print_exc(limit=-3)
        else:
            falhas += 1
    print(f'\n{falhas} falha(s)')
    sys.exit(1 if falhas else 0)


if __name__ == '__main__':
    main()

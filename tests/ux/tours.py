"""Tutoriais (tours) num navegador de verdade: cada passo aponta para algo que
está na tela, o balão cabe nela e os passos esperados aparecem.

Uso:
    python -m tests.ux.tours                 # todas
    python -m tests.ux.tours menu_professor

Mudou uma tela e um passo sumiu? Acerte o tour em static/js/*-tour.js. A
conferência rápida, sem navegador, é tests/unit/test_tours_seletores.py.
"""
import sys
import traceback
from datetime import date, timedelta

from tests.ux.harness import Sessao
from utils.format_utils import _agora_brasil

HOJE = _agora_brasil().date()

# A Sessao diz que todo tutorial já foi visto; isto volta à leitura real do aparelho.
LEITURA_REAL = ("Storage.prototype.getItem = function (k) {"
                " return Object.prototype.hasOwnProperty.call(this, k) ? this[k] : null; };")

MEDIR = """() => {
    const p = document.querySelector('.driver-popover'), a = document.querySelector('.driver-active-element');
    if (!p || !a) return null;
    const r = p.getBoundingClientRect(), t = a.getBoundingClientRect(), W = innerWidth, H = innerHeight;
    // A barra de baixo tapa o que está atrás dela.
    const nav = document.querySelector('.bottom-nav');
    const base = nav && nav.offsetHeight && !nav.contains(a) && !a.contains(nav) && !a.closest('.modo-treino-overlay')
        ? nav.getBoundingClientRect().top : H;
    const vis = Math.max(0, Math.min(t.right, W) - Math.max(t.left, 0)) * Math.max(0, Math.min(t.bottom, base) - Math.max(t.top, 0));
    return {titulo: p.querySelector('.driver-popover-title').innerText.trim(),
            passo: p.querySelector('.driver-popover-progress-text').innerText,
            alvo: a.innerText.replace(/\\s+/g, ' ').trim(),
            cobre: Math.max(0, Math.min(r.right, t.right) - Math.max(r.left, t.left)) *
                Math.max(0, Math.min(r.bottom, t.bottom) - Math.max(r.top, t.top)) / (t.width * t.height || 1),
            fora: r.left < -1 || r.top < -1 || r.right > W + 1 || r.bottom > H + 1,
            visivel: vis / (t.width * t.height || 1)};
}"""


def percorrer(pg, botao='[data-tour-pagina]'):
    """Abre o tutorial, passa por todos os passos e devolve [(título, texto do alvo)]."""
    pg.wait_for_timeout(1200)
    pg.evaluate('s => document.querySelector(s).click()', botao)
    pg.wait_for_selector('.driver-popover', timeout=5000)
    passos = []
    for _ in range(30):
        pg.wait_for_timeout(600)
        m = pg.evaluate(MEDIR)
        assert m, f'o tutorial fechou sozinho depois de {passos}'
        assert not m['fora'], f"balão fora da tela em \"{m['titulo']}\""
        assert m['visivel'] > .8, f"\"{m['titulo']}\" aponta para algo fora da tela"
        assert m['cobre'] < .3, f"o balão cobre o que \"{m['titulo']}\" mostra"
        passos.append((m['titulo'], m['alvo']))
        atual, total = m['passo'].split(' de ')
        pg.click('.driver-popover-next-btn')
        if atual == total:
            break
    pg.wait_for_timeout(300)
    assert not pg.locator('.driver-popover').count(), 'o tutorial não fechou no Concluir'
    assert not pg._erros, pg._erros
    return passos


def titulos(pg, botao='[data-tour-pagina]'):
    return [t for t, _ in percorrer(pg, botao)]


def exigir(lista, *esperados):
    faltam = [e for e in esperados if e not in lista]
    assert not faltam, f'faltam {faltam} em {lista}'


def _trial(db, m):
    from services.billing_service import BillingService
    BillingService.iniciar_trial(m.User.query.filter_by(username='prof').one())


def _ids(s):
    with s.app.app_context():
        import models as m
        ana = m.User.query.filter_by(username='ana').one().id
        ativa = m.VersaoGlobal.query.filter_by(user_id=ana, data_fim=None).one().id
        return ana, ativa


def menu_aluno():
    """menu: cada atalho do aluno, no celular e no computador"""
    for cen in ('cel', 'desk'):
        with Sessao(cen) as s:
            pg = s.entrar('ana')
            pg.goto(s.url('/'))
            passos = dict(percorrer(pg))
            for rotulo in ('Início', 'Calendário', 'Estatísticas'):
                assert passos.get(rotulo) == rotulo, (cen, rotulo, passos)


def menu_professor():
    """menu do professor: no celular, Painel é Painel (já apontou "Início" para ele)"""
    for cen, esperados in (('cel', {'Painel': 'Painel', 'Seus alunos': 'Alunos', 'Meu treino': 'Meu treino'}),
                           ('desk', {'Painel': 'Painel', 'Seus alunos': 'Meus Alunos', 'Início': 'Início'})):
        with Sessao(cen) as s:
            pg = s.entrar('prof')
            pg.goto(s.url('/'))
            passos = dict(percorrer(pg))
            for titulo, alvo in esperados.items():
                assert passos.get(titulo, '').startswith(alvo), (cen, titulo, passos)


def telas_do_aluno():
    """Início, Estatísticas, Calendário, ficha e registro"""
    with Sessao('cel') as s:
        _, ativa = _ids(s)
        pg = s.entrar('ana')
        pg.goto(s.url('/aluno/dashboard'))
        exigir(titulos(pg), 'O que treinar hoje', 'Esta semana', 'Peso de hoje', 'Avaliação física', 'Últimos treinos')
        pg.goto(s.url('/aluno/estatisticas'))
        exigir(titulos(pg), 'Mapa muscular', 'Volume por músculo', 'Evolução do volume', 'Peso corporal')
        pg.goto(s.url('/calendar/calendario'))
        pg.wait_for_selector('#evolucaoWrap[data-carregado="1"]', timeout=8000)
        exigir(titulos(pg), 'Resumo do mês', 'Mudar de mês', 'Evolução')
        pg.goto(s.url(f'/aluno/versao/{ativa}'))
        exigir(titulos(pg), 'Editar o treino', 'Trocar de ficha', 'Finalizar a ficha')
        pg.goto(s.url('/registrar/registrar-treino'))
        exigir(titulos(pg, '#btnTourRegistrarInicio'), 'Data do treino', 'Escolha o treino')


def celular_pequeno():
    """360x640: o alvo não fica atrás da barra de baixo"""
    with Sessao('cel', preparar=_trial) as s:
        ana, ativa = _ids(s)
        for quem, caminhos in (('ana', ('/aluno/dashboard', '/aluno/estatisticas', f'/aluno/versao/{ativa}',
                                        '/aluno/cadastrar-treinos?trocar=1')),
                               ('prof', ('/professor/dashboard', '/professor/alunos', f'/professor/aluno/{ana}'))):
            pg = s.entrar(quem)
            pg.set_viewport_size({'width': 360, 'height': 640})
            for c in caminhos:
                pg.goto(s.url(c))
                assert len(titulos(pg)) >= 5, c


def telas_do_professor():
    """painel, alunos, página e estatísticas do aluno"""
    with Sessao('cel', preparar=_trial) as s:
        ana, _ = _ids(s)
        pg = s.entrar('prof')
        pg.goto(s.url('/professor/dashboard'))
        exigir(titulos(pg), 'Indicadores', 'O que precisa da sua atenção', 'Ações rápidas')
        pg.goto(s.url('/professor/alunos'))
        exigir(titulos(pg), 'Seus alunos', 'Ficha para vários', 'Solicitações')
        pg.goto(s.url(f'/professor/aluno/{ana}'))
        exigir(titulos(pg), 'Fichas de treino', 'Estatísticas', 'Peso', 'Avaliação Física', 'Calendário')
        pg.goto(s.url(f'/professor/aluno/{ana}/estatisticas'))
        lista = titulos(pg)
        exigir(lista, 'Mapa muscular', 'Desempenho por treino', 'Peso corporal')
        assert 'Compartilhar' not in lista


def troca_de_ficha():
    """trocar, desfazer a troca, voltar e ficha vazia têm o seu passo"""
    with Sessao('cel') as s:
        ana, ativa = _ids(s)
        pg = s.entrar('ana')
        pg.goto(s.url('/aluno/cadastrar-treinos?trocar=1'))
        exigir(titulos(pg), 'Trocar de ficha')
        with s.app.app_context():
            import models as m
            velha = m.db.session.get(m.VersaoGlobal, ativa)
            velha.data_fim = HOJE
            nova = m.VersaoGlobal(user_id=ana, numero_versao=velha.numero_versao + 1, descricao='Nova',
                                  data_inicio=HOJE, substituiu_id=velha.id)
            m.db.session.add(nova)
            m.db.session.commit()
            nova_id = nova.id
        pg.goto(s.url(f'/aluno/versao/{nova_id}'))
        exigir(titulos(pg), 'Desfazer a troca', 'Trocar de ficha', 'Excluir ficha vazia', 'Adicionar treino')
        with s.app.app_context():
            m.db.session.delete(m.db.session.get(m.VersaoGlobal, nova_id))
            m.db.session.commit()
        pg.goto(s.url('/aluno/cadastrar-treinos'))
        exigir(titulos(pg), 'Mudou de ideia?')


def _avaliacoes(quantas, nascimento=date(1994, 3, 2)):
    from tests.ux.avaliacao_fisica import preparar
    return preparar(quantas, nascimento=nascimento)


def _abrir_avaliacao(s, tamanho=None):
    pg = s.entrar('ana')
    pg.emulate_media(reduced_motion='reduce')
    if tamanho:
        pg.set_viewport_size(tamanho)
    pg.goto(s.url('/aluno/avaliacao-fisica'))
    pg.wait_for_selector('#painel > *')
    return pg


def avaliacao_fisica():
    """Avaliação Física: tela, formulário, sem avaliação, uma só e menor de 18"""
    pequeno = {'width': 360, 'height': 640}
    for cen, tamanho in (('cel', None), ('cel', pequeno), ('desk', None)):
        with Sessao(cen, preparar=_avaliacoes(3)) as s:
            pg = _abrir_avaliacao(s, tamanho)
            pg.wait_for_selector('#carrega', state='detached', timeout=60000)
            exigir(titulos(pg), 'O seu corpo em 3D', 'Onde passa cada medida', 'Aparência', 'Poses', 'Linha do tempo',
                   'Comparar', 'Compartilhar', 'Números', 'Nova avaliação')
            pg.eval_on_selector('#painel [data-nova]', 'e => e.click()')
            pg.wait_for_selector('#fAv')
            exigir(titulos(pg), 'Peso e altura', 'Como medir', 'Só as que quiser', 'Dobras cutâneas', 'Salvar')
            assert pg.locator('#fAv').count(), 'o tutorial fechou o formulário'
    with Sessao('cel', preparar=_avaliacoes(1, date(HOJE.year - 15, 1, 1))) as s:
        pg = _abrir_avaliacao(s)
        pg.wait_for_selector('#carrega', state='detached', timeout=60000)
        lista = titulos(pg)
        exigir(lista, 'Aparência', 'Linha do tempo')
        assert not {'Comparar', 'Compartilhar', 'Poses'} & set(lista), lista
    with Sessao('cel', preparar=_avaliacoes(0)) as s:
        pg = _abrir_avaliacao(s)
        assert titulos(pg) == ['Comece por aqui']
        pg.context.add_init_script(LEITURA_REAL)
        pg.goto(s.url('/aluno/avaliacao-fisica'))
        pg.wait_for_timeout(2500)
        assert not pg.locator('.driver-popover').count(), 'abriu sozinho sem ter o que mostrar'
        pg.eval_on_selector('#painel [data-nova]', 'e => e.click()')
        pg.fill('#f_peso', '62')
        pg.fill('#f_alt', '164')
        pg.wait_for_timeout(500)
        # quem autorizou antes responde primeiro se o professor pode ver
        pg.eval_on_selector('#btSalvar', 'e => e.click()')
        pg.wait_for_selector('#carrega', state='detached', timeout=60000)
        pg.wait_for_timeout(2500)
        assert pg.locator('#avfPergunta').count() and not pg.locator('.driver-popover').count(), 'abriu por cima da pergunta'
        pg.eval_on_selector('#avfPergunta [name=permitir][value="1"]', 'e => e.click()')
        pg.wait_for_selector('.driver-popover', timeout=30000)   # respondeu: mostra a tela
        assert not pg.locator('#avfPergunta').count()


def professor_ve_a_avaliacao():
    """professor: a avaliação do aluno é só leitura e tem o seu tutorial"""
    def pronto(db, m):
        _avaliacoes(3)(db, m)
        from services.avaliacao_fisica_service import AvaliacaoFisicaService
        AvaliacaoFisicaService.permitir_professor(m.User.query.filter_by(username='ana').one().id, True, 'teste')
    for cen in ('cel', 'desk'):
        with Sessao(cen, preparar=pronto) as s:
            ana, _ = _ids(s)
            pg = s.entrar('prof')
            pg.goto(s.url(f'/professor/aluno/{ana}/avaliacao-fisica'))
            pg.wait_for_selector('#carrega', state='detached', timeout=60000)
            for sel in ('[data-nova]', '[data-editar]', '[data-excluir]', '#btAp', '#btShare', '.rolo'):
                assert not pg.locator(sel).locator('visible=true').count(), sel
            pg.eval_on_selector('#btComp', 'e => e.click()')
            pg.wait_for_selector('#compSel select')
            pg.eval_on_selector('#btComp', 'e => e.click()')
            for aba in ('comp', 'evo', 'medidas'):
                pg.eval_on_selector(f'[data-aba={aba}]', 'e => e.click()')
            lista = titulos(pg)
            exigir(lista, 'O corpo do aluno em 3D', 'Onde passa cada medida', 'Comparar', 'Números')
            assert not {'Aparência', 'Poses', 'Compartilhar', 'Nova avaliação'} & set(lista), lista


def abre_sozinho():
    """abre só uma vez, e nunca por cima de uma janela aberta"""
    with Sessao('cel') as s:
        ana, _ = _ids(s)
        with s.app.app_context():
            import models as m
            dia = max(r.data_registro for r in m.RegistroTreino.query.filter_by(user_id=ana)).date()
            assert dia > HOJE - timedelta(days=30)
        pg = s.entrar('ana')
        pg.context.add_init_script(
            LEITURA_REAL + f"localStorage.setItem('fitlog:tour:calendario:v1:{ana}:detalhes', '1');")
        pg.goto(s.url(f'/calendar/calendario?data={dia}'))
        pg.wait_for_selector('#eventoModal.show', timeout=8000)
        pg.wait_for_timeout(4000)
        assert not pg.locator('.driver-popover').count(), 'tutorial da página por cima da janela do dia'
        pg.goto(s.url('/aluno/dashboard'))
        pg.wait_for_selector('.driver-popover', timeout=8000)
        assert pg.get_attribute('.driver-popover-close-btn', 'aria-label') == 'Fechar tutorial'
        # Fechado assim que aparece, no meio da animação: conta como visto e o
        # "?" continua abrindo.
        pg.click('.driver-popover-close-btn')
        pg.wait_for_timeout(400)
        exigir(titulos(pg), 'O que treinar hoje')
        pg.goto(s.url('/aluno/dashboard'))
        pg.wait_for_timeout(3000)
        assert not pg.locator('.driver-popover').count(), 'abriu de novo para quem já viu'


SITUACOES = [menu_aluno, menu_professor, telas_do_aluno, celular_pequeno, telas_do_professor,
             troca_de_ficha, avaliacao_fisica,
             professor_ve_a_avaliacao, abre_sozinho]


def main():
    falhas = 0
    for f in SITUACOES:
        if sys.argv[1:] and f.__name__ not in sys.argv[1:]:
            continue
        try:
            f()
            print(f'ok     {f.__name__}: {f.__doc__}', flush=True)
        except Exception as e:
            falhas += 1
            print(f'FALHA  {f.__name__}: {f.__doc__}\n       {type(e).__name__}: {str(e)[:600]}', flush=True)
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=-3)
    print(f'\n{falhas} falha(s)')
    sys.exit(1 if falhas else 0)


if __name__ == '__main__':
    main()

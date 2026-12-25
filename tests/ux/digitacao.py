"""Avisos de valor digitado errado num navegador de verdade: meta da ficha,
peso corporal, e-mail e preço dos planos.

Uso:
    python -m tests.ux.digitacao          # todas
    python -m tests.ux.digitacao peso

As regras do servidor ficam em
tests/integration/test_routes/test_valores_digitados.py.
"""
from datetime import timedelta

from tests.ux import avaliacao_fisica as rodador
from tests.ux.harness import Sessao
from utils.format_utils import data_atual


def _envios(pg, trecho):
    lista = []
    pg.on('request', lambda r: lista.append(r) if r.method == 'POST' and trecho in r.url else None)
    return lista


def meta_da_ficha():
    """Meta fora do limite, mesmo num card fechado: diz qual exercício (antes o botão não fazia nada); 14,3 kg salva"""
    with Sessao('cel') as s:
        with s.app.app_context():
            import models as m
            uid = m.User.query.filter_by(username='dani').one().id
            vid = m.VersaoGlobal.query.filter_by(user_id=uid, data_fim=None).one().id
        pg = s.entrar('dani')
        envios = _envios(pg, '/treino/')
        pg.goto(s.url(f'/aluno/versao/{vid}'))
        pg.locator('.ct-btn-editar-exercicios').first.click()
        pg.wait_for_selector('.etv-meta-carga', state='attached')
        pg.wait_for_timeout(800)
        card = pg.locator('.etv-card:has(.etv-meta-carga)').first
        abrir, salvar = card.locator('.etv-obs-toggle'), pg.locator('.etv-btn-save:visible').first
        for campo, valor in (('.etv-meta-reps', '150'), ('.etv-meta-reps', '10.5'), ('.etv-meta-carga', '5000')):
            if not card.locator(campo).is_visible():
                abrir.click()
            antes = card.locator(campo).input_value()
            card.locator(campo).fill(valor)
            abrir.click()   # fecha o card
            salvar.click()
            pg.wait_for_function("v => [...document.querySelectorAll('.toast-notification')].some(t => t.innerText.includes(v))", arg=valor.replace('.', ','))
            assert not envios and card.locator(campo).is_visible(), campo
            card.locator(campo).fill(antes)
        card.locator('.etv-meta-carga').fill('14.3')
        with pg.expect_navigation():
            salvar.click()
        with s.app.app_context():
            t = m.TreinoVersao.query.filter_by(versao_id=vid, codigo='A').one()
            assert float(sorted(t.exercicios, key=lambda e: e.ordem)[0].meta_carga) == 14.3
        assert not s.erros(pg), s.erros(pg)


def peso():
    """Peso longe do último pede mais um toque; perto dele, salva direto (Início e Estatísticas)"""
    def preparar(db, m):
        uid = m.User.query.filter_by(username='ana').one().id
        db.session.add(m.PesoCorporal(usuario_id=uid, data=data_atual() - timedelta(days=3), peso_kg=80, origem='manual'))
        m.User.query.filter_by(username='ana').one().peso_kg = 80
    for tela, campo, salvar, erro, abrir in (
            ('/aluno/dashboard', '#iniPesoValor', '#iniPesoSalvar', '#iniPesoErro', '#iniPesoBtn'),
            ('/aluno/estatisticas', '#pesoFormValor', '#pesoFormSalvar', '#pesoFormErro', '#pesoBtnNovo')):
        with Sessao('cel', preparar=preparar) as s:
            pg = s.entrar('ana')
            envios = _envios(pg, '/api/pesagens')
            pg.goto(s.url(tela))
            pg.wait_for_timeout(1500)
            pg.locator(abrir).click()
            pg.wait_for_timeout(500)
            for valor in ('90', '70,5'):
                pg.fill(campo, valor)
                pg.click(salvar)
                pg.wait_for_timeout(300)
                assert 'Bem diferente do último (80,000 kg' in s.texto(pg, erro) and not envios, (tela, valor)
            pg.fill(campo, '805')
            pg.click(salvar)
            assert '30 e 300' in s.texto(pg, erro) and not envios
            pg.fill(campo, '90')
            pg.click(salvar)
            pg.wait_for_timeout(200)
            assert not envios
            pg.click(salvar)   # confirma com o segundo toque
            pg.wait_for_timeout(900)
            assert len(envios) == 1 and envios[0].post_data_json['peso_kg'] == 90, (tela, s.texto(pg, erro))
            assert not s.erros(pg), s.erros(pg)
        with Sessao('cel', preparar=preparar) as s:
            pg = s.entrar('ana')
            envios = _envios(pg, '/api/pesagens')
            pg.goto(s.url(tela))
            pg.wait_for_timeout(1500)
            pg.locator(abrir).click()
            pg.wait_for_timeout(500)
            pg.fill(campo, '81,2')
            pg.click(salvar)
            pg.wait_for_timeout(900)
            assert len(envios) == 1, 'variação normal não pode perguntar'


def email():
    """Domínio quase certo ganha uma sugestão que corrige num toque; os que existem, não"""
    with Sessao('cel') as s:
        pg = s.navegador.new_context().new_page()
        pg.goto(s.url('/auth/register'))
        sugerir = "e => FitLogEmail.sugerir(e)"
        for errado, certo in {'ana@gmial.com': 'ana@gmail.com', 'ana@gmai.com': 'ana@gmail.com', 'ana@gmail.con': 'ana@gmail.com',
                              'ana@gmail.com.br': 'ana@gmail.com', 'Ana@Hotmial.com': 'ana@hotmail.com', 'ana@outlok.com': 'ana@outlook.com',
                              'ana@yaho.com.br': 'ana@yahoo.com.br', 'ana@uol.com.bt': 'ana@uol.com.br'}.items():
            assert pg.evaluate(sugerir, errado) == certo, (errado, pg.evaluate(sugerir, errado))
        for certo in ('ana@gmail.com', 'ana@ymail.com', 'ana@live.com.pt', 'ana@globo.com', 'ana@empresa.com.br', 'ana@usp.br',
                      'ana@academia.com', 'ana@proton.me', 'ana', '', 'ana@'):
            assert pg.evaluate(sugerir, certo) == '', certo
        pg.fill('#emailInput', 'ana@gmial.com')
        pg.locator('#regPassword').focus()
        pg.click('.fl-email-sugestao')
        assert pg.input_value('#emailInput') == 'ana@gmail.com' and not pg.locator('.fl-email-sugestao').is_visible()


def preco():
    """Preço muito diferente mostra antes e depois; sem a vírgula, o navegador nem envia"""
    with Sessao('desk') as s:
        pg = s.entrar('adm')
        envios = _envios(pg, 'telas-controladas')
        pg.goto(s.url('/admin/telas-controladas'))
        campo, salvar = pg.locator('#preco-professor_pro'), pg.locator('#formPrecos button[type=submit]')
        campo.fill('1090')
        salvar.click()
        pg.wait_for_timeout(400)
        assert not envios and not pg.locator('#flConfirmModal.show').count()
        campo.fill('109')
        salvar.click()
        pg.wait_for_selector('#flConfirmModal.show')
        assert 'de R$ 10,90 para R$ 109,00' in s.texto(pg, '#flConfirmText') and not envios
        pg.wait_for_timeout(500)
        with pg.expect_navigation():
            pg.click('#flConfirmBtnSim')
        assert len(envios) == 1 and pg.locator('#preco-professor_pro').input_value() == '109.00'
        assert not s.erros(pg), s.erros(pg)


SITUACOES = [meta_da_ficha, peso, email, preco]


if __name__ == '__main__':
    rodador.SITUACOES = SITUACOES
    rodador.main()

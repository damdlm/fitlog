"""Registrar e editar treino num navegador de verdade: erros de digitação,
toque duplo e o que fica gravado.

Uso:
    python -m tests.ux.registro_treino            # todas
    python -m tests.ux.registro_treino carga_quebrada

Mesmo molde de tests/ux/avaliacao_fisica.py. As regras do servidor ficam em
tests/integration/test_routes/test_registrar_treino_validacao.py.
"""
import sys
import traceback
from datetime import datetime, time, timedelta

from tests.ux.harness import Sessao
from utils.format_utils import _agora_brasil

HOJE = _agora_brasil().date()
MEIA_NOITE = datetime.combine(HOJE, time())


class Treino:
    """Treino A da Ana, sem nada registrado hoje."""

    def __init__(self, s, semear=None):
        self.s = s
        with s.app.app_context():
            import models as m
            uid = m.User.query.filter_by(username='ana').one().id
            versao = m.VersaoGlobal.query.filter_by(user_id=uid, numero_versao=2).one()
            tv = m.TreinoVersao.query.filter_by(versao_id=versao.id, codigo='A').one()
            itens = m.VersaoExercicio.query.filter_by(treino_versao_id=tv.id).order_by(m.VersaoExercicio.ordem).all()
            self.uid, self.vid, self.tid = uid, versao.id, tv.id
            self.ex = [i.exercicio_base_id for i in itens]
            for r in m.RegistroTreino.query.filter_by(user_id=uid, data_registro=MEIA_NOITE):
                m.db.session.delete(r)
            m.db.session.commit()
            if semear:
                semear(m, self)
                m.db.session.commit()
        self.pg = s.entrar('ana')
        self.envios = []
        self.pg.on('request', lambda r: self.envios.append(r.url)
                   if r.method == 'POST' and 'registrar-treino' in r.url else None)

    def iniciar(self):
        self.pg.goto(self.s.url(f'/registrar/registrar-treino?treino={self.tid}'))
        self.pg.click('#preInicioBtnPlay')
        self.pg.wait_for_timeout(600)
        return self

    def card(self, i=0):
        return f'.exercise-row[data-exercicio-id="b_{self.ex[i]}"] '

    def por(self, sel, valor):
        self.pg.locator(sel).first.fill(valor)

    def salvar(self):
        self.pg.evaluate("document.querySelector('button[name=salvar]').click()")
        self.pg.wait_for_timeout(1500)

    def toast(self):
        return ' '.join(self.pg.locator('.toast-notification').all_inner_texts())

    def gravado(self, i=0, dia=MEIA_NOITE):
        with self.s.app.app_context():
            import models as m
            return [(float(h.carga), h.repeticoes)
                    for r in m.RegistroTreino.query.filter_by(user_id=self.uid, data_registro=dia, exercicio_base_id=self.ex[i])
                    for h in sorted(r.series, key=lambda h: h.ordem)]


def carga_quebrada():
    """32,3 kg não é múltiplo de 0,5: salva (antes o botão não fazia nada)."""
    with Sessao('cel') as s:
        t = Treino(s).iniciar()
        t.por(t.card() + '.carga-input', '32.3')
        t.por(t.card() + '.reps-input', '10')
        t.salvar()
        assert t.gravado() == [(32.3, 10)] * 3, t.gravado()


def serie_fora_do_limite():
    """150 repetições na tabela de séries: diz qual exercício e qual série."""
    with Sessao('cel') as s:
        t = Treino(s).iniciar()
        t.pg.evaluate(f"document.querySelector('.btn-series-toggle[data-exercicio-id=\"b_{t.ex[0]}\"]').click()")
        t.pg.wait_for_timeout(400)
        t.pg.locator('.mt3-reps:visible').nth(1).fill('150')
        t.salvar()
        assert not t.envios and 'série 2' in t.toast() and '150' in t.toast(), t.toast()
        t.pg.locator('.mt3-reps:visible').nth(1).fill('15')
        t.salvar()
        assert t.gravado()[1][1] == 15, t.gravado()


def falta_um_valor():
    """Repetições sem carga: avisa que o exercício não seria salvo."""
    with Sessao('cel') as s:
        t = Treino(s).iniciar()
        t.por(t.card() + '.carga-input', '')
        t.salvar()
        modal = t.pg.locator('#modalValorSuspeito.show')
        assert modal.count() and 'sem a carga' in modal.inner_text() and not t.envios
        t.pg.click('[data-valor-suspeito-corrigir]')
        t.pg.wait_for_timeout(600)
        t.por(t.card() + '.carga-input', '0')
        t.salvar()
        assert t.gravado() and t.gravado()[0][0] == 0, t.gravado()


def toque_duplo():
    """Vários toques em Salvar gravam uma sessão só."""
    with Sessao('cel') as s:
        t = Treino(s).iniciar()
        t.pg.evaluate("(() => { const b = document.querySelector('button[name=salvar]'); for (let i = 0; i < 5; i++) b.click(); })()")
        t.pg.wait_for_timeout(2500)
        assert len(t.envios) == 1 and len(t.gravado()) == 3, (len(t.envios), t.gravado())


def _sessao(m, t, dia, exercicio, series):
    r = m.RegistroTreino(user_id=t.uid, treino_versao_id=t.tid, versao_id=t.vid, periodo='x', semana=1,
                         exercicio_base_id=exercicio, data_registro=dia)
    r.series = [m.HistoricoTreino(carga=c, repeticoes=n, ordem=i + 1) for i, (c, n) in enumerate(series)]
    m.db.session.add(r)


def editar_no_calendario():
    """Carga do card vale para todas as séries; não apontado ganha 3 séries;
    valor fora do limite não sai da tela."""
    with Sessao('cel') as s:
        t = Treino(s, lambda m, t: _sessao(m, t, MEIA_NOITE, t.ex[0], [(30, 12), (32, 10), (34, 8)]))
        t.pg.goto(s.url('/calendar/calendario'))
        t.pg.wait_for_timeout(800)
        t.pg.evaluate(f"abrirModalEditarRegistro('{HOJE}', {t.tid}, 'Treino A', 0)")
        card = '.editar-registro-card[data-exercicio-id="b_%s"] '
        t.pg.wait_for_selector(card % t.ex[0])
        t.por(card % t.ex[0] + '.carga-input', '5000')
        t.pg.click('#editarRegistroBtnSalvar')
        t.pg.wait_for_timeout(400)
        assert not t.envios and '5000' in t.toast(), t.toast()
        t.por(card % t.ex[0] + '.carga-input', '40')
        t.por(card % t.ex[1] + '.carga-input', '14')
        t.por(card % t.ex[1] + '.reps-input', '12')
        t.pg.click('#editarRegistroBtnSalvar')
        t.pg.wait_for_timeout(1500)
        assert t.gravado(0) == [(40, 12), (40, 10), (40, 8)], t.gravado(0)
        assert t.gravado(1) == [(14, 12)] * 3, t.gravado(1)


def mover_por_cima():
    """Mudar a data para um dia que já tem o treino não apaga o de lá."""
    ontem = MEIA_NOITE - timedelta(days=1)

    def semear(m, t):
        for r in m.RegistroTreino.query.filter_by(user_id=t.uid, data_registro=ontem):
            m.db.session.delete(r)
        _sessao(m, t, MEIA_NOITE, t.ex[0], [(30, 12)])
        _sessao(m, t, ontem, t.ex[0], [(77, 7)])
    with Sessao('desk') as s:
        t = Treino(s, semear)
        t.pg.goto(s.url('/calendar/calendario'))
        t.pg.wait_for_timeout(800)
        t.pg.evaluate(f"abrirModalEditarRegistro('{HOJE}', {t.tid}, 'Treino A', 0)")
        t.pg.wait_for_selector('.editar-registro-card')
        t.pg.fill('#editarRegistroData', ontem.date().isoformat())
        t.pg.click('#editarRegistroBtnSalvar')
        t.pg.wait_for_timeout(1500)
        assert 'já tem este treino' in t.pg.inner_text('body')
        assert t.gravado(0, ontem) == [(77, 7)] and t.gravado(0) == [(30, 12)]


def link_da_notificacao():
    """O link ?data= da notificação abre o treino daquele dia (antes só
    abria o calendário, quando o mês era o atual)."""
    with Sessao('cel') as s:
        t = Treino(s, lambda m, t: _sessao(m, t, MEIA_NOITE, t.ex[0], [(30, 12)]))
        t.pg.goto(s.url(f'/calendar/calendario?data={HOJE}'))
        t.pg.wait_for_selector('#eventoModal.show', timeout=8000)


SITUACOES = [carga_quebrada, serie_fora_do_limite, falta_um_valor, toque_duplo, editar_no_calendario, mover_por_cima,
             link_da_notificacao]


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

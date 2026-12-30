"""Revisão de 29/12/2026: treino do dia que perdia dados ao ser salvo de
novo, treino preso à ficha trocada no mesmo dia, ficha vazia e exercício de
cardio copiado como se fosse de carga."""
from datetime import date, timedelta

import pytest

from models import (db, AlunoProfessor, ExercicioSistema, ExercicioUsuario, RegistroTreino, TreinoVersao, User,
                    VersaoExercicio, VersaoGlobal)
from services.ficha_lote_service import FichaLoteService
from services.versao_service import VersaoService
from tests.unit.test_services.test_exercicio_service_extra import (_criar_exercicio_base, _criar_exercicio_usuario,
                                                                   _criar_usuario)

HOJE = date.today()


def _ficha(user_id, exercicios, codigos=('A',), numero=1):
    """Ficha ativa há 10 dias; `exercicios` em cada um dos treinos."""
    v = VersaoGlobal(numero_versao=numero, descricao=f'Ficha {numero}', divisao='LIVRE',
                     data_inicio=HOJE - timedelta(days=10), user_id=user_id)
    db.session.add(v)
    db.session.flush()
    treinos = []
    for i, cod in enumerate(codigos):
        t = TreinoVersao(versao_id=v.id, codigo=cod, nome_treino=f'Treino {cod}', ordem=i)
        db.session.add(t)
        db.session.flush()
        for n, ex in enumerate(exercicios):
            proprio = isinstance(ex, ExercicioUsuario)
            db.session.add(VersaoExercicio(treino_versao_id=t.id, ordem=n,
                                           exercicio_usuario_id=ex.id if proprio else None,
                                           exercicio_base_id=None if proprio else ex.id))
        treinos.append(t.id)
    db.session.commit()
    return v.id, treinos


def _campos(chave, carga='50', reps='10', series='3'):
    return {f'carga_{chave}': carga, f'reps_{chave}': reps, f'num_series_{chave}': series}


@pytest.fixture
def cenario(app, client):
    """Aluna logada, ficha com Supino e Prancha (exercício dela) no treino A."""
    u = _criar_usuario('ana_dia')
    supino, extra = _criar_exercicio_base('Supino'), _criar_exercicio_base('Remada')
    prancha = _criar_exercicio_usuario(u.id, 'Prancha')
    versao, (treino,) = _ficha(u.id, [supino, prancha])
    client.post('/auth/login', data={'username': 'ana_dia', 'password': 'SenhaForte123!'})
    return {'uid': u.id, 'supino': f'b_{supino.id}', 'extra': f'b_{extra.id}', 'extra_id': extra.id,
            'prancha': f'u_{prancha.id}', 'prancha_id': prancha.id, 'versao': versao, 'treino': treino}


def _salvar(client, c, *campos, dia=HOJE, **mais):
    dados = {'treino': c['treino'], 'data': dia.isoformat(), **mais}
    for d in campos:
        dados.update(d)
    return client.post('/registrar/registrar-treino', data=dados, follow_redirects=True).get_data(as_text=True)


def _sessao(uid, dia=HOJE):
    db.session.expire_all()
    return {f'u_{r.exercicio_usuario_id}' if r.exercicio_usuario_id else f'b_{r.exercicio_base_id}':
            [(float(s.carga), s.repeticoes) for s in sorted(r.series, key=lambda s: s.ordem)]
            for r in RegistroTreino.query.filter_by(user_id=uid).all() if r.data_registro.date() == dia}


class TestSalvarDeNovoNaoPerde:

    def _com_extra(self, client, c):
        individuais = {f"modo_series_{c['extra']}": 'individual', f"carga_{c['extra']}_2": '25'}
        _salvar(client, c, _campos(c['supino']), _campos(c['extra'], '20', '12', '2'), individuais,
                **{'avulso_exercicios[]': c['extra']})
        assert _sessao(c['uid'])[c['extra']] == [(20.0, 12), (25.0, 12)]

    def test_exercicio_extra_continua_salvo(self, client, cenario):
        self._com_extra(client, cenario)
        html = _salvar(client, cenario, _campos(cenario['supino'], '60'))
        sessao = _sessao(cenario['uid'])
        assert sessao[cenario['extra']] == [(20.0, 12), (25.0, 12)]
        assert sessao[cenario['supino']][0] == (60.0, 10)
        assert 'O exercício extra deste dia continua salvo' in html

    def test_extra_enviado_de_novo_vale_o_novo(self, client, cenario):
        self._com_extra(client, cenario)
        _salvar(client, cenario, _campos(cenario['supino']), _campos(cenario['extra'], '30', '8', '1'),
                **{'avulso_exercicios[]': cenario['extra']})
        assert _sessao(cenario['uid'])[cenario['extra']] == [(30.0, 8)]

    def test_pelo_calendario_da_para_tirar_o_extra(self, client, cenario):
        self._com_extra(client, cenario)
        _salvar(client, cenario, _campos(cenario['supino']), _campos(cenario['extra'], '0', '0', '0'),
                **{'avulso_exercicios[]': cenario['extra'], 'data_original': HOJE.isoformat()})
        assert list(_sessao(cenario['uid'])) == [cenario['supino']]

    def test_deixar_em_branco_exercicio_da_ficha_continua_tirando(self, client, cenario):
        _salvar(client, cenario, _campos(cenario['supino']), _campos(cenario['prancha']))
        _salvar(client, cenario, _campos(cenario['supino']))
        assert list(_sessao(cenario['uid'])) == [cenario['supino']]

    @pytest.mark.parametrize('pelo_calendario', [False, True])
    def test_exercicio_que_saiu_da_ficha_ou_mudou_de_tipo(self, client, cenario, pelo_calendario):
        _salvar(client, cenario, _campos(cenario['supino']), _campos(cenario['prancha'], '5', '15'))
        db.session.get(ExercicioUsuario, cenario['prancha_id']).modo_registro = 'tempo'
        db.session.commit()
        mais = {'data_original': HOJE.isoformat()} if pelo_calendario else {}
        _salvar(client, cenario, _campos(cenario['supino']), **mais)
        assert _sessao(cenario['uid'])[cenario['prancha']] == [(5.0, 15)] * 3


class TestFichaTrocadaNoDiaDoTreino:

    def _trocar(self, c):
        db.session.get(VersaoGlobal, c['versao']).data_fim = HOJE
        db.session.add(VersaoGlobal(numero_versao=2, descricao='Nova', divisao='LIVRE', data_inicio=HOJE,
                                    user_id=c['uid']))
        db.session.commit()

    def test_edita_o_treino_feito_na_ficha_antiga(self, client, cenario):
        _salvar(client, cenario, _campos(cenario['supino']))
        self._trocar(cenario)
        r = client.get(f"/calendar/api/evento/dados-edicao?data={HOJE}&treino={cenario['treino']}")
        assert r.status_code == 200
        _salvar(client, cenario, _campos(cenario['supino'], '70'), data_original=HOJE.isoformat())
        assert _sessao(cenario['uid'])[cenario['supino']][0] == (70.0, 10)

    def test_move_para_outro_dia_da_ficha_antiga(self, client, cenario):
        _salvar(client, cenario, _campos(cenario['supino']))
        self._trocar(cenario)
        ontem = HOJE - timedelta(days=1)
        _salvar(client, cenario, _campos(cenario['supino']), dia=ontem, data_original=HOJE.isoformat())
        assert not _sessao(cenario['uid']) and _sessao(cenario['uid'], ontem)

    def test_ficha_trocada_com_o_treino_em_andamento(self, client, cenario):
        self._trocar(cenario)   # a tela já estava aberta na ficha antiga
        html = _salvar(client, cenario, _campos(cenario['supino']))
        assert 'Treino salvo' in html and _sessao(cenario['uid'])
        assert RegistroTreino.query.one().versao_id == cenario['versao']

    def test_nao_registra_treino_novo_na_ficha_encerrada(self, client, cenario):
        self._trocar(cenario)
        _salvar(client, cenario, _campos(cenario['supino']), data_original=HOJE.isoformat())
        assert not _sessao(cenario['uid'])


class TestFichaDoProfessor:

    @pytest.fixture
    def dupla(self, app):
        prof, aluno = _criar_usuario('prof_dia', 'professor'), _criar_usuario('aluno_dia')
        db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id))
        db.session.commit()
        return prof.id, aluno.id

    def test_ficha_vazia_nao_substitui_a_do_aluno(self, dupla):
        prof, aluno = dupla
        vazia, _ = _ficha(prof, [])
        atual, _ = _ficha(aluno, [_criar_exercicio_base('Supino')])
        for modo in ('agora', 'sugestao', 'vencer'):
            with pytest.raises(ValueError, match='não tem exercícios'):
                FichaLoteService.aplicar(db.session.get(User, prof), f'p:{vazia}', [aluno], modo)
        assert VersaoService.get_ativa(user_id=aluno).id == atual

    def test_cardio_do_professor_continua_cardio_no_aluno(self, dupla):
        prof, aluno = dupla
        remo = _criar_exercicio_usuario(prof, 'Remo do estúdio')
        remo.modo_registro = 'tempo'
        origem, _ = _ficha(prof, [remo])
        VersaoService.clonar_versao_de_professor(origem, prof, aluno)
        assert ExercicioUsuario.query.filter_by(usuario_id=aluno).one().modo_registro == 'tempo'


def test_mesmo_exercicio_em_dois_treinos_aparece_nos_dois(app):
    """O FitBot recebia o treino A sem o exercício que também está no C."""
    u = _criar_usuario('repete')
    a, b = _criar_exercicio_base('Supino'), _criar_exercicio_base('Remada')
    _, (ta, tc) = _ficha(u.id, [a, b], codigos=('A', 'C'))
    grupos = VersaoService.get_exercicios_agrupados_por_treino(user_id=u.id)
    assert [e.nome for e in grupos[ta]] == [e.nome for e in grupos[tc]] == ['Supino', 'Remada']

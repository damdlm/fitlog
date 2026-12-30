"""Sugestões aprovadas em 30/12/2026: exercício extra ao reabrir o dia,
treino de antes da primeira ficha, troca de ficha num passo e aviso ao
aluno da resposta do professor. (Sessão ao trocar a senha:
tests/security/test_sessions.py.)"""
from datetime import datetime, timedelta

import pytest

from models import (db, AlunoProfessor, ExercicioSistema, ExercicioUsuario, Notificacao, RegistroTreino,
                    SolicitacaoVinculo, TreinoVersao, User, VersaoGlobal)
from services.ficha_lote_service import FichaLoteService
from services.versao_service import VersaoService
from tests.integration.test_routes.test_sessao_do_dia_e_ficha_vazia import (_campos, _ficha, _salvar, _sessao,
                                                                            cenario)  # noqa: F401
from tests.unit.test_services.test_exercicio_service_extra import _criar_exercicio_base, _criar_usuario
from utils.format_utils import data_atual


def _tela(client, c, dia=None):
    return client.get(f"/registrar/registrar-treino?treino={c['treino']}&data={dia or data_atual()}"
                      ).get_data(as_text=True)


class TestExtraAoReabrirODia:

    @pytest.fixture(autouse=True)
    def com_extra(self, client, cenario):  # noqa: F811
        _salvar(client, cenario, _campos(cenario['supino']), _campos(cenario['extra'], '20', '12', '2'),
                **{'avulso_exercicios[]': cenario['extra']})

    def test_aparece_no_dia_e_nao_nos_outros(self, client, cenario):  # noqa: F811
        html = _tela(client, cenario)
        assert html.count(f'name="carga_{cenario["extra"]}"') == 1
        assert f'name="extras_mostrados[]" value="{cenario["extra"]}"' in html
        ontem = _tela(client, cenario, data_atual() - timedelta(days=1))
        assert f'name="carga_{cenario["extra"]}"' not in ontem

    def test_com_avulso_tambem_na_url_nao_repete(self, client, cenario):  # noqa: F811
        html = client.get(f"/registrar/registrar-treino?treino={cenario['treino']}&data={data_atual()}"
                          f"&avulso={cenario['extra']}").get_data(as_text=True)
        assert html.count(f'name="carga_{cenario["extra"]}"') == 1

    def test_tirar_da_tela_e_salvar_tira_mesmo(self, client, cenario):  # noqa: F811
        html = _salvar(client, cenario, _campos(cenario['supino']), **{'extras_mostrados[]': cenario['extra']})
        assert list(_sessao(cenario['uid'])) == [cenario['supino']]
        assert 'continua salvo' not in html

    def test_que_virou_tempo_nao_conta_como_mostrado(self, client, cenario):  # noqa: F811
        """Abre vazio na tela; salvar sem mexer não pode apagar o que foi feito."""
        dados = {**_campos(cenario['prancha'], '5', '15')}
        db.session.execute(db.text('DELETE FROM versao_exercicios WHERE exercicio_usuario_id = :i'),
                           {'i': cenario['prancha_id']})
        db.session.commit()
        _salvar(client, cenario, _campos(cenario['supino']), dados, **{'avulso_exercicios[]': cenario['prancha']})
        db.session.get(ExercicioUsuario, cenario['prancha_id']).modo_registro = 'tempo'
        db.session.commit()
        assert f'name="extras_mostrados[]" value="{cenario["prancha"]}"' not in _tela(client, cenario)
        _salvar(client, cenario, _campos(cenario['supino']))
        assert cenario['prancha'] in _sessao(cenario['uid'])


class TestTreinoDeAntesDaPrimeiraFicha:

    def _comecar_hoje(self, c):
        db.session.get(VersaoGlobal, c['versao']).data_inicio = data_atual()
        db.session.commit()

    @pytest.mark.parametrize('dias,aceita', [(1, True), (7, True), (8, False)])
    def test_ate_sete_dias(self, client, cenario, dias, aceita):  # noqa: F811
        self._comecar_hoje(cenario)
        dia = data_atual() - timedelta(days=dias)
        assert (f'name="carga_{cenario["supino"]}"' in _tela(client, cenario, dia)) is aceita
        _salvar(client, cenario, _campos(cenario['supino']), dia=dia)
        assert bool(_sessao(cenario['uid'], dia)) is aceita

    def test_edita_e_exclui_pelo_calendario(self, client, cenario):  # noqa: F811
        self._comecar_hoje(cenario)
        ontem = data_atual() - timedelta(days=1)
        _salvar(client, cenario, _campos(cenario['supino']), dia=ontem)
        r = client.get(f"/calendar/api/evento/dados-edicao?data={ontem}&treino={cenario['treino']}")
        assert r.status_code == 200
        _salvar(client, cenario, _campos(cenario['supino'], '80'), dia=ontem, data_original=ontem.isoformat())
        assert _sessao(cenario['uid'], ontem)[cenario['supino']][0] == (80.0, 10)

    def test_so_vale_para_a_primeira(self, app, cenario):  # noqa: F811
        """Intervalo entre duas fichas continua sem ficha."""
        hoje = data_atual()
        db.session.get(VersaoGlobal, cenario['versao']).data_fim = hoje - timedelta(days=5)
        db.session.add(VersaoGlobal(numero_versao=2, descricao='Nova', divisao='LIVRE', data_inicio=hoje,
                                    user_id=cenario['uid']))
        db.session.commit()
        assert VersaoService.get_ativa_por_data(hoje - timedelta(days=2), user_id=cenario['uid']) is None


class TestTrocarDeFicha:

    def _fichas(self, uid):
        db.session.expire_all()
        return [(v.descricao, v.data_fim is None)
                for v in VersaoGlobal.query.filter_by(user_id=uid).order_by(VersaoGlobal.id)]

    def test_tela_mostra_opcoes_sem_encerrar_nada(self, client, cenario):  # noqa: F811
        assert 'Trocar de ficha' in client.get('/aluno/cadastrar-treinos').get_data(as_text=True)
        html = client.get('/aluno/cadastrar-treinos?trocar=1').get_data(as_text=True)
        assert 'Manter a atual' in html and '/aluno/cadastrar-treinos/versao?trocar=1' in html
        assert self._fichas(cenario['uid']) == [('Ficha 1', True)]

    def test_do_zero_e_toque_duplo(self, client, cenario):  # noqa: F811
        for _ in range(2):
            client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': 'Nova fase'})
        assert self._fichas(cenario['uid']) == [('Ficha 1', False), ('Nova fase', True)]

    def test_sem_pedir_troca_continua_recusando(self, client, cenario):  # noqa: F811
        client.post('/aluno/cadastrar-treinos/versao', data={'descricao': 'Nova fase'})
        assert self._fichas(cenario['uid']) == [('Ficha 1', True)]

    def test_nome_invalido_nao_encerra_a_atual(self, client, cenario):  # noqa: F811
        client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': ' '})
        client.post('/aluno/cadastrar-treinos/ficha-pronta?trocar=1', data={'modelo': 'nao-existe'})
        assert self._fichas(cenario['uid']) == [('Ficha 1', True)]

    def test_ficha_vazia_nao_vira_historico(self, client, cenario):  # noqa: F811
        client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': 'Engano'})
        client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': 'Certa'})
        assert self._fichas(cenario['uid']) == [('Ficha 1', False), ('Certa', True)]

    def test_ficha_esvaziada_depois_de_usada_mantem_o_historico(self, client, cenario):  # noqa: F811
        """Apagar a ficha sem exercícios levava junto os treinos registrados nela."""
        _salvar(client, cenario, _campos(cenario['supino']))
        client.post(f"/aluno/versao/{cenario['versao']}/treino/{cenario['treino']}", data={'nome_treino': 'A'})
        assert VersaoService.ficha_vazia(cenario['versao'])
        assert 'btnTrocarFichaVazia' in client.get('/aluno/cadastrar-treinos').get_data(as_text=True)
        client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': 'Nova fase'})
        assert self._fichas(cenario['uid']) == [('Ficha 1', False), ('Nova fase', True)]
        assert cenario['supino'] in _sessao(cenario['uid'])

    def test_voltar_para_uma_antiga(self, client, cenario):  # noqa: F811
        antiga = cenario['versao']
        client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': 'Nova fase'})
        assert 'vai para o histórico' in client.get(f'/aluno/versao/{antiga}').get_data(as_text=True)
        client.post(f'/aluno/versao/{antiga}/clonar?trocar=1')
        assert self._fichas(cenario['uid']) == [('Ficha 1', False), ('Ficha 1 (cópia)', True)]

    def test_professor_e_avisado_uma_vez(self, client, cenario):  # noqa: F811
        prof = _criar_usuario('prof_troca', 'professor')
        db.session.add(AlunoProfessor(aluno_id=cenario['uid'], professor_id=prof.id))
        db.session.commit()
        for _ in range(2):
            client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': 'Nova fase'})
        avisos = Notificacao.query.filter_by(destinatario_id=prof.id).all()
        assert [a.titulo for a in avisos] == ['Aluno trocou de ficha']
        assert '"Ficha 1" por "Nova fase"' in avisos[0].mensagem


def _trocar_por_modelo(prof_id, aluno_id, trocar=False):
    """Uma ficha pronta qualquer, com os exercícios dela no catálogo."""
    from data.fichas_prontas import FICHAS_POR_SLUG
    modelo = FICHAS_POR_SLUG['full-body']
    for id_original in {e[0] for t in modelo['treinos'] for e in t['exercicios']}:
        db.session.add(ExercicioSistema(id_original=id_original, nome=f'Ex {id_original}'))
    db.session.commit()
    if trocar:
        return VersaoService.criar_de_modelo('full-body', user_id=aluno_id, trocar=True)
    return FichaLoteService._trocar_ficha(prof_id, aluno_id, 'modelo', 'full-body', modelo['nome'], None)


class TestDesfazerTroca:
    """Voltar para a ficha anterior sem criar cópia (30/12/2026)."""

    _fichas = TestTrocarDeFicha._fichas

    def _trocar(self, client):
        client.post('/aluno/cadastrar-treinos/versao?trocar=1', data={'descricao': 'Nova fase'})

    def _voltar(self, client, c):
        return client.post(f"/aluno/versao/{c['versao']}/voltar", follow_redirects=True).get_data(as_text=True)

    def _oferece(self, client):
        html = client.get('/aluno/cadastrar-treinos').get_data(as_text=True)
        return 'btnDesfazerTroca' in html or 'ctVoltarFicha' in html

    def test_volta_a_mesma_ficha_com_o_historico(self, client, cenario):  # noqa: F811
        _salvar(client, cenario, _campos(cenario['supino']))
        self._trocar(client)
        assert self._oferece(client)
        for _ in range(2):   # toque duplo
            self._voltar(client, cenario)
        assert self._fichas(cenario['uid']) == [('Ficha 1', True)]
        assert cenario['supino'] in _sessao(cenario['uid'])
        assert not self._oferece(client)

    def test_depois_de_excluir_a_nova(self, client, cenario):  # noqa: F811
        self._trocar(client)
        nova = VersaoService.get_ativa(user_id=cenario['uid']).id
        client.post(f'/aluno/versao/{nova}/excluir')
        assert 'ctVoltarFicha' in client.get('/aluno/cadastrar-treinos').get_data(as_text=True)
        self._voltar(client, cenario)
        assert self._fichas(cenario['uid']) == [('Ficha 1', True)]

    @pytest.mark.parametrize('dias,pode', [(7, True), (8, False)])
    def test_prazo(self, client, cenario, dias, pode):  # noqa: F811
        db.session.get(VersaoGlobal, cenario['versao']).data_fim = data_atual() - timedelta(days=dias)
        db.session.commit()
        assert self._oferece(client) is pode
        self._voltar(client, cenario)
        assert self._fichas(cenario['uid']) == [('Ficha 1', pode)]

    def _nao_volta(self, client, c):
        antes = self._fichas(c['uid'])
        assert not self._oferece(client)
        assert 'Não dá mais para voltar' in self._voltar(client, c)
        assert self._fichas(c['uid']) == antes

    def test_nao_apaga_ficha_nova_ja_usada(self, client, cenario):  # noqa: F811
        self._trocar(client)
        nova = VersaoService.get_ativa(user_id=cenario['uid'])
        client.post(f'/aluno/cadastrar-treinos/{nova.id}/treino',
                    data={'nome_treino': 'A', 'exercicios[]': [cenario['supino']]})
        treino = db.session.query(TreinoVersao.id).filter_by(versao_id=nova.id).scalar()
        _salvar(client, {**cenario, 'treino': treino}, _campos(cenario['supino']))
        assert _sessao(cenario['uid'])
        self._nao_volta(client, cenario)

    @pytest.mark.parametrize('origem', ['ficha', 'modelo'])
    def test_nao_apaga_ficha_que_veio_do_professor(self, client, cenario, origem):  # noqa: F811
        """"Substituir agora" não é troca do aluno: não oferece desfazer."""
        prof = _criar_usuario('prof_volta', 'professor')
        db.session.add(AlunoProfessor(aluno_id=cenario['uid'], professor_id=prof.id))
        do_prof, _ = _ficha(prof.id, [_criar_exercicio_base('Leg press')])
        if origem == 'ficha':
            FichaLoteService._trocar_ficha(prof.id, cenario['uid'], 'versao', db.session.get(VersaoGlobal, do_prof),
                                           'Do professor', None)
        else:
            _trocar_por_modelo(prof.id, cenario['uid'])
        self._nao_volta(client, cenario)

    @pytest.mark.parametrize('como', ['modelo', 'clone'])
    def test_desfaz_tambem_modelo_e_clone(self, client, cenario, como):  # noqa: F811
        if como == 'clone':
            self._trocar(client)
            atual = VersaoService.get_ativa(user_id=cenario['uid']).id
            client.post(f"/aluno/cadastrar-treinos/{atual}/treino",
                        data={'nome_treino': 'A', 'exercicios[]': [cenario['supino']]})
            client.post(f"/aluno/versao/{cenario['versao']}/clonar?trocar=1")
        else:
            atual = cenario['versao']
            _trocar_por_modelo(None, cenario['uid'], trocar=True)
        assert VersaoService.get_ativa(user_id=cenario['uid']).id != atual
        client.post(f'/aluno/versao/{atual}/voltar')
        assert VersaoService.get_ativa(user_id=cenario['uid']).id == atual

    def test_ficha_de_outra_pessoa(self, client, cenario):  # noqa: F811
        outro = _criar_usuario('outro_volta')
        alheia, _ = _ficha(outro.id, [])
        db.session.get(VersaoGlobal, alheia).data_fim = data_atual()
        db.session.commit()
        assert 'Ficha não encontrada' in self._voltar(client, {'versao': alheia})
        assert self._fichas(outro.id) == [('Ficha 1', False)]


@pytest.mark.parametrize('acao,tipo', [('aprovar', 'vinculo_aprovado'), ('recusar', 'vinculo_recusado')])
def test_aluno_e_avisado_da_resposta(client, app, acao, tipo):
    prof, aluno = _criar_usuario('prof_resp', 'professor'), _criar_usuario('aluno_resp')
    pedido = SolicitacaoVinculo(aluno_id=aluno.id, professor_id=prof.id)
    db.session.add(pedido)
    db.session.commit()
    aluno_id, pedido_id = aluno.id, pedido.id
    from services.billing_service import BillingService
    BillingService.iniciar_trial(db.session.get(User, prof.id))
    client.post('/auth/login', data={'username': 'prof_resp', 'password': 'SenhaForte123!'})
    for _ in range(2):   # o segundo toque não repete o aviso
        client.post(f'/professor/solicitacao/{pedido_id}/{acao}')
    avisos = Notificacao.query.filter_by(destinatario_id=aluno_id).all()
    assert [a.tipo for a in avisos] == [tipo]
    client.post('/auth/logout')


def test_recusar_confere_o_pedido_de_novo_com_a_trava(client, app, monkeypatch):
    """Quatro toques em "Recusar" mandavam até quatro avisos, e recusar junto
    com aceitar podia deixar o vínculo ativo com o pedido "recusado"."""
    from services.base_service import BaseService
    prof, aluno = _criar_usuario('prof_trava', 'professor'), _criar_usuario('aluno_trava')
    pedido = SolicitacaoVinculo(aluno_id=aluno.id, professor_id=prof.id)
    db.session.add(pedido)
    db.session.commit()
    aluno_id, pedido_id = aluno.id, pedido.id
    client.post('/auth/login', data={'username': 'prof_trava', 'password': 'SenhaForte123!'})

    def outro_toque_chegou_antes(_uid):
        db.session.execute(db.text("UPDATE solicitacoes_vinculo SET status = 'aprovado' WHERE id = :i"), {'i': pedido_id})
    monkeypatch.setattr(BaseService, 'travar_usuario', staticmethod(outro_toque_chegou_antes))
    client.post(f'/professor/solicitacao/{pedido_id}/recusar')
    assert Notificacao.query.filter_by(destinatario_id=aluno_id).count() == 0


@pytest.mark.parametrize('com_historico', [False, True])
def test_copia_antiga_do_exercicio_de_tempo_e_acertada(app, com_historico):
    """Cópias feitas até 30/12/2026 nasceram como "carga"."""
    prof, aluno = _criar_usuario('prof_copia', 'professor'), _criar_usuario('aluno_copia')
    remo = ExercicioUsuario(usuario_id=prof.id, nome='Remo', modo_registro='tempo')
    db.session.add(remo)
    db.session.flush()
    copia = ExercicioUsuario(usuario_id=aluno.id, nome='Remo', modo_registro='carga',
                             copiado_de_professor_id=prof.id, copiado_de_exercicio_id=remo.id)
    db.session.add(copia)
    db.session.commit()
    if com_historico:
        versao, (treino,) = _ficha(aluno.id, [copia])
        db.session.add(RegistroTreino(treino_versao_id=treino, versao_id=versao, periodo='x', semana=1,
                                      exercicio_usuario_id=copia.id, user_id=aluno.id,
                                      data_registro=datetime.now()))
        db.session.commit()
    assert VersaoService._resolver_exercicio_do_aluno(remo.id, prof.id, aluno.id, {}) == copia.id
    assert copia.modo_registro == ('carga' if com_historico else 'tempo')

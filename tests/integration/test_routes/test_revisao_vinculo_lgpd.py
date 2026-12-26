"""Revisão de 26/12/2026: vínculo aluno-professor, exclusão de conta de
professor, ficha sugerida e tela de Contato quando o e-mail falha."""
import json

import pytest

from models import (AlunoProfessor, CrashLog, FichaEnviada, Notificacao, SolicitacaoVinculo, User,
                    VersaoExercicio, VersaoGlobal)
from services.base_service import BaseService
from services.ficha_lote_service import FichaLoteService
from services.notificacao_service import NotificacaoService
from services.privacidade_service import PrivacidadeService
from services.storage_service import StorageService
from tests.unit.test_services.test_exercicio_service_extra import (
    _criar_exercicio_base, _criar_usuario, _criar_versao_com_treino)

SENHA = 'SenhaForte123!'


def _entrar(client, user):
    client.post('/auth/login', data={'username': user.username, 'password': SENHA})


def _pedir(db, aluno, professor):
    s = SolicitacaoVinculo(aluno_id=aluno.id, professor_id=professor.id, status='pendente')
    db.session.add(s)
    db.session.commit()
    return s


def _vincular(db, aluno, professor):
    BaseService.vincular_aluno_professor(aluno.id, professor.id)
    db.session.commit()


def _professor_do(aluno):
    v = AlunoProfessor.query.filter_by(aluno_id=aluno.id, ativo=True).first()
    return v.professor_id if v else None


def _professor_com_pagina(db, nome='prof_pagina'):
    p = _criar_usuario(nome, 'professor')
    p.nome_completo = 'Marcos Camargo'
    p.professor_slug = f'marcos-camargo-{p.id}'
    p.professor_tagline = 'Treino com o Marcos'
    p.professor_bio = 'Sou o Marcos, moro em Jaraguá'
    p.professor_cref = '012345-G/SC'
    p.professor_instagram = 'marcos.camargo'
    p.professor_especialidades = ['hipertrofia']
    p.professor_foto_chave = f'professores/{p.id}-1.jpg'
    p.professor_latitude, p.professor_longitude = -26.48, -49.07
    p.professor_cidade, p.professor_uf = 'Jaraguá do Sul', 'SC'
    p.professor_visivel_no_mapa = True
    db.session.commit()
    return p


@pytest.fixture
def bucket(monkeypatch):
    """Bucket de mentira: guarda o que foi apagado e pode falhar."""
    estado = {'apagadas': [], 'funciona': True}

    def apagar(chave):
        if estado['funciona']:
            estado['apagadas'].append(chave)
        return estado['funciona']
    monkeypatch.setattr(StorageService, 'delete_object', staticmethod(apagar))
    return estado


# ---------------------------------------------------------------- vínculo

def test_segundo_professor_nao_leva_aluno_que_ja_tem_professor(client, db):
    aluno = _criar_usuario('v_aluno')
    p1, p2 = _criar_usuario('v_prof1', 'professor'), _criar_usuario('v_prof2', 'professor')
    s1, s2 = _pedir(db, aluno, p1), _pedir(db, aluno, p2)
    _entrar(client, p1)
    client.post(f'/professor/solicitacao/{s1.id}/aprovar')
    assert _professor_do(aluno) == p1.id
    assert db.session.get(SolicitacaoVinculo, s2.id).status == 'cancelado'


def test_pedido_antigo_pendente_nao_troca_o_professor(client, db):
    """Pedido que ficou pendente de antes: o aluno já tem outro professor."""
    aluno = _criar_usuario('v_aluno2')
    p1, p2 = _criar_usuario('v_prof3', 'professor'), _criar_usuario('v_prof4', 'professor')
    s2 = _pedir(db, aluno, p2)
    _vincular(db, aluno, p1)
    _entrar(client, p2)
    r = client.post(f'/professor/solicitacao/{s2.id}/aprovar', follow_redirects=True)
    assert 'outro professor' in r.get_data(as_text=True)
    assert _professor_do(aluno) == p1.id
    assert db.session.get(SolicitacaoVinculo, s2.id).status == 'cancelado'


def test_admin_aprova_para_o_professor_do_pedido(client, db):
    aluno, prof = _criar_usuario('v_aluno3'), _criar_usuario('v_prof5', 'professor')
    adm = _criar_usuario('v_adm', 'professor')
    adm.is_admin = True
    db.session.commit()
    s = _pedir(db, aluno, prof)
    _entrar(client, adm)
    client.post(f'/professor/solicitacao/{s.id}/aprovar')
    assert _professor_do(aluno) == prof.id


def test_nao_pede_vinculo_a_professor_desativado(client, db):
    aluno, prof = _criar_usuario('v_aluno4'), _criar_usuario('v_prof6', 'professor')
    prof.ativo = False
    db.session.commit()
    _entrar(client, aluno)
    client.post(f'/aluno/enviar-solicitacao/{prof.id}')
    assert SolicitacaoVinculo.query.filter_by(professor_id=prof.id).count() == 0


# --------------------------------------------------------- ficha sugerida

def _sugerir(db, aluno, prof):
    versao, tv = _criar_versao_com_treino(prof.id)
    db.session.add(VersaoExercicio(treino_versao_id=tv.id, exercicio_base_id=_criar_exercicio_base().id))
    db.session.commit()
    FichaLoteService.aplicar(prof, f'p:{versao.id}', [aluno.id], 'sugestao')
    return FichaEnviada.query.filter_by(aluno_id=aluno.id, status='pendente').one()


def test_aceitar_duas_vezes_cria_uma_ficha_so(app, db):
    aluno, prof = _criar_usuario('f_aluno'), _criar_usuario('f_prof', 'professor')
    _vincular(db, aluno, prof)
    envio = _sugerir(db, aluno, prof)
    FichaLoteService._efetivar(envio)
    # Segundo toque que já tinha passado pela conferência de "pendente".
    with pytest.raises(ValueError):
        FichaLoteService._efetivar(envio)
    assert VersaoGlobal.query.filter_by(user_id=aluno.id).count() == 1
    assert db.session.get(FichaEnviada, envio.id).status == 'aplicada'


@pytest.mark.parametrize('quem', ['aluno', 'professor'])
def test_fim_do_vinculo_cancela_ficha_pendente(client, db, quem):
    aluno, prof = _criar_usuario(f'f_aluno_{quem}'), _criar_usuario(f'f_prof_{quem}', 'professor')
    _vincular(db, aluno, prof)
    envio = _sugerir(db, aluno, prof)
    _entrar(client, aluno if quem == 'aluno' else prof)
    client.post('/aluno/remover-vinculo' if quem == 'aluno' else f'/professor/aluno/remover-vinculo/{aluno.id}')
    assert _professor_do(aluno) is None
    assert db.session.get(FichaEnviada, envio.id).status == 'cancelada'


def test_origem_excluida_mantem_sugestao_pendente(app, db):
    aluno, prof = _criar_usuario('f_aluno5'), _criar_usuario('f_prof5', 'professor')
    _vincular(db, aluno, prof)
    envio = _sugerir(db, aluno, prof)
    envio.origem_versao_id = None
    db.session.commit()
    with pytest.raises(ValueError, match='excluída'):
        FichaLoteService.responder_sugestao(envio.id, aluno, True)
    assert db.session.get(FichaEnviada, envio.id).status == 'pendente'


# ------------------------------------------------------ exclusão de conta

def test_excluir_conta_de_professor_apaga_a_pagina_publica(app, db, bucket):
    prof, aluno = _professor_com_pagina(db), _criar_usuario('x_aluno')
    chave = prof.professor_foto_chave
    _vincular(db, aluno, prof)
    _sugerir(db, aluno, prof)
    NotificacaoService.notificar_aluno(aluno.id, prof, 'treino_editado', 'Treino', 'Marcos Camargo mudou o treino')
    NotificacaoService.notificar_professor(aluno, 'treino_finalizado', 'Treino', 'x_aluno treinou')
    db.session.add(CrashLog(origem='frontend', tipo='js_error', mensagem='x', usuario_id=prof.id))
    db.session.commit()

    assert PrivacidadeService.anonimizar_conta(prof)
    p = db.session.get(User, prof.id)
    for campo in ('slug', 'tagline', 'bio', 'cref', 'instagram', 'especialidades', 'foto_chave',
                  'latitude', 'longitude', 'cidade', 'uf', 'geo_atualizado_em'):
        assert getattr(p, f'professor_{campo}') is None, campo
    assert p.professor_visivel_no_mapa is False
    assert bucket['apagadas'] == [chave]
    assert Notificacao.query.count() == 0
    assert FichaEnviada.query.count() == 0
    assert CrashLog.query.one().usuario_id is None


def test_foto_que_o_bucket_nao_apagou_sai_na_limpeza_semanal(app, db, bucket):
    prof = _professor_com_pagina(db, 'x_prof2')
    chave = prof.professor_foto_chave
    bucket['funciona'] = False
    assert PrivacidadeService.anonimizar_conta(prof)
    assert db.session.get(User, prof.id).professor_foto_chave == chave
    bucket['funciona'] = True
    assert PrivacidadeService.limpar_restos_de_contas_excluidas() == 1
    assert bucket['apagadas'] == [chave]
    assert db.session.get(User, prof.id).professor_foto_chave is None
    assert PrivacidadeService.limpar_restos_de_contas_excluidas() == 0


def test_limpeza_corrige_conta_excluida_antes_da_correcao(app, db, bucket):
    antiga, viva = _professor_com_pagina(db, 'x_prof3'), _professor_com_pagina(db, 'x_prof4')
    antiga.username, antiga.ativo = f'usuario-removido-{antiga.id}', False
    antiga.email = f'usuario-removido-{antiga.id}@removido.fitlog'
    db.session.commit()
    r = app.test_cli_runner().invoke(args=['notificacoes-limpar'])
    assert r.exit_code == 0 and '1 conta(s) excluída(s)' in r.output
    assert db.session.get(User, antiga.id).professor_bio is None
    assert db.session.get(User, viva.id).professor_bio is not None


def test_exportar_traz_pagina_do_professor_e_exercicios_da_ficha(app, db):
    prof = _professor_com_pagina(db, 'x_prof5')
    _, tv = _criar_versao_com_treino(prof.id)
    db.session.add(VersaoExercicio(treino_versao_id=tv.id, exercicio_base_id=_criar_exercicio_base('Remada').id,
                                   meta_series=4, meta_reps_min=10, meta_reps_max=10, observacao='pegada aberta'))
    db.session.commit()
    dados = json.loads(json.dumps(PrivacidadeService.exportar_dados(prof)))
    assert dados['pagina_do_professor']['cref'] == '012345-G/SC'
    assert dados['pagina_do_professor']['cidade'] == 'Jaraguá do Sul'
    ex = dados['versoes_de_treino'][0]['treinos'][0]['exercicios'][0]
    assert ex['nome'] == 'Remada' and ex['meta'].startswith('4 × 10') and ex['observacao'] == 'pegada aberta'
    assert PrivacidadeService.exportar_dados(_criar_usuario('x_aluno6'))['pagina_do_professor'] is None


# ---------------------------------------------------------------- contato

@pytest.mark.parametrize('chegou', [True, False])
def test_contato_so_diz_enviado_se_o_email_saiu(app, client, db, monkeypatch, chegou):
    adm, aluno = _criar_usuario('c_adm', 'professor'), _criar_usuario('c_aluno')
    adm.is_admin = True
    db.session.commit()
    monkeypatch.setitem(app.config, 'RESEND_API_KEY', 'chave')
    monkeypatch.setattr('services.contato_service.enviar_email', lambda *a, **k: chegou)
    publico = client.post('/contato/publico/enviar', json={
        'nome': 'Ana', 'email': 'ana@gmail.com', 'mensagem': 'Quanto custa?'})
    _entrar(client, aluno)
    logado = client.post('/contato/enviar', json={'mensagem': 'Achei um erro'})
    for r in (publico, logado):
        assert r.get_json()['ok'] is chegou
        assert (r.status_code == 200) is chegou

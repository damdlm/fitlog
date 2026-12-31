"""Professor e a Avaliação Física: a do aluno (só leitura, com permissão) e a dele."""
import json
import re
from datetime import date, timedelta

import pytest

from models import ConsentimentoLGPD, Notificacao, User, db
from services.avaliacao_fisica_service import AvaliacaoFisicaService as S
from services.base_service import BaseService
from services.peso_service import hoje_brasil
from services.privacidade_service import PrivacidadeService, TIPO_AVALIACAO_FISICA

SENHA = '123456'


def _usuario(nome, tipo='aluno', nascimento='1998-03-02', comecou=True):
    u = User(username=nome, email=f'{nome}@teste.com', tipo_usuario=tipo, nome_completo=nome.title())
    u.set_password(SENHA)
    db.session.add(u)
    db.session.commit()
    if comecou:
        S.comecar(u, genero='F', nascimento=nascimento)
    return u


def _entrar(client, nome):
    client.get('/auth/logout')
    client.post('/auth/login', data={'username': nome, 'password': SENHA})


def _antiga(nome):
    """Autorizou quando o texto dizia "Só eu vejo": sem escolha sobre o professor."""
    u = _usuario(nome, comecou=False)
    u.genero, u.data_nascimento = 'F', date(1998, 3, 2)
    PrivacidadeService.registrar_consentimento(u.id, TIPO_AVALIACAO_FISICA, contexto='antes')
    return u


@pytest.fixture
def dupla(app):
    prof, aluna = _usuario('ap_prof', 'professor'), _usuario('ap_aluna')
    BaseService.vincular_aluno_professor(aluna.id, prof.id)
    S.registrar(aluna.id, {'peso': 62, 'alt': 164, 'ci': 68})
    return prof, aluna


def _url(aluno, fim=''):
    return f'/professor/aluno/{aluno.id}/avaliacao-fisica{fim}'


def _dados(html):
    return json.loads(re.search(r'id="avfDados">(.*?)</script>', html, re.S).group(1))


class TestVer:
    def test_professor_ve_so_leitura(self, client, dupla):
        prof, aluna = dupla
        _entrar(client, 'ap_prof')
        r = client.get(_url(aluna))
        html = r.get_data(as_text=True)
        dados = _dados(html)
        assert dados['leitura'] is True and dados['avaliacoes'][0]['ci'] == 68
        assert 'data-api=' not in html and 'data-aparencia=' not in html
        assert r.headers['Cache-Control'] == 'no-store'
        assert 'Avaliação de <strong>Ap_Aluna' in html
        assert hoje_brasil().strftime('%d/%m/%Y') in client.get(f'/professor/aluno/{aluna.id}').get_data(as_text=True)

    def test_quem_nao_e_o_professor_dele_nao_ve(self, client, dupla):
        _, aluna = dupla
        _usuario('ap_outro', 'professor')
        _usuario('ap_colega')
        for nome in ('ap_outro', 'ap_colega', 'ap_aluna'):
            _entrar(client, nome)
            for r in (client.get(_url(aluna)), client.post(_url(aluna, '/pedir'))):
                assert r.status_code == 302 and 'avfDados' not in r.get_data(as_text=True)
        assert Notificacao.query.filter_by(tipo='avaliacao_pedida').count() == 0

    def test_fim_do_vinculo_fecha(self, client, dupla):
        prof, aluna = dupla
        BaseService.desvincular_aluno_professor(aluna.id, prof.id) if hasattr(
            BaseService, 'desvincular_aluno_professor') else _desfazer(aluna)
        _entrar(client, 'ap_prof')
        assert client.get(_url(aluna)).status_code == 302

    def test_aluna_nega_e_libera_na_privacidade(self, client, dupla):
        _, aluna = dupla
        _entrar(client, 'ap_aluna')
        assert 'Não mostrar ao professor' in client.get('/privacidade/central').get_data(as_text=True)
        r = client.post('/aluno/avaliacao-fisica/professor', data={'permitir': '0', 'voltar': 'privacidade'})
        assert r.location.endswith('/privacidade/central')
        _entrar(client, 'ap_prof')
        html = client.get(_url(aluna)).get_data(as_text=True)
        assert 'Falta a permissão' in html and 'avfDados' not in html
        assert 'Falta permissão' in client.get(f'/professor/aluno/{aluna.id}').get_data(as_text=True)
        S.permitir_professor(aluna.id, True, 'teste')
        assert 'avfDados' in client.get(_url(aluna)).get_data(as_text=True)

    def test_menor_de_18_nao_aparece(self, client, dupla):
        prof, _ = dupla
        menor = _usuario('ap_menor', nascimento=(hoje_brasil() - timedelta(days=365 * 16)).isoformat())
        BaseService.vincular_aluno_professor(menor.id, prof.id)
        S.registrar(menor.id, {'peso': 60, 'alt': 170})
        _entrar(client, 'ap_prof')
        html = client.get(_url(menor)).get_data(as_text=True)
        assert 'menos de 18 anos' in html and 'avfDados' not in html and 'btnPedirAvaliacao' not in html
        client.post(_url(menor, '/pedir'))
        assert Notificacao.query.filter_by(destinatario_id=menor.id).count() == 0

    def test_retirar_a_autorizacao_fecha_tudo(self, app, dupla):
        _, aluna = dupla
        S.revogar_e_apagar(aluna.id)
        assert S.professor_permitido(aluna.id) is False and S.situacao_para_professor(aluna) == 'sem_uso'


def _desfazer(aluna):
    from models import AlunoProfessor
    AlunoProfessor.query.filter_by(aluno_id=aluna.id).delete()
    db.session.commit()


class TestPermissao:
    def test_quem_autorizou_antes_precisa_escolher(self, client, app):
        prof, aluna = _usuario('ap_prof2', 'professor'), _antiga('ap_antiga')
        _entrar(client, 'ap_antiga')
        assert 'avfPergunta' not in client.get('/aluno/avaliacao-fisica').get_data(as_text=True)   # sem professor
        BaseService.vincular_aluno_professor(aluna.id, prof.id)
        assert S.situacao_para_professor(aluna) == 'fechada'
        assert 'id="avfPergunta"' in client.get('/aluno/avaliacao-fisica').get_data(as_text=True)
        client.post('/aluno/avaliacao-fisica/professor', data={'permitir': '0'})
        assert 'id="avfPergunta"' not in client.get('/aluno/avaliacao-fisica').get_data(as_text=True)
        # o convite do professor pergunta de novo
        assert 'id="avfPergunta"' in client.get('/aluno/avaliacao-fisica?permitir=1').get_data(as_text=True)
        client.post('/aluno/avaliacao-fisica/professor', data={'permitir': '1'})
        assert S.situacao_para_professor(aluna) == 'liberada'

    def test_texto_da_primeira_visita_conforme_a_conta(self, client, app):
        _usuario('ap_nova', comecou=False)
        _usuario('ap_nova_prof', 'professor', comecou=False)
        _entrar(client, 'ap_nova')
        html = client.get('/aluno/avaliacao-fisica').get_data(as_text=True)
        assert 'professor vinculado a mim' in html and 'Só eu vejo' not in html
        _entrar(client, 'ap_nova_prof')
        assert 'Só eu vejo' in client.get('/aluno/avaliacao-fisica').get_data(as_text=True)

    def test_professor_nao_registra_permissao(self, client, app):
        p = _usuario('ap_prof3', 'professor')
        assert S.professor_permitido(p.id) is None
        _entrar(client, 'ap_prof3')
        client.post('/aluno/avaliacao-fisica/professor', data={'permitir': '1'})
        assert ConsentimentoLGPD.query.filter_by(usuario_id=p.id, tipo='avaliacao_fisica_professor').count() == 0

    def test_repetir_a_mesma_escolha_nao_repete_registro(self, app, dupla):
        _, aluna = dupla
        for _ in range(3):
            S.permitir_professor(aluna.id, True, 'teste')
        assert ConsentimentoLGPD.query.filter_by(usuario_id=aluna.id, tipo='avaliacao_fisica_professor').count() == 1


class TestPedido:
    def test_avisa_uma_vez_por_semana(self, client, app):
        prof, aluna = _usuario('ap_prof4', 'professor'), _antiga('ap_pedida')
        BaseService.vincular_aluno_professor(aluna.id, prof.id)
        _entrar(client, 'ap_prof4')
        for _ in range(3):
            client.post(_url(aluna, '/pedir'))
        n = Notificacao.query.filter_by(destinatario_id=aluna.id, tipo='avaliacao_pedida').one()
        assert n.url == '/aluno/avaliacao-fisica?permitir=1' and 'permitir' in n.mensagem

    def test_aluno_que_nunca_usou(self, client, app):
        prof, aluna = _usuario('ap_prof5', 'professor'), _usuario('ap_zero', comecou=False)
        BaseService.vincular_aluno_professor(aluna.id, prof.id)
        _entrar(client, 'ap_prof5')
        assert 'ainda não usa' in client.get(_url(aluna)).get_data(as_text=True)
        client.post(_url(aluna, '/pedir'))
        assert Notificacao.query.filter_by(destinatario_id=aluna.id).one().url == '/aluno/avaliacao-fisica'


class TestAvaliacaoDoProprioProfessor:
    def test_menu_e_uso(self, client, app):
        p = _usuario('ap_prof6', 'professor')
        _entrar(client, 'ap_prof6')
        inicio = client.get('/').get_data(as_text=True)
        assert inicio.count('href="/aluno/avaliacao-fisica"') == 2     # menu do celular e o lateral
        r = client.post('/aluno/api/avaliacoes-fisicas', json={'peso': 80, 'alt': 178})
        assert r.status_code == 200 and len(S.listar(p.id)) == 1
        html = client.get('/aluno/avaliacao-fisica').get_data(as_text=True)
        assert 'leitura' not in _dados(html) and 'data-contexto="professor"' in html


def test_politica_e_termos_citam_a_permissao(client):
    politica = client.get('/privacidade/').get_data(as_text=True)
    assert 'Versão 2026-12-31' in politica and 'se você permitir' in politica
    assert '[' not in re.search(r'<div class="card-body">(.*?)</div>\s*</div>\s*</div>', politica, re.S).group(1)
    assert 'só vê se você permitir' in client.get('/privacidade/termos').get_data(as_text=True)

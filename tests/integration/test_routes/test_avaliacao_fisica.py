"""Avaliação Física: tela, autorização, API, menu, atalho do Início e LGPD."""
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest

from models import db, AvaliacaoFisica, PesoCorporal, TelaControlada, User
from services.avaliacao_fisica_service import (
    AvaliacaoExistente, AvaliacaoFisicaService, AvaliacaoInvalida, COLUNAS, FAIXAS)
from services.peso_service import hoje_brasil
from services.privacidade_service import PrivacidadeService

URL = '/aluno/avaliacao-fisica'
API = '/aluno/api/avaliacoes-fisicas'
HOJE = hoje_brasil()


def _usuario(username, tipo='aluno', pronto=True):
    u = User(username=username, email=f'{username}@teste.com', tipo_usuario=tipo, nome_completo=username.title())
    u.set_password('123456')
    db.session.add(u)
    db.session.commit()
    if pronto:
        AvaliacaoFisicaService.comecar(u, genero='F', nascimento='1998-03-02')
    return u


def _login(client, username):
    return client.post('/auth/login', data={'username': username, 'password': '123456'})


class TestPrimeiraVisita:
    def test_exige_login(self, client):
        assert client.get(URL).status_code == 302

    def test_pede_autorizacao_e_o_que_falta_no_cadastro(self, client, app):
        _usuario('av_nova', pronto=False)
        _login(client, 'av_nova')
        html = client.get(URL).get_data(as_text=True)
        assert 'name="autorizo"' in html and 'name="genero"' in html and 'name="nascimento"' in html
        assert 'avaliacao-fisica.min' not in html

        client.post(URL + '/comecar', data={'genero': 'F', 'nascimento': '1998-03-02'})   # sem autorizar
        u = User.query.filter_by(username='av_nova').one()
        assert u.genero is None and not AvaliacaoFisicaService.consentiu(u.id)

        client.post(URL + '/comecar', data={'genero': 'F', 'nascimento': '1998-03-02', 'autorizo': '1'})
        db.session.refresh(u)
        assert u.genero == 'F' and u.data_nascimento == date(1998, 3, 2)
        assert 'avaliacao-fisica.min' in client.get(URL).get_data(as_text=True)

    def test_nao_troca_cadastro_ja_preenchido(self, app):
        u = _usuario('av_cad')
        AvaliacaoFisicaService.comecar(u, genero='M', nascimento='1980-01-01')
        assert u.genero == 'F' and u.data_nascimento == date(1998, 3, 2)

    @pytest.mark.parametrize('nascimento', ['', 'abc', '1850-01-01', (HOJE + timedelta(days=1)).isoformat()])
    def test_nascimento_invalido(self, app, nascimento):
        u = _usuario('av_nasc', pronto=False)
        with pytest.raises(AvaliacaoInvalida):
            AvaliacaoFisicaService.comecar(u, genero='M', nascimento=nascimento)


class TestApi:
    def test_salva_e_grava_a_pesagem_do_dia(self, client, app):
        u = _usuario('av_ok')
        _login(client, 'av_ok')
        r = client.post(API, json={'data': HOJE.isoformat(), 'peso': '59,155', 'alt': 164, 'ci': '64,5', 'dTr': 14})
        assert r.status_code == 200
        a = r.get_json()['avaliacao']
        assert (a['peso'], a['alt'], a['ci'], a['dTr']) == (59.155, 164.0, 64.5, 14.0) and 'tx' not in a
        assert PesoCorporal.query.filter_by(usuario_id=u.id, data=HOJE).one().peso_kg == Decimal('59.155')
        assert '"ci": 64.5' in client.get(URL).get_data(as_text=True)

    def test_mesma_data_so_troca_com_substituir(self, client, app):
        u = _usuario('av_dia')
        _login(client, 'av_dia')
        dados = {'data': HOJE.isoformat(), 'peso': 60, 'alt': 164, 'ci': 66}
        client.post(API, json=dados)
        r = client.post(API, json={**dados, 'peso': 58})
        assert r.status_code == 409 and r.get_json()['existente']['peso'] == 60.0
        r = client.post(API, json={'data': HOJE.isoformat(), 'peso': 58, 'alt': 164, 'substituir': True})
        assert r.status_code == 200
        a = AvaliacaoFisica.query.filter_by(usuario_id=u.id).one()
        assert a.peso_kg == Decimal('58') and a.cintura_cm is None    # campo apagado sai

    @pytest.mark.parametrize('troca,campo', [
        ({'peso': ''}, 'peso'), ({'peso': 'NaN'}, 'peso'), ({'peso': 20}, 'peso'),
        ({'alt': None}, 'alt'), ({'alt': 1.64}, 'alt'), ({'alt': 'Infinity'}, 'alt'),
        ({'ci': 'abc'}, 'ci'), ({'ci': 500}, 'ci'), ({'ci': [1]}, 'ci'), ({'dTr': 1}, 'dTr'),
        ({'data': '31/12/2026'}, 'data'), ({'data': '1990-01-01'}, 'data'),
        ({'data': (HOJE + timedelta(days=1)).isoformat()}, 'data'),
    ])
    def test_valores_invalidos(self, client, app, troca, campo):
        _usuario('av_inv')
        _login(client, 'av_inv')
        r = client.post(API, json={'data': HOJE.isoformat(), 'peso': 60, 'alt': 164, **troca})
        assert r.status_code == 400 and r.get_json()['campo'] == campo
        assert AvaliacaoFisica.query.count() == 0 and PesoCorporal.query.count() == 0

    def test_corpo_malformado_nao_da_500(self, client, app):
        _usuario('av_mal')
        _login(client, 'av_mal')
        assert client.post(API, json=[1, 2]).status_code == 400

    def test_apaga_so_a_propria_e_mantem_a_pesagem(self, client, app):
        outra, u = _usuario('av_outra'), _usuario('av_dona')
        alheia = AvaliacaoFisicaService.registrar(outra.id, {'peso': 70, 'alt': 170}).id
        minha = AvaliacaoFisicaService.registrar(u.id, {'peso': 60, 'alt': 164}).id
        uid = u.id
        _login(client, 'av_dona')
        assert client.delete(f'{API}/{alheia}').status_code == 404
        assert client.delete(f'{API}/{minha}').status_code == 200
        assert AvaliacaoFisica.query.count() == 1
        assert PesoCorporal.query.filter_by(usuario_id=uid).count() == 1

    def test_sem_autorizacao_nao_grava(self, client, app):
        _usuario('av_sem', pronto=False)
        _login(client, 'av_sem')
        assert client.post(API, json={'peso': 60, 'alt': 164}).status_code == 403

    def test_admin_pode_exigir_plano(self, client, app, monkeypatch):
        from services.billing_service import BillingService
        from services.tela_controlada_service import TelaControladaService
        _usuario('av_plano')
        _login(client, 'av_plano')
        assert client.get(URL).status_code == 200                       # livre por padrão
        monkeypatch.setattr(TelaControladaService, 'esta_bloqueada', staticmethod(lambda c: c == 'avaliacao_fisica'))
        monkeypatch.setattr(BillingService, 'usuario_tem_acesso_premium', staticmethod(lambda u: False))
        assert client.get(URL).status_code == 302
        r = client.post(API, json={'peso': 60, 'alt': 164})
        assert r.status_code == 403 and r.get_json()['erro'] == 'assinatura_necessaria'
        assert TelaControlada.query.filter_by(chave='avaliacao_fisica').one().bloqueia_sem_plano is False

    def test_existente_no_servico(self, app):
        u = _usuario('av_srv')
        AvaliacaoFisicaService.registrar(u.id, {'peso': 60, 'alt': 164})
        with pytest.raises(AvaliacaoExistente):
            AvaliacaoFisicaService.registrar(u.id, {'peso': 60, 'alt': 164})


class TestMenuEInicio:
    def test_item_logo_abaixo_da_tabela_de_progresso(self, client, app):
        _usuario('av_menu')
        _login(client, 'av_menu')
        html = client.get('/aluno/dashboard').get_data(as_text=True)
        # menu do avatar (celular) e menu lateral (computador)
        assert html.count(f'class="dropdown-item" href="{URL}"') == 1
        assert len(re.findall(rf'class="nav-link mega-trigger[^"]*" href="{URL}"', html)) == 1
        links = [h for h in re.findall(r'<a class="(?:dropdown-item|nav-link mega-trigger)[^"]*" href="([^"]+)"', html)]
        tabelas = [i for i, h in enumerate(links) if h.endswith('/visualizar/tabela')]
        assert len(tabelas) == 2 and all(links[i + 1] == URL for i in tabelas)

    def test_atalho_no_inicio(self, client, app):
        u = _usuario('av_atalho')
        _login(client, 'av_atalho')
        cartao = client.get('/aluno/dashboard').get_data(as_text=True).split('id="iniAvaliacao"')[1].split('</a>')[0]
        assert URL in cartao and 'Suas medidas em um corpo 3D' in cartao
        AvaliacaoFisicaService.registrar(u.id, {'data': '2026-01-15', 'peso': 60, 'alt': 164})
        cartao = client.get('/aluno/dashboard').get_data(as_text=True).split('id="iniAvaliacao"')[1].split('</a>')[0]
        assert 'Última em 15/01/2026' in cartao


class TestPrivacidade:
    def test_exporta_as_avaliacoes(self, app):
        u = _usuario('av_exp')
        AvaliacaoFisicaService.registrar(u.id, {'peso': 60, 'alt': 164, 'ci': 66})
        assert PrivacidadeService.exportar_dados(u)['avaliacoes_fisicas'] == [
            {'data': HOJE.isoformat(), 'peso_kg': 60.0, 'altura_cm': 164.0, 'cintura_cm': 66.0}]

    def test_retirar_autorizacao_apaga_tudo(self, client, app):
        u = _usuario('av_rev')
        AvaliacaoFisicaService.registrar(u.id, {'peso': 60, 'alt': 164})
        uid = u.id
        _login(client, 'av_rev')
        assert 'Retirar autorização e apagar' in client.get('/privacidade/central').get_data(as_text=True)
        client.post('/privacidade/avaliacao-fisica/apagar')
        assert AvaliacaoFisica.query.filter_by(usuario_id=uid).count() == 0
        assert not AvaliacaoFisicaService.consentiu(uid)
        assert 'name="autorizo"' in client.get(URL).get_data(as_text=True)
        assert 'Retirar autorização' not in client.get('/privacidade/central').get_data(as_text=True)

    def test_excluir_conta_apaga(self, app):
        u = _usuario('av_exc')
        AvaliacaoFisicaService.registrar(u.id, {'peso': 60, 'alt': 164})
        assert PrivacidadeService.anonimizar_conta(u)
        assert AvaliacaoFisica.query.count() == 0


def test_colunas_cobrem_as_faixas():
    # as faixas iguais às da tela são conferidas em frontend/avaliacao3d/testes/
    assert set(FAIXAS) | {'peso'} == set(COLUNAS)


class TestPesagem:
    """O peso da avaliação e a pesagem do dia (Início, Estatísticas, pós-treino)."""

    def test_editar_sem_mexer_no_peso_mantem_a_pesagem_corrigida(self, client, app):
        u = _usuario('av_corrige')
        uid = u.id
        _login(client, 'av_corrige')
        dados = {'data': HOJE.isoformat(), 'peso': 60, 'alt': 164, 'ci': 70}
        client.post(API, json=dados)
        client.post('/api/pesagens', json={'peso_kg': 61.5})
        assert client.post(API, json={**dados, 'ci': 69, 'substituir': True}).status_code == 200
        assert PesoCorporal.query.filter_by(usuario_id=uid, data=HOJE).one().peso_kg == Decimal('61.5')
        client.post(API, json={**dados, 'peso': 59, 'substituir': True})
        assert PesoCorporal.query.filter_by(usuario_id=uid, data=HOJE).one().peso_kg == Decimal('59')

    def test_avaliacao_antiga_nao_muda_o_peso_atual(self, app):
        u = _usuario('av_antiga')
        AvaliacaoFisicaService.registrar(u.id, {'peso': 60, 'alt': 164})
        AvaliacaoFisicaService.registrar(u.id, {'peso': 80, 'alt': 164, 'data': '2025-01-10'})
        assert u.peso_kg == Decimal('60')

    def test_tela_recebe_a_pesagem_de_hoje(self, client, app):
        _usuario('av_phoje')
        _login(client, 'av_phoje')
        assert '"peso_hoje": null' in client.get(URL).get_data(as_text=True)
        client.post('/api/pesagens', json={'peso_kg': 61.5})
        assert '"peso_hoje": 61.5' in client.get(URL).get_data(as_text=True)


class TestAparencia:
    PUT = '/aluno/api/avaliacao-fisica/aparencia'

    def test_fica_na_conta_e_vale_em_outro_aparelho(self, app):
        _usuario('av_ap')
        celular, computador = app.test_client(), app.test_client()
        _login(celular, 'av_ap')
        _login(computador, 'av_ap')
        assert '"aparencia": null' in celular.get(URL).get_data(as_text=True)
        assert celular.put(self.PUT, json={'pele': 3, 'cab': 1}).status_code == 200
        assert celular.put(self.PUT, json={'modo': 0}).get_json()['aparencia'] == {'pele': 3, 'cab': 1, 'modo': 0}
        assert '"pele": 3' in computador.get(URL).get_data(as_text=True)

    @pytest.mark.parametrize('dados', [{}, {'x': 1}, {'pele': 'azul'}, {'pele': -1}, {'pele': 99}, {'pele': True},
                                       {'pele': None}, {'pele': 1.5}, [1]])
    def test_recusa_o_que_nao_e_opcao(self, client, app, dados):
        u = _usuario('av_ap2')
        _login(client, 'av_ap2')
        assert client.put(self.PUT, json=dados).status_code == 400
        assert u.avatar_aparencia is None

    def test_sai_junto_com_os_dados(self, app):
        u = _usuario('av_ap3')
        AvaliacaoFisicaService.salvar_aparencia(u, {'pele': 2})
        assert PrivacidadeService.exportar_dados(u)['dados_pessoais']['avatar_aparencia'] == {'pele': 2}
        AvaliacaoFisicaService.revogar_e_apagar(u.id)
        assert u.avatar_aparencia is None


class TestBloqueioPeloAdmin:
    def test_aparece_na_lista_e_o_admin_liga_e_desliga(self, client, app):
        adm = _usuario('av_adm', pronto=False)
        adm.is_admin = True
        db.session.commit()
        _login(client, 'av_adm')
        html = client.get('/admin/telas-controladas').get_data(as_text=True)
        assert 'value="avaliacao_fisica"' in html and 'Avaliação Física' in html
        marcadas = [t.chave for t in TelaControlada.query.filter_by(bloqueia_sem_plano=True)]
        client.post('/admin/telas-controladas', data={'acao': 'telas', 'bloqueia': marcadas + ['avaliacao_fisica']})
        assert TelaControlada.query.filter_by(chave='avaliacao_fisica').one().bloqueia_sem_plano is True
        client.post('/admin/telas-controladas', data={'acao': 'telas', 'bloqueia': marcadas})
        assert TelaControlada.query.filter_by(chave='avaliacao_fisica').one().bloqueia_sem_plano is False


class TestLimites:
    def test_peso_e_altura_que_nao_combinam(self, client, app):
        _usuario('av_imc')
        _login(client, 'av_imc')
        r = client.post(API, json={'peso': 300, 'alt': 130})
        assert r.status_code == 400 and 'não combinam' in r.get_json()['erro']

    @pytest.mark.parametrize('corpo', ['{', 'null', '"x"', '', '[' * 50000])
    def test_json_quebrado(self, client, app, corpo):
        _usuario('av_json')
        _login(client, 'av_json')
        assert client.post(API, data=corpo, content_type='application/json').status_code == 400

    @pytest.mark.parametrize('metodo,url', [
        ('delete', API + '/99999999999'), ('get', '/professor/aluno/99999999999'),
        ('get', '/aluno/exercicio/99999999999'), ('post', '/aluno/enviar-solicitacao/' + '9' * 30)])
    def test_id_que_nao_cabe_no_banco_e_404(self, client, app, metodo, url):
        _usuario('av_id')
        _login(client, 'av_id')
        assert getattr(client, metodo)(url).status_code == 404

    def test_numero_fora_da_faixa_do_postgres(self, app):
        """O SQLite não reclama; simula o erro que o Postgres dá."""
        from sqlalchemy.exc import DataError
        erro = type('NumericValueOutOfRange', (Exception,), {})('integer out of range')
        trata = app.error_handler_spec[None][None][DataError]
        with app.test_request_context('/api/pesagens?aluno_id=99999999999'):
            assert trata(DataError('SELECT', {}, erro))[1] == 400
        with app.test_request_context('/professor/lista?aluno_id=99999999999'):
            assert trata(DataError('SELECT', {}, erro))[1] == 404

    def test_pagina_nao_fica_guardada_no_aparelho(self, client, app):
        _usuario('av_cache')
        _login(client, 'av_cache')
        assert client.get(URL).headers['Cache-Control'] == 'no-store'

    def test_centenas_de_avaliacoes_sem_consulta_por_linha(self, client, app):
        from sqlalchemy import event
        u = _usuario('av_muitas')
        db.session.add_all([AvaliacaoFisica(usuario_id=u.id, data=HOJE - timedelta(days=i), peso_kg=60, altura_cm=164)
                            for i in range(400)])
        db.session.commit()
        _login(client, 'av_muitas')
        client.get(URL)
        consultas = []
        ouvinte = lambda *a: consultas.append(a[2])  # noqa: E731
        event.listen(db.engine, 'before_cursor_execute', ouvinte)
        try:
            assert client.get(URL).status_code == 200
        finally:
            event.remove(db.engine, 'before_cursor_execute', ouvinte)
        assert len(consultas) <= 12, consultas

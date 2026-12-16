"""Testes de integração para routes/billing_routes.py e para o gating
de acesso premium aplicado em Estatísticas/FitBot
(utils/decorators.py:acesso_premium_required)."""
from datetime import datetime, timedelta, timezone

import requests

from models import db, User, AlunoProfessor, Assinatura, EventoWebhookAsaas, Plano
from services.billing_service import BillingService, CpfCnpjNecessarioError, AssinaturaAtualizadaError, AssinaturaJaAtivaError, NadaParaCancelarError


def _criar_usuario(username, tipo_usuario='aluno'):
    user = User(username=username, email=f'{username}@teste.com', tipo_usuario=tipo_usuario)
    user.set_password('SenhaForte123!')
    db.session.add(user)
    db.session.flush()
    return user


def _preencher_dados_cobranca(usuario, cpf_cnpj='12345678900'):
    """Preenche os 4 campos que o Asaas exige pra checkout de cartão
    recorrente -- usado nos testes que só querem testar o fluxo de
    /billing/assinar em si, sem estarem testando a validação desses
    campos (essa fica em TestDadosCobrancaObrigatorios)."""
    usuario.cpf_cnpj = cpf_cnpj
    usuario.telefone = '11987654321'
    usuario.endereco_cep = '01310100'
    usuario.endereco_numero = '100'
    return usuario


def _criar_planos():
    db.session.add(Plano(codigo='aluno_fit', nome='Plano Fit', tipo_usuario='aluno', preco_centavos=599))
    db.session.add(Plano(codigo='professor_pro', nome='Plano Pró', tipo_usuario='professor',
                          preco_centavos=2990, min_alunos=3, max_alunos=9))
    db.session.add(Plano(codigo='professor_premium', nome='Plano Premium', tipo_usuario='professor',
                          preco_centavos=9990, min_alunos=10, max_alunos=None))


def _vincular_alunos(professor, quantidade):
    for i in range(quantidade):
        aluno = _criar_usuario(f'{professor.username}_aluno_{i}')
        db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=professor.id, ativo=True))


def _login(client, user):
    with client.session_transaction() as sess:
        sess['_user_id'] = str(user.id)
        sess['_fresh'] = True
        sess['sv'] = user.session_version


# ---------------------------------------------------------------------
# Webhook /billing/webhook/asaas
# ---------------------------------------------------------------------

class TestWebhookAsaas:
    def test_sem_token_e_rejeitado(self, client, app):
        with app.app_context():
            app.config['ASAAS_WEBHOOK_TOKEN'] = 'segredo-configurado'

        resp = client.post('/billing/webhook/asaas', json={'id': 'evt_1', 'event': 'PAYMENT_CONFIRMED'})
        assert resp.status_code == 401

    def test_token_errado_e_rejeitado(self, client, app):
        with app.app_context():
            app.config['ASAAS_WEBHOOK_TOKEN'] = 'segredo-configurado'

        resp = client.post(
            '/billing/webhook/asaas',
            json={'id': 'evt_1', 'event': 'PAYMENT_CONFIRMED'},
            headers={'asaas-access-token': 'token-errado'},
        )
        assert resp.status_code == 401

    def test_token_correto_e_aceito_e_ativa_assinatura(self, client, app):
        with app.app_context():
            app.config['ASAAS_WEBHOOK_TOKEN'] = 'segredo-configurado'
            aluno = _criar_usuario('webhook_http_1')
            assinatura = Assinatura(usuario_id=aluno.id, status='trialing', gateway_subscription_id='sub_abc')
            db.session.add(assinatura)
            db.session.commit()

        resp = client.post(
            '/billing/webhook/asaas',
            json={'id': 'evt_http_1', 'event': 'PAYMENT_CONFIRMED', 'payment': {'subscription': 'sub_abc'}},
            headers={'asaas-access-token': 'segredo-configurado'},
        )
        assert resp.status_code == 200

        with app.app_context():
            assinatura = Assinatura.query.filter_by(gateway_subscription_id='sub_abc').first()
            assert assinatura.status == 'active'

    def test_nao_exige_login_nem_csrf(self, client, app):
        """O webhook é chamado pelo servidor do Asaas, não pelo navegador
        de um usuário logado -- não pode exigir sessão nem CSRF token."""
        with app.app_context():
            app.config['ASAAS_WEBHOOK_TOKEN'] = 'segredo-configurado'

        resp = client.post(
            '/billing/webhook/asaas',
            json={'id': 'evt_sem_login', 'event': 'PAYMENT_CONFIRMED', 'payment': {}},
            headers={'asaas-access-token': 'segredo-configurado'},
        )
        assert resp.status_code == 200

    def test_evento_reenviado_nao_e_processado_duas_vezes(self, client, app):
        with app.app_context():
            app.config['ASAAS_WEBHOOK_TOKEN'] = 'segredo-configurado'

        payload = {'id': 'evt_duplicado', 'event': 'PAYMENT_CONFIRMED', 'payment': {}}
        headers = {'asaas-access-token': 'segredo-configurado'}

        client.post('/billing/webhook/asaas', json=payload, headers=headers)
        client.post('/billing/webhook/asaas', json=payload, headers=headers)

        with app.app_context():
            assert EventoWebhookAsaas.query.filter_by(event_id='evt_duplicado').count() == 1


# ---------------------------------------------------------------------
# GET /billing/minha-assinatura (tela HTML)
# ---------------------------------------------------------------------

class TestMinhaAssinaturaTela:
    def test_exige_login(self, client):
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code in (302, 401)

    def test_aluno_em_trial_ve_tela(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('minha_assinatura_trial_html')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 200
        assert b'text/html' in resp.headers.get('Content-Type', '').encode()

    def test_professor_ve_tela(self, client, app):
        with app.app_context():
            professor = _criar_usuario('minha_assinatura_prof_html', tipo_usuario='professor')
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 200

    def test_plano_fit_do_professor_mostra_todos_os_recursos_em_vez_de_none(self, client, app):
        """Regressão: o Plano Fit não tem faixa de alunos (min/max nulos) e
        o card exibia "até None alunos"."""
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('minha_assinatura_prof_fit_texto', tipo_usuario='professor')
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get('/billing/minha-assinatura')
        html = resp.data.decode('utf-8')

        assert resp.status_code == 200
        assert 'Acessar todos os recursos da aplicação.' in html
        assert 'até None' not in html

    def test_formulario_de_assinar_inclui_csrf_token(self, client, app):
        """Regressão: o <form> desta tela precisa do campo hidden
        csrf_token -- a suíte roda com WTF_CSRF_ENABLED=False (ver
        tests/conftest.py), então um POST via client.post() direto NÃO
        pega a falta desse campo; só olhar o HTML renderizado pega."""
        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('minha_assinatura_csrf_html')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 200
        assert b'name="csrf_token"' in resp.data


# ---------------------------------------------------------------------
# GET /billing/api/minha-assinatura (JSON)
# ---------------------------------------------------------------------

class TestApiMinhaAssinatura:
    def test_exige_login(self, client):
        resp = client.get('/billing/api/minha-assinatura')
        assert resp.status_code in (302, 401)

    def test_aluno_em_trial_ve_status_trialing(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('minha_assinatura_trial')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/billing/api/minha-assinatura')
        data = resp.get_json()
        assert resp.status_code == 200
        assert data['status'] == 'trialing'
        assert data['acesso_premium'] is True

    def test_professor_sem_alunos_nao_precisa_de_plano_gestao(self, client, app):
        with app.app_context():
            professor = _criar_usuario('minha_assinatura_prof', tipo_usuario='professor')
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get('/billing/api/minha-assinatura')
        data = resp.get_json()
        assert resp.status_code == 200
        assert data['plano_gestao_necessario'] is None


# ---------------------------------------------------------------------
# POST /billing/assinar
# ---------------------------------------------------------------------

class TestAssinar:
    def test_exige_login(self, client):
        resp = client.post('/billing/assinar')
        assert resp.status_code in (302, 401)

    def test_professor_sem_alunos_e_oferecido_plano_fit(self, client, app, monkeypatch):
        """Até 2 alunos, o único plano relevante pro professor é o
        Fit (Estatísticas/FitBot) -- não existe mais um botão
        separado de "gestão"."""
        capturado = {}

        def _fake_checkout(usuario, plano, **kwargs):
            capturado['plano_codigo'] = plano.codigo
            return 'https://sandbox.asaas.com/i/fake'

        monkeypatch.setattr(BillingService, 'criar_assinatura_checkout', staticmethod(_fake_checkout))

        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('assinar_prof_sem_alunos', tipo_usuario='professor')
            _preencher_dados_cobranca(professor)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers.get('Location') == 'https://sandbox.asaas.com/i/fake'
        assert capturado['plano_codigo'] == 'aluno_fit'

    def test_professor_com_5_alunos_e_oferecido_plano_pro(self, client, app, monkeypatch):
        capturado = {}

        def _fake_checkout(usuario, plano, **kwargs):
            capturado['plano_codigo'] = plano.codigo
            return 'https://sandbox.asaas.com/i/fake-pro'

        monkeypatch.setattr(BillingService, 'criar_assinatura_checkout', staticmethod(_fake_checkout))

        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('assinar_prof_5_alunos', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            _preencher_dados_cobranca(professor)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert capturado['plano_codigo'] == 'professor_pro'

    def test_professor_pode_escolher_plano_maior_que_o_necessario(self, client, app, monkeypatch):
        """Professor com 1 aluno (piso = nenhum) escolhe adiantar pro
        Premium -- deve respeitar a escolha, não forçar o Fit."""
        capturado = {}

        def _fake_checkout(usuario, plano, **kwargs):
            capturado['plano_codigo'] = plano.codigo
            return 'https://sandbox.asaas.com/i/fake-upgrade'

        monkeypatch.setattr(BillingService, 'criar_assinatura_checkout', staticmethod(_fake_checkout))

        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('assinar_prof_escolhe_premium', tipo_usuario='professor')
            _vincular_alunos(professor, 1)
            _preencher_dados_cobranca(professor)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.post('/billing/assinar', data={'plano_codigo': 'professor_premium'}, follow_redirects=False)
        assert resp.status_code == 302
        assert capturado['plano_codigo'] == 'professor_premium'

    def test_professor_nao_consegue_escolher_plano_abaixo_do_exigido(self, client, app, monkeypatch):
        """Professor com 5 alunos (piso = Pró) não consegue escolher
        Fit no formulário, mesmo manipulando o valor enviado -- a
        validação é sempre no servidor contra planos_disponiveis_professor."""
        chamado = {'vezes': 0}

        def _fake_checkout(usuario, plano, **kwargs):
            chamado['vezes'] += 1
            return 'https://sandbox.asaas.com/i/nao-deveria-chegar-aqui'

        monkeypatch.setattr(BillingService, 'criar_assinatura_checkout', staticmethod(_fake_checkout))

        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('assinar_prof_burla_fit', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            _preencher_dados_cobranca(professor)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.post('/billing/assinar', data={'plano_codigo': 'aluno_fit'}, follow_redirects=True)
        assert resp.status_code == 200
        assert chamado['vezes'] == 0
        assert 'não está disponível' in resp.get_data(as_text=True)

    def test_aluno_redireciona_para_checkout_gerado(self, client, app, monkeypatch):
        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: 'https://sandbox.asaas.com/i/fake-checkout'),
        )

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_aluno_ok')
            _preencher_dados_cobranca(aluno)
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers.get('Location') == 'https://sandbox.asaas.com/i/fake-checkout'

    def test_falha_no_gateway_nao_quebra_a_pagina(self, client, app, monkeypatch):

        def _fake_falha(*a, **k):
            raise requests.RequestException('timeout simulado')

        monkeypatch.setattr(BillingService, 'criar_assinatura_checkout', staticmethod(_fake_falha))

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_aluno_falha')
            _preencher_dados_cobranca(aluno)
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')


# ---------------------------------------------------------------------
# Dados de cobrança obrigatórios (exigência do Asaas pra gerar qualquer cobrança)
# ---------------------------------------------------------------------

class TestDadosCobrancaObrigatorios:
    def test_sem_nenhum_dado_no_form_nao_chama_o_gateway(self, client, app, monkeypatch):
        chamou = {'valor': False}

        def _fake_checkout(*a, **k):
            chamou['valor'] = True
            return 'https://sandbox.asaas.com/i/nao-deveria-chegar-aqui'

        monkeypatch.setattr(BillingService, 'criar_assinatura_checkout', staticmethod(_fake_checkout))

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_sem_dados')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')
        assert chamou['valor'] is False

    def test_cpf_cnpj_com_formato_invalido_e_rejeitado(self, client, app, monkeypatch):
        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: 'https://sandbox.asaas.com/i/fake'),
        )

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_cpf_invalido')
            aluno.telefone = '11987654321'
            aluno.endereco_cep = '01310100'
            aluno.endereco_numero = '100'
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', data={'cpf_cnpj': '123'}, follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

        with app.app_context():
            aluno_ref = User.query.get(aluno_ref.id)
            assert aluno_ref.cpf_cnpj is None

    def test_cep_com_formato_invalido_e_rejeitado(self, client, app, monkeypatch):
        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: 'https://sandbox.asaas.com/i/fake'),
        )

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_cep_invalido')
            aluno.cpf_cnpj = '12345678900'
            aluno.telefone = '11987654321'
            aluno.endereco_numero = '100'
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', data={'endereco_cep': 'não é um cep'}, follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

        with app.app_context():
            aluno_ref = User.query.get(aluno_ref.id)
            assert aluno_ref.endereco_cep is None

    def test_todos_os_dados_no_form_sao_limpos_salvos_e_prosseguem_pro_checkout(self, client, app, monkeypatch):
        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: 'https://sandbox.asaas.com/i/fake-com-dados'),
        )

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_dados_completos')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        # Com pontuação de propósito -- o backend deve limpar antes de salvar.
        resp = client.post('/billing/assinar', data={
            'cpf_cnpj': '123.456.789-00',
            'telefone': '(11) 98765-4321',
            'endereco_cep': '01310-100',
            'endereco_numero': '100',
        }, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers.get('Location') == 'https://sandbox.asaas.com/i/fake-com-dados'

        with app.app_context():
            aluno_ref = User.query.get(aluno_ref.id)
            assert aluno_ref.cpf_cnpj == '12345678900'
            assert aluno_ref.telefone == '11987654321'
            assert aluno_ref.endereco_cep == '01310100'
            assert aluno_ref.endereco_numero == '100'

    def test_falta_so_o_endereco_pede_so_o_que_falta(self, client, app, monkeypatch):
        """Quem já tem CPF/telefone salvos (ex: preencheu o perfil
        antes) só precisa completar o que falta -- não reenvia tudo."""
        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: 'https://sandbox.asaas.com/i/fake-so-endereco'),
        )

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_so_falta_endereco')
            aluno.cpf_cnpj = '12345678900'
            aluno.telefone = '11987654321'
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', data={
            'endereco_cep': '01310100',
            'endereco_numero': '100',
        }, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers.get('Location') == 'https://sandbox.asaas.com/i/fake-so-endereco'

    def test_usuario_que_ja_tem_tudo_nao_precisa_reenviar_nada(self, client, app, monkeypatch):
        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: 'https://sandbox.asaas.com/i/fake-ja-tinha-tudo'),
        )

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_ja_tem_tudo')
            _preencher_dados_cobranca(aluno, cpf_cnpj='11144477735')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers.get('Location') == 'https://sandbox.asaas.com/i/fake-ja-tinha-tudo'


# ---------------------------------------------------------------------
# Gating de Estatísticas / FitBot (acesso_premium_required)
# ---------------------------------------------------------------------

class TestGatingAcessoPremium:
    def test_aluno_sem_assinatura_e_bloqueado_em_estatisticas(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('sem_trial_estatisticas')
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/estatisticas/estatisticas', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

    def test_aluno_em_trial_acessa_estatisticas(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('com_trial_estatisticas')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/estatisticas/estatisticas')
        assert resp.status_code == 200

    def test_professor_sem_trial_e_bloqueado_em_estatisticas(self, client, app):
        """Regressão: professor agora é gateado pelo Plano Fit igual
        ao aluno -- antes era isento por completo."""
        with app.app_context():
            professor = _criar_usuario('prof_sem_billing_estatisticas', tipo_usuario='professor')
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get('/estatisticas/estatisticas', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

    def test_professor_com_trial_acessa_estatisticas(self, client, app):
        with app.app_context():
            professor = _criar_usuario('prof_com_trial_estatisticas', tipo_usuario='professor')
            BillingService.iniciar_trial(professor)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get('/estatisticas/estatisticas')
        assert resp.status_code == 200

    def test_aluno_bloqueado_recebe_json_em_rota_de_api(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('sem_trial_api')
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/api/progresso')
        assert resp.status_code == 403
        assert resp.get_json()['erro'] == 'assinatura_necessaria'

    def test_aluno_trial_expirado_e_bloqueado(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('trial_expirado_estatisticas')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.trial_termina_em = datetime.now(timezone.utc) - timedelta(days=1)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/estatisticas/estatisticas', follow_redirects=False)
        assert resp.status_code == 302


# ---------------------------------------------------------------------
# Gating de acesso aos alunos (professor_acesso_alunos_required)
# ---------------------------------------------------------------------

class TestGatingAcessoAosAlunos:
    def test_professor_pro_blocked_e_bloqueado_ao_ver_aluno(self, client, app):
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('prof_bloqueado_ve_aluno', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            pro = Plano.query.filter_by(codigo='professor_pro').first()
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'blocked'
            assinatura.plano_id = pro.id
            db.session.commit()
            professor_ref = User.query.get(professor.id)
            aluno_id = AlunoProfessor.query.filter_by(professor_id=professor.id).first().aluno_id

        _login(client, professor_ref)
        resp = client.get(f'/professor/aluno/{aluno_id}', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

    def test_professor_ate_2_alunos_nunca_e_bloqueado(self, client, app):
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('prof_2alunos_sempre_ve', tipo_usuario='professor')
            _vincular_alunos(professor, 2)
            db.session.commit()
            professor_ref = User.query.get(professor.id)
            aluno_id = AlunoProfessor.query.filter_by(professor_id=professor.id).first().aluno_id

        _login(client, professor_ref)
        resp = client.get(f'/professor/aluno/{aluno_id}')
        assert resp.status_code == 200

    def test_professor_bloqueado_e_bloqueado_no_painel_alunos_novo_e_solicitacoes(self, client, app):
        """As 4 telas agregadas do professor (Painel, Meus Alunos, Novo
        Aluno, Solicitações) devem seguir a mesma regra das telas por
        aluno específico: bloqueadas e redirecionadas pra assinatura
        quando o professor já exige Pró/Premium (mais de 2 alunos) e
        está com a assinatura em 'blocked'."""
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('prof_bloqueado_telas_agregadas', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            pro = Plano.query.filter_by(codigo='professor_pro').first()
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'blocked'
            assinatura.plano_id = pro.id
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        for path in ('/professor/dashboard', '/professor/alunos', '/professor/aluno/novo', '/professor/solicitacoes'):
            resp = client.get(path, follow_redirects=False)
            assert resp.status_code == 302, f'esperava bloqueio em {path}'
            assert '/billing/minha-assinatura' in resp.headers.get('Location', ''), f'esperava redirect pra assinatura em {path}'

    def test_professor_ate_2_alunos_nunca_e_bloqueado_no_painel_alunos_novo_e_solicitacoes(self, client, app):
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('prof_2alunos_telas_agregadas', tipo_usuario='professor')
            _vincular_alunos(professor, 2)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        for path in ('/professor/dashboard', '/professor/alunos', '/professor/solicitacoes'):
            resp = client.get(path)
            assert resp.status_code == 200, f'não deveria bloquear em {path}'

        # Com 2 alunos o plano gratuito está saturado: cadastrar o 3º exige
        # upgrade, e o limite é validado já ao abrir "Novo aluno" (GET),
        # não só ao gravar.
        resp = client.get('/professor/aluno/novo', follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/billing/minha-assinatura')

    def test_professor_com_1_aluno_abre_novo_aluno_normalmente(self, client, app):
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('prof_1aluno_novo_aluno', tipo_usuario='professor')
            _vincular_alunos(professor, 1)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get('/professor/aluno/novo')
        assert resp.status_code == 200

    def test_admin_desmarcou_tela_do_professor_libera_mesmo_bloqueado(self, client, app):
        """O gate das 4 telas agregadas é configurável (ver
        TelaControladaProfessorService/models.TelaControladaProfessor,
        grupo separado de TelaControlada) -- se o admin desmarcar a
        tela em /admin/telas-controladas, ela fica livre mesmo pra um
        professor inadimplente/com plano vencido."""
        from services.tela_controlada_professor_service import TelaControladaProfessorService
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('prof_bloqueado_tela_liberada', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            pro = Plano.query.filter_by(codigo='professor_pro').first()
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'blocked'
            assinatura.plano_id = pro.id
            db.session.commit()
            # Admin desmarca só 'professor_meus_alunos' -- as outras 3
            # continuam bloqueadas (seed default).
            TelaControladaProfessorService.atualizar({
                'professor_dashboard', 'professor_novo_aluno', 'professor_solicitacoes'
            })
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get('/professor/alunos')
        assert resp.status_code == 200

        resp = client.get('/professor/dashboard', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')


# ---------------------------------------------------------------------
# POST /billing/assinar -- prevenção de cobrança dupla
# ---------------------------------------------------------------------

class TestAssinarPrevencaoCobrancaDupla:
    def test_ja_ativo_no_mesmo_plano_mostra_mensagem_tranquilizadora(self, client, app, monkeypatch):
        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: (_ for _ in ()).throw(AssinaturaJaAtivaError(plano))),
        )

        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('assinar_ja_ativo_route')
            _preencher_dados_cobranca(aluno)
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

    def test_mudanca_de_plano_mostra_mensagem_de_atualizacao(self, client, app, monkeypatch):
        with app.app_context():
            _criar_planos()
            premium = Plano.query.filter_by(codigo='professor_premium').first()

        monkeypatch.setattr(
            BillingService, 'criar_assinatura_checkout',
            staticmethod(lambda usuario, plano, **kwargs: (_ for _ in ()).throw(AssinaturaAtualizadaError(premium))),
        )

        with app.app_context():
            professor = _criar_usuario('assinar_atualiza_route', tipo_usuario='professor')
            _preencher_dados_cobranca(professor)
            _vincular_alunos(professor, 10)
            BillingService.iniciar_trial(professor)
            db.session.commit()
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.post('/billing/assinar', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')


# ---------------------------------------------------------------------
# POST /billing/cancelar
# ---------------------------------------------------------------------

class TestCancelarRota:
    def test_exige_login(self, client):
        resp = client.post('/billing/cancelar')
        assert resp.status_code in (302, 401)

    def test_sem_nada_pra_cancelar_mostra_mensagem_informativa(self, client, app, monkeypatch):
        monkeypatch.setattr(
            BillingService, 'cancelar_assinatura',
            staticmethod(lambda usuario: (_ for _ in ()).throw(NadaParaCancelarError())),
        )

        with app.app_context():
            aluno = _criar_usuario('cancelar_route_nada')
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/cancelar', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

    def test_cancela_com_sucesso_e_redireciona(self, client, app, monkeypatch):
        chamou = {'usuario_id': None}

        def _fake_cancelar(usuario):
            chamou['usuario_id'] = usuario.id

        monkeypatch.setattr(BillingService, 'cancelar_assinatura', staticmethod(_fake_cancelar))

        with app.app_context():
            aluno = _criar_usuario('cancelar_route_sucesso')
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)
            aluno_id = aluno.id

        _login(client, aluno_ref)
        resp = client.post('/billing/cancelar', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')
        assert chamou['usuario_id'] == aluno_id

    def test_falha_no_gateway_nao_quebra_a_pagina(self, client, app, monkeypatch):
        def _fake_falha(usuario):
            raise requests.RequestException('timeout simulado')

        monkeypatch.setattr(BillingService, 'cancelar_assinatura', staticmethod(_fake_falha))

        with app.app_context():
            aluno = _criar_usuario('cancelar_route_falha')
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.post('/billing/cancelar', follow_redirects=False)
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' in resp.headers.get('Location', '')

    def test_botao_de_cancelar_so_aparece_quando_ativa(self, client, app):
        with app.app_context():
            _criar_planos()
            aluno = _criar_usuario('cancelar_botao_visivel')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_visivel'
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 200
        assert b'Cancelar assinatura' in resp.data

    def test_botao_de_cancelar_nao_aparece_em_trial(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('cancelar_botao_trial')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 200
        assert b'Cancelar assinatura' not in resp.data


# ---------------------------------------------------------------------
# Flag tela_assinatura_ativa (ver services/configuracao_service.py e
# utils/decorators.py:tela_assinatura_ativa_required)
# ---------------------------------------------------------------------

class TestTelaAssinaturaDesativada:
    def test_tela_escondida_bloqueia_aluno(self, client, app):
        with app.app_context():
            from services.configuracao_service import ConfiguracaoService
            # Esconder só vale no modo grátis (ver tela_assinatura_visivel).
            ConfiguracaoService.set_cobranca_ativa(False)
            ConfiguracaoService.set_tela_assinatura_ativa(False)
            aluno = _criar_usuario('tela_assinatura_off_aluno')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 302
        assert '/billing/minha-assinatura' not in resp.headers.get('Location', '')

    def test_tela_escondida_nao_bloqueia_admin(self, client, app):
        with app.app_context():
            from services.configuracao_service import ConfiguracaoService
            ConfiguracaoService.set_tela_assinatura_ativa(False)
            admin = _criar_usuario('tela_assinatura_off_admin')
            admin.is_admin = True
            db.session.commit()
            admin_ref = User.query.get(admin.id)

        _login(client, admin_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 200

    def test_tela_ativa_por_padrao(self, client, app):
        with app.app_context():
            from services.configuracao_service import ConfiguracaoService
            assert ConfiguracaoService.tela_assinatura_ativa() is True
            aluno = _criar_usuario('tela_assinatura_default_aluno')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/billing/minha-assinatura')
        assert resp.status_code == 200

    def test_link_some_do_menu_quando_desativada(self, client, app):
        with app.app_context():
            from services.configuracao_service import ConfiguracaoService
            ConfiguracaoService.set_cobranca_ativa(False)
            ConfiguracaoService.set_tela_assinatura_ativa(False)
            aluno = _criar_usuario('tela_assinatura_menu_aluno')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/aluno/dashboard')
        assert resp.status_code == 200
        assert b'billing/minha-assinatura' not in resp.data and b'Minha Assinatura' not in resp.data

    def test_link_aparece_no_menu_quando_ativa(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('tela_assinatura_menu_aluno_on')
            BillingService.iniciar_trial(aluno)
            db.session.commit()
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get('/aluno/dashboard')
        assert resp.status_code == 200
        assert b'Minha Assinatura' in resp.data


# ---------------------------------------------------------------------
# Link da notificação "Seu plano expirou" / "Assinatura cancelada" /
# "Hora de fazer upgrade" -- bug real reportado pelo usuário: o campo
# `url` dessas notificações era gravado como '/minha-assinatura', sem
# o prefixo '/billing' do blueprint (routes/__init__.py registra
# billing_bp em '/billing'), e o clique caía em 404. Estes testes
# reproduzem o fluxo completo: gera a notificação de verdade, pega a
# URL exatamente como o front-end faz (`item.href = n.url`, ver
# static/js/modules/notificacoes.js) e clica nela.
# ---------------------------------------------------------------------
class TestLinkDasNotificacoesDeBilling:
    def test_clicar_na_notificacao_de_plano_vencido_nao_da_404(self, client, app):
        with app.app_context():
            aluno = _criar_usuario('clica_notif_vencido')
            assinatura = Assinatura(
                usuario_id=aluno.id, status='past_due',
                vencido_em=datetime.now(timezone.utc) - timedelta(days=1),
            )
            db.session.add(assinatura)
            db.session.commit()

            total = BillingService.notificar_vencimentos_pendentes()
            assert total == 1
            from models import Notificacao
            notificacao = Notificacao.query.filter_by(destinatario_id=aluno.id).first()
            url_da_notificacao = notificacao.url
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        # exatamente o que acontece quando a pessoa clica na notificação
        resp = client.get(url_da_notificacao)
        assert resp.status_code == 200, (
            f'clicar na notificação de plano vencido levou a {resp.status_code} '
            f'em {url_da_notificacao} -- deveria abrir a tela de assinatura'
        )
        assert 'Minha Assinatura'.encode('utf-8') in resp.data or b'assinatura' in resp.data.lower()

    def test_clicar_na_notificacao_de_assinatura_cancelada_nao_da_404(self, client, app, monkeypatch):
        class _RespostaFake:
            def __init__(self, json_data, status_code=200):
                self._json = json_data
                self.status_code = status_code
                self.text = str(json_data)

            def raise_for_status(self):
                pass

            def json(self):
                return self._json

        monkeypatch.setattr('services.billing_service.requests.get',
                             lambda *a, **k: _RespostaFake({'nextDueDate': '2026-11-15'}))
        monkeypatch.setattr('services.billing_service.requests.delete',
                             lambda *a, **k: _RespostaFake({}))

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('clica_notif_cancelada')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_clica_notif'
            db.session.commit()

            BillingService.cancelar_assinatura(aluno)
            from models import Notificacao
            notificacao = Notificacao.query.filter_by(destinatario_id=aluno.id).first()
            assert notificacao is not None
            url_da_notificacao = notificacao.url
            aluno_ref = User.query.get(aluno.id)

        _login(client, aluno_ref)
        resp = client.get(url_da_notificacao)
        assert resp.status_code == 200, (
            f'clicar na notificação de assinatura cancelada levou a {resp.status_code} '
            f'em {url_da_notificacao}'
        )

    def test_clicar_na_notificacao_de_upgrade_de_tier_nao_da_404(self, client, app):
        with app.app_context():
            _criar_planos()
            professor = _criar_usuario('clica_notif_upgrade', tipo_usuario='professor')
            assinatura = Assinatura(usuario_id=professor.id, status='active',
                                     plano_id=Plano.query.filter_by(codigo='professor_pro').first().id)
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 10)  # passa da faixa do Pró
            db.session.commit()

            total = BillingService.notificar_professores_tier_desatualizado()
            assert total == 1
            from models import Notificacao
            notificacao = Notificacao.query.filter_by(destinatario_id=professor.id).first()
            url_da_notificacao = notificacao.url
            professor_ref = User.query.get(professor.id)

        _login(client, professor_ref)
        resp = client.get(url_da_notificacao)
        assert resp.status_code == 200, (
            f'clicar na notificação de upgrade de plano levou a {resp.status_code} '
            f'em {url_da_notificacao}'
        )

# ---------------------------------------------------------------------
# Quem não é aluno nem professor, e cancelar sem cobrança configurada
# ---------------------------------------------------------------------
class TestTelasParaQuemNaoAssina:
    def test_admin_e_mandado_para_o_inicio(self, client, app):
        with app.app_context():
            admin = _criar_usuario('admin_billing', tipo_usuario='admin')
            db.session.commit()
            _login(client, admin)
        for url in ('/billing/minha-assinatura', '/billing/minha-assinatura/faturas', '/billing/api/minha-assinatura'):
            resp = client.get(url)
            assert resp.status_code == 302, url
            assert '/billing' not in resp.headers['Location'], url


class TestCancelarSemCobrancaConfigurada:
    def test_runtime_error_vira_aviso_e_nao_erro_500(self, client, app, monkeypatch):
        with app.app_context():
            aluno = _criar_usuario('aluno_cancel_rt')
            db.session.commit()
            _login(client, aluno)

        def sem_chave(usuario):
            raise RuntimeError('ASAAS_API_KEY não configurada')
        monkeypatch.setattr(BillingService, 'cancelar_assinatura', staticmethod(sem_chave))
        resp = client.post('/billing/cancelar')
        assert resp.status_code == 302 and resp.headers['Location'].endswith('/billing/minha-assinatura')
        with client.session_transaction() as sess:
            assert any('ainda não está disponível' in m for _, m in sess.get('_flashes', []))

"""Testes para rotas de autenticação"""

def test_login_page(client):
    """Testa se página de login carrega"""
    response = client.get('/auth/login')
    assert response.status_code == 200
    assert b'Entrar' in response.data

def test_register_page(client):
    """Testa se página de registro carrega"""
    response = client.get('/auth/register')
    assert response.status_code == 200
    assert b'Criar conta' in response.data

def test_register_page_sem_login_registrar_no_cabecalho(client):
    """Cabeçalho da página de registro não deve repetir os botões de
    Login/Registrar (a própria página já é o formulário de registro) --
    e o título 'Criar conta' deve aparecer junto da logo no cabeçalho
    mobile (ver templates/auth/register.html: page_title)."""
    response = client.get('/auth/register')
    html = response.data.decode('utf-8')
    assert 'btn-outline-secondary btn-sm' not in html
    assert '<span class="navbar-brand-title' in html
    assert 'Criar conta' in html.split('<span class="navbar-brand-title')[1][:200]

def test_register_page_titulo_do_form_so_aparece_no_desktop(client):
    """O <h1>Criar conta</h1> dentro do card continua existindo no HTML
    (para não deixar o desktop sem título -- ver page_title, que só
    aparece em telas pequenas), mas fica escondido no mobile via CSS
    (d-none d-lg-block), já que lá o título já está no cabeçalho."""
    response = client.get('/auth/register')
    html = response.data.decode('utf-8')
    assert 'login-form-header d-none d-lg-block' in html
    assert 'Você já entra em seguida' in html

def test_login_page_mantem_seu_proprio_cabecalho_de_formulario(client):
    """login.html compartilha a classe .login-form-header com
    register.html -- confirma que remover o bloco de register.html não
    afetou login.html."""
    response = client.get('/auth/login')

    assert b'login-form-header' in response.data

def test_login_page_titulo_novo_so_aparece_no_desktop(client):
    """Mesmo tratamento do registro: o título/subtítulo do card só
    aparece no desktop (mobile usa o page_title do cabeçalho)."""
    response = client.get('/auth/login')
    html = response.data.decode('utf-8')
    assert 'login-form-header d-none d-lg-block' in html
    assert 'Bom te ver' in html

def test_register_user(client, db):
    """Testa registro de usuário"""
    # '123456' não atende ao validador de senha da aplicação (mínimo 8
    # caracteres, com letra e número — ver utils/validators.validar_senha),
    # então o registro falhava silenciosamente e nunca criava o usuário.
    response = client.post('/auth/register', data={
        'nome_completo': 'Fulano Teste',
        'username': 'testuser',
        'email': 'test@test.com',
        'password': 'Treino#Forte9',
        'confirm_password': 'Treino#Forte9',
        'aceite_termos': 'on',
    }, follow_redirects=True)

    assert response.status_code == 200

    from models import User
    user = User.query.filter_by(username='testuser').first()
    assert user is not None
    assert user.email == 'test@test.com'

    # Checagem best-effort do texto de sucesso (decodificado como string,
    # já que literais bytes não podem conter acentuação em Python).
    texto = response.get_data(as_text=True)
    assert 'Conta criada' in texto

def test_login_user(client, db):
    """Testa login de usuário"""
    # Primeiro registra (mesma observação sobre senha do teste acima)
    client.post('/auth/register', data={
        'nome_completo': 'Fulano Teste',
        'username': 'logintest',
        'email': 'login@test.com',
        'password': 'Treino#Forte9',
        'confirm_password': 'Treino#Forte9',
        'aceite_termos': 'on',
    })

    # O cadastro já deixa logado (e o /auth/login com sessão ativa só
    # redireciona): sai antes, senão a mensagem de boas-vindas do login
    # nunca aparece. O teste só passava porque a classe boas-vindas-text
    # estava no CSS embutido do base.html, hoje em static/css/base.css.
    client.get('/auth/logout')

    # Depois faz login
    response = client.post('/auth/login', data={
        'username': 'logintest',
        'password': 'Treino#Forte9'
    }, follow_redirects=True)

    assert response.status_code == 200
    # Checa a presença do alerta de boas-vindas pela sua marcação (classe
    # boas-vindas-text, ver templates/base.html), não pelo texto exato --
    # a mensagem é sorteada aleatoriamente entre várias frases (ver
    # utils/mensagens_boas_vindas.py) e nenhuma delas contém mais a
    # palavra "Bem-vindo" desde que a mensagem foi trocada por frases
    # mais descontraídas. Checar a classe garante que o teste continua
    # válido não importa qual frase caia no sorteio.
    assert 'boas-vindas-text' in response.get_data(as_text=True)


def test_reset_password_request_page(client):
    """Testa se página de solicitação de reset carrega"""
    response = client.get('/auth/reset-password-request')
    assert response.status_code == 200


def test_reset_password_request_email_existente(client, db):
    """Solicitar reset para e-mail cadastrado deve retornar a mesma
    mensagem genérica de sucesso (sem revelar se o e-mail existe)."""
    from models import User
    user = User(username='resetuser', email='reset@test.com')
    user.set_password('SenhaAntiga123')
    db.session.add(user)
    db.session.commit()

    response = client.post('/auth/reset-password-request',
                            data={'email': 'reset@test.com'},
                            follow_redirects=True)
    assert response.status_code == 200
    assert 'link de redefinição' in response.get_data(as_text=True)


def test_reset_password_request_email_inexistente(client, db):
    """Solicitar reset para e-mail não cadastrado deve dar a MESMA
    resposta genérica (protege contra user enumeration)."""
    response = client.post('/auth/reset-password-request',
                            data={'email': 'naoexiste@test.com'},
                            follow_redirects=True)
    assert response.status_code == 200
    assert 'link de redefinição' in response.get_data(as_text=True)


def test_reset_password_com_token_valido(client, db):
    """Fluxo completo: token válido troca a senha, e a senha antiga
    deixa de funcionar."""
    from models import User
    user = User(username='tokenuser', email='token@test.com')
    user.set_password('SenhaAntiga123')
    db.session.add(user)
    db.session.commit()

    token = user.get_reset_token()

    get_resp = client.get(f'/auth/reset-password/{token}')
    assert get_resp.status_code == 200

    post_resp = client.post(f'/auth/reset-password/{token}', data={
        'password': 'SenhaNova456',
        'confirm_password': 'SenhaNova456',
    }, follow_redirects=True)
    assert post_resp.status_code == 200

    user_atualizado = User.query.filter_by(username='tokenuser').first()
    assert user_atualizado.check_password('SenhaNova456') is True
    assert user_atualizado.check_password('SenhaAntiga123') is False


def test_reset_password_com_token_invalido(client):
    """Token inválido/adulterado deve redirecionar para a solicitação,
    sem quebrar a aplicação."""
    response = client.get('/auth/reset-password/token-adulterado-qualquer',
                           follow_redirects=True)
    assert response.status_code == 200
    assert 'inválido' in response.get_data(as_text=True) or 'expirou' in response.get_data(as_text=True)


def test_reset_password_token_nao_pode_ser_reusado(client, db):
    """Depois que a senha já foi trocada, o mesmo token não pode ser
    usado de novo (ele embute o hash da senha antiga)."""
    from models import User
    user = User(username='reuseuser', email='reuse@test.com')
    user.set_password('SenhaAntiga123')
    db.session.add(user)
    db.session.commit()

    token = user.get_reset_token()

    client.post(f'/auth/reset-password/{token}', data={
        'password': 'SenhaNova456',
        'confirm_password': 'SenhaNova456',
    })

    response = client.get(f'/auth/reset-password/{token}', follow_redirects=True)
    texto = response.get_data(as_text=True)
    assert 'inválido' in texto or 'expirou' in texto


def test_reset_password_senhas_nao_coincidem(client, db):
    """Se a confirmação de senha não bater, a senha não deve ser alterada."""
    from models import User
    user = User(username='mismatchuser', email='mismatch@test.com')
    user.set_password('SenhaAntiga123')
    db.session.add(user)
    db.session.commit()

    token = user.get_reset_token()

    response = client.post(f'/auth/reset-password/{token}', data={
        'password': 'SenhaNova456',
        'confirm_password': 'SenhaDiferente789',
    }, follow_redirects=True)

    assert response.status_code == 200
    user_atualizado = User.query.filter_by(username='mismatchuser').first()
    assert user_atualizado.check_password('SenhaAntiga123') is True
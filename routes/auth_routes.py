from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify, session, g
from flask_login import login_user, logout_user, login_required, current_user
from models import db, User
from extensions import limiter   # <-- importa de extensions, nunca de app
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, urljoin
import logging
from utils.validators import (erro_tamanho_campos, erro_telefone, erros_senha, gerar_username, validar_email, validar_senha,
                              validar_username)
from utils.email_utils import enviar_email
from utils.genero_utils import resolver_genero
from utils.mensagens_boas_vindas import gerar_mensagem_boas_vindas
from services.base_service import CacheService
from services.billing_service import BillingService
from services.versao_service import VersaoService
from services.analytics_service import AnalyticsService
from services.email_verificacao_service import EmailVerificacaoService

auth_bp = Blueprint('auth', __name__)

# Bloqueio por conta + IP (cache/Redis): 8 senhas erradas seguidas, vindas do
# MESMO IP contra a MESMA conta, bloqueiam só aquele par por 15 min. Assim
# alguém que conhece o usuário de outra pessoa não consegue trancar a conta
# dela de fora (o dono, de outro IP, continua entrando).
MAX_FALHAS_LOGIN = 8
# Trava de segurança da conta inteira (banco), somando TODOS os IPs: cobre
# força bruta distribuída (botnet), que o limite por IP não enxerga.
MAX_FALHAS_LOGIN_CONTA = 30
BLOQUEIO_LOGIN_MINUTOS = 15
logger = logging.getLogger(__name__)


def _chave_falhas_login(username):
    """Chave de cache do contador de falhas do par (conta, IP). O usuário vai
    em hash para não gravar nome de conta (nem inexistente) em claro no Redis."""
    import hashlib
    bruto = f"{(username or '').strip().lower()}|{request.remote_addr or ''}"
    return 'login_falhas:' + hashlib.sha256(bruto.encode('utf-8')).hexdigest()


def _safe_next_url(next_url):
    """
    Valida URL de redirecionamento pós-login -- previne Open Redirect
    (CORREÇÃO seção 11 do hardening de segurança).

    A checagem antiga (`startswith('/') and not startswith('//')`)
    tinha um bypass conhecido: `next=/\\evil.com` passa em ambas as
    condições, mas navegadores normalizam a contra-barra para `/`,
    virando `//evil.com` (URL protocol-relative) na hora de navegar --
    ou seja, um redirect externo escapando do check baseado em string.

    Agora usamos urllib.parse: resolvemos next_url contra o host atual
    (urljoin) e só aceitamos se o netloc resultante bater exatamente
    com o host da aplicação, além de rejeitar explicitamente qualquer
    contra-barra. Isso é O(1)/local -- sem custo de rede ou banco.
    """
    if not next_url or '\\' in next_url or not next_url.startswith('/'):
        return url_for('main.index')

    # Voltar para o logout logo depois de logar desfaria o login na hora.
    if urlparse(next_url).path.rstrip('/') == url_for('auth.logout'):
        return url_for('main.index')

    host_atual = urlparse(request.host_url).netloc
    destino = urlparse(urljoin(request.host_url, next_url))

    if destino.scheme in ('http', 'https') and destino.netloc == host_atual:
        return next_url
    return url_for('main.index')


def _build_trusted_url(endpoint, **values):
    """
    Gera uma URL absoluta para e-mails/links enviados ao usuário sem
    depender do header Host da requisição recebida (CORREÇÃO seção 12
    do hardening de segurança -- Trusted Hosts / Host Header Injection).

    Se APP_BASE_URL estiver configurada (recomendado em produção), o
    link é montado a partir dela. Caso contrário, cai no comportamento
    padrão do Flask (url_for com _external=True, que usa o Host
    recebido) com um aviso no log -- aceitável em dev/testes, mas em
    produção configure APP_BASE_URL para fechar esse vetor.
    """
    from flask import current_app

    base_url = current_app.config.get('APP_BASE_URL')
    caminho = url_for(endpoint, **values)  # relativo, não usa Host

    if base_url:
        return base_url.rstrip('/') + caminho

    logger.warning(
        "APP_BASE_URL não configurada -- link gerado a partir do Host "
        "da requisição (vulnerável a Host Header Injection se o proxy "
        "reverso não validar o Host antes de chegar aqui)."
    )
    return url_for(endpoint, _external=True, **values)


def _buscar_usuario_para_login(identificador):
    """Login aceita o e-mail OU o nome de usuário. Com "@" é e-mail
    (sem diferenciar maiúsculas); nome de usuário nunca tem "@" (ver
    USERNAME_REGEX)."""
    if not identificador:
        return None
    if '@' in identificador:
        return User.buscar_por_email(identificador)
    exato = User.query.filter_by(username=identificador).first()
    if exato:
        return exato
    # Sem diferenciar maiúsculas (ex.: teclado do celular que capitalizou
    # "Maria.souza", ou conta antiga "Joao" digitada "joao") -- só quando
    # a correspondência é única.
    candidatos = (User.query
                  .filter(db.func.lower(User.username) == identificador.lower())
                  .limit(2).all())
    return candidatos[0] if len(candidatos) == 1 else None


def _efetivar_login(user, remember):
    """Abre a sessão do usuário (login normal e logo após o cadastro)."""
    user.last_login = datetime.now(timezone.utc)
    user.falhas_login = 0
    user.login_bloqueado_ate = None
    db.session.commit()
    # Sem session.permanent o cookie de sessão morre quando o PWA é
    # encerrado; com ele, dura PERMANENT_SESSION_LIFETIME (config.py).
    session.permanent = remember
    login_user(user, remember=remember)
    session['sv'] = user.session_version


@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute")
def login():
    """Página de login."""
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        remember = bool(request.form.get('remember'))

        user = _buscar_usuario_para_login(username)
        agora = datetime.now(timezone.utc)

        # Bloqueio temporário por conta: depois de MAX_FALHAS_LOGIN senhas
        # erradas seguidas a conta fica BLOQUEIO_LOGIN_MINUTOS sem aceitar
        # nem a senha certa. A mensagem é a mesma de "usuário ou senha
        # inválidos" (não revela se a conta existe nem se está bloqueada).
        bloqueado_ate = user.login_bloqueado_ate if user else None
        if bloqueado_ate is not None and bloqueado_ate.tzinfo is None:
            bloqueado_ate = bloqueado_ate.replace(tzinfo=timezone.utc)
        conta_bloqueada = bloqueado_ate is not None and bloqueado_ate > agora

        # Bloqueio do par (conta, IP) -- ver comentário em MAX_FALHAS_LOGIN.
        chave_falhas = _chave_falhas_login(username)
        falhas_ip = int(CacheService.get(chave_falhas) or 0)
        ip_bloqueado = falhas_ip >= MAX_FALHAS_LOGIN

        if conta_bloqueada or ip_bloqueado or not user or not user.check_password(password):
            if not ip_bloqueado:
                CacheService.set(chave_falhas, falhas_ip + 1, ttl_seconds=BLOQUEIO_LOGIN_MINUTOS * 60)
            if user and not conta_bloqueada:
                user.falhas_login = (user.falhas_login or 0) + 1
                if user.falhas_login >= MAX_FALHAS_LOGIN_CONTA:
                    user.login_bloqueado_ate = agora + timedelta(minutes=BLOQUEIO_LOGIN_MINUTOS)
                    user.falhas_login = 0
                    logger.warning(f"Conta bloqueada por excesso de senhas erradas (todos os IPs) -- usuario ID {user.id}")
                db.session.commit()
            # Não revela se foi o usuário ou a senha que errou (evita user enumeration)
            logger.warning(f"Login invalido -- IP: {request.remote_addr}")
            flash(f'Usuário ou senha inválidos. Após {MAX_FALHAS_LOGIN} tentativas erradas, o acesso fica bloqueado por {BLOQUEIO_LOGIN_MINUTOS} minutos.', 'danger')
            return redirect(url_for('auth.login'))

        if not user.ativo:
            logger.warning(f"Login bloqueado: usuario inativo ID {user.id}")
            flash('Usuário inativo. Contate o administrador.', 'danger')
            return redirect(url_for('auth.login'))

        CacheService.invalidate(chave_falhas)
        _efetivar_login(user, remember)
        logger.info(f"Login OK -- usuario ID {user.id} ({user.tipo_usuario})")
        nome_exibicao = user.nome_completo or user.username
        genero = resolver_genero(user)
        flash(gerar_mensagem_boas_vindas(nome_exibicao, genero), 'boas-vindas')

        return redirect(_safe_next_url(request.args.get('next')))

    return render_template('auth/login.html')


@auth_bp.route('/reset-password-request', methods=['GET', 'POST'])
@limiter.limit("5 per hour", methods=["POST"])  # abrir a tela não conta
def reset_password_request():
    """Solicitação de recuperação de senha: envia (ou loga, se SMTP não
    estiver configurado) um link de reset válido por 30 minutos."""
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        user = User.buscar_por_email(email)

        # Mensagem sempre igual, exista ou não a conta com esse e-mail —
        # evita que alguém use este formulário para descobrir quais
        # e-mails estão cadastrados (user enumeration).
        if user and user.ativo and user.is_admin:
            # Admin não recupera a senha por e-mail: quem controlasse a
            # caixa de e-mail (ou o domínio dela) tomaria a conta que tem
            # acesso a tudo. A recuperação é pelo comando
            # `flask redefinir-senha-admin` (app.py), rodado no servidor.
            # A resposta na tela é a mesma, para não revelar que é admin.
            logger.warning(f"Solicitacao de reset de senha para conta admin ignorada -- usuario ID {user.id}, IP: {request.remote_addr}")
        elif user and user.ativo:
            token = user.get_reset_token()
            db.session.commit()
            reset_url = _build_trusted_url('auth.reset_password', token=token)

            corpo_texto = (
                f"Olá, {user.nome_completo or user.username}!\n\n"
                f"Recebemos uma solicitação para redefinir sua senha no FitLog.\n"
                f"Clique no link abaixo para escolher uma nova senha "
                f"(válido por 30 minutos):\n\n{reset_url}\n\n"
                f"Se você não solicitou isso, pode ignorar este e-mail."
            )
            enviar_email(user.email, 'FitLog — Redefinição de senha', corpo_texto)
            logger.info(f"Solicitacao de reset de senha -- usuario ID {user.id}")
        else:
            logger.info(f"Solicitacao de reset de senha para e-mail nao encontrado/inativo -- IP: {request.remote_addr}")

        flash('Se este e-mail estiver cadastrado, enviamos um link de redefinição de senha.', 'info')
        return redirect(url_for('auth.login'))

    return render_template('auth/reset_password_request.html')


@auth_bp.route('/reset-password/<token>', methods=['GET', 'POST'])
@limiter.limit("10 per hour")
def reset_password(token):
    """Redefinição de senha a partir de um token válido enviado por e-mail."""
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    user = User.verify_reset_token(token)
    if user is None:
        flash('Este link de redefinição é inválido ou expirou. Solicite um novo.', 'danger')
        return redirect(url_for('auth.reset_password_request'))

    if user.is_admin:
        # Defesa extra: reset_password_request não emite token para admin,
        # mas um token emitido antes desta regra (ou antes de a conta virar
        # admin) não pode servir.
        logger.warning(f"Token de reset de senha usado para conta admin, recusado -- usuario ID {user.id}")
        flash('Este link de redefinição não é mais válido.', 'danger')
        return redirect(url_for('auth.reset_password_request'))

    if not user.ativo:
        # Defesa extra: reset_password_request já não emite token novo pra
        # conta inativa, mas um token emitido pouco antes de uma exclusão/
        # anonimização de conta (routes/privacidade_routes.py:excluir_conta)
        # já é invalidado lá -- este check aqui é só um cinto e suspensório.
        flash('Este link de redefinição não é mais válido.', 'danger')
        return redirect(url_for('auth.reset_password_request'))

    if request.method == 'POST':
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        ok_senha, msg_senha = validar_senha(password, username=user.username, email=user.email, rigida=user.is_admin)
        if not ok_senha:
            flash(msg_senha, 'danger')
            return render_template('auth/reset_password.html', token=token)

        if password != confirm_password:
            flash('As senhas não coincidem', 'danger')
            return render_template('auth/reset_password.html', token=token)

        user.set_password(password)
        # Receber o link de reset no e-mail prova a posse dele.
        EmailVerificacaoService.marcar_verificado(user, commit=False)
        user.falhas_login = 0
        user.login_bloqueado_ate = None
        User.invalidate_reset_token(token)
        db.session.commit()
        logger.info(f"Senha redefinida via token -- usuario ID {user.id}")
        flash('Senha redefinida com sucesso! Faça login com a nova senha.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('auth/reset_password.html', token=token)


def _enviar_email_verificacao(user):
    """Envia o link de confirmação de e-mail. Nunca derruba a request:
    se o envio falhar, o usuário pede reenvio na tela de pendência."""
    token = EmailVerificacaoService.gerar_token(user)
    url = _build_trusted_url('auth.verificar_email', token=token)
    corpo_texto = (
        f"Olá, {user.nome_completo or user.username}!\n\n"
        f"Confirme seu e-mail clicando no link abaixo (válido por 48 horas). "
        f"Assim você garante a recuperação da senha e libera o FitBot:\n\n{url}\n\n"
        f"Se você não criou uma conta no FitLog, pode ignorar este e-mail."
    )
    return enviar_email(user.email, 'FitLog — Confirme seu e-mail', corpo_texto)


def _mascarar_email(email):
    """fulano@dominio.com -> f***@dominio.com (aviso não expõe o endereço todo)."""
    local, _, dominio = (email or '').partition('@')
    return f"{local[:1]}***@{dominio}" if dominio else '***'


def _avisar_troca_de_email(user, email_antigo, email_novo):
    """Avisa o endereço ANTERIOR que o e-mail da conta mudou. É o sinal que
    permite ao dono real reagir se a troca não foi feita por ele. Nunca
    derruba a request."""
    corpo_texto = (
        f"Olá, {user.nome_completo or user.username}!\n\n"
        f"O e-mail da sua conta no FitLog foi alterado para "
        f"{_mascarar_email(email_novo)}.\n\n"
        f"Se foi você, não precisa fazer nada.\n"
        f"Se NÃO foi você, alguém pode ter acesso à sua conta: fale com o "
        f"suporte do FitLog o quanto antes."
    )
    try:
        enviar_email(email_antigo, 'FitLog — O e-mail da sua conta foi alterado', corpo_texto)
    except Exception:
        logger.exception("Falha ao avisar o e-mail antigo sobre a troca (user_id=%s)", user.id)


@auth_bp.route('/verificar-email/<token>')
@limiter.limit("30 per hour")
def verificar_email(token):
    """Link recebido por e-mail: marca o e-mail como verificado."""
    user = EmailVerificacaoService.usuario_do_token(token)
    if user is None:
        flash('Este link de confirmação é inválido ou expirou. Entre na sua conta para receber um novo.', 'danger')
        return redirect(url_for('auth.login'))
    EmailVerificacaoService.marcar_verificado(user)
    logger.info("E-mail verificado -- usuario ID %s", user.id)
    flash('E-mail confirmado com sucesso!', 'success')
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))
    return redirect(url_for('auth.login'))


@auth_bp.route('/verificar-email')
@login_required
def verificar_email_pendente():
    """Tela exibida enquanto o e-mail não foi confirmado."""
    if not EmailVerificacaoService.precisa_verificar(current_user):
        return redirect(url_for('main.index'))
    return render_template('auth/verificar_email_pendente.html')


@auth_bp.route('/reenviar-verificacao', methods=['POST'])
@login_required
@limiter.limit("3 per hour", key_func=lambda: f"reenvio-verif:{current_user.get_id()}")
def reenviar_verificacao():
    if not EmailVerificacaoService.precisa_verificar(current_user):
        return redirect(url_for('main.index'))
    if _enviar_email_verificacao(current_user):
        flash('Enviamos um novo link para o seu e-mail.', 'success')
    else:
        flash('Não conseguimos enviar o e-mail agora. Tente novamente em alguns minutos.', 'danger')
    # Da faixa do topo (carência) volta para a mesma página.
    if request.form.get('next') and EmailVerificacaoService.em_carencia(current_user):
        return redirect(_safe_next_url(request.form.get('next')))
    return redirect(url_for('auth.verificar_email_pendente'))


@auth_bp.route('/check-email')
@limiter.limit("10 per minute")
def check_email():
    """
    Verifica se um e-mail já está cadastrado -- usado tanto no cadastro
    (bloquear e-mail duplicado) quanto na tela de recuperação de senha
    (avisar que o e-mail não tem conta). NOTA: usar isso na recuperação
    de senha remove a proteção contra enumeração de usuários que o
    fluxo de reset tinha antes -- decisão explícita do dono do projeto.
    """
    email = request.args.get('email', '').strip()
    if not email:
        return jsonify({'exists': False})
    existe = User.buscar_por_email(email) is not None
    return jsonify({'exists': existe})


@auth_bp.route('/check-username')
@limiter.limit("10 per minute")
def check_username():
    """
    Verifica se um nome de usuário já está cadastrado -- usado na tela
    de cadastro para avisar o usuário assim que ele sai do campo
    Usuário, antes mesmo de tentar submeter o formulário.
    """
    username = request.args.get('username', '').strip()
    if not username:
        return jsonify({'exists': False})
    existe = User.query.filter_by(username=username).first() is not None
    return jsonify({'exists': existe})


CAMPOS_FORM_CADASTRO = ('email', 'nome_completo', 'tipo_usuario')


def _voltar_ao_cadastro(*mensagens):
    """Mostra o(s) erro(s) e volta ao formulário de cadastro MANTENDO o que
    foi digitado. As senhas ficam de fora de propósito (nunca são devolvidas
    ao navegador). Os dados vão numa chave de sessão lida uma única vez pelo
    GET seguinte -- o padrão POST/redirect/GET continua valendo."""
    for mensagem in mensagens:
        flash(mensagem, 'danger')
    dados = {campo: request.form.get(campo, '') for campo in CAMPOS_FORM_CADASTRO}
    dados['aceite_termos'] = bool(request.form.get('aceite_termos'))
    session['cadastro_form'] = dados
    return redirect(url_for('auth.register'))


@auth_bp.route('/register', methods=['GET', 'POST'])
# Dois limites, só sobre o ENVIO do formulário (POST) -- abrir a página
# (GET) não conta. Antes havia um único "5 per hour" sobre TODAS as
# requisições da rota: cada erro de validação gastava duas (o POST e o GET
# que recarrega o formulário), então 2-3 tentativas já bloqueavam a pessoa.
#  1) cota de CONTAS CRIADAS por IP (freia criação em massa / farm de trial):
#     só é consumida quando o cadastro realmente dá certo (g.cadastro_criado);
#  2) teto geral de envios por IP, folgado, para limitar quem fica testando
#     usuário/e-mail já existentes ou adivinhando campos.
# Escopos próprios: não herdam contadores do limite antigo.
@limiter.limit("30 per hour", methods=["POST"], scope="cadastro_envios")
@limiter.limit("5 per hour", methods=["POST"], scope="cadastro_criado",
               deduct_when=lambda response: bool(getattr(g, 'cadastro_criado', False)))
def register():
    """Página de registro."""
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    if request.method == 'POST':
        # Cadastro enxuto: tipo de conta, nome, e-mail, senha e aceite.
        # Nome de usuário é gerado a partir do nome (editável no perfil);
        # "confirmar senha", gênero e telefone saíram do formulário (os
        # dois últimos ficam no perfil). Os campos antigos continuam
        # aceitos se vierem (ex.: cliente desatualizado), mas não são
        # exigidos.
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password')
        tipo_usuario = request.form.get('tipo_usuario', 'aluno')
        if tipo_usuario not in ('aluno', 'professor'):
            # O formulário só envia 'aluno' ou 'professor' (radio buttons),
            # mas um POST manual poderia mandar qualquer string. Sem essa
            # checagem, um tipo_usuario inválido deixa o usuário sem acesso
            # a nenhuma área (is_professor() e is_aluno() ficam False).
            return _voltar_ao_cadastro('Tipo de usuário inválido')
        nome_completo = request.form.get('nome_completo', '').strip()
        telefone = request.form.get('telefone', '').strip()
        # Opcional -- só aceita 'M'/'F'; qualquer outra coisa (campo não
        # enviado, "prefiro não informar", ou um POST manual malicioso)
        # vira None e cai na heurística por nome na hora de logar.
        genero = request.form.get('genero', '').strip().upper()
        genero = genero if genero in ('M', 'F') else None

        if not nome_completo or not email or not password:
            return _voltar_ao_cadastro('Preencha nome, e-mail e senha.')

        if not request.form.get('aceite_termos'):
            return _voltar_ao_cadastro('É preciso ler e aceitar os Termos de Uso e a Política de Privacidade para criar uma conta.')

        erro_tamanho = erro_tamanho_campos(nome_completo=nome_completo, telefone=telefone)
        if erro_tamanho:
            return _voltar_ao_cadastro(erro_tamanho)

        if username and len(username) < 3:
            return _voltar_ao_cadastro('Usuário deve ter pelo menos 3 caracteres')

        erros_da_senha = erros_senha(password, username=username or None, email=email)
        if confirm_password is not None and password != confirm_password:
            erros_da_senha.append('As senhas não coincidem')
        if erros_da_senha:
            return _voltar_ao_cadastro(*erros_da_senha)

        ok_email, msg_email = validar_email(email)
        if not ok_email:
            return _voltar_ao_cadastro(msg_email)

        if User.buscar_por_email(email):
            return _voltar_ao_cadastro('Este e-mail já tem conta. Faça login ou recupere a senha.')

        if username:
            if User.username_em_uso(username):
                return _voltar_ao_cadastro('Nome de usuário já existe')
        else:
            username = gerar_username(nome_completo, email, User.username_em_uso)

        # Cadastro é UMA transação só: User + trial + aceite de Termos/
        # Política. Se qualquer etapa falhar, nada é confirmado -- sem
        # isso, era possível ficar com um usuário criado (e já com
        # commit feito) sem o aceite correspondente registrado, caso a
        # gravação do aceite falhasse por algum motivo depois. Ver
        # services/privacidade_service.py:registrar_aceite_cadastro e
        # services/billing_service.py:iniciar_trial (ambos com
        # commit=False aqui, para participar deste único commit).
        from services.privacidade_service import PrivacidadeService
        try:
            user = User(
                username=username,
                email=email,
                tipo_usuario=tipo_usuario,
                nome_completo=nome_completo or None,
                genero=genero,
                telefone=telefone or None,
                ativo=True,
            )
            user.set_password(password)

            db.session.add(user)
            db.session.flush()

            # Trial de 30 dias do Plano Fit começa junto com o cadastro
            # -- vale tanto para aluno quanto para professor (que também
            # treina por conta própria no mesmo sistema, reaproveitando
            # as telas de aluno) -- ver services/billing_service.py:
            # iniciar_trial.
            BillingService.iniciar_trial(user, commit=False)

            # Registro formal e versionado do aceite -- o checkbox único
            # do formulário vira dois registros (Termos + Política),
            # dentro desta mesma transação.
            PrivacidadeService.registrar_aceite_cadastro(user.id, commit=False)

            # Quem se cadastra sozinho -- aluno OU professor (que também
            # treina por conta própria, com as telas de aluno) -- já começa
            # com uma cópia do plano padrão definido pelo admin, se houver;
            # edita à vontade depois. Só aqui no /register: alunos criados
            # por professor (professor_routes.novo_aluno) não passam por
            # este ponto e continuam sem versão. Nunca levanta exceção e
            # nunca confirma nada por conta própria (SAVEPOINT): entra no
            # mesmo commit do cadastro.
            VersaoService.aplicar_plano_padrao_ao_aluno(user.id)

            db.session.commit()
        except Exception:
            db.session.rollback()
            # Só informação técnica no log -- nunca senha, token ou
            # outro dado pessoal desnecessário (username/e-mail aqui já
            # são os mesmos que o próprio usuário acabou de digitar no
            # formulário que falhou, não um vazamento de dado de
            # terceiro).
            logger.exception(
                "Erro ao criar conta -- cadastro revertido por completo (tipo_usuario=%s)",
                tipo_usuario,
            )
            return _voltar_ao_cadastro('Não foi possível criar sua conta agora. Tente novamente.')

        # Já entra direto (sem passar de novo pela tela de login). A
        # confirmação do e-mail tem carência: a faixa no topo lembra.
        _efetivar_login(user, remember=True)
        if EmailVerificacaoService.obrigatoria():
            flash('Conta criada! Enviamos um link para confirmar seu e-mail. '
                  'Você já pode usar o FitLog enquanto isso.', 'success')
        else:
            flash('Conta criada! Bem-vindo(a) ao FitLog.', 'success')

        logger.info(f"Novo usuario: ID {user.id} ({tipo_usuario})")
        g.cadastro_criado = True  # consome a cota de contas criadas (ver decorators)

        # Link de confirmação de e-mail (best-effort: se falhar, o usuário
        # pede reenvio na tela de pendência ao entrar).
        if EmailVerificacaoService.obrigatoria():
            _enviar_email_verificacao(user)

        # Analytics: só dispara aqui, depois do commit confirmado --
        # nunca ao abrir /register, nunca em erro de validação, nunca
        # duas vezes pelo mesmo cadastro (ver services/analytics_service.py).
        AnalyticsService.track('sign_up', method='email')

        return redirect(url_for('main.index'))

    return render_template('auth/register.html', form=session.pop('cadastro_form', {}))


@auth_bp.route('/logout')
def logout():
    # Sem @login_required: se já está deslogado (ex.: segundo clique em
    # "Sair"), só volta para o login -- sem gerar ?next=/auth/logout.
    if not current_user.is_authenticated:
        return redirect(url_for('auth.login'))
    logger.info(f"Logout -- usuario {current_user.username}")
    logout_user()
    # CORREÇÃO (achado durante os testes da Parte 2 do prompt de
    # escalabilidade/LGPD): logout_user() só remove as chaves internas
    # do Flask-Login (_user_id etc) -- NUNCA limpa o resto da sessão.
    # A flag 'lgpd_versoes_ok' (ver app.py:_exigir_aceite_lgpd_atual)
    # ficava sobrevivendo no cookie de sessão depois do logout. Em um
    # navegador/dispositivo compartilhado, isso permitia que a PRÓXIMA
    # pessoa a logar ali (ex.: um aluno recém-criado pelo professor,
    # no mesmo navegador que o professor acabou de usar) pulasse o
    # gate obrigatório de aceite de Termos/Política, "herdando" o
    # status de quem usou o dispositivo antes -- mesmo nunca tendo
    # aceitado nada. Removendo a flag aqui, cada login volta a
    # verificar o aceite do zero para o usuário que está entrando.
    session.pop('lgpd_versoes_ok', None)
    # Categoria própria 'logout' (renderizada como alerta info em
    # templates/base.html): no mobile o aviso é escondido por CSS
    # (.alert-logout), no desktop continua aparecendo normalmente.
    flash('Você saiu do sistema', 'logout')
    return redirect(url_for('auth.login'))


@auth_bp.route('/profile')
@login_required
def profile():
    return render_template('auth/profile.html', user=current_user)


@auth_bp.route('/profile/update', methods=['POST'])
@login_required
@limiter.limit("20 per hour")
def update_profile():
    try:
        nome_completo = request.form.get('nome_completo', '').strip()
        email = request.form.get('email', '').strip()
        telefone = request.form.get('telefone', '').strip()
        genero = request.form.get('genero', '').strip().upper()
        genero = genero if genero in ('M', 'F') else None

        # Peso corporal (opcional): vazio limpa; fora de 30-300 kg é recusado.
        peso_txt = (request.form.get('peso_kg') or '').strip().replace(',', '.')
        peso_kg = None
        if peso_txt:
            try:
                peso_kg = round(float(peso_txt), 3)
            except ValueError:
                peso_kg = -1
            if not 30 <= peso_kg <= 300:
                flash('Peso corporal deve estar entre 30 e 300 kg.', 'danger')
                return redirect(url_for('auth.profile'))

        # Nascimento: entra na idade usada pela Avaliação Física. Vazio não
        # apaga (a tela dela depende da data); inválido é recusado.
        nascimento = (request.form.get('data_nascimento') or '').strip()
        if nascimento:
            from services.avaliacao_fisica_service import AvaliacaoFisicaService, AvaliacaoInvalida
            try:
                nascimento = AvaliacaoFisicaService.ler_nascimento(nascimento)
            except AvaliacaoInvalida as e:
                flash(str(e), 'danger')
                return redirect(url_for('auth.profile'))

        if not email:
            flash('E-mail é obrigatório', 'danger')
            return redirect(url_for('auth.profile'))

        erro_tamanho = erro_tamanho_campos(nome_completo=nome_completo, telefone=telefone, email=email)
        # Só quando muda: telefone antigo fora do formato não impede salvar o resto.
        if not erro_tamanho and telefone != (current_user.telefone or ''):
            erro_tamanho = erro_telefone(telefone)
        if erro_tamanho:
            flash(erro_tamanho, 'danger')
            return redirect(url_for('auth.profile'))

        # Nome de usuário agora é gerado no cadastro e pode ser trocado aqui.
        # Só valida quando a pessoa MUDOU o campo: contas antigas podem ter
        # usuário fora da regra nova (maiúsculas, acento, espaço, hífen) e
        # precisam continuar salvando o resto do perfil sem perder o usuário.
        enviado = (request.form.get('username') or '').strip()
        novo_username = enviado.lower()
        if enviado and enviado != current_user.username:
            ok_username, msg_username = validar_username(novo_username)
            if not ok_username:
                flash(msg_username, 'danger')
                return redirect(url_for('auth.profile'))
            if User.username_em_uso(novo_username, exceto_id=current_user.id):
                flash('Este nome de usuário já está em uso.', 'danger')
                return redirect(url_for('auth.profile'))
            current_user.username = novo_username

        email_antigo = current_user.email
        trocou_email = email != email_antigo

        if trocou_email:
            # E-mail é o canal de recuperação de senha: quem controla o e-mail
            # controla a conta. Por isso a troca exige a senha atual (uma
            # sessão roubada ou um XSS sozinhos não bastam) e a ORDEM importa:
            # formato -> senha -> unicidade, para não revelar a alguém que
            # não provou a senha quais e-mails já têm conta.
            email_valido, resultado = validar_email(email)
            if not email_valido:
                flash(resultado, 'danger')
                return redirect(url_for('auth.profile'))

            if not current_user.check_password(request.form.get('senha_atual', '')):
                logger.warning(
                    "Troca de e-mail recusada: senha atual incorreta (user_id=%s, ip=%s)",
                    current_user.id, request.remote_addr,
                )
                flash('Para alterar o e-mail, informe sua senha atual corretamente.', 'danger')
                return redirect(url_for('auth.profile'))

            if User.buscar_por_email(email, exceto_id=current_user.id):
                flash('Este e-mail já está em uso', 'danger')
                return redirect(url_for('auth.profile'))

        current_user.nome_completo = nome_completo or None
        current_user.email = email
        if trocou_email:
            # O novo endereço precisa provar que é do usuário (os links
            # enviados ao e-mail antigo já deixam de valer sozinhos: o token
            # carrega o e-mail).
            current_user.email_verificado_em = None
        current_user.telefone = telefone or None
        current_user.genero = genero
        if nascimento:
            current_user.data_nascimento = nascimento
        # Peso: alterado aqui vira a pesagem de hoje (histórico em
        # pesos_corporais, services/peso_service.py), e User.peso_kg segue
        # a pesagem mais recente. Campo vazio desfaz a pesagem de hoje (o
        # histórico antigo fica; pesagens se apagam uma a uma em Estatísticas).
        peso_para_registrar = None
        limpar_peso = False
        if 'peso_kg' in request.form:
            atual = float(current_user.peso_kg) if current_user.peso_kg is not None else None
            if peso_kg is not None and peso_kg != atual:
                peso_para_registrar = peso_kg
            elif peso_kg is None and atual is not None:
                limpar_peso = True

        if current_user.tipo_usuario == 'aluno':
            # Checkbox desmarcado não vem no POST -- ausência = False.
            novo_valor = 'aparecer_no_ranking' in request.form
            if novo_valor != current_user.aparecer_no_ranking:
                current_user.aparecer_no_ranking = novo_valor
                # Opt-out de privacidade precisa valer na hora -- não dá
                # pra esperar o TTL de 5min do cache do ranking geral.
                CacheService.invalidate("ranking:geral:30d")

        if peso_para_registrar is not None or limpar_peso:
            from services.peso_service import PesoService
            if limpar_peso:
                PesoService.limpar_peso_atual(current_user.id, commit=False)
            else:
                PesoService.registrar(current_user.id, peso_para_registrar, origem='perfil', commit=False)

        db.session.commit()

        if trocou_email:
            _avisar_troca_de_email(current_user, email_antigo, email)
            if _enviar_email_verificacao(current_user):
                flash('Perfil atualizado! Enviamos um link de confirmação para o novo '
                      'e-mail. Confirme para continuar usando o FitLog.', 'success')
            else:
                flash('Perfil atualizado, mas não conseguimos enviar o link de confirmação '
                      'agora. Peça um novo na tela de confirmação de e-mail.', 'warning')
        else:
            flash('Perfil atualizado com sucesso!', 'success')
    except Exception:
        db.session.rollback()
        logger.exception("Erro ao atualizar perfil")
        flash('Erro ao atualizar perfil. Tente novamente.', 'danger')

    return redirect(url_for('auth.profile'))


@auth_bp.route('/change-password', methods=['POST'])
@login_required
@limiter.limit("10 per hour")
def change_password():
    current_password = request.form.get('current_password', '')
    new_password = request.form.get('new_password', '')
    confirm_password = request.form.get('confirm_password', '')

    if not current_password or not new_password or not confirm_password:
        flash('Todos os campos são obrigatórios', 'danger')
        return redirect(url_for('auth.profile'))

    if new_password != confirm_password:
        flash('As senhas não coincidem', 'danger')
        return redirect(url_for('auth.profile'))

    ok_nova, msg_nova = validar_senha(new_password, username=current_user.username, email=current_user.email,
                                       rigida=current_user.is_admin)
    if not ok_nova:
        flash(msg_nova, 'danger')
        return redirect(url_for('auth.profile'))

    if not current_user.check_password(current_password):
        flash('Senha atual incorreta', 'danger')
        return redirect(url_for('auth.profile'))

    current_user.set_password(new_password)
    db.session.commit()
    logger.info(f"Senha alterada -- usuario {current_user.username}")
    # A troca derruba todas as sessões abertas (session_version). Este
    # aparelho acabou de provar a senha: continua conectado, só ele.
    login_user(current_user._get_current_object(), remember=session.permanent)
    session['sv'] = current_user.session_version
    flash('Senha alterada! Os outros aparelhos foram desconectados.', 'success')
    return redirect(url_for('auth.profile'))
import math
import os
import re
import sys
import time
import secrets
import logging
from logging.handlers import RotatingFileHandler

import click
import sentry_sdk
from sentry_sdk.integrations.flask import FlaskIntegration

from flask import Flask, jsonify, render_template, request
from sqlalchemy.exc import DataError

from config import get_config
from models import db, User

from extensions import login_manager, csrf, limiter, cache, compress

# Teto de páginas de professores listadas no sitemap.xml (ver sitemap_xml).
SITEMAP_LIMITE_PROFESSORES = 5000


# =============================================================
# LOGS
# =============================================================
def setup_logging(app):
    log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
    os.makedirs(log_dir, exist_ok=True)

    log_path = os.path.join(log_dir, 'fitlog.log')

    formatter = logging.Formatter(
        '%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]'
    )

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=10_485_760,
        backupCount=10,
        encoding='utf-8'
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)

    # RotatingFileHandler sozinho não é suficiente no Railway: o volume
    # onde logs/fitlog.log é escrito não é coletado pela plataforma, só
    # stdout/stderr do processo do Gunicorn são. Sem um handler para
    # stream, logger.exception(...) e afins não aparecem no painel de
    # logs do Railway -- só localmente, no arquivo.
    # INFO/WARNING vão para stdout e ERROR+ para stderr: a Railway marca
    # tudo que sai em stderr como severidade "error", o que fazia cada
    # linha INFO aparecer como erro e atrapalhava filtros e alertas.
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    stream_handler.setLevel(logging.INFO)
    stream_handler.addFilter(lambda record: record.levelno < logging.ERROR)
    error_handler = logging.StreamHandler(sys.stderr)
    error_handler.setFormatter(formatter)
    error_handler.setLevel(logging.ERROR)

    # CRÍTICO: os dois handlers acima são anexados no logger RAIZ do
    # Python (logging.getLogger(), sem nome), não em app.logger. Todo
    # módulo do projeto usa o padrão `logger = logging.getLogger(__name__)`
    # (services/, routes/, utils/) -- isso cria um logger com nome
    # próprio (ex: "services.billing_service"), numa hierarquia
    # DIFERENTE da de app.logger, que só existiria se algum ancestral
    # dele tivesse handler configurado. Configurar só em app.logger (como
    # era antes) deixava logger.info(...) de QUALQUER lugar fora deste
    # arquivo INVISÍVEL tanto no Railway quanto no arquivo local -- só
    # logger.warning()+ aparecia, via o handler de último recurso do
    # próprio Python (logging.lastResort, que só cobre WARNING+), o que
    # mascarou esse buraco por um bom tempo (foi o que impediu
    # diagnosticar direito os webhooks do Asaas por várias rodadas).
    # Configurar no logger raiz cobre app.logger também, por propagação
    # -- não precisa mais configurar os dois separadamente.
    root_logger = logging.getLogger()
    # Evita duplicar handlers se create_app() rodar mais de uma vez no
    # mesmo processo (acontece na suíte de testes, um app por teste).
    if not any(getattr(h, '_fitlog_root_handler', False) for h in root_logger.handlers):
        file_handler._fitlog_root_handler = True
        stream_handler._fitlog_root_handler = True
        error_handler._fitlog_root_handler = True
        root_logger.addHandler(file_handler)
        root_logger.addHandler(stream_handler)
        root_logger.addHandler(error_handler)
    root_logger.setLevel(logging.INFO)

    # O Flask anexa seu próprio handler padrão em app.logger na
    # primeira vez que ele é acessado (comportamento antigo, anterior a
    # esta correção também) -- sem remover, toda chamada via
    # app.logger especificamente (só dentro deste arquivo) sai
    # duplicada: uma vez no formato do Flask, outra no nosso. Módulos
    # que usam logging.getLogger(__name__) (todo o resto do código)
    # não têm esse problema, só propagam pro root uma vez.
    app.logger.handlers.clear()

    app.logger.info('FitLog iniciado')


# =============================================================
# ADMIN INICIAL (SEGURADO)
# =============================================================
def _criar_admin_inicial(app):
    try:
        admin_password = os.getenv('ADMIN_PASSWORD', '').strip()
        # DEBUG=True (dev) e TESTING=True (testes/CI) contam como "não
        # produção". TestingConfig só define TESTING, não DEBUG — se
        # checássemos só DEBUG, o ambiente de testes seria tratado como
        # produção e a suíte exigiria ADMIN_PASSWORD para rodar.
        em_producao = not (app.config.get('DEBUG', False) or app.config.get('TESTING', False))

        if not admin_password:
            if em_producao:
                # Em produção, NÃO geramos e escondemos uma senha em log —
                # o log pode ser exposto, versionado por engano, ou lido
                # por qualquer pessoa com acesso ao servidor/observabilidade.
                # Exigimos a variável explicitamente, como já fazemos com
                # SECRET_KEY em config.py.
                app.logger.error(
                    "ADMIN_PASSWORD não definida em produção. Nenhum usuário "
                    "admin foi criado. Defina ADMIN_PASSWORD e reinicie a aplicação."
                )
                return

            # Em desenvolvimento, geramos uma senha temporária, mas ela vai
            # apenas para o console (stdout) — nunca para o arquivo de log
            # persistente em logs/fitlog.log.
            admin_password = secrets.token_urlsafe(16)
            print(
                "\n" + "=" * 60 +
                f"\nADMIN (dev) criado -> usuário: admin | senha: {admin_password}" +
                "\n" + "=" * 60 + "\n"
            )
            app.logger.info("Usuário admin criado com senha temporária (exibida somente no console).")

        elif len(admin_password) < 12:
            raise ValueError("ADMIN_PASSWORD precisa ter pelo menos 12 caracteres")

        # O e-mail do admin vem do ambiente. Antes era fixo em
        # 'admin@fitlog.com' -- domínio que não é do FitLog --, e a
        # recuperação de senha mandaria o link para quem controla aquele
        # domínio. Em produção é obrigatório; em dev/testes usa um
        # endereço local que não recebe e-mail.
        admin_email = os.getenv('ADMIN_EMAIL', '').strip().lower()
        if not admin_email:
            if em_producao:
                app.logger.error(
                    "ADMIN_EMAIL não definida em produção. Nenhum usuário "
                    "admin foi criado. Defina ADMIN_EMAIL (um e-mail seu) e "
                    "reinicie a aplicação."
                )
                return
            admin_email = 'admin@localhost'

        admin = User(
            username='admin',
            email=admin_email,
            is_admin=True
        )

        admin.set_password(admin_password)

        db.session.add(admin)
        db.session.commit()

    except Exception:
        app.logger.exception("Erro ao criar admin inicial")


# E-mail com que o admin inicial era criado até 11/2026. O domínio não é do
# FitLog: se um admin ainda usa esse endereço, quem controla o domínio
# poderia receber e-mails destinados a ele.
EMAIL_ADMIN_PADRAO_ANTIGO = 'admin@fitlog.com'


def _alertar_admin_com_email_padrao(app):
    """Loga um erro a cada inicialização enquanto algum admin usar o e-mail
    padrão antigo. A recuperação de senha por e-mail já não vale para
    admins (routes/auth_routes.py), mas o e-mail certo continua importante
    para avisos e para identificar a conta."""
    admins = User.query.filter(
        User.is_admin.is_(True),
        db.func.lower(User.email) == EMAIL_ADMIN_PADRAO_ANTIGO,
    ).all()
    for admin in admins:
        app.logger.error(
            "Conta admin ID %s usa o e-mail padrão %s, de um domínio que não é "
            "do FitLog. Troque por um e-mail seu em Admin > Contas.",
            admin.id, EMAIL_ADMIN_PADRAO_ANTIGO,
        )


# =============================================================
# FACTORY
# =============================================================
# Formato aceito pela rota /exercicios-media (ver exercicios_media abaixo).
_MEDIA_EXERCICIO_RE = re.compile(
    r"^(?:[A-Za-z0-9_.-]+/){0,2}[A-Za-z0-9_.-]+\.(?:gif|jpe?g|png|webp|mp4|webm)\Z"
)


def _limite_midia():
    """Limite das rotas de mídia (GIFs dos exercícios e fotos de professores).

    Cada GIF contava na cota geral de 300 req/hora por usuário (2000/dia), e uma
    tela com muitos exercícios novos esgotava a cota -- aí as páginas e as
    próprias imagens passavam a dar 429. Com limite próprio e folgado, só a
    PRIMEIRA carga de cada arquivo conta (o navegador guarda por 1 ano:
    Cache-Control immutable). Ajustável pela variável de ambiente LIMITE_MIDIA.

    Precisa ser UMA função de módulo: o Limiter é global e deduplica limites
    iguais; um lambda novo a cada create_app (os testes criam um app por teste)
    acumulava limites repetidos e a mesma requisição contava várias vezes.
    """
    from flask import current_app
    return current_app.config.get("LIMITE_MIDIA", "3000 per hour")


def create_app(config_class=None):

    if config_class is None:
        config_class = get_config()

    sentry_dsn = os.environ.get('SENTRY_DSN')
    if sentry_dsn:
        sentry_sdk.init(
            dsn=sentry_dsn,
            integrations=[FlaskIntegration()],
            environment=os.environ.get('FLASK_ENV', 'production'),
            traces_sample_rate=0.1,
            send_default_pii=False,
        )

    app = Flask(__name__)
    app.config.from_object(config_class)

    # Id grande demais na URL é 404, não erro 500 (ver utils/conversores.py)
    from utils.conversores import IdConverter
    app.url_map.converters['int'] = IdConverter

    # IP real do cliente atrás do proxy do Railway. Sem isso request.remote_addr
    # é o IP interno do proxy (100.64.0.x) e todo rate limit "por IP" (login,
    # reset de senha, contato público) agrupa gente diferente no mesmo balde.
    # Desligado por padrão (TRUSTED_PROXY_COUNT ausente/0 = comportamento
    # atual): defina a variável com o NÚMERO de proxies confiáveis à frente do
    # app -- valor maior que o real permite forjar o IP via X-Forwarded-For.
    try:
        proxies_confiaveis = int(os.environ.get("TRUSTED_PROXY_COUNT", "0") or 0)
    except ValueError:
        proxies_confiaveis = 0
    if proxies_confiaveis > 0:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies_confiaveis, x_proto=0, x_host=0, x_port=0, x_prefix=0)

    # Mesmo critério usado em _criar_admin_inicial() e no init_db()
    # abaixo, além dos headers de segurança mais adiante -- um único
    # cálculo, reaproveitado, para não divergir entre os pontos que
    # decidem "estamos em produção?".
    em_producao = not (app.config.get('DEBUG', False) or app.config.get('TESTING', False))

    # config básica
    app.config['JSON_AS_ASCII'] = False
    app.config['TEMPLATES_AUTO_RELOAD'] = True
    app.json.ensure_ascii = False

    # ---------------------------------------------------------------
    # CACHE-BUSTING PARA ESTÁTICOS
    # ---------------------------------------------------------------
    # SEND_FILE_MAX_AGE_DEFAULT (config.py) manda o navegador guardar
    # JS/CSS em cache por 1 dia -- ótimo para performance, mas sem
    # versionamento no nome do arquivo, qualquer deploy que altere um
    # .js/.css existente fica "invisível" pro navegador de quem já
    # tinha aberto o site: ele continua servindo a versão antiga do
    # cache local até o cache expirar ou um refresh forçado (Ctrl+Shift+R).
    #
    # `static_v('js/arquivo.js')` resolve isso adicionando `?v=<mtime>`
    # na URL -- o navegador trata URL diferente como recurso diferente,
    # então uma mudança no arquivo (mtime novo) automaticamente vira
    # cache-miss, sem precisar renomear nada nem esperar expirar.
    # Uso no template: {{ static_v('js/admin-monitoramento.js') }}
    # em vez de {{ url_for('static', filename='js/admin-monitoramento.js') }}.
    #
    # A versão é um hash do CONTEÚDO, não o mtime: no build do Railway
    # todos os arquivos ganham o mesmo mtime, então cada deploy mudava a
    # URL de TODOS os estáticos e o celular baixava tudo de novo (~25
    # arquivos), travando a primeira tela por segundos. Com o hash, só o
    # que mudou de verdade é baixado de novo. O hash fica em memória,
    # recalculado só se o mtime/tamanho mudar.
    _versoes_estaticos = {}

    # Arquivo estático não grava nem renova o cookie de sessão. O
    # Flask-Login lê a sessão em todo pedido (_update_remember_cookie),
    # o que fazia CSS/JS saírem com "Vary: Cookie" e às vezes Set-Cookie:
    # com isso o Cloudflare não guardava os estáticos e cada arquivo ia
    # até o servidor. A sessão continua sendo renovada pelas páginas.
    # A mídia pública (imagens/GIFs dos exercícios e fotos dos professores)
    # entra na mesma regra: sem isso ela saía com "Vary: Cookie" e o
    # Cloudflare respondia BYPASS, buscando cada arquivo no bucket de novo
    # (0,4 a 1 s por imagem, visto em produção em 04/12/2026).
    from flask.sessions import SecureCookieSessionInterface

    _SEM_SESSAO = {'static', 'exercicios_media', 'professores_media'}

    class _SessaoSemEstaticos(SecureCookieSessionInterface):
        def save_session(self, app_, session, response):
            if request.endpoint in _SEM_SESSAO:
                return
            return super().save_session(app_, session, response)

    app.session_interface = _SessaoSemEstaticos()

    def _versao_estatico(caminho_completo):
        try:
            st = os.stat(caminho_completo)
        except OSError:
            return '0'  # arquivo não encontrado -- não quebra o template
        chave = (caminho_completo, st.st_mtime_ns, st.st_size)
        versao = _versoes_estaticos.get(chave)
        if versao is None:
            import hashlib
            with open(caminho_completo, 'rb') as f:
                versao = hashlib.md5(f.read(), usedforsecurity=False).hexdigest()[:10]
            _versoes_estaticos[chave] = versao
        return versao

    def static_v(filename):
        from flask import url_for
        caminho_completo = os.path.join(app.static_folder, filename)
        return f"{url_for('static', filename=filename)}?v={_versao_estatico(caminho_completo)}"

    app.jinja_env.globals['static_v'] = static_v

    # T4: meta de séries × repetições da ficha (tela de registro)
    from utils.meta_treino import formatar_meta, formatar_reps, sugestao_progressao
    app.jinja_env.globals['formatar_meta'] = formatar_meta
    app.jinja_env.globals['formatar_reps'] = formatar_reps
    app.jinja_env.globals['sugestao_progressao'] = sugestao_progressao

    # SEO: URL absoluta e canônica da página atual (ou de um caminho
    # explícito). Usa APP_BASE_URL (config.py) como origem confiável em
    # vez do header Host recebido -- mesmo motivo de segurança já
    # documentado ali (Host Header Injection): um Host forjado não pode
    # forçar um <link rel="canonical"> ou og:url apontando para outro
    # domínio. Sem APP_BASE_URL configurada (dev local), cai para
    # request.host_url -- comportamento antigo, sem quebrar nada.
    # Uso no template: {{ canonical_url() }} ou {{ canonical_url('/x') }}.
    def canonical_url(caminho=None):
        from flask import request as flask_request
        base = app.config.get('APP_BASE_URL')
        base = base.rstrip('/') if base else flask_request.host_url.rstrip('/')
        return f"{base}{caminho if caminho is not None else flask_request.path}"

    app.jinja_env.globals['canonical_url'] = canonical_url

    # extensões
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    cache.init_app(app)
    compress.init_app(app)

    login_manager.login_view = 'auth.login'
    # Sem mensagem de flash ao redirecionar pra tela de login (o
    # Flask-Login só usa flash() se login_message não for None).
    login_manager.login_message = None

    @login_manager.user_loader
    def load_user(user_id):
        from flask import session as flask_session

        # Formato atual: "<id>.<session_version>" (ver User.get_id). A
        # versão viaja junto do identificador, então vale tanto para o
        # cookie de sessão quanto para o cookie "remember" -- este último
        # recria a sessão do zero (sem 'sv'), e é isso que derrubava o
        # login no PWA reaberto.
        uid, tem_versao, versao = str(user_id).partition('.')
        try:
            user = db.session.get(User, int(uid))
        except (ValueError, TypeError):
            return None
        if user is None:
            return None

        # CORREÇÃO 10 (hardening de segurança): invalida sessões antigas
        # após troca de senha. Não é uma query extra -- o usuário já é
        # buscado em toda requisição autenticada por causa do próprio
        # Flask-Login; só comparamos o contador que já veio junto.
        if tem_versao:
            if str(user.session_version or 0) != versao:
                return None
            return user

        # Formato legado (id puro, de sessões emitidas antes desta
        # mudança): mantém a checagem pelo 'sv' da sessão. Essas sessões
        # são reemitidas no formato novo no próximo login.
        if flask_session.get('sv') != user.session_version:
            return None
        return user

    setup_logging(app)

    # =============================================================
    # DB INIT (SEGURO PARA RAILWAY)
    # =============================================================
    def init_db():
        try:
            if em_producao:
                # Em produção o schema é responsabilidade do Alembic:
                # "alembic upgrade head" roda no Pre-Deploy Command do
                # serviço web no Railway (configurado no painel; a linha
                # "release:" do Procfile é ignorada pelo Railway). Se a
                # migração falha, o deploy é barrado.
                # Chamar create_all() aqui também mascararia uma
                # migração que falhou: a tabela nasceria sem passar
                # pelo Alembic, sem revisão registrada, e o schema real
                # divergiria do histórico de migrações sem nenhum aviso.
                pass
            else:
                # Dev/testes não têm fase de release rodando migração
                # nenhuma -- create_all() continua sendo o jeito mais
                # simples de ter o schema pronto localmente/na suíte.
                db.create_all()

            try:
                if User.query.first() is None:
                    _criar_admin_inicial(app)
                _alertar_admin_com_email_padrao(app)
            except Exception:
                app.logger.exception("Erro ao verificar admin")

        except Exception:
            app.logger.exception("Erro DB no startup")

    with app.app_context():
        init_db()

    # =============================================================
    # BLUEPRINTS
    # =============================================================
    from routes import register_all_routes
    register_all_routes(app)

    # =============================================================
    # LGPD -- reaceite de Termos/Política quando a versão vigente muda
    # =============================================================
    # Só intercepta navegação de página (GET) -- nunca POSTs/JSON (fetch
    # do FitBot, formulários de ação etc.), pra não quebrar nenhuma
    # chamada AJAX existente com um redirect inesperado. O próprio
    # fluxo de aceite (rota privacidade.aceite) e as rotas de auth
    # (login/logout/registro) ficam de fora, senão ninguém conseguiria
    # nem chegar na tela de aceite.
    @app.before_request
    def _exigir_aceite_lgpd_atual():
        from flask import request as flask_request, session as flask_session, redirect as flask_redirect, url_for as flask_url_for
        from flask_login import current_user as flask_current_user
        from services.privacidade_service import PrivacidadeService

        if flask_request.method != 'GET':
            return None
        # Endpoint antes do current_user: carregar o usuário bate no banco e
        # mexe na sessão (Set-Cookie), e isso rodava para CADA arquivo
        # estático -- o Cloudflare não guarda resposta com Set-Cookie.
        endpoint = flask_request.endpoint or ''
        if endpoint in ('static', 'health', 'health_db') or endpoint.startswith('privacidade.') or endpoint.startswith('auth.'):
            return None
        if not flask_current_user.is_authenticated:
            return None

        chave_atual = PrivacidadeService.chave_versoes_atuais()
        if flask_session.get('lgpd_versoes_ok') == chave_atual:
            return None

        if PrivacidadeService.precisa_aceitar_algum(flask_current_user.id):
            return flask_redirect(flask_url_for('privacidade.aceite', next=flask_request.full_path.rstrip('?')))

        # Já está em dia -- guarda na sessão pra não bater no banco de
        # novo a cada request, até a próxima mudança de versão.
        flask_session['lgpd_versoes_ok'] = chave_atual
        return None

    # =============================================================
    # Verificação de e-mail -- conta nova só usa o app depois de confirmar
    # =============================================================
    # Diferente do hook de LGPD, este também barra POST/JSON (a conta ainda
    # não provou que o e-mail é dela -- não pode agir). Ficam de fora só o
    # fluxo de confirmação/auth, os termos/privacidade (inclui exportar e
    # excluir a própria conta, direito LGPD) e arquivos estáticos/health.
    @app.before_request
    def _exigir_email_verificado():
        from flask import request as flask_request, redirect as flask_redirect, url_for as flask_url_for, jsonify as flask_jsonify
        from flask_login import current_user as flask_current_user
        from services.email_verificacao_service import EmailVerificacaoService

        endpoint = flask_request.endpoint or ''
        if endpoint in ('static', 'health', 'health_db') or endpoint.startswith('privacidade.') or endpoint.startswith('auth.'):
            return None
        if not flask_current_user.is_authenticated:
            return None
        # Conta nova tem CARENCIA_DIAS para confirmar: usa o app na hora e
        # só FitBot/assinatura ficam travados (ver email_verificacao_service).
        if not EmailVerificacaoService.bloqueia_endpoint(flask_current_user, endpoint):
            return None
        if flask_request.method == 'GET' and not flask_request.path.startswith('/api/'):
            return flask_redirect(flask_url_for('auth.verificar_email_pendente'))
        mensagem = 'Confirme seu e-mail para usar este recurso. Enviamos o link quando você criou a conta.'
        # "resposta"/"ok" para o chat do FitBot exibir a mensagem.
        return flask_jsonify({'erro': mensagem, 'resposta': mensagem, 'ok': False}), 403

    @app.before_request
    def _recusar_caractere_nulo():
        """Texto com o caractere nulo só chega de robô procurando falha, e o
        Postgres não grava. Recusa aqui, para todo formulário e busca (JSON:
        utils.validators.corpo_json_objeto)."""
        from flask import abort, request as flask_request
        if '%00' in flask_request.query_string.decode('latin-1') or any(
                '\x00' in v for _, v in flask_request.form.items(multi=True)):
            abort(400)

    @app.context_processor
    def _aviso_erro_carregamento():
        """Faixa "não foi possível carregar" quando algum serviço tratou
        um erro nesta requisição (BaseService.handle_error marca o
        request) -- sem isto a tela vinha vazia ("nenhum treino") sem
        explicar."""
        from flask import has_request_context, request as flask_request
        return {'erro_carregamento': has_request_context()
                and bool(flask_request.environ.get('fitlog.erro_tratado'))}

    @app.context_processor
    def _aviso_confirmar_email():
        """Faixa "confirme seu e-mail" no topo durante a carência."""
        from flask_login import current_user as flask_current_user
        from services.email_verificacao_service import EmailVerificacaoService
        try:
            if (flask_current_user.is_authenticated
                    and EmailVerificacaoService.precisa_verificar(flask_current_user)
                    and EmailVerificacaoService.em_carencia(flask_current_user)):
                return {'confirmar_email_dias': EmailVerificacaoService.dias_restantes_carencia(flask_current_user)}
        except Exception:
            app.logger.exception("Falha ao montar o aviso de confirmação de e-mail")
        return {'confirmar_email_dias': None}

    # =============================================================
    # Financeiro do admin -- desbloqueio cai ao sair da área
    # =============================================================
    # A reautenticação de /admin/financeiro (ver routes/financeiro_routes.py)
    # não tem tolerância de tempo: ela vale enquanto o admin continua
    # dentro da própria área financeira (recarregar a página ou trocar
    # o filtro de datas via fetch() não deve pedir senha de novo), mas
    # cai assim que ele visita qualquer página FORA desse blueprint --
    # "saiu da tela pra voltar tem que digitar a senha de novo". Só
    # intercepta GET (mesma razão do hook de LGPD acima: não quebrar
    # POSTs/fetch existentes).
    @app.before_request
    def _financeiro_expira_ao_sair():
        from flask import request as flask_request, session as flask_session

        if flask_request.method != 'GET':
            return None
        endpoint = flask_request.endpoint or ''
        if endpoint == 'static' or endpoint.startswith('financeiro.'):
            return None
        # Só uma NAVEGAÇÃO de página de verdade conta como "saiu da
        # área". Chamadas em segundo plano (fetch/XHR) que rodam em
        # toda tela -- como o sino de notificações (/api/notificacoes)
        # -- NÃO podem derrubar o desbloqueio: antes elas apagavam a
        # flag enquanto o admin ainda estava no painel e a próxima
        # troca de período caía na tela de usuário e senha.
        sec_fetch_mode = flask_request.headers.get('Sec-Fetch-Mode')
        if sec_fetch_mode:
            if sec_fetch_mode != 'navigate':
                return None
        elif (flask_request.path.startswith('/api/')
              or 'text/html' not in flask_request.headers.get('Accept', '')):
            # Navegadores sem Sec-Fetch-*: cai no Accept / prefixo /api/.
            return None
        flask_session.pop('financeiro_desbloqueado', None)
        return None

    # =============================================================
    # TELAS MAIS ACESSADAS (relatório agregado do admin)
    # =============================================================
    # Conta cada navegação de página bem-sucedida (GET, 200) por
    # endpoint+papel+dia -- ver services/acesso_tela_service.py e
    # models.AcessoTela. Best-effort (nunca quebra a resposta normal)
    # e propositalmente depois de calcular a resposta (after_request),
    # não antes, pra só contar o que realmente terminou em página
    # renderizada (200), não erros/redirects.
    @app.after_request
    def _registrar_acesso_tela(response):
        try:
            from flask import request as flask_request
            from flask_login import current_user as flask_current_user
            from services.acesso_tela_service import AcessoTelaService

            endpoint = flask_request.endpoint or ""
            if (
                flask_request.method == "GET"
                and response.status_code == 200
                and AcessoTelaService.deve_contar(endpoint, flask_request.path)
            ):
                papel = "anonimo"
                if flask_current_user.is_authenticated:
                    papel = "admin" if flask_current_user.is_admin else flask_current_user.tipo_usuario
                AcessoTelaService.registrar_acesso(endpoint, papel)
        except Exception:
            logging.getLogger(__name__).exception("AcessoTela: falha no hook de contagem")
        return response

    # =============================================================
    # COMANDOS CLI (admin inicial)
    # =============================================================
    # Alternativa a manter ADMIN_PASSWORD como variável de ambiente
    # permanente no serviço web -- essa variável só é lida uma vez
    # (_criar_admin_inicial só roda se User.query.first() is None,
    # ver create_app acima), então em qualquer ambiente que já tem
    # usuários (como produção, hoje) ela fica exposta no processo que
    # serve requisições públicas sem servir mais pra nada. Rodar
    # "flask criar-admin-inicial" manualmente, uma vez, num ambiente
    # novo (produção ou staging) que ainda não tem nenhum usuário --
    # a senha é digitada na hora (não fica em nenhuma variável
    # persistida) e nunca aparece no terminal graças ao hide_input.
    @app.cli.command("criar-admin-inicial")
    def criar_admin_inicial_cli():
        """Cria o usuário admin inicial (mesma lógica/validações de
        _criar_admin_inicial, usada automaticamente em dev/testes) sem
        precisar de ADMIN_PASSWORD como variável de ambiente
        permanente. Não faz nada se já existir algum usuário."""
        if User.query.first() is not None:
            print("Já existe pelo menos um usuário no banco -- nada a fazer.")
            return
        email = os.getenv('ADMIN_EMAIL', '').strip() or click.prompt("E-mail do admin (um e-mail seu)")
        senha = click.prompt(
            "Senha do admin (mínimo 12 caracteres)",
            hide_input=True, confirmation_prompt=True,
        )
        # Reaproveita _criar_admin_inicial (validação de tamanho,
        # criação do User, etc.) passando e-mail e senha só em memória,
        # pelo tempo da chamada.
        email_antes = os.environ.get('ADMIN_EMAIL')
        os.environ['ADMIN_PASSWORD'] = senha
        os.environ['ADMIN_EMAIL'] = email
        try:
            _criar_admin_inicial(app)
        finally:
            os.environ.pop('ADMIN_PASSWORD', None)
            if email_antes is None:
                os.environ.pop('ADMIN_EMAIL', None)
            else:
                os.environ['ADMIN_EMAIL'] = email_antes
        if User.query.first() is not None:
            print("Admin criado com sucesso.")
        else:
            print("Não foi possível criar o admin -- ver o log de erro acima.")

    # Admins não recuperam a senha por e-mail (routes/auth_routes.py:
    # quem controlasse a caixa de e-mail tomaria a conta mais poderosa do
    # sistema). Este comando é o caminho: roda de dentro do servidor, ex.
    # `railway ssh` no serviço fitlog e depois `flask redefinir-senha-admin`.
    # A senha é digitada na hora e nunca aparece no terminal.
    @app.cli.command("redefinir-senha-admin")
    @click.argument("username")
    def redefinir_senha_admin_cli(username):
        """Define uma nova senha para um usuário admin (mínimo 12 caracteres)
        e encerra as sessões abertas dele."""
        admin = User.query.filter_by(username=username).first()
        if admin is None or not admin.is_admin:
            print("Nenhum admin com esse username.")
            raise SystemExit(1)
        senha = click.prompt(
            "Nova senha (mínimo 12 caracteres)",
            hide_input=True, confirmation_prompt=True,
        )
        if len(senha) < 12:
            print("A senha precisa ter pelo menos 12 caracteres. Nada foi alterado.")
            raise SystemExit(1)
        admin.set_password(senha)  # também incrementa session_version
        admin.falhas_login = 0
        admin.login_bloqueado_ate = None
        db.session.commit()
        app.logger.warning("Senha do admin ID %s redefinida pela linha de comando", admin.id)
        print("Senha redefinida. As sessões abertas dessa conta foram encerradas.")

    # =============================================================
    # COMANDOS CLI (cobrança/assinatura)
    # =============================================================
    # Rodar via Railway Cron (ou qualquer scheduler externo) apontando
    # pra "flask billing-expirar-carencias" / "flask billing-verificar-tiers"
    # -- ver services/billing_service.py. Não existe scheduler embutido
    # no processo web (gunicorn já roda com múltiplos workers; um job
    # dentro do próprio processo rodaria uma vez por worker).
    @app.cli.command("billing-expirar-carencias")
    def billing_expirar_carencias():
        """Move para 'blocked' assinaturas com carência de pagamento
        atrasado vencida, inicia a carência de quem pagou via Pix e
        passou do período de ~1 mês sem renovar (Pix não avisa atraso
        via webhook, diferente de cartão -- ver
        BillingService.expirar_pix_vencidos), e finaliza cancelamentos
        de cartão agendados cujo período já pago já passou (ver
        BillingService.finalizar_cancelamentos_agendados). Rodar a
        cada hora."""
        from services.billing_service import BillingService
        from utils.cron_utils import executar_etapas
        resultados, falhas = executar_etapas([
            ('expirar_pix_vencidos', BillingService.expirar_pix_vencidos),
            ('expirar_carencias_vencidas', BillingService.expirar_carencias_vencidas),
            ('finalizar_cancelamentos_agendados', BillingService.finalizar_cancelamentos_agendados),
        ])
        print(f"{resultados.get('expirar_pix_vencidos', 0)} assinatura(s) Pix movida(s) para past_due por período vencido.")
        print(f"{resultados.get('expirar_carencias_vencidas', 0)} assinatura(s) movida(s) para blocked.")
        print(f"{resultados.get('finalizar_cancelamentos_agendados', 0)} cancelamento(s) agendado(s) finalizado(s).")
        if falhas:
            print(f"FALHA nas etapas: {', '.join(falhas)}", file=sys.stderr)
            raise SystemExit(1)

    @app.cli.command("billing-verificar-tiers")
    def billing_verificar_tiers():
        """Lista professores cujo tier calculado (pela contagem atual de
        alunos) difere do tier hoje associado à assinatura -- não aplica
        nada, só reporta para virar notificação/aviso antes de qualquer
        mudança de cobrança. Rodar diariamente."""
        from services.billing_service import BillingService
        mudancas = BillingService.verificar_mudancas_tier_professores()
        if not mudancas:
            print("Nenhuma mudança de tier pendente.")
            return
        for m in mudancas:
            atual = m['tier_atual'].codigo if m['tier_atual'] else 'gratuito'
            novo = m['tier_novo'].codigo if m['tier_novo'] else 'gratuito'
            print(f"professor_id={m['professor'].id} {atual} -> {novo}")
            # Também vai pro log da aplicação (auditoria: fica pesquisável
            # no Sentry/Railway com a chave tier_pendente).
            app.logger.info("tier_pendente professor_id=%s atual=%s novo=%s", m['professor'].id, atual, novo)

    @app.cli.command("billing-notificar-vencimentos")
    def billing_notificar_vencimentos():
        """Notifica (na tela de notificações in-app) quem está em
        atraso de pagamento (past_due/blocked), no ritmo: diário nos 3
        primeiros dias, a cada 3 dias nos 15 dias seguintes, e a cada
        10 dias depois disso -- enquanto continuar sem regularizar. Ver
        BillingService.notificar_vencimentos_pendentes. Rodar 1x/dia."""
        from services.billing_service import BillingService
        total = BillingService.notificar_vencimentos_pendentes()
        print(f"{total} notificação(ões) de vencimento enviada(s).")

    @app.cli.command("billing-notificar-tier-desatualizado")
    def billing_notificar_tier_desatualizado():
        """Notifica (na tela de notificações in-app) o professor cujo
        plano de gestão atual não cobre mais a quantidade de alunos que
        ele tem -- avisa a cada 7 dias enquanto não fizer upgrade. Ver
        BillingService.notificar_professores_tier_desatualizado. Rodar
        1x/dia -- pode ser junto de billing-verificar-tiers."""
        from services.billing_service import BillingService
        total = BillingService.notificar_professores_tier_desatualizado()
        print(f"{total} notificação(ões) de tier desatualizado enviada(s).")

    @app.cli.command("billing-rotina-diaria")
    def billing_rotina_diaria():
        """Rotina diária de cobrança (Railway Cron, 1x/dia): auditoria de
        tiers, aviso de tier desatualizado e aviso de vencimentos. Substitui
        o `sh -c "flask a; flask b; flask c"`, que escondia falhas porque só
        o código de saída do último comando contava. Cada etapa é isolada e
        o comando sai com código 1 se QUALQUER uma falhar."""
        from services.billing_service import BillingService
        from utils.cron_utils import executar_etapas
        resultados, falhas = executar_etapas([
            ('verificar_tiers', BillingService.verificar_mudancas_tier_professores),
            ('notificar_tier_desatualizado', BillingService.notificar_professores_tier_desatualizado),
            ('notificar_vencimentos', BillingService.notificar_vencimentos_pendentes),
            ('notificar_fim_cortesias', BillingService.notificar_fim_cortesias),
        ])
        for m in resultados.get('verificar_tiers', []):
            atual = m['tier_atual'].codigo if m['tier_atual'] else 'gratuito'
            novo = m['tier_novo'].codigo if m['tier_novo'] else 'gratuito'
            app.logger.info("tier_pendente professor_id=%s atual=%s novo=%s", m['professor'].id, atual, novo)
        print(f"{len(resultados.get('verificar_tiers', []))} mudança(s) de tier pendente(s).")
        print(f"{resultados.get('notificar_tier_desatualizado', 0)} notificação(ões) de tier desatualizado enviada(s).")
        print(f"{resultados.get('notificar_vencimentos', 0)} notificação(ões) de vencimento enviada(s).")
        print(f"{resultados.get('notificar_fim_cortesias', 0)} aviso(s) de fim de cortesia enviado(s).")
        if falhas:
            print(f"FALHA nas etapas: {', '.join(falhas)}", file=sys.stderr)
            raise SystemExit(1)

    @app.cli.command("billing-reiniciar-trials")
    @click.option("--dias", default=30, show_default=True, type=click.IntRange(1, 365),
                  help="Novo prazo de teste, contado a partir de agora.")
    @click.option("--executar", is_flag=True,
                  help="Aplica de verdade. Sem esta flag é só uma simulação (dry-run).")
    def billing_reiniciar_trials(dias, executar):
        """Reabre o teste grátis de quem está 'trialing' (trial_termina_em =
        agora + DIAS; nunca encurta um trial maior). Rodar UMA vez, logo
        antes de desligar o modo grátis, para quem se cadastrou durante o
        lançamento não chegar ao 1º dia de cobrança com o trial já vencido.
        NÃO é um cron -- é manual (railway run flask billing-reiniciar-trials)."""
        from services.billing_service import BillingService
        total = BillingService.reiniciar_trials(dias=dias, executar=executar)
        if executar:
            print(f"{total} trial(s) reiniciado(s) por {dias} dias.")
        else:
            print(f"[dry-run] {total} trial(s) seriam reiniciados por {dias} dias. Use --executar para aplicar.")

    @app.cli.command("billing-reconciliar")
    @click.option("--desde", required=True, type=click.DateTime(formats=["%Y-%m-%d"]),
                  help="Data (AAAA-MM-DD) do backup restaurado: refaz o que o Asaas registrou desde então.")
    @click.option("--executar", is_flag=True,
                  help="Aplica de verdade. Sem esta flag é só uma simulação (dry-run).")
    def billing_reconciliar(desde, executar):
        """Depois de restaurar um backup do banco: busca no Asaas os
        pagamentos confirmados e os estornos desde DESDE e aplica o que o
        banco perdeu, pelo mesmo caminho do webhook. Ver
        services/reconciliacao_asaas_service.py e backup_service/README.md.
        NÃO é um cron -- é manual (railway run flask billing-reconciliar ...)."""
        from datetime import datetime, timezone
        from services.reconciliacao_asaas_service import AsaasIndisponivelError, ReconciliacaoAsaasService
        hoje = datetime.now(timezone.utc).date()
        dia = desde.date()
        if dia > hoje or (hoje - dia).days > 90:
            print("--desde precisa estar entre hoje e 90 dias atrás.", file=sys.stderr)
            raise SystemExit(2)
        try:
            rel = ReconciliacaoAsaasService.reconciliar(dia, executar=executar)
        except AsaasIndisponivelError as exc:
            print(f"Não deu para consultar o Asaas ({exc}). Nada foi alterado; rode de novo.", file=sys.stderr)
            raise SystemExit(1)
        verbo = "aplicado(s)" if executar else "seria(m) aplicado(s)"
        print(f"{'' if executar else '[dry-run] '}Reconciliação com o Asaas desde {dia.isoformat()}")
        print(f"  Pagamentos confirmados no Asaas: {rel.pagamentos_no_asaas} "
              f"({rel.ja_registrados} já estavam no banco)")
        print(f"  Pagamentos {verbo}: {len(rel.confirmados)}")
        for pid, assinatura_id, valor, data_pg in rel.confirmados:
            print(f"    {pid}  assinatura {assinatura_id}  R$ {valor}  pago em {data_pg}")
        print(f"  Estornos/contestações {verbo}: {len(rel.estornos)}")
        for pid, assinatura_id, evento in rel.estornos:
            print(f"    {pid}  assinatura {assinatura_id}  {evento}")
        conferir = rel.orfaos or rel.assinaturas_apagadas or rel.nfse_puladas or rel.erros or rel.nao_aplicados
        if conferir:
            print("  CONFERIR À MÃO:")
        for pid, cliente, valor, data_pg in rel.orfaos:
            print(f"    pagamento {pid} (cliente {cliente}, R$ {valor}, {data_pg}) sem assinatura no banco")
        for assinatura_id, sub in rel.assinaturas_apagadas:
            print(f"    assinatura {assinatura_id}: assinatura de cartão {sub} apagada/inativa no Asaas")
        for pid, motivo in rel.nfse_puladas:
            print(f"    nota fiscal do pagamento {pid} não agendada: {motivo}")
        for pid, assinatura_id in rel.nao_aplicados:
            print(f"    pagamento {pid}: o app não aplicou na assinatura {assinatura_id} (ver o log)")
        for pid, erro in rel.erros:
            print(f"    ERRO no pagamento {pid}: {erro} (rode de novo)")
        if not executar:
            print("Nada foi alterado. Use --executar para aplicar.")
        if rel.erros:
            raise SystemExit(1)

    # =============================================================
    # COMANDOS CLI (notificações)
    # =============================================================
    # Opcional: a limpeza também roda sozinha, "de carona" no tráfego
    # normal (ver NotificacaoService.CHANCE_LIMPEZA_AUTOMATICA), então
    # não é obrigatório configurar isso no Railway Cron -- só ajuda a
    # manter a tabela pequena de forma mais previsível pra quem preferir
    # um agendamento de verdade em vez de depender de tráfego.
    @app.cli.command("notificacoes-limpar")
    def notificacoes_limpar():
        """Apaga notificações já lidas com mais de 90 dias (ver
        NotificacaoService.RETENCAO_LIDAS_DIAS). Notificações não lidas
        nunca são apagadas, não importa a idade. Rodar semanalmente."""
        from services.notificacao_service import NotificacaoService
        total = NotificacaoService.limpar_antigas()
        if total is None:
            print("Falha ao limpar notificações antigas (ver logs).")
        else:
            print(f"{total} notificação(ões) lida(s) antiga(s) removida(s).")

        # Reaproveita este mesmo cron semanal pra limpar travamentos
        # antigos (/admin/crash-logs, retenção de 30 dias) -- em vez de
        # provisionar mais um serviço de Railway Cron só pra isso.
        from services.crash_log_service import CrashLogService
        total_crashes = CrashLogService.limpar_antigas()
        if total_crashes is None:
            print("Falha ao limpar crash logs antigos (ver logs).")
        else:
            print(f"{total_crashes} crash log(s) antigo(s) removido(s).")

        # Restos de contas excluídas (LGPD): foto que o bucket não apagou na
        # hora e contas excluídas antes de a página do professor entrar na
        # exclusão. Também de carona neste cron.
        from services.privacidade_service import PrivacidadeService
        restos = PrivacidadeService.limpar_restos_de_contas_excluidas()
        print(f"{restos} conta(s) excluída(s) com dados restantes limpos.")

    @app.cli.command("crash-logs-resumo")
    @click.option("--horas", default=24, show_default=True, type=click.IntRange(1, 24 * 30),
                  help="Janela analisada, em horas até agora.")
    @click.option("--base-dias", default=7, show_default=True, type=click.IntRange(0, 30),
                  help="Dias antes da janela usados pra decidir se um problema é NOVO.")
    @click.option("--origem", type=click.Choice(["frontend", "backend"]), default=None,
                  help="Só uma origem (padrão: as duas).")
    @click.option("--limite", default=20, show_default=True, type=click.IntRange(1, 500),
                  help="Máximo de problemas listados.")
    @click.option("--json", "como_json", is_flag=True, help="Saída em JSON.")
    def crash_logs_resumo(horas, base_dias, origem, limite, como_json):
        """Resumo dos travamentos (/admin/crash-logs) agrupados por problema:
        ocorrências, usuários afetados, tela, aparelhos e se é NOVO (não
        apareceu nos dias anteriores). Só leitura. Uso: depois de um deploy
        ou pra revisar o dia -- `flask crash-logs-resumo --horas 48`."""
        import json as _json
        from services.crash_log_service import CrashLogService, FUSO_BR
        try:
            r = CrashLogService.resumo(horas=horas, base_dias=base_dias, origem=origem)
        except Exception:
            app.logger.exception("Erro ao gerar resumo de crash logs")
            print("Falha ao gerar o resumo de crash logs (ver logs).")
            raise SystemExit(1)

        def _br(dt):
            return dt.astimezone(FUSO_BR).strftime('%d/%m %H:%M')

        grupos = r['grupos'][:limite]
        if como_json:
            print(_json.dumps({
                'desde': r['desde'].isoformat(), 'ate': r['ate'].isoformat(),
                'total': r['total'], 'problemas': len(r['grupos']),
                'novos': sum(1 for g in r['grupos'] if g['novo']),
                'grupos': [dict(g, primeira=g['primeira'].isoformat(),
                                ultima=g['ultima'].isoformat(),
                                aparelhos=[f'{a} {n}' for a, n in g['aparelhos']])
                           for g in grupos],
            }, ensure_ascii=False, indent=2))
            return

        novos = sum(1 for g in r['grupos'] if g['novo'])
        print(f"Crash logs de {_br(r['desde'])} até {_br(r['ate'])} (Brasília)")
        if not r['grupos']:
            print("Nenhum travamento no período.")
            return
        print(f"{len(r['grupos'])} problema(s), {r['total']} ocorrência(s), "
              f"{novos} novo(s) (sem registro nos {r['base_dias']} dia(s) anteriores)")
        for g in grupos:
            marca = "[NOVO] " if g['novo'] else ""
            print()
            print(f"{marca}{g['origem']} {g['tipo']} -- {g['ocorrencias']}x, "
                  f"{g['usuarios']} usuário(s), {g['anonimos']} sem login")
            print(f"  {g['mensagem']}")
            print(f"  tela: {g['tela']}")
            if g['aparelhos']:
                print("  aparelhos: " + ", ".join(f"{a} {n}" for a, n in g['aparelhos']))
            print(f"  primeira {_br(g['primeira'])} · última {_br(g['ultima'])}")
        if len(r['grupos']) > limite:
            print(f"\n... e mais {len(r['grupos']) - limite} problema(s) (use --limite).")

    # =============================================================
    # COMANDOS CLI (versões de treino)
    # =============================================================
    @app.cli.command("versoes-alertar-expiracao")
    def versoes_alertar_expiracao():
        """Também aplica as fichas agendadas "quando a atual vencer" (lote 4).
        Notifica o dono de cada versão ativa com validade definida
        (VersaoGlobal.validade_meses) que está entrando na janela de
        vencimento (ver VersaoService.LIMIAR_DIAS_ALERTA_EXPIRACAO), e
        também o professor vinculado a ele, se houver. Cada expiração só
        gera um alerta (ver VersaoGlobal.alerta_expiracao_enviado_em).
        Rodar diariamente."""
        from services.versao_service import VersaoService
        from services.ficha_lote_service import FichaLoteService
        total = VersaoService.alertar_expiracoes()
        print(f"{total} versão(ões) alertada(s) por expiração próxima.")
        # Lote 4: fichas enviadas "para quando a atual vencer" entram aqui,
        # no mesmo cron diário (fitlog-cron-versoes-expiracao).
        aplicadas, canceladas = FichaLoteService.aplicar_agendadas()
        print(f"{aplicadas} ficha(s) agendada(s) aplicada(s), {canceladas} cancelada(s).")

    # =============================================================
    # COMANDOS CLI (monitoramento)
    # =============================================================
    @app.cli.command("monitoramento-capturar-snapshot")
    def monitoramento_capturar_snapshot():
        """Captura um snapshot das métricas técnicas (processo, banco,
        cache, Railway e FitBot) e grava no histórico do painel de
        monitoramento (/admin/monitoramento) -- permite ver tendência ao
        longo do tempo em vez de só o instante atual. Rodar a cada
        ~10 minutos via Railway Cron; a limpeza de snapshots antigos
        (retenção de 7 dias) roda junto, ao final."""
        from services.historico_metricas_service import HistoricoMetricasService
        ok = HistoricoMetricasService.capturar_snapshot()
        removidos = HistoricoMetricasService.limpar_antigas()
        if ok:
            print("Snapshot de métricas capturado.")
        else:
            print("Falha ao capturar snapshot de métricas (ver logs).")
        if removidos is not None:
            print(f"{removidos} snapshot(s) antigo(s) removido(s).")

    # =============================================================
    # COMANDO CLI (mapa de professores)
    # =============================================================
    @app.cli.command("geocodificar-professores")
    def geocodificar_professores():
        """Geocodifica professores visíveis no mapa com CEP mas ainda
        sem coordenadas (CEP inválido ou API fora do ar na hora do
        cadastro). Rodar a cada ~30min via Railway Cron."""
        from services.geolocalizacao_service import GeolocalizacaoService
        total = GeolocalizacaoService.geocodificar_pendentes()
        print(f"{total} professor(es) geocodificado(s).")

    # =============================================================
    # CONTEXT
    # =============================================================
    from utils.format_utils import (
        data_atual_iso,
        data_atual_formatada,
        formatar_data,
        formatar_data_para_input,
    )

    from utils.format_utils import formatar_datahora_br
    app.add_template_filter(formatar_datahora_br, 'datahora_br')
    # Números e pesos no formato brasileiro (P3): {{ x|num_br }}, {{ x|kg }}.
    from utils.format_utils import formatar_kg, formatar_numero_br, formatar_reais
    app.add_template_filter(formatar_numero_br, 'num_br')
    app.add_template_filter(formatar_reais, 'reais')
    app.add_template_filter(formatar_kg, 'kg')

    @app.context_processor
    def utility_processor():
        from datetime import datetime
        from services.configuracao_service import ConfiguracaoService
        return dict(
            data_atual_iso=data_atual_iso,
            data_atual_formatada=data_atual_formatada,
            formatar_data=formatar_data,
            formatar_data_para_input=formatar_data_para_input,
            now=datetime.now,
            google_site_verification=app.config.get('GOOGLE_SITE_VERIFICATION'),
            tela_assinatura_ativa=ConfiguracaoService.tela_assinatura_visivel(),
        )

    # =============================================================
    # HEALTH CHECK (RAILWAY)
    # =============================================================
    @app.route("/health")
    # Sem limite de requisições: o Railway consulta esta rota a cada 30 s
    # (2.880 por dia). Com o limite geral de 2.000 por dia ela passava a
    # responder 429, o Railway reiniciava o app e recusava deploy novo.
    @limiter.exempt
    def health():
        return {"status": "ok"}, 200

    @app.route("/health/db")
    def health_db():
        from sqlalchemy import text
        try:
            db.session.execute(text("SELECT 1"))
            return {"status": "ok", "database": "ok"}, 200
        except Exception:
            # Não expor host/usuário/senha/DATABASE_URL nem o traceback
            # completo na resposta HTTP -- só no log interno.
            app.logger.exception("Health check do banco falhou (/health/db)")
            return {"status": "error", "database": "unavailable"}, 503

    # =============================================================
    # SEO: robots.txt / sitemap.xml
    # =============================================================
    # Rotas dinâmicas (não arquivo estático) de propósito: as URLs
    # públicas do FitLog são poucas e conhecidas no código, então gerar
    # via rota evita manter uma segunda lista desincronizada da real.
    # robots.txt NÃO é mecanismo de segurança -- as rotas privadas
    # abaixo já são protegidas por @login_required; isso só evita que
    # crawlers gastem tempo (e apareçam nos logs) nelas.
    @app.route("/favicon.ico")
    def favicon():
        # Navegadores pedem /favicon.ico por padrão, fora de /static/.
        # Sem esta rota isso gera um 404 legítimo em todo carregamento
        # de página (visível nos logs de HTTP do Railway).
        from flask import send_from_directory
        return send_from_directory(
            os.path.join(app.static_folder, "images"),
            "favicon.ico",
            mimetype="image/vnd.microsoft.icon",
        )

    @app.route("/robots.txt")
    def robots_txt():
        from flask import Response
        linhas = [
            "User-agent: *",
            "Allow: /",
            "",
            # Página pública do professor e a foto dela (og:image) precisam
            # ficar liberadas: "Disallow: /professor" é por prefixo e
            # pegava tanto /professor/pagina/<slug> quanto
            # /professores-media/..., então os robôs de prévia de link
            # (WhatsApp, Facebook, Telegram, X...) que respeitam o
            # robots.txt não liam a página nem baixavam a foto. Os Allow
            # vêm ANTES do Disallow porque alguns crawlers usam a primeira
            # regra que casa; os que usam a mais específica também acertam.
            "Disallow: /professor/pagina/editar",
            "Disallow: /professor/pagina/foto",
            "Allow: /professor/pagina/",
            "Allow: /professores-media/",
            "Disallow: /admin",
            "Disallow: /professor",
            "Disallow: /aluno",
            "Disallow: /calendar",
            "Disallow: /registrar",
            "Disallow: /estatisticas",
            "Disallow: /api",
            "Disallow: /fitbot",
            "Disallow: /contato/",
            "Allow: /contato/publico",
            "Disallow: /billing",
            "Disallow: /notificacoes",
            "Disallow: /auth/reset-password",
            "Disallow: /auth/profile",
            "",
            f"Sitemap: {canonical_url('/sitemap.xml')}",
        ]
        return Response("\n".join(linhas) + "\n", mimetype="text/plain")

    @app.route("/sitemap.xml")
    def sitemap_xml():
        from flask import Response
        # Só URLs públicas e realmente indexáveis -- ver
        # templates/auth/login.html e register.html, que levam noindex
        # (thin content de formulário) e por isso ficam de fora daqui,
        # embora sejam acessíveis sem login. Sem <lastmod>: não há uma
        # fonte confiável de data de modificação para essas páginas, e
        # inventar uma data só pra "parecer atualizado" é pior que
        # omitir o campo.
        from flask import url_for
        from xml.sax.saxutils import escape

        urls_publicas = [
            canonical_url('/'),
            canonical_url('/precos'),
            canonical_url('/faq'),
            canonical_url('/privacidade/'),
            canonical_url('/privacidade/termos'),
            canonical_url('/contato/publico'),
        ]

        # Páginas públicas dos professores (/professor/pagina/<slug>).
        # Mesmo critério de ProfessorPerfilService.get_por_slug: só
        # professor ATIVO com slug definido -- conta desativada devolve
        # 404 na página e por isso não pode aparecer aqui. Seleciona só
        # a coluna do slug (sem carregar o User inteiro) e limita o
        # total pra o sitemap nunca crescer sem controle (o protocolo
        # aceita até 50.000 URLs por arquivo).
        slugs = [
            linha[0] for linha in (
                db.session.query(User.professor_slug)
                .filter(
                    User.tipo_usuario == 'professor',
                    User.ativo.is_(True),
                    User.professor_slug.isnot(None),
                    User.professor_slug != '',
                )
                .order_by(User.id)
                .limit(SITEMAP_LIMITE_PROFESSORES)
                .all()
            )
        ]
        urls_publicas += [
            canonical_url(url_for('professor.pagina_publica', slug=slug))
            for slug in slugs
        ]

        itens = "".join(f"<url><loc>{escape(u)}</loc></url>" for u in urls_publicas)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f'{itens}'
            '</urlset>'
        )
        resposta = Response(xml, mimetype="application/xml")
        # Cache HTTP curto (navegador/CDN/crawler) em vez de cache em
        # memória do servidor: a consulta é barata e assim um professor
        # novo não fica invisível por causa de um valor velho guardado.
        resposta.headers["Cache-Control"] = "public, max-age=3600"
        return resposta

    @app.route("/llms.txt")
    def llms_txt():
        from flask import Response, request
        # Ver https://llmstxt.org/ -- arquivo simples de descoberta para
        # agentes de IA, análogo ao robots.txt mas para LLMs. Só
        # descreve o que o FitLog é e aponta pras páginas públicas
        # reais; nenhum dado inventado.
        base = app.config.get('APP_BASE_URL') or request.host_url.rstrip('/')
        base = base.rstrip('/')
        conteudo = (
            "# FitLog\n\n"
            "> Aplicativo para registrar treinos, acompanhar evolução e "
            "organizar a rotina de exercícios de alunos e professores.\n\n"
            "## Páginas públicas\n\n"
            f"- [Início]({base}/): apresentação do FitLog\n"
            f"- [Política de Privacidade]({base}/privacidade/)\n"
            f"- [Termos de Uso]({base}/privacidade/termos)\n"
        )
        return Response(conteudo, mimetype="text/plain")

    # =============================================================
    # PÁGINAS DE ERRO CUSTOMIZADAS
    # =============================================================
    # Só cobrem erros que o Flask CONSEGUE responder (404, 500 com a
    # aplicação rodando). Não cobrem -- e não têm como cobrir -- a
    # aplicação inteira estar fora do ar (processo caído/travado): nesse
    # caso é o proxy de borda da Railway que responde, sem nunca chegar
    # a rodar este código. Ver templates/errors/base_erro.html para o
    # motivo de essas páginas não estenderem base.html.
    @app.errorhandler(429)
    def erro_429(e):
        # Limite de requisições excedido (Flask-Limiter). Para quem navega
        # no site, uma página explicando em português em vez do texto cru
        # "Too Many Requests". Chamadas de API/webhook/streaming mantêm a
        # resposta padrão (os clientes delas só olham o status).
        from flask import request as _request
        caminho = _request.path
        if caminho.startswith(("/api/", "/aluno/api/", "/fitbot/", "/contato/")) or _request.is_json:
            # Em JSON, com o motivo: a tela lê "erro" (ou "resposta", no
            # FitBot). Com o texto cru, ela dizia que faltava conexão.
            aviso = 'Muitos pedidos em pouco tempo. Espere um pouco e tente de novo.'
            corpo = {'ok': False, 'erro': aviso, 'resposta': aviso}
            if caminho == '/fitbot/chat' and limiter.current_limit:
                # O chat mostra a contagem até poder enviar de novo.
                falta = math.ceil(limiter.current_limit.reset_at - time.time())
                corpo['espere_s'] = max(1, min(60, falta))
            resposta = jsonify(corpo)
            resposta.status_code = 429
            return resposta
        if caminho.startswith(("/billing/", "/exercicios-media/", "/professores-media/")):
            return e
        return render_template("errors/429.html"), 429

    @app.errorhandler(404)
    def erro_404(e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(DataError)
    def numero_fora_da_faixa(e):
        """Número que não cabe na coluna (ex.: ?aluno_id=99999999999, ou um
        id gigante no corpo JSON): é pedido inválido, não falha do app. Os
        outros DataError seguem para o 500, com registro.

        O mesmo vale para texto com o caractere nulo (%00 na URL, robôs
        procurando falha), que o Postgres recusa."""
        if type(e.orig).__name__ != 'NumericValueOutOfRange' and 'NUL (0x00)' not in str(e.orig):
            return erro_500(e)
        db.session.rollback()
        app.logger.warning("Número fora da faixa em %s %s", request.method, request.path)
        if '/api/' in request.path or request.is_json:
            return jsonify({'erro': 'Valor fora da faixa.'}), 400
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def erro_500(e):
        # Uma exceção não tratada deixa a sessão do SQLAlchemy num estado
        # inconsistente (transação pendente) -- sem o rollback, a PRÓXIMA
        # requisição nesse mesmo worker/thread poderia falhar também,
        # mesmo sendo uma operação não relacionada ao erro original.
        db.session.rollback()
        app.logger.exception("Erro 500 não tratado")

        # Grava no painel /admin/crash-logs -- depois do rollback acima
        # (senão o INSERT do próprio log cairia na mesma transação
        # quebrada) e em best-effort: CrashLogService já protege contra
        # exceção própria, mas o try/except aqui também garante que uma
        # falha de import (ex: circular, em algum cenário de app
        # parcialmente inicializado) nunca impeça a página de erro de
        # ser servida.
        try:
            import traceback
            from flask_login import current_user as _current_user
            from services.crash_log_service import CrashLogService
            CrashLogService.registrar_backend(
                tipo=type(e).__name__,
                mensagem=str(e),
                detalhes=traceback.format_exc(),
                url=request.path,
                usuario_id=_current_user.id if _current_user.is_authenticated else None,
            )
        except Exception:
            app.logger.exception("Falha ao gravar CrashLog do erro 500")

        return render_template("errors/500.html"), 500

    # =============================================================
    # HEADERS DE SEGURANÇA
    # =============================================================
    # em_producao já calculado no início de create_app() (reaproveitado
    # também pelo init_db() acima).
    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        # Recursos do navegador que o app NÃO usa ficam desligados (um XSS
        # ou script de terceiro não consegue pedir câmera, pagamento etc.).
        # Câmera (foto no FitBot), microfone (áudio no contato) e geolocalização (mapa
        # de professores) continuam liberados só para o próprio domínio.
        response.headers["Permissions-Policy"] = (
            "camera=(self), microphone=(self), geolocation=(self), payment=(), usb=(), "
            "serial=(), bluetooth=(), magnetometer=(), gyroscope=(), accelerometer=(), "
            "interest-cohort=()"
        )

        # CORREÇÃO seção 17 (hardening de segurança -- CSP progressiva):
        # primeira fase, mapeada a partir do que a aplicação realmente
        # usa hoje (grep em todos os templates) -- só 2 CDNs externos
        # (cdn.jsdelivr.net p/ Chart.js/FullCalendar/SortableJS/
        # html2canvas, cdnjs.cloudflare.com p/ Flatpickr), nenhuma
        # imagem/fetch externo, e MUITO script/estilo inline espalhado
        # pelos templates (onclick=, <script> inline, style=) -- por
        # isso 'unsafe-inline' continua liberado por enquanto em
        # script-src/style-src, senão a aplicação quebraria na hora.
        # object-src/base-uri/frame-ancestors já fecham sem custo (a
        # aplicação não usa <object>/<embed>, não precisa trocar <base>,
        # e X-Frame-Options acima já cobre o mesmo que frame-ancestors).
        # Endurecimento futuro (remover unsafe-inline via nonce) fica
        # para uma tarefa própria, por template, testando um de cada vez.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "img-src 'self' data: https:; "
            "media-src 'self' data: https:; "
            "font-src 'self' data: https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'self';"
        )

        if em_producao:
            # Qualquer recurso http:// referenciado por engano é buscado
            # via https:// (evita conteúdo misto).
            response.headers["Content-Security-Policy"] += " upgrade-insecure-requests;"

        # HSTS só faz sentido (e só é seguro) quando servido via HTTPS,
        # ou seja, em produção -- em dev/testes, servido por http://
        # localhost, o navegador não deve ser instruído a forçar HTTPS.
        if em_producao:
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )

        return response

    # =============================================================
    # SERVICE WORKER (PWA) — precisa ficar na raiz "/" para poder
    # controlar o site inteiro. Servido de /static/sw.js ele só
    # controlaria a pasta /static/, e o "instalar app" não funcionaria.
    # =============================================================
    @app.route("/sw.js")
    def service_worker():
        response = app.send_static_file("sw.js")
        response.headers["Content-Type"] = "application/javascript"
        response.headers["Service-Worker-Allowed"] = "/"
        return response

    # O service worker e a página offline que ele guarda no aparelho nunca
    # podem ser servidos de cache: com o max-age de 1 dia dos estáticos
    # (SEND_FILE_MAX_AGE_DEFAULT), o Cloudflare na frente do fitlog.vip
    # guardava o /sw.js e os aparelhos ficavam até 24h com o service worker
    # do deploy anterior (visto em 05/11/2026: v2 ainda servido com HIT no
    # Cloudflare depois do deploy da v4). "no-cache" faz CDN e navegador
    # revalidarem sempre; o ETag/Last-Modified evita baixar de novo à toa.
    _SEM_CACHE_PWA = {"/sw.js", "/static/offline.html"}

    @app.after_request
    def _pwa_sem_cache(response):
        if request.path in _SEM_CACHE_PWA:
            response.headers["Cache-Control"] = "no-cache, max-age=0, must-revalidate"
            response.headers.pop("Expires", None)
        elif (request.endpoint == 'static' and response.status_code == 200
              and request.args.get('v', '0') != '0'):
            # ?v=<hash do conteúdo> (static_v): a URL muda quando o arquivo
            # muda, então navegador e Cloudflare podem guardar por 1 ano.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            response.headers.pop("Expires", None)
        return response

    # =============================================================
    # MÍDIA DOS EXERCÍCIOS (BUCKET S3-COMPATÍVEL, COM FALLBACK PRO
    # VOLUME LOCAL DO RAILWAY ENQUANTO A MIGRAÇÃO NÃO TERMINA)
    # =============================================================
    # Histórico: essa mídia vivia só no volume "exercicios", montado em
    # /app/exercicios. Volumes do Railway não funcionam com múltiplas
    # réplicas ("Replicas cannot be used with volumes" -- doc oficial),
    # então pra escalar horizontalmente a mídia precisou migrar pra um
    # bucket S3-compatível (ver services/storage_service.py e
    # scripts/migrar_midia_para_bucket.py).
    #
    # Enquanto gif_url/imagem ainda apontam pra arquivos que só
    # existem no volume (migração gradual, sem downtime), o fallback
    # abaixo mantém tudo funcionando dos dois jeitos.
    EXERCICIOS_MEDIA_DIR = os.environ.get("EXERCICIOS_MEDIA_DIR", "/app/exercicios")

    # Limite de requisições próprio para mídia: ver _limite_midia (no topo do arquivo).
    @app.route("/exercicios-media/<path:caminho>")
    @limiter.limit(_limite_midia)
    def exercicios_media(caminho):
        from flask import send_from_directory, request, Response, stream_with_context
        import mimetypes
        from services.storage_service import StorageService

        # Defesa em profundidade: o bucket é compartilhado com outras
        # pastas (ex.: "professores/", anexos de contato). Esta rota só
        # pode servir chaves de exercícios, e nunca aceitar travessia
        # de caminho. Qualquer outra coisa é 404 antes de tocar no bucket.
        if ".." in caminho.split("/") or caminho.startswith(("/", "professores/", "contato/")):
            from flask import abort
            abort(404)
        # Lista PERMITIDA (e não só bloqueio de prefixos): o bucket é
        # compartilhado, então qualquer pasta nova (exportações, anexos,
        # backups...) ficaria pública, sem login, por esta rota. Só passa
        # caminho no formato das mídias de exercício: até 3 níveis de
        # pasta/arquivo, com extensão de imagem ou vídeo.
        if not _MEDIA_EXERCICIO_RE.match(caminho):
            from flask import abort
            abort(404)

        if StorageService.is_configured():
            # Proxy em vez de redirect: Railway Buckets são sempre
            # privados (não existe URL pública nem "bucket público" pra
            # ligar), então um redirect pra URL assinada -- que expira --
            # nunca pode ser cacheado pelo navegador. Isso fazia toda
            # visualização (inclusive reexibições do mesmo exercício)
            # pagar um salto de rede extra: navegador -> app -> bucket.
            # Buscando o objeto aqui e servindo ele direto, com
            # Cache-Control bem longo (os arquivos são endereçados por
            # hash, então o mesmo caminho nunca muda de conteúdo), o
            # navegador simplesmente para de pedir de novo depois da
            # primeira vez.
            obj = StorageService.get_object_stream(
                caminho, range_header=request.headers.get("Range")
            )
            if obj:
                content_type = obj["content_type"] or mimetypes.guess_type(caminho)[0] or "application/octet-stream"
                headers = {
                    "Cache-Control": "public, max-age=31536000, immutable",
                    "Accept-Ranges": "bytes",
                }
                if obj["content_length"] is not None:
                    headers["Content-Length"] = str(obj["content_length"])
                if obj["content_range"]:
                    headers["Content-Range"] = obj["content_range"]

                def gerar():
                    stream = obj["body"]
                    try:
                        while True:
                            trecho = stream.read(64 * 1024)
                            if not trecho:
                                break
                            yield trecho
                    finally:
                        stream.close()

                status = 206 if obj["is_partial"] else 200
                return Response(
                    stream_with_context(gerar()),
                    status=status,
                    mimetype=content_type,
                    headers=headers,
                )
            # Objeto não encontrado no bucket (ex: migração em andamento)
            # -- cai pro volume local abaixo.

        # Arquivos são endereçados por hash (ex: "0001-2gPfomN.gif" —
        # media_id no nome), então o mesmo caminho nunca muda de conteúdo:
        # seguro cachear por muito tempo no navegador/CDN de borda, em vez
        # de reservir a mídia (e ocupar uma thread do Gunicorn) a cada
        # visita à mesma tela de exercício.
        return send_from_directory(
            EXERCICIOS_MEDIA_DIR, caminho, max_age=60 * 60 * 24 * 30
        )

    # =============================================================
    # FOTO DE PERFIL DO PROFESSOR (mesmo bucket S3-compatível acima,
    # pasta "professores/") -- ver services/professor_perfil_service.py
    # e models.py:User.professor_foto_url. Cada upload novo grava com
    # uma chave nova (nome com timestamp), então -- diferente da mídia
    # de exercícios, que tem fallback de volume local -- aqui não há
    # fallback: sem bucket configurado, o upload já é recusado na
    # origem (ProfessorPerfilService.salvar_foto), então nunca existe
    # uma chave pra servir sem o bucket.
    @app.route("/professores-media/<path:caminho>")
    @limiter.limit(_limite_midia)
    def professores_media(caminho):
        from flask import Response, stream_with_context, abort
        import mimetypes
        from services.storage_service import StorageService

        # Esta rota só serve fotos de professores. Sem o prefixo, ela
        # funcionaria como leitor genérico de qualquer chave do bucket
        # (sem login), incluindo exercícios e anexos de contato.
        partes = caminho.split("/")
        if not caminho.startswith("professores/") or ".." in partes or len(partes) != 2:
            abort(404)

        obj = StorageService.get_object_stream(caminho, range_header=request.headers.get("Range"))
        if not obj:
            abort(404)

        content_type = obj["content_type"] or mimetypes.guess_type(caminho)[0] or "application/octet-stream"
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "Accept-Ranges": "bytes",
        }
        # Só imagens de verdade são servidas inline. Qualquer outro tipo
        # (inclusive objetos antigos gravados com Content-Type de HTML)
        # vira download, nunca é interpretado pelo navegador no domínio.
        if content_type.split(";")[0].strip().lower() not in ("image/jpeg", "image/png", "image/webp"):
            content_type = "application/octet-stream"
            headers["Content-Disposition"] = "attachment"
        if obj["content_length"] is not None:
            headers["Content-Length"] = str(obj["content_length"])
        if obj["content_range"]:
            headers["Content-Range"] = obj["content_range"]

        def gerar():
            stream = obj["body"]
            try:
                while True:
                    trecho = stream.read(64 * 1024)
                    if not trecho:
                        break
                    yield trecho
            finally:
                stream.close()

        status = 206 if obj["is_partial"] else 200
        return Response(stream_with_context(gerar()), status=status, mimetype=content_type, headers=headers)

    return app  # ← estava faltando isso!


# =============================================================
# GUNICORN ENTRYPOINT
# =============================================================
app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
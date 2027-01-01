from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime, timezone, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy.ext.hybrid import hybrid_property
import hashlib
from utils.meta_treino import formatar_meta
import secrets

db = SQLAlchemy()

# =====================================================
# TABELA DE ASSOCIAÇÃO ENTRE ALUNOS E PROFESSORES
# =====================================================

class AlunoProfessor(db.Model):
    """Tabela de associação entre alunos e professores"""
    __tablename__ = 'aluno_professor'
    
    id = db.Column(db.Integer, primary_key=True)
    aluno_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True)
    professor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    data_associacao = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    ativo = db.Column(db.Boolean, default=True)
    
    # Relacionamentos
    aluno = db.relationship('User', foreign_keys=[aluno_id], backref='professor_associado')
    professor = db.relationship('User', foreign_keys=[professor_id], backref='alunos_associados')
    
    __table_args__ = (
        db.Index('idx_aluno_professor_aluno', 'aluno_id'),
        db.Index('idx_aluno_professor_professor', 'professor_id'),
    )


# =====================================================
# SOLICITAÇÕES DE VÍNCULO
# =====================================================

class SolicitacaoVinculo(db.Model):
    """Solicitações de vínculo entre alunos e professores"""
    __tablename__ = 'solicitacoes_vinculo'
    
    id = db.Column(db.Integer, primary_key=True)
    aluno_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    professor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    status = db.Column(db.String(20), default='pendente')
    data_solicitacao = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    data_resposta = db.Column(db.DateTime(timezone=True))
    
    # Relacionamentos
    aluno = db.relationship('User', foreign_keys=[aluno_id], backref='solicitacoes_enviadas')
    professor = db.relationship('User', foreign_keys=[professor_id], backref='solicitacoes_recebidas')
    
    __table_args__ = (
        db.Index('idx_solicitacao_status', 'status'),
        db.Index('idx_solicitacao_professor', 'professor_id'),
    )


# =====================================================
# MODELO DE USUÁRIO
# =====================================================

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    # Busca do mapa por área (migração e2f4a6c8b0d1).
    __table_args__ = (
        db.Index('ix_users_professor_geo', 'professor_latitude', 'professor_longitude'),
    )
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    
    tipo_usuario = db.Column(db.String(20), nullable=False, default='aluno')
    nome_completo = db.Column(db.String(200))
    # Opcional -- 'M' ou 'F'. Preenchido no cadastro/perfil por escolha do
    # usuário; quando nulo, usado como fallback heurístico pelo primeiro
    # nome só para personalizar a mensagem de boas-vindas (nunca exibido
    # como dado factual do usuário em nenhuma outra tela). Ver
    # utils/genero_utils.py:resolver_genero.
    genero = db.Column(db.String(1), nullable=True)
    # Opcional, em kg -- só para o nível de força da tela Progresso (carga
    # do levantamento ÷ peso corporal). Preenchido no perfil; nunca exibido
    # para outros usuários além do professor do aluno (no próprio cálculo).
    peso_kg = db.Column(db.Numeric(6, 3), nullable=True)
    # Reservado: interruptor "estatísticas detalhadas" da tela Estatísticas.
    # A opção saiu da tela e do menu (dez/2026); a coluna fica para quando
    # ela voltar, sem precisar de migração nova.
    estatisticas_avancadas = db.Column(db.Boolean, nullable=False, default=False,
                                       server_default=db.false())
    # Aparência do corpo 3D da Avaliação Física: {'pele','cab','tec','modo',
    # 'estilo'} -> índice da opção em frontend/avaliacao3d/tela.js. None =
    # padrão. Só desenho; não descreve a pessoa.
    avatar_aparencia = db.Column(db.JSON, nullable=True)
    telefone = db.Column(db.String(20))
    data_nascimento = db.Column(db.Date)
    # Só dígitos (11 = CPF, 14 = CNPJ), sem pontuação -- exigido pelo
    # Asaas (e pela Receita Federal) pra gerar qualquer cobrança de
    # verdade. Nulo até o usuário preencher na hora de assinar pela
    # primeira vez (ver routes/billing_routes.py:assinar). Nunca
    # solicitado no cadastro pra não travar quem nunca vai assinar.
    # Só dígitos (8), sem hífen -- exigido junto com cpf_cnpj pro
    # Asaas gerar checkout de cartão de crédito RECORRENTE (a API
    # respondeu explicitamente: "phone, address, addressNumber,
    # postalCode, province, city [devem existir para o customer]").
    # Mandando só o CEP, o próprio Asaas preenche address/province/city
    # automaticamente -- só addressNumber e phone continuam precisando
    # ser enviados à parte (ver services/billing_service.py).
    endereco_cep = db.Column(db.String(9), nullable=True)
    endereco_numero = db.Column(db.String(20), nullable=True)
    cpf_cnpj = db.Column(db.String(20), nullable=True)
    ativo = db.Column(db.Boolean, default=True)
    
    is_admin = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    last_login = db.Column(db.DateTime(timezone=True))

    # Verificação de e-mail: NULL = ainda não confirmou o link enviado no
    # cadastro. Contas anteriores a esta funcionalidade foram marcadas
    # como verificadas pela migration. Ver services/email_verificacao_service.py.
    email_verificado_em = db.Column(db.DateTime(timezone=True), nullable=True)

    # Bloqueio temporário por conta após muitas senhas erradas seguidas
    # (o rate limit por IP sozinho não protege contra brute force
    # distribuído em vários IPs). Ver routes/auth_routes.py:login.
    falhas_login = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    login_bloqueado_ate = db.Column(db.DateTime(timezone=True), nullable=True)

    # CORREÇÃO 10 (hardening de segurança): incrementada em set_password()
    # -- permite invalidar sessões antigas após troca de senha sem
    # precisar de uma tabela/query extra por requisição (comparada com o
    # valor gravado na sessão assinada do Flask no momento do login; ver
    # app.py:load_user).
    session_version = db.Column(db.Integer, nullable=False, default=0)

    # A senha atual foi escolhida por outra pessoa (professor no cadastro do
    # aluno, ou admin): o Início do aluno convida a trocar. Some quando ele
    # troca ou toca em "Agora não".
    senha_de_terceiro = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())

    # Opt-out da tela "Melhores Alunos" (ranking geral entre alunos) --
    # ver migration e5f6a7b8c9d0. Default True (aparece), reversível a
    # qualquer momento em Meu Perfil.
    aparecer_no_ranking = db.Column(db.Boolean, nullable=False, default=True)

    # =====================================================
    # MAPA DE PROFESSORES (busca do aluno por região)
    # =====================================================
    # Calculado a partir de endereco_cep (services/geolocalizacao_service.py)
    # sempre que o CEP muda. Nulo até a primeira geocodificação bem-sucedida.
    professor_latitude = db.Column(db.Float, nullable=True)
    professor_longitude = db.Column(db.Float, nullable=True)
    professor_geo_atualizado_em = db.Column(db.DateTime(timezone=True), nullable=True)
    # Cidade/UF do endereco_cep, capturados junto com a geocodificação
    # (mesma chamada à BrasilAPI) -- guardados à parte das coordenadas
    # pra permitir busca textual por cidade no mapa (ex: "Jaraguá do Sul"),
    # sem depender de bounding box.
    professor_cidade = db.Column(db.String(120), nullable=True, index=True)
    professor_uf = db.Column(db.String(2), nullable=True)
    # Opt-in -- o professor só aparece no mapa se marcar isto (padrão False).
    professor_visivel_no_mapa = db.Column(db.Boolean, nullable=False, default=False)

    # =====================================================
    # PÁGINA PÚBLICA DO PROFESSOR (só usado quando tipo_usuario='professor')
    # =====================================================
    # URL amigável e estável (ex: /professor/pagina/marcos-camargo) --
    # gerada uma única vez (ver ProfessorPerfilService.garantir_slug) e
    # nunca muda depois, mesmo se o professor editar o nome, para não
    # quebrar um link já compartilhado.
    professor_slug = db.Column(db.String(220), unique=True, nullable=True)
    professor_tagline = db.Column(db.String(200), nullable=True)
    professor_bio = db.Column(db.Text, nullable=True)
    professor_cref = db.Column(db.String(30), nullable=True)
    # Lista de strings (ex: ["emagrecimento", "hipertrofia"]) -- vocabulário
    # fixo validado em ProfessorPerfilService.ESPECIALIDADES_VALIDAS.
    professor_especialidades = db.Column(db.JSON, nullable=True)
    # Só o @handle do Instagram, sem URL nem "@" (ex: "marcoscamargo_ed").
    professor_instagram = db.Column(db.String(120), nullable=True)
    # Chave do objeto no bucket S3-compatível (StorageService), servida
    # via rota /professores-media/<chave> -- mesmo padrão da mídia dos
    # exercícios. Cada upload novo grava com uma chave nova (nome com
    # timestamp), então a URL pode ser cacheada como imutável no
    # navegador (ver app.py:professores_media).
    professor_foto_chave = db.Column(db.String(255), nullable=True)
    # Posição da foto dentro do círculo da página pública (0-100, em %,
    # mesma convenção do CSS object-position). 50/50 = centralizada.
    # Voltam pra 50 a cada upload de foto nova.
    professor_foto_pos_x = db.Column(db.Integer, nullable=False, default=50, server_default='50')
    professor_foto_pos_y = db.Column(db.Integer, nullable=False, default=50, server_default='50')
    # Controla se o bloco de avaliação (nota média + estrelas) aparece
    # na página pública -- o professor pode preencher tudo e ainda
    # assim ocultar só esse bloco. Default True.
    professor_mostrar_avaliacoes = db.Column(db.Boolean, nullable=False, default=True)
    # Estilo visual da página pública (chave de ESTILOS_PAGINA em
    # services/professor_perfil_service.py). server_default garante o
    # valor pros professores que já existiam antes da migration.
    professor_estilo_pagina = db.Column(
        db.String(30), nullable=False, default='diagonal', server_default='diagonal'
    )

    # Relacionamentos
    versoes = db.relationship('VersaoGlobal', backref='usuario', lazy=True, cascade='all, delete-orphan')
    registros = db.relationship('RegistroTreino', backref='usuario', lazy=True, cascade='all, delete-orphan')

    @property
    def professor_foto_url(self):
        """URL pra exibir a foto de perfil do professor, ou None se ele
        nunca fez upload (o template cai pro círculo com iniciais)."""
        if not self.professor_foto_chave:
            return None
        from flask import url_for
        return url_for('professores_media', caminho=self.professor_foto_chave)

    @property
    def professor_foto_posicao_css(self):
        """Valor pronto pro CSS object-position (ex: "50% 20%")."""
        x = 50 if self.professor_foto_pos_x is None else self.professor_foto_pos_x
        y = 50 if self.professor_foto_pos_y is None else self.professor_foto_pos_y
        return f'{x}% {y}%'

    @property
    def professor_iniciais(self):
        """Iniciais pro avatar-placeholder (até 2 letras), a partir do
        nome completo ou, na falta dele, do username."""
        base = (self.nome_completo or self.username or '?').strip()
        partes = [p for p in base.split() if p]
        if not partes:
            return '?'
        if len(partes) == 1:
            return partes[0][0].upper()
        return (partes[0][0] + partes[-1][0]).upper()

    @classmethod
    def buscar_por_email(cls, email, exceto_id=None):
        """Conta com este e-mail, sem diferenciar maiúsculas (o login, o
        cadastro e a recuperação de senha tratam Ana@x.com = ana@x.com).
        exceto_id: ignora a própria conta (ex.: trocar só a capitalização)."""
        email = (email or '').strip()
        if not email:
            return None
        consulta = cls.query.filter(db.func.lower(cls.email) == email.lower())
        if exceto_id is not None:
            consulta = consulta.filter(cls.id != exceto_id)
        return consulta.order_by(cls.id).first()

    @classmethod
    def username_em_uso(cls, username, exceto_id=None):
        """True se já existe conta com este nome de usuário, sem diferenciar
        maiúsculas (o login aceita "joao" para a conta "Joao")."""
        consulta = cls.query.filter(db.func.lower(cls.username) == (username or '').strip().lower())
        if exceto_id is not None:
            consulta = consulta.filter(cls.id != exceto_id)
        return db.session.query(consulta.exists()).scalar()

    def set_password(self, password, por_terceiro=False):
        self.password_hash = generate_password_hash(password)
        self.senha_de_terceiro = por_terceiro
        # CORREÇÃO 10 (hardening de segurança): incrementa a versão da
        # sessão sempre que a senha muda, para invalidar sessões antigas
        # (ver session_version comparado em app.py:load_user). Sem custo
        # de query extra -- é o mesmo objeto/UPDATE que já ia rolar.
        self.session_version = (self.session_version or 0) + 1

    def get_id(self):
        """Identificador gravado na sessão E no cookie "remember" do
        Flask-Login: "<id>.<session_version>". Com a versão dentro do
        próprio identificador, uma troca de senha invalida os dois
        cookies de uma vez, e o login restaurado pelo remember cookie
        (PWA reaberto) não depende de nada guardado na sessão."""
        return f"{self.id}.{self.session_version or 0}"

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def get_reset_token(self, expires_sec=1800):
        """
        Gera um token de reset de senha aleatório e criptograficamente
        seguro (CORREÇÃO 9 do hardening de segurança).

        Antes o token embutia user_id + password_hash assinados
        (itsdangerous) -- funcionava contra forjar o token, mas o hash
        da senha viajava decodável (base64) dentro do link enviado por
        e-mail, exposto em logs de servidor SMTP, histórico do
        navegador, proxies etc. Agora o token é puramente aleatório
        (secrets.token_urlsafe), e só o SHA-256 dele fica no banco
        (tabela password_reset_tokens), com expiração e uso único.
        """
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        db.session.add(PasswordResetToken(
            user_id=self.id,
            token_hash=token_hash,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_sec),
        ))
        return raw_token

    @staticmethod
    def _lookup_valid_reset_token(token):
        """Busca o registro do token (O(1) via índice único em
        token_hash) se ele existir, não tiver expirado e não tiver sido
        usado ainda. Retorna None em qualquer outro caso."""
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        registro = PasswordResetToken.query.filter_by(token_hash=token_hash).first()
        if registro is None or registro.used_at is not None:
            return None
        expires_at = registro.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            return None
        return registro

    @staticmethod
    def verify_reset_token(token):
        """
        Verifica um token de reset de senha (sem consumi-lo -- usado
        para exibir o formulário). Retorna o User correspondente se o
        token for válido, ainda dentro da validade, e não tiver sido
        usado. Retorna None em qualquer caso de token inválido/
        expirado/já usado.
        """
        registro = User._lookup_valid_reset_token(token)
        if registro is None:
            return None
        return db.session.get(User, registro.user_id)

    @staticmethod
    def invalidate_reset_token(token):
        """Marca o token como usado (uso único) -- chamar somente depois
        que a senha já foi trocada com sucesso, para impedir reuso do
        mesmo link de reset."""
        registro = User._lookup_valid_reset_token(token)
        if registro is not None:
            registro.used_at = datetime.now(timezone.utc)
    
    def is_professor(self):
        return self.tipo_usuario == 'professor'
    
    def is_aluno(self):
        return self.tipo_usuario == 'aluno'

    def pode_gerenciar_treino_proprio(self):
        """
        Retorna True se o usuário pode ter seus próprios exercícios,
        treinos e versões -- alunos sempre podem, e professores também,
        já que um professor pode treinar por conta própria usando o
        mesmo sistema (reaproveita as telas/rotas do aluno, sempre
        filtradas por user_id=current_user.id). O admin também: é na
        conta dele que ficam as versões-modelo do plano padrão (ver
        ConfiguracaoApp.versao_padrao_id), cadastradas pela mesma tela
        "Cadastrar Treinos".
        """
        return self.is_aluno() or self.is_professor() or bool(self.is_admin)
    
    def get_alunos(self):
        """Retorna alunos ativos do professor em uma única query (sem N+1)."""
        if not self.is_professor():
            return []
        return (User.query
                .join(AlunoProfessor, AlunoProfessor.aluno_id == User.id)
                .filter(
                    AlunoProfessor.professor_id == self.id,
                    AlunoProfessor.ativo == True,
                    User.ativo == True,
                )
                .order_by(User.nome_completo)
                .all())
    
    def get_professor(self):
        """Retorna o professor do aluno em uma única query (sem N+1)."""
        if not self.is_aluno():
            return None
        return (User.query
                .join(AlunoProfessor, AlunoProfessor.professor_id == User.id)
                .filter(
                    AlunoProfessor.aluno_id == self.id,
                    AlunoProfessor.ativo == True,
                )
                .first())
    
    def pode_acessar_dados_de(self, outro_usuario):
        if self.is_admin:
            return True
        if self.is_professor():
            assoc = AlunoProfessor.query.filter_by(
                aluno_id=outro_usuario.id,
                professor_id=self.id,
                ativo=True
            ).first()
            return assoc is not None
        return self.id == outro_usuario.id
    
    @property
    def solicitacoes_pendentes_count(self):
        if self.is_professor():
            return SolicitacaoVinculo.query.filter_by(
                professor_id=self.id,
                status='pendente'
            ).count()
        return 0

    @property
    def notificacoes_nao_lidas_count(self):
        """Contagem de notificações não lidas -- usada no sininho do
        navbar (badge). Consultada a cada request autenticada, então
        depende só do índice (destinatario_id, lida, created_at); ver
        Notificacao.__table_args__."""
        return Notificacao.query.filter_by(destinatario_id=self.id, lida=False).count()
    
    def __repr__(self):
        return f'<User {self.username} ({self.tipo_usuario})>'


class PasswordResetToken(db.Model):
    """Token de reset de senha: aleatório (gerado em User.get_reset_token),
    só o hash SHA-256 fica no banco, com expiração e uso único
    (CORREÇÃO 9 do hardening de segurança -- ver models.py:get_reset_token
    para o porquê de não embutir mais o password_hash no token)."""
    __tablename__ = 'password_reset_tokens'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    used_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    usuario = db.relationship('User', foreign_keys=[user_id])


# =====================================================
# LGPD — CONSENTIMENTOS
# =====================================================

class ConsentimentoLGPD(db.Model):
    """Registro de manifestações de vontade do titular dos dados
    relacionadas à LGPD.

    Cobre dois tipos de manifestação, que são coisas DIFERENTES e nunca
    devem ser tratadas como a mesma coisa:

      1) Aceite formal e VERSIONADO de documentos (`versao` preenchida):
           'terms_of_use'      -- Termos de Uso
           'privacy_policy'    -- Ciência da Política de Privacidade
         Registrado uma vez no cadastro (ver routes/auth_routes.py:
         register) e novamente sempre que a versão vigente do documento
         mudar e o usuário ainda não tiver aceitado a versão nova (ver
         PrivacidadeService.precisa_aceitar / routes/privacidade_routes.py:
         aceite). NÃO é a base legal do tratamento em si (essa é
         execução de contrato) -- é só o registro formal de ciência e
         concordância.

      2) Consentimento específico para um tratamento pontual que EXIGE
         consentimento como base legal (Art. 7º, I) -- `versao` fica
         None, pois aqui o que importa é só concedido/revogado:
           'fitbot_ia'                  -- envio de dados ao FitBot
                                            (Groq/Gemini/OpenAI), concedido
                                            no primeiro uso do chat,
                                            revogável em Meu Perfil.
           'compartilhamento_professor' -- aluno enviando solicitação de
                                            vínculo (contexto=
                                            "professor_id=<id>") -- evidência
                                            adicional, não a única base legal.
           'avaliacao_fisica'           -- guardar medidas do corpo (dado de
                                            saúde), dado na primeira visita à
                                            tela Avaliação Física; revogar
                                            apaga as avaliações.
           'avaliacao_fisica_professor' -- o aluno deixa o professor dele
                                            ver a Avaliação Física (o último
                                            registro vale: permitiu ou não).
           'exclusao_conta'             -- registro de auditoria de que a
                                            própria conta pediu para ser
                                            anonimizada (ver
                                            PrivacidadeService.anonimizar_conta).

    Histórico completo é mantido (nunca faz UPDATE em cima de um
    registro existente) -- para saber o estado atual de um tipo/versão,
    sempre olhar o mais recente (`tem_consentimento_ativo` /
    `tem_versao_aceita`), nunca assumir que só existe um registro por
    usuário/tipo.
    """
    __tablename__ = 'consentimentos_lgpd'

    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    tipo = db.Column(db.String(40), nullable=False)
    versao = db.Column(db.String(20), nullable=True)
    concedido = db.Column(db.Boolean, nullable=False, default=True)
    contexto = db.Column(db.String(200), nullable=True)
    criado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    usuario = db.relationship('User', foreign_keys=[usuario_id], backref='consentimentos_lgpd')

    __table_args__ = (
        db.Index('idx_consentimento_usuario_tipo', 'usuario_id', 'tipo'),
    )

    @staticmethod
    def tem_consentimento_ativo(usuario_id, tipo):
        """True se a manifestação mais recente desse tipo, para esse
        usuário, foi uma concessão (não uma revogação nem inexistente).
        Usado para os consentimentos pontuais (tipo 2 acima) -- não usar
        para documentos versionados, ver `tem_versao_aceita`."""
        ultimo = (ConsentimentoLGPD.query
                  .filter_by(usuario_id=usuario_id, tipo=tipo)
                  .order_by(ConsentimentoLGPD.criado_em.desc())
                  .first())
        return ultimo is not None and ultimo.concedido

    @staticmethod
    def tem_versao_aceita(usuario_id, tipo, versao):
        """True se existe algum aceite CONCEDIDO desse tipo especificamente
        para `versao`. Diferente de `tem_consentimento_ativo`: aceitar a
        versão 1 não conta como ter aceitado a versão 2."""
        return ConsentimentoLGPD.query.filter_by(
            usuario_id=usuario_id, tipo=tipo, versao=versao, concedido=True,
        ).first() is not None

    def __repr__(self):
        return f'<ConsentimentoLGPD user={self.usuario_id} tipo={self.tipo} versao={self.versao} concedido={self.concedido}>'


# =====================================================
# COBRANÇA / ASSINATURAS
# =====================================================

class Plano(db.Model):
    """Planos de assinatura disponíveis. Ficam no banco (não hardcoded
    no código) para permitir ajustar preço/faixas de alunos sem precisar
    de deploy -- só um update direto na tabela.

    tipo_usuario define para qual perfil o plano vale ('aluno' ou
    'professor'). Para planos de professor, min_alunos/max_alunos
    definem a faixa de alunos ativos que enquadra o professor nesse
    plano (max_alunos=None significa "sem teto", usado no Premium)."""
    __tablename__ = 'planos'

    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(30), unique=True, index=True, nullable=False)
    nome = db.Column(db.String(60), nullable=False)
    tipo_usuario = db.Column(db.String(20), nullable=False)  # 'aluno' ou 'professor'
    preco_centavos = db.Column(db.Integer, nullable=False)
    min_alunos = db.Column(db.Integer, nullable=True)  # só usado em planos de professor
    max_alunos = db.Column(db.Integer, nullable=True)  # None = sem teto
    ativo = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    def __repr__(self):
        return f'<Plano {self.codigo} R${self.preco_centavos/100:.2f}>'


class ConfiguracaoApp(db.Model):
    """Configuração global do sistema, singleton (sempre id=1) -- hoje
    só guarda se a cobrança está ativa (ver
    services/configuracao_service.py), mas existe como singleton
    genérico pra não precisar de migration nova a cada flag global
    parecida no futuro.

    cobranca_ativa=False é o "modo lançamento grátis": todo aluno e
    professor passa a ter acesso completo (Estatísticas/FitBot e
    gestão ilimitada de alunos), como se todos tivessem plano ativo,
    sem cobrar nada nem acionar o Asaas -- pensado pra usar nos
    primeiros meses após o lançamento do app. Ver
    services/billing_service.py:usuario_tem_acesso_premium,
    pode_cadastrar_aluno e professor_acesso_alunos_liberado.

    tela_assinatura_ativa=False esconde a tela "Minha Assinatura" (e
    o link dela no menu) de quem não é admin -- independente de
    cobranca_ativa. Pensado pra tirar a tela de cobrança de vista
    durante o período grátis, sem precisar mexer em nenhuma outra
    regra de acesso. Admin nunca é bloqueado por essa flag. Ver
    routes/billing_routes.py."""
    __tablename__ = 'configuracao_app'

    id = db.Column(db.Integer, primary_key=True)
    cobranca_ativa = db.Column(db.Boolean, nullable=False, default=True)
    tela_assinatura_ativa = db.Column(db.Boolean, nullable=False, default=True)

    # Plano padrão: versão de treino (de uma conta admin) usada como modelo
    # para todo aluno que se cadastra sozinho, sem professor. A estrutura
    # (treinos + exercícios) é COPIADA para a conta do aluno no cadastro --
    # depois disso a cópia é só dele e ele edita à vontade, sem afetar o
    # modelo nem os outros alunos. Nulo = sem plano padrão (aluno novo
    # começa sem versão, como sempre foi). ondelete='SET NULL': se o admin
    # excluir a versão modelo, o recurso apenas desliga, sem quebrar nada.
    # Ver services/configuracao_service.py e
    # VersaoService.aplicar_plano_padrao_ao_aluno.
    versao_padrao_id = db.Column(
        db.Integer,
        db.ForeignKey('versoes_globais.id', ondelete='SET NULL'),
        nullable=True,
    )
    versao_padrao = db.relationship('VersaoGlobal', foreign_keys=[versao_padrao_id])

    # Limites do FitBot (editáveis em Admin > FitBot). None = sem limite.
    # Diário: mensagens respondidas por usuário por dia (horário de
    # Brasília); admin não tem limite. Mensal: total do app inteiro no mês
    # -- teto de gasto que independe dos painéis dos provedores de IA.
    fitbot_limite_diario_usuario = db.Column(db.Integer, nullable=True, default=30)
    fitbot_limite_mensal_total = db.Column(db.Integer, nullable=True, default=None)
    # Fotos por usuário por dia (contam também na cota de mensagens) e teto
    # de gasto estimado do app no mês, em US$.
    fitbot_limite_diario_fotos = db.Column(db.Integer, nullable=True, default=10, server_default='10')
    fitbot_teto_mensal_usd = db.Column(db.Numeric(8, 2), nullable=True, default=20, server_default='20')
    # Último aviso de teto enviado aos admins, "AAAA-MM:080" ou "AAAA-MM:100".
    fitbot_alerta = db.Column(db.String(12), nullable=True)

    atualizado_em = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def __repr__(self):
        return f'<ConfiguracaoApp cobranca_ativa={self.cobranca_ativa} tela_assinatura_ativa={self.tela_assinatura_ativa}>'


class TelaControlada(db.Model):
    """Registro das telas que o admin pode escolher bloquear pra quem
    não tem nenhum plano pago ativo (nem trial válido). `chave` é o
    identificador estável usado no código (decorator
    @acesso_premium_required(chave), ver utils/decorators.py) --
    nunca muda mesmo que `nome_exibicao` mude. `bloqueia_sem_plano`
    é o único campo que o admin edita: quando True, a tela exige
    Fit/Pró/Premium ativo (mesma regra pra todas -- ver
    BillingService.usuario_tem_acesso_premium); quando False, a tela
    fica livre pra qualquer usuário logado, mesmo sem plano.

    O admin nunca cria/apaga linha por aqui -- só liga/desliga as que
    já existem (seedadas na migration). Adicionar uma tela nova ao
    controle é sempre uma mudança de código (decorar a rota + inserir
    a linha), não uma ação do admin."""
    __tablename__ = 'telas_controladas'

    id = db.Column(db.Integer, primary_key=True)
    chave = db.Column(db.String(50), unique=True, index=True, nullable=False)
    nome_exibicao = db.Column(db.String(100), nullable=False)
    bloqueia_sem_plano = db.Column(db.Boolean, nullable=False, default=False)
    atualizado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
                               onupdate=lambda: datetime.now(timezone.utc))

    def __repr__(self):
        return f'<TelaControlada {self.chave} bloqueia={self.bloqueia_sem_plano}>'


class TelaControladaProfessor(db.Model):
    """Registro das telas de GESTÃO DE ALUNOS do professor que o admin
    pode escolher bloquear quando o professor está inadimplente/com
    plano vencido (mais de 2 alunos, exigindo Pró/Premium, e
    assinatura com status 'blocked' -- ver
    BillingService.professor_acesso_alunos_liberado).

    Propositalmente uma tabela separada de TelaControlada: aquela
    outra gate usa BillingService.usuario_tem_acesso_premium (Fit/Pró/
    Premium ativo, vale igual pra aluno e professor, pensada pra
    Estatísticas/FitBot/etc); esta aqui é específica da regra de
    limite de alunos do professor (ver utils/decorators.py:
    professor_acesso_tela_required) e não deve se misturar com a
    outra -- são categorias de bloqueio diferentes, com telas e
    condições diferentes.

    `chave` é o identificador estável usado no código (decorator
    @professor_acesso_tela_required(chave)) -- nunca muda mesmo que
    `nome_exibicao` mude. `bloqueia_sem_plano` é o único campo que o
    admin edita: quando True, a tela é bloqueada pra professor
    inadimplente/com plano vencido; quando False, a tela fica livre
    mesmo pra quem está bloqueado.

    O admin nunca cria/apaga linha por aqui -- só liga/desliga as que
    já existem (seedadas na migration). Adicionar uma tela nova ao
    controle é sempre uma mudança de código (decorar a rota + inserir
    a linha), não uma ação do admin."""
    __tablename__ = 'telas_controladas_professor'

    id = db.Column(db.Integer, primary_key=True)
    chave = db.Column(db.String(50), unique=True, index=True, nullable=False)
    nome_exibicao = db.Column(db.String(100), nullable=False)
    bloqueia_sem_plano = db.Column(db.Boolean, nullable=False, default=False)
    atualizado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
                               onupdate=lambda: datetime.now(timezone.utc))

    def __repr__(self):
        return f'<TelaControladaProfessor {self.chave} bloqueia={self.bloqueia_sem_plano}>'


class Assinatura(db.Model):
    """Estado de cobrança de um usuário (aluno ou professor) -- UMA
    linha por usuário. Espelha o status vindo do gateway de pagamento
    (Asaas) -- é o backend quem escreve aqui, sempre a partir de um
    webhook validado (nunca a partir de uma resposta direta ao
    navegador do usuário, que é falsificável). Ver
    services/billing_service.py.

    O `plano_id` referencia qual plano está sendo cobrado: 'aluno_fit'
    (aluno OU professor com até 2 alunos -- destrava só Estatísticas/
    FitBot), 'professor_pro'/'professor_premium' (só professor com mais
    alunos -- destrava Estatísticas/FitBot E a capacidade de gerenciar
    mais alunos). Um professor nunca tem duas assinaturas simultâneas;
    se a contagem de alunos exige upgrade, é o MESMO registro que muda
    de plano_id, não um registro novo.

    status possíveis:
      'trialing'  -- dentro do período de teste grátis (30 dias, dá
                     acesso a Estatísticas/FitBot mas NÃO à gestão de
                     mais de 2 alunos -- ver
                     BillingService.pode_cadastrar_aluno)
      'active'    -- assinatura paga e em dia
      'past_due'  -- pagamento atrasado, dentro da carência (3 dias
                     para Plano Fit, 15 dias para Pró/Premium -- ver
                     CARENCIA_DIAS_PADRAO / CARENCIA_DIAS_PROFESSOR_GESTAO)
      'blocked'   -- carência esgotada: bloqueia Estatísticas/FitBot
                     sempre, e também a gestão de alunos quando o plano
                     era Pró/Premium (o vínculo com os alunos NÃO é
                     apagado, só o acesso às telas)
      'canceled'  -- cancelada pelo usuário ou pelo gateway
    """
    __tablename__ = 'assinaturas'

    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True, index=True)
    plano_id = db.Column(db.Integer, db.ForeignKey('planos.id'), nullable=True)

    status = db.Column(db.String(20), nullable=False, default='trialing', index=True)

    gateway_customer_id = db.Column(db.String(60), nullable=True)
    gateway_subscription_id = db.Column(db.String(60), nullable=True, index=True)

    trial_termina_em = db.Column(db.DateTime(timezone=True), nullable=True)
    # Só usado pelo fluxo Pix (ver forma_pagamento abaixo): até quando
    # o pagamento avulso confirmado mantém o plano ativo. Pra cartão,
    # quem controla a renovação é a assinatura recorrente no Asaas --
    # este campo fica None nesse caso.
    periodo_atual_fim = db.Column(db.DateTime(timezone=True), nullable=True)
    carencia_termina_em = db.Column(db.DateTime(timezone=True), nullable=True)
    cancelado_em = db.Column(db.DateTime(timezone=True), nullable=True)
    # Id (no Asaas) do último payment que efetivamente confirmou/ativou
    # o plano (EVENTOS_CONFIRMACAO_PAGAMENTO). Usado só pra decidir se
    # um webhook de atraso/cancelamento posterior é sobre ESSA cobrança
    # (regride o status de verdade) ou sobre uma cobrança antiga já
    # substituída por um pagamento mais novo (ignora -- ver
    # BillingService._deve_ignorar_evento_regressivo). Sem isso, uma
    # cobrança Pix antiga que vence/é cancelada DEPOIS que uma nova já
    # foi paga derrubava um plano em dia.
    gateway_ultimo_pagamento_confirmado_id = db.Column(db.String(60), nullable=True)

    # Quando a assinatura entrou em atraso (começo do past_due atual) --
    # é o "dia 0" da régua de notificações de vencimento (ver
    # BillingService._iniciar_atraso / notificar_vencimentos_pendentes).
    # None enquanto está em dia. Zerado de volta pra None assim que o
    # pagamento confirma de novo (não é histórico -- só marca o atraso
    # ATUAL, se houver).
    vencido_em = db.Column(db.DateTime(timezone=True), nullable=True)
    # Quantos dias desde vencido_em já foram notificados pela última vez
    # -- evita notificar duas vezes no mesmo dia caso o job de
    # notificação rode mais de uma vez (idempotência simples).
    ultima_notificacao_vencimento_dias = db.Column(db.Integer, nullable=True)
    # Última vez que o professor foi notificado de que o plano de
    # gestão atual não cobre mais a quantidade de alunos que ele tem
    # (upgrade necessário) -- controla o intervalo entre lembretes
    # (ver BillingService.notificar_professores_tier_desatualizado).
    # Sempre None pra assinatura de aluno (só professor usa isso).
    tier_desatualizado_notificado_em = db.Column(db.DateTime(timezone=True), nullable=True)

    # forma_pagamento: 'cartao' (checkout hospedado, cobrança
    # recorrente automática todo mês) ou 'pix' (pagamento avulso --
    # sem débito automático -- que ativa o plano por ~1 mês; pra
    # continuar depois disso, o usuário paga um novo Pix. Ver
    # BillingService.criar_pagamento_pix_ativacao).
    forma_pagamento = db.Column(db.String(10), nullable=False, default='cartao')
    # Últimos 4 dígitos e bandeira do cartão em uso, só pra EXIBIÇÃO
    # ("Cartão final 4242") -- nunca guardamos o número completo, que
    # nem chega a passar pelo nosso servidor. Preenchido a partir do
    # campo creditCard do payload de payment que o Asaas manda no
    # webhook (quando presente). Fica None pra assinaturas via Pix.
    cartao_ultimos_digitos = db.Column(db.String(4), nullable=True)
    cartao_bandeira = db.Column(db.String(30), nullable=True)

    # Cortesia concedida pelo admin (ver BillingService.conceder_cortesia):
    # uma camada POR CIMA do status de pagamento -- enquanto vigente, o
    # aluno é tratado como Plano Fit pago e o professor como Premium pago,
    # sem que o status real (trialing/active/past_due/...) seja alterado.
    # Webhooks e crons continuam mexendo no status normalmente; quando a
    # cortesia acaba (cortesia_ate) ou é revogada, vale de novo o status
    # real. cortesia_desde None = sem cortesia; cortesia_ate None = sem prazo.
    cortesia_desde = db.Column(db.DateTime(timezone=True), nullable=True)
    cortesia_ate = db.Column(db.DateTime(timezone=True), nullable=True)
    cortesia_motivo = db.Column(db.String(200), nullable=True)
    cortesia_concedida_por_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    # Quando o aviso "sua cortesia termina em 7 dias" saiu (não repete).
    cortesia_aviso_fim_em = db.Column(db.DateTime(timezone=True), nullable=True)

    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    usuario = db.relationship('User', foreign_keys=[usuario_id], backref=db.backref('assinatura', uselist=False))
    cortesia_concedida_por = db.relationship('User', foreign_keys=[cortesia_concedida_por_id])
    plano = db.relationship('Plano', foreign_keys=[plano_id])

    @staticmethod
    def _aware(dt):
        """SQLite não guarda timezone: um DateTime(timezone=True) volta
        do banco 'naive' mesmo tendo sido salvo com tzinfo (ao contrário
        do Postgres, que preserva). Sem isso, comparar com datetime.now
        (aware) gera TypeError. Mesmo padrão usado em
        PasswordResetToken._lookup_valid_reset_token."""
        if dt is not None and dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt

    def cortesia_vigente(self, agora=None):
        """True se há uma cortesia do admin valendo agora (sem prazo, ou
        com cortesia_ate no futuro)."""
        if self.cortesia_desde is None:
            return False
        fim = self._aware(self.cortesia_ate)
        return fim is None or fim > (agora or datetime.now(timezone.utc))

    def acesso_premium_ativo(self):
        """True se o usuário deve ter acesso às telas de Estatísticas/
        FitBot agora. Único ponto de verdade consultado pelo decorator
        -- só lê o status já sincronizado via webhook, nunca recalcula
        nada chamando o gateway aqui. Vale pra aluno e professor: um
        professor com Pró/Premium ativo passa aqui tanto quanto um com
        Plano Fit -- o que importa é só o status, não qual plano."""
        agora = datetime.now(timezone.utc)
        if self.cortesia_vigente(agora):
            return True
        if self.status == 'active':
            return True
        if self.status == 'trialing':
            trial_termina_em = self._aware(self.trial_termina_em)
            return trial_termina_em is None or trial_termina_em > agora
        if self.status == 'past_due':
            # Carência: mantém acesso até carencia_termina_em mesmo com
            # pagamento atrasado -- dá tempo do Asaas tentar recobrar
            # automaticamente antes de bloquear.
            carencia_termina_em = self._aware(self.carencia_termina_em)
            return carencia_termina_em is not None and carencia_termina_em > agora
        return False

    def __repr__(self):
        return f'<Assinatura usuario={self.usuario_id} status={self.status}>'


class EventoWebhookAsaas(db.Model):
    """Registro de eventos de webhook do Asaas já processados, para
    idempotência -- gateways de pagamento reenviam o mesmo evento em
    caso de timeout na resposta anterior, e processá-lo duas vezes pode
    gerar dupla liberação de acesso ou dupla contabilização. event_id
    vem do próprio payload enviado pelo Asaas (campo "id" do evento)."""
    __tablename__ = 'eventos_webhook_asaas'

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.String(80), unique=True, nullable=False, index=True)
    tipo_evento = db.Column(db.String(60), nullable=False)
    processado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    def __repr__(self):
        return f'<EventoWebhookAsaas {self.tipo_evento} {self.event_id}>'


class PagamentoRecebido(db.Model):
    """Registro histórico de cada pagamento confirmado pelo Asaas --
    UMA linha por cobrança paga (diferente de Assinatura, que só guarda
    o status ATUAL). Existe para alimentar a tela financeira do admin
    (services/financeiro_service.py) com totais por período, plano,
    forma de pagamento e tipo de usuário, sem precisar re-consultar o
    Asaas a cada filtro.

    Gravado em BillingService._aplicar_evento, no mesmo momento em que
    um evento de confirmação de pagamento (PAYMENT_CONFIRMED/
    PAYMENT_RECEIVED) é aplicado à Assinatura. gateway_payment_id é
    único para não duplicar linha quando o Asaas manda os dois eventos
    para a mesma cobrança (CONFIRMED e depois RECEIVED).

    plano_codigo e tipo_usuario ficam congelados (snapshot) no momento
    do pagamento -- se o usuário depois trocar de plano ou o admin
    renomear/desativar o Plano, o histórico não deve mudar
    retroativamente."""
    __tablename__ = 'pagamentos_recebidos'

    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    plano_id = db.Column(db.Integer, db.ForeignKey('planos.id'), nullable=True)

    gateway_payment_id = db.Column(db.String(60), unique=True, nullable=False, index=True)
    plano_codigo = db.Column(db.String(30), nullable=True)
    tipo_usuario = db.Column(db.String(20), nullable=True)  # 'aluno' ou 'professor', no momento do pagamento
    forma_pagamento = db.Column(db.String(10), nullable=False)  # 'cartao' ou 'pix'

    valor_bruto_centavos = db.Column(db.Integer, nullable=False)
    taxa_asaas_centavos = db.Column(db.Integer, nullable=True)  # None quando o Asaas não informou netValue no webhook
    valor_liquido_centavos = db.Column(db.Integer, nullable=True)

    confirmado_em = db.Column(db.DateTime(timezone=True), nullable=False, index=True,
                              default=lambda: datetime.now(timezone.utc))

    usuario = db.relationship('User', foreign_keys=[usuario_id])
    plano = db.relationship('Plano', foreign_keys=[plano_id])

    def __repr__(self):
        return f'<PagamentoRecebido {self.gateway_payment_id} R${self.valor_bruto_centavos/100:.2f}>'


class FitBotChamada(db.Model):
    """Registro técnico de cada chamada feita a um provedor de IA pelo
    FitBot (Groq, Gemini ou a reserva OpenAI) -- ver services/fitbot_service.py.

    Existe só para alimentar o card "FitBot (uso de IA)" do painel de
    monitoramento do admin (quantas chamadas, taxa de sucesso, latência
    média e tokens consumidos por provedor) -- NUNCA guarda o conteúdo
    da mensagem do usuário nem da resposta da IA, só metadados técnicos
    da chamada em si.

    Gravado em best-effort (nunca deve derrubar o fluxo do FitBot se a
    escrita falhar) logo após cada chamada HTTP ao provedor, dentro de
    _chamar_groq / _chamar_gemini / _chamar_openai_reserva."""
    __tablename__ = 'fitbot_chamadas'

    id = db.Column(db.Integer, primary_key=True)
    provedor = db.Column(db.String(20), nullable=False, index=True)  # 'groq' | 'gemini' | 'openai_reserva'
    sucesso = db.Column(db.Boolean, nullable=False)
    duracao_ms = db.Column(db.Integer, nullable=False)
    tokens_entrada = db.Column(db.Integer, nullable=True)
    tokens_saida = db.Column(db.Integer, nullable=True)
    motivo_falha = db.Column(db.String(120), nullable=True)  # curto -- ex: "HTTP 503", "rate limit (429)"
    # Quem perguntou, para o consumo por usuário (vazio nas anteriores a 27/12/2026).
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL', name='fk_fitbot_chamadas_user_id'),
                        nullable=True, index=True)
    criado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)

    def __repr__(self):
        return f'<FitBotChamada {self.provedor} sucesso={self.sucesso} {self.duracao_ms}ms>'


class FitBotMensagem(db.Model):
    """Uma mensagem do usuário respondida pelo FitBot -- base da cota
    diária por usuário, do teto mensal e dos números da tela Admin >
    FitBot. Diferente de FitBotChamada (uma linha por chamada HTTP a um
    provedor, inclusive a reserva), aqui é uma linha por pergunta
    respondida com sucesso. Não guarda o texto da conversa, só quem, quando
    e o tipo."""
    __tablename__ = 'fitbot_mensagens'
    __table_args__ = (
        db.Index('ix_fitbot_mensagens_user_criado', 'user_id', 'criado_em'),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    modo = db.Column(db.String(10), nullable=False, default='texto')  # 'texto' | 'imagem'
    criado_em = db.Column(db.DateTime(timezone=True), nullable=False,
                          default=lambda: datetime.now(timezone.utc), index=True)

    def __repr__(self):
        return f'<FitBotMensagem user={self.user_id} {self.modo}>'


class HistoricoMetricas(db.Model):
    """Snapshot periódico das métricas técnicas do painel de
    monitoramento (processo, banco, cache, Railway e FitBot) -- ver
    services/historico_metricas_service.py.

    O painel (services/monitoring_service.py) só mostra o instante
    atual; esta tabela guarda uma amostra a cada ~10 minutos (via
    `flask monitoramento-capturar-snapshot`, rodado pelo Railway Cron)
    para dar histórico/tendência e ajudar a identificar gargalos ao
    longo do tempo. `dados` fica solto em JSON (em vez de uma coluna
    por métrica) de propósito -- o conjunto de métricas coletadas muda
    com frequência e uma coluna por métrica exigiria uma migration a
    cada ajuste no painel.

    Retenção curta (ver HistoricoMetricasService.limpar_antigas) -- não
    é uma série histórica de longo prazo, só o suficiente para achar
    padrões de horário de pico e correlacionar picos entre si."""
    __tablename__ = 'historico_metricas'

    id = db.Column(db.Integer, primary_key=True)
    coletado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    dados = db.Column(db.JSON, nullable=False)

    def __repr__(self):
        return f'<HistoricoMetricas {self.coletado_em}>'


class AcessoTela(db.Model):
    """Contador agregado de acessos por tela, para o relatório "Telas
    mais acessadas" do admin -- ver services/acesso_tela_service.py.

    De propósito 1 linha por (endpoint, papel, dia) com um contador que
    só incrementa -- não 1 linha por request -- pelo mesmo motivo do
    EventoAnalytics acima: dá pra saber quais telas são mais usadas sem
    guardar QUEM acessou nem em que horário exato. `papel` é
    'aluno'/'professor'/'admin'/'anonimo' -- nunca o usuário
    específico, e várias pessoas sempre compartilham o mesmo papel."""
    __tablename__ = 'acessos_tela'

    id = db.Column(db.Integer, primary_key=True)
    endpoint = db.Column(db.String(120), nullable=False, index=True)  # ex: 'aluno.versoes'
    papel = db.Column(db.String(20), nullable=False)  # 'aluno' | 'professor' | 'admin' | 'anonimo'
    data = db.Column(db.Date, nullable=False, index=True)
    contagem = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint('endpoint', 'papel', 'data', name='uq_acesso_tela_endpoint_papel_data'),
    )

    def __repr__(self):
        return f'<AcessoTela {self.endpoint} {self.papel} {self.data}: {self.contagem}>'


class CrashLog(db.Model):
    """Registro de travamentos da aplicação -- frontend e backend --
    para o painel /admin/crash-logs (ver services/crash_log_service.py).

    Frontend: gravado via POST público (sem login) em
    /admin/crash-logs/api/reportar, chamado por
    static/js/crash-watchdog.js quando captura um erro JS não tratado,
    uma promise rejeitada sem catch, a UI travada por tempo demais
    (thread principal bloqueada) ou indício de que a sessão anterior
    encerrou de forma anormal (ex: o processo do PWA sendo matado pelo
    sistema por falta de memória).

    Backend: gravado por app.py:erro_500, logo antes de renderizar a
    página genérica de erro 500.

    `usuario_id` fica nulo quando o travamento acontece antes do login
    (ex: na própria tela de login) ou quando o usuário não está mais
    autenticado no momento do erro."""
    __tablename__ = 'crash_logs'

    id = db.Column(db.Integer, primary_key=True)
    origem = db.Column(db.String(10), nullable=False, index=True)  # 'frontend' | 'backend'
    tipo = db.Column(db.String(40), nullable=False)  # frontend: 'js_error'/'promise_rejeitada'/'ui_travada'/'crash_anterior'; backend: classe da exceção
    mensagem = db.Column(db.Text, nullable=False)
    detalhes = db.Column(db.Text, nullable=True)  # stack trace (JS) ou traceback (Python)
    url = db.Column(db.String(500), nullable=True)
    user_agent = db.Column(db.String(300), nullable=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    criado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)

    usuario = db.relationship('User', foreign_keys=[usuario_id])

    def __repr__(self):
        return f'<CrashLog {self.origem}:{self.tipo} {self.criado_em}>'


class EventoAnalytics(db.Model):
    """Analytics de produto -- privacy-first, 100% server-side (ver
    services/analytics_service.py). Nenhum script de terceiro, nenhum
    cookie de rastreamento: cada evento é gravado direto aqui, no
    próprio banco do FitLog, o que mantém a política de privacidade
    (que promete não usar ferramentas de rastreamento de terceiros)
    verdadeira sem precisar reescrevê-la.

    De propósito, guarda só o nome do evento e parâmetros agregados,
    não-identificáveis (ex: exercise_count, value, currency) --
    NUNCA e-mail, nome, CPF, telefone, ID de usuário/aluno/professor
    ou conteúdo de treino. Ver AnalyticsService.EVENTOS_PERMITIDOS
    para a lista fechada de eventos aceitos."""
    __tablename__ = 'eventos_analytics'

    id = db.Column(db.Integer, primary_key=True)
    nome_evento = db.Column(db.String(60), nullable=False, index=True)
    parametros = db.Column(db.JSON, nullable=True)
    criado_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)

    def __repr__(self):
        return f'<EventoAnalytics {self.nome_evento} {self.criado_em}>'


# =====================================================
# MODELOS DE DADOS
# =====================================================

class VersaoGlobal(db.Model):
    __tablename__ = 'versoes_globais'
    id = db.Column(db.Integer, primary_key=True)
    numero_versao = db.Column(db.Integer, nullable=False)
    descricao = db.Column(db.String(200), nullable=False)
    divisao = db.Column(db.String(10), nullable=False, default='ABC')
    data_inicio = db.Column(db.Date, nullable=False)
    data_fim = db.Column(db.Date)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Validade opcional da versão, em meses, contada a partir de
    # data_inicio (que já é sempre a data real de início de uso: data da
    # criação da versão ou da clonagem, nunca uma data escolhida pelo
    # cliente -- ver VersaoService.create_livre/clonar_versao*). Nula =
    # versão sem prazo (comportamento de sempre, compatível com versões
    # já existentes).
    validade_meses = db.Column(db.Integer, nullable=True)

    # Marca quando o alerta de "expirando" já foi disparado (aluno +
    # professor, ver services/notificacao_service.py e o comando CLI
    # "versoes-alertar-expiracao"), pra nunca notificar duas vezes a
    # mesma expiração. Nula = ainda não alertado. É resetado pra None se
    # a validade for alterada, pra permitir alertar de novo se fizer
    # sentido com o novo prazo.
    alerta_expiracao_enviado_em = db.Column(db.DateTime(timezone=True), nullable=True)
    # Ficha que esta substituiu quando a PRÓPRIA pessoa trocou (vazio se veio
    # do professor ou não houve troca). Ver VersaoService.ficha_para_voltar.
    substituiu_id = db.Column(
        db.Integer, db.ForeignKey('versoes_globais.id', name='fk_versoes_globais_substituiu_id', ondelete='SET NULL'),
        nullable=True)

    treinos = db.relationship('TreinoVersao', backref='versao_ref', lazy=True, cascade='all, delete-orphan')
    registros = db.relationship('RegistroTreino', backref='versao_ref', lazy=True, cascade='all, delete-orphan')

    __table_args__ = (
        db.UniqueConstraint('user_id', 'numero_versao', name='unique_versao_por_usuario'),
        db.Index('idx_versao_user_data', 'user_id', 'data_inicio', 'data_fim'),
    )

    @property
    def data_expiracao(self):
        """Data em que a validade acaba, ou None se a versão não tem
        prazo definido (validade_meses nula)."""
        if not self.validade_meses:
            return None
        from dateutil.relativedelta import relativedelta
        return self.data_inicio + relativedelta(months=self.validade_meses)

    @property
    def dias_para_expirar(self):
        """Quantos dias faltam pra data_expiracao (negativo se já
        passou). None se a versão não tem prazo definido."""
        data_exp = self.data_expiracao
        if data_exp is None:
            return None
        from utils.format_utils import data_atual  # data de Brasília (date.today() é UTC no servidor)
        return (data_exp - data_atual()).days


class TreinoVersao(db.Model):
    """Um treino (letra A, B, C...) dentro de uma versão do usuário.

    A identidade do treino (código, nome, descrição) vive inteiramente
    aqui, por versão -- não existe mais uma tabela "treinos" compartilhada
    entre versões. Cada versão tem seus próprios treinos, com sua própria
    letra, criada automaticamente em sequência (A, B, C...) conforme os
    treinos são adicionados na tela "Cadastrar Treinos".
    """
    __tablename__ = 'treinos_versao'
    id = db.Column(db.Integer, primary_key=True)
    versao_id = db.Column(db.Integer, db.ForeignKey('versoes_globais.id', ondelete='CASCADE'), nullable=False)
    codigo = db.Column(db.String(1), nullable=False)
    nome_treino = db.Column(db.String(100), nullable=False)
    descricao_treino = db.Column(db.String(200))
    ordem = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    exercicios = db.relationship(
        'VersaoExercicio', back_populates='treino_versao', lazy=True,
        cascade='all, delete-orphan', order_by='VersaoExercicio.ordem'
    )

    @property
    def nome(self):
        """Alias de compatibilidade com o antigo campo Treino.nome."""
        return self.nome_treino

    @property
    def descricao(self):
        """Alias de compatibilidade com o antigo campo Treino.descricao."""
        return self.descricao_treino

    __table_args__ = (
        db.UniqueConstraint('versao_id', 'codigo', name='unique_treino_na_versao'),
        db.Index('idx_treino_versao_versao', 'versao_id'),
    )


class VersaoExercicio(db.Model):
    __tablename__ = 'versao_exercicios'

    id = db.Column(db.Integer, primary_key=True)
    treino_versao_id = db.Column(db.Integer, db.ForeignKey('treinos_versao.id', ondelete='CASCADE'), nullable=False)

    # Duas FKs: uma para exercícios do usuário, outra para exercícios do catálogo
    # (exercicio_base_id aponta hoje para exercicios_sistema — nome mantido por
    # compatibilidade com código/templates existentes que já usam esse nome)
    exercicio_usuario_id = db.Column(db.Integer, db.ForeignKey('exercicios_usuario.id', ondelete='CASCADE'))
    exercicio_base_id = db.Column(db.Integer, db.ForeignKey('exercicios_sistema.id', ondelete='CASCADE'))

    ordem = db.Column(db.Integer, default=0)

    # Observação curta e específica deste exercício DENTRO deste treino
    # (ex: "pegada aberta", "cadência lenta na descida") -- diferente de
    # ExercicioUsuario.observacoes, que é sobre o exercício em si e vale
    # para todos os treinos onde ele aparece.
    observacao = db.Column(db.String(60))

    # Meta deste exercício neste treino (T4): "4 × 10–12" = meta_series 4,
    # meta_reps_min 10, meta_reps_max 12; número fixo grava min = max (o
    # cadastro atual tem um campo só de repetições e grava sempre min = max;
    # faixas antigas continuam valendo).
    # Tudo opcional -- aparece na tela de registro (séries iniciais, selo
    # "Meta" e dica de progressão). Validação em parse_meta_form.
    meta_series = db.Column(db.SmallInteger)
    meta_reps_min = db.Column(db.SmallInteger)
    meta_reps_max = db.Column(db.SmallInteger)
    # Carga da meta (kg), opcional -- o cadastro tem Carga, Repetições e
    # Séries como o registro. Com "Meta" escolhido no registrar treino, a
    # carga vem daqui; sem ela, continua a do último treino.
    meta_carga = db.Column(db.Numeric(5, 1))

    @property
    def meta_texto(self):
        """'4 × 12 · 14 kg', '4 × 10–12', '4 séries', '10–12 reps' ou '' (sem meta)."""
        ex = self.exercicio_base or self.exercicio_usuario
        if ex is not None and getattr(ex, 'modo_registro', None) == 'tempo':
            return ''  # cardio: tempo e distância, sem séries × repetições
        return formatar_meta(self.meta_series, self.meta_reps_min, self.meta_reps_max, self.meta_carga)

    # Relacionamentos
    treino_versao = db.relationship('TreinoVersao', back_populates='exercicios')
    exercicio_usuario = db.relationship('ExercicioUsuario', foreign_keys=[exercicio_usuario_id])
    exercicio_base = db.relationship('ExercicioSistema', foreign_keys=[exercicio_base_id])

    # Validação: exatamente uma das FKs deve ser preenchida
    __table_args__ = (
        db.CheckConstraint(
            '(exercicio_usuario_id IS NOT NULL AND exercicio_base_id IS NULL) OR '
            '(exercicio_usuario_id IS NULL AND exercicio_base_id IS NOT NULL)',
            name='check_exactly_one_exercicio'
        ),
        db.UniqueConstraint('treino_versao_id', 'exercicio_usuario_id', name='unique_exercicio_usuario_na_versao'),
        db.UniqueConstraint('treino_versao_id', 'exercicio_base_id', name='unique_exercicio_base_na_versao'),
        db.Index('idx_versao_exercicio_treino', 'treino_versao_id'),
    )

    @hybrid_property
    def exercicio(self):
        """Retorna o objeto exercício (seja do usuário ou base)"""
        return self.exercicio_usuario or self.exercicio_base

    # ============================================================
    # NOVAS PROPERTIES PARA COMPATIBILIDADE
    # ============================================================

    @hybrid_property
    def exercicio_id(self):
        """Retorna o ID do exercício, independente da origem."""
        return self.exercicio_usuario_id or self.exercicio_base_id

    @exercicio_id.expression
    def exercicio_id(cls):
        return db.func.coalesce(cls.exercicio_usuario_id, cls.exercicio_base_id)

    @property
    def tipo_exercicio(self):
        """Retorna 'usuario' ou 'base'."""
        return 'usuario' if self.exercicio_usuario_id else 'base'

class RegistroTreino(db.Model):
    __tablename__ = 'registros_treino'

    id = db.Column(db.Integer, primary_key=True)

    treino_versao_id = db.Column(db.Integer, db.ForeignKey('treinos_versao.id', ondelete='CASCADE'), nullable=False)
    versao_id = db.Column(db.Integer, db.ForeignKey('versoes_globais.id'), nullable=False)

    periodo = db.Column(db.String(50), nullable=False)
    semana = db.Column(db.Integer, nullable=False)

    # Duas FKs: uma para exercícios do usuário, outra para exercícios base
    exercicio_usuario_id = db.Column(
        db.Integer,
        db.ForeignKey('exercicios_usuario.id', ondelete='CASCADE'),
        nullable=True
    )

    exercicio_base_id = db.Column(
        db.Integer,
        db.ForeignKey('exercicios_sistema.id', ondelete='CASCADE'),
        nullable=True
    )

    data_registro = db.Column(db.DateTime, nullable=False)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False
    )

    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    series = db.relationship(
        'HistoricoTreino',
        backref='registro_ref',
        lazy=True, 
        cascade='all, delete-orphan'
    )

    treino_ref = db.relationship(
        'TreinoVersao',
        backref='registros',
        lazy=True
    )

    exercicio = db.relationship(
        'ExercicioUsuario',
        foreign_keys=[exercicio_usuario_id],
        backref='registros'
    )

    exercicio_base = db.relationship(
        'ExercicioSistema',
        foreign_keys=[exercicio_base_id],
        backref='registros'
    )

    __table_args__ = (
        db.CheckConstraint(
            '(exercicio_usuario_id IS NOT NULL AND exercicio_base_id IS NULL) OR '
            '(exercicio_usuario_id IS NULL AND exercicio_base_id IS NOT NULL)',
            name='check_registro_exactly_one_exercicio'
        ),
        db.Index('idx_registro_user_data', 'user_id', 'data_registro'),
        db.Index('idx_registro_busca', 'user_id', 'treino_versao_id', 'periodo', 'semana'),
        db.Index('idx_registro_exercicio_usuario', 'exercicio_usuario_id'),
        db.Index('idx_registro_exercicio_base', 'exercicio_base_id'),
        db.Index('idx_registro_versao', 'versao_id'),
        db.Index('idx_registro_periodo_semana', 'periodo', 'semana'),
    )

    @hybrid_property
    def exercicio_id(self):
        return self.exercicio_usuario_id or self.exercicio_base_id

    @exercicio_id.expression
    def exercicio_id(cls):
        return db.func.coalesce(cls.exercicio_usuario_id, cls.exercicio_base_id)


class HistoricoTreino(db.Model):
    __tablename__ = 'historico_treino'
    id = db.Column(db.Integer, primary_key=True)
    registro_id = db.Column(db.Integer, db.ForeignKey('registros_treino.id', ondelete='CASCADE'), nullable=False)
    # Série de força: carga + repetições. Série de CARDIO (exercício com
    # modo_registro='tempo', ver services/cardio.py): carga/repetições
    # vazias e duracao_segundos preenchida (+ distância/intensidade
    # opcionais) -- por isso NULL aqui; somas de carga × repetições
    # ignoram essas linhas sozinhas.
    carga = db.Column(db.Numeric(5,1), nullable=True)
    repeticoes = db.Column(db.Integer, nullable=True)
    ordem = db.Column(db.Integer, default=0)
    tempo_treino = db.Column(db.Integer, nullable=True)  # Duração total do treino em segundos (cronômetro do topo)
    duracao_segundos = db.Column(db.Integer, nullable=True)   # cardio: tempo do exercício
    distancia_km = db.Column(db.Numeric(6, 2), nullable=True)  # cardio: opcional
    intensidade = db.Column(db.String(10), nullable=True)      # cardio: leve | moderada | forte

    @property
    def eh_cardio(self):
        return self.duracao_segundos is not None

    @property
    def resumo_cardio(self):
        from services.cardio import resumo_serie_cardio
        return resumo_serie_cardio(self)
    
    __table_args__ = (
        db.Index('idx_historico_registro', 'registro_id'),
        db.Index('idx_historico_carga', 'carga'),
    )


# =====================================================
# NOTIFICAÇÕES
# =====================================================

class Notificacao(db.Model):
    """Notificação in-app entre aluno e professor vinculados.

    Cobre dois sentidos:
    - Aluno -> Professor: aluno finaliza um treino (registro) ou altera
      algo em seus próprios treinos/versões (editar, excluir, substituir
      exercícios, finalizar versão etc).
    - Professor -> Aluno: professor edita/exclui/finaliza algo no treino
      do aluno.

    Sem infraestrutura de push (ver static/sw.js): puramente in-app,
    lida via polling da tela/menu de notificações.
    """
    __tablename__ = 'notificacoes'

    id = db.Column(db.Integer, primary_key=True)

    # Quem recebe a notificação (o "dono" dela na tela).
    destinatario_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)

    # Quem causou o evento (aluno ou professor) -- SET NULL em vez de
    # CASCADE: se o autor for excluído, a notificação em si (histórico
    # do destinatário) não precisa desaparecer junto.
    remetente_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)

    # Categoria do evento -- usada só para escolher ícone/estilo na tela,
    # nunca para lógica de permissão. Ex: 'treino_finalizado',
    # 'treino_editado', 'treino_excluido', 'treino_adicionado',
    # 'versao_finalizada', 'versao_excluida'.
    tipo = db.Column(db.String(40), nullable=False)

    titulo = db.Column(db.String(150), nullable=False)
    mensagem = db.Column(db.String(300), nullable=False)

    # Link relativo (ex: /aluno/versao/12) para onde o clique na
    # notificação deve levar. Opcional -- algumas notificações (ex:
    # versão excluída) não têm mais uma página de destino válida.
    url = db.Column(db.String(255), nullable=True)

    # Chave usada para AGRUPAR eventos em rajada (ex: aluno editando o
    # mesmo treino várias vezes em poucos minutos) -- convenção:
    # "treino:<treino_versao_id>" ou "versao:<versao_id>" ou
    # "registro:<treino_id>:<data_iso>" (ver NotificacaoService.
    # criar_ou_agrupar). Nula em tipos que nunca agrupam.
    chave_agrupamento = db.Column(db.String(80), nullable=True)

    # Quantas vezes o mesmo evento (mesma chave_agrupamento, ainda não
    # lido, dentro da janela de agrupamento) aconteceu em sequência --
    # 1 é o normal; >1 vira um "3x" na tela em vez de 3 linhas
    # separadas. Ver NotificacaoService.JANELA_AGRUPAMENTO_MINUTOS.
    ocorrencias = db.Column(db.Integer, default=1, nullable=False)

    lida = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    destinatario = db.relationship(
        'User', foreign_keys=[destinatario_id],
        backref=db.backref('notificacoes', lazy='dynamic', cascade='all, delete-orphan')
    )
    remetente = db.relationship('User', foreign_keys=[remetente_id])

    __table_args__ = (
        db.Index('idx_notificacao_destinatario', 'destinatario_id', 'lida', 'created_at'),
        db.Index('idx_notificacao_agrupamento', 'destinatario_id', 'chave_agrupamento', 'lida'),
    )

    def __repr__(self):
        return f'<Notificacao {self.id} tipo={self.tipo} destinatario={self.destinatario_id} lida={self.lida}>'


# =====================================================
# AVALIAÇÃO DO PROFESSOR PELO ALUNO (nota de 1 a 5 estrelas)
# =====================================================

class AvaliacaoProfessor(db.Model):
    """Nota (1-5) que um aluno dá ao seu professor, exibida como média
    na página pública dele (se professor_mostrar_avaliacoes=True). Um
    aluno só pode ter UMA nota por professor -- avaliar de novo
    atualiza a existente em vez de criar outra (ver unique constraint
    abaixo e AvaliacaoProfessorService.avaliar)."""
    __tablename__ = 'avaliacoes_professor'

    id = db.Column(db.Integer, primary_key=True)
    aluno_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    professor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    nota = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
                            onupdate=lambda: datetime.now(timezone.utc))

    aluno = db.relationship('User', foreign_keys=[aluno_id])
    professor = db.relationship('User', foreign_keys=[professor_id], backref=db.backref(
        'avaliacoes_recebidas', lazy='dynamic', cascade='all, delete-orphan'))

    __table_args__ = (
        db.UniqueConstraint('aluno_id', 'professor_id', name='uq_avaliacao_aluno_professor'),
        db.CheckConstraint('nota >= 1 AND nota <= 5', name='ck_avaliacao_nota_1_a_5'),
        db.Index('idx_avaliacao_professor', 'professor_id'),
    )

    def __repr__(self):
        return f'<AvaliacaoProfessor aluno={self.aluno_id} professor={self.professor_id} nota={self.nota}>'


class PesoCorporal(db.Model):
    """Uma pesagem do usuário: no máximo uma por dia (pesar de novo no
    mesmo dia substitui). Lançada no resumo depois de salvar o treino,
    pela tela Estatísticas, pelo perfil ou pelo professor do aluno.

    User.peso_kg continua existindo e passa a ser sempre o peso da
    pesagem mais recente (services/peso_service.py mantém os dois em
    sincronia) -- quem já lia o peso do perfil não muda nada.

    `data` é a data local (America/Sao_Paulo), sem hora."""
    __tablename__ = 'pesos_corporais'

    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    data = db.Column(db.Date, nullable=False)
    peso_kg = db.Column(db.Numeric(6, 3), nullable=False)
    # 'treino' (resumo pós-treino), 'manual' (Estatísticas), 'perfil',
    # 'professor' (lançada pelo professor do aluno)
    origem = db.Column(db.String(15), nullable=False, default='manual', server_default='manual')
    registrado_por_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    criado_em = db.Column(db.DateTime(timezone=True), nullable=False,
                          default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        db.UniqueConstraint('usuario_id', 'data', name='uq_peso_corporal_usuario_data'),
        db.CheckConstraint('peso_kg >= 30 AND peso_kg <= 300', name='ck_peso_corporal_faixa'),
    )

    def __repr__(self):
        return f'<PesoCorporal usuario={self.usuario_id} {self.data} {self.peso_kg} kg>'


class AvaliacaoFisica(db.Model):
    """Avaliação física do usuário: peso, altura, circunferências (cm) e
    dobras cutâneas (mm). No máximo uma por dia; salvar de novo a mesma
    data substitui. Só peso e altura são obrigatórios.

    É dado de saúde (LGPD, art. 11): só existe com o consentimento
    'avaliacao_fisica' ativo, e revogar apaga tudo (ver
    services/avaliacao_fisica_service.py). O peso também entra no
    histórico de pesagens (PesoCorporal).

    `data` é a data local (America/Sao_Paulo), sem hora."""
    __tablename__ = 'avaliacoes_fisicas'

    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    data = db.Column(db.Date, nullable=False)
    peso_kg = db.Column(db.Numeric(6, 3), nullable=False)
    altura_cm = db.Column(db.Numeric(4, 1), nullable=False)
    # Circunferências (cm)
    torax_cm = db.Column(db.Numeric(4, 1))
    cintura_cm = db.Column(db.Numeric(4, 1))
    abdomen_cm = db.Column(db.Numeric(4, 1))
    quadril_cm = db.Column(db.Numeric(4, 1))
    coxa_cm = db.Column(db.Numeric(4, 1))
    panturrilha_cm = db.Column(db.Numeric(4, 1))
    braco_cm = db.Column(db.Numeric(4, 1))
    antebraco_cm = db.Column(db.Numeric(4, 1))
    # Dobras cutâneas (mm)
    dobra_peitoral_mm = db.Column(db.Numeric(4, 1))
    dobra_abdominal_mm = db.Column(db.Numeric(4, 1))
    dobra_coxa_mm = db.Column(db.Numeric(4, 1))
    dobra_triceps_mm = db.Column(db.Numeric(4, 1))
    dobra_suprailiaca_mm = db.Column(db.Numeric(4, 1))
    # Quem lançou: hoje sempre o próprio usuário.
    registrado_por_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    criado_em = db.Column(db.DateTime(timezone=True), nullable=False,
                          default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        db.UniqueConstraint('usuario_id', 'data', name='uq_avaliacao_fisica_usuario_data'),
        db.CheckConstraint('peso_kg >= 30 AND peso_kg <= 300', name='ck_avaliacao_fisica_peso'),
        db.CheckConstraint('altura_cm >= 120 AND altura_cm <= 230', name='ck_avaliacao_fisica_altura'),
    )

    def __repr__(self):
        return f'<AvaliacaoFisica usuario={self.usuario_id} {self.data}>'


class AlertaVistoProfessor(db.Model):
    """Alerta do painel do professor marcado como "Visto".

    Um registro por (professor, aluno, tipo). `chave` identifica a
    ocorrência do alerta (ex: a data do último treino para "sem treinar",
    a semana para "recorde"): o alerta some enquanto a chave atual for a
    mesma e volta sozinho quando a situação muda (ver
    DashboardService.separar_vistos)."""
    __tablename__ = 'alertas_vistos_professor'

    id = db.Column(db.Integer, primary_key=True)
    professor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    aluno_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    tipo = db.Column(db.String(20), nullable=False)
    chave = db.Column(db.String(40), nullable=False)
    visto_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        db.UniqueConstraint('professor_id', 'aluno_id', 'tipo', name='uq_alerta_visto_prof_aluno_tipo'),
        db.Index('idx_alerta_visto_professor', 'professor_id'),
    )


class FichaEnviada(db.Model):
    """Ficha que o professor mandou para um aluno e que ainda vai (ou não)
    virar a ficha ativa dele -- "Mesma ficha para vários alunos" (lote 4).

    modo:
      - 'vencer': entra sozinha quando a ficha atual (versao_alvo_id)
        vencer -- aplicada pelo cron diário (FichaLoteService.aplicar_agendadas)
      - 'sugestao': o aluno aceita ou recusa
    A troca imediata ("substituir agora") não passa por aqui.

    A origem é lida na hora de aplicar: versão (do professor ou de um
    aluno dele) em origem_versao_id, ou modelo pronto em origem_modelo.
    status: pendente -> aplicada | recusada | cancelada."""
    __tablename__ = 'fichas_enviadas'

    id = db.Column(db.Integer, primary_key=True)
    professor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    aluno_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    origem_versao_id = db.Column(db.Integer, db.ForeignKey('versoes_globais.id', ondelete='SET NULL'), nullable=True)
    origem_modelo = db.Column(db.String(60), nullable=True)
    descricao = db.Column(db.String(200), nullable=False)
    validade_meses = db.Column(db.Integer, nullable=True)
    modo = db.Column(db.String(12), nullable=False)
    status = db.Column(db.String(12), nullable=False, default='pendente')
    versao_alvo_id = db.Column(db.Integer, db.ForeignKey('versoes_globais.id', ondelete='SET NULL'), nullable=True)
    versao_criada_id = db.Column(db.Integer, db.ForeignKey('versoes_globais.id', ondelete='SET NULL'), nullable=True)
    motivo = db.Column(db.String(200), nullable=True)
    criada_em = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    respondida_em = db.Column(db.DateTime(timezone=True), nullable=True)

    aluno = db.relationship('User', foreign_keys=[aluno_id])
    professor = db.relationship('User', foreign_keys=[professor_id])
    versao_alvo = db.relationship('VersaoGlobal', foreign_keys=[versao_alvo_id])

    __table_args__ = (
        db.Index('idx_ficha_enviada_aluno_status', 'aluno_id', 'status'),
        db.Index('idx_ficha_enviada_professor_status', 'professor_id', 'status'),
    )


# =====================================================
# MODELOS BASE COMPARTILHADOS
# =====================================================

class Musculo(db.Model):
    __tablename__ = 'musculos'
    
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(50), unique=True, nullable=False)
    nome_exibicao = db.Column(db.String(50), nullable=False)
    descricao = db.Column(db.Text)


# NOTA: ExercicioBase (tabela exercicios_base) foi descontinuado — o catálogo
# global de exercícios agora vem de ExercicioSistema (tabela exercicios_sistema,
# importada de data/exercises.json). A tabela exercicios_base ainda existe no
# banco (não foi apagada), mas o app não lê/escreve mais nela.


class ExercicioUsuario(db.Model):
    """
    Exercicios de professores e alunos.
    """
    __tablename__ = 'exercicios_usuario'

    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    nome = db.Column(db.String(200), nullable=False)
    # 'carga' (carga × repetições, padrão) ou 'tempo' (cardio) -- services/cardio.py
    modo_registro = db.Column(db.String(10), nullable=False, default='carga', server_default='carga')
    descricao = db.Column(db.Text)
    musculo_id = db.Column(db.Integer, db.ForeignKey('musculos.id'))
    observacoes = db.Column(db.Text)
    copiado_de_professor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    # Aponta pro exercício ESPECÍFICO do professor que originou esta cópia
    # (auto-referência na mesma tabela). copiado_de_professor_id sozinho
    # só diz QUEM é o professor -- não dá pra saber DE QUAL exercício veio
    # a cópia depois que o professor renomeia o original (o nome não é
    # mais um jeito confiável de re-encontrar o vínculo). Esse campo
    # resolve isso: usado pra propagar edições do professor pras cópias
    # já existentes dos alunos (ver ExercicioService._propagar_edicao_para_alunos).
    # ondelete='SET NULL' -- se o exercício original do professor for
    # excluído, a cópia do aluno continua existindo (é independente),
    # só perde a referência de origem.
    copiado_de_exercicio_id = db.Column(db.Integer, db.ForeignKey('exercicios_usuario.id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    musculo_ref = db.relationship('Musculo', foreign_keys=[musculo_id], backref='exercicios_usuario')
    usuario = db.relationship('User', foreign_keys=[usuario_id], backref='exercicios')
    copiado_de = db.relationship('User', foreign_keys=[copiado_de_professor_id])
    copiado_de_exercicio = db.relationship('ExercicioUsuario', foreign_keys=[copiado_de_exercicio_id], remote_side=[id])

    __table_args__ = (
        db.Index('idx_exercicio_usuario_usuario', 'usuario_id'),
        db.Index('idx_exercicio_usuario_musculo', 'musculo_id'),
        db.Index('idx_exercicio_usuario_copiado_de_exercicio', 'copiado_de_exercicio_id'),
    )

# Alvo do catálogo (ExercicioSistema.alvo) -> nome na tabela `musculos`
# (a mesma lista que os exercícios personalizados usam). Alvos que já
# existem com o mesmo nome (Bíceps, Tríceps, Glúteos...) não precisam
# estar aqui. Ver ExercicioSistema.musculo_principal.
ALVO_PARA_MUSCULO = {
    'Peitorais': 'Peito',
    'Abdômen': 'Abdominais',
    'Deltoides': 'Ombros',
    'Dorsais': 'Grande dorsal',
    'Coluna': 'Lombar',
    'Sistema cardiovascular': 'Cardio',
    'Serrátil anterior': 'Peito',
    'Levantador da escápula': 'Trapézio',
}


def musculo_principal_de(alvo, grupo_muscular):
    """Ver ExercicioSistema.musculo_principal (versão para linhas de consulta)."""
    if alvo:
        return ALVO_PARA_MUSCULO.get(alvo, alvo)
    return grupo_muscular


class ExercicioSistema(db.Model):
    """
    Catálogo de exercícios importado de data/exercises.json.
    Fonte separada do catálogo administrado manualmente (ExercicioBase) —
    dataset externo (Gymvisual) usado como base ampliada de exercícios.
    """
    __tablename__ = 'exercicios_sistema'

    id = db.Column(db.Integer, primary_key=True)
    id_original = db.Column(db.String(50), unique=True, nullable=False)  # "id" do JSON, ex: "0001"
    nome = db.Column(db.String(200), nullable=False)
    # 'carga' (padrão) ou 'tempo' (cardio) -- services/cardio.py;
    # no JSON: "record_mode": "time".
    modo_registro = db.Column(db.String(10), nullable=False, default='carga', server_default='carga')
    categoria = db.Column(db.String(100))
    parte_corpo = db.Column(db.String(100))
    equipamento = db.Column(db.String(100))
    instrucao_pt = db.Column(db.Text)
    passos_pt = db.Column(db.JSON)               # lista de strings (instruction_steps.pt)
    grupo_muscular = db.Column(db.String(100))
    musculos_secundarios = db.Column(db.JSON)     # lista de strings
    nicknames = db.Column(db.JSON)                # lista de strings (nomes alternativos p/ busca)
    alvo = db.Column(db.String(100))
    imagem = db.Column(db.String(300))
    gif_url = db.Column(db.String(300))
    media_id = db.Column(db.String(50))
    data_criacao_original = db.Column(db.DateTime(timezone=True))  # "created_at" do JSON
    atribuicao = db.Column(db.String(300))
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        db.Index('idx_exercicios_sistema_categoria', 'categoria'),
        db.Index('idx_exercicios_sistema_grupo_muscular', 'grupo_muscular'),
    )

    # ============================================================
    # PROPERTIES DE COMPATIBILIDADE COM O ANTIGO ExercicioBase
    # ============================================================
    # exercicios_sistema não tem FK para musculos (grupo_muscular já vem
    # como texto pronto do dataset) nem os campos nivel/forca/mecanica.
    # Essas properties existem só pra reduzir a área de código/templates
    # que precisa mudar — NÃO são colunas reais nem aceitam joinedload().

    @property
    def musculo_principal(self):
        """Músculo principal do exercício, com o nome da tabela `musculos`.

        No dataset (data/exercises.json) o principal é `alvo` ("target");
        `grupo_muscular` ("muscle_group") é só o PRIMEIRO SECUNDÁRIO -- no
        supino reto é "Tríceps", com alvo "Peitorais". O alvo é traduzido
        para os nomes que o app já usa (ALVO_PARA_MUSCULO) para bater com
        os exercícios personalizados. Sem alvo, cai no grupo_muscular."""
        return musculo_principal_de(self.alvo, self.grupo_muscular)

    @staticmethod
    def filtro_musculo_principal(nome):
        """Condição SQL equivalente a `musculo_principal == nome`."""
        alvos = [a for a, m in ALVO_PARA_MUSCULO.items() if m == nome]
        if nome not in ALVO_PARA_MUSCULO:
            alvos.append(nome)
        sem_alvo = db.or_(ExercicioSistema.alvo.is_(None), ExercicioSistema.alvo == '')
        return db.or_(ExercicioSistema.alvo.in_(alvos),
                      db.and_(sem_alvo, ExercicioSistema.grupo_muscular == nome))

    @property
    def musculo_nome(self):
        """Compat: em ExercicioBase isso era coluna real; hoje é o músculo principal."""
        return self.musculo_principal

    @property
    def musculo_ref(self):
        """Compat: exercicios_sistema não tem FK para musculos — sempre None."""
        return None

    @property
    def instrucoes(self):
        """Compat: junta instrucao_pt (texto) e passos_pt (lista) em uma lista única."""
        passos = list(self.passos_pt) if self.passos_pt else []
        if self.instrucao_pt and self.instrucao_pt not in passos:
            return [self.instrucao_pt] + passos
        return passos

    @property
    def imagem_inicial(self):
        """Compat: exercicios_sistema guarda uma imagem só (imagem/gif_url)."""
        return self.imagem

    @property
    def imagem_execucao(self):
        """Compat: usa o gif (se houver) como imagem de execução, senão a mesma imagem. """
        return self.gif_url or self.imagem

    # nivel, forca e mecanica não existem no dataset de exercicios_sistema
    nivel = None
    forca = None
    mecanica = None

# Alias para compatibilidade com codigo existente
ExercicioCustomizado = ExercicioUsuario
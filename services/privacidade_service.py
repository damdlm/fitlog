"""Serviço de privacidade / LGPD.

Reúne:

  - registrar_consentimento(...)   -- grava uma manifestação de vontade
  - tem_consentimento_fitbot(user) -- consulta rápida usada no gate do chat
  - precisa_aceitar_algum(user_id) -- true se falta aceitar Termos e/ou
                                       Política na versão vigente
  - registrar_aceite_pendentes(...) -- grava o aceite dos documentos
                                       que ainda estavam pendentes
  - exportar_dados(user)           -- portabilidade (Art. 18, V da LGPD)
  - anonimizar_conta(user)         -- "exclusão"/esquecimento (Art. 18, VI)

Nenhuma dessas operações mexe no formulário de cadastro nem cria campo
obrigatório novo -- tudo é self-service, acessado de dentro do perfil já
existente, e o aceite de Termos/Política é um único checkbox no
cadastro (ver templates/auth/register.html), nunca um formulário
jurídico separado.
"""

import logging
import secrets
from datetime import datetime, timezone

from sqlalchemy.orm import joinedload, selectinload

from models import (
    db,
    ConsentimentoLGPD,
    PasswordResetToken,
    AlunoProfessor,
    SolicitacaoVinculo,
    VersaoGlobal,
    ExercicioUsuario,
    RegistroTreino,
    PagamentoRecebido,
    PesoCorporal,
    AvaliacaoFisica,
    AlertaVistoProfessor,
    CrashLog,
    FitBotChamada,
    FichaEnviada,
    Notificacao,
    TreinoVersao,
    User,
    VersaoExercicio,
)
from services.base_service import CacheService
from services.cardio import serie_para_dict

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# Consentimentos pontuais (exigem consentimento como base legal --
# Art. 7º, I). `versao` fica None nesses.
# ------------------------------------------------------------------
TIPO_FITBOT = 'fitbot_ia'
TIPO_AVALIACAO_FISICA = 'avaliacao_fisica'  # dado de saúde; revogar apaga as avaliações
TIPO_AVALIACAO_PROFESSOR = 'avaliacao_fisica_professor'  # o professor do aluno pode ver as avaliações
TIPO_COMPARTILHAMENTO_PROFESSOR = 'compartilhamento_professor'

# ------------------------------------------------------------------
# Documentos versionados -- aceite formal, não é "consentimento
# genérico" (ver docstring de ConsentimentoLGPD em models.py).
#
# Formato da versão: data de publicação (YYYY-MM-DD). Ao editar
# materialmente os Termos ou a Política, muda a constante aqui --
# isso, sozinho, já faz `precisa_aceitar_algum` voltar a apontar
# pendência pra base inteira de usuários existentes, sem precisar de
# migration nem de tocar em nenhum registro antigo.
# ------------------------------------------------------------------
TIPO_TERMOS_USO = 'terms_of_use'
TIPO_POLITICA_PRIVACIDADE = 'privacy_policy'

VERSAO_TERMOS_USO = '2026-12-31'
VERSAO_POLITICA_PRIVACIDADE = '2026-12-31'

DOCUMENTOS_VERSIONADOS = (
    (TIPO_TERMOS_USO, VERSAO_TERMOS_USO),
    (TIPO_POLITICA_PRIVACIDADE, VERSAO_POLITICA_PRIVACIDADE),
)


MARCADOR_REMOVIDO = 'usuario-removido-'


class PrivacidadeService:

    # ------------------------------------------------------------
    # Consentimento

    # ------------------------------------------------------------
    @staticmethod
    def registrar_consentimento(usuario_id, tipo, concedido=True, contexto=None, versao=None, commit=True):
        """Grava uma nova manifestação de vontade. Nunca sobrescreve a
        anterior -- cada chamada é uma linha nova, preservando o
        histórico completo para fins de auditoria.

        commit=False só adiciona o registro à sessão (sem confirmar
        nem tratar erro aqui) -- usado quando o aceite precisa fazer
        parte de uma transação maior controlada por quem chama (ver
        registrar_aceite_cadastro / routes/auth_routes.py:register).
        Nesse modo, uma falha propaga a exceção para o chamador, que é
        quem decide o rollback."""
        registro = ConsentimentoLGPD(
            usuario_id=usuario_id,
            tipo=tipo,
            versao=versao,
            concedido=bool(concedido),
            contexto=contexto,
            criado_em=datetime.now(timezone.utc),
        )
        db.session.add(registro)

        if not commit:
            return registro

        try:
            db.session.commit()
            return registro
        except Exception:
            db.session.rollback()
            logger.exception(
                "Erro ao registrar consentimento LGPD (usuario_id=%s, tipo=%s)",
                usuario_id, tipo,
            )
            return None

    @staticmethod
    def tem_consentimento_fitbot(usuario_id):
        return ConsentimentoLGPD.tem_consentimento_ativo(usuario_id, TIPO_FITBOT)

    # ------------------------------------------------------------
    # Aceite versionado de Termos de Uso / Política de Privacidade
    # ------------------------------------------------------------
    @staticmethod
    def documentos_pendentes(usuario_id):
        """Lista os `tipo` (dentre TIPO_TERMOS_USO/TIPO_POLITICA_PRIVACIDADE)
        cuja versão vigente o usuário ainda não aceitou. Lista vazia =
        nada pendente (cadastro novo já aceitou os dois de uma vez; ver
        routes/auth_routes.py:register)."""
        return [
            tipo for tipo, versao in DOCUMENTOS_VERSIONADOS
            if not ConsentimentoLGPD.tem_versao_aceita(usuario_id, tipo, versao)
        ]

    @staticmethod
    def precisa_aceitar_algum(usuario_id):
        return len(PrivacidadeService.documentos_pendentes(usuario_id)) > 0

    @staticmethod
    def chave_versoes_atuais():
        """String que muda sempre que VERSAO_TERMOS_USO/VERSAO_POLITICA_
        PRIVACIDADE mudar -- usada para cachear na sessão que o usuário
        já está em dia, sem bater no banco a cada request (ver
        app.py:_exigir_aceite_lgpd_atual)."""
        return f"{VERSAO_TERMOS_USO}|{VERSAO_POLITICA_PRIVACIDADE}"

    @staticmethod
    def registrar_aceite_cadastro(usuario_id, commit=True):
        """Chamado uma única vez, no exato momento em que a conta é
        criada (routes/auth_routes.py:register) -- o aceite do
        checkbox único vira DOIS registros (Termos + Política), cada um
        já na versão vigente no momento do cadastro.

        commit=False mantém os dois registros só na sessão, sem
        confirmar -- é o modo usado pelo cadastro, onde User +
        Assinatura + estes dois aceites precisam ser uma única
        transação (ver routes/auth_routes.py:register). Uma falha aqui
        propaga a exceção para o chamador fazer o rollback de tudo."""
        for tipo, versao in DOCUMENTOS_VERSIONADOS:
            PrivacidadeService.registrar_consentimento(
                usuario_id, tipo, concedido=True, versao=versao, contexto='cadastro',
                commit=commit,
            )

    @staticmethod
    def registrar_aceite_pendentes(usuario_id):
        """Chamado pela tela de reaceite (routes/privacidade_routes.py:
        aceite) -- só grava os documentos que ainda estavam pendentes
        pra esse usuário, nunca reescreve um aceite já existente."""
        pendentes = PrivacidadeService.documentos_pendentes(usuario_id)
        versoes_por_tipo = dict(DOCUMENTOS_VERSIONADOS)
        for tipo in pendentes:
            PrivacidadeService.registrar_consentimento(
                usuario_id, tipo, concedido=True,
                versao=versoes_por_tipo[tipo], contexto='reaceite',
            )
        return pendentes

    # ------------------------------------------------------------
    # Portabilidade (Art. 18, V)
    # ------------------------------------------------------------
    @staticmethod
    def exportar_dados(user):
        """Monta um dicionário com todos os dados pessoais do usuário
        para download (JSON) -- pensado pra ser completo o bastante
        pra portabilidade real, sem expor dado de outro usuário (ex:
        nome do professor aparece, mas não os dados de treino dele)."""
        professor = user.get_professor() if user.is_aluno() else None

        versoes = []
        if user.pode_gerenciar_treino_proprio():
            itens = selectinload(VersaoGlobal.treinos).selectinload(TreinoVersao.exercicios)
            for v in (VersaoGlobal.query.filter_by(user_id=user.id)
                      .options(itens.joinedload(VersaoExercicio.exercicio_usuario),
                               itens.joinedload(VersaoExercicio.exercicio_base)).all()):
                treinos = []
                for tv in v.treinos:
                    treinos.append({
                        'nome': tv.nome_treino,
                        'descricao': tv.descricao_treino,
                        'exercicios': [
                            {'nome': ve.exercicio.nome if ve.exercicio else None,
                             'meta': ve.meta_texto or None,
                             'observacao': ve.observacao}
                            for ve in sorted(tv.exercicios, key=lambda x: x.ordem or 0)
                        ],
                    })
                versoes.append({
                    'numero_versao': v.numero_versao,
                    'descricao': v.descricao,
                    'divisao': v.divisao,
                    'data_inicio': v.data_inicio.isoformat() if v.data_inicio else None,
                    'data_fim': v.data_fim.isoformat() if v.data_fim else None,
                    'treinos': treinos,
                })

        registros = []
        # Séries e nome do exercício carregados juntos: uma consulta por
        # registro passava de 3 mil num aluno com 3 anos de treino.
        consulta = RegistroTreino.query.filter_by(user_id=user.id).options(
            selectinload(RegistroTreino.series), joinedload(RegistroTreino.exercicio),
            joinedload(RegistroTreino.exercicio_base)).order_by(RegistroTreino.data_registro, RegistroTreino.id)
        for r in consulta.all():
            series = [serie_para_dict(s) for s in r.series]
            exercicio = r.exercicio or r.exercicio_base
            registros.append({
                'exercicio': exercicio.nome if exercicio else None,
                'periodo': r.periodo,
                'semana': r.semana,
                'data_registro': r.data_registro.isoformat() if r.data_registro else None,
                'series': series,
            })

        exercicios_criados = [
            {'nome': e.nome, 'descricao': e.descricao, 'observacoes': e.observacoes}
            for e in ExercicioUsuario.query.filter_by(usuario_id=user.id).all()
        ]

        consentimentos = [
            {
                'tipo': c.tipo,
                'versao': c.versao,
                'concedido': c.concedido,
                'contexto': c.contexto,
                'data': c.criado_em.isoformat() if c.criado_em else None,
            }
            for c in ConsentimentoLGPD.query.filter_by(usuario_id=user.id)
                .order_by(ConsentimentoLGPD.criado_em).all()
        ]

        # Assinatura -- não inclui gateway_customer_id/gateway_subscription_id
        # (identificadores internos do Asaas, não dado que o usuário
        # precise de volta na portabilidade, mesma lógica de excluir
        # senha/tokens).
        assinatura = user.assinatura
        dados_assinatura = None
        if assinatura is not None:
            dados_assinatura = {
                'status': assinatura.status,
                'plano': assinatura.plano.nome if assinatura.plano else None,
                'forma_pagamento': assinatura.forma_pagamento,
                'trial_termina_em': assinatura.trial_termina_em.isoformat() if assinatura.trial_termina_em else None,
                'periodo_atual_fim': assinatura.periodo_atual_fim.isoformat() if assinatura.periodo_atual_fim else None,
                'cancelado_em': assinatura.cancelado_em.isoformat() if assinatura.cancelado_em else None,
                'cortesia_desde': assinatura.cortesia_desde.isoformat() if assinatura.cortesia_desde else None,
                'cortesia_ate': assinatura.cortesia_ate.isoformat() if assinatura.cortesia_ate else None,
                'cortesia_motivo': assinatura.cortesia_motivo,
            }

        pagamentos = [
            {
                'plano': p.plano_codigo,
                'forma_pagamento': p.forma_pagamento,
                'valor_pago_reais': round(p.valor_bruto_centavos / 100, 2),
                'confirmado_em': p.confirmado_em.isoformat() if p.confirmado_em else None,
            }
            for p in PagamentoRecebido.query.filter_by(usuario_id=user.id)
                .order_by(PagamentoRecebido.confirmado_em).all()
        ]

        pesagens = [
            {
                'data': p.data.isoformat(),
                'peso_kg': float(p.peso_kg),
                'origem': p.origem,
            }
            for p in PesoCorporal.query.filter_by(usuario_id=user.id)
                .order_by(PesoCorporal.data).all()
        ]

        from services.avaliacao_fisica_service import COLUNAS
        avaliacoes_fisicas = [
            {'data': a.data.isoformat(),
             **{coluna: float(getattr(a, coluna)) for coluna in COLUNAS.values()
                if getattr(a, coluna) is not None}}
            for a in AvaliacaoFisica.query.filter_by(usuario_id=user.id)
                .order_by(AvaliacaoFisica.data).all()
        ]

        return {
            'dados_pessoais': {
                'username': user.username,
                'nome_completo': user.nome_completo,
                'email': user.email,
                'telefone': user.telefone,
                'data_nascimento': user.data_nascimento.isoformat() if user.data_nascimento else None,
                'genero': user.genero,
                'avatar_aparencia': user.avatar_aparencia,
                'peso_kg': float(user.peso_kg) if user.peso_kg is not None else None,
                'tipo_usuario': user.tipo_usuario,
                'criado_em': user.created_at.isoformat() if user.created_at else None,
                'ultimo_login': user.last_login.isoformat() if user.last_login else None,
            },
            'dados_endereco': {
                'cep': user.endereco_cep,
                'numero': user.endereco_numero,
            },
            'dados_fiscais': {
                'cpf_cnpj': user.cpf_cnpj,
            },
            'vinculo_professor': (
                {'nome': professor.nome_completo or professor.username}
                if professor else None
            ),
            'pagina_do_professor': PrivacidadeService._pagina_do_professor(user),
            'dados_assinatura': dados_assinatura,
            'dados_pagamentos': pagamentos,
            'versoes_de_treino': versoes,
            'registros_de_treino': registros,
            'exercicios_criados': exercicios_criados,
            'pesagens': pesagens,
            'avaliacoes_fisicas': avaliacoes_fisicas,
            'consentimentos_lgpd': consentimentos,
            'gerado_em': datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _pagina_do_professor(user):
        if not user.is_professor():
            return None
        return {
            'endereco': user.professor_slug,
            'frase': user.professor_tagline,
            'sobre_mim': user.professor_bio,
            'cref': user.professor_cref,
            'instagram': user.professor_instagram,
            'especialidades': user.professor_especialidades,
            'foto': user.professor_foto_chave,
            'cidade': user.professor_cidade,
            'uf': user.professor_uf,
            'latitude': user.professor_latitude,
            'longitude': user.professor_longitude,
            'aparece_no_mapa': user.professor_visivel_no_mapa,
        }

    # ------------------------------------------------------------
    # Exclusão / esquecimento (Art. 18, VI)
    # ------------------------------------------------------------
    @staticmethod
    def _apagar_rastros(user):
        """Página pública do professor e registros que ainda citam a pessoa.
        A foto fica marcada até o bucket confirmar que apagou (_apagar_foto).
        Não dá commit. Devolve quantos campos/linhas mudaram."""
        mudou = 0
        for campo in ('slug', 'tagline', 'bio', 'cref', 'instagram', 'especialidades', 'latitude',
                      'longitude', 'geo_atualizado_em', 'cidade', 'uf'):
            if getattr(user, f'professor_{campo}') is not None:
                setattr(user, f'professor_{campo}', None)
                mudou += 1
        user.professor_visivel_no_mapa = False
        user.aparecer_no_ranking = False

        def apagar(consulta):
            return consulta.delete(synchronize_session=False)

        # O texto das notificações traz o nome ("Fulano finalizou o treino").
        mudou += apagar(Notificacao.query.filter(db.or_(
            Notificacao.destinatario_id == user.id, Notificacao.remetente_id == user.id)))
        mudou += apagar(FichaEnviada.query.filter(db.or_(
            FichaEnviada.aluno_id == user.id, FichaEnviada.professor_id == user.id)))
        mudou += apagar(AlertaVistoProfessor.query.filter(db.or_(
            AlertaVistoProfessor.aluno_id == user.id, AlertaVistoProfessor.professor_id == user.id)))
        mudou += CrashLog.query.filter_by(usuario_id=user.id).update(
            {'usuario_id': None}, synchronize_session=False)
        mudou += FitBotChamada.query.filter_by(user_id=user.id).update(
            {'user_id': None}, synchronize_session=False)
        return mudou

    @staticmethod
    def _apagar_foto(user):
        """Apaga a foto do professor no bucket. Se falhar, a chave continua
        na conta e a limpeza semanal tenta de novo."""
        if not user.professor_foto_chave:
            return False
        from services.storage_service import StorageService
        if not StorageService.delete_object(user.professor_foto_chave):
            logger.error('Foto da conta excluída %s não foi apagada; a limpeza semanal tenta de novo', user.id)
            return False
        user.professor_foto_chave = None
        db.session.commit()
        return True

    @staticmethod
    def limpar_restos_de_contas_excluidas():
        """Contas excluídas antes de 12/2026 ficaram com os dados da página
        do professor, e uma foto pode não ter sido apagada na hora. Roda junto
        do cron semanal (notificacoes-limpar). Devolve quantas contas mudaram."""
        contas = 0
        for user in User.query.filter(User.username.startswith(MARCADOR_REMOVIDO, autoescape=True),
                                      User.email.endswith('@removido.fitlog'),
                                      User.ativo.is_(False)).all():
            try:
                mudou = PrivacidadeService._apagar_rastros(user)
                db.session.commit()
                if PrivacidadeService._apagar_foto(user) or mudou:
                    contas += 1
            except Exception:
                db.session.rollback()
                logger.exception('Falha ao limpar restos de uma conta excluída')
        return contas

    @staticmethod
    def anonimizar_conta(user):
        """Remove os dados de identificação do usuário, desativa a
        conta e APAGA o histórico de treino individual (versões,
        treinos, registros, séries e exercícios próprios) -- decisão
        de produto (Alternativa A): depois da exclusão, nem o professor
        vinculado nem mais ninguém deve continuar enxergando o
        histórico de treino do titular através do FitLog.

        Antes, esse histórico era mantido "intacto" (só a identidade do
        usuário era trocada) sob a justificativa de não quebrar o que
        um professor já tinha consultado -- mas isso não é anonimização
        de verdade: os registros continuavam 100% ligados ao mesmo
        user_id, então bastava reabrir o vínculo (ou ter acesso direto
        ao banco) para reidentificar tudo. Ou seja, na melhor das
        hipóteses era pseudonimização, nunca anonimização, e por isso
        não podia ficar acessível a ninguém além do titular. Como não
        há nenhuma finalidade legítima documentada para reter esse
        detalhe granular depois que a conta é excluída (estatísticas
        agregadas como o ranking já filtram por User.ativo e não
        dependem dele), a categoria correta é A. EXCLUIR, não B.
        ANONIMIZAR/DESVINCULAR -- daí o DELETE físico abaixo, em vez de
        só apagar o vínculo com a conta.

        O que É mantido, e por quê:
          - ConsentimentoLGPD (incl. o registro desta própria exclusão):
            continua ligado a usuario_id -- é retenção com finalidade
            legítima documentada (categoria C: prova de que o titular
            de fato consentiu/pediu a exclusão, exigida pela própria
            LGPD para fins de comprovação), não uma sobra esquecida.
            Sozinho, sem os dados pessoais do User (já removidos), não
            permite reconstruir a identidade do titular.
          - A linha do User em si (não é DELETE): evita reabrir o
            username/e-mail para reuso imediato e preserva o próprio
            registro de que a exclusão aconteceu -- pior para auditoria
            apagar a linha do que anonimizar mantendo o vínculo.

        Auditoria de identificação indireta (além dos campos óbvios
        nome/e-mail/telefone) que este método também cobre:
          - username: pode ter sido escolhido pelo próprio usuário com
            seu nome real -- é trocado por um marcador, igual ao e-mail.
            (A tela "Melhores Alunos" e a listagem de alunos do
            professor já filtram por User.ativo/AlunoProfessor.ativo,
            então um usuário anonimizado nem chega a aparecer lá --
            mas o username em si também precisa parar de ser o nome
            real, caso apareça em algum lugar administrativo.)
          - vínculo aluno-professor: desativado nos dois sentidos (como
            aluno OU como professor), senão o outro lado continua
            enxergando os dados de treino de quem pediu exclusão.
          - login: hash de senha substituído por um hash de verdade
            (não um texto fixo -- um texto fixo passado pra
            check_password_hash quebra com ValueError em vez de
            simplesmente recusar o login) gerado a partir de uma senha
            aleatória que ninguém conhece.
          - sessões ativas: invalidadas via bump de session_version
            (mesmo mecanismo usado após troca de senha, ver
            User.set_password / app.py:load_user).
          - tokens de reset de senha ainda válidos: marcados como
            usados -- sem isso, um link de "esqueci minha senha"
            emitido pouco antes da exclusão continuaria funcionando e
            reabriria a conta anonimizada.
          - histórico de treino (versões, treinos, séries, exercícios
            próprios): apagado -- ver explicação da Alternativa A no
            topo deste docstring.
          - página pública do professor (bio, CREF, Instagram, foto, cidade
            e coordenadas), notificações, fichas enviadas e o usuário nos
            registros de erro: ver _apagar_rastros e _apagar_foto.
          - cache do FitBot para este usuário: invalidado logo após o
            commit, para não esperar o TTL (ver services/
            fitbot_context_service.py).
          - cobrança: a assinatura de cartão é apagada no Asaas ANTES de
            tudo (senão o cartão de uma conta que não existe mais
            continuaria sendo cobrado todo mês, sem ninguém para cancelar)
            e a assinatura local fica 'canceled'. Se o Asaas não responder,
            a exclusão não acontece (nada é apagado) e a pessoa tenta de
            novo. O cliente no Asaas fica: o histórico de cobranças e notas
            fiscais tem guarda obrigatória (obrigação legal/fiscal).
        """
        try:
            assinatura = user.assinatura
            if assinatura is not None and assinatura.gateway_subscription_id:
                from services.billing_service import BillingService
                if not BillingService._cancelar_subscription_asaas(
                        assinatura.gateway_subscription_id, assinatura.id, motivo='exclusão da conta'):
                    logger.error('Exclusão da conta %s adiada: não deu para cancelar a assinatura %s no Asaas',
                                 user.id, assinatura.gateway_subscription_id)
                    return False
            if assinatura is not None:
                assinatura.status = 'canceled'
                assinatura.cancelado_em = datetime.now(timezone.utc)
                assinatura.gateway_subscription_id = None
                assinatura.carencia_termina_em = None
                assinatura.vencido_em = None
                # Cortesia acaba com a conta; o motivo é texto livre do admin.
                assinatura.cortesia_desde = None
                assinatura.cortesia_ate = None
                assinatura.cortesia_motivo = None
                assinatura.cortesia_concedida_por_id = None
                assinatura.cortesia_aviso_fim_em = None

            marcador = f"{MARCADOR_REMOVIDO}{user.id}"

            user.username = marcador
            user.nome_completo = "Usuário removido"
            user.email = f"{marcador}@removido.fitlog"
            user.telefone = None
            user.data_nascimento = None
            user.cpf_cnpj = None
            user.endereco_cep = None
            user.endereco_numero = None
            # Peso e gênero também são dados pessoais (antes ficavam).
            user.peso_kg = None
            user.genero = None
            user.avatar_aparencia = None
            user.ativo = False
            # Senha aleatória e descartada na hora -- ninguém a conhece,
            # e vira um hash de verdade (não uma string fixa) via
            # set_password, que também já cuida de invalidar sessões
            # antigas (bump de session_version).
            user.set_password(secrets.token_urlsafe(32))

            # Encerra qualquer vínculo ativo (como aluno ou como professor)
            # -- ninguém deve continuar tendo acesso aos dados de uma conta
            # que pediu para ser esquecida.
            from services.base_service import BaseService
            for vinculo in AlunoProfessor.query.filter(
                db.or_(
                    AlunoProfessor.aluno_id == user.id,
                    AlunoProfessor.professor_id == user.id,
                ),
                AlunoProfessor.ativo == True,
            ).all():
                BaseService.encerrar_vinculo(vinculo)

            SolicitacaoVinculo.query.filter(
                db.or_(
                    SolicitacaoVinculo.aluno_id == user.id,
                    SolicitacaoVinculo.professor_id == user.id,
                ),
                SolicitacaoVinculo.status == 'pendente',
            ).update({'status': 'cancelado'}, synchronize_session=False)

            # Invalida qualquer token de reset de senha ainda não usado
            # (o link de e-mail continuaria funcionando até expirar,
            # senão -- ver reset_password_request, que só bloqueia a
            # EMISSÃO de token novo para conta inativa, não os já emitidos).
            PasswordResetToken.query.filter(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
            ).update({'used_at': datetime.now(timezone.utc)}, synchronize_session=False)

            # Apaga o histórico de treino individual -- Alternativa A
            # (ver docstring do método). Query.delete() é um DELETE em
            # massa que não passa pelos eventos do ORM (o cascade
            # Python 'all, delete-orphan' de VersaoGlobal.treinos/
            # registros não é acionado aqui) -- mas TODAS as FKs no
            # caminho (TreinoVersao.versao_id, VersaoExercicio.
            # treino_versao_id, RegistroTreino.treino_versao_id,
            # HistoricoTreino.registro_id) já são ondelete='CASCADE' no
            # nível do banco (ver models.py), então apagar as versões
            # é suficiente para o próprio Postgres/SQLite levar tudo
            # junto. ExercicioUsuario (exercícios próprios) é apagado
            # à parte pelo mesmo motivo (ondelete='CASCADE' a partir de
            # users.id, mas aqui filtrando direto por usuario_id).
            # Registros ANTES das versões: registros_treino.versao_id não
            # tem ON DELETE CASCADE, e no Postgres apagar a versão com
            # registros apontando para ela dava ForeignKeyViolation -- a
            # transação inteira era desfeita e a conta de quem tinha
            # treinos nunca era excluída ("Não foi possível excluir sua
            # conta agora"). As séries (historico_treino) vão junto com os
            # registros (registro_id é ON DELETE CASCADE).
            RegistroTreino.query.filter_by(user_id=user.id).delete(synchronize_session=False)
            VersaoGlobal.query.filter_by(user_id=user.id).delete(synchronize_session=False)
            ExercicioUsuario.query.filter_by(usuario_id=user.id).delete(synchronize_session=False)
            PesoCorporal.query.filter_by(usuario_id=user.id).delete(synchronize_session=False)
            AvaliacaoFisica.query.filter_by(usuario_id=user.id).delete(synchronize_session=False)
            PrivacidadeService._apagar_rastros(user)

            # CORREÇÃO (Parte 3 do prompt de hardening/LGPD): antes daqui
            # havia um db.session.commit() seguido de uma chamada a
            # registrar_consentimento() com commit=True (padrão), ou
            # seja, DOIS commits separados. Isso permitia uma janela real
            # de inconsistência -- se o processo caísse (ou o commit do
            # registro de exclusão falhasse) exatamente entre os dois,
            # a conta ficava anonimizada/com o histórico apagado SEM
            # nenhum registro de que a exclusão aconteceu, quebrando a
            # obrigação de comprovação exigida pela própria LGPD.
            # Agora os dois fazem parte da mesma transação: só existe UM
            # commit, no fim; qualquer exceção antes dele (inclusive uma
            # falha ao registrar o consentimento) cai no except abaixo e
            # reverte TUDO -- dados preservados e nenhum registro de
            # exclusão criado, nunca um estado parcial.
            PrivacidadeService.registrar_consentimento(
                user.id, 'exclusao_conta', concedido=True,
                contexto="conta anonimizada a pedido do titular",
                commit=False,
            )

            db.session.commit()

            # Não espera o TTL do cache de contexto do FitBot -- ver
            # services/fitbot_context_service.py (chave
            # fitbot_context:{user_id}:...).
            CacheService.invalidate_pattern(f"fitbot_context:{user.id}:")

            # Depois do commit: a conta já foi excluída, e uma falha do
            # bucket não pode desfazer isso (a limpeza semanal repete).
            try:
                PrivacidadeService._apagar_foto(user)
            except Exception:
                db.session.rollback()
                logger.exception('Erro ao apagar a foto da conta excluída %s', user.id)

            logger.info("Conta anonimizada a pedido do titular -- usuario ID %s", user.id)
            return True
        except Exception:
            db.session.rollback()
            logger.exception("Erro ao anonimizar conta (usuario_id=%s)", user.id)
            return False
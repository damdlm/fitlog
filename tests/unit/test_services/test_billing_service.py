"""Testes para BillingService -- regras de cobrança/assinatura.

Cobrem: trial de 30 dias (aluno e professor), gating de acesso premium
(trial ativo/expirado, assinatura ativa, carência de pagamento
atrasado, cancelada), plano de gestão do professor pela contagem de
alunos (3-9 = Pró, 10+ = Premium), bloqueio de cadastro de novo aluno
sem upgrade, carência diferenciada (3 dias padrão / 15 dias pro
Pró-Premium) e bloqueio de acesso aos alunos após a carência, e
processamento idempotente de webhook do Asaas.
"""
from datetime import datetime, timedelta, timezone

import pytest

from models import db, User, AlunoProfessor, Assinatura, EventoWebhookAsaas, Plano, Notificacao
from services.billing_service import (

    AssinaturaAtualizadaError, AssinaturaGatewaySumiuError, AssinaturaJaAtivaError,
    BillingService, DadosCobrancaIncompletosError, NadaParaCancelarError, TRIAL_DIAS,
)


@pytest.fixture(autouse=True)
def _sem_reconsulta_asaas_no_webhook(app):
    """Estes testes cobrem a lógica de assinatura/cancelamento, não a
    reconsulta do pagamento na API do Asaas (testada em
    tests/security/test_prelancamento.py) -- sem isso, ela tentaria sair
    para a rede de verdade em tudo que passa por processar_webhook."""
    app.config['ASAAS_WEBHOOK_VERIFICAR_API'] = False


def _criar_usuario(username, tipo_usuario='aluno'):
    user = User(username=username, email=f'{username}@teste.com', tipo_usuario=tipo_usuario)
    user.set_password('SenhaForte123!')
    db.session.add(user)
    db.session.flush()
    return user


def _preencher_dados_cobranca(usuario, cpf_cnpj='12345678909'):
    """Preenche os 4 campos que o Asaas exige pra checkout de cartão
    recorrente (cpf_cnpj, telefone, endereco_cep, endereco_numero) --
    usado nos testes que precisam passar de campos_cobranca_faltando()
    e chegar de fato na chamada HTTP."""
    usuario.cpf_cnpj = cpf_cnpj
    usuario.telefone = '11987654321'
    usuario.endereco_cep = '01310100'
    usuario.endereco_numero = '100'
    return usuario


def _criar_planos_professor():
    pro = Plano(codigo='professor_pro', nome='Plano Pró', tipo_usuario='professor',
                 preco_centavos=2990, min_alunos=3, max_alunos=9, ativo=True)
    premium = Plano(codigo='professor_premium', nome='Plano Premium', tipo_usuario='professor',
                     preco_centavos=9990, min_alunos=10, max_alunos=None, ativo=True)
    fit = Plano(codigo='aluno_fit', nome='Plano Fit', tipo_usuario='aluno',
                preco_centavos=599, ativo=True)
    db.session.add_all([pro, premium, fit])
    db.session.flush()
    return pro, premium, fit


def _vincular_alunos(professor, quantidade):
    for i in range(quantidade):
        aluno = _criar_usuario(f'{professor.username}_aluno_{i}')
        db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=professor.id, ativo=True))
    db.session.flush()


# ---------------------------------------------------------------------
# Trial (aluno e professor)
# ---------------------------------------------------------------------

class TestIniciarTrial:
    def test_cria_assinatura_em_trialing(self, app):
        with app.app_context():
            aluno = _criar_usuario('aluno1')
            assinatura = BillingService.iniciar_trial(aluno)

            assert assinatura.status == 'trialing'
            assert assinatura.usuario_id == aluno.id
            assert assinatura.trial_termina_em is not None

    def test_trial_termina_em_30_dias(self, app):
        with app.app_context():
            aluno = _criar_usuario('aluno2')
            antes = datetime.now(timezone.utc)
            assinatura = BillingService.iniciar_trial(aluno)
            depois = datetime.now(timezone.utc)

            esperado_min = antes + timedelta(days=TRIAL_DIAS)
            esperado_max = depois + timedelta(days=TRIAL_DIAS)
            trial_termina_em = assinatura.trial_termina_em.replace(tzinfo=timezone.utc) \
                if assinatura.trial_termina_em.tzinfo is None else assinatura.trial_termina_em
            assert esperado_min <= trial_termina_em <= esperado_max

    def test_e_idempotente_nao_duplica(self, app):
        with app.app_context():
            aluno = _criar_usuario('aluno3')
            primeira = BillingService.iniciar_trial(aluno)
            segunda = BillingService.iniciar_trial(aluno)

            assert primeira.id == segunda.id
            assert Assinatura.query.filter_by(usuario_id=aluno.id).count() == 1

    def test_professor_tambem_ganha_trial(self, app):
        """Regra nova: professor também precisa do Plano Fit (ou
        trial) pra acessar Estatísticas/FitBot -- antes ele era isento."""
        with app.app_context():
            professor = _criar_usuario('prof_trial', tipo_usuario='professor')
            assinatura = BillingService.iniciar_trial(professor)

            assert assinatura.status == 'trialing'
            assert BillingService.usuario_tem_acesso_premium(professor) is True

    def test_usuario_so_pode_ter_uma_assinatura(self, app):
        """Um professor nunca tem duas cobranças -- é sempre a MESMA
        linha, mesmo depois de precisar upgrade pra Pró/Premium."""
        with app.app_context():
            professor = _criar_usuario('prof_uma_so', tipo_usuario='professor')
            BillingService.iniciar_trial(professor)
            BillingService.garantir_registro_assinatura(professor)

            assert Assinatura.query.filter_by(usuario_id=professor.id).count() == 1


# ---------------------------------------------------------------------
# Gating de acesso premium (Estatísticas/FitBot) -- aluno e professor
# ---------------------------------------------------------------------

class TestUsuarioTemAcessoPremium:
    def test_sem_assinatura_nao_tem_acesso(self, app):
        with app.app_context():
            aluno = _criar_usuario('sem_assinatura')
            assert BillingService.usuario_tem_acesso_premium(aluno) is False

    def test_trial_valido_tem_acesso(self, app):
        with app.app_context():
            aluno = _criar_usuario('trial_valido')
            BillingService.iniciar_trial(aluno)
            assert BillingService.usuario_tem_acesso_premium(aluno) is True

    def test_trial_expirado_bloqueia(self, app):
        with app.app_context():
            aluno = _criar_usuario('trial_expirado')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.trial_termina_em = datetime.now(timezone.utc) - timedelta(days=1)
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(aluno) is False

    def test_assinatura_ativa_tem_acesso_mesmo_apos_trial(self, app):
        with app.app_context():
            aluno = _criar_usuario('assinante_ativo')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.trial_termina_em = datetime.now(timezone.utc) - timedelta(days=1)
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(aluno) is True

    def test_professor_com_pro_ativo_tambem_tem_acesso(self, app):
        """'os planos pró e premium já liberam essas telas também' --
        não precisa de nenhum plano separado."""
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_pro_stats', tipo_usuario='professor')
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = pro.id
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(professor) is True

    def test_past_due_dentro_da_carencia_mantem_acesso(self, app):
        with app.app_context():
            aluno = _criar_usuario('atrasado_carencia')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'past_due'
            assinatura.carencia_termina_em = datetime.now(timezone.utc) + timedelta(days=1)
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(aluno) is True

    def test_past_due_apos_carencia_bloqueia(self, app):
        with app.app_context():
            aluno = _criar_usuario('atrasado_sem_carencia')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'past_due'
            assinatura.carencia_termina_em = datetime.now(timezone.utc) - timedelta(hours=1)
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(aluno) is False

    def test_cancelada_bloqueia(self, app):
        with app.app_context():
            aluno = _criar_usuario('cancelado')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'canceled'
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(aluno) is False

    def test_blocked_bloqueia(self, app):
        with app.app_context():
            aluno = _criar_usuario('bloqueado')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'blocked'
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(aluno) is False


# ---------------------------------------------------------------------
# Plano de gestão do professor pela contagem de alunos
# ---------------------------------------------------------------------

class TestPlanoGestaoNecessario:
    def test_ate_2_alunos_fica_na_faixa_gratuita(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_gratis', tipo_usuario='professor')
            _vincular_alunos(professor, 2)

            assert BillingService.plano_gestao_necessario(professor) is None

    def test_3_alunos_entra_no_pro(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_pro_min', tipo_usuario='professor')
            _vincular_alunos(professor, 3)

            plano = BillingService.plano_gestao_necessario(professor)
            assert plano is not None
            assert plano.codigo == 'professor_pro'

    def test_9_alunos_ainda_no_pro(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_pro_max', tipo_usuario='professor')
            _vincular_alunos(professor, 9)

            plano = BillingService.plano_gestao_necessario(professor)
            assert plano.codigo == 'professor_pro'

    def test_10_alunos_vira_premium(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_premium_min', tipo_usuario='professor')
            _vincular_alunos(professor, 10)

            plano = BillingService.plano_gestao_necessario(professor)
            assert plano.codigo == 'professor_premium'

    def test_alunos_inativos_nao_contam(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_inativos', tipo_usuario='professor')
            _vincular_alunos(professor, 2)
            aluno_extra = _criar_usuario('prof_inativos_aluno_extra')
            db.session.add(AlunoProfessor(aluno_id=aluno_extra.id, professor_id=professor.id, ativo=False))
            db.session.commit()

            assert BillingService.plano_gestao_necessario(professor) is None


class TestPlanoRecomendadoProfessor:
    def test_ate_2_alunos_oferece_plano_fit(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_recomenda_fit', tipo_usuario='professor')
            _vincular_alunos(professor, 1)

            plano = BillingService.plano_recomendado_professor(professor)
            assert plano.codigo == 'aluno_fit'

    def test_5_alunos_oferece_pro(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_recomenda_pro', tipo_usuario='professor')
            _vincular_alunos(professor, 5)

            plano = BillingService.plano_recomendado_professor(professor)
            assert plano.codigo == 'professor_pro'


class TestPlanosDisponiveisProfessor:
    """planos_disponiveis_professor -- opções que o professor pode
    ESCOLHER (upgrade voluntário incluído), nunca abaixo do piso
    exigido pela quantidade atual de alunos."""

    def test_ate_2_alunos_oferece_as_3_faixas(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_disp_fit', tipo_usuario='professor')
            _vincular_alunos(professor, 1)

            codigos = [p.codigo for p in BillingService.planos_disponiveis_professor(professor)]
            assert codigos == ['aluno_fit', 'professor_pro', 'professor_premium']

    def test_3_a_9_alunos_nao_oferece_fit(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_disp_pro', tipo_usuario='professor')
            _vincular_alunos(professor, 5)

            codigos = [p.codigo for p in BillingService.planos_disponiveis_professor(professor)]
            assert codigos == ['professor_pro', 'professor_premium']

    def test_10_ou_mais_alunos_so_oferece_premium(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_disp_premium', tipo_usuario='professor')
            _vincular_alunos(professor, 12)

            codigos = [p.codigo for p in BillingService.planos_disponiveis_professor(professor)]
            assert codigos == ['professor_premium']


# ---------------------------------------------------------------------
# Bloqueio de cadastro de novo aluno sem upgrade
# ---------------------------------------------------------------------

class TestPodeCadastrarAluno:
    def test_ate_2_alunos_sempre_pode(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_pode_ate2', tipo_usuario='professor')
            _vincular_alunos(professor, 1)

            pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
            assert pode is True
            assert mensagem is None

    def test_terceiro_aluno_sem_assinatura_e_bloqueado(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_bloqueia_3', tipo_usuario='professor')
            _vincular_alunos(professor, 2)

            pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
            assert pode is False
            assert 'Pró' in mensagem

    def test_sem_plano_ativo_que_cubra_o_total_bloqueia_sem_erro(self, app):
        """Nenhum plano de gestão ativo (ex.: desativado no admin):
        antes estourava AttributeError ao montar a mensagem."""
        with app.app_context():
            professor = _criar_usuario('prof_sem_planos', tipo_usuario='professor')
            _vincular_alunos(professor, 2)

            pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
            assert pode is False
            assert 'suporte' in mensagem

    def test_trial_nao_libera_cadastro_alem_de_2(self, app):
        """Trial só dá acesso a Estatísticas/FitBot -- não libera
        gerenciar mais de 2 alunos."""
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_trial_nao_libera', tipo_usuario='professor')
            BillingService.iniciar_trial(professor)
            _vincular_alunos(professor, 2)

            pode, _ = BillingService.pode_cadastrar_aluno(professor)
            assert pode is False

    def test_terceiro_aluno_com_pro_ativo_e_permitido(self, app):
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_com_pro', tipo_usuario='professor')
            _vincular_alunos(professor, 2)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = pro.id
            db.session.commit()

            pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
            assert pode is True
            assert mensagem is None

    def test_decimo_aluno_com_pro_ativo_e_bloqueado_pede_premium(self, app):
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_pro_no_limite', tipo_usuario='professor')
            _vincular_alunos(professor, 9)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = pro.id
            db.session.commit()

            pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
            assert pode is False
            assert 'Premium' in mensagem

    def test_decimo_aluno_com_premium_ativo_e_permitido(self, app):
        with app.app_context():
            _, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_com_premium', tipo_usuario='professor')
            _vincular_alunos(professor, 9)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = premium.id
            db.session.commit()

            pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
            assert pode is True
            assert mensagem is None

    def test_pro_com_pagamento_atrasado_nao_permite_novo_aluno(self, app):
        """Só assinatura com status 'active' conta -- past_due (mesmo
        dentro da carência de acesso) não libera cadastrar mais gente."""
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_pro_atrasado', tipo_usuario='professor')
            _vincular_alunos(professor, 2)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'past_due'
            assinatura.plano_id = pro.id
            assinatura.carencia_termina_em = datetime.now(timezone.utc) + timedelta(days=10)
            db.session.commit()

            pode, mensagem = BillingService.pode_cadastrar_aluno(professor)
            assert pode is False


# ---------------------------------------------------------------------
# Bloqueio de acesso aos alunos após 15 dias de inadimplência
# ---------------------------------------------------------------------

class TestProfessorAcessoAlunosLiberado:
    def test_ate_2_alunos_nunca_bloqueia(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_acesso_ate2', tipo_usuario='professor')
            _vincular_alunos(professor, 2)
            # nem precisa de assinatura pra continuar liberado

            assert BillingService.professor_acesso_alunos_liberado(professor) is True

    def test_pro_ativo_libera_acesso(self, app):
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_acesso_pro_ativo', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = pro.id
            db.session.commit()

            assert BillingService.professor_acesso_alunos_liberado(professor) is True

    def test_pro_blocked_bloqueia_acesso_aos_alunos(self, app):
        """Regra pedida: 15 dias de inadimplência -> perde acesso aos
        alunos (vínculo continua existindo, só a tela é bloqueada)."""
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_acesso_bloqueado', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'blocked'
            assinatura.plano_id = pro.id
            db.session.commit()

            assert BillingService.professor_acesso_alunos_liberado(professor) is False
            # o vínculo em si nunca é removido por isso
            assert BillingService.contar_alunos_ativos(professor) == 5

    def test_pro_past_due_dentro_da_carencia_ainda_libera(self, app):
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_acesso_carencia', tipo_usuario='professor')
            _vincular_alunos(professor, 5)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'past_due'
            assinatura.plano_id = pro.id
            assinatura.carencia_termina_em = datetime.now(timezone.utc) + timedelta(days=10)
            db.session.commit()

            assert BillingService.professor_acesso_alunos_liberado(professor) is True


class TestCarenciaDiferenciadaPorPlano:
    def test_atraso_no_plano_pro_da_15_dias_de_carencia(self, app):
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_carencia_15', tipo_usuario='professor')
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = pro.id
            assinatura.gateway_subscription_id = 'sub_pro_carencia'
            db.session.commit()

            BillingService.processar_webhook({
                'id': 'evt_carencia_pro', 'event': 'PAYMENT_OVERDUE',
                'payment': {'subscription': 'sub_pro_carencia'},
            })

            db.session.refresh(assinatura)
            agora = datetime.now(timezone.utc)
            carencia = assinatura.carencia_termina_em.replace(tzinfo=timezone.utc) \
                if assinatura.carencia_termina_em.tzinfo is None else assinatura.carencia_termina_em
            dias_restantes = (carencia - agora).days
            assert 14 <= dias_restantes <= 15

    def test_atraso_no_plano_fit_da_3_dias_de_carencia(self, app):
        with app.app_context():
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('aluno_carencia_3')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.plano_id = fit.id
            assinatura.gateway_subscription_id = 'sub_fit_carencia'
            db.session.commit()

            BillingService.processar_webhook({
                'id': 'evt_carencia_fit', 'event': 'PAYMENT_OVERDUE',
                'payment': {'subscription': 'sub_fit_carencia'},
            })

            db.session.refresh(assinatura)
            agora = datetime.now(timezone.utc)
            carencia = assinatura.carencia_termina_em.replace(tzinfo=timezone.utc) \
                if assinatura.carencia_termina_em.tzinfo is None else assinatura.carencia_termina_em
            dias_restantes = (carencia - agora).days
            assert 2 <= dias_restantes <= 3


class TestVerificarMudancasTierProfessores:
    def test_detecta_professor_que_mudou_de_faixa(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_mudou', tipo_usuario='professor')
            _vincular_alunos(professor, 3)

            # Estado atual gravado ainda reflete a faixa gratuita (nenhum
            # plano associado) -- simula o professor tendo acabado de
            # passar de 2 para 3 alunos, sem a mudança ainda aplicada.
            assinatura = Assinatura(usuario_id=professor.id, status='active', plano_id=None)
            db.session.add(assinatura)
            db.session.commit()

            mudancas = BillingService.verificar_mudancas_tier_professores()
            professores_com_mudanca = [m['professor'].id for m in mudancas]
            assert professor.id in professores_com_mudanca

    def test_nao_reporta_professor_sem_mudanca(self, app):
        with app.app_context():
            pro, _, _ = _criar_planos_professor()
            professor = _criar_usuario('prof_estavel', tipo_usuario='professor')
            _vincular_alunos(professor, 3)

            assinatura = Assinatura(usuario_id=professor.id, status='active', plano_id=pro.id)
            db.session.add(assinatura)
            db.session.commit()

            mudancas = BillingService.verificar_mudancas_tier_professores()
            professores_com_mudanca = [m['professor'].id for m in mudancas]
            assert professor.id not in professores_com_mudanca

    def test_nao_reporta_professor_na_faixa_gratuita(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('prof_gratis_sem_mudanca', tipo_usuario='professor')
            _vincular_alunos(professor, 1)

            mudancas = BillingService.verificar_mudancas_tier_professores()
            professores_com_mudanca = [m['professor'].id for m in mudancas]
            assert professor.id not in professores_com_mudanca


# ---------------------------------------------------------------------
# Webhook: idempotência e transições de status
# ---------------------------------------------------------------------

class TestProcessarWebhook:
    def _criar_assinatura_com_subscription(self, status='trialing'):
        aluno = _criar_usuario(f'webhook_{status}_{id(object())}')
        assinatura = Assinatura(
            usuario_id=aluno.id, status=status,
            gateway_subscription_id='sub_123',
        )
        db.session.add(assinatura)
        db.session.commit()
        return assinatura

    def test_payload_sem_id_ou_event_e_rejeitado(self, app):
        with app.app_context():
            ok = BillingService.processar_webhook({'payment': {}})
            assert ok is False
            assert EventoWebhookAsaas.query.count() == 0

    def test_payment_confirmed_ativa_assinatura(self, app):
        with app.app_context():
            assinatura = self._criar_assinatura_com_subscription(status='trialing')
            payload = {
                'id': 'evt_1', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'subscription': 'sub_123'},
            }
            ok = BillingService.processar_webhook(payload)

            assert ok is True
            db.session.refresh(assinatura)
            assert assinatura.status == 'active'

    def test_payment_overdue_marca_past_due_com_carencia(self, app):
        with app.app_context():
            assinatura = self._criar_assinatura_com_subscription(status='active')
            payload = {
                'id': 'evt_2', 'event': 'PAYMENT_OVERDUE',
                'payment': {'subscription': 'sub_123'},
            }
            BillingService.processar_webhook(payload)

            db.session.refresh(assinatura)
            assert assinatura.status == 'past_due'
            assert assinatura.carencia_termina_em is not None

    def test_subscription_deleted_cancela(self, app):
        with app.app_context():
            assinatura = self._criar_assinatura_com_subscription(status='active')
            payload = {
                'id': 'evt_3', 'event': 'SUBSCRIPTION_DELETED',
                'payment': {'subscription': 'sub_123'},
            }
            BillingService.processar_webhook(payload)

            db.session.refresh(assinatura)
            assert assinatura.status == 'canceled'
            assert assinatura.cancelado_em is not None

    def test_evento_repetido_e_ignorado_na_segunda_vez(self, app):
        with app.app_context():
            assinatura = self._criar_assinatura_com_subscription(status='trialing')
            payload = {
                'id': 'evt_4', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'subscription': 'sub_123'},
            }
            BillingService.processar_webhook(payload)

            # Muda o status manualmente pra provar que o reprocessamento
            # do MESMO event_id não mexe em nada de novo.
            assinatura.status = 'canceled'
            db.session.commit()

            BillingService.processar_webhook(payload)
            db.session.refresh(assinatura)
            assert assinatura.status == 'canceled'
            assert EventoWebhookAsaas.query.filter_by(event_id='evt_4').count() == 1

    def test_evento_para_subscription_desconhecida_nao_quebra(self, app):
        with app.app_context():
            payload = {
                'id': 'evt_5', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'subscription': 'sub_nunca_existiu'},
            }
            ok = BillingService.processar_webhook(payload)
            assert ok is True

    def test_payload_sem_subscription_nem_external_reference_e_registrado_mas_nao_quebra(self, app, caplog):
        """Regressão: se o payment não tem 'subscription' NEM
        'externalReference' (payload de formato inesperado, diferente
        do que documentamos), o código antes passava em silêncio total
        -- nenhuma Assinatura tocada e nenhum log gerado. Agora precisa
        pelo menos avisar (nível WARNING, visível em produção)."""
        import logging
        with app.app_context():
            with caplog.at_level(logging.WARNING, logger='services.billing_service'):
                payload = {
                    'id': 'evt_sem_identificadores', 'event': 'PAYMENT_CONFIRMED',
                    'payment': {'status': 'CONFIRMED'},  # sem subscription, sem externalReference
                }
                ok = BillingService.processar_webhook(payload)

            assert ok is True
            assert any('sem Assinatura correspondente' in r.message for r in caplog.records)
            # Mesmo sem achar a Assinatura, o evento fica registrado
            # pra idempotência (não reprocessa se o Asaas reenviar).
            assert EventoWebhookAsaas.query.filter_by(event_id='evt_sem_identificadores').count() == 1

    def test_evento_recebido_e_sempre_logado_em_info(self, app, caplog):
        """Regressão: o webhook precisa deixar rastro do que recebeu
        (tipo de evento, subscription, externalReference) em nível
        INFO -- é isso que torna possível diagnosticar quando um evento
        chega com 200 OK mas não muda nada (ex: tipo de evento que
        ainda não tratamos)."""
        import logging
        with app.app_context():
            with caplog.at_level(logging.INFO, logger='services.billing_service'):
                payload = {
                    'id': 'evt_tipo_desconhecido', 'event': 'CHECKOUT_PAID',
                    'payment': {'subscription': 'sub_nao_importa'},
                }
                BillingService.processar_webhook(payload)

            mensagens = [r.message for r in caplog.records]
            assert any('Webhook Asaas recebido' in m and 'CHECKOUT_PAID' in m for m in mensagens)

    def test_subscription_deleted_apos_cancelamento_proprio_nao_revoga_cedo(self, app):
        """Depois que o próprio usuário cancela (cancelar_assinatura),
        guardamos periodo_atual_fim = nextDueDate e mantemos
        status='active' de propósito -- o Asaas dispara SUBSCRIPTION_DELETED
        confirmando a exclusão que nós mesmos acabamos de pedir. Sem a
        guarda de _deve_ignorar_evento_regressivo, esse webhook
        derrubaria o acesso na hora, ignorando o período que o usuário
        já pagou (payment vem vazio nesse tipo de evento, então não há
        payment_id pra comparar -- e como já existe um período pago
        vigente, o evento é ignorado em vez de aplicado)."""
        with app.app_context():
            assinatura = self._criar_assinatura_com_subscription(status='active')
            assinatura.forma_pagamento = 'cartao'
            assinatura.cancelado_em = datetime.now(timezone.utc)
            assinatura.periodo_atual_fim = datetime.now(timezone.utc) + timedelta(days=10)
            db.session.commit()

            payload = {
                'id': 'evt_sub_deleted_proprio', 'event': 'SUBSCRIPTION_DELETED',
                'subscription': {'id': 'sub_123'},
            }
            BillingService.processar_webhook(payload)

            db.session.refresh(assinatura)
            assert assinatura.status == 'active'


class TestEventoRegressivoIgnoraCobrancaAntiga:
    """Regressão: uma cobrança Pix antiga (nunca paga, ou cancelada)
    não pode derrubar uma assinatura que já foi renovada por uma
    cobrança mais nova e ainda está dentro do período pago. Ver
    BillingService._deve_ignorar_evento_regressivo."""

    def _criar_assinatura_pix(self, status='trialing'):
        aluno = _criar_usuario(f'pix_regressivo_{id(object())}')
        assinatura = Assinatura(
            usuario_id=aluno.id, status=status, forma_pagamento='pix',
            gateway_customer_id='cus_123',
        )
        db.session.add(assinatura)
        db.session.commit()
        return assinatura

    def test_overdue_de_cobranca_antiga_e_ignorado_com_periodo_vigente(self, app):
        with app.app_context():
            assinatura = self._criar_assinatura_pix()

            # Cobrança nova é paga: ativa o plano e marca qual payment
            # foi o responsável.
            BillingService.processar_webhook({
                'id': 'evt_confirma', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'id': 'pay_novo', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            periodo_fim = assinatura.periodo_atual_fim.replace(tzinfo=timezone.utc) \
                if assinatura.periodo_atual_fim.tzinfo is None else assinatura.periodo_atual_fim
            assert periodo_fim > datetime.now(timezone.utc)
            assert assinatura.gateway_ultimo_pagamento_confirmado_id == 'pay_novo'

            # Uma cobrança ANTIGA e diferente vence depois (webhook
            # fora de ordem, ou o Asaas só avisou depois) -- não pode
            # derrubar o plano que já está pago e vigente.
            BillingService.processar_webhook({
                'id': 'evt_overdue_antigo', 'event': 'PAYMENT_OVERDUE',
                'payment': {'id': 'pay_antigo', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert assinatura.carencia_termina_em is None

    def test_cancelamento_de_cobranca_antiga_e_ignorado_com_periodo_vigente(self, app):
        with app.app_context():
            assinatura = self._criar_assinatura_pix()
            BillingService.processar_webhook({
                'id': 'evt_confirma2', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'id': 'pay_novo', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)

            BillingService.processar_webhook({
                'id': 'evt_delete_antigo', 'event': 'PAYMENT_DELETED',
                'payment': {'id': 'pay_antigo', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert assinatura.cancelado_em is None

    def test_evento_sobre_a_propria_cobranca_vigente_regride_normalmente(self, app):
        """Se o evento de atraso/cancelamento é sobre a MESMA cobrança
        que ativou o período atual (ex: reembolso do pagamento que
        acabou de confirmar), não é uma "cobrança antiga" -- tem que
        aplicar normalmente."""
        with app.app_context():
            assinatura = self._criar_assinatura_pix()
            BillingService.processar_webhook({
                'id': 'evt_confirma3', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'id': 'pay_novo', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)

            BillingService.processar_webhook({
                'id': 'evt_refund_atual', 'event': 'PAYMENT_REFUNDED',
                'payment': {'id': 'pay_novo', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)
            assert assinatura.status == 'canceled'
            assert assinatura.cancelado_em is not None

    def test_periodo_pix_expirado_vai_para_atraso_pelo_job_e_nao_pelo_webhook(self, app):
        """Atraso de uma cobrança Pix (avulsa) não muda o status: um Pix
        gerado e não pago vence no dia seguinte e derrubava quem estava no
        trial ou pagando no cartão. Quem leva um período Pix vencido para
        past_due é expirar_pix_vencidos (cron de hora em hora)."""
        with app.app_context():
            assinatura = self._criar_assinatura_pix(status='active')
            assinatura.periodo_atual_fim = datetime.now(timezone.utc) - timedelta(days=1)
            assinatura.gateway_ultimo_pagamento_confirmado_id = 'pay_velho'
            db.session.commit()

            BillingService.processar_webhook({
                'id': 'evt_overdue_expirado', 'event': 'PAYMENT_OVERDUE',
                'payment': {'id': 'pay_outro', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)
            assert assinatura.status == 'active'

            assert BillingService.expirar_pix_vencidos() == 1
            db.session.refresh(assinatura)
            assert assinatura.status == 'past_due'
            assert assinatura.carencia_termina_em is not None

    def test_cartao_nao_e_afetado_pela_guarda(self, app):
        """Assinatura via cartão nunca usa periodo_atual_fim -- a
        guarda precisa continuar transparente pra esse fluxo, igual
        sempre foi (Asaas quem controla a recorrência de verdade)."""
        with app.app_context():
            aluno = _criar_usuario(f'cartao_regressivo_{id(object())}')
            assinatura = Assinatura(
                usuario_id=aluno.id, status='active', forma_pagamento='cartao',
                gateway_subscription_id='sub_cartao_1',
            )
            db.session.add(assinatura)
            db.session.commit()

            BillingService.processar_webhook({
                'id': 'evt_overdue_cartao', 'event': 'PAYMENT_OVERDUE',
                'payment': {'subscription': 'sub_cartao_1', 'id': 'pay_qualquer'},
            })
            db.session.refresh(assinatura)
            assert assinatura.status == 'past_due'
            assert assinatura.carencia_termina_em is not None


class TestSubstituiSubscriptionAntigaAoConfirmarNova:
    """Regressão: usuário past_due/blocked que reabre o checkout (em
    vez de esperar o Asaas tentar cobrar de novo) cria uma SEGUNDA
    assinatura recorrente no Asaas pro mesmo cliente. Sem tratar isso,
    o banco local continuava apontando pra assinatura ANTIGA (só grava
    gateway_subscription_id se ainda estava vazio) -- risco de cobrança
    duplicada todo mês, e a antiga ficava órfã (cancelar_assinatura só
    conhece o id salvo no banco)."""

    def _criar_assinatura_cartao(self, status='past_due', subscription_id='sub_velha'):
        aluno = _criar_usuario(f'troca_subscription_{id(object())}')
        assinatura = Assinatura(
            usuario_id=aluno.id, status=status, forma_pagamento='cartao',
            gateway_subscription_id=subscription_id,
            gateway_customer_id='cus_troca_teste',
        )
        db.session.add(assinatura)
        db.session.commit()
        return assinatura

    def test_confirmacao_de_subscription_diferente_cancela_a_antiga_e_troca(self, app, monkeypatch):
        chamadas_delete = []

        def _delete_fake(url, **kwargs):
            chamadas_delete.append(url)
            return _RespostaFake({}, status_code=200)

        monkeypatch.setattr('services.billing_service.requests.delete', _delete_fake)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            assinatura = self._criar_assinatura_cartao(status='past_due', subscription_id='sub_velha')

            BillingService.processar_webhook({
                'id': 'evt_nova_subscription', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'subscription': 'sub_nova', 'id': 'pay_nova', 'customer': 'cus_troca_teste'},
            })

            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert assinatura.gateway_subscription_id == 'sub_nova'
            assert len(chamadas_delete) == 1
            assert 'sub_velha' in chamadas_delete[0]

    def test_confirmacao_da_mesma_subscription_nao_cancela_nada(self, app, monkeypatch):
        """Renovação normal (mesma subscription de sempre) não deve
        chamar o Asaas pra cancelar coisa nenhuma."""
        chamadas_delete = []
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda url, **k: chamadas_delete.append(url),
        )

        with app.app_context():
            assinatura = self._criar_assinatura_cartao(status='active', subscription_id='sub_1')

            BillingService.processar_webhook({
                'id': 'evt_renovacao_normal', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'subscription': 'sub_1', 'id': 'pay_mensal'},
            })

            db.session.refresh(assinatura)
            assert assinatura.gateway_subscription_id == 'sub_1'
            assert chamadas_delete == []

    def test_falha_ao_cancelar_antiga_nao_impede_ativacao_da_nova(self, app, monkeypatch):
        """Best-effort: se o Asaas recusar cancelar a antiga (ex: erro
        500), a nova ainda tem que ser ativada -- o usuário não pode
        ficar sem acesso só porque a faxina da assinatura órfã falhou."""
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda url, **k: _RespostaFake({'errors': [{'description': 'erro simulado'}]}, status_code=500),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            assinatura = self._criar_assinatura_cartao(status='blocked', subscription_id='sub_velha')

            BillingService.processar_webhook({
                'id': 'evt_nova_apesar_da_falha', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'subscription': 'sub_nova_2', 'id': 'pay_nova_2', 'customer': 'cus_troca_teste'},
            })

            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert assinatura.gateway_subscription_id == 'sub_nova_2'

    def test_falha_de_rede_ao_cancelar_antiga_nao_impede_ativacao_da_nova(self, app, monkeypatch):
        import requests as requests_module

        def _delete_com_erro_de_rede(url, **kwargs):
            raise requests_module.ConnectionError('falha simulada')

        monkeypatch.setattr('services.billing_service.requests.delete', _delete_com_erro_de_rede)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            assinatura = self._criar_assinatura_cartao(status='past_due', subscription_id='sub_velha')

            BillingService.processar_webhook({
                'id': 'evt_nova_apesar_da_falha_rede', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'subscription': 'sub_nova_3', 'id': 'pay_nova_3', 'customer': 'cus_troca_teste'},
            })

            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert assinatura.gateway_subscription_id == 'sub_nova_3'


# ---------------------------------------------------------------------
# Expiração de carência (job periódico)
# ---------------------------------------------------------------------

class TestDeveNotificarVencimento:
    """Regra pura da régua de notificação -- diário nos 3 primeiros
    dias, a cada 3 dias nos 15 seguintes (6, 9, 12, 15, 18), depois a
    cada 10 dias indefinidamente."""

    def test_dias_fixos_da_regua(self):
        for dia in (1, 2, 3, 6, 9, 12, 15, 18):
            assert BillingService._deve_notificar_vencimento(dia) is True

    def test_dias_fora_da_regua_fixa_nao_notifica(self):
        for dia in (0, 4, 5, 7, 8, 10, 11, 13, 14, 16, 17):
            assert BillingService._deve_notificar_vencimento(dia) is False

    def test_apos_ultimo_dia_fixo_notifica_a_cada_dez_dias(self):
        assert BillingService._deve_notificar_vencimento(28) is True
        assert BillingService._deve_notificar_vencimento(38) is True
        assert BillingService._deve_notificar_vencimento(48) is True
        for dia in (19, 20, 25, 27, 29, 35, 37, 40):
            assert BillingService._deve_notificar_vencimento(dia) is False


class TestNotificarVencimentosPendentes:
    def _criar_assinatura_vencida(self, dias_atras, status='past_due', ultima_notificacao=None):
        aluno = _criar_usuario(f'vencimento_notif_{id(object())}')
        assinatura = Assinatura(
            usuario_id=aluno.id, status=status,
            vencido_em=datetime.now(timezone.utc) - timedelta(days=dias_atras),
            ultima_notificacao_vencimento_dias=ultima_notificacao,
        )
        db.session.add(assinatura)
        db.session.commit()
        return aluno, assinatura

    def test_dia_1_gera_notificacao_com_a_mensagem_suave(self, app):
        with app.app_context():
            aluno, assinatura = self._criar_assinatura_vencida(dias_atras=1)

            total = BillingService.notificar_vencimentos_pendentes()

            assert total == 1
            notificacao = Notificacao.query.filter_by(destinatario_id=aluno.id).first()
            assert notificacao is not None
            assert notificacao.tipo == 'plano_vencido'
            assert notificacao.mensagem == (
                'Seu plano expirou, faça uma nova assinatura para '
                'aproveitar todos os recursos do FitLog.'
            )
            # bug real: url gravada sem o prefixo /billing do blueprint
            # (routes/__init__.py registra billing_bp em '/billing'), o
            # que fazia o link da notificação cair em 404 ao clicar.
            assert notificacao.url == '/billing/minha-assinatura'
            db.session.refresh(assinatura)
            assert assinatura.ultima_notificacao_vencimento_dias == 1

    def test_dia_fora_da_regua_nao_gera_notificacao(self, app):
        """Dia 4 fica entre os marcos 3 e 6: se o aviso do dia 3 já saiu,
        nada é enviado. (Com o aviso do dia 3 perdido, o job o recupera --
        ver test_billing_cron_jobs.py::test_aviso_perdido_e_recuperado_no_proximo_run.)"""
        with app.app_context():
            aluno, _ = self._criar_assinatura_vencida(dias_atras=4, ultima_notificacao=3)

            total = BillingService.notificar_vencimentos_pendentes()

            assert total == 0
            assert Notificacao.query.filter_by(destinatario_id=aluno.id).count() == 0

    def test_ja_notificado_hoje_nao_duplica(self, app):
        """Job rodando duas vezes no mesmo dia não deve criar duas
        notificações -- idempotência via ultima_notificacao_vencimento_dias."""
        with app.app_context():
            aluno, _ = self._criar_assinatura_vencida(dias_atras=3, ultima_notificacao=3)

            total = BillingService.notificar_vencimentos_pendentes()

            assert total == 0
            assert Notificacao.query.filter_by(destinatario_id=aluno.id).count() == 0

    def test_blocked_tambem_e_notificado(self, app):
        with app.app_context():
            aluno, _ = self._criar_assinatura_vencida(dias_atras=6, status='blocked')

            total = BillingService.notificar_vencimentos_pendentes()

            assert total == 1
            assert Notificacao.query.filter_by(destinatario_id=aluno.id).count() == 1

    def test_active_nunca_e_notificado_mesmo_com_vencido_em_zumbi(self, app):
        """Defensivo: só considera past_due/blocked -- mesmo que por
        algum bug vencido_em tenha ficado preenchido, active não deveria
        receber esse tipo de notificação."""
        with app.app_context():
            aluno, _ = self._criar_assinatura_vencida(dias_atras=1, status='active')

            total = BillingService.notificar_vencimentos_pendentes()

            assert total == 0

    def test_sem_vencido_em_nao_e_candidata(self, app):
        with app.app_context():
            aluno = _criar_usuario('vencimento_sem_vencido_em')
            assinatura = Assinatura(usuario_id=aluno.id, status='past_due')
            db.session.add(assinatura)
            db.session.commit()

            total = BillingService.notificar_vencimentos_pendentes()

            assert total == 0

    def test_iniciar_atraso_marca_vencido_em_e_notifica_no_dia_0(self, app):
        with app.app_context():
            aluno = _criar_usuario('inicia_atraso_marca')
            assinatura = Assinatura(usuario_id=aluno.id, status='active')
            db.session.add(assinatura)
            db.session.commit()

            agora = datetime.now(timezone.utc)
            BillingService._iniciar_atraso(assinatura, agora)

            vencido_em = assinatura.vencido_em
            if vencido_em.tzinfo is None:
                vencido_em = vencido_em.replace(tzinfo=timezone.utc)
            assert vencido_em == agora
            # Notifica na hora (dia 0) -- por isso já marca 0, não None,
            # pra não colidir com o dia 1 da régua diária no dia seguinte.
            assert assinatura.ultima_notificacao_vencimento_dias == 0
            notificacao = Notificacao.query.filter_by(destinatario_id=aluno.id).first()
            assert notificacao is not None
            assert notificacao.tipo == 'plano_vencido'
            # bug real: faltava o prefixo /billing do blueprint, e o link
            # da notificação caía em 404 ao clicar.
            assert notificacao.url == '/billing/minha-assinatura'

    def test_confirmacao_de_pagamento_limpa_vencido_em(self, app):
        with app.app_context():
            aluno = _criar_usuario('confirma_limpa_vencido')
            assinatura = Assinatura(
                usuario_id=aluno.id, status='past_due', forma_pagamento='pix',
                vencido_em=datetime.now(timezone.utc) - timedelta(days=5),
                ultima_notificacao_vencimento_dias=3,
                gateway_customer_id='cus_limpa_vencido',
            )
            db.session.add(assinatura)
            db.session.commit()

            BillingService.processar_webhook({
                'id': 'evt_confirma_limpa_vencido', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'id': 'pay_regulariza', 'customer': 'cus_limpa_vencido'},
            })

            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert assinatura.vencido_em is None
            assert assinatura.ultima_notificacao_vencimento_dias is None


class TestExpirarCarenciasVencidas:
    def test_move_para_blocked_apos_carencia_vencida(self, app):
        with app.app_context():
            aluno = _criar_usuario('carencia_vencida')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'past_due'
            assinatura.carencia_termina_em = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.session.commit()

            total = BillingService.expirar_carencias_vencidas()

            db.session.refresh(assinatura)
            assert total == 1
            assert assinatura.status == 'blocked'

    def test_nao_mexe_em_carencia_ainda_valida(self, app):
        with app.app_context():
            aluno = _criar_usuario('carencia_valida')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'past_due'
            assinatura.carencia_termina_em = datetime.now(timezone.utc) + timedelta(hours=1)
            db.session.commit()

            total = BillingService.expirar_carencias_vencidas()

            db.session.refresh(assinatura)
            assert total == 0
            assert assinatura.status == 'past_due'


# ---------------------------------------------------------------------
# criar_assinatura_checkout -- chamada HTTP real (mockada) pro Asaas
# ---------------------------------------------------------------------

class _RespostaFake:
    """Substitui requests.Response nos testes -- só o que
    criar_assinatura_checkout usa (raise_for_status/json/text)."""
    def __init__(self, json_data, status_code=200):
        self._json = json_data
        self.status_code = status_code
        self.text = str(json_data)

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f'{self.status_code} erro simulado')

    def json(self):
        return self._json


class TestCriarAssinaturaCheckout:
    def test_usa_endpoint_checkouts_com_next_due_date_e_external_reference(self, app, monkeypatch):
        """Regressão: a versão antiga chamava /subscriptions sem
        nextDueDate (campo obrigatório) e com billingType='UNDEFINED'
        (valor inválido pra esse endpoint) -- o Asaas respondia 400 e
        o botão "Assinar" nunca funcionava de verdade."""
        chamadas = []

        def _fake_post(url, json=None, headers=None, timeout=None):
            chamadas.append({'url': url, 'json': json})
            if url.endswith('/customers'):
                return _RespostaFake({'id': 'cus_fake123'})
            if url.endswith('/checkouts'):
                return _RespostaFake({
                    'id': 'chk_fake123',
                    'link': 'https://sandbox.asaas.com/checkoutSession/show/chk_fake123',
                    'status': 'ACTIVE',
                })
            raise AssertionError(f'URL inesperada: {url}')

        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            app.config['APP_BASE_URL'] = 'https://fitlog.up.railway.app'
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('checkout_fields')
            _preencher_dados_cobranca(aluno)
            assinatura = BillingService.iniciar_trial(aluno)
            db.session.commit()
            plano_antes = assinatura.plano_id
            forma_antes = assinatura.forma_pagamento

            link = BillingService.criar_assinatura_checkout(aluno, fit)

            assert link == 'https://sandbox.asaas.com/checkoutSession/show/chk_fake123'

            chamada_cliente = next(c for c in chamadas if c['url'].endswith('/customers'))
            assert chamada_cliente['json']['cpfCnpj'] == '12345678909'
            assert chamada_cliente['json']['phone'] == '11987654321'
            assert chamada_cliente['json']['postalCode'] == '01310100'
            assert chamada_cliente['json']['addressNumber'] == '100'

            chamada_checkout = next(c for c in chamadas if c['url'].endswith('/checkouts'))
            payload = chamada_checkout['json']
            assert 'nextDueDate' in payload['subscription']
            assert payload['subscription']['cycle'] == 'MONTHLY'
            # Regressão: o Asaas rejeita o checkout com
            # "O campo 'items' é obrigatório." se esse array não vier
            # -- documentação não deixa isso claro, só os exemplos.
            assert len(payload['items']) == 1
            assert payload['items'][0]['value'] == fit.preco_centavos / 100
            assert payload['externalReference'] == str(assinatura.id)
            assert payload['chargeTypes'] == ['RECURRENT']
            # Regressão: o Asaas rejeita billingTypes com PIX/BOLETO
            # quando chargeTypes inclui RECURRENT -- só CREDIT_CARD é
            # aceito pra cobrança recorrente nesse fluxo de checkout.
            assert payload['billingTypes'] == ['CREDIT_CARD']
            assert 'callback' in payload and payload['callback']['successUrl']

            # A assinatura de gateway só se confirma depois que o
            # pagador escolhe forma de pagamento -- não temos
            # gateway_subscription_id ainda neste ponto.
            db.session.refresh(assinatura)
            assert assinatura.gateway_subscription_id is None
            # Gerar o checkout NÃO altera plano nem forma de pagamento: eles
            # só passam a valer quando o pagamento confirma (ver
            # TestPlanoSoValePeloPagamento).
            assert assinatura.plano_id == plano_antes
            assert assinatura.forma_pagamento == forma_antes

    def test_sem_dados_de_cobranca_levanta_erro_especifico_sem_chamar_gateway(self, app, monkeypatch):
        chamou = {'valor': False}

        def _fake_post(*a, **k):
            chamou['valor'] = True
            return _RespostaFake({'id': 'cus_nao_deveria_chamar'})

        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('checkout_sem_cpf')
            BillingService.iniciar_trial(aluno)
            db.session.commit()

            try:
                BillingService.criar_assinatura_checkout(aluno, fit)
                assert False, 'deveria ter levantado DadosCobrancaIncompletosError'
            except DadosCobrancaIncompletosError as e:
                assert set(e.campos) == {'cpf_cnpj', 'telefone', 'endereco_cep', 'endereco_numero'}

            assert chamou['valor'] is False

    def test_faltando_so_um_campo_ja_bloqueia(self, app, monkeypatch):
        """Não basta ter 3 dos 4 campos -- todos são exigidos."""
        chamou = {'valor': False}

        def _fake_post(*a, **k):
            chamou['valor'] = True
            return _RespostaFake({'id': 'cus_nao_deveria_chamar'})

        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('checkout_falta_numero')
            _preencher_dados_cobranca(aluno)
            aluno.endereco_numero = None  # só este falta
            BillingService.iniciar_trial(aluno)
            db.session.commit()

            try:
                BillingService.criar_assinatura_checkout(aluno, fit)
                assert False, 'deveria ter levantado DadosCobrancaIncompletosError'
            except DadosCobrancaIncompletosError as e:
                assert e.campos == ['endereco_numero']

            assert chamou['valor'] is False

    def test_cliente_ja_existente_e_atualizado_via_put_com_cpf(self, app, monkeypatch):
        """Cobre o caso real que já aconteceu em produção: um cliente
        criado ANTES do usuário ter CPF/CNPJ cadastrado (tentativa de
        checkout anterior a esta correção) precisa ser atualizado, não
        recriado, senão fica pra sempre sem o dado."""
        chamadas = []

        def _fake_post(url, json=None, headers=None, timeout=None):
            chamadas.append(('POST', url, json))
            return _RespostaFake({
                'id': 'chk_fake789',
                'link': 'https://sandbox.asaas.com/checkoutSession/show/chk_fake789',
            })

        def _fake_put(url, json=None, headers=None, timeout=None):
            chamadas.append(('PUT', url, json))
            return _RespostaFake({'id': 'cus_ja_existente'})

        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)
        monkeypatch.setattr('services.billing_service.requests.put', _fake_put)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            app.config['APP_BASE_URL'] = 'https://fitlog.up.railway.app'
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('checkout_cliente_existente')
            _preencher_dados_cobranca(aluno, cpf_cnpj='98765432100')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.gateway_customer_id = 'cus_ja_existente'
            db.session.commit()

            BillingService.criar_assinatura_checkout(aluno, fit)

            chamada_put = next(c for c in chamadas if c[0] == 'PUT')
            assert chamada_put[1].endswith('/customers/cus_ja_existente')
            assert chamada_put[2]['cpfCnpj'] == '98765432100'
            # Não deve ter criado um cliente novo por engano
            assert not any(c[0] == 'POST' and c[1].endswith('/customers') for c in chamadas)

    def test_erro_400_do_asaas_propaga_como_http_error(self, app, monkeypatch):
        import requests

        def _fake_post(url, json=None, headers=None, timeout=None):
            if url.endswith('/customers'):
                return _RespostaFake({'id': 'cus_fake456'})
            return _RespostaFake({'errors': [{'description': 'campo inválido'}]}, status_code=400)

        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            app.config['APP_BASE_URL'] = 'https://fitlog.up.railway.app'
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('checkout_erro_400')
            _preencher_dados_cobranca(aluno, cpf_cnpj='11122233396')
            BillingService.iniciar_trial(aluno)
            db.session.commit()

            try:
                BillingService.criar_assinatura_checkout(aluno, fit)
                assert False, 'deveria ter levantado HTTPError'
            except requests.HTTPError:
                pass


# ---------------------------------------------------------------------
# Casamento do webhook por externalReference (antes de termos
# gateway_subscription_id gravado)
# ---------------------------------------------------------------------

class TestWebhookPorExternalReference:
    def test_primeiro_evento_casa_por_external_reference_e_grava_subscription_id(self, app):
        with app.app_context():
            aluno = _criar_usuario('webhook_external_ref')
            assinatura = BillingService.iniciar_trial(aluno)
            db.session.commit()
            assinatura_id = assinatura.id

            payload = {
                'id': 'evt_ext_ref_1',
                'event': 'PAYMENT_CONFIRMED',
                'payment': {
                    'subscription': 'sub_novo_123',
                    'externalReference': str(assinatura_id),
                },
            }
            ok = BillingService.processar_webhook(payload)

            assert ok is True
            assinatura = Assinatura.query.get(assinatura_id)
            assert assinatura.status == 'active'
            assert assinatura.gateway_subscription_id == 'sub_novo_123'

    def test_evento_seguinte_ja_casa_direto_por_subscription_id(self, app):
        with app.app_context():
            aluno = _criar_usuario('webhook_subscription_ja_gravado')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.gateway_subscription_id = 'sub_ja_existente'
            db.session.commit()
            assinatura_id = assinatura.id

            # externalReference errado de propósito -- prova que o
            # match por subscription_id tem prioridade e nem chega a
            # olhar o externalReference quando já encontrou por lá.
            payload = {
                'id': 'evt_subscription_direto',
                'event': 'PAYMENT_OVERDUE',
                'payment': {'subscription': 'sub_ja_existente', 'externalReference': '999999'},
            }
            BillingService.processar_webhook(payload)

            assinatura = Assinatura.query.get(assinatura_id)
            assert assinatura.status == 'past_due'

    def test_sem_external_reference_casa_por_customer_id(self, app):
        """Cenário real observado em produção com um pagamento de
        verdade: o Asaas NÃO propaga o externalReference mandado na
        criação do checkout pro payment/subscription gerados a partir
        dele -- chega None. O fallback que realmente funciona é achar
        pelo gateway_customer_id, que sabemos certo desde a criação do
        cliente."""
        with app.app_context():
            aluno = _criar_usuario('webhook_customer_id')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.gateway_customer_id = 'cus_real_123'
            db.session.commit()
            assinatura_id = assinatura.id

            payload = {
                'id': 'evt_customer_id_1',
                'event': 'PAYMENT_CONFIRMED',
                'payment': {
                    'subscription': 'sub_vqkmkskl6re589th',
                    'externalReference': None,
                    'customer': 'cus_real_123',
                },
            }
            ok = BillingService.processar_webhook(payload)

            assert ok is True
            assinatura = Assinatura.query.get(assinatura_id)
            assert assinatura.status == 'active'
            assert assinatura.gateway_subscription_id == 'sub_vqkmkskl6re589th'

    def test_external_reference_nao_numerico_e_ignorado_com_seguranca(self, app):
        with app.app_context():
            payload = {
                'id': 'evt_ext_ref_invalido',
                'event': 'PAYMENT_CONFIRMED',
                'payment': {'externalReference': 'não-é-um-numero'},
            }
            ok = BillingService.processar_webhook(payload)
            assert ok is True  # não quebra, só não encontra nada pra atualizar


# ---------------------------------------------------------------------
# Prevenção de cobrança dupla: já ativo no mesmo plano, ou mudança de
# plano vira atualização de valor (nunca uma segunda assinatura)
# ---------------------------------------------------------------------

class TestPrevencaoDeCobrancaDupla:
    def test_assinatura_ja_ativa_no_mesmo_plano_nao_chama_gateway(self, app, monkeypatch):
        chamou = {'valor': False}

        def _fake_post(*a, **k):
            chamou['valor'] = True
            return _RespostaFake({'id': 'nao_deveria_chamar'})

        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('ja_ativo_mesmo_plano')
            _preencher_dados_cobranca(aluno)
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.plano_id = fit.id
            assinatura.gateway_subscription_id = 'sub_ja_ativo'
            db.session.commit()

            try:
                BillingService.criar_assinatura_checkout(aluno, fit)
                assert False, 'deveria ter levantado AssinaturaJaAtivaError'
            except AssinaturaJaAtivaError as e:
                assert e.plano.codigo == 'aluno_fit'

            assert chamou['valor'] is False

    def test_mudanca_de_plano_atualiza_valor_em_vez_de_criar_assinatura_nova(self, app, monkeypatch):
        """Cenário real: professor cresceu de Pró pra Premium enquanto
        já estava em dia -- tem que atualizar o VALOR da assinatura
        existente, nunca criar uma segunda cobrança recorrente."""
        chamadas = []

        def _fake_put(url, json=None, headers=None, timeout=None):
            chamadas.append(('PUT', url, json))
            return _RespostaFake({'id': 'sub_existente'})

        def _fake_post(*a, **k):
            chamadas.append(('POST', a, {}))
            return _RespostaFake({'id': 'nao_deveria_criar'})

        monkeypatch.setattr('services.billing_service.requests.put', _fake_put)
        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            pro, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('cresceu_pro_premium', tipo_usuario='professor')
            _preencher_dados_cobranca(professor)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = pro.id
            assinatura.gateway_subscription_id = 'sub_existente'
            db.session.commit()

            try:
                BillingService.criar_assinatura_checkout(professor, premium)
                assert False, 'deveria ter levantado AssinaturaAtualizadaError'
            except AssinaturaAtualizadaError as e:
                assert e.plano.codigo == 'professor_premium'

            # Só PUT na assinatura já existente -- nenhum POST criando
            # customer/checkout novo.
            assert all(c[0] == 'PUT' for c in chamadas)
            chamada_put = chamadas[0]
            assert chamada_put[1].endswith('/subscriptions/sub_existente')
            assert chamada_put[2]['value'] == premium.preco_centavos / 100

    def test_mudanca_de_plano_com_subscription_sumida_no_gateway_nao_trava_pra_sempre(self, app, monkeypatch):
        """Regressão de produção (logs 2026-09-25, usuário 9): a
        subscription salva localmente não existe mais no Asaas (id de
        sandbox sobrevivendo pra produção, ou removida manualmente no
        painel) -- o PUT de atualização de valor responde 404. Antes
        disso derrubava como HTTPError genérico e a pessoa ficava presa
        pra sempre nesse mesmo 404 a cada nova tentativa de trocar de
        plano. Agora: levanta um erro específico, limpa a referência
        órfã, e a PRÓXIMA tentativa cria um checkout novo normalmente."""
        chamadas = []

        def _fake_put(url, json=None, headers=None, timeout=None):
            chamadas.append(('PUT', url))
            if '/customers/' in url:
                return _RespostaFake({'id': 'cus_existente'})
            return _RespostaFake({}, status_code=404)

        def _fake_post(url, json=None, headers=None, timeout=None):
            chamadas.append(('POST', url))
            if url.endswith('/customers'):
                return _RespostaFake({'id': 'cus_novo'})
            return _RespostaFake({'id': 'chk_novo', 'link': 'https://sandbox.asaas.com/checkoutSession/show/chk_novo'})

        monkeypatch.setattr('services.billing_service.requests.put', _fake_put)
        monkeypatch.setattr('services.billing_service.requests.post', _fake_post)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            app.config['APP_BASE_URL'] = 'https://fitlog.up.railway.app'
            pro, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('subscription_sumida', tipo_usuario='professor')
            _preencher_dados_cobranca(professor)
            assinatura = BillingService.iniciar_trial(professor)
            assinatura.status = 'active'
            assinatura.plano_id = pro.id
            assinatura.gateway_subscription_id = 'sub_que_nao_existe_mais'
            assinatura.gateway_customer_id = 'cus_existente'
            db.session.commit()

            try:
                BillingService.criar_assinatura_checkout(professor, premium)
                assert False, 'deveria ter levantado AssinaturaGatewaySumiuError'
            except AssinaturaGatewaySumiuError as e:
                assert e.plano.codigo == 'professor_premium'

            # A referência órfã foi limpa -- é isso que destrava a
            # próxima tentativa.
            assert assinatura.gateway_subscription_id is None
            # Plano local não deve ter sido trocado silenciosamente
            # (o valor não foi de fato atualizado no gateway).
            assert assinatura.plano_id == pro.id

            chamadas.clear()
            url_checkout = BillingService.criar_assinatura_checkout(professor, premium)

            # Dessa vez não tenta mais PUT numa subscription que não
            # existe -- vai direto pro fluxo de criar checkout novo
            # (só o PUT normal de atualizar o cliente já existente).
            assert not any('/subscriptions/' in c[1] for c in chamadas)
            assert any(c[0] == 'POST' and c[1].endswith('/checkouts') for c in chamadas)
            assert url_checkout == 'https://sandbox.asaas.com/checkoutSession/show/chk_novo'

            # O checkout novo NÃO troca o plano (só o pagamento confirmado
            # troca) e gateway_subscription_id segue pendente até o Asaas
            # confirmar o pagamento via webhook.
            assinatura_atualizada = Assinatura.query.filter_by(usuario_id=professor.id).first()
            assert assinatura_atualizada.plano_id == pro.id
            assert assinatura_atualizada.gateway_subscription_id is None

    def test_assinatura_past_due_ainda_permite_checkout_normal(self, app, monkeypatch):
        """Só status='active' aciona a proteção -- past_due (atrasado)
        deve poder gerar um checkout novo pra regularizar."""
        monkeypatch.setattr(
            'services.billing_service.requests.post',
            lambda url, **k: _RespostaFake({'id': 'cus_ok'}) if url.endswith('/customers') else _RespostaFake({'id': 'chk_ok', 'link': 'https://sandbox.asaas.com/i/regulariza'}),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            app.config['APP_BASE_URL'] = 'https://fitlog.up.railway.app'
            _, _, fit = _criar_planos_professor()
            aluno = _criar_usuario('atrasado_pode_checkout')
            _preencher_dados_cobranca(aluno)
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'past_due'
            db.session.commit()

            link = BillingService.criar_assinatura_checkout(aluno, fit)
            assert link == 'https://sandbox.asaas.com/i/regulariza'


# ---------------------------------------------------------------------
# criar_pagamento_pix_ativacao -- troca de forma de pagamento
# ---------------------------------------------------------------------

class TestPixBloqueiaCartaoAtivoMesmoPlano:
    """Regressão: o comentário original do código já dizia que cartão
    ativo pro mesmo plano deveria bloquear um Pix duplicado -- mas a
    condição implementada checava periodo_atual_fim, campo que cartão
    nunca preenche. Confirmado por reprodução antes de corrigir: uma
    assinatura active/cartao/mesmo plano conseguia gerar um Pix novo
    sem erro nenhum."""

    def _criar_assinatura_cartao_ativa(self, plano):
        aluno = _criar_usuario(f'pix_bloqueio_cartao_{id(object())}')
        _preencher_dados_cobranca(aluno)
        assinatura = Assinatura(
            usuario_id=aluno.id, status='active', forma_pagamento='cartao',
            plano_id=plano.id, gateway_subscription_id='sub_cartao_vigente',
            gateway_customer_id='cus_existente',
        )
        db.session.add(assinatura)
        db.session.commit()
        return aluno, assinatura

    def test_cartao_ativo_mesmo_plano_levanta_assinatura_ja_ativa(self, app):
        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            _, _, fit = _criar_planos_professor()
            aluno, assinatura = self._criar_assinatura_cartao_ativa(fit)

            try:
                BillingService.criar_pagamento_pix_ativacao(aluno, fit)
                assert False, 'deveria ter levantado AssinaturaJaAtivaError'
            except AssinaturaJaAtivaError:
                pass

            # Não deve ter mexido em nada -- nem tentado chamar o Asaas.
            db.session.refresh(assinatura)
            assert assinatura.forma_pagamento == 'cartao'
            assert assinatura.gateway_subscription_id == 'sub_cartao_vigente'

    def test_cartao_ativo_plano_diferente_gera_pix_mas_mantem_subscription_ate_confirmar(self, app, monkeypatch):
        """Upgrade/downgrade voluntário saindo do cartão pro Pix: deve
        gerar o Pix normalmente (plano diferente, não é duplicidade),
        mas NÃO pode cancelar a assinatura de cartão ainda -- só quando
        o Pix confirmar de fato (ver TestPixConfirmadoCancelaCartaoAntigo)."""
        monkeypatch.setattr(
            'services.billing_service.requests.put',
            lambda url, **k: _RespostaFake({'id': 'cus_existente'}),
        )
        monkeypatch.setattr(
            'services.billing_service.requests.post',
            lambda url, **k: _RespostaFake({'id': 'pay_pix_novo', 'invoiceUrl': 'https://pix/fake'}),
        )
        chamadas_delete = []
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda url, **k: chamadas_delete.append(url),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            _, pro, premium = _criar_planos_professor()
            aluno, assinatura = self._criar_assinatura_cartao_ativa(pro)

            link = BillingService.criar_pagamento_pix_ativacao(aluno, premium)
            assert link == 'https://pix/fake'

            db.session.refresh(assinatura)
            # Pix só foi GERADO, não pago: plano e forma continuam os de antes.
            assert assinatura.plano_id == pro.id
            assert assinatura.forma_pagamento == 'cartao'
            # Ainda não cancelou -- Pix só foi GERADO, não confirmado.
            assert assinatura.gateway_subscription_id == 'sub_cartao_vigente'
            assert chamadas_delete == []


class TestPixConfirmadoCancelaCartaoAntigo:
    """Quando o Pix gerado numa troca cartão->pix É confirmado, a
    assinatura de cartão antiga (deixada de propósito intacta em
    criar_pagamento_pix_ativacao) tem que ser cancelada nesse momento
    -- senão o cartão continua sendo cobrado todo mês em paralelo ao
    Pix, sem o usuário perceber."""

    def test_webhook_confirmado_cancela_subscription_de_cartao_residual(self, app, monkeypatch):
        chamadas_delete = []

        def _delete_fake(url, **kwargs):
            chamadas_delete.append(url)
            return _RespostaFake({}, status_code=200)

        monkeypatch.setattr('services.billing_service.requests.delete', _delete_fake)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('pix_confirma_cancela_cartao')
            assinatura = Assinatura(
                usuario_id=aluno.id, status='trialing', forma_pagamento='pix',
                gateway_subscription_id='sub_cartao_residual',
                gateway_customer_id='cus_troca',
            )
            db.session.add(assinatura)
            db.session.commit()

            BillingService.processar_webhook({
                'id': 'evt_pix_confirma_troca', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'id': 'pay_pix_confirmado', 'customer': 'cus_troca'},
            })

            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert assinatura.gateway_subscription_id is None
            assert len(chamadas_delete) == 1
            assert 'sub_cartao_residual' in chamadas_delete[0]

    def test_webhook_pix_sem_subscription_residual_nao_chama_delete(self, app, monkeypatch):
        """Confirmação normal de Pix (nunca teve cartão antes) não deve
        tentar cancelar nada -- gateway_subscription_id já é None."""
        chamadas_delete = []
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda url, **k: chamadas_delete.append(url),
        )

        with app.app_context():
            aluno = _criar_usuario('pix_confirma_normal')
            assinatura = Assinatura(
                usuario_id=aluno.id, status='trialing', forma_pagamento='pix',
                gateway_customer_id='cus_normal',
            )
            db.session.add(assinatura)
            db.session.commit()

            BillingService.processar_webhook({
                'id': 'evt_pix_normal', 'event': 'PAYMENT_CONFIRMED',
                'payment': {'id': 'pay_normal', 'customer': 'cus_normal'},
            })

            db.session.refresh(assinatura)
            assert assinatura.status == 'active'
            assert chamadas_delete == []


class TestCancelarAssinaturaPix:
    """Pix é pagamento avulso: o acesso pago até periodo_atual_fim tem
    que sobreviver ao cancelamento, mesmo quando o Asaas não consegue
    informar o nextDueDate (404/vazio) ou nem existe subscription."""

    def _assinatura_pix(self, username, dias_restantes=20, subscription_id=None):
        aluno = _criar_usuario(username)
        assinatura = BillingService.iniciar_trial(aluno)
        assinatura.status = 'active'
        assinatura.forma_pagamento = 'pix'
        assinatura.gateway_subscription_id = subscription_id
        assinatura.periodo_atual_fim = datetime.now(timezone.utc) + timedelta(days=dias_restantes)
        db.session.commit()
        return aluno

    def test_pix_sem_subscription_cancela_mas_mantem_acesso_ate_o_fim_do_periodo(self, app):
        with app.app_context():
            aluno = self._assinatura_pix('cancelar_pix_puro')
            fim = Assinatura.query.filter_by(usuario_id=aluno.id).first().periodo_atual_fim

            BillingService.cancelar_assinatura(aluno)

            a = Assinatura.query.filter_by(usuario_id=aluno.id).first()
            assert a.status == 'active'
            assert a.cancelado_em is not None
            assert Assinatura._aware(a.periodo_atual_fim) == Assinatura._aware(fim)
            assert BillingService.usuario_tem_acesso_premium(aluno) is True

    def test_pix_com_subscription_orfa_nao_depende_do_nextduedate_do_asaas(self, app, monkeypatch):
        """Caso real (usuário 9, 30/09): subscription antiga no banco, GET
        no Asaas sem nextDueDate -- antes revogava o acesso na hora."""
        chamadas = []
        monkeypatch.setattr(
            'services.billing_service.requests.get',
            lambda *a, **k: (chamadas.append('get'), _RespostaFake({}, status_code=404))[1],
        )
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda *a, **k: _RespostaFake({}, status_code=404),
        )
        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = self._assinatura_pix('cancelar_pix_orfa', subscription_id='sub_orfa')

            BillingService.cancelar_assinatura(aluno)

            a = Assinatura.query.filter_by(usuario_id=aluno.id).first()
            assert a.status == 'active'
            assert a.cancelado_em is not None
            assert chamadas == []  # no Pix não precisa perguntar o vencimento ao Asaas
            assert BillingService.usuario_tem_acesso_premium(aluno) is True

    def test_cartao_sem_nextduedate_usa_periodo_ja_gravado_em_vez_de_revogar(self, app, monkeypatch):
        monkeypatch.setattr(
            'services.billing_service.requests.get',
            lambda *a, **k: _RespostaFake({}, status_code=404),
        )
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda *a, **k: _RespostaFake({}, status_code=200),
        )
        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = self._assinatura_pix('cancelar_cartao_fallback', subscription_id='sub_cartao')
            Assinatura.query.filter_by(usuario_id=aluno.id).first().forma_pagamento = 'cartao'
            db.session.commit()

            BillingService.cancelar_assinatura(aluno)

            assert Assinatura.query.filter_by(usuario_id=aluno.id).first().status == 'active'

    def test_pix_sem_periodo_vigente_e_sem_subscription_nao_tem_o_que_cancelar(self, app):
        with app.app_context():
            aluno = self._assinatura_pix('cancelar_pix_vencido', dias_restantes=-1)
            Assinatura.query.filter_by(usuario_id=aluno.id).first().status = 'past_due'
            db.session.commit()
            try:
                BillingService.cancelar_assinatura(aluno)
                assert False, 'deveria ter levantado NadaParaCancelarError'
            except NadaParaCancelarError:
                pass

    def test_cron_nao_abre_carencia_para_pix_com_cancelamento_agendado(self, app):
        with app.app_context():
            aluno = self._assinatura_pix('cancelar_pix_cron', dias_restantes=-1)
            a = Assinatura.query.filter_by(usuario_id=aluno.id).first()
            a.cancelado_em = datetime.now(timezone.utc) - timedelta(days=5)
            db.session.commit()

            assert BillingService.expirar_pix_vencidos() == 0
            assert BillingService.finalizar_cancelamentos_agendados() == 1
            assert Assinatura.query.filter_by(usuario_id=aluno.id).first().status == 'canceled'

    def test_novo_pix_pago_limpa_o_cancelamento_agendado(self, app):
        with app.app_context():
            aluno = self._assinatura_pix('cancelar_pix_repagou')
            a = Assinatura.query.filter_by(usuario_id=aluno.id).first()
            a.cancelado_em = datetime.now(timezone.utc)
            a.gateway_ultimo_pagamento_confirmado_id = 'pay_antigo'
            db.session.commit()

            BillingService._aplicar_evento(a, 'PAYMENT_CONFIRMED', {'id': 'pay_novo'})

            assert a.cancelado_em is None
            assert a.status == 'active'


# ---------------------------------------------------------------------
# Cancelamento de assinatura
# ---------------------------------------------------------------------

class TestCancelarAssinatura:
    @pytest.fixture(autouse=True)
    def _asaas_get_sem_nextduedate(self, monkeypatch):
        """cancelar_assinatura consulta o nextDueDate (GET) antes do DELETE.
        Sem este stub, os testes que só simulavam o DELETE faziam uma
        chamada HTTP REAL ao Asaas (falhando sem rede e instáveis no CI).
        O 404 reproduz "Asaas não informou o vencimento", que é o cenário
        em que o acesso é revogado na hora -- o que estes testes esperam.
        Testes que precisam de outro retorno sobrescrevem o stub."""
        monkeypatch.setattr(
            'services.billing_service.requests.get',
            lambda *a, **k: _RespostaFake({}, status_code=404),
        )

    def test_sem_assinatura_levanta_erro_especifico(self, app):
        with app.app_context():
            aluno = _criar_usuario('cancelar_sem_assinatura')
            db.session.commit()

            try:
                BillingService.cancelar_assinatura(aluno)
                assert False, 'deveria ter levantado NadaParaCancelarError'
            except NadaParaCancelarError:
                pass

    def test_sem_gateway_subscription_id_levanta_erro_especifico(self, app):
        """Trial nunca chegou a virar assinatura de verdade no Asaas --
        não tem nada pra cancelar do lado de lá."""
        with app.app_context():
            aluno = _criar_usuario('cancelar_so_trial')
            BillingService.iniciar_trial(aluno)
            db.session.commit()

            try:
                BillingService.cancelar_assinatura(aluno)
                assert False, 'deveria ter levantado NadaParaCancelarError'
            except NadaParaCancelarError:
                pass

    def test_cancela_com_sucesso_chama_delete_e_atualiza_status(self, app, monkeypatch):
        chamadas = []

        def _fake_delete(url, headers=None, timeout=None):
            chamadas.append(url)
            return _RespostaFake({}, status_code=200)

        monkeypatch.setattr('services.billing_service.requests.delete', _fake_delete)

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('cancelar_com_sucesso')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_pra_cancelar'
            db.session.commit()

            BillingService.cancelar_assinatura(aluno)

            assert chamadas[0].endswith('/subscriptions/sub_pra_cancelar')
            assinatura_atualizada = Assinatura.query.filter_by(usuario_id=aluno.id).first()
            assert assinatura_atualizada.status == 'canceled'
            assert assinatura_atualizada.cancelado_em is not None

    def test_cancelamento_revoga_acesso_premium_imediatamente(self, app, monkeypatch):
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda *a, **k: _RespostaFake({}, status_code=200),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('cancelar_revoga_acesso')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_revoga'
            db.session.commit()

            assert BillingService.usuario_tem_acesso_premium(aluno) is True
            BillingService.cancelar_assinatura(aluno)
            assert BillingService.usuario_tem_acesso_premium(aluno) is False

    def test_404_do_asaas_e_tratado_como_ja_cancelada(self, app, monkeypatch):
        """Se a assinatura já não existe mais no Asaas (ex: uma
        tentativa anterior falhou antes de atualizarmos o banco local),
        trata como sucesso -- o resultado desejado já é realidade."""
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda *a, **k: _RespostaFake({}, status_code=404),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('cancelar_ja_sumiu_no_asaas')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_ja_sumiu'
            db.session.commit()

            BillingService.cancelar_assinatura(aluno)  # não deve levantar exceção

            assinatura_atualizada = Assinatura.query.filter_by(usuario_id=aluno.id).first()
            assert assinatura_atualizada.status == 'canceled'

    def test_erro_real_do_asaas_propaga_e_nao_atualiza_status_local(self, app, monkeypatch):
        """Um 500/erro de verdade do Asaas não deve deixar o banco
        local mentindo que cancelou quando não cancelou."""
        import requests

        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda *a, **k: _RespostaFake({'errors': [{'description': 'erro interno'}]}, status_code=500),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('cancelar_erro_real')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_erro'
            db.session.commit()

            try:
                BillingService.cancelar_assinatura(aluno)
                assert False, 'deveria ter levantado HTTPError'
            except requests.HTTPError:
                pass

            assinatura_atualizada = Assinatura.query.filter_by(usuario_id=aluno.id).first()
            assert assinatura_atualizada.status == 'active'  # não mudou

    def test_cancelamento_com_periodo_pago_notifica_com_a_data(self, app, monkeypatch):
        monkeypatch.setattr(
            'services.billing_service.requests.get',
            lambda *a, **k: _RespostaFake({'nextDueDate': '2026-11-15'}, status_code=200),
        )
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda *a, **k: _RespostaFake({}, status_code=200),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('cancelar_notifica_com_data')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_notifica'
            db.session.commit()

            BillingService.cancelar_assinatura(aluno)

            notificacao = Notificacao.query.filter_by(destinatario_id=aluno.id).first()
            assert notificacao is not None
            assert notificacao.tipo == 'assinatura_cancelada'
            assert '15/11/2026' in notificacao.mensagem
            # bug real: faltava o prefixo /billing do blueprint, e o link
            # da notificação caía em 404 ao clicar.
            assert notificacao.url == '/billing/minha-assinatura'

    def test_cancelamento_sem_confirmar_prazo_notifica_encerramento_imediato(self, app, monkeypatch):
        monkeypatch.setattr(
            'services.billing_service.requests.get',
            lambda *a, **k: _RespostaFake({}, status_code=404),
        )
        monkeypatch.setattr(
            'services.billing_service.requests.delete',
            lambda *a, **k: _RespostaFake({}, status_code=200),
        )

        with app.app_context():
            app.config['ASAAS_API_KEY'] = 'chave-de-teste'
            aluno = _criar_usuario('cancelar_notifica_sem_data')
            assinatura = BillingService.iniciar_trial(aluno)
            assinatura.status = 'active'
            assinatura.gateway_subscription_id = 'sub_notifica_2'
            db.session.commit()

            BillingService.cancelar_assinatura(aluno)

            notificacao = Notificacao.query.filter_by(destinatario_id=aluno.id).first()
            assert notificacao is not None
            assert notificacao.tipo == 'assinatura_cancelada'
            assert 'encerrado' in notificacao.mensagem.lower()


# ---------------------------------------------------------------------
# Notificação de tier desatualizado (professor precisando de upgrade)
# ---------------------------------------------------------------------

class TestNotificarProfessoresTierDesatualizado:
    def test_professor_acima_da_faixa_e_notificado(self, app):
        with app.app_context():
            pro, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('tier_precisa_upgrade', tipo_usuario='professor')
            assinatura = Assinatura(
                usuario_id=professor.id, status='active', plano_id=pro.id,
            )
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 10)  # passa da faixa do Pró (3-9 nesse fixture)
            db.session.commit()

            total = BillingService.notificar_professores_tier_desatualizado()

            assert total == 1
            notificacao = Notificacao.query.filter_by(destinatario_id=professor.id).first()
            assert notificacao is not None
            assert notificacao.tipo == 'tier_desatualizado'
            assert 'Premium' in notificacao.mensagem
            # bug real: faltava o prefixo /billing do blueprint, e o link
            # da notificação caía em 404 ao clicar.
            assert notificacao.url == '/billing/minha-assinatura'
            db.session.refresh(assinatura)
            assert assinatura.tier_desatualizado_notificado_em is not None

    def test_professor_dentro_da_faixa_nao_e_notificado(self, app):
        with app.app_context():
            pro, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('tier_em_dia', tipo_usuario='professor')
            assinatura = Assinatura(usuario_id=professor.id, status='active', plano_id=pro.id)
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 5)  # cabe no Pró
            db.session.commit()

            total = BillingService.notificar_professores_tier_desatualizado()

            assert total == 0
            assert Notificacao.query.filter_by(destinatario_id=professor.id).count() == 0

    def test_professor_com_sobra_de_capacidade_nao_e_notificado(self, app):
        """Premium pagando por mais do que usa -- não é urgente, não notifica."""
        with app.app_context():
            _criar_planos_professor()
            premium = Plano.query.filter_by(codigo='professor_premium').first()
            professor = _criar_usuario('tier_sobra_capacidade', tipo_usuario='professor')
            assinatura = Assinatura(usuario_id=professor.id, status='active', plano_id=premium.id)
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 5)
            db.session.commit()

            total = BillingService.notificar_professores_tier_desatualizado()

            assert total == 0

    def test_dentro_do_cooldown_nao_notifica_de_novo(self, app):
        with app.app_context():
            pro, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('tier_cooldown', tipo_usuario='professor')
            assinatura = Assinatura(
                usuario_id=professor.id, status='active', plano_id=pro.id,
                tier_desatualizado_notificado_em=datetime.now(timezone.utc) - timedelta(days=2),
            )
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 10)
            db.session.commit()

            total = BillingService.notificar_professores_tier_desatualizado()

            assert total == 0

    def test_apos_cooldown_notifica_de_novo(self, app):
        with app.app_context():
            pro, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('tier_pos_cooldown', tipo_usuario='professor')
            assinatura = Assinatura(
                usuario_id=professor.id, status='active', plano_id=pro.id,
                tier_desatualizado_notificado_em=datetime.now(timezone.utc) - timedelta(days=8),
            )
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 10)
            db.session.commit()

            total = BillingService.notificar_professores_tier_desatualizado()

            assert total == 1

    def test_resolvido_limpa_o_cooldown(self, app):
        """Professor que já fez upgrade (ou perdeu alunos) não deve
        ficar com um cooldown velho travando um aviso novo no futuro."""
        with app.app_context():
            pro, premium, _ = _criar_planos_professor()
            professor = _criar_usuario('tier_resolvido', tipo_usuario='professor')
            assinatura = Assinatura(
                usuario_id=professor.id, status='active', plano_id=premium.id,
                tier_desatualizado_notificado_em=datetime.now(timezone.utc),
            )
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 10)  # cabe no Premium
            db.session.commit()

            BillingService.notificar_professores_tier_desatualizado()

            db.session.refresh(assinatura)
            assert assinatura.tier_desatualizado_notificado_em is None

    def test_alunos_dentro_da_faixa_gratis_nunca_notifica(self, app):
        with app.app_context():
            _criar_planos_professor()
            professor = _criar_usuario('tier_faixa_gratis', tipo_usuario='professor')
            assinatura = Assinatura(usuario_id=professor.id, status='trialing')
            db.session.add(assinatura)
            db.session.commit()
            _vincular_alunos(professor, 2)
            db.session.commit()

            total = BillingService.notificar_professores_tier_desatualizado()

            assert total == 0

class TestRenovacaoPixContaDoFimDoPeriodoPago:
    """Pix confirmado com período pago ainda vigente (ex.: troca de plano
    no meio do mês): o mês novo conta do fim desse período, sem perder os
    dias que faltavam. Vencido, estornado ou cancelado: conta de agora."""

    def _assinatura(self, status, dias_ate_fim):
        aluno = _criar_usuario(f'pix_renova_{id(object())}')
        assinatura = Assinatura(
            usuario_id=aluno.id, status=status, forma_pagamento='pix',
            gateway_customer_id='cus_renova', gateway_ultimo_pagamento_confirmado_id='pay_antigo',
            periodo_atual_fim=datetime.now(timezone.utc) + timedelta(days=dias_ate_fim),
        )
        db.session.add(assinatura)
        db.session.commit()
        return assinatura

    def _confirmar(self, assinatura, payment_id):
        BillingService.processar_webhook({
            'id': f'evt_{payment_id}', 'event': 'PAYMENT_CONFIRMED',
            'payment': {'id': payment_id, 'billingType': 'PIX', 'externalReference': str(assinatura.id)},
        })
        db.session.refresh(assinatura)
        return Assinatura._aware(assinatura.periodo_atual_fim)

    def test_periodo_vigente_estende_a_partir_do_fim(self, app):
        from services.billing_service import _proximo_vencimento_mensal
        with app.app_context():
            assinatura = self._assinatura('active', 10)
            fim_antigo = Assinatura._aware(assinatura.periodo_atual_fim)
            novo_fim = self._confirmar(assinatura, 'pay_renova_1')
            assert novo_fim == _proximo_vencimento_mensal(fim_antigo)
            assert assinatura.status == 'active'

    def test_periodo_vencido_conta_de_agora(self, app):
        with app.app_context():
            assinatura = self._assinatura('past_due', -5)
            antes = datetime.now(timezone.utc)
            novo_fim = self._confirmar(assinatura, 'pay_renova_2')
            assert antes + timedelta(days=27) < novo_fim < antes + timedelta(days=32)

    def test_estornado_com_fim_no_futuro_nao_ganha_os_dias(self, app):
        """Estorno deixa status 'canceled' com o periodo_atual_fim antigo:
        pagar de novo conta de agora, não do fim do período estornado."""
        with app.app_context():
            assinatura = self._assinatura('canceled', 20)
            antes = datetime.now(timezone.utc)
            novo_fim = self._confirmar(assinatura, 'pay_renova_3')
            assert novo_fim < antes + timedelta(days=32)

    def test_reenvio_do_mesmo_pagamento_nao_estende_de_novo(self, app):
        with app.app_context():
            assinatura = self._assinatura('active', 10)
            primeiro = self._confirmar(assinatura, 'pay_renova_4')
            BillingService.processar_webhook({
                'id': 'evt_pay_renova_4_received', 'event': 'PAYMENT_RECEIVED',
                'payment': {'id': 'pay_renova_4', 'billingType': 'PIX', 'externalReference': str(assinatura.id)},
            })
            db.session.refresh(assinatura)
            assert Assinatura._aware(assinatura.periodo_atual_fim) == primeiro
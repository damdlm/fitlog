"""Reconciliação da cobrança com o Asaas depois de restaurar um backup
(services/reconciliacao_asaas_service.py e `flask billing-reconciliar`).

A API do Asaas é simulada por um fake de requests.get/post/delete que responde
por URL: listagem de cobranças (paginada), consulta de uma cobrança, notas
fiscais por cobrança e assinaturas de cartão."""
from datetime import date, datetime, timedelta, timezone

import pytest

import services.billing_service as billing
from models import db, Assinatura, EventoWebhookAsaas, PagamentoRecebido, Plano, User
from services.billing_service import BillingService
from services.reconciliacao_asaas_service import (
    AsaasIndisponivelError, ReconciliacaoAsaasService, _data_do_pagamento, _momento,
)
from utils.format_utils import FUSO_BRASIL

AGORA = datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc)   # 15:00 em Brasília
DESDE = date(2026, 12, 16)


class _Resp:
    def __init__(self, status_code=200, corpo=None):
        self.status_code = status_code
        self._corpo = corpo
        self.text = ''

    def json(self):
        if self._corpo is None:
            raise ValueError('sem json')
        return self._corpo


class AsaasFalso:
    """Estado mínimo de uma conta Asaas: cobranças, notas e assinaturas."""

    def __init__(self):
        self.pagamentos = {}        # id -> dict
        self.notas = {}             # payment_id -> [status, ...]
        self.assinaturas = {}       # sub_id -> dict
        self.falhar = set()         # trechos de URL que respondem 500
        self.posts, self.deletes, self.gets = [], [], []
        self.por_pagina = 2

    def pagamento(self, pid, **campos):
        p = {'id': pid, 'status': 'RECEIVED', 'billingType': 'PIX', 'value': 5.99,
             'dateCreated': '2026-12-16', 'paymentDate': '2026-12-16'}
        p.update(campos)
        self.pagamentos[pid] = p
        return p

    def get(self, url, params=None, headers=None, timeout=None):
        self.gets.append((url, params))
        if any(f in url for f in self.falhar):
            return _Resp(500, {})
        caminho = url.split('/v3', 1)[-1]
        if caminho == '/payments':
            itens = [p for p in self.pagamentos.values()
                     if p['dateCreated'] >= (params or {}).get('dateCreated[ge]', '')]
            offset = int((params or {}).get('offset', 0))
            pagina = itens[offset:offset + self.por_pagina]
            return _Resp(200, {'data': pagina, 'hasMore': offset + self.por_pagina < len(itens)})
        if caminho.startswith('/payments/'):
            p = self.pagamentos.get(caminho.rsplit('/', 1)[-1])
            return _Resp(200, dict(p)) if p else _Resp(404, {})
        if caminho == '/invoices':
            pid = (params or {}).get('payment')
            return _Resp(200, {'data': [{'status': s} for s in self.notas.get(pid, [])]})
        if caminho.startswith('/subscriptions/'):
            sub = self.assinaturas.get(caminho.rsplit('/', 1)[-1])
            return _Resp(200, dict(sub)) if sub else _Resp(404, {})
        raise AssertionError(f'URL inesperada: {url}')

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append((url, json))
        return _Resp(200, {'id': 'inv_novo', 'status': 'SCHEDULED'})

    def delete(self, url, headers=None, timeout=None):
        self.deletes.append(url)
        return _Resp(200, {'deleted': True})


@pytest.fixture
def asaas(app, monkeypatch):
    app.config['ASAAS_API_KEY'] = 'chave-de-teste'
    app.config['ASAAS_WEBHOOK_VERIFICAR_API'] = True
    falso = AsaasFalso()
    monkeypatch.setattr(billing.requests, 'get', falso.get)
    monkeypatch.setattr(billing.requests, 'post', falso.post)
    monkeypatch.setattr(billing.requests, 'delete', falso.delete)
    return falso


def _plano():
    p = Plano.query.filter_by(codigo='aluno_rc').first()
    if p is None:
        p = Plano(codigo='aluno_rc', nome='Plano RC', tipo_usuario='aluno', preco_centavos=599, ativo=True)
        db.session.add(p)
        db.session.flush()
    return p


def _assinatura(nome, **campos):
    user = User(username=nome, email=f'{nome}@teste.com', tipo_usuario='aluno')
    user.set_password('SenhaForte123!')
    db.session.add(user)
    db.session.flush()
    campos.setdefault('gateway_customer_id', f'cus_{nome}')
    a = Assinatura(usuario_id=user.id, plano_id=_plano().id, **campos)
    db.session.add(a)
    db.session.commit()
    return a


def _vencida(nome):
    return _assinatura(nome, status='past_due', forma_pagamento='pix',
                       periodo_atual_fim=AGORA - timedelta(days=3),
                       carencia_termina_em=AGORA + timedelta(days=2))


def _reconciliar(executar=True, desde=DESDE):
    return ReconciliacaoAsaasService.reconciliar(desde, executar=executar, agora=AGORA)


# ------------------------------------------------------------------ datas
class TestDatas:
    def test_usa_a_primeira_data_disponivel(self):
        assert _data_do_pagamento({'confirmedDate': '2026-12-15', 'paymentDate': '2026-12-17'}) == date(2026, 12, 15)
        assert _data_do_pagamento({'paymentDate': '2026-12-17'}) == date(2026, 12, 17)
        assert _data_do_pagamento({'clientPaymentDate': '2026-12-18T10:00:00'}) == date(2026, 12, 18)
        assert _data_do_pagamento({'paymentDate': 'lixo'}) is None
        assert _data_do_pagamento({}) is None

    def test_momento_e_meio_dia_de_brasilia_e_nunca_depois_de_agora(self):
        assert _momento(date(2026, 12, 10), AGORA) == datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
        cedo = datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)   # 08:00 em Brasília
        assert _momento(date(2026, 12, 16), cedo) == cedo


# ------------------------------------------------------- pagamentos perdidos
class TestPagamentosConfirmados:
    def test_simulacao_lista_e_nao_muda_nada(self, asaas):
        a = _vencida('sim')
        asaas.pagamento('pay_sim', customer='cus_sim')
        rel = _reconciliar(executar=False)
        assert [c[0] for c in rel.confirmados] == ['pay_sim']
        db.session.refresh(a)
        assert a.status == 'past_due'
        assert PagamentoRecebido.query.count() == 0
        assert EventoWebhookAsaas.query.count() == 0
        assert asaas.posts == []

    def test_aplica_pix_perdido_contando_da_data_do_pagamento(self, asaas):
        a = _vencida('pix')
        asaas.pagamento('pay_pix', customer='cus_pix', paymentDate='2026-12-14', dateCreated='2026-12-14')
        rel = _reconciliar(desde=date(2026, 12, 14))
        assert [c[0] for c in rel.confirmados] == ['pay_pix'] and rel.erros == []
        db.session.refresh(a)
        assert a.status == 'active'
        # vencida: o mês novo conta da data do pagamento (14/12), não de hoje (16/12)
        assert a.periodo_atual_fim.astimezone(FUSO_BRASIL).date() == date(2027, 1, 14)
        assert a.gateway_ultimo_pagamento_confirmado_id == 'pay_pix'
        assert PagamentoRecebido.query.filter_by(gateway_payment_id='pay_pix').count() == 1
        assert EventoWebhookAsaas.query.filter_by(event_id='reconc:pay_pix:PAYMENT_RECEIVED').count() == 1
        # nota fiscal agendada com a competência do dia do pagamento
        notas = [j for u, j in asaas.posts if u.endswith('/invoices')]
        assert len(notas) == 1 and notas[0]['payment'] == 'pay_pix'
        assert notas[0]['effectiveDate'] == '2026-12-14'

    def test_cartao_confirmado_usa_evento_confirmed(self, asaas):
        a = _assinatura('cartao', status='past_due', forma_pagamento='cartao', gateway_subscription_id='sub_c',
                        carencia_termina_em=AGORA + timedelta(days=2))
        asaas.pagamento('pay_c', customer='cus_cartao', subscription='sub_c', billingType='CREDIT_CARD',
                        status='CONFIRMED', paymentDate=None, confirmedDate='2026-12-16')
        asaas.assinaturas['sub_c'] = {'id': 'sub_c', 'status': 'ACTIVE'}
        _reconciliar()
        db.session.refresh(a)
        assert a.status == 'active'
        assert EventoWebhookAsaas.query.filter_by(event_id='reconc:pay_c:PAYMENT_CONFIRMED').count() == 1

    def test_rodar_de_novo_nao_aplica_duas_vezes(self, asaas):
        a = _vencida('duas')
        asaas.pagamento('pay_d', customer='cus_duas')
        _reconciliar()
        db.session.refresh(a)
        fim = a.periodo_atual_fim
        rel = _reconciliar()
        db.session.refresh(a)
        assert rel.confirmados == [] and rel.ja_registrados == 1
        assert a.periodo_atual_fim == fim
        assert PagamentoRecebido.query.count() == 1
        assert len([u for u, _ in asaas.posts if u.endswith('/invoices')]) == 1

    def test_pagamento_ja_no_banco_e_so_contado(self, asaas):
        a = _assinatura('ok', status='active', forma_pagamento='pix')
        db.session.add(PagamentoRecebido(usuario_id=a.usuario_id, gateway_payment_id='pay_ok',
                                         forma_pagamento='pix', valor_bruto_centavos=599))
        db.session.commit()
        asaas.pagamento('pay_ok', customer='cus_ok')
        rel = _reconciliar()
        assert rel.ja_registrados == 1 and rel.confirmados == []
        assert EventoWebhookAsaas.query.count() == 0

    def test_filtra_data_status_e_pagina(self, asaas):
        _vencida('filtro')
        asaas.pagamento('pay_antigo', customer='cus_filtro', paymentDate='2026-12-10', dateCreated='2026-12-10')
        asaas.pagamento('pay_pendente', customer='cus_filtro', status='PENDING', paymentDate=None)
        asaas.pagamento('pay_estornado', customer='cus_filtro', status='REFUNDED')
        asaas.pagamento('pay_1', customer='cus_filtro')
        asaas.pagamento('pay_2', customer='cus_filtro', billingType='CREDIT_CARD', status='CONFIRMED',
                        paymentDate=None, confirmedDate='2026-12-16')
        rel = _reconciliar(executar=False)
        assert sorted(c[0] for c in rel.confirmados) == ['pay_1', 'pay_2']
        assert rel.pagamentos_no_asaas == 2
        # 5 cobranças em páginas de 2 -> 3 chamadas à listagem
        assert len([g for g in asaas.gets if g[0].endswith('/payments')]) == 3
        # busca começa antes da data pedida (cartão é criado dias antes de pagar)
        assert asaas.gets[0][1]['dateCreated[ge]'] < DESDE.isoformat()

    def test_cliente_sem_assinatura_vai_para_conferir_a_mao(self, asaas):
        asaas.pagamento('pay_orfao', customer='cus_desconhecido', value=12.0)
        rel = _reconciliar()
        assert rel.orfaos == [('pay_orfao', 'cus_desconhecido', 12.0, DESDE)]
        assert rel.confirmados == []
        assert EventoWebhookAsaas.query.count() == 0 and PagamentoRecebido.query.count() == 0

    def test_erro_em_um_pagamento_nao_impede_os_outros(self, asaas, monkeypatch):
        _vencida('err1')
        b = _vencida('err2')
        asaas.pagamento('pay_quebra', customer='cus_err1')
        asaas.pagamento('pay_bom', customer='cus_err2')
        original = BillingService.processar_webhook

        def processar(payload, agora=None):
            if payload['payment']['id'] == 'pay_quebra':
                raise RuntimeError('falhou')
            return original(payload, agora=agora)
        monkeypatch.setattr(BillingService, 'processar_webhook', staticmethod(processar))
        rel = _reconciliar()
        assert [e[0] for e in rel.erros] == ['pay_quebra']
        assert [c[0] for c in rel.confirmados] == ['pay_bom']
        db.session.refresh(b)
        assert b.status == 'active'

    def test_asaas_fora_do_ar_para_sem_mudar_nada(self, asaas):
        a = _vencida('fora')
        asaas.pagamento('pay_f', customer='cus_fora')
        asaas.falhar.add('/payments')
        with pytest.raises(AsaasIndisponivelError):
            _reconciliar()
        db.session.refresh(a)
        assert a.status == 'past_due' and PagamentoRecebido.query.count() == 0


# --------------------------------------------------------------- nota fiscal
class TestNotaFiscal:
    def test_nao_duplica_nota_que_ja_existe(self, asaas):
        _vencida('nf1')
        asaas.pagamento('pay_nf1', customer='cus_nf1')
        asaas.notas['pay_nf1'] = ['AUTHORIZED']
        rel = _reconciliar()
        assert [u for u, _ in asaas.posts if u.endswith('/invoices')] == []
        assert rel.nfse_puladas == [('pay_nf1', 'já tem nota no Asaas')]
        assert PagamentoRecebido.query.count() == 1   # o pagamento é registrado mesmo assim

    def test_nota_cancelada_nao_conta_e_agenda_de_novo(self, asaas):
        _vencida('nf2')
        asaas.pagamento('pay_nf2', customer='cus_nf2')
        asaas.notas['pay_nf2'] = ['CANCELED']
        rel = _reconciliar()
        assert len([u for u, _ in asaas.posts if u.endswith('/invoices')]) == 1
        assert rel.nfse_puladas == []

    def test_sem_conseguir_consultar_notas_nao_agenda(self, asaas):
        _vencida('nf3')
        asaas.pagamento('pay_nf3', customer='cus_nf3')
        asaas.falhar.add('/invoices')
        rel = _reconciliar()
        assert [u for u, _ in asaas.posts if u.endswith('/invoices')] == []
        assert rel.nfse_puladas == [('pay_nf3', 'não deu para consultar as notas no Asaas')]

    def test_webhook_normal_continua_agendando_sem_consultar(self, asaas):
        _vencida('nf4')
        asaas.pagamento('pay_nf4', customer='cus_nf4')
        BillingService.processar_webhook(
            {'id': 'evt_normal', 'event': 'PAYMENT_RECEIVED', 'payment': dict(asaas.pagamentos['pay_nf4'])})
        assert not any(u.endswith('/invoices') for u, _ in asaas.gets)
        assert len([u for u, _ in asaas.posts if u.endswith('/invoices')]) == 1


# ------------------------------------------------------ estornos e assinaturas
class TestEstornos:
    @pytest.mark.parametrize('status_asaas, evento', [
        ('REFUNDED', 'PAYMENT_REFUNDED'),
        ('CHARGEBACK_REQUESTED', 'PAYMENT_CHARGEBACK_REQUESTED'),
        ('CHARGEBACK_DISPUTE', 'PAYMENT_CHARGEBACK_REQUESTED'),
    ])
    def test_estorno_do_pagamento_que_liberou_corta_o_acesso(self, asaas, status_asaas, evento):
        a = _assinatura('est', status='active', forma_pagamento='pix',
                        periodo_atual_fim=AGORA + timedelta(days=20),
                        gateway_ultimo_pagamento_confirmado_id='pay_est')
        asaas.pagamento('pay_est', customer='cus_est', status=status_asaas, paymentDate='2026-12-01',
                        dateCreated='2026-12-01')
        rel = _reconciliar()
        assert rel.estornos == [('pay_est', a.id, evento)]
        db.session.refresh(a)
        assert a.status == 'canceled'
        # rodar de novo não reaplica
        assert _reconciliar().estornos == []

    def test_pagamento_apagado(self, asaas):
        a = _assinatura('apag', status='active', forma_pagamento='pix',
                        gateway_ultimo_pagamento_confirmado_id='pay_apag')
        asaas.pagamento('pay_apag', customer='cus_apag', deleted=True, dateCreated='2026-11-01')
        rel = _reconciliar()
        assert rel.estornos == [('pay_apag', a.id, 'PAYMENT_DELETED')]

    def test_simulacao_de_estorno_nao_muda_nada(self, asaas):
        a = _assinatura('estsim', status='active', forma_pagamento='pix',
                        gateway_ultimo_pagamento_confirmado_id='pay_es')
        asaas.pagamento('pay_es', customer='cus_estsim', status='REFUNDED', dateCreated='2026-11-01')
        rel = _reconciliar(executar=False)
        assert len(rel.estornos) == 1
        db.session.refresh(a)
        assert a.status == 'active'

    def test_pagamento_em_dia_ou_inexistente_nao_mexe(self, asaas):
        a = _assinatura('emdia', status='active', forma_pagamento='pix',
                        gateway_ultimo_pagamento_confirmado_id='pay_emdia')
        b = _assinatura('sumiu', status='active', forma_pagamento='pix',
                        gateway_ultimo_pagamento_confirmado_id='pay_sumiu')
        asaas.pagamento('pay_emdia', customer='cus_emdia', dateCreated='2026-11-01')
        rel = _reconciliar()
        assert rel.estornos == []
        db.session.refresh(a)
        db.session.refresh(b)
        assert a.status == b.status == 'active'

    def test_assinatura_de_cartao_apagada_so_e_listada(self, asaas):
        a = _assinatura('subdel', status='active', forma_pagamento='cartao', gateway_subscription_id='sub_del')
        _assinatura('subok', status='active', forma_pagamento='cartao', gateway_subscription_id='sub_ok')
        asaas.assinaturas['sub_del'] = {'id': 'sub_del', 'deleted': True}
        asaas.assinaturas['sub_ok'] = {'id': 'sub_ok', 'status': 'ACTIVE'}
        rel = _reconciliar()
        assert rel.assinaturas_apagadas == [(a.id, 'sub_del')]
        db.session.refresh(a)
        assert a.status == 'active'


# ----------------------------------------------------------------- comando
def _invoke(app, *args):
    return app.test_cli_runner().invoke(args=['billing-reconciliar', *args])


class TestComando:
    def test_esta_registrado(self, app):
        assert 'billing-reconciliar' in app.cli.commands

    def test_simulacao_imprime_e_sai_com_zero(self, app, asaas):
        _vencida('cli')
        asaas.pagamento('pay_cli', customer='cus_cli', paymentDate=date.today().isoformat(),
                        dateCreated=date.today().isoformat())
        asaas.pagamento('pay_cli_orfao', customer='cus_x', paymentDate=date.today().isoformat(),
                        dateCreated=date.today().isoformat())
        r = _invoke(app, '--desde', date.today().isoformat())
        assert r.exit_code == 0, r.output
        assert '[dry-run]' in r.output and 'pay_cli' in r.output
        assert 'CONFERIR À MÃO' in r.output and 'pay_cli_orfao' in r.output
        assert 'Use --executar' in r.output
        assert PagamentoRecebido.query.count() == 0

    def test_executar_aplica(self, app, asaas):
        a = _vencida('cliexe')
        asaas.pagamento('pay_cx', customer='cus_cliexe', paymentDate=date.today().isoformat(),
                        dateCreated=date.today().isoformat())
        r = _invoke(app, '--desde', date.today().isoformat(), '--executar')
        assert r.exit_code == 0, r.output
        assert 'Pagamentos aplicado(s): 1' in r.output
        db.session.refresh(a)
        assert a.status == 'active'

    @pytest.mark.parametrize('dias', [-1, 91])
    def test_data_fora_do_intervalo(self, app, asaas, dias):
        # o comando confere o limite em UTC
        r = _invoke(app, '--desde', (datetime.now(timezone.utc).date() - timedelta(days=dias)).isoformat())
        assert r.exit_code == 2

    def test_asaas_fora_do_ar_sai_com_1(self, app, asaas):
        asaas.falhar.add('/payments')
        r = _invoke(app, '--desde', date.today().isoformat())
        assert r.exit_code == 1 and 'Nada foi alterado' in r.output

    def test_erro_em_pagamento_sai_com_1(self, app, asaas, monkeypatch):
        _vencida('clierr')
        asaas.pagamento('pay_ce', customer='cus_clierr', paymentDate=date.today().isoformat(),
                        dateCreated=date.today().isoformat())

        def quebrar(payload, agora=None):
            raise RuntimeError('boom')
        monkeypatch.setattr(BillingService, 'processar_webhook', staticmethod(quebrar))
        r = _invoke(app, '--desde', date.today().isoformat(), '--executar')
        assert r.exit_code == 1 and 'ERRO no pagamento pay_ce' in r.output


# ------------------------------------------------- respostas ruins do Asaas
class TestAsaasRespondendoMal:
    def test_resposta_que_nao_e_json_para_sem_mudar_nada(self, asaas, monkeypatch):
        a = _vencida('naojson')
        monkeypatch.setattr(billing.requests, 'get', lambda *a, **k: _Resp(200, None))
        with pytest.raises(AsaasIndisponivelError, match='não é JSON'):
            _reconciliar()
        db.session.refresh(a)
        assert a.status == 'past_due' and PagamentoRecebido.query.count() == 0

    def test_queda_de_rede_para_sem_mudar_nada(self, asaas, monkeypatch):
        _vencida('rede')

        def cair(*a, **k):
            raise billing.requests.ConnectionError('sem rede')
        monkeypatch.setattr(billing.requests, 'get', cair)
        with pytest.raises(AsaasIndisponivelError, match='sem rede'):
            _reconciliar()
        assert PagamentoRecebido.query.count() == 0

    def test_falha_ao_aplicar_estorno_vai_para_erros_e_nao_para_estornos(self, asaas, monkeypatch):
        a = _assinatura('esterr', status='active', forma_pagamento='pix',
                        periodo_atual_fim=AGORA + timedelta(days=20),
                        gateway_ultimo_pagamento_confirmado_id='pay_esterr')
        asaas.pagamento('pay_esterr', customer='cus_esterr', status='REFUNDED', dateCreated='2026-11-01')

        def quebrar(payload, agora=None):
            raise RuntimeError('banco caiu')
        monkeypatch.setattr(BillingService, 'processar_webhook', staticmethod(quebrar))
        rel = _reconciliar()
        assert rel.estornos == [] and [e[0] for e in rel.erros] == ['pay_esterr']
        db.session.refresh(a)
        assert a.status == 'active'

    def test_estorno_que_o_app_ignorou_nao_e_reaplicado(self, asaas):
        """Marca de reconciliação já gravada para o estorno: não reaplica."""
        _assinatura('estmarc', status='active', forma_pagamento='pix',
                    periodo_atual_fim=AGORA + timedelta(days=20),
                    gateway_ultimo_pagamento_confirmado_id='pay_estmarc')
        asaas.pagamento('pay_estmarc', customer='cus_estmarc', status='REFUNDED', dateCreated='2026-11-01')
        db.session.add(EventoWebhookAsaas(event_id='reconc:pay_estmarc:PAYMENT_REFUNDED', tipo_evento='PAYMENT_REFUNDED'))
        db.session.commit()
        assert _reconciliar().estornos == []


# ------------------------------------- ids de assinatura reaproveitados
class TestReferenciaDeOutraPessoa:
    """Depois de restaurar um backup os ids de assinatura voltam a ser usados:
    o Pix perdido de alguém traz "<id>:plano:<plano>" de uma assinatura que, no
    banco restaurado, é de OUTRA pessoa (cadastrada depois da restauração).
    Achado no teste contra o sandbox real (17/12/2026)."""

    def test_dono_perdido_vai_para_conferir_e_nao_toca_na_outra_pessoa(self, asaas):
        outra = _assinatura('outra', status='trialing')
        asaas.pagamento('pay_perdido', customer='cus_quem_pagou', externalReference=f'{outra.id}:plano:{_plano().id}')
        for executar in (False, True):
            rel = _reconciliar(executar=executar)
            assert rel.confirmados == [] and rel.nao_aplicados == []
            assert [o[0] for o in rel.orfaos] == ['pay_perdido']
        db.session.refresh(outra)
        assert outra.status == 'trialing' and PagamentoRecebido.query.count() == 0

    def test_dono_ainda_no_banco_recebe_o_pagamento(self, asaas):
        outra = _assinatura('outra2', status='trialing')
        dona = _vencida('dona')
        asaas.pagamento('pay_da_dona', customer='cus_dona', externalReference=f'{outra.id}:plano:{_plano().id}')
        rel = _reconciliar()
        assert rel.confirmados and rel.confirmados[0][:2] == ('pay_da_dona', dona.id)
        db.session.refresh(dona)
        db.session.refresh(outra)
        assert dona.status == 'active' and outra.status == 'trialing'

    def test_o_que_o_app_nao_aplicou_nao_aparece_como_recuperado(self, app, asaas, monkeypatch):
        a = _vencida('ignorado')
        asaas.pagamento('pay_ignorado', customer='cus_ignorado', paymentDate=date.today().isoformat(),
                        dateCreated=date.today().isoformat())
        monkeypatch.setattr(BillingService, 'processar_webhook', staticmethod(lambda payload, agora=None: True))
        r = _invoke(app, '--desde', date.today().isoformat(), '--executar')
        assert 'Pagamentos aplicado(s): 0' in r.output
        assert 'pay_ignorado: o app não aplicou' in r.output
        rel = _reconciliar()
        assert rel.confirmados == [] and rel.nao_aplicados == [('pay_ignorado', a.id)]

"""Troca de IA perto do limite grátis, teto em dólar, fotos e consumo."""
from datetime import datetime, timedelta, timezone

import pytest

from extensions import cache
from models import db, ConfiguracaoApp, FitBotChamada, FitBotMensagem, Notificacao, User
from services import fitbot_service as svc
from services.fitbot_limite_service import FitBotLimiteService, _normalizar_teto_usd
from services.fitbot_rota_service import FitBotRotaService as Rota
from services.fitbot_service import FitBotService

AGORA = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)


class _Resp:
    def __init__(self, status=200, corpo=None, headers=None, text=''):
        self.status_code, self._corpo, self.headers, self.text = status, corpo or {}, headers or {}, text

    def json(self):
        return self._corpo


@pytest.fixture(autouse=True)
def _limpo(app, monkeypatch):
    monkeypatch.delenv('FITBOT_LIMITES_GRATIS_JSON', raising=False)
    cache.clear()
    app.config.update(GROQ_API_KEY='g', GEMINI_API_KEY='m', OPENAI_API_KEY='o')
    yield
    cache.clear()


def _usuario(nome, admin=False):
    u = User(username=nome, email=f'{nome}@teste.com', tipo_usuario='aluno', is_admin=admin)
    u.set_password('SenhaForte123!')
    db.session.add(u)
    db.session.commit()
    return u


def _chamadas(provedor, n, quando=None, entrada=0, saida=0, user=None, motivo=None):
    for _ in range(n):
        db.session.add(FitBotChamada(provedor=provedor, sucesso=motivo is None, duracao_ms=1, tokens_entrada=entrada,
                                     tokens_saida=saida, criado_em=quando or datetime.now(timezone.utc),
                                     motivo_falha=motivo, user_id=user.id if user else None))
    db.session.commit()


HA_1H = timedelta(hours=1)


class TestOrdemDasIAs:
    def test_com_folga_texto_no_groq_e_foto_no_gemini(self, app):
        assert Rota.ordem('texto') == ['groq', 'gemini', 'openai_reserva']
        assert Rota.ordem('imagem') == ['gemini', 'openai_reserva']

    @pytest.mark.parametrize('feitas, ordem', [
        (89, ['groq', 'gemini', 'openai_reserva']),
        (90, ['gemini', 'groq', 'openai_reserva']),     # 90%: troca antes de estourar
        (100, ['gemini', 'openai_reserva', 'groq']),    # acabou: só como último recurso
    ])
    def test_perguntas_do_dia_no_groq(self, app, feitas, ordem):
        _chamadas('groq', feitas, datetime.now(timezone.utc) - HA_1H)
        assert Rota.ordem('texto') == ordem

    def test_tokens_do_dia_tambem_contam(self, app):
        _chamadas('groq', 10, datetime.now(timezone.utc) - HA_1H, entrada=17_000, saida=1_500)
        assert Rota.ordem('texto')[0] == 'gemini'

    def test_tokens_do_minuto_contam_a_pergunta_que_vai_entrar(self, app):
        _chamadas('groq', 1, entrada=4_000, saida=500)
        assert Rota.ordem('texto', caracteres=3_000)[0] == 'groq'
        assert Rota.ordem('texto', caracteres=10_000)[0] == 'gemini'

    def test_pergunta_que_nunca_caberia_no_groq_nem_passa_por_ele(self, app):
        assert Rota.ordem('texto', caracteres=20_000)[0] == 'groq'
        assert Rota.ordem('texto', caracteres=26_000) == ['gemini', 'openai_reserva', 'groq']   # > 8 mil tokens

    def test_uso_de_ontem_e_recusas_429_nao_contam(self, app):
        agora = datetime.now(timezone.utc)
        _chamadas('groq', 100, agora - timedelta(hours=25))
        _chamadas('groq', 100, agora - HA_1H, motivo='rate limit (429)')
        assert Rota.ordem('texto')[0] == 'groq'

    def test_dia_do_gemini_vira_a_meia_noite_da_california(self, app):
        # 27/12 08:00 UTC = 00:00 em Los Angeles
        _chamadas('gemini', 5, datetime(2026, 12, 27, 7, 59, tzinfo=timezone.utc))
        _chamadas('gemini', 3, datetime(2026, 12, 27, 8, 1, tzinfo=timezone.utc))
        assert Rota.situacao('gemini', agora=AGORA)['usado']['rpd'] == 3

    def test_ia_sem_chave_fica_de_fora(self, app):
        app.config['GEMINI_API_KEY'] = None
        assert Rota.ordem('texto') == ['groq', 'openai_reserva']

    def test_conta_paga_no_groq_deixa_de_ter_cota_gratis(self, app):
        _chamadas('groq', 150, datetime.now(timezone.utc) - HA_1H)
        Rota.anotar_cota_real('groq', _Resp(headers={
            'x-ratelimit-limit-requests': '500000', 'x-ratelimit-limit-tokens': '250000'}))
        assert Rota.ordem('texto')[0] == 'groq'

    def test_limites_pelo_ambiente(self, app, monkeypatch):
        monkeypatch.setenv('FITBOT_LIMITES_GRATIS_JSON', '{"groq": {"rpd": 2}, "gemini": null}')
        _chamadas('groq', 2, datetime.now(timezone.utc) - HA_1H)
        assert Rota.ordem('texto') == ['gemini', 'openai_reserva', 'groq']
        # o que está no ambiente vale mais que o cabeçalho do Groq
        Rota.anotar_cota_real('groq', _Resp(headers={
            'x-ratelimit-limit-requests': '500000', 'x-ratelimit-limit-tokens': '250000'}))
        assert Rota.limites('groq') == {'rpd': 2}
        cache.clear()
        monkeypatch.setenv('FITBOT_LIMITES_GRATIS_JSON', 'quebrado')
        assert Rota.limites('groq')['rpd'] == 100


class TestPausa:
    def test_respeita_o_prazo_pedido(self, app):
        Rota.pausar('groq', _Resp(429, headers={'retry-after': '120'}))
        s = Rota.situacao('groq')
        assert s['estado'] == 'pausada'
        assert 100 < (s['pausada_ate'] - datetime.now(timezone.utc)).total_seconds() <= 120
        assert Rota.situacao('groq', agora=datetime.now(timezone.utc) + timedelta(seconds=130))['estado'] == 'livre'
        assert 'groq' not in Rota.ordem('texto')

    def test_cota_diaria_do_gemini_pausa_ate_a_virada(self, app):
        Rota.pausar('gemini', _Resp(429, text='quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier'), agora=AGORA)
        assert Rota._pausada_ate('gemini', AGORA) == datetime(2026, 12, 28, 8, 0, tzinfo=timezone.utc)


class TestConversa:
    def test_perto_do_limite_o_gemini_responde_o_texto(self, app, monkeypatch):
        _chamadas('groq', 95, datetime.now(timezone.utc) - HA_1H)
        pedidos = []

        def post(url, **kw):
            pedidos.append((url, kw['json']))
            return _Resp(corpo={'candidates': [{'content': {'parts': [{'text': 'Oi do Gemini'}]}}],
                                'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 20,
                                                  'thoughtsTokenCount': 30}})
        monkeypatch.setattr(svc._SESSION, 'post', post)
        r = FitBotService._responder_com_texto('qual o melhor descanso?', [{'papel': 'usuario', 'texto': 'oi'}])
        assert r == {'ok': True, 'resposta': 'Oi do Gemini', 'modo': 'texto'}
        (url, corpo), = pedidos
        assert 'generativelanguage' in url
        assert svc.SYSTEM_INSTRUCTION_TEXTO in corpo['system_instruction']['parts'][0]['text']
        # o que veio do cliente nunca vai como instrução
        partes = [p['text'] for p in corpo['contents'][0]['parts']]
        assert partes[-1] == 'qual o melhor descanso?' and 'não confiável' in partes[0]
        c = FitBotChamada.query.filter_by(provedor='gemini').one()
        assert (c.tokens_entrada, c.tokens_saida) == (100, 50)   # raciocínio é cobrado

    def test_todas_no_limite_mostra_o_aviso_de_limite(self, app, monkeypatch):
        app.config['OPENAI_API_KEY'] = None
        monkeypatch.setattr(svc._SESSION, 'post', lambda url, **kw: _Resp(429))
        r = FitBotService._responder_com_texto('oi', [])
        assert r == {'ok': False, 'resposta': svc.MENSAGEM_LIMITE_ATINGIDO, 'modo': 'texto'}
        # agora todas pausadas: nem chama ninguém
        monkeypatch.setattr(svc._SESSION, 'post', lambda url, **kw: pytest.fail('não devia chamar'))
        r = FitBotService._responder_com_texto('oi', [])
        assert r == {'ok': False, 'resposta': svc.MENSAGEM_LIMITE_ATINGIDO, 'modo': 'texto'}   # não "não configurado"

    def test_sem_chave_nenhuma_avisa_que_falta_configurar(self, app):
        app.config.update(GROQ_API_KEY=None, GEMINI_API_KEY=None, OPENAI_API_KEY=None)
        assert FitBotService._responder_com_texto('oi', [])['resposta'] == svc.MENSAGEM_INDISPONIVEL

    def test_413_do_groq_troca_de_ia_sem_alertar(self, app, monkeypatch):
        app.config['GEMINI_API_KEY'] = None
        emails = []
        monkeypatch.setattr(svc, 'enviar_email', lambda *a, **k: emails.append(a))
        monkeypatch.setattr(svc._SESSION, 'post', lambda url, **kw: _Resp(413) if 'groq' in url else _Resp(
            corpo={'choices': [{'message': {'content': 'da OpenAI'}}]}))
        assert FitBotService._responder_com_texto('oi', [])['resposta'] == 'da OpenAI'
        assert emails == [] and Rota.situacao('groq')['estado'] == 'livre'

    def test_chave_do_gemini_nao_vaza_no_erro_de_rede(self, app, monkeypatch):
        import requests
        app.config.update(GROQ_API_KEY=None, OPENAI_API_KEY=None, GEMINI_API_KEY='CHAVE-SECRETA')
        pedidos = []

        def post(url, **kw):
            pedidos.append((url, kw))
            raise requests.exceptions.Timeout(requests.Request('POST', url, params=kw.get('params')).prepare().url)
        monkeypatch.setattr(svc._SESSION, 'post', post)
        FitBotService._responder_com_texto('oi', [])
        (url, kw), = pedidos
        assert kw['headers'] == {'x-goog-api-key': 'CHAVE-SECRETA'} and 'SECRETA' not in url
        assert 'SECRETA' not in FitBotChamada.query.one().motivo_falha

    def test_resposta_cortada_do_gemini_avisa(self, app, monkeypatch):
        app.config['GROQ_API_KEY'] = None
        monkeypatch.setattr(svc._SESSION, 'post', lambda url, **kw: _Resp(corpo={
            'candidates': [{'content': {'parts': [{'text': 'Primeiro ajuste o'}]}, 'finishReason': 'MAX_TOKENS'}]}))
        assert FitBotService._responder_com_texto('oi', [])['resposta'].startswith('Primeiro ajuste o…')


class TestCotasETeto:
    def test_fotos_tem_cota_propria_e_texto_continua(self, app):
        u = _usuario('fotos')
        FitBotLimiteService.set_limites('30', '', '10', '')
        for _ in range(10):
            FitBotLimiteService.registrar(u.id, modo='imagem')
        assert FitBotLimiteService.verificar(u, com_foto=True)['motivo'] == 'fotos'
        assert FitBotLimiteService.verificar(u) is None
        assert FitBotLimiteService.restantes(u) == {'restantes_hoje': 20, 'fotos_restantes_hoje': 0}

    def test_teto_em_dolar_bloqueia_todos_menos_admin(self, app):
        u, admin = _usuario('teto_usd'), _usuario('teto_admin', admin=True)
        FitBotLimiteService.set_limites('', '', '', '20')
        _chamadas('openai_reserva', 1, entrada=100_000_000, saida=8_300_000)    # US$ 19,98
        assert FitBotLimiteService.verificar(u) is None
        _chamadas('openai_reserva', 1, saida=50_000)
        assert FitBotLimiteService.verificar(u)['motivo'] == 'mensal'
        assert FitBotLimiteService.verificar(admin) is None

    @pytest.mark.parametrize('bruto, valor', [('', None), ('0', None), (None, None), ('20', 20.0), ('20,50', 20.5),
                                              ('US$ 7.25', 7.25)])
    def test_teto_valido(self, bruto, valor):
        assert _normalizar_teto_usd(bruto) == valor

    @pytest.mark.parametrize('bruto', ['abc', '-1', 'nan', 'inf', '1.000,00', '99999'])
    def test_teto_invalido(self, bruto):
        with pytest.raises(ValueError):
            _normalizar_teto_usd(bruto)

    def test_avisa_uma_vez_em_80_e_uma_em_100(self, app):
        admin, u = _usuario('avisado', admin=True), _usuario('gastador')
        FitBotLimiteService.set_limites('', '10', '', '')

        def usar(n):
            for _ in range(n):
                db.session.add(FitBotMensagem(user_id=u.id))
            db.session.commit()
            return FitBotLimiteService.avisar_se_perto_do_teto()
        assert [usar(7), usar(1), usar(1), usar(1), usar(1)] == [False, True, False, True, False]
        titulos = [n.titulo for n in Notificacao.query.filter_by(destinatario_id=admin.id).order_by(Notificacao.id)]
        assert titulos == ['FitBot em 80% do teto do mês', 'FitBot parou: teto do mês atingido']

    def test_mes_novo_ou_teto_novo_avisa_de_novo(self, app):
        u = _usuario('mes_novo')
        FitBotLimiteService.set_limites('', '1', '', '')
        db.session.add(FitBotMensagem(user_id=u.id))
        db.session.commit()
        db.session.get(ConfiguracaoApp, 1).fitbot_alerta = '2020-01:100'
        db.session.commit()
        assert FitBotLimiteService.avisar_se_perto_do_teto() is True
        assert FitBotLimiteService.avisar_se_perto_do_teto() is False
        FitBotLimiteService.set_limites('5', '1', '3', '')      # teto igual: não repete o aviso
        assert FitBotLimiteService.avisar_se_perto_do_teto() is False
        FitBotLimiteService.set_limites('', '1', '', '0,01')
        assert FitBotLimiteService.avisar_se_perto_do_teto() is True


class TestConsumo:
    def test_por_usuario_e_por_ia(self, app):
        ana, bia = _usuario('ana_c'), _usuario('bia_c')
        for u, modo in ((ana, 'texto'), (ana, 'imagem'), (bia, 'texto')):
            FitBotLimiteService.registrar(u.id, modo=modo)
        _chamadas('groq', 1, entrada=1_000_000, user=ana)       # US$ 0,33
        _chamadas('gemini', 1, saida=1_000_000, user=ana)       # US$ 2,50
        _chamadas('groq', 1, saida=1_000_000, user=bia)         # US$ 0,71
        e = FitBotLimiteService.estatisticas()
        a, b = e['usuarios_consumo']
        assert (a['id'], a['qtd'], a['fotos'], a['hoje']) == (ana.id, 2, 1, 2)
        assert a['custos'] == pytest.approx({'groq': 0.33, 'gemini': 2.5, 'openai_reserva': 0})
        assert b['custo_usd'] == pytest.approx(0.71)
        ias = {i['provedor']: i for i in e['ias']}
        assert list(ias) == ['groq', 'gemini', 'openai_reserva']
        assert ias['groq']['mes']['chamadas'] == 2 and ias['groq']['hoje']['custo_usd'] == pytest.approx(1.04)
        assert ias['openai_reserva']['mes']['chamadas'] == 0

    def test_quem_so_teve_falha_cobrada_tambem_aparece(self, app):
        u = _usuario('so_falha')
        _chamadas('groq', 1, entrada=1_000_000, user=u, motivo='resposta vazia')
        (linha,) = FitBotLimiteService.estatisticas()['usuarios_consumo']
        assert (linha['id'], linha['qtd']) == (u.id, 0) and linha['custo_usd'] == pytest.approx(0.33)

    def test_conta_excluida_solta_o_consumo(self, app):
        from services.privacidade_service import PrivacidadeService
        u = _usuario('sai_c')
        _chamadas('groq', 1, user=u)
        PrivacidadeService._apagar_rastros(u)
        assert FitBotChamada.query.filter(FitBotChamada.user_id.isnot(None)).count() == 0


class TestIaForaDoAr:
    def test_quem_falhou_vai_para_o_fim_da_fila_por_um_minuto(self, app, monkeypatch):
        """Antes, cada pergunta esperava de novo os 20 s da IA muda."""
        pedidos = []

        def post(url, **k):
            pedidos.append('groq' if 'groq' in url else 'gemini' if 'google' in url else 'openai')
            if pedidos[-1] == 'groq':
                raise svc.requests.exceptions.ReadTimeout('muda')
            return _Resp(200, {'candidates': [{'content': {'parts': [{'text': 'oi!'}]}}]})
        monkeypatch.setattr(svc._SESSION, 'post', post)
        monkeypatch.setattr(svc, '_alertar_falha_provedor', lambda *a, **k: None)
        assert FitBotService.get_resposta('oi')['ok'] and FitBotService.get_resposta('oi')['ok']
        assert pedidos == ['groq', 'gemini', 'gemini']
        assert Rota.situacao('groq')['estado'] == 'instavel'
        assert Rota.ordem('texto') == ['gemini', 'openai_reserva', 'groq']   # ainda serve de último recurso
        cache.clear()   # passou o minuto
        assert Rota.ordem('texto')[0] == 'groq'

    def test_resposta_vazia_da_openai_entra_no_gasto(self, app, monkeypatch):
        app.config.update(GROQ_API_KEY=None, GEMINI_API_KEY=None)
        monkeypatch.setattr(svc._SESSION, 'post', lambda *a, **k: _Resp(200, {
            'choices': [{'message': {'content': ''}}], 'usage': {'prompt_tokens': 1000, 'completion_tokens': 800}}))
        assert not FitBotService.get_resposta('oi')['ok']
        chamada = FitBotChamada.query.one()
        assert (chamada.provedor, chamada.sucesso, chamada.tokens_entrada, chamada.tokens_saida) == ('openai_reserva', False, 1000, 800)

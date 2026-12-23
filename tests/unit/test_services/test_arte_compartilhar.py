"""Imagens de compartilhar: contexto de cada arte, gráficos, sanitização do
SVG do mapa e chamada ao serviço de imagens (services/arte_compartilhar.py)."""
import base64
from unittest import mock

import pytest
import requests

from services import arte_compartilhar as A

SEMANAS = [[None, None, None, None, None, None, {'numero': 1, 'treinou': False}],
           [{'numero': d, 'treinou': d % 2 == 0} for d in range(2, 9)],
           [{'numero': d, 'treinou': d % 2 == 0} for d in range(9, 16)],
           [{'numero': d, 'treinou': False} for d in range(16, 23)],
           [{'numero': d, 'treinou': False} for d in range(23, 30)],
           [{'numero': 30, 'treinou': True}] + [None] * 6]

PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
DADOS = {
    'avaliacao': {'nomeUsuario': 'Ana', 'data': '2026-12-22', 'anterior': '', 'imagem': PNG,
                  'medidas': [{'nome': 'Peso', 'unidade': 'kg', 'valor': 61.6, 'antes': None}, {'nome': 'Cintura', 'unidade': 'cm', 'valor': 67.5}]},
    'calendario': {'nomeUsuario': 'Ana Souza', 'mesAno': 'Novembro de 2026', 'diasTreinados': '13', 'sequencia': '0 dias',
                   'volumeKg': '84 mil', 'semanas': SEMANAS,
                   'evolucao': {'labels': ['03/11–08/11', '09/11–15/11', '16/11–22/11'], 'volumes': [17000, 18000, 21000],
                                'cargas': [38, 40, 43], 'subtitulo': 'Últimas 3 semanas · Todos'}},
    'estatisticas': {'nomeUsuario': 'Ana', 'periodo': 'nos últimos 30 dias',
                     'musculos': [{'nome': 'Tríceps', 'volume': 13200}, {'nome': 'Quadríceps', 'volume': 15940},
                                  {'nome': 'Zero', 'volume': 0}, 'lixo']},
    'evolucao': {'nomeUsuario': 'Ana', 'treino': 'Todos os treinos', 'periodo': 'nos últimos 30 dias', 'modo': 'por semana',
                 'grafico': {'labels': ['03/11–08/11', '09/11–15/11', '16/11–22/11'], 'volumes': [17000, 0, 21000], 'escalaRaiz': True,
                             'barras': [{'rotulo': 'Treino A', 'valores': [40, 0, 45.5]}, {'rotulo': 'Treino B', 'valores': [30, 0, 28]}]}},
    'mapa': {'nomeUsuario': 'Ana', 'titulo': 'Séries da semana', 'subtitulo': '30 nov a 6 dez',
             'svgs': ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10v10z" fill="rgb(226, 113, 27)"/></svg>'],
             'legenda': [{'cor': 'rgb(251, 211, 173)', 'texto': 'pouco'}, {'cor': 'url(javascript:x)', 'texto': 'ruim'}],
             'linhas': [{'nome': 'Quadríceps', 'valor': '9 séries', 'nota': '✓ na meta', 'cor': '#e2711b'}], 'rodape': ''},
    'cardio': {'nomeUsuario': 'Ana', 'minutos': '45', 'km': '2,5', 'sessoes': '1',
               'dias': [{'rotulo': 'Seg', 'minutos': 45, 'hoje': False}, {'rotulo': 'Ter', 'minutos': 0, 'hoje': True}],
               'recentes': [{'nome': 'Esteira', 'resumo': '45 min · 2,5 km', 'data': '30/11'}]},
    'treino': {'nomeUsuario': 'Ana Souza', 'treino': 'Treino A', 'data': 'quinta-feira, 03/12/2026', 'tempo': '52:10',
               'tempoSegundos': 3130, 'volume': 8420,
               'exercicios': [{'nome': 'Supino reto', 'series': '4', 'reps': '10', 'carga': '40'},
                              {'nome': 'Crucifixo', 'series': '3', 'reps': '10–12', 'carga': '17.5', 'cargaVaria': True, 'recorde': True},
                              {'nome': 'Esteira', 'cardio': True, 'minutos': '20', 'km': '3.2'}]},
}


class TestUtilidades:
    def test_tema_valido(self):
        assert A.tema_valido('tech') == 'tech'
        assert A.tema_valido('<x>') == A.TEMA_PADRAO
        assert A.tema_valido(None) == A.TEMA_PADRAO

    def test_formatar_kg_e_rotulos(self):
        assert A.formatar_kg(84000) == ('84', 'mil kg')
        assert A.formatar_kg(12345) == ('12,3', 'mil kg')
        assert A.formatar_kg(150000) == ('150', 'mil kg')
        assert A.formatar_kg(950) == ('950', 'kg')
        assert A.formatar_kg('abc') == ('0', 'kg')
        assert A._rotulo_curto(20000) == '20k'
        assert A._rotulo_curto(12500) == '12,5k'
        assert A._rotulo_curto(12.5) == '12,5'

    def test_tetos_redondos(self):
        assert A._teto(47) == 50 and A._teto(0) == 1 and A._teto(9999) == 10000
        assert A._teto_divisivel(23328, 4) == 24000
        assert A._teto_divisivel(0, 4) == 4

    def test_texto_e_numero_vindos_do_navegador(self):
        assert A._txt('a\n  b', 10) == 'a b'
        assert A._txt('x' * 50, 10).endswith('…') and len(A._txt('x' * 50, 10)) == 10
        assert A._num('2,5') == 2.5 and A._num(None) == 0.0 and A._num('nan') == 0.0
        assert A._lista('não é lista') == []

    def test_selo_e_periodo(self):
        assert A._selo_periodo('nos últimos 30 dias') == '#30DIAS'
        assert A._selo_periodo('de 01/11/2026 a 30/11/2026') == '#01/11–30/11'
        assert A._selo_periodo('') == '#FITLOG'
        assert A._kpi_periodo('de 01/11/2026 a 30/11/2026')['unidade'] == 'a 30/11'
        assert A._kpi_periodo('qualquer') is None

    def test_titulo_longo_diminui_a_fonte(self):
        assert A._tamanho_titulo('Novembro') == 128
        assert A._tamanho_titulo('Evolução do volume') < 100


class TestContextos:
    def test_calendario(self):
        ctx = A.contexto_calendario(DADOS['calendario'], 'rock')
        assert ctx['selo'] == '#NOV2026' and ctx['titulo'] == 'Novembro'
        assert ctx['eyebrow'] == 'Resumo do mês · Ana Souza'
        kpis = {k['rotulo']: k for k in ctx['kpis']}
        assert kpis['Treinos']['valor'] == '13' and kpis['Treinos']['anel'] == pytest.approx(13 / 30)
        assert kpis['Volume']['unidade'] == 'mil kg'
        assert kpis['Semanas ativas']['valor'] == '3' and kpis['Semanas ativas']['unidade'] == 'de 6'
        assert [p['tipo'] for p in ctx['paineis']] == ['calendario', 'grafico']
        assert '<svg' in ctx['paineis'][1]['svg']

    def test_calendario_sem_evolucao_nem_mes(self):
        ctx = A.contexto_calendario({'semanas': 'x'}, 'claro')
        assert ctx['selo'] == '#FITLOG' and ctx['titulo'] == 'Meu mês'
        assert [p['tipo'] for p in ctx['paineis']] == ['calendario']

    def test_estatisticas_ordena_e_ignora_lixo(self):
        ctx = A.contexto_estatisticas(DADOS['estatisticas'], 'tech')
        assert ctx['selo'] == '#30DIAS' and ctx['subtitulo'] == 'Nos últimos 30 dias'
        assert ctx['kpis'][0]['valor'] == 'Quadríceps' and ctx['kpis'][0]['compacto']
        assert ctx['kpis'][2]['valor'] == '2'
        itens = ctx['paineis'][0]['itens']
        assert [i['nome'] for i in itens] == ['Quadríceps', 'Tríceps'] and itens[0]['barra'] == 1

    def test_estatisticas_vazia_nao_inventa(self):
        ctx = A.contexto_estatisticas({'musculos': []}, 'rock')
        assert ctx['kpis'] == [] and ctx['paineis'] == []

    def test_evolucao(self):
        ctx = A.contexto_evolucao(DADOS['evolucao'], 'claro')
        assert ctx['kpis'][0]['valor'] == '3' and ctx['kpis'][0]['legenda'] == '2 com treino'
        assert ctx['kpis'][1]['valor'] == '38' and ctx['kpis'][3]['valor'] == 'Todos'
        grafico, = ctx['paineis']          # só o gráfico: a lista por treino não cabia
        assert [x[2] for x in grafico['legenda']] == ['Treino A', 'Treino B', 'Volume total (kg)']
        assert not grafico.get('fixo')      # ocupa o espaço até o rodapé
        assert f'height="{A.ALTURA_GRAFICO_EVOLUCAO}"' in grafico['svg']

    def test_evolucao_por_treino_um_treino(self):
        dados = dict(DADOS['evolucao'], modo='por treino', treino='Treino A · Peito',
                     grafico={'labels': ['a', 'b'], 'volumes': [1, 2], 'barras': [{'rotulo': 'Treino A', 'valores': [10, 12]}]})
        ctx = A.contexto_evolucao(dados, 'rock')
        assert ctx['kpis'][0]['rotulo'] == 'Rodadas' and ctx['kpis'][3]['valor'] == 'Treino A'
        assert ctx['paineis'][0]['legenda'][0][2] == 'Carga média (kg)'

    def test_mapa_limpa_cores(self):
        ctx = A.contexto_mapa(DADOS['mapa'], 'tech')
        assert ctx['selo'] == '#SÉRIES'
        mapa, lista = ctx['paineis']
        assert mapa['corpos'][0].startswith('data:image/svg+xml;base64,')
        assert mapa['legenda'][1][1] == '#F28C33'        # cor suspeita trocada pelo padrão
        assert lista['itens'][0]['classe'] == 'sobe'

    def test_mapa_recuperacao_so_rodape(self):
        ctx = A.contexto_mapa({'titulo': 'Recuperação muscular', 'rodape': 'Já pode treinar: Peito'}, 'rock')
        assert ctx['selo'] == '#RECUPERAÇÃO'
        assert ctx['paineis'][0]['titulo'] == 'Ainda descansando' and ctx['paineis'][0]['nota_rodape']

    def test_cardio(self):
        ctx = A.contexto_cardio(DADOS['cardio'], 'rock')
        kpis = {k['rotulo']: k for k in ctx['kpis']}
        assert kpis['Minutos']['anel'] == pytest.approx(45 / 150)
        assert kpis['Sessões']['unidade'] == 'sessão' and kpis['Dias ativos']['valor'] == '1'
        assert [p['tipo'] for p in ctx['paineis']] == ['svg', 'lista']


class TestTreino:
    """Resumo do treino salvo (registrar_treino.html)."""

    def test_kpis_e_lista(self):
        ctx = A.contexto_treino(DADOS['treino'], 'rock')
        assert ctx['titulo'] == 'Treino A' and ctx['subtitulo'] == 'Quinta-feira, 03/12/2026'
        assert ctx['eyebrow'] == 'Treino · Ana Souza' and ctx['selo'] == '#RECORDE'
        tempo, exercicios, volume, recordes = ctx['kpis']
        assert tempo['valor'] == '52:10' and tempo['icone'] == 'relogio'
        assert exercicios['valor'] == '3' and exercicios['unidade'] == 'feitos'
        assert (volume['valor'], volume['unidade']) == ('8,4', 'mil kg')
        assert recordes['rotulo'] == 'Recordes' and recordes['valor'] == '1' and recordes['unidade'] == 'novo'
        lista, = ctx['paineis']
        assert [(i['marcador'], i['valor'], i['nota']) for i in lista['itens']] == [
            ('1', '4 × 10 · 40 kg', ''), ('2', '3 × 10–12 · até 17,5 kg', '▲ recorde'), ('3', '20 min · 3,2 km', '')]
        assert lista['folgada'] and not lista['nota_rodape']

    def test_sem_recorde_mostra_series_e_sem_cronometro(self):
        dados = dict(DADOS['treino'], tempo='00:00', tempoSegundos=0,
                     exercicios=[{'nome': 'Supino', 'series': '4', 'reps': '10', 'carga': '40', 'recorde': 'sim'}])
        ctx = A.contexto_treino(dados, 'tech')
        assert ctx['selo'] == '#TREINO'                     # só True conta como recorde
        assert ctx['kpis'][0]['valor'] == '—' and ctx['kpis'][0]['legenda'] == 'sem cronômetro'
        assert ctx['kpis'][3]['rotulo'] == 'Séries' and ctx['kpis'][3]['valor'] == '4'

    def test_nome_longo_vai_para_a_linha_de_baixo(self):
        ctx = A.contexto_treino(dict(DADOS['treino'], treino='Treino B - Costas, bíceps e antebraço'), 'claro')
        assert ctx['titulo'] == 'Treino concluído'
        assert ctx['subtitulo'].startswith('Treino B - Costas') and ctx['subtitulo'].endswith(' · 03/12/2026')

    def test_muitos_exercicios(self):
        exs = [{'nome': f'Exercício {i}', 'series': '3', 'reps': '10', 'carga': '10'} for i in range(14)]
        lista, = A.contexto_treino(dict(DADOS['treino'], exercicios=exs), 'rock')['paineis']
        assert len(lista['itens']) == A.EXERCICIOS_NA_ARTE - 1 and not lista['folgada']
        assert lista['nota_rodape'] == '+ 5 exercícios no treino'
        cabe = A.contexto_treino(dict(DADOS['treino'], exercicios=exs[:10]), 'rock')['paineis'][0]
        assert len(cabe['itens']) == 10 and not cabe['nota_rodape']

    def test_sem_exercicios_e_texto_escapado(self, app):
        ctx = A.contexto_treino({'treino': '<b>x</b>', 'exercicios': [{'nome': ''}, 'lixo']}, 'rock')
        assert ctx['paineis'] == [] and ctx['kpis'][1]['valor'] == '0'
        with app.test_request_context():
            html = A.montar_html('treino', {'treino': '<b>x</b>', 'exercicios': [{'nome': '<script>y</script>'}]}, 'rock')
        assert '<b>x</b>' not in html and '<script>y</script>' not in html


class TestGraficos:
    def test_evolucao_escala_raiz_e_poucos_pontos(self):
        svg = A.svg_evolucao(['a', 'b'], [[50, 2], [8, 0]], [100, 200], 'tech', raiz=True, linhas_grade=5)
        assert 'stroke-dasharray' in svg and 'FL Mono, DejaVu Sans Mono' in svg
        assert all(f'>{v}<' in svg for v in ('100', '50', '25', '10'))   # marcas redondas na escala raiz
        assert A.svg_evolucao(['só um'], [[1]], [1], 'rock') == ''

    def test_rotulos_pulam_quando_ha_muitos_pontos(self):
        svg = A.svg_evolucao([f'r{i}' for i in range(12)], [[1] * 12], [1] * 12, 'claro')
        assert '>r0<' in svg and '>r1<' not in svg and '>r2<' in svg

    def test_rotulo_escapado(self):
        svg = A.svg_evolucao(['<b>x</b>', 'y'], [[1, 2]], [1, 2], 'rock')
        assert '<b>' not in svg and '&lt;b&gt;' in svg

    def test_colunas(self):
        svg = A.svg_colunas(['Seg', 'Ter'], [10.5, 0], 'claro', destaque=1)
        assert '10,5' in svg and 'font-weight="800"' in svg
        assert A.svg_colunas([], [], 'rock') == ''


class TestSvgSeguro:
    def _decodificar(self, data_uri):
        return base64.b64decode(data_uri.split(',', 1)[1]).decode()

    def test_remove_script_eventos_e_estilos(self):
        sujo = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 5 5" onload="alert(1)">'
                '<script>alert(1)</script><g transform="scale(1)"><path d="M0 0" fill="url(javascript:x)" stroke="#fff" style="x"/></g>'
                '<foreignObject><div/></foreignObject></svg>')
        limpo = self._decodificar(A.svg_seguro(sujo))
        for proibido in ('script', 'onload', 'javascript', 'style', 'foreignObject'):
            assert proibido not in limpo
        assert 'stroke="#fff"' in limpo and 'transform="scale(1)"' in limpo

    @pytest.mark.parametrize('entrada', [
        '', 'não é xml', '<html/>', '<!DOCTYPE svg [<!ENTITY x "y">]><svg/>', '<svg>' + 'x' * 300_001 + '</svg>',
    ])
    def test_rejeita_o_que_nao_e_svg(self, entrada):
        assert A.svg_seguro(entrada) == ''


class TestAvaliacao:
    def test_sozinha(self):
        ctx = A.contexto_avaliacao(DADOS['avaliacao'], 'tech')
        assert ctx['titulo'] == 'Minhas medidas' and ctx['subtitulo'] == '22/12/2026'
        assert ctx['avaliacao']['imagem'] == PNG and not ctx['avaliacao']['comparar']
        assert ctx['avaliacao']['linhas'][1] == {'nome': 'Cintura', 'valor': '67,5', 'unidade': 'cm'}

    def test_antes_e_depois(self):
        medidas = [{'nome': 'Peso', 'unidade': 'kg', 'valor': 60, 'antes': 62.4}, {'nome': 'Braço', 'unidade': 'cm', 'valor': 27, 'antes': 26.5},
                   {'nome': 'Coxa', 'unidade': 'cm', 'valor': 52, 'antes': 52}, {'nome': 'Quadril', 'unidade': 'cm', 'valor': 95, 'antes': None}]
        ctx = A.contexto_avaliacao({'data': '2026-12-22', 'anterior': '2026-10-01', 'medidas': medidas}, 'rock')
        assert ctx['titulo'] == 'Antes e depois' and ctx['subtitulo'] == '01/10/2026 e 22/12/2026'
        assert [x.get('dif') for x in ctx['avaliacao']['linhas']] == ['−2,4', '+0,5', 'igual', None]

    @pytest.mark.parametrize('imagem', [
        '', None, 5, 'https://exemplo.com/x.png', 'javascript:alert(1)', PNG + '"><script>', 'data:image/svg+xml;base64,PHN2Zz4=',
        'data:image/png;base64,PHN2Zz4=', 'data:text/html;base64,iVBORw0KGgo=',
    ])
    def test_so_aceita_foto_embutida(self, imagem):
        assert A.contexto_avaliacao({'imagem': imagem}, 'claro')['avaliacao']['imagem'] == ''

    def test_dados_estranhos(self):
        ctx = A.contexto_avaliacao({'medidas': ['x', None, {'nome': 'A', 'valor': 'nan'}, {'valor': 3}, {'nome': 'B', 'valor': -1}], 'data': '<b>'}, 'x')
        assert ctx['avaliacao']['linhas'] == [] and ctx['subtitulo'] == ''


class TestHtmlEPng:
    @pytest.mark.parametrize('tipo', A.TIPOS)
    @pytest.mark.parametrize('tema', A.TEMAS)
    def test_monta_html_autocontido(self, app, tipo, tema):
        with app.test_request_context():
            html = A.montar_html(tipo, DADOS[tipo], tema)
        assert f'class="arte {tema}"' in html
        assert html.count('data:image/webp;base64,') == 2   # fundo e logo embutidos

    def test_logo_por_tema(self, app):
        """Light com a logo original; Rock e Tech (fundo escuro) com a logob
        (letras brancas e contorno escuro)."""
        with app.test_request_context():
            for tema, logo in (('claro', 'logo.webp'), ('rock', 'logob.webp'), ('tech', 'logob.webp')):
                html = A.montar_html('cardio', DADOS['cardio'], tema, embutir=False)
                assert f'/static/img/compartilhar/{logo}' in html, tema
                outra = 'logob.webp' if logo == 'logo.webp' else 'logo.webp'
                assert f'/static/img/compartilhar/{outra}' not in html, tema
        assert 'http://' not in html.replace('http://www.w3.org', '')   # nada externo

    def test_html_para_o_navegador_usa_urls_e_snapdom(self, app):
        with app.test_request_context():
            html = A.montar_html('calendario', DADOS['calendario'], 'claro', embutir=False)
        assert 'data:image/webp' not in html and '/static/img/compartilhar/fundo-claro.webp' in html
        assert 'vendor/snapdom/snapdom.js' in html and 'FL Mono' in html

    def test_tipo_desconhecido(self, app):
        with app.test_request_context(), pytest.raises(ValueError):
            A.montar_html('outro', {}, 'rock')

    def _resposta(self, status=200, tipo='image/png'):
        r = mock.Mock(status_code=status, content=b'PNG', headers={'Content-Type': tipo})
        return r

    def test_png_pelo_servico(self, app, monkeypatch):
        monkeypatch.setenv('RENDER_URL', 'http://render.interno:8080/')
        monkeypatch.setenv('RENDER_TOKEN', 'segredo')
        with app.test_request_context(), mock.patch.object(A.requests, 'post', return_value=self._resposta()) as post:
            assert A.gerar_png('cardio', DADOS['cardio'], 'tech') == b'PNG'
        url = post.call_args.args[0]
        assert url == 'http://render.interno:8080/render'
        assert post.call_args.kwargs['headers'] == {'X-Render-Token': 'segredo'}
        assert post.call_args.kwargs['json']['largura'] == 1080

    @pytest.mark.parametrize('resposta', [mock.Mock(status_code=500, headers={'Content-Type': 'application/json'}),
                                          mock.Mock(status_code=200, headers={'Content-Type': 'text/html'})])
    def test_servico_com_erro(self, app, monkeypatch, resposta):
        monkeypatch.setenv('RENDER_URL', 'http://x')
        monkeypatch.setenv('RENDER_TOKEN', 't')
        with app.test_request_context(), mock.patch.object(A.requests, 'post', return_value=resposta), \
                pytest.raises(A.ArteIndisponivel):
            A.gerar_png('cardio', DADOS['cardio'], 'rock')

    def test_servico_fora_do_ar(self, app, monkeypatch):
        monkeypatch.setenv('RENDER_URL', 'http://x')
        monkeypatch.setenv('RENDER_TOKEN', 't')
        with app.test_request_context(), mock.patch.object(A.requests, 'post', side_effect=requests.ConnectionError('x')), \
                pytest.raises(A.ArteIndisponivel):
            A.gerar_png('cardio', DADOS['cardio'], 'rock')

    def test_sem_servico_configurado_nos_testes(self, app, monkeypatch):
        monkeypatch.delenv('RENDER_URL', raising=False)
        with app.test_request_context(), pytest.raises(A.ArteIndisponivel):
            A.gerar_png('cardio', DADOS['cardio'], 'rock')
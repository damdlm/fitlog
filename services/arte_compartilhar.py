"""Imagens de compartilhar (1080x1920, temas Rock / Tech / Claro).

O modelo é HTML/CSS (templates/compartilhar/arte.html) sobre os fundos de
static/img/compartilhar/. O PNG sai do serviço de imagens (render_service/,
Chromium), então a arte é a mesma em qualquer celular.

As funções `contexto_*` recebem os dados que cada tela já monta no navegador
(o mesmo objeto que vai para FitLogShare.compartilharX) e devolvem o contexto
do modelo. Tudo que vem do navegador é tratado como texto não confiável:
limitado em tamanho, escapado pelo Jinja e -- no caso dos desenhos do mapa
muscular -- reconstruído só com tags/atributos permitidos.

Regra de conteúdo: nada de número inventado -- se o dado não veio, o
elemento some. 
"""
import base64
import logging
import os
import re
from functools import lru_cache
from xml.etree import ElementTree

import requests
from flask import current_app, render_template, url_for
from markupsafe import Markup, escape

logger = logging.getLogger(__name__)

TEMAS = ('claro', 'tech', 'rock')
TEMA_PADRAO = 'claro'
TIPOS = ('calendario', 'estatisticas', 'evolucao', 'mapa', 'cardio', 'treino', 'avaliacao')
LARGURA, ALTURA = 1080, 1920

MESES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho',
         'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']
SIGLAS = ['JAN', 'FEV', 'MAR', 'ABR', 'MAI', 'JUN', 'JUL', 'AGO', 'SET', 'OUT', 'NOV', 'DEZ']

# Cores por tema. 'series' = uma cor por treino (A, B, C, D...) no gráfico
# da Evolução e nos quadradinhos da lista.
CORES = {
    'rock':  {'barra': ('#F28C33', '#F28C33'), 'linha': '#ffffff', 'texto': 'rgba(255,255,255,.82)',
              'grade': 'rgba(255,255,255,.10)', 'borda_ponto': '#111', 'brilho': False, 'tracejado': False,
              'series': ['#F28C33', '#9b958f', '#C85A16', '#d9d4ce', '#FFB066', '#6b6560'], 'fundo_barra': 'rgba(255,255,255,.07)'},
    'tech':  {'barra': ('#FFE0BD', '#F28C33'), 'linha': '#ffffff', 'texto': '#FFC48A',
              'grade': 'rgba(242,140,51,.35)', 'borda_ponto': '#F28C33', 'brilho': True, 'tracejado': True, 'mono': True,
              'series': ['#F28C33', '#FFD2A3', '#B8561A', '#8a8580', '#FFB066', '#5e3a1f'], 'fundo_barra': 'rgba(242,140,51,.10)'},
    'claro': {'barra': ('#FFB066', '#F28C33'), 'linha': '#1f2329', 'texto': '#4a4f57',
              'grade': 'rgba(20,30,40,.08)', 'borda_ponto': '#fff', 'brilho': True, 'tracejado': False,
              'series': ['#F28C33', '#FFC48A', '#C85A16', '#c3c7cd', '#FFB066', '#8d6e57'], 'fundo_barra': '#f3efea'},
}


class ArteIndisponivel(Exception):
    """O serviço de imagens não respondeu (ou não está configurado)."""


# ---------------------------------------------------------------- utilidades
def tema_valido(tema):
    return tema if tema in TEMAS else TEMA_PADRAO


def _txt(valor, limite=80):
    """Texto vindo do navegador: str, sem quebras, cortado no limite."""
    if valor is None:
        return ''
    texto = ' '.join(str(valor).split())
    return texto if len(texto) <= limite else texto[:limite - 1].rstrip() + '…'


def _num(valor, padrao=0.0):
    try:
        numero = float(str(valor).replace(',', '.'))
    except (TypeError, ValueError):
        return padrao
    return numero if numero == numero and abs(numero) < 1e12 else padrao  # descarta NaN/absurdos


def _lista(valor, limite=60):
    return list(valor)[:limite] if isinstance(valor, (list, tuple)) else []


def _numero(texto):
    """'84 mil' -> ('84', 'mil'); '0 dias' -> ('0', 'dias'); '13' -> ('13', '')."""
    partes = _txt(texto, 30).split(' ', 1)
    return partes[0], (partes[1] if len(partes) > 1 else '')


def _decimal(valor, casas=1):
    texto = f'{valor:.{casas}f}'.replace('.', ',')
    return texto[:-2] if casas == 1 and texto.endswith(',0') else texto


def formatar_kg(valor):
    """12300 -> ('12,3', 'mil kg'); 84000 -> ('84', 'mil kg'); 950 -> ('950', 'kg')."""
    valor = _num(valor)
    if valor >= 1000:
        mil = valor / 1000
        return (_decimal(mil) if mil < 100 else f'{mil:.0f}'), 'mil kg'
    return f'{valor:.0f}', 'kg'


def _rotulo_curto(valor):
    """Rótulo dos eixos: 20000 -> '20k', 12500 -> '12,5k', 950 -> '950'."""
    if valor >= 1000:
        k = valor / 1000
        return f'{k:.0f}k' if k == int(k) else _decimal(k) + 'k'
    return f'{valor:.0f}' if valor == int(valor) else _decimal(valor)


def _teto(valor):
    """Topo "redondo" do eixo (1, 2, 2.5, 5 ou 10 x 10^n) acima do valor."""
    if valor <= 0:
        return 1
    potencia = 10 ** (len(str(int(valor))) - 1)
    for passo in (1, 2, 2.5, 5, 10):
        if passo * potencia >= valor:
            return passo * potencia
    return 10 * potencia


def _teto_divisivel(valor, divisoes):
    """Topo do eixo que divide em `divisoes` partes "redondas":
    23328 em 4 -> 24000 (24k, 18k, 12k, 6k)."""
    if valor <= 0:
        return divisoes
    unidade = 10 ** max(0, len(str(int(valor))) - 2)
    passo = -(-valor // (divisoes * unidade))
    return int(passo * divisoes * unidade)


def _tamanho_titulo(titulo):
    """Fonte do título que cabe na largura (~930px) da arte."""
    return max(80, min(128, int(1600 / max(1, len(titulo)))))


def _selo_periodo(frase):
    """'nos últimos 30 dias' -> '#30DIAS'; 'de 01/11/2026 a 30/11/2026' -> '#01/11–30/11'."""
    m = re.search(r'(\d+)\s+dias', frase or '')
    if m:
        return f'#{m.group(1)}DIAS'
    datas = re.findall(r'(\d{2}/\d{2})/\d{4}', frase or '')
    if len(datas) == 2:
        return f'#{datas[0]}–{datas[1]}'
    return '#FITLOG'


def _kpi_periodo(frase):
    m = re.search(r'(\d+)\s+dias', frase or '')
    if m:
        return {'rotulo': 'Período', 'valor': m.group(1), 'unidade': 'dias', 'legenda': 'até hoje', 'icone': 'calendario'}
    datas = re.findall(r'(\d{2}/\d{2})/\d{4}', frase or '')
    if len(datas) == 2:
        return {'rotulo': 'Período', 'valor': datas[0], 'unidade': f'a {datas[1]}', 'legenda': 'escolhido na tela',
                'icone': 'calendario', 'compacto': True}
    return None


def _base(tema, eyebrow, titulo, subtitulo, selo, nome):
    return {
        'tema': tema_valido(tema), 'selo': selo,
        'eyebrow': eyebrow + (f' · {nome}' if nome else ''),
        'titulo': titulo, 'tamanho_titulo': _tamanho_titulo(titulo),
        'subtitulo': subtitulo, 'kpis': [], 'paineis': [],
    }


# ----------------------------------------------------------------- gráficos
def svg_evolucao(labels, series, volumes, tema, largura=908, altura=196, raiz=False, linhas_grade=3):
    """Barras (carga média, eixo da esquerda; uma série por treino, lado a
    lado) + linha com pontos (volume total, eixo da direita).

    `series`: lista de listas de valores (uma por treino). Com `raiz`, as
    barras usam escala de raiz quadrada (o treino de perna não esmaga o de
    braço), como no gráfico da tela; os rótulos do eixo seguem em kg reais."""
    cores = CORES[tema_valido(tema)]
    labels = [_txt(r, 24) for r in _lista(labels, 60)]
    n = len(labels)
    if n < 2:
        return Markup('')

    def completar(valores):
        valores = [_num(v) for v in _lista(valores, n)]
        return valores + [0.0] * (n - len(valores))

    series = [completar(s) for s in _lista(series, 6)] or [[0.0] * n]
    volumes = completar(volumes)
    esq, dir_, topo, base = 78, 92, 12, 66
    w, h = largura - esq - dir_, altura - topo - base
    divisoes = linhas_grade - 1
    max_c = _teto(max(max(s) for s in series) * 1.08) if raiz else _teto_divisivel(max(max(s) for s in series) * 1.08, divisoes)
    max_v = _teto_divisivel(max(volumes) * 1.08, divisoes)
    fonte = ' font-family="FL Mono, DejaVu Sans Mono, monospace"' if cores.get('mono') else ''
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{largura}" height="{altura}" viewBox="0 0 {largura} {altura}"{fonte}>',
         '<defs><linearGradient id="gBarra" x1="0" y1="0" x2="0" y2="1">'
         f'<stop offset="0" stop-color="{cores["barra"][0]}"/><stop offset="1" stop-color="{cores["barra"][1]}"/></linearGradient>'
         '<filter id="gBrilho" x="-50%" y="-20%" width="200%" height="140%"><feGaussianBlur stdDeviation="7"/></filter></defs>']
    traco = ' stroke-dasharray="6 8"' if cores.get('tracejado') else ''
    # escala raiz: marcas em valores redondos (topo, metade, 1/4, 1/10),
    # posicionadas pela raiz -- como o eixo do gráfico da tela
    fracoes_c = [1, .5, .25, .1, 0][:linhas_grade] if raiz else [(divisoes - i) / divisoes for i in range(linhas_grade)]
    for fracao in fracoes_c:
        y = topo + h * (1 - (fracao ** 0.5 if raiz else fracao))
        p.append(f'<line x1="{esq}" x2="{esq + w}" y1="{y:.1f}" y2="{y:.1f}" stroke="{cores["grade"]}" stroke-width="1.5"{traco}/>')
        p.append(f'<text x="{esq - 16}" y="{y + 9:.1f}" text-anchor="end" fill="{cores["texto"]}" font-size="25">{_rotulo_curto(max_c * fracao)}</text>')
    for i in range(linhas_grade):
        fracao = (divisoes - i) / divisoes
        y = topo + h * i / divisoes
        p.append(f'<text x="{esq + w + 16}" y="{y + 9:.1f}" fill="{cores["texto"]}" font-size="25">{_rotulo_curto(max_v * fracao)}</text>')
    passo = w / n
    uma = len(series) == 1
    largura_grupo = min(passo * (0.46 if uma else 0.74), 64 if uma else 120)
    largura_barra = largura_grupo / len(series)
    raio = 6 if cores.get('brilho') else 2
    a_cada = 1 if n <= 8 else (2 if n <= 16 else 3)
    pontos = []
    for i in range(n):
        cx = esq + passo * (i + 0.5)
        for j, serie in enumerate(series):
            v = serie[i]
            if v <= 0:
                continue
            hb = h * ((v ** 0.5) / (max_c ** 0.5) if raiz else v / max_c)
            x = cx - largura_grupo / 2 + j * largura_barra
            bw = max(2.0, largura_barra - (0 if uma else 3))
            cor_serie = cores['series'][j % len(cores['series'])]
            if cores.get('brilho'):
                p.append(f'<rect x="{x:.1f}" y="{topo + h - hb:.1f}" width="{bw:.1f}" height="{hb:.1f}" rx="{raio}" '
                         f'fill="{cores["barra"][1] if uma else cor_serie}" opacity=".5" filter="url(#gBrilho)"/>')
            p.append(f'<rect x="{x:.1f}" y="{topo + h - hb:.1f}" width="{bw:.1f}" height="{hb:.1f}" rx="{raio}" '
                     f'fill="{"url(#gBarra)" if uma else cor_serie}"/>')
        pontos.append((cx, topo + h - h * volumes[i] / max_v))
        if i % a_cada == 0:
            for k, parte in enumerate(labels[i].split('–')[:2]):
                p.append(f'<text x="{cx:.1f}" y="{topo + h + 30 + k * 28}" text-anchor="middle" fill="{cores["texto"]}" '
                         f'font-size="23">{escape(parte)}</text>')
    caminho = 'M' + ' L'.join(f'{x:.1f},{y:.1f}' for x, y in pontos)
    p.append(f'<path d="{caminho}" fill="none" stroke="{cores["linha"]}" stroke-width="4" stroke-linejoin="round" stroke-linecap="round"/>')
    maior = max(range(n), key=lambda i: volumes[i])
    for i, (x, y) in enumerate(pontos):
        if i == maior:
            p.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="11" fill="{cores["linha"]}" stroke="#F28C33" stroke-width="5"/>')
        else:
            p.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="8" fill="{cores["linha"]}" stroke="{cores["borda_ponto"]}" stroke-width="2"/>')
    p.append('</svg>')
    return Markup(''.join(p))


def svg_colunas(rotulos, valores, tema, destaque=None, largura=908, altura=300):
    """Colunas simples (minutos de cardio por dia), com o valor em cima."""
    cores = CORES[tema_valido(tema)]
    n = len(rotulos)
    if not n:
        return Markup('')
    maximo = max(max(valores), 1)
    topo, base = 44, 44
    h = altura - topo - base
    passo = largura / n
    bw = min(78, passo * 0.56)
    raio = 10 if cores.get('brilho') else 4
    fonte = ' font-family="FL Mono, DejaVu Sans Mono, monospace"' if cores.get('mono') else ''
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{largura}" height="{altura}" viewBox="0 0 {largura} {altura}"{fonte}>',
         '<defs><linearGradient id="gColuna" x1="0" y1="0" x2="0" y2="1">'
         f'<stop offset="0" stop-color="{cores["barra"][0]}"/><stop offset="1" stop-color="{cores["barra"][1]}"/></linearGradient>'
         '<filter id="gBrilhoC" x="-50%" y="-20%" width="200%" height="140%"><feGaussianBlur stdDeviation="7"/></filter></defs>']
    for i, (rotulo, valor) in enumerate(zip(rotulos, valores)):
        cx = passo * (i + 0.5)
        x = cx - bw / 2
        p.append(f'<rect x="{x:.1f}" y="{topo}" width="{bw:.1f}" height="{h}" rx="{raio}" fill="{cores["fundo_barra"]}"/>')
        if valor > 0:
            hb = max(h * valor / maximo, 8)
            if cores.get('brilho'):
                p.append(f'<rect x="{x:.1f}" y="{topo + h - hb:.1f}" width="{bw:.1f}" height="{hb:.1f}" rx="{raio}" '
                         f'fill="{cores["barra"][1]}" opacity=".5" filter="url(#gBrilhoC)"/>')
            p.append(f'<rect x="{x:.1f}" y="{topo + h - hb:.1f}" width="{bw:.1f}" height="{hb:.1f}" rx="{raio}" fill="url(#gColuna)"/>')
            p.append(f'<text x="{cx:.1f}" y="{topo + h - hb - 12:.1f}" text-anchor="middle" fill="{cores["texto"]}" '
                     f'font-size="24" font-weight="700">{_decimal(valor) if valor % 1 else int(valor)}</text>')
        destaque_dia = i == destaque
        p.append(f'<text x="{cx:.1f}" y="{altura - 10}" text-anchor="middle" fill="{"#F28C33" if destaque_dia else cores["texto"]}" '
                 f'font-size="25"{" font-weight=\"800\"" if destaque_dia else ""}>{escape(rotulo)}</text>')
    p.append('</svg>')
    return Markup(''.join(p))


# ------------------------------------------- desenhos do mapa (sanitização)
_SVG_NS = '{http://www.w3.org/2000/svg}'
_TAGS_SVG = {'svg', 'g', 'path'}
_ATTRS_SVG = {'viewBox', 'width', 'height', 'd', 'fill', 'stroke', 'stroke-width', 'transform', 'stroke-linejoin', 'opacity'}
_COR = re.compile(r'^(#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\)|none|transparent)$')
_ATTR_SEGURO = re.compile(r'^[\w\s.,\-#()%]*$')


def svg_seguro(texto, limite=300_000):
    """Reconstrói o SVG do corpo (MuscleMap) só com svg/g/path e atributos
    de desenho -- nada de script, link, estilo ou recurso externo. Devolve
    um data URI pronto para <img>, ou '' se não for um SVG válido."""
    texto = str(texto or '')
    if not texto or len(texto) > limite or '<!' in texto:   # sem DOCTYPE/ENTITY
        return ''
    try:
        raiz = ElementTree.fromstring(texto)
    except ElementTree.ParseError:
        return ''

    def copiar(no):
        if not isinstance(no.tag, str) or no.tag.replace(_SVG_NS, '') not in _TAGS_SVG:
            return None
        novo = ElementTree.Element(no.tag.replace(_SVG_NS, ''))
        for nome, valor in no.attrib.items():
            if nome in _ATTRS_SVG and len(valor) < 20000 and _ATTR_SEGURO.match(valor):
                if nome in ('fill', 'stroke') and not _COR.match(valor.strip()):
                    continue
                novo.set(nome, valor)
        for filho in list(no)[:2000]:
            copia = copiar(filho)
            if copia is not None:
                novo.append(copia)
        return novo

    limpo = copiar(raiz)
    if limpo is None or limpo.tag != 'svg':
        return ''
    limpo.set('xmlns', 'http://www.w3.org/2000/svg')
    conteudo = ElementTree.tostring(limpo, encoding='utf-8')
    return 'data:image/svg+xml;base64,' + base64.b64encode(conteudo).decode('ascii')


def _cor_segura(valor, padrao='#F28C33'):
    valor = _txt(valor, 40)
    return valor if _COR.match(valor) else padrao


# ------------------------------------------------------------------ artes
def contexto_calendario(dados, tema):
    """Resumo do mês (botão compartilhar do Calendário)."""
    tema = tema_valido(tema)
    mes_ano = _txt(dados.get('mesAno'), 40)                     # "Novembro de 2026"
    mes, _, ano = mes_ano.partition(' de ')
    mes_idx = MESES.index(mes.lower()) if mes.lower() in MESES else None
    selo = f'#{SIGLAS[mes_idx]}{ano}' if mes_idx is not None and ano.isdecimal() else '#FITLOG'
    titulo = mes.capitalize() if mes else 'Meu mês'
    ctx = _base(tema, 'Resumo do mês', titulo, f'Seus treinos em {mes.lower()} de {ano}' if mes and ano else '',
                selo, _txt(dados.get('nomeUsuario'), 40))

    semanas = []
    for semana in _lista(dados.get('semanas'), 6):
        linha = [{'numero': int(_num(d.get('numero'))), 'treinou': bool(d.get('treinou'))} if isinstance(d, dict) else None
                 for d in _lista(semana, 7)]
        semanas.append(linha + [None] * (7 - len(linha)))
    dias_mes = sum(1 for s in semanas for d in s if d)
    dias, _ = _numero(dados.get('diasTreinados'))
    seq, seq_un = _numero(dados.get('sequencia'))
    vol, vol_un = _numero(dados.get('volumeKg'))
    semanas_ativas = sum(1 for s in semanas if any(d and d['treinou'] for d in s))
    progresso = min(1.0, _num(dias) / dias_mes) if dias_mes else 0

    ctx['kpis'] = [
        {'rotulo': 'Treinos', 'valor': dias, 'unidade': 'dias', 'legenda': f'de {dias_mes} dias no mês' if dias_mes else '', 'anel': progresso},
        {'rotulo': 'Sequência', 'valor': seq, 'unidade': seq_un, 'legenda': 'dias seguidos até hoje', 'icone': 'fogo'},
        {'rotulo': 'Volume', 'valor': vol, 'unidade': (vol_un + ' kg').strip(), 'legenda': 'levantados no mês', 'icone': 'halter'},
        {'rotulo': 'Semanas ativas', 'valor': str(semanas_ativas), 'unidade': f'de {len(semanas)}', 'legenda': 'com treino', 'icone': 'calendario'},
    ]
    ctx['paineis'] = [{'tipo': 'calendario', 'titulo': 'Calendário', 'icone': 'calendario', 'semanas': semanas}]
    evo = dados.get('evolucao') if isinstance(dados.get('evolucao'), dict) else None
    if evo and len(_lista(evo.get('labels'))) >= 2:
        ctx['paineis'].append({
            'tipo': 'grafico', 'titulo': 'Evolução do volume', 'icone': 'grafico', 'fixo': True,
            'subtitulo': _txt(evo.get('subtitulo'), 40),
            'svg': svg_evolucao(evo['labels'], [evo.get('cargas')], evo.get('volumes'), tema),
            'legenda': [('barra', '', 'Carga média (kg)'), ('linha', '', 'Volume total (kg)')],
        })
    return ctx


def contexto_estatisticas(dados, tema):
    """Volume por músculo (período do cartão)."""
    tema = tema_valido(tema)
    frase = _txt(dados.get('periodo'), 60)
    musculos = [(_txt(m.get('nome'), 30), _num(m.get('volume'))) for m in _lista(dados.get('musculos'), 40)
                if isinstance(m, dict) and _num(m.get('volume')) > 0]
    musculos.sort(key=lambda m: -m[1])
    total = sum(v for _, v in musculos)
    ctx = _base(tema, 'Estatísticas', 'Volume por músculo', frase[:1].upper() + frase[1:], _selo_periodo(frase),
                _txt(dados.get('nomeUsuario'), 40))
    if not musculos:
        return ctx
    nome1, vol1 = musculos[0]
    pct = vol1 / total
    tot_v, tot_u = formatar_kg(total)
    ctx['kpis'] = [
        {'rotulo': 'Mais treinado', 'valor': nome1, 'legenda': f'{pct * 100:.0f}% do volume', 'anel': pct, 'compacto': True},
        {'rotulo': 'Volume total', 'valor': tot_v, 'unidade': tot_u, 'legenda': 'somando os músculos', 'icone': 'halter'},
        {'rotulo': 'Músculos', 'valor': str(len(musculos)), 'unidade': 'grupos', 'legenda': 'com volume no período', 'icone': 'grafico'},
    ]
    periodo = _kpi_periodo(frase)
    if periodo:
        ctx['kpis'].append(periodo)
    itens = []
    for i, (nome, vol) in enumerate(musculos[:8]):
        v, u = formatar_kg(vol)
        itens.append({'marcador': str(i + 1), 'nome': nome, 'valor': f'{v} {u}', 'nota': f'{vol / total * 100:.0f}%', 'barra': vol / vol1})
    ctx['paineis'] = [{'tipo': 'lista', 'titulo': 'Ranking dos músculos', 'icone': 'grafico', 'itens': itens, 'barras': True}]
    return ctx


# Gráfico sozinho abaixo dos KPIs: ocupa o espaço até o rodapé.
ALTURA_GRAFICO_EVOLUCAO = 520


def contexto_evolucao(dados, tema):
    """Evolução do volume (treino, período e modo do gráfico na tela): KPIs e o
    gráfico de carga média e volume (a lista por treino saiu: não cabia)."""
    tema = tema_valido(tema)
    cores = CORES[tema]
    frase = _txt(dados.get('periodo'), 60)
    treino = _txt(dados.get('treino'), 40) or 'Todos os treinos'
    por_treino = 'treino' in _txt(dados.get('modo'), 20)
    grafico = dados.get('grafico') if isinstance(dados.get('grafico'), dict) else {}
    labels = _lista(grafico.get('labels'), 60)
    barras = [b for b in _lista(grafico.get('barras'), 6) if isinstance(b, dict)]
    volumes = [_num(v) for v in _lista(grafico.get('volumes'), 60)]
    ctx = _base(tema, 'Evolução', 'Evolução do volume',
                ' · '.join(x for x in (treino, 'por treino' if por_treino else 'por semana', frase) if x),
                _selo_periodo(frase), _txt(dados.get('nomeUsuario'), 40))
    com_treino = sum(1 for v in volumes if v > 0)
    tot_v, tot_u = formatar_kg(sum(volumes))
    maior_v, maior_u = formatar_kg(max(volumes) if volumes else 0)
    ctx['kpis'] = [
        {'rotulo': 'Rodadas' if por_treino else 'Semanas', 'valor': str(len(volumes)), 'unidade': 'rodadas' if por_treino else 'semanas',
         'legenda': f'{com_treino} com treino', 'anel': (com_treino / len(volumes)) if volumes else 0},
        {'rotulo': 'Volume total', 'valor': tot_v, 'unidade': tot_u, 'legenda': 'levantados no período', 'icone': 'halter'},
        {'rotulo': 'Maior ' + ('rodada' if por_treino else 'semana'), 'valor': maior_v, 'unidade': maior_u, 'legenda': 'de volume', 'icone': 'fogo'},
        {'rotulo': 'Treino', 'valor': treino.split(' · ')[0].replace('Todos os treinos', 'Todos'),
         'legenda': 'por treino' if por_treino else 'por semana', 'icone': 'calendario', 'compacto': True},
    ]
    series = [[_num(v) for v in _lista(b.get('valores'), 60)] for b in barras]
    if len(labels) >= 2:
        if len(series) > 1:
            legenda = [('quadrado', cores['series'][j % len(cores['series'])], _txt(b.get('rotulo'), 20)) for j, b in enumerate(barras)]
        else:
            legenda = [('barra', '', 'Carga média (kg)')]
        ctx['paineis'].append({
            'tipo': 'grafico', 'titulo': 'Carga média e volume total', 'icone': 'grafico',
            'svg': svg_evolucao(labels, series, volumes, tema, altura=ALTURA_GRAFICO_EVOLUCAO,
                                raiz=bool(grafico.get('escalaRaiz')) and len(series) > 1, linhas_grade=5),
            'legenda': legenda + [('linha', '', 'Volume total (kg)')],
        })
    return ctx


def contexto_mapa(dados, tema):
    """Mapa muscular (aba e semana que estão na tela)."""
    tema = tema_valido(tema)
    titulo = _txt(dados.get('titulo'), 40) or 'Mapa muscular'
    recuperacao = 'recupera' in titulo.lower()
    ctx = _base(tema, 'Mapa muscular', titulo, _txt(dados.get('subtitulo'), 60),
                '#RECUPERAÇÃO' if recuperacao else '#SÉRIES', _txt(dados.get('nomeUsuario'), 40))
    corpos = [s for s in (svg_seguro(x) for x in _lista(dados.get('svgs'), 2)) if s]
    legenda = [('quadrado', _cor_segura(it.get('cor')), _txt(it.get('texto'), 24))
               for it in _lista(dados.get('legenda'), 6) if isinstance(it, dict) and it.get('texto')]
    if corpos:
        ctx['paineis'].append({'tipo': 'mapa', 'titulo': 'Frente e costas', 'icone': 'corpo', 'corpos': corpos, 'legenda': legenda, 'fixo': True})
    itens = [{'cor': _cor_segura(it.get('cor')), 'nome': _txt(it.get('nome'), 30), 'valor': _txt(it.get('valor'), 24),
              'nota': _txt(it.get('nota'), 24), 'classe': 'sobe' if '✓' in str(it.get('nota') or '') else ''}
             for it in _lista(dados.get('linhas'), 8) if isinstance(it, dict) and it.get('nome')]
    rodape = _txt(dados.get('rodape'), 160)
    if itens or rodape:
        ctx['paineis'].append({'tipo': 'lista', 'titulo': 'Ainda descansando' if recuperacao else 'Músculos da semana',
                               'icone': 'ondas', 'itens': itens[:6], 'nota_rodape': rodape})
    return ctx


def contexto_cardio(dados, tema):
    """Cardio da semana (segunda a domingo)."""
    tema = tema_valido(tema)
    dias = [d for d in _lista(dados.get('dias'), 7) if isinstance(d, dict)]
    minutos = _num(dados.get('minutos'))
    sessoes = int(_num(dados.get('sessoes')))
    ativos = sum(1 for d in dias if _num(d.get('minutos')) > 0)
    ctx = _base(tema, 'Cardio', 'Cardio da semana', 'De segunda a domingo', '#CARDIO', _txt(dados.get('nomeUsuario'), 40))
    ctx['kpis'] = [
        # 150 min por semana: atividade aeróbica moderada recomendada pela OMS para adultos
        {'rotulo': 'Minutos', 'valor': f'{minutos:.0f}', 'unidade': 'min', 'legenda': 'de 150 min recomendados', 'anel': min(1.0, minutos / 150)},
        {'rotulo': 'Distância', 'valor': _txt(dados.get('km'), 10) or '0', 'unidade': 'km', 'legenda': 'na semana', 'icone': 'fogo'},
        {'rotulo': 'Sessões', 'valor': str(sessoes), 'unidade': 'sessão' if sessoes == 1 else 'sessões', 'legenda': 'registradas', 'icone': 'coracao'},
        {'rotulo': 'Dias ativos', 'valor': str(ativos), 'unidade': f'de {len(dias) or 7}', 'legenda': 'com cardio', 'icone': 'calendario'},
    ]
    if dias:
        hoje = next((i for i, d in enumerate(dias) if d.get('hoje')), None)
        ctx['paineis'].append({'tipo': 'svg', 'titulo': 'Minutos por dia', 'icone': 'grafico', 'fixo': True,
                               'svg': svg_colunas([_txt(d.get('rotulo'), 4) for d in dias], [_num(d.get('minutos')) for d in dias],
                                                  tema, destaque=hoje)})
    recentes = [r for r in _lista(dados.get('recentes'), 3) if isinstance(r, dict)]
    if recentes:
        ctx['paineis'].append({'tipo': 'lista', 'titulo': 'Sessões recentes', 'icone': 'coracao',
                               'itens': [{'cor': '#F28C33', 'nome': _txt(r.get('nome'), 26), 'valor': _txt(r.get('resumo'), 30),
                                          'nota': _txt(r.get('data'), 8)} for r in recentes]})
    return ctx


# Lista do treino: até 10 exercícios cabem abaixo dos KPIs; passando
# disso, 9 e uma linha "+ N exercícios".
EXERCICIOS_NA_ARTE = 10


def _carga_kg(valor):
    """'42.5' -> '42,5 kg'."""
    return _decimal(_num(valor)) + ' kg'


def _resumo_exercicio(ex):
    """'4 × 10–12 · até 40 kg' (musculação) ou '30:00 · 5 km' (cardio, tempo em mm:ss)."""
    if ex.get('cardio') is True:
        km = _num(ex.get('km'))
        tempo = _txt(ex.get('minutos'), 6)
        if tempo and ':' not in tempo:
            tempo += ' min'  # formato antigo (só minutos)
        return ' · '.join([tempo] + ([_decimal(km) + ' km'] if km > 0 else []))
    series, reps, carga = _txt(ex.get('series'), 3), _txt(ex.get('reps'), 9), _txt(ex.get('carga'), 8)
    partes = []
    if series and reps:
        partes.append(f'{series} × {reps}')
    elif series:
        partes.append(series + (' série' if series == '1' else ' séries'))
    elif reps:
        partes.append(reps + ' reps')
    if carga and _num(carga) > 0:
        partes.append(('até ' if ex.get('cargaVaria') is True else '') + _carga_kg(carga))
    return ' · '.join(partes)


def contexto_treino(dados, tema):
    """Treino recém-salvo (resumo do registrar treino): tempo, exercícios,
    volume, recordes e a lista do que foi feito."""
    tema = tema_valido(tema)
    nome_treino = _txt(dados.get('treino'), 34) or 'Treino'
    data = _txt(dados.get('data'), 40)
    data = data[:1].upper() + data[1:]
    # nome curto vira o título; longo vai para a linha de baixo (o título corta com "…")
    if len(nome_treino) <= 20:
        titulo, subtitulo = nome_treino, data
    else:
        # sem o dia da semana, para a linha caber na arte
        titulo, subtitulo = 'Treino concluído', ' · '.join(x for x in (nome_treino, data.split(', ')[-1]) if x)
    exercicios = [e for e in _lista(dados.get('exercicios'), 60) if isinstance(e, dict) and _txt(e.get('nome'), 60)]
    recordes = sum(1 for e in exercicios if e.get('recorde') is True)
    ctx = _base(tema, 'Treino', titulo, subtitulo, '#RECORDE' if recordes else '#TREINO', _txt(dados.get('nomeUsuario'), 40))
    tempo = _txt(dados.get('tempo'), 10)
    com_tempo = _num(dados.get('tempoSegundos')) > 0 and tempo
    vol_v, vol_u = formatar_kg(dados.get('volume'))
    series = sum(int(_num(e.get('series'))) for e in exercicios if e.get('cardio') is not True)
    ctx['kpis'] = [
        {'rotulo': 'Tempo', 'valor': tempo if com_tempo else '—', 'legenda': 'de treino' if com_tempo else 'sem cronômetro', 'icone': 'relogio'},
        {'rotulo': 'Exercícios', 'valor': str(len(exercicios)), 'unidade': 'feito' if len(exercicios) == 1 else 'feitos',
         'legenda': 'registrados', 'icone': 'halter'},
        {'rotulo': 'Volume', 'valor': vol_v, 'unidade': vol_u, 'legenda': 'levantados no treino', 'icone': 'fogo'},
        {'rotulo': 'Recordes', 'valor': str(recordes), 'unidade': 'novo' if recordes == 1 else 'novos',
         'legenda': 'carga acima da maior', 'icone': 'trofeu'} if recordes else
        {'rotulo': 'Séries', 'valor': str(series), 'unidade': 'série' if series == 1 else 'séries', 'legenda': 'no treino', 'icone': 'ondas'},
    ]
    if exercicios:
        cabe = EXERCICIOS_NA_ARTE if len(exercicios) <= EXERCICIOS_NA_ARTE else EXERCICIOS_NA_ARTE - 1
        itens = [{'marcador': str(i + 1), 'nome': _txt(e.get('nome'), 60), 'valor': _resumo_exercicio(e),
                  'nota': '▲ recorde' if e.get('recorde') is True else '', 'classe': 'sobe' if e.get('recorde') is True else ''}
                 for i, e in enumerate(exercicios[:cabe])]
        resto = len(exercicios) - cabe
        ctx['paineis'].append({'tipo': 'lista', 'titulo': 'O que foi feito', 'icone': 'halter', 'itens': itens,
                               'folgada': len(itens) <= 7,
                               'nota_rodape': f'+ {resto} exercício{"s" if resto > 1 else ""} no treino' if resto > 0 else ''})
    return ctx


_IMAGEM = re.compile(r'^data:image/(?:png|webp);base64,(?=iVBORw0KGgo|UklGR)[A-Za-z0-9+/]+={0,2}$')


def _data_curta(valor):
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', str(valor or ''))
    return f'{m.group(3)}/{m.group(2)}/{m.group(1)}' if m else ''


def contexto_avaliacao(dados, tema):
    """Avaliação Física: o corpo 3D (foto que a tela tira, fundo transparente)
    e as medidas. Com `anterior` (modo Comparar), antes e depois."""
    data, anterior = _data_curta(dados.get('data')), _data_curta(dados.get('anterior'))
    comparar = bool(anterior)
    ctx = _base(tema, 'Avaliação física', 'Antes e depois' if comparar else 'Minhas medidas',
                f'{anterior} e {data}' if comparar else data, '#EVOLUÇÃO' if comparar else '#MEDIDAS',
                _txt(dados.get('nomeUsuario'), 40))
    imagem = str(dados.get('imagem') or '')
    linhas = []
    for m in _lista(dados.get('medidas'), 10):
        if not isinstance(m, dict) or not m.get('nome') or _num(m.get('valor')) <= 0:
            continue
        valor, antes = round(_num(m.get('valor')), 1), round(_num(m.get('antes')), 1)
        linha = {'nome': _txt(m.get('nome'), 20), 'valor': _decimal(valor), 'unidade': _txt(m.get('unidade'), 4)}
        if comparar and antes > 0:
            dif = round(valor - antes, 1)
            linha.update(antes=_decimal(antes), dif='igual' if not dif else ('+' if dif > 0 else '−') + _decimal(abs(dif)))
        linhas.append(linha)
    ctx['avaliacao'] = {'imagem': imagem if _IMAGEM.match(imagem) else '', 'linhas': linhas, 'comparar': comparar,
                        'data': data, 'anterior': anterior}
    return ctx


CONTEXTOS = {
    'avaliacao': contexto_avaliacao,
    'calendario': contexto_calendario,
    'estatisticas': contexto_estatisticas,
    'evolucao': contexto_evolucao,
    'mapa': contexto_mapa,
    'cardio': contexto_cardio,
    'treino': contexto_treino,
}


# ------------------------------------------------------------- HTML e PNG
@lru_cache(maxsize=16)
def _ler_estatico(caminho):
    with open(caminho, 'rb') as arquivo:
        conteudo = arquivo.read()
    tipo = 'image/webp' if caminho.endswith('.webp') else 'image/png'
    return f'data:{tipo};base64,' + base64.b64encode(conteudo).decode('ascii')


def _data_uri(caminho_relativo):
    return _ler_estatico(os.path.join(current_app.static_folder, caminho_relativo))


def _url_estatico(caminho_relativo):
    """URL versionada do arquivo estático (static_v do app; url_for se não houver)."""
    static_v = current_app.jinja_env.globals.get('static_v')
    return static_v(caminho_relativo) if static_v else url_for('static', filename=caminho_relativo)


FONTE_INTER = 'vendor/inter/inter-latin-wght-normal.woff2'
FONTE_MONO = 'vendor/dejavu-mono/DejaVuSansMono-latin.woff2'
SCRIPT_CAPTURA = 'vendor/snapdom/snapdom.js'
LOGO = 'img/compartilhar/logo.webp'
# Rock e Tech (fundos escuros): logo com as cores trocadas -- letras brancas e
# contorno escuro, o laranja igual.
LOGO_ESCURO = 'img/compartilhar/logob.webp'
LOGOS = {'claro': LOGO, 'tech': LOGO_ESCURO, 'rock': LOGO_ESCURO}


def montar_html(tipo, dados, tema, embutir=True):
    """HTML completo da arte.

    embutir=True (serviço de imagens): fundo e logo embutidos (data:), sem
    script -- o Chromium do serviço desenha sem acessar a rede.
    embutir=False (celular do aluno): fundo, logo e fontes por URL do
    próprio site (ficam no cache do navegador) e o script de captura, que
    roda dentro do quadro invisível montado por static/js/fitlog-share.js."""
    if tipo not in CONTEXTOS:
        raise ValueError(f'tipo de arte desconhecido: {tipo}')
    tema = tema_valido(tema)
    ctx = CONTEXTOS[tipo](dados if isinstance(dados, dict) else {}, tema)
    fundo = f'img/compartilhar/fundo-{tema}.webp'
    logo = LOGOS[tema]
    if embutir:
        ctx.update(fundo=_data_uri(fundo), logo=_data_uri(logo))
    else:
        ctx.update(fundo=_url_estatico(fundo), logo=_url_estatico(logo),
                   fonte_inter=_url_estatico(FONTE_INTER), fonte_mono=_url_estatico(FONTE_MONO),
                   script_captura=_url_estatico(SCRIPT_CAPTURA))
    return render_template('compartilhar/arte.html', **ctx)


def _renderizar_remoto(html, url, token):
    try:
        resposta = requests.post(url.rstrip('/') + '/render', json={'html': html, 'largura': LARGURA, 'altura': ALTURA},
                                 headers={'X-Render-Token': token}, timeout=(3, 25))
    except requests.RequestException as erro:
        raise ArteIndisponivel(str(erro)) from erro
    if resposta.status_code != 200 or resposta.headers.get('Content-Type', '').split(';')[0] != 'image/png':
        raise ArteIndisponivel(f'serviço de imagens respondeu {resposta.status_code}')
    return resposta.content


def _renderizar_local(html):  # pragma: no cover - só em desenvolvimento, sem RENDER_URL
    """Sem serviço configurado (desenvolvimento): usa o Playwright da máquina,
    se estiver instalado. Em produção o web não tem Chromium -- lá é sempre
    o serviço de imagens."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as erro:
        raise ArteIndisponivel('serviço de imagens não configurado (RENDER_URL)') from erro
    with sync_playwright() as p:
        navegador = p.chromium.launch()
        try:
            pagina = navegador.new_page(viewport={'width': LARGURA, 'height': ALTURA}, java_script_enabled=False)
            pagina.route('**/*', lambda rota: rota.abort())
            pagina.set_content(html, wait_until='load')
            return pagina.screenshot(type='png')
        finally:
            navegador.close()


def gerar_png(tipo, dados, tema):
    """PNG (bytes) da arte. Levanta ArteIndisponivel se não der para gerar."""
    html = montar_html(tipo, dados, tema)
    url = os.environ.get('RENDER_URL', '').strip()
    token = os.environ.get('RENDER_TOKEN', '').strip()
    if url and token:
        return _renderizar_remoto(html, url, token)
    if current_app.config.get('TESTING') or os.environ.get('FLASK_ENV') == 'production':
        raise ArteIndisponivel('serviço de imagens não configurado (RENDER_URL/RENDER_TOKEN)')
    return _renderizar_local(html)
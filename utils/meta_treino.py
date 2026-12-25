"""Meta de um exercício da ficha (lote 6b, T4): carga, repetições e séries.

Formulário (modal "Editar treino", fichas do aluno e do professor): por
exercício marcado, três campos opcionais com a mesma chave da observação,
na ordem do registro do treino -- meta_carga_<chave>, meta_reps_<chave> e
meta_series_<chave>. Repetições é um número só (grava min = max); o
formato antigo com faixa (meta_reps_min_<chave> / meta_reps_max_<chave>)
continua aceito.
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from utils.validators import CARGA_TREINO_MAX, ler_numero

SERIES_MAX = 10
REPS_MAX = 100
CARGA_MAX = CARGA_TREINO_MAX  # a mesma do registro do treino


def _inteiro(valor, minimo, maximo):
    n = ler_numero(valor)
    if n is None or n != int(n):
        return None
    n = int(n)
    return n if minimo <= n <= maximo else None


def normalizar_meta(series, reps_min, reps_max):
    """Valida e arruma uma meta. Devolve (series, reps_min, reps_max), com
    None no que não vale. Faixa invertida ("12 a 10") é desinvertida; só um
    lado preenchido vira número fixo (min = max)."""
    s = _inteiro(series, 1, SERIES_MAX)
    rmin = _inteiro(reps_min, 1, REPS_MAX)
    rmax = _inteiro(reps_max, 1, REPS_MAX)
    if rmin is None:
        rmin = rmax
    if rmax is None:
        rmax = rmin
    if rmin is not None and rmax is not None and rmin > rmax:
        rmin, rmax = rmax, rmin
    return s, rmin, rmax


def normalizar_carga(valor):
    """Carga da meta em kg ("14", "14,5", "14.5") -> float com 1 casa, ou
    None (vazio, inválido, zero ou acima do máximo)."""
    if valor is None:
        return None
    texto = str(valor).strip().replace(',', '.')
    if not texto:
        return None
    try:
        n = Decimal(texto)
    except InvalidOperation:
        return None
    if not n.is_finite() or n <= 0 or n > Decimal(str(CARGA_MAX)):
        return None
    return float(n.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP))


def _conferir_campo(form, campo, rotulo, maximo, inteiro):
    """ValueError se o campo foi preenchido com algo que não serve. Vazio e
    zero (o texto de exemplo do campo) são "sem meta"."""
    texto = (form.get(campo) or '').strip()
    n = ler_numero(texto)
    if texto and (n is None or not 0 <= n <= maximo or (inteiro and n != int(n))):
        faixa = f'um número inteiro até {maximo}' if inteiro else f'até {maximo} kg'
        raise ValueError(f'Nada foi salvo. A meta de {rotulo} "{texto[:12]}" não vale: use {faixa}.')


def parse_meta_form(form, chaves):
    """{chave: (series, reps_min, reps_max, carga)} para as chaves com alguma
    meta. ValueError, com o texto para a pessoa, se um valor digitado não
    servir: antes a meta sumia em silêncio, com mensagem de sucesso."""
    metas = {}
    for chave in chaves:
        _conferir_campo(form, f'meta_carga_{chave}', 'carga', CARGA_MAX, inteiro=False)
        _conferir_campo(form, f'meta_reps_{chave}', 'repetições', REPS_MAX, inteiro=True)
        _conferir_campo(form, f'meta_series_{chave}', 'séries', SERIES_MAX, inteiro=True)
        if f'meta_reps_{chave}' in form:
            reps = form.get(f'meta_reps_{chave}')
            reps_min = reps_max = reps
        else:  # formato antigo, com faixa
            reps_min = form.get(f'meta_reps_min_{chave}')
            reps_max = form.get(f'meta_reps_max_{chave}')
        meta = normalizar_meta(form.get(f'meta_series_{chave}'), reps_min, reps_max)
        meta = meta + (normalizar_carga(form.get(f'meta_carga_{chave}')),)
        if any(v is not None for v in meta):
            metas[chave] = meta
    return metas


def _faixa(reps_min, reps_max):
    """(min, max) em ordem e com um lado só virando número fixo -- vale
    também para valores que chegaram ao banco sem passar pelo formulário."""
    if reps_min is None:
        reps_min = reps_max
    if reps_max is None:
        reps_max = reps_min
    if reps_min is not None and reps_min > reps_max:
        reps_min, reps_max = reps_max, reps_min
    return reps_min, reps_max


def formatar_reps(reps_min, reps_max):
    reps_min, reps_max = _faixa(reps_min, reps_max)
    if reps_min is None:
        return ''
    if reps_max == reps_min:
        return str(reps_min)
    return f'{reps_min}–{reps_max}'


def formatar_carga(carga):
    """14.0 -> '14 kg', 14.5 -> '14,5 kg', None/0 -> ''."""
    if carga is None:
        return ''
    try:
        n = float(carga)
    except (TypeError, ValueError):
        return ''
    if n <= 0:
        return ''
    texto = f'{n:.1f}'.rstrip('0').rstrip('.').replace('.', ',')
    return f'{texto} kg'


def formatar_meta(series, reps_min, reps_max, carga=None):
    """'4 × 12 · 14 kg', '4 × 10–12', '4 × 10', '4 séries', '10–12 reps',
    '14 kg' ou ''."""
    reps = formatar_reps(reps_min, reps_max)
    if series and reps:
        texto = f'{series} × {reps}'
    elif series:
        texto = f'{series} série' + ('s' if series != 1 else '')
    elif reps:
        texto = f'{reps} reps'
    else:
        texto = ''
    kg = formatar_carga(carga)
    if kg:
        return f'{texto} · {kg}' if texto else kg
    return texto


def meta_para_json(series, reps_min, reps_max, carga=None):
    """Formato usado no JavaScript do editor (CT_TREINO_METAS)."""
    return {'s': series, 'min': reps_min, 'max': reps_max,
            'c': float(carga) if carga is not None else None}


def sugestao_progressao(ultimas_series, reps_min, reps_max):
    """Dica de progressão (R3): todas as séries da última sessão chegaram ao
    topo da meta de repetições, com carga > 0 -> sugere aumentar a carga.

    ultimas_series: lista de objetos/dicts com .carga e .repeticoes (a
    última sessão do exercício). Devolve o incremento sugerido em kg
    (2.5, ou 1.0 para cargas abaixo de 10 kg) ou None.
    """
    alvo = _faixa(reps_min, reps_max)[1]
    if not alvo or not ultimas_series:
        return None

    def campo(s, nome):
        return s.get(nome) if isinstance(s, dict) else getattr(s, nome, None)

    cargas = [campo(s, 'carga') for s in ultimas_series]
    reps = [campo(s, 'repeticoes') for s in ultimas_series]
    if any(c is None or c <= 0 for c in cargas) or any(r is None for r in reps):
        return None
    if min(reps) < alvo:
        return None
    return 2.5 if max(cargas) >= 10 else 1.0

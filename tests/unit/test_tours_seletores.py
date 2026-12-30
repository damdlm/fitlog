"""Todo passo de tutorial aponta para algo que existe nas telas.

O motor (static/js/fl-tour-core.js) pula em silêncio o passo cujo elemento
não existe -- de propósito, porque muita coisa depende do perfil. O efeito
ruim: renomear um id ou um item do menu fazia o passo sumir sem ninguém
perceber (o "Início" sumiu assim no computador). Aqui isso quebra o teste.
"""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
# Criados pelo FullCalendar, não aparecem no nosso código.
DE_BIBLIOTECA = {'fc-toolbar', 'fc-daygrid-day-number', 'fc-daygrid-event'}


def _ler(p):
    return p.read_text(encoding='utf-8').replace('\r\n', '\n')


TOURS = sorted((RAIZ / 'static/js').glob('*-tour.js'))
TELAS = '\n'.join(_ler(p) for p in (RAIZ / 'templates').rglob('*.html')) + '\n'.join(
    _ler(p) for p in (RAIZ / 'static/js').rglob('*.js') if not p.name.endswith('-tour.js'))


def _seletores(src):
    for trecho in re.findall(r"element:\s*(\[[^\n]*\]|[^\n]*'),?\n", src):
        yield from re.findall(r"'([^'\n]*[.#][^'\n]*)'", trecho)


@pytest.mark.parametrize('arquivo', TOURS, ids=lambda p: p.name)
def test_ids_e_classes_dos_passos_existem(arquivo):
    seletores = list(_seletores(_ler(arquivo)))
    assert seletores
    for sel in seletores:
        limpo = re.sub(r'\[[^\]]*\]', '', sel)
        for nome in re.findall(r'[.#]([A-Za-z][\w-]*)', limpo):
            assert nome in DE_BIBLIOTECA or re.search(r'(?<![\w-])' + re.escape(nome) + r'(?![\w-])', TELAS), \
                f'{arquivo.name}: "{sel}" não existe mais em nenhuma tela'


def test_itens_do_menu_existem_com_o_mesmo_nome():
    src = _ler(RAIZ / 'static/js/index-tour.js')
    base = _ler(RAIZ / 'templates/base.html')
    rotulos = re.findall(r"noMenu\('([^']+)'\)", src)
    assert len(rotulos) >= 7
    for r in rotulos:
        assert re.search(r'mega-trigger[^\n]*aria-label="' + re.escape(r) + '"', base), r


def test_toda_tela_com_tutorial_liga_o_botao():
    """Botão "?" sem o tour (ou com o id trocado) não faria nada ao tocar."""
    ligados = set(re.findall(r"(?:ligarBotao|getElementById)\('(btnTour\w+)'", '\n'.join(_ler(p) for p in TOURS)))
    botoes = set(re.findall(r'id="(btnTour\w+)"', '\n'.join(_ler(p) for p in (RAIZ / 'templates').rglob('*.html'))))
    assert botoes == ligados

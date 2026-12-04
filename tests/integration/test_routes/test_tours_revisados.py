"""Tours revistos (dez/2026) das telas Registrar treino e Estatísticas.

Versão v2 (abrem de novo uma vez para quem viu o antigo), passeio novo do
pré-início (Selecionar dados), passos do modo treino no desktop (3
painéis) e o motor pegando o elemento na hora de destacar (o painel
central do desktop é redesenhado e trocava o nó destacado).
"""


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


def test_motor_usa_versao_e_elemento_atual():
    core = _ler('static/js/fl-tour-core.js')
    assert "':' + (cfg.versao || 'v1') + ':'" in core
    assert 'copia.element = function () { return primeiroVisivel(passo.element) || el; };' in core


def test_registrar_treino_v2_com_preinicio_e_desktop():
    src = _ler('static/js/registrar-treino-tour.js')
    assert "versao: 'v2'" in src
    assert 'preinicio: passosPreInicio' in src
    for sel in ("'#preInicioTreinoOverlay .pre-inicio-lista'", "'#preInicioFonte'", "'#preInicioBtnPlay'",
                "'#top-save-bar'", "'.mt3-lista'", "'.mt3-centro'", "'#btnCancelarTreino'"):
        assert f'element: {sel}' in src, sel
    # o alerta de "treino realizado hoje" não ganha o passeio do pré-início
    assert "!document.getElementById('preInicioEdicao')" in src
    # passos que viraram um só (cartão, minimizar) não voltam
    assert "title: 'Valores do último treino'" not in src and "title: 'Passo a passo'" not in src


def test_estatisticas_v2_cobre_as_secoes():
    src = _ler('static/js/estatisticas-tour.js')
    assert "versao: 'v2'" in src
    for sel in ("'.est-atalhos'", "'#mapaMuscular .card-header'", "'#volumeMusculo .card-header'",
                "'#filtrosEvolucao'", "'#cardioSemana .card-header'", "'#btnCompartilharMapa'"):
        assert f'element: {sel}' in src, sel
    assert "title: 'Como ler o gráfico'" in src
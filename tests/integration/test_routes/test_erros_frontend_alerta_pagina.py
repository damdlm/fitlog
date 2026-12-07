"""Erros vistos no relatório de erros do site (07/12/2026):

- "null is not an object (evaluating 'this._element')" no _destroyElement do
  Bootstrap: o mesmo alerta fechado duas vezes ("x" + timer ou toque fora).
- "Gerador de imagem indisponível." como promessa rejeitada sem tratamento
  na tela Editar minha página, ao fechar o modal (iframe em about:blank).
"""


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read()


def test_alerta_barra_o_segundo_fechar():
    base = _ler('templates/base.html').replace('\r\n', '\n')
    bloco = base.split("el.addEventListener('close.bs.alert', function (ev) {")[1].split('});')[0]
    assert 'if (el.dataset.fechando) {' in bloco and 'ev.preventDefault();' in bloco
    assert "el.dataset.fechando = '1';" in bloco and 'clearTimeout(timer);' in bloco
    assert "if (!document.body.contains(el) || el.dataset.fechando) return;" in base


def test_gerador_de_imagem_sem_promessa_solta():
    html = _ler('templates/professor/_modal_ver_pagina.html')
    funcao = html.split('function iniciarImagem(forcar) {')[1].split('\n    }\n')[0]
    assert "throw new Error('Gerador de imagem indisponível.');" in funcao
    assert 'return Promise.reject' not in funcao
    assert "imagemPromise.catch(function () {" in funcao
    carga = html.split("frame.addEventListener('load', function () {")[-1].split('});')[0]
    assert "if (!frame.src || frame.src === 'about:blank') {" in carga
/**
 * Peso de hoje (opcional) no resumo que abre depois de salvar o treino.
 *
 * - Vem preenchido com a última pesagem; − e + ajustam 0,1 kg; tocar no
 *   número abre o teclado. Peso com 3 casas (static/js/modules/peso-campo.js).
 * - "Salvar peso" grava a pesagem de hoje (POST /api/pesagens, origem
 *   'treino') e o card vira uma linha de confirmação com a média de 7 dias.
 * - "Agora não" fecha e não pergunta de novo nesse dia (no aparelho).
 * - Já pesou hoje: aparece direto a confirmação (com "alterar").
 * - Não aparece ao editar um treino já salvo nem num treino de outra data.
 * - Sem internet (ou erro), o card simplesmente não aparece.
 *
 * Regras de peso e média: services/peso_service.py.
 */
(function () {
    'use strict';

    var P = window.FitLogPeso;
    if (!P) return;

    function el(id) { return document.getElementById(id); }
    function usuario() {
        var m = document.querySelector('meta[name="fitlog-user-id"]');
        return (m && m.getAttribute('content')) || '';
    }
    function chaveDispensa(dia) { return 'fitlog:pesoDispensado:' + usuario() + ':' + dia; }
    function dispensadoHoje(dia) {
        try { return window.localStorage.getItem(chaveDispensa(dia)) === '1'; } catch (e) { return false; }
    }
    function dispensar(dia) {
        try { window.localStorage.setItem(chaveDispensa(dia), '1'); } catch (e) { /* só nesta tela */ }
    }

    var fmt = P.fmt, fmtVar = P.fmtVar, fmtData = P.fmtData;

    var estado = { dia: null, resumo: null };

    function linhaTendencia(t) {
        if (!t || t.media7 == null) return '';
        var txt = 'Média 7 dias: ' + fmt(t.media7) + ' kg';
        if (t.variacao != null && t.dias_comparados) {
            txt += ' (' + fmtVar(t.variacao) + ' em ' + t.dias_comparados + ' dias)';
        }
        return txt;
    }

    function mostrarConfirmacao(peso, tendencia, primeira) {
        el('resumoPesoForm').hidden = true;
        var ok = el('resumoPesoOk');
        ok.hidden = false;
        el('resumoPesoOkValor').textContent = fmt(peso) + ' kg salvo';
        el('resumoPesoOkDetalhe').textContent = primeira
            ? 'Primeira pesagem. A média aparece com as próximas.'
            : linhaTendencia(tendencia);
    }

    function mostrarFormulario(valor) {
        var campo = el('resumoPesoValor');
        campo.value = valor != null ? fmt(valor) : '';
        el('resumoPesoErro').textContent = '';
        el('resumoPesoOk').hidden = true;
        el('resumoPesoForm').hidden = false;
        var r = estado.resumo;
        el('resumoPesoUltimo').textContent = r && r.ultimo
            ? 'Último: ' + fmt(r.ultimo.peso) + ' kg em ' + fmtData(r.ultimo.data)
            : 'Para comparar, pese sempre nas mesmas condições.';
    }

    function salvar() {
        var campo = el('resumoPesoValor');
        var v = P.ler(campo);
        var erro = el('resumoPesoErro');
        if (!P.valido(v)) {
            erro.textContent = P.MSG_FAIXA;
            campo.focus();
            return;
        }
        var duvida = P.duvida(campo, v, estado.resumo && estado.resumo.ultimo, estado.dia);
        if (duvida) { erro.textContent = duvida; return; }
        var btn = el('resumoPesoSalvar');
        btn.disabled = true;
        var primeira = !(estado.resumo && estado.resumo.ultimo);
        fetch('/api/pesagens', {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ peso_kg: v, origem: 'treino' })
        }).then(function (r) {
            return r.json().then(function (j) { return [r.ok, j]; });
        }).then(function (res) {
            btn.disabled = false;
            if (!res[0]) { erro.textContent = res[1].erro || 'Não foi possível salvar.'; return; }
            estado.resumo = res[1];
            mostrarConfirmacao(res[1].salvo.peso, res[1].tendencia, primeira && (res[1].tendencia || {}).total_pesagens === 1);
        }).catch(function () {
            btn.disabled = false;
            erro.textContent = 'Sem conexão. Tente de novo.';
        });
    }

    // Chamado pelo resumo (window.FitLogResumoTreino.abrir).
    function preparar(opcoes) {
        var box = el('resumoPeso');
        if (!box) return;
        box.hidden = true;
        opcoes = opcoes || {};
        if (opcoes.edicao || !opcoes.dataTreino) return;
        fetch('/api/pesagens/resumo', { credentials: 'same-origin' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (r) {
                if (!r || r.hoje !== opcoes.dataTreino) return; // só no treino de hoje
                estado.dia = r.hoje;
                estado.resumo = r;
                if (r.peso_hoje != null) {
                    mostrarConfirmacao(r.peso_hoje, r.tendencia, r.tendencia && r.tendencia.total_pesagens === 1);
                } else if (dispensadoHoje(r.hoje)) {
                    return;
                } else {
                    mostrarFormulario(r.ultimo ? r.ultimo.peso : null);
                }
                box.hidden = false;
            })
            .catch(function () { /* sem rede: sem card */ });
    }

    function init() {
        if (!el('resumoPeso')) return;
        P.ligar({
            campo: el('resumoPesoValor'), menos: el('resumoPesoMenos'), mais: el('resumoPesoMais'),
            base: function () { return estado.resumo && estado.resumo.ultimo ? estado.resumo.ultimo.peso : null; },
            aoMudar: function () { el('resumoPesoErro').textContent = ''; },
            aoEnter: salvar
        });
        el('resumoPesoSalvar').addEventListener('click', salvar);
        el('resumoPesoAgoraNao').addEventListener('click', function () {
            if (estado.dia) dispensar(estado.dia);
            el('resumoPeso').hidden = true;
        });
        el('resumoPesoAlterar').addEventListener('click', function () {
            var r = estado.resumo || {};
            var atual = r.salvo ? r.salvo.peso : (r.peso_hoje != null ? r.peso_hoje : (r.ultimo && r.ultimo.peso));
            mostrarFormulario(atual);
            el('resumoPesoValor').focus();
        });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();

    window.FitLogPesoPosTreino = { preparar: preparar };
})();

/**
 * Card "Peso de hoje" da tela Início: registrar o peso sem estar treinando.
 *
 * O card já chega pronto do servidor (templates/aluno/dashboard.html).
 * "Registrar"/"Alterar" abre ali mesmo o campo com − e + (0,1 kg), que vem
 * com a pesagem de hoje ou a última; "Salvar peso" grava a pesagem do dia
 * (POST /api/pesagens) e o card passa a mostrar o peso e a média de 7 dias.
 * É a mesma pesagem do resumo pós-treino: uma por dia, a última vale.
 *
 * Regras de peso e média: services/peso_service.py.
 */
(function () {
    'use strict';

    var card = document.getElementById('iniPeso');
    if (!card) return;

    var PASSO = 0.1, MIN = 30, MAX = 300;
    function $(id) { return document.getElementById(id); }
    function fmt(n) { return Number(n).toFixed(1).replace('.', ','); }
    function fmtVar(v) {
        if (Math.abs(v) < 0.05) return '0,0 kg';
        return (v > 0 ? '+' : '−') + fmt(Math.abs(v)) + ' kg';
    }
    function ler(campo) {
        var v = parseFloat(String(campo.value || '').replace(',', '.'));
        return isFinite(v) ? v : null;
    }

    var form = $('iniPesoForm'), campo = $('iniPesoValor'), erro = $('iniPesoErro'), btn = $('iniPesoBtn');
    var atual = card.dataset.ultimo ? parseFloat(card.dataset.ultimo) : null;

    function abrir() {
        form.hidden = false;
        btn.hidden = true;
        btn.setAttribute('aria-expanded', 'true');
        campo.value = atual != null ? fmt(atual) : '';
        erro.textContent = '';
        campo.focus({ preventScroll: true });
        // O card fica perto do fim da tela: sem isto, o campo abria atrás
        // da barra de baixo (e do teclado, no celular).
        form.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
    function fechar() {
        form.hidden = true;
        btn.hidden = false;
        btn.setAttribute('aria-expanded', 'false');
    }
    function ajustar(delta) {
        var v = ler(campo);
        if (v == null) v = atual != null ? atual : 70;
        v = Math.min(MAX, Math.max(MIN, Math.round((v + delta) * 10) / 10));
        campo.value = fmt(v);
        erro.textContent = '';
    }

    // Mesmos textos que o servidor monta no carregamento.
    function mostrarSalvo(peso, t) {
        $('iniPesoTitulo').textContent = fmt(peso) + ' kg hoje';
        var detalhe = 'Primeira pesagem. A média aparece com as próximas.';
        if (t && t.total_pesagens > 1) {
            detalhe = 'Média 7 dias: ' + fmt(t.media7) + ' kg';
            if (t.variacao != null) detalhe += ' (' + fmtVar(t.variacao) + ' em ' + t.dias_comparados + ' dias)';
        }
        $('iniPesoDetalhe').textContent = detalhe;
        btn.textContent = 'Alterar';
        btn.classList.remove('is-principal');
    }

    function salvar(e) {
        if (e) e.preventDefault();
        var v = ler(campo);
        if (v == null || v < MIN || v > MAX) {
            erro.textContent = 'Informe um peso entre 30 e 300 kg.';
            campo.focus();
            return;
        }
        var salvarBtn = $('iniPesoSalvar');
        salvarBtn.disabled = true;
        fetch('/api/pesagens', {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ peso_kg: v })
        }).then(function (r) {
            return r.json().then(function (j) { return [r.ok, j]; });
        }).then(function (res) {
            salvarBtn.disabled = false;
            if (!res[0]) { erro.textContent = res[1].erro || 'Não foi possível salvar.'; return; }
            atual = res[1].salvo.peso;
            mostrarSalvo(atual, res[1].tendencia);
            fechar();
            btn.focus();
        }).catch(function () {
            salvarBtn.disabled = false;
            erro.textContent = 'Sem conexão. Tente de novo.';
        });
    }

    btn.addEventListener('click', abrir);
    $('iniPesoCancelar').addEventListener('click', function () { fechar(); btn.focus(); });
    $('iniPesoMenos').addEventListener('click', function () { ajustar(-PASSO); });
    $('iniPesoMais').addEventListener('click', function () { ajustar(PASSO); });
    campo.addEventListener('focus', function () { this.select(); });
    form.addEventListener('submit', salvar);
})();

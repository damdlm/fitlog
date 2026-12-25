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

    var P = window.FitLogPeso;
    if (!P) return;
    function $(id) { return document.getElementById(id); }
    var fmt = P.fmt, fmtVar = P.fmtVar;

    var form = $('iniPesoForm'), campo = $('iniPesoValor'), erro = $('iniPesoErro'), btn = $('iniPesoBtn');
    var atual = card.dataset.ultimo ? parseFloat(card.dataset.ultimo) : null;
    var ultimo = atual != null ? { peso: atual, data: card.dataset.ultimoData } : null;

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
        var v = P.ler(campo);
        if (!P.valido(v)) {
            erro.textContent = P.MSG_FAIXA;
            campo.focus();
            return;
        }
        var duvida = P.duvida(campo, v, ultimo, card.dataset.hoje);
        if (duvida) { erro.textContent = duvida; return; }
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
            ultimo = res[1].salvo;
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
    P.ligar({
        campo: campo, menos: $('iniPesoMenos'), mais: $('iniPesoMais'),
        base: function () { return atual; },
        aoMudar: function () { erro.textContent = ''; }
    });
    form.addEventListener('submit', salvar);
})();

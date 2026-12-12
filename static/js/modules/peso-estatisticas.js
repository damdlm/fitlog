/**
 * Card "Peso corporal" da tela Estatísticas (aluno, ou professor vendo o
 * aluno com ?aluno_id=).
 *
 * Cada pesagem (pontos) e a média de 7 dias (linha), com média atual,
 * variação e última pesagem; apagar pesagens. "+ Pesagem" abre o modal
 * #modalPesagem (mesmo quadro do pós-treino) para lançar ou corrigir
 * (mesma data substitui). Peso com 3 casas (static/js/modules/peso-campo.js).
 *
 * A aba "Força relativa" saiu da tela por enquanto (dez/2026); a API
 * GET /api/forca-relativa continua no servidor.
 *
 * APIs: GET/POST /api/pesagens, DELETE /api/pesagens/<data>.
 * Regras: services/peso_service.py.
 */
(function () {
    'use strict';

    var card = document.getElementById('pesoCorporal');
    var P = window.FitLogPeso;
    if (!card || !window.Chart || !P) return;

    var ALUNO = card.dataset.alunoId || '';
    var DIA_MS = 86400000;

    function $(id) { return document.getElementById(id); }
    function comAluno(url) {
        if (!ALUNO) return url;
        return url + (url.indexOf('?') === -1 ? '?' : '&') + 'aluno_id=' + encodeURIComponent(ALUNO);
    }
    function fmt(n, casas) {
        return casas == null ? P.fmt(n) : Number(n).toFixed(casas).replace('.', ',');
    }
    var fmtVar = P.fmtVar;
    function diaNum(iso) {
        var p = iso.split('-');
        return Math.round(Date.UTC(+p[0], +p[1] - 1, +p[2]) / DIA_MS);
    }
    function rotuloDia(n) {
        var d = new Date(n * DIA_MS);
        return String(d.getUTCDate()).padStart(2, '0') + '/' + String(d.getUTCMonth() + 1).padStart(2, '0');
    }
    function rotuloIso(iso) { return rotuloDia(diaNum(iso)); }
    function hojeIso() {
        var d = new Date(Date.now() - 3 * 3600 * 1000); // America/Sao_Paulo (sem horário de verão)
        return d.toISOString().slice(0, 10);
    }
    function pedir(url, opcoes) {
        return fetch(url, Object.assign({ credentials: 'same-origin' }, opcoes || {}))
            .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, dados: j }; }); });
    }

    // Eixo X por dia de verdade (pesagens não são todo dia).
    function eixoDias(pontos) {
        var dias = (pontos || []).map(function (p) { return p.x; });
        var ini = dias.length ? Math.min.apply(null, dias) : undefined;
        var fim = dias.length ? Math.max.apply(null, dias) : undefined;
        if (ini !== undefined) {
            // Folga nas pontas: o primeiro e o último ponto não saem cortados.
            var folga = Math.max(1, Math.round((fim - ini) * 0.03));
            if (ini === fim) folga = 3;
            ini -= folga;
            fim += folga;
        }
        return {
            type: 'linear', min: ini, max: fim,
            // Sem rótulo forçado nas bordas (ficava "01/11 03/11" encavalado).
            ticks: { maxTicksLimit: 6, includeBounds: false, color: '#6b6b6b', font: { size: 11 },
                     callback: function (v) { return rotuloDia(v); } },
            grid: { display: false }
        };
    }

    // ------------------------------------------------------------------
    // Aba Peso
    // ------------------------------------------------------------------
    var diasPeso = '90';
    var graficoPeso = null;

    function urlPeso() {
        return comAluno('/api/pesagens' + (diasPeso === 'tudo' ? '?tudo=1' : '?dias=' + diasPeso));
    }

    function desenharPeso(pontos) {
        if (graficoPeso) { graficoPeso.destroy(); graficoPeso = null; }
        var canvas = $('pesoChart');
        var vazio = $('pesoVazio');
        if (!pontos.length) {
            canvas.style.display = 'none';
            vazio.style.display = 'flex';
            return;
        }
        canvas.style.display = '';
        vazio.style.display = 'none';
        var pesos = pontos.map(function (p) { return { x: diaNum(p.data), y: p.peso }; });
        var medias = pontos.map(function (p) { return { x: diaNum(p.data), y: p.media7 }; });
        var valores = pontos.map(function (p) { return p.peso; });
        var min = Math.min.apply(null, valores), max = Math.max.apply(null, valores);
        var folga = Math.max(1, (max - min) * 0.25);
        graficoPeso = new Chart(canvas, {
            type: 'line',
            data: { datasets: [
                { label: 'Média 7 dias', data: medias, borderColor: '#F28C33', backgroundColor: '#F28C33',
                  borderWidth: 2.5, pointRadius: 0, tension: 0.3, order: 1 },
                { label: 'Pesagem', data: pesos, showLine: false, borderColor: '#9a9a9a',
                  backgroundColor: '#9a9a9a', pointRadius: 3, pointHoverRadius: 5, order: 2 }
            ] },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                interaction: { mode: 'nearest', intersect: false },
                scales: {
                    x: eixoDias(pesos),
                    y: { suggestedMin: Math.floor(min - folga), suggestedMax: Math.ceil(max + folga),
                         ticks: { color: '#6b6b6b', font: { size: 11 }, callback: function (v) { return fmt(v, 0) + ' kg'; } },
                         grid: { color: 'rgba(0,0,0,0.05)' } }
                },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 12, font: { size: 11 } } },
                    tooltip: { callbacks: {
                        title: function (itens) { return itens.length ? rotuloDia(itens[0].parsed.x) : ''; },
                        label: function (c) { return c.dataset.label + ': ' + fmt(c.parsed.y) + ' kg'; }
                    } }
                }
            }
        });
    }

    // Média atual e última pesagem: as de agora. Variação: a da média de 7
    // dias no período escolhido (do primeiro ao último ponto do gráfico).
    function mostrarKpis(t, pontos) {
        var box = $('pesoKpis');
        if (!t) { box.hidden = true; return; }
        box.hidden = false;
        $('pesoKpiMedia').textContent = fmt(t.media7) + ' kg';
        var v = $('pesoKpiVariacao');
        v.classList.remove('is-sobe', 'is-desce');
        var dias = pontos.length > 1 ? diaNum(pontos[pontos.length - 1].data) - diaNum(pontos[0].data) : 0;
        if (dias > 0) {
            var variacao = Math.round((pontos[pontos.length - 1].media7 - pontos[0].media7) * 1000) / 1000;
            v.textContent = fmtVar(variacao);
            if (variacao > 0) v.classList.add('is-sobe');
            else if (variacao < 0) v.classList.add('is-desce');
            $('pesoKpiVariacaoRotulo').textContent = 'em ' + dias + ' dias (média)';
        } else {
            v.textContent = '–';
            $('pesoKpiVariacaoRotulo').textContent = 'variação';
        }
        $('pesoKpiUltimo').textContent = fmt(t.ultimo_peso) + ' kg';
        $('pesoKpiUltimoRotulo').textContent = 'em ' + rotuloIso(t.ultima_data);
    }

    function mostrarRecentes(lista, podeEditar) {
        var box = $('pesoRecentes'), ul = $('pesoRecentesLista');
        ul.replaceChildren();
        if (!lista.length) { box.hidden = true; return; }
        box.hidden = false;
        lista.forEach(function (p) {
            var li = document.createElement('li');
            var txt = document.createElement('span');
            txt.textContent = rotuloIso(p.data) + ' · ' + fmt(p.peso) + ' kg';
            li.appendChild(txt);
            if (podeEditar) {
                var b = document.createElement('button');
                b.type = 'button';
                b.className = 'est-peso-remover';
                b.setAttribute('aria-label', 'Apagar a pesagem de ' + rotuloIso(p.data));
                b.innerHTML = '<i class="bi bi-trash3"></i>';
                b.addEventListener('click', function () { remover(p.data); });
                li.appendChild(b);
            }
            ul.appendChild(li);
        });
    }

    var ultimaPesagem = null; // { data, peso } — sugere o valor no modal

    function carregarPeso() {
        return pedir(urlPeso()).then(function (r) {
            if (!r.ok) { desenharPeso([]); return; }
            var t = r.dados.tendencia;
            ultimaPesagem = t && t.ultimo_peso != null ? { data: t.ultima_data, peso: t.ultimo_peso } : null;
            mostrarKpis(r.dados.tendencia, r.dados.pontos || []);
            desenharPeso(r.dados.pontos || []);
            mostrarRecentes(r.dados.recentes || [], r.dados.pode_editar);
        }).catch(function () { desenharPeso([]); });
    }

    function remover(data) {
        var apagar = function () {
            pedir(comAluno('/api/pesagens/' + data), { method: 'DELETE' }).then(function () {
                carregarPeso();
            });
        };
        if (typeof window.FitLogConfirm !== 'function') { apagar(); return; }
        window.FitLogConfirm({
            title: 'Apagar a pesagem de ' + rotuloIso(data) + '?',
            text: 'A média e o gráfico são recalculados sem ela.',
            variant: 'danger', icon: 'bi-trash3', confirmLabel: 'Apagar', onConfirm: apagar
        });
    }

    // ------------------------------------------------------------------
    // Modal de pesagem (lançar / corrigir)
    // ------------------------------------------------------------------
    var modalEl = $('modalPesagem');
    var campo = $('pesoFormValor'), campoData = $('pesoFormData'), erro = $('pesoFormErro');

    function abrirModal() {
        var hoje = hojeIso();
        campoData.value = hoje;
        campoData.max = hoje;
        campoData.min = (parseInt(hoje.slice(0, 4), 10) - 10) + hoje.slice(4); // servidor: até 10 anos
        campo.value = ultimaPesagem ? P.fmt(ultimaPesagem.peso) : '';
        $('pesoFormUltimo').textContent = ultimaPesagem
            ? 'Último: ' + P.fmt(ultimaPesagem.peso) + ' kg em ' + rotuloIso(ultimaPesagem.data)
            : 'Para comparar, pese sempre nas mesmas condições.';
        erro.textContent = '';
        $('pesoFormSalvar').disabled = false;
        if (window.bootstrap && bootstrap.Modal) bootstrap.Modal.getOrCreateInstance(modalEl).show();
        else modalEl.style.display = 'block';
    }
    function fecharModal() {
        if (window.bootstrap && bootstrap.Modal) bootstrap.Modal.getOrCreateInstance(modalEl).hide();
        else modalEl.style.display = 'none';
    }
    // Foco no número quando o modal termina de abrir (teclado no celular).
    modalEl.addEventListener('shown.bs.modal', function () { campo.focus(); });

    P.ligar({
        campo: campo, menos: $('pesoFormMenos'), mais: $('pesoFormMais'),
        base: function () { return ultimaPesagem ? ultimaPesagem.peso : null; },
        aoMudar: function () { erro.textContent = ''; }
    });
    campoData.addEventListener('change', function () { erro.textContent = ''; });

    $('pesoBtnNovo').addEventListener('click', abrirModal);
    $('pesoForm').addEventListener('submit', function (e) {
        e.preventDefault();
        var v = P.ler(campo);
        if (!P.valido(v)) { erro.textContent = P.MSG_FAIXA; campo.focus(); return; }
        if (!campoData.value) { erro.textContent = 'Informe a data da pesagem.'; campoData.focus(); return; }
        var btn = $('pesoFormSalvar');
        btn.disabled = true;
        pedir(comAluno('/api/pesagens'), {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ peso_kg: v, data: campoData.value })
        }).then(function (r) {
            btn.disabled = false;
            if (!r.ok) { erro.textContent = r.dados.erro || 'Não foi possível salvar.'; return; }
            fecharModal();
            carregarPeso();
            if (window.FitLogUtils && FitLogUtils.showToast) {
                FitLogUtils.showToast('Pesagem de ' + rotuloIso(campoData.value) + ' salva: ' + P.fmt(v) + ' kg', 'success');
            }
        }).catch(function () {
            btn.disabled = false;
            erro.textContent = 'Sem conexão. Tente de novo.';
        });
    });

    $('pesoPeriodo').addEventListener('click', function (e) {
        var b = e.target.closest('[data-dias]');
        if (!b) return;
        diasPeso = b.dataset.dias;
        this.querySelectorAll('[data-dias]').forEach(function (x) { x.classList.toggle('active', x === b); });
        carregarPeso();
    });

    // Veio de um link para o card (alerta "Ver peso" do painel do professor,
    // atalho "Peso" da página do aluno): o navegador pula para #pesoCorporal
    // antes de os gráficos de cima carregarem, e eles empurram o card para
    // baixo. Rola de novo quando a tela termina de montar.
    function rolarSeFoiPedido() {
        if (window.location.hash !== '#pesoCorporal') return;
        card.scrollIntoView({ block: 'start' });
    }

    carregarPeso().then(function () {
        if (document.readyState === 'complete') setTimeout(rolarSeFoiPedido, 400);
        else window.addEventListener('load', function () { setTimeout(rolarSeFoiPedido, 400); });
    });
})();
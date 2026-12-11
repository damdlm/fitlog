/**
 * Card "Peso corporal" da tela Estatísticas (aluno, ou professor vendo o
 * aluno com ?aluno_id=).
 *
 * Aba Peso: cada pesagem (pontos) e a média de 7 dias (linha), com média
 * atual, variação e última pesagem; lançar, corrigir (mesma data
 * substitui) e apagar pesagens. Aba Força relativa: 1RM estimado ÷ peso
 * corporal nos exercícios com mais sessões do período.
 *
 * APIs: GET/POST /api/pesagens, DELETE /api/pesagens/<data>,
 * GET /api/forca-relativa. Regras: services/peso_service.py.
 */
(function () {
    'use strict';

    var card = document.getElementById('pesoCorporal');
    if (!card || !window.Chart) return;

    var ALUNO = card.dataset.alunoId || '';
    var DIA_MS = 86400000;

    function $(id) { return document.getElementById(id); }
    function comAluno(url) {
        if (!ALUNO) return url;
        return url + (url.indexOf('?') === -1 ? '?' : '&') + 'aluno_id=' + encodeURIComponent(ALUNO);
    }
    function fmt(n, casas) {
        return Number(n).toFixed(casas == null ? 1 : casas).replace('.', ',');
    }
    function fmtVar(v) {
        if (Math.abs(v) < 0.05) return '0,0 kg';
        return (v > 0 ? '+' : '−') + fmt(Math.abs(v)) + ' kg';
    }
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
            var variacao = Math.round((pontos[pontos.length - 1].media7 - pontos[0].media7) * 10) / 10;
            v.textContent = fmtVar(variacao);
            if (variacao >= 0.05) v.classList.add('is-sobe');
            else if (variacao <= -0.05) v.classList.add('is-desce');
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

    function carregarPeso() {
        return pedir(urlPeso()).then(function (r) {
            if (!r.ok) { desenharPeso([]); return; }
            mostrarKpis(r.dados.tendencia, r.dados.pontos || []);
            desenharPeso(r.dados.pontos || []);
            mostrarRecentes(r.dados.recentes || [], r.dados.pode_editar);
        }).catch(function () { desenharPeso([]); });
    }

    function remover(data) {
        var apagar = function () {
            pedir(comAluno('/api/pesagens/' + data), { method: 'DELETE' }).then(function () {
                carregarPeso();
                if (forcaCarregada) carregarForca();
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
    // Formulário (lançar / corrigir)
    // ------------------------------------------------------------------
    function abrirForm() {
        var f = $('pesoForm');
        f.hidden = false;
        $('pesoFormData').value = hojeIso();
        $('pesoFormData').max = hojeIso();
        $('pesoFormData').min = (parseInt(hojeIso().slice(0, 4), 10) - 10) + hojeIso().slice(4); // servidor: até 10 anos
        $('pesoFormErro').textContent = '';
        $('pesoFormValor').focus();
    }

    $('pesoBtnNovo').addEventListener('click', function () {
        if ($('pesoForm').hidden) abrirForm(); else $('pesoForm').hidden = true;
    });
    $('pesoFormCancelar').addEventListener('click', function () { $('pesoForm').hidden = true; });
    $('pesoForm').addEventListener('submit', function (e) {
        e.preventDefault();
        var erro = $('pesoFormErro');
        var v = parseFloat(String($('pesoFormValor').value).replace(',', '.'));
        if (!isFinite(v) || v < 30 || v > 300) { erro.textContent = 'Informe um peso entre 30 e 300 kg.'; return; }
        pedir(comAluno('/api/pesagens'), {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ peso_kg: v, data: $('pesoFormData').value })
        }).then(function (r) {
            if (!r.ok) { erro.textContent = r.dados.erro || 'Não foi possível salvar.'; return; }
            $('pesoForm').hidden = true;
            $('pesoFormValor').value = '';
            carregarPeso();
            if (forcaCarregada) carregarForca();
        }).catch(function () { erro.textContent = 'Sem conexão. Tente de novo.'; });
    });

    $('pesoPeriodo').addEventListener('click', function (e) {
        var b = e.target.closest('[data-dias]');
        if (!b) return;
        diasPeso = b.dataset.dias;
        this.querySelectorAll('[data-dias]').forEach(function (x) { x.classList.toggle('active', x === b); });
        carregarPeso();
        if (forcaCarregada) carregarForca();
    });

    // ------------------------------------------------------------------
    // Aba Força relativa
    // ------------------------------------------------------------------
    var forcaCarregada = false;
    var graficoForca = null;
    var exercicios = [];
    var selecionado = null;

    function desenharForca() {
        if (graficoForca) { graficoForca.destroy(); graficoForca = null; }
        var ex = exercicios.find(function (x) { return x.chave === selecionado; });
        var canvas = $('forcaChart');
        if (!ex) { canvas.style.display = 'none'; return; }
        canvas.style.display = '';
        $('forcaVazio').style.display = 'none';
        var serie = ex.pontos.map(function (p) { return { x: diaNum(p.data), y: p.relativa, p: p }; });
        graficoForca = new Chart(canvas, {
            type: 'line',
            data: { datasets: [{
                label: ex.nome, data: serie,
                borderColor: '#F28C33', backgroundColor: '#F28C33', borderWidth: 2.5, pointRadius: 3, tension: 0.3
            }] },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                scales: {
                    x: eixoDias(serie),
                    y: { ticks: { color: '#6b6b6b', font: { size: 11 }, callback: function (v) { return fmt(v, 2) + '×'; } },
                         grid: { color: 'rgba(0,0,0,0.05)' } }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: { callbacks: {
                        title: function (itens) { return itens.length ? rotuloDia(itens[0].parsed.x) : ''; },
                        label: function (c) {
                            var p = c.raw.p;
                            return fmt(p.relativa, 2) + '× o peso (1RM ' + fmt(p.rm) + ' kg ÷ ' + fmt(p.peso) + ' kg)';
                        }
                    } }
                }
            }
        });
    }

    function montarBotoes() {
        var box = $('forcaExercicios');
        box.replaceChildren();
        exercicios.forEach(function (ex) {
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'est-pill' + (ex.chave === selecionado ? ' active' : '');
            b.textContent = ex.nome;
            b.addEventListener('click', function () {
                selecionado = ex.chave;
                box.querySelectorAll('.est-pill').forEach(function (x) { x.classList.toggle('active', x === b); });
                desenharForca();
            });
            box.appendChild(b);
        });
    }

    function carregarForca() {
        forcaCarregada = true;
        var url = comAluno('/api/forca-relativa' + (diasPeso === 'tudo' ? '?tudo=1' : '?dias=' + diasPeso));
        return pedir(url).then(function (r) {
            exercicios = (r.ok && r.dados.exercicios) || [];
            if (!exercicios.some(function (x) { return x.chave === selecionado; })) {
                selecionado = exercicios.length ? exercicios[0].chave : null;
            }
            montarBotoes();
            if (!exercicios.length) {
                if (graficoForca) { graficoForca.destroy(); graficoForca = null; }
                $('forcaChart').style.display = 'none';
                $('forcaVazio').style.display = 'flex';
                $('forcaVazioTexto').textContent = (r.ok && r.dados.sem_peso)
                    ? 'A força relativa aparece depois da primeira pesagem.'
                    : 'Sem exercícios com carga e peso registrados neste período.';
                return;
            }
            desenharForca();
        });
    }

    card.querySelector('.est-peso-abas').addEventListener('click', function (e) {
        var b = e.target.closest('[data-peso-aba]');
        if (!b) return;
        this.querySelectorAll('[data-peso-aba]').forEach(function (x) {
            x.classList.toggle('active', x === b);
            x.setAttribute('aria-selected', String(x === b));
        });
        card.querySelectorAll('[data-painel]').forEach(function (p) { p.hidden = p.dataset.painel !== b.dataset.pesoAba; });
        if (b.dataset.pesoAba === 'forca') carregarForca();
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
/**
 * Treino minimizado -- barra "Treino em andamento" nas outras telas.
 *
 * O registrar treino já grava o treino em andamento no aparelho
 * (auto-save em localStorage, chave fitlog:treinoEmAndamento:v1). Ao
 * minimizar (botão de seta no topo do modo treino, ou qualquer link do
 * menu), a pessoa sai da tela e o treino continua: esta barra aparece
 * acima do menu de baixo com o treino, quantos exercícios já foram
 * feitos e o tempo correndo, e leva de volta à tela, que retoma tudo de
 * onde parou.
 *
 * Também garante que não se abra um segundo treino por cima: o "+" do
 * menu e a tela de escolher treino levam de volta ao que está em
 * andamento (para começar outro, cancele antes).
 */
(function () {
    'use strict';

    var STORAGE_KEY = 'fitlog:treinoEmAndamento:v1';
    var VALIDADE_MS = 6 * 60 * 60 * 1000; // a mesma do auto-save do registrar
    var GUARDA_KEY = 'fitlog:treinoMinimizado:volta';
    var GUARDA_MS = 8000;

    var script = document.currentScript;
    var caminhoRegistrar = (script && script.getAttribute('data-registrar')) || '/registrar/registrar-treino';

    function usuarioAtual() {
        var m = document.querySelector('meta[name="fitlog-user-id"]');
        return m ? m.getAttribute('content') || '' : '';
    }

    function lerEstado() {
        try {
            var bruto = window.localStorage.getItem(STORAGE_KEY);
            if (!bruto) return null;
            var e = JSON.parse(bruto);
            if (!e || typeof e !== 'object' || !e.url || !e.savedAt) return null;
            if (Date.now() - e.savedAt > VALIDADE_MS) return null;
            var u = usuarioAtual();
            if (!u || !e.userId || e.userId !== u) return null;
            return e;
        } catch (err) { return null; }
    }

    function descartar() {
        try { window.localStorage.removeItem(STORAGE_KEY); } catch (err) { /* ignora */ }
    }

    // Volta para a tela do treino em andamento. Devolve false (e descarta
    // o rascunho) se já tentou voltar há pouco e caiu de novo aqui -- o
    // treino deixou de existir, por exemplo -- para não ficar em loop.
    function voltar(estado) {
        estado = estado || lerEstado();
        if (!estado) return false;
        try {
            var g = JSON.parse(window.sessionStorage.getItem(GUARDA_KEY) || 'null');
            if (g && g.url === estado.url && Date.now() - g.t < GUARDA_MS) {
                window.sessionStorage.removeItem(GUARDA_KEY);
                descartar();
                return false;
            }
            window.sessionStorage.setItem(GUARDA_KEY, JSON.stringify({ url: estado.url, t: Date.now() }));
        } catch (err) { /* sem sessionStorage: segue sem a guarda */ }
        window.location.replace(estado.url);
        return true;
    }

    window.FitLogTreinoMinimizado = { voltar: voltar, estado: lerEstado };

    function noRegistrar() {
        return window.location.pathname.replace(/\/+$/, '') === caminhoRegistrar.replace(/\/+$/, '');
    }

    function formatarTempo(seg) {
        seg = Math.max(0, Math.floor(seg));
        var h = Math.floor(seg / 3600), m = Math.floor((seg % 3600) / 60), s = seg % 60;
        var mm = (m < 10 ? '0' : '') + m, ss = (s < 10 ? '0' : '') + s;
        return h ? h + ':' + mm + ':' + ss : mm + ':' + ss;
    }

    function segundos(estado) {
        var s = estado.tempoSegundos || 0;
        if (estado.rodando) s += Math.max(0, (Date.now() - estado.savedAt) / 1000);
        return s;
    }

    var barra = null, espaco = null, timer = null;

    function esconder() {
        if (timer) { clearInterval(timer); timer = null; }
        if (barra) { barra.remove(); barra = null; }
        if (espaco) { espaco.remove(); espaco = null; }
        document.body.classList.remove('fl-treino-min-ativo');
    }

    // O "+" do menu (e qualquer link para a tela de registrar sem treino
    // escolhido) vai direto para o treino em andamento.
    function apontarLinks(estado) {
        document.querySelectorAll('a[href]').forEach(function (a) {
            var href = a.getAttribute('href');
            if (!href) return;
            var u;
            try { u = new URL(href, window.location.href); } catch (err) { return; }
            if (u.origin !== window.location.origin) return;
            if (u.pathname.replace(/\/+$/, '') !== caminhoRegistrar.replace(/\/+$/, '')) return;
            if (u.searchParams.get('treino')) return;
            a.setAttribute('href', estado.url);
        });
    }

    function mostrar(estado) {
        esconder();
        var feitos = (estado.feitos || []).length;
        var total = estado.totalExercicios || 0;
        var detalhe = [estado.rotulo || 'Treino', total ? feitos + ' de ' + total : ''].filter(Boolean).join(' · ');

        barra = document.createElement('a');
        barra.id = 'flTreinoMin';
        barra.href = estado.url;
        barra.setAttribute('aria-label', 'Voltar ao treino em andamento');
        barra.innerHTML =
            '<span class="fl-tm-icone" aria-hidden="true"><i class="bi bi-lightning-charge-fill"></i></span>' +
            '<span class="fl-tm-texto"><b>Treino em andamento</b><small></small></span>' +
            '<span class="fl-tm-tempo"></span>' +
            '<span class="fl-tm-voltar">Voltar <i class="bi bi-chevron-up"></i></span>';
        barra.querySelector('small').textContent = detalhe;
        if (!estado.rodando) barra.classList.add('is-pausado');

        espaco = document.createElement('div');
        espaco.className = 'fl-tm-espaco';
        espaco.setAttribute('aria-hidden', 'true');

        document.body.appendChild(espaco);
        document.body.appendChild(barra);
        document.body.classList.add('fl-treino-min-ativo');

        var elTempo = barra.querySelector('.fl-tm-tempo');
        var tick = function () {
            elTempo.textContent = estado.rodando ? formatarTempo(segundos(estado)) : (estado.edicao ? 'Editando' : 'Pausado');
        };
        tick();
        if (estado.rodando) timer = setInterval(tick, 1000);
        apontarLinks(estado);
    }

    function avaliar() {
        var estado = lerEstado();
        if (noRegistrar()) {
            esconder();
            // Tela de escolher treino (sem treino aberto) com um treino em
            // andamento: volta para ele. Com treino aberto, quem decide é a
            // própria tela (retoma ou, se for outro treino, volta para cá).
            if (estado && !document.getElementById('registroForm')) voltar(estado);
            return;
        }
        if (estado) mostrar(estado); else esconder();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', avaliar);
    else avaliar();

    // Voltando pelo histórico (bfcache) ou com o treino salvo/cancelado
    // em outra aba: reavalia.
    window.addEventListener('pageshow', function (e) { if (e.persisted) avaliar(); });
    window.addEventListener('storage', function (e) { if (e.key === STORAGE_KEY) avaliar(); });
})();
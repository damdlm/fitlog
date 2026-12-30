/**
 * fl-tour-core.js -- Motor compartilhado dos tours guiados (Driver.js) das
 * telas de calendário, estatísticas, início e painel do professor.
 * Segue o mesmo comportamento dos tours de registrar/cadastrar treino:
 * abre sozinho só na primeira vez (flag no localStorage por usuário),
 * pode ser reaberto pelo botão "Tutorial", filtra passos cujo elemento não
 * está visível, rola o contêiner certo, devolve a rolagem da página ao
 * terminar e nunca altera nenhum fluxo da tela (disableActiveInteraction).
 *
 * Uso: FlTour.criar({ tela, scriptEl, versao, passos: { fase: function () { return [...]; } } })
 * devolve { iniciar(fase), iniciarAposAtraso(fase, ms, pronto), ligarBotao(id, fase),
 *           destruir(), ativo() }.
 * Cada passo é um passo do Driver.js; "element" pode ser uma lista de
 * seletores (usa o primeiro visível) e "visivelSe" um teste opcional.
 */
(function () {
    'use strict';

    var lib = window.driver && window.driver.js;
    if (!lib || typeof lib.driver !== 'function') return;

    function visivel(el) {
        return !!el && (el.offsetWidth > 0 || el.offsetHeight > 0 || el.getClientRects().length > 0);
    }

    // Aceita "seletor" ou ["seletor1", "seletor2"] e devolve o 1º elemento visível.
    function primeiroVisivel(seletores) {
        var lista = Array.isArray(seletores) ? seletores : [seletores];
        for (var i = 0; i < lista.length; i++) {
            var todos = document.querySelectorAll(lista[i]);
            for (var j = 0; j < todos.length; j++) {
                if (visivel(todos[j])) return todos[j];
            }
        }
        return null;
    }

    // Janela (modal) ou painel do Bootstrap aberto ou abrindo na tela.
    function janelaAberta() {
        return document.body.classList.contains('modal-open')
            || !!document.querySelector('.modal.show, .offcanvas.show, .offcanvas.showing');
    }

    function ancestralRolavel(el) {
        var p = el.parentElement;
        while (p && p !== document.body && p !== document.documentElement) {
            var oy = window.getComputedStyle(p).overflowY;
            if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight) return p;
            p = p.parentElement;
        }
        return null;
    }

    // Em celular pequeno o Driver.js deixa o alvo encostado embaixo, atrás da
    // barra de navegação (ou no alto, atrás do cabeçalho). Só rola a página.
    // barraTopo: o que mais a tela prende no alto (cfg.barraTopo).
    function tirarDeTrasDasBarras(el, barraTopo) {
        for (var p = el; p && p !== document.body; p = p.parentElement) {
            var pos = window.getComputedStyle(p).position;
            if (pos === 'fixed' || pos === 'sticky') return;  // não anda com a página
        }
        var folga = 14;
        var preso = 0;
        (barraTopo || []).forEach(function (sel) {
            var b = document.querySelector(sel);
            if (visivel(b) && window.getComputedStyle(b).position === 'sticky') {
                preso = Math.max(preso, (parseFloat(window.getComputedStyle(b).top) || 0) + b.offsetHeight);
            }
        });
        var barra = document.querySelector('.bottom-nav');
        var topo = document.querySelector('.navbar');
        var limiteBaixo = (visivel(barra) ? barra.getBoundingClientRect().top : window.innerHeight) - folga;
        var limiteAlto = Math.max(preso, visivel(topo) ? topo.getBoundingClientRect().bottom : 0) + folga;
        var r = el.getBoundingClientRect();
        if (r.height > limiteBaixo - limiteAlto) return;
        if (r.bottom > limiteBaixo) window.scrollBy(0, r.bottom - limiteBaixo);
        else if (r.top < limiteAlto) window.scrollBy(0, r.top - limiteAlto);
    }

    function garantirVisivelNoContainer(el, barraTopo) {
        if (!el || !el.getBoundingClientRect) return;
        var cont = ancestralRolavel(el);
        if (!cont) { tirarDeTrasDasBarras(el, barraTopo); return; }
        var margem = 12;
        var c = cont.getBoundingClientRect();
        var r = el.getBoundingClientRect();
        if (r.top >= c.top + margem && r.bottom <= c.bottom - margem) return;
        cont.scrollTop += (r.top + r.bottom) / 2 - (c.top + c.bottom) / 2;
    }

    function criar(cfg) {
        var scriptEl = cfg.scriptEl;
        var usuarioId = (scriptEl && scriptEl.getAttribute('data-user-id')) || 'anon';
        // cfg.versao: trocar (v2, v3...) quando o tour mudar bastante faz ele
        // abrir sozinho de novo uma vez para quem já tinha visto o antigo.
        var prefixo = 'fitlog:tour:' + cfg.tela + ':' + (cfg.versao || 'v1') + ':' + usuarioId + ':';
        var instanciaAtiva = null;
        var desligarReposicionamento = null;
        var rolagemInicial = 0;
        var restaurarRolagem = false;
        var faseAtiva = null;

        function jaViu(fase) {
            try {
                return window.localStorage.getItem(prefixo + fase) === '1';
            } catch (e) {
                // Sem storage não dá pra lembrar: não abre sozinho.
                return true;
            }
        }

        function marcarVisto(fase) {
            try { window.localStorage.setItem(prefixo + fase, '1'); } catch (e) { /* ignora */ }
        }

        function resolverPassos(fase) {
            var fabrica = cfg.passos[fase];
            if (!fabrica) return [];
            var saida = [];
            fabrica().forEach(function (passo) {
                if (passo.visivelSe && !passo.visivelSe()) return;
                var el = primeiroVisivel(passo.element);
                if (!el) return;
                var copia = {};
                Object.keys(passo).forEach(function (k) { copia[k] = passo[k]; });
                // Função, não o elemento: telas que redesenham uma parte
                // (ex.: o painel central do modo treino no desktop) trocam o
                // nó; o Driver.js pega o elemento atual na hora de destacar.
                copia.element = function () { return primeiroVisivel(passo.element) || el; };
                delete copia.visivelSe;
                saida.push(copia);
            });
            return saida;
        }

        function ligarReposicionamento() {
            var pendente = false;
            function agendar(ev) {
                if (ev && ev.target && ev.target.closest
                    && ev.target.closest('.driver-popover')) return;
                if (pendente) return;
                pendente = true;
                window.requestAnimationFrame(function () {
                    pendente = false;
                    if (instanciaAtiva) instanciaAtiva.refresh();
                });
            }
            document.addEventListener('scroll', agendar, true);
            window.addEventListener('resize', agendar);
            if (window.visualViewport) window.visualViewport.addEventListener('resize', agendar);
            return function () {
                document.removeEventListener('scroll', agendar, true);
                window.removeEventListener('resize', agendar);
                if (window.visualViewport) window.visualViewport.removeEventListener('resize', agendar);
            };
        }

        // Fecha e limpa tudo uma vez só. O Driver.js não chama onDestroyed quando
        // o balão é fechado durante a animação de entrada (o X logo que ele
        // aparece): o tutorial voltava a cada visita e o "?" parava de abrir.
        function encerrar(fase) {
            var instancia = instanciaAtiva;
            if (!instancia) return;
            instanciaAtiva = null;
            try { instancia.destroy(); } catch (e) { /* já destruído */ }
            marcarVisto(fase);
            if (cfg.aoEncerrar) cfg.aoEncerrar(fase);
            if (restaurarRolagem) window.scrollTo(0, rolagemInicial);
            document.documentElement.style.scrollBehavior = '';
            if (desligarReposicionamento) {
                desligarReposicionamento();
                desligarReposicionamento = null;
            }
        }

        function iniciar(fase) {
            if (instanciaAtiva) return;
            var passos = resolverPassos(fase);
            if (!passos.length) return;

            rolagemInicial = window.pageYOffset || 0;
            var reduzir = window.matchMedia
                && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
            restaurarRolagem = !(cfg.fasesModal && cfg.fasesModal.indexOf(fase) !== -1);

            instanciaAtiva = lib.driver({
                steps: passos,
                animate: !reduzir,
                smoothScroll: false,
                showProgress: true,
                progressText: '{{current}} de {{total}}',
                nextBtnText: 'Próximo &rsaquo;',
                prevBtnText: '&lsaquo; Anterior',
                doneBtnText: 'Concluir',
                allowClose: true,
                disableActiveInteraction: true,
                overlayOpacity: 0.6,
                stagePadding: 6,
                stageRadius: 10,
                popoverClass: 'fl-tour',
                onHighlightStarted: function (el) { garantirVisivelNoContainer(el, cfg.barraTopo); },
                onHighlighted: function (el) {
                    // O Driver.js pode mexer na rolagem do contêiner depois de
                    // onHighlightStarted (ex: janela com a lista grande); refaz.
                    garantirVisivelNoContainer(el, cfg.barraTopo);
                    // Dois recálculos: gráficos e imagens podem mudar a
                    // altura da página logo depois da rolagem.
                    [250, 800].forEach(function (ms) {
                        window.setTimeout(function () {
                            // "Próximo" rápido: o ajuste do passo anterior
                            // puxaria a rolagem de volta para ele.
                            if (!instanciaAtiva || instanciaAtiva.getActiveElement() !== el) return;
                            garantirVisivelNoContainer(el, cfg.barraTopo);
                            instanciaAtiva.refresh();
                        }, ms);
                    });
                },
                onPopoverRender: function (popover, ctx) {
                    var atual = ((ctx && ctx.state && ctx.state.activeIndex) || 0) + 1;
                    var total = passos.length;
                    if (popover.previousButton) {
                        popover.previousButton.style.display = atual === 1 ? 'none' : '';
                    }
                    if (popover.closeButton) {
                        popover.closeButton.setAttribute('aria-label', 'Fechar tutorial');
                    }
                    if (popover.footer) {
                        var barra = popover.footer.querySelector('.fl-tour-barra');
                        if (!barra) {
                            barra = document.createElement('div');
                            barra.className = 'fl-tour-barra';
                            barra.setAttribute('aria-hidden', 'true');
                            barra.appendChild(document.createElement('span'));
                            popover.footer.insertBefore(barra, popover.footer.firstChild);
                        }
                        barra.firstChild.style.width = Math.round((atual / total) * 100) + '%';
                    }
                },
                // X, toque fora, Esc ou Concluir: com este gancho quem fecha somos nós.
                onDestroyStarted: function () { encerrar(fase); }
            });
            faseAtiva = fase;
            // O Bootstrap deixa a rolagem da página suave: em tela longa o
            // balão ficava solto quase 1 s até a página chegar no alvo.
            document.documentElement.style.scrollBehavior = 'auto';
            if (cfg.aoIniciar) cfg.aoIniciar(fase);
            desligarReposicionamento = ligarReposicionamento();
            instanciaAtiva.drive();
        }

        // Espera "ms" e, se houver o teste "pronto", continua esperando (até
        // 8 s) o conteúdo existir antes de abrir: em rede lenta o passo não é
        // mais pulado por um atraso fixo curto demais.
        // Passeio da página não abre por cima de uma janela (ex.: link da
        // notificação que já abre o treino do dia): fica para a próxima visita.
        function iniciarAposAtraso(fase, ms, pronto) {
            var faseDeJanela = !!(cfg.fasesModal && cfg.fasesModal.indexOf(fase) !== -1);
            function abrir() {
                if (jaViu(fase) || (!faseDeJanela && janelaAberta())) return;
                iniciar(fase);
            }
            window.setTimeout(function () {
                if (jaViu(fase)) return;
                if (!pronto) { abrir(); return; }
                var limite = Date.now() + 8000;
                (function verificar() {
                    var ok = false;
                    try { ok = !!pronto(); } catch (e) { ok = false; }
                    if (ok || Date.now() >= limite) { abrir(); return; }
                    window.setTimeout(verificar, 150);
                })();
            }, ms);
        }

        function ligarBotao(id, fase) {
            var btn = document.getElementById(id);
            if (btn) btn.addEventListener('click', function () { iniciar(fase); });
        }

        function destruir() {
            encerrar(faseAtiva);
        }

        return {
            iniciar: iniciar,
            iniciarAposAtraso: iniciarAposAtraso,
            ligarBotao: ligarBotao,
            destruir: destruir,
            ativo: function () { return !!instanciaAtiva; }
        };
    }

    window.FlTour = { criar: criar, visivel: visivel };
})();
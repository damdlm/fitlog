/* ============================================================
   FitLog · Feedback de clique + transição de página com película
   ============================================================
   - Todo clique em botão/link relevante mostra um efeito de "ripple"
     imediato, para o usuário confirmar que o clique foi registrado.
   - Ao navegar para outra página do próprio app (link interno ou
     submit de formulário), uma película escura com um loader em
     forma de átomo aparece enquanto a página seguinte carrega. A
     espera antes de pedir a página é mínima (NAV_DELAY_MS).
   - No menu inferior do celular, o item tocado fica marcado na hora e
     a película só aparece se a página demorar (MENU_PELICULA_MS).
   ============================================================ */
(function () {
    'use strict';

    var OVERLAY_ID = 'flPageTransitionOverlay';
    // Só o bastante para o toque ser percebido: era 400 (700 no menu do
    // celular) e fazia o app parecer lento com o servidor respondendo em ~50.
    var NAV_DELAY_MS = 150;
    // Menu inferior do celular: o ícone tocado já fica laranja, então a página
    // é pedida quase na hora e a película só aparece se ela demorar.
    var MENU_PEDIDO_MS = 30; // o bastante para o ícone ser pintado antes
    var MENU_PELICULA_MS = 300;
    var menuAtivoOriginal = null; // {menu, item} de quando a tela abriu
    var timerPedido = null;
    var timerPelicula = null;

    function createOverlay() {
        var existing = document.getElementById(OVERLAY_ID);
        if (existing) return existing;

        var overlay = document.createElement('div');
        overlay.id = OVERLAY_ID;
        overlay.className = 'fl-loader-overlay';
        overlay.setAttribute('role', 'status');
        overlay.setAttribute('aria-label', 'Carregando');
        overlay.innerHTML =
            '<div class="fl-atom" aria-hidden="true">' +
            '<div class="fl-dot-orbit"></div>' +
            '<div class="fl-dot-orbit"></div>' +
            '<div class="fl-dot-orbit"></div>' +
            '<div class="fl-dot-orbit"></div>' +
            '</div>';
        document.body.appendChild(overlay);
        return overlay;
    }

    function showOverlay() {
        var overlay = createOverlay();
        // força reflow para garantir que a transição de opacidade rode
        // mesmo se a película já tiver sido criada/escondida antes.
        void overlay.offsetWidth;
        overlay.classList.add('fl-loader-visible');
    }

    function hideOverlay() {
        var overlay = document.getElementById(OVERLAY_ID);
        if (overlay) overlay.classList.remove('fl-loader-visible');
    }

    function addRipple(el, evt) {
        if (!el || el.disabled || el.dataset.flSemOnda !== undefined) return;
        var rect = el.getBoundingClientRect();
        var size = Math.max(rect.width, rect.height);
        var ripple = document.createElement('span');
        ripple.className = 'fl-ripple';
        ripple.style.width = ripple.style.height = size + 'px';

        var originX = (typeof evt.clientX === 'number' && evt.clientX !== 0)
            ? evt.clientX - rect.left
            : rect.width / 2;
        var originY = (typeof evt.clientY === 'number' && evt.clientY !== 0)
            ? evt.clientY - rect.top
            : rect.height / 2;

        ripple.style.left = (originX - size / 2) + 'px';
        ripple.style.top = (originY - size / 2) + 'px';

        el.appendChild(ripple);
        ripple.addEventListener('animationend', function () {
            ripple.remove();
        });
    }

    function getClickFeedbackTarget(el) {
        return el.closest('.btn, button, .nav-link, .list-group-item-action, [data-fl-click-feedback]');
    }

    function isInternalNavigableLink(link) {
        if (!link) return false;
        var href = link.getAttribute('href');
        if (!href) return false;
        if (href.charAt(0) === '#') return false;
        if (href.indexOf('mailto:') === 0 || href.indexOf('tel:') === 0 || href.indexOf('javascript:') === 0) return false;
        if (link.target && link.target !== '_self') return false;
        if (link.hasAttribute('download')) return false;
        if (link.dataset.flNoTransition !== undefined) return false;
        if (link.getAttribute('data-bs-toggle') || link.getAttribute('data-bs-dismiss')) return false;

        try {
            var url = new URL(href, window.location.href);
            return url.origin === window.location.origin;
        } catch (e) {
            return false;
        }
    }

    function navegarComTransicao(href, link) {
        // Outro toque enquanto a página anterior ainda não chegou: vale o último.
        window.clearTimeout(timerPedido);
        window.clearTimeout(timerPelicula);
        var menu = link && link.closest('.bottom-nav');
        if (menu) {
            menuAtivoOriginal = menuAtivoOriginal || { menu: menu, item: menu.querySelector('.bottom-nav-item.active') };
            marcarNoMenu(menu, link);
            timerPelicula = window.setTimeout(showOverlay, MENU_PELICULA_MS);
        } else {
            showOverlay();
        }
        timerPedido = window.setTimeout(function () {
            window.location.href = href;
        }, menu ? MENU_PEDIDO_MS : NAV_DELAY_MS);
    }

    // Deixa só `item` como o atual (o "+" não fica marcado: nenhum fica).
    // data-fl-icone: ícone que é cheio no item atual e vazado nos outros.
    function marcarNoMenu(menu, item) {
        menu.querySelectorAll('.bottom-nav-item').forEach(function (outro) {
            var atual = outro === item;
            outro.classList.toggle('active', atual);
            var icone = outro.querySelector('[data-fl-icone]');
            if (icone) {
                icone.classList.toggle('bi-' + icone.dataset.flIcone + '-fill', atual);
                icone.classList.toggle('bi-' + icone.dataset.flIcone, !atual);
            }
        });
    }

    document.addEventListener('click', function (evt) {
        var feedbackTarget = getClickFeedbackTarget(evt.target);
        if (feedbackTarget) {
            addRipple(feedbackTarget, evt);
        }

        // Navegação por link interno
        var link = evt.target.closest('a[href]');
        if (link && isInternalNavigableLink(link)) {
            evt.preventDefault();
            var href = link.getAttribute('href');

            // Gancho opcional: uma página pode registrar
            // window.FitLogBeforeNavigate para interceptar a navegação
            // antes dela acontecer (ex: avisar que um treino em
            // andamento será perdido). Retornando false, ela assume a
            // responsabilidade de chamar "prosseguir" quando o usuário
            // confirmar -- a navegação normal não acontece agora.
            if (typeof window.FitLogBeforeNavigate === 'function') {
                var podeSeguir = window.FitLogBeforeNavigate(href, function () {
                    navegarComTransicao(href, link);
                });
                if (podeSeguir === false) return;
            }

            navegarComTransicao(href, link);
            return;
        }

        // Envio de formulário (botão type="submit")
        //
        // Importante: NÃO interceptamos mais aqui, no 'click' do botão.
        // Isso foi tentado antes (preventDefault no click + reenviar via
        // requestSubmit() depois de um delay) e travava a tela sempre que
        // o formulário tinha sua própria confirmação (onsubmit="return
        // confirm(...)" ou um listener de 'submit'): a película escura já
        // tinha aparecido ANTES do confirm() rodar, e se o usuário
        // cancelasse, nada escondia ela de volta -- a tela "travava" na
        // transição (bug real, relatado por usuários). O listener de
        // 'submit' mais abaixo resolve isso checando defaultPrevented.
    }, false);

    // Envio de formulário: escuta o evento 'submit' (fase de bolha, no
    // document) em vez do 'click' do botão. Diferença crucial: quando o
    // evento 'submit' chega até aqui, qualquer confirmação própria do
    // formulário (onsubmit="return confirm(...)" ou um listener de
    // 'submit' anexado direto nele) já rodou -- fica mais perto do alvo
    // do evento (o próprio form) e dispara antes, na fase de bolha, de
    // chegar num listener no document. Se o usuário cancelou (confirm()
    // retornou false), o navegador já marca esse 'submit' como
    // defaultPrevented sozinho -- então, checando isso, simplesmente não
    // mostramos a película nem reenviamos nada, e a página continua
    // exibida normalmente, sem travar em lugar nenhum.
    document.addEventListener('submit', function (evt) {
        var form = evt.target;
        if (!(form instanceof HTMLFormElement)) return;
        if (form.dataset.flNoTransition !== undefined) return;

        // Este 'submit' é o reenvio programático feito por nós mesmos logo
        // abaixo (form.requestSubmit()) -- deixa passar direto dessa vez,
        // sem entrar de novo neste mesmo fluxo (senão nunca terminaria).
        if (form.dataset.flTransitionArmed) {
            delete form.dataset.flTransitionArmed;
            return;
        }

        // A confirmação própria do form (se houver) já rodou antes de
        // chegar aqui -- se ela cancelou o envio, respeita e não faz nada.
        if (evt.defaultPrevented) return;

        evt.preventDefault();
        showOverlay();
        window.setTimeout(function () {
            form.dataset.flTransitionArmed = '1';
            if (typeof form.requestSubmit === 'function') {
                form.requestSubmit(evt.submitter || undefined);
            } else {
                form.submit();
            }
        }, NAV_DELAY_MS);
    }, false);

    // Garante que a película não fique visível se o usuário voltar
    // pelo histórico do navegador (bfcache).
    window.addEventListener('pageshow', function () {
        window.clearTimeout(timerPelicula);
        hideOverlay();
        if (menuAtivoOriginal) {
            marcarNoMenu(menuAtivoOriginal.menu, menuAtivoOriginal.item);
            menuAtivoOriginal = null;
        }
    });

    // Expõe show/hide para outras telas chamarem a mesma película em
    // transições que não são navegação de página (ex: entrar no modo
    // treino em tela cheia ao clicar em "Iniciar treino").
    window.FitLogPageTransition = {
        show: showOverlay,
        hide: hideOverlay,
        NAV_DELAY_MS: NAV_DELAY_MS
    };
})();
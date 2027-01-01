/* Toque que o iPhone não transforma em clique.
 *
 * Num toque, o Safari avisa primeiro "o dedo passou por cima" (mousemove) e
 * só depois o clique. Quando algo muda na tela nesse meio-tempo, ele para no
 * primeiro aviso: o botão fica com a cor de "dedo em cima" e nada acontece.
 * Foi o que se viu na aba Senha do Meu Perfil em jan/2027.
 *
 * Aqui, se o toque chegou até o "passou por cima" e o clique não veio, ele é
 * feito. Rolar a tela, parar a rolagem com o dedo e segurar o botão não
 * geram esse aviso (ou demoram demais) e continuam sem clicar em nada.
 */
(function () {
    'use strict';

    const CLICAVEL = 'a[href], button, summary, label, [role="button"], [role="tab"], [onclick], ' +
        'input[type="checkbox"], input[type="radio"], input[type="submit"], input[type="button"]';
    const ESPERA_MS = 350;      // o Safari pode atrasar o clique até perto disso
    const TOQUE_MAX_MS = 500;   // mais que isso é segurar, não tocar
    const MEXEU_PX = 10;

    let toque = null;           // { alvo, x, y, inicio, fim }
    let timer = null;
    let feito = null;           // { alvo, quando }: clique feito aqui

    function esquecer() {
        clearTimeout(timer);
        timer = null;
        toque = null;
    }

    document.addEventListener('pointerdown', function (e) {
        esquecer();
        if (e.pointerType !== 'touch' || !e.isPrimary || !e.target.closest) return;
        const alvo = e.target.closest(CLICAVEL);
        if (alvo) toque = { alvo: alvo, x: e.clientX, y: e.clientY, inicio: Date.now(), fim: 0 };
    }, true);

    document.addEventListener('pointercancel', esquecer, true);

    document.addEventListener('pointerup', function (e) {
        if (!toque) return;
        const parado = Math.hypot(e.clientX - toque.x, e.clientY - toque.y) < MEXEU_PX;
        if (!parado || Date.now() - toque.inicio > TOQUE_MAX_MS) { esquecer(); return; }
        toque.fim = Date.now();
    }, true);

    document.addEventListener('mousemove', function (e) {
        if (!toque || !toque.fim || timer) return;
        if (Date.now() - toque.fim > 700 || !toque.alvo.contains(e.target)) { esquecer(); return; }
        const alvo = toque.alvo;
        timer = setTimeout(function () {
            esquecer();
            if (!alvo.isConnected || alvo.disabled || !alvo.getClientRects().length) return;
            feito = { alvo: alvo, quando: Date.now() };
            alvo.click();
        }, ESPERA_MS);
    }, true);

    // O caminho normal: o clique veio, não há o que fazer.
    document.addEventListener('mousedown', esquecer, true);

    document.addEventListener('click', function (e) {
        esquecer();
        // O clique do Safari chegou atrasado, depois do feito aqui: vale um só.
        if (e.isTrusted && feito && Date.now() - feito.quando < 700 && feito.alvo.contains(e.target)) {
            e.preventDefault();
            e.stopImmediatePropagation();
        }
        if (e.isTrusted) feito = null;
    }, true);
})();

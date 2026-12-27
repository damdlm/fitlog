/**
 * Pulso do crash-watchdog.js: um relógio fora da página.
 *
 * Serve para separar dois casos que, vistos da página, são iguais (nenhum
 * quadro desenhado por vários segundos):
 *  - a página travou: este relógio continuou batendo;
 *  - o aparelho pausou o app (câmera, escolha de foto, troca de app): este
 *    relógio parou junto.
 */
'use strict';
var batidas = 0, anteriores = 0;
setInterval(function () { batidas += 1; }, 500);
self.onmessage = function (evt) {
    if (evt.data === 'conferir') {
        // O 1º quadro depois de travar pode chegar com a hora antiga: a página
        // avisa que está viva antes de perceber a demora. Vale a maior contagem.
        self.postMessage(Math.max(batidas, anteriores) * 500);
        return;
    }
    anteriores = batidas;   // a página avisou que está viva
    batidas = 0;
};

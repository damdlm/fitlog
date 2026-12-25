/* ==========================================================
   "Você quis dizer ana@gmail.com?"

   E-mail com o domínio digitado errado (gmial.com, hotmail.con) passa na
   checagem de formato, e a pessoa nunca recebe a confirmação nem consegue
   recuperar a senha. Ao sair do campo, se o domínio for quase igual a um
   conhecido, aparece um botão que corrige com um toque. Só sugere: não
   impede de enviar.

   Uso: <input type="email" data-sugerir-email>
   window.FitLogEmail.sugerir('ana@gmial.com') -> 'ana@gmail.com' ou ''
   ========================================================== */
(function () {
    'use strict';

    var CONHECIDOS = ['gmail.com', 'hotmail.com', 'outlook.com', 'yahoo.com', 'yahoo.com.br', 'icloud.com',
        'hotmail.com.br', 'outlook.com.br', 'live.com', 'uol.com.br', 'bol.com.br', 'terra.com.br', 'msn.com'];
    // Existem de verdade e parecem erro de um dos de cima.
    var EXISTEM = ['ymail.com', 'mail.com', 'email.com', 'me.com', 'mac.com', 'ig.com.br', 'globo.com', 'globomail.com',
        'gmx.com', 'aol.com', 'zoho.com', 'proton.me', 'uol.com', 'live.com.br', 'live.com.pt', 'hotmail.es', 'hotmail.fr',
        'yahoo.com.ar', 'yahoo.es', 'outlook.pt', 'outlook.es'];

    // Trocas, faltas e sobras de letra entre dois textos; vizinhas invertidas contam 1.
    function distancia(a, b) {
        var d = [], i, j;
        for (i = 0; i <= a.length; i++) { d[i] = [i]; }
        for (j = 1; j <= b.length; j++) { d[0][j] = j; }
        for (i = 1; i <= a.length; i++) {
            for (j = 1; j <= b.length; j++) {
                var custo = a[i - 1] === b[j - 1] ? 0 : 1;
                d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + custo);
                if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
                    d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1);
                }
            }
        }
        return d[a.length][b.length];
    }

    function sugerir(email) {
        var m = /^([^@\s]+)@([^@\s]+)$/.exec(String(email || '').trim().toLowerCase());
        if (!m) return '';
        var dominio = m[2];
        if (CONHECIDOS.indexOf(dominio) >= 0 || EXISTEM.indexOf(dominio) >= 0) return '';
        if (dominio === 'gmail.com.br') return m[1] + '@gmail.com';   // não existe
        var melhor = '', menor = 3;
        CONHECIDOS.forEach(function (c) {
            var n = distancia(dominio, c);
            // Domínio curto (msn.com, live.com): só uma letra de diferença.
            if (n < menor && n <= (c.length > 8 ? 2 : 1)) { menor = n; melhor = c; }
        });
        return melhor ? m[1] + '@' + melhor : '';
    }

    function ligar(campo) {
        var aviso = document.createElement('button');
        aviso.type = 'button';
        aviso.className = 'btn btn-link btn-sm p-0 mt-1 text-start fl-email-sugestao';
        aviso.hidden = true;
        var grupo = campo.closest('.login-input-group') || campo;
        grupo.insertAdjacentElement('afterend', aviso);

        function conferir() {
            var s = sugerir(campo.value);
            aviso.hidden = !s;
            aviso.textContent = s ? 'Você quis dizer ' + s + '? Toque para corrigir.' : '';
            aviso._valor = s;
        }
        campo.addEventListener('blur', conferir);
        campo.addEventListener('input', function () { aviso.hidden = true; });
        aviso.addEventListener('click', function () {
            campo.value = aviso._valor;
            aviso.hidden = true;
            campo.dispatchEvent(new Event('input', { bubbles: true }));
            campo.dispatchEvent(new Event('blur'));   // refaz a checagem de "já tem conta"
        });
    }

    window.FitLogEmail = { sugerir: sugerir };
    document.querySelectorAll('input[data-sugerir-email]').forEach(ligar);
})();

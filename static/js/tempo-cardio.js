/* Tempo do cardio em mm:ss (registrar treino, modal do cardio e editar
   treino do calendário).

   - Campo: <input class="fl-tempo-mmss">. Os números entram da direita
     para a esquerda, como num cronômetro: 1, 2, 3, 0 -> "12:30". Ao sair
     do campo, um número curto sem ":" vale como minutos ("20" -> "20:00")
     e segundos acima de 59 viram minutos ("1:75" -> "02:15").
   - O servidor (services/cardio.py) aceita "mm:ss", "h:mm:ss" e também um
     número sozinho em minutos (rascunhos e fila offline do formato antigo).

   window.FitLogTempoCardio.segundos("12:30") -> 750
   window.FitLogTempoCardio.minutos("12:30")  -> 12.5
   window.FitLogTempoCardio.texto(750)        -> "12:30"
*/
(function () {
    'use strict';

    var MAX_SEGUNDOS = 600 * 60;

    function segundos(valor) {
        var t = String(valor === null || valor === undefined ? '' : valor).trim();
        if (!t) return 0;
        if (t.indexOf(':') >= 0) {
            var partes = t.split(':');
            if (partes.length > 3) return 0;
            var total = 0;
            for (var i = 0; i < partes.length; i++) {
                if (!/^\d*$/.test(partes[i])) return 0;
                total = total * 60 + (parseInt(partes[i] || '0', 10) || 0);
            }
            return total;
        }
        var n = parseFloat(t.replace(',', '.'));  // número sozinho = minutos
        return isFinite(n) && n > 0 ? Math.round(n * 60) : 0;
    }

    function minutos(valor) {
        return segundos(valor) / 60;
    }

    function texto(seg) {
        seg = Math.max(0, Math.round(Number(seg) || 0));
        if (!seg) return '';
        var m = Math.floor(seg / 60);
        var s = seg % 60;
        return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
    }

    // Enquanto digita: só números, ":" antes dos dois últimos.
    function mascarar(el) {
        var digitos = el.value.replace(/\D/g, '').replace(/^0+(?=\d)/, '').slice(0, 5);
        var novo = digitos.length > 2 ? digitos.slice(0, -2) + ':' + digitos.slice(-2) : digitos;
        if (novo !== el.value) el.value = novo;
    }

    // Ao sair do campo: normaliza para mm:ss.
    function normalizar(el) {
        var v = el.value.trim();
        if (!v) return;
        var seg = v.indexOf(':') >= 0 ? segundos(v) : (parseInt(v, 10) || 0) * 60;
        var novo = texto(Math.min(seg, MAX_SEGUNDOS));
        if (novo !== el.value) {
            el.value = novo;
            // rascunho, resumo e "completo" da linha acompanham o valor final
            el.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }

    document.addEventListener('input', function (e) {
        if (e.target && e.target.classList && e.target.classList.contains('fl-tempo-mmss')) mascarar(e.target);
    });
    document.addEventListener('focusout', function (e) {
        if (e.target && e.target.classList && e.target.classList.contains('fl-tempo-mmss')) normalizar(e.target);
    });

    window.FitLogTempoCardio = {
        segundos: segundos,
        minutos: minutos,
        texto: texto,
        normalizar: normalizar,
        MAX_SEGUNDOS: MAX_SEGUNDOS
    };
})();

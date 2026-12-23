/* ==========================================================
   Confere os valores antes de salvar um treino (Registrar treino e
   "editar treino" do calendário).

   Os dois formulários usam novalidate. A checagem do navegador travava
   o botão Salvar SEM AVISO quando o valor recusado estava num campo
   escondido (tabela de séries: 32,3 kg não é múltiplo de 0,5; 150 reps
   passa do máximo). Aqui o motivo aparece, com o nome do exercício.

   Limites iguais aos do servidor (utils/validators.py e
   services/cardio.py), que recusa o treino se algo passar daqui.

   window.FitLogValidaTreino = {
     erros(form)    -> [{ linha, campo, texto }]
     conferir(form) -> true se pode salvar; senão marca o campo, leva até
                       ele, avisa e devolve false
   }
   ========================================================== */
(function () {
    'use strict';

    var CARGA_MAX = 1000, REPS_MAX = 100, KM_MAX = 500, MAX_SEGUNDOS = 600 * 60;

    function nomeDe(linha) {
        var el = linha.querySelector('.exercicio-nome-trunc, .editar-registro-nome');
        return ((el && (el.dataset.fullNome || el.textContent)) || 'Exercício').trim();
    }

    function numero(campo) {
        var v = String(campo.value).trim().replace(',', '.');
        return v === '' ? null : Number(v);
    }

    // Com texto que não é número ("12-3"), o campo devolve '' e badInput.
    function erroDe(campo, tipo) {
        if (!campo || campo.disabled) return '';
        if (campo.validity && campo.validity.badInput) return 'isso não é um número.';
        var n = numero(campo);
        if (n === null) return '';
        if (tipo === 'carga') {
            return n >= 0 && n <= CARGA_MAX ? '' : 'carga de ' + campo.value + ' kg não vale (use de 0 a ' + CARGA_MAX + ').';
        }
        if (tipo === 'reps') {
            return n >= 0 && n <= REPS_MAX && n === Math.floor(n) ? ''
                : campo.value + ' repetições não vale (use um número inteiro até ' + REPS_MAX + ').';
        }
        return n >= 0 && n <= KM_MAX ? '' : campo.value + ' km não vale (use de 0 a ' + KM_MAX + ').';
    }

    function errosDaLinha(linha) {
        var lista = [];
        var wrap = linha.closest('.exercise-row-wrap, .editar-registro-card-wrap') || linha;
        function ver(campo, tipo, onde) {
            var e = erroDe(campo, tipo);
            if (e) lista.push({ linha: linha, campo: campo, texto: nomeDe(linha) + (onde || '') + ': ' + e });
        }
        var tempo = linha.querySelector('.cardio-duracao, input[name^="duracao_"]');
        if (tempo) {
            if (!tempo.disabled && window.FitLogTempoCardio && window.FitLogTempoCardio.segundos(tempo.value) > MAX_SEGUNDOS) {
                lista.push({ linha: linha, campo: tempo, texto: nomeDe(linha) + ': o tempo passa de 10 horas.' });
            }
            ver(linha.querySelector('.cardio-distancia, input[name^="distancia_"]'), 'km');
            return lista;
        }
        var carga = linha.querySelector('.carga-input'), reps = linha.querySelector('.reps-input');
        if (!carga || carga.disabled) return lista;
        ver(carga, 'carga');
        ver(reps, 'reps');
        var series = linha.querySelector('[name^="num_series_"]');
        var quantas = parseInt(series && series.value, 10) || 0;
        if (!lista.length && numero(reps) > 0 && quantas < 1) {
            lista.push({ linha: linha, campo: series, texto: nomeDe(linha) + ': escolha o número de séries.' });
        }
        var modo = wrap.querySelector('.modo-series-flag');
        if (!lista.length && modo && modo.value === 'individual') {
            wrap.querySelectorAll('.carga-serie-input, .reps-serie-input').forEach(function (c) {
                var n = parseInt(c.dataset.serie, 10);
                if (n <= quantas) ver(c, c.classList.contains('carga-serie-input') ? 'carga' : 'reps', ', série ' + n);
            });
        }
        return lista;
    }

    function erros(form) {
        var lista = [];
        form.querySelectorAll('.exercise-row[data-exercicio-id], .editar-registro-card').forEach(function (linha) {
            lista = lista.concat(errosDaLinha(linha));
        });
        return lista;
    }

    function mostrar(item) {
        var campo = item.campo;
        // Campo da tabela de séries fica escondido: marca o do card.
        if (campo.type === 'hidden' || !campo.offsetParent) {
            campo = item.linha.querySelector(campo.classList.contains('reps-serie-input') ? '.reps-input' : '.carga-input') || campo;
        }
        campo.classList.add('is-invalid');
        campo.addEventListener('input', function () { campo.classList.remove('is-invalid'); }, { once: true });
        item.linha.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }

    function conferir(form) {
        var lista = erros(form);
        if (!lista.length) return true;
        mostrar(lista[0]);
        var texto = lista[0].texto + (lista.length > 1 ? ' (e mais ' + (lista.length - 1) + ' para corrigir)' : '');
        if (window.FitLogUtils && typeof window.FitLogUtils.showToast === 'function') {
            window.FitLogUtils.showToast(texto, 'error', 7000);
        } else {
            alert(texto);
        }
        return false;
    }

    // Calendário, ao digitar no card:
    // - a carga (ou repetição) nova vale para todas as séries, como na tela
    //   de registro. Sem isto, num treino com séries diferentes o servidor
    //   lia só os campos por série e a mudança do card se perdia;
    // - exercício "não apontado" abre com 0 séries e passa para 3.
    document.addEventListener('input', function (evt) {
        var linha = evt.target.closest && evt.target.closest('.editar-registro-card');
        if (!linha || !evt.target.matches('.carga-input, .reps-input')) return;
        linha.querySelectorAll(evt.target.matches('.carga-input') ? '.carga-serie-input' : '.reps-serie-input').forEach(function (c) {
            c.value = evt.target.value;
        });
        if (!(numero(evt.target) > 0)) return;
        var series = linha.querySelector('.stepper-valor');
        if (series && (parseInt(series.value, 10) || 0) < 1) series.value = 3;
    });

    window.FitLogValidaTreino = { erros: erros, conferir: conferir };
})();

/**
 * Peso corporal: funções comuns às telas que mostram ou lançam o peso
 * (resumo pós-treino, Início e Estatísticas).
 *
 * - O peso tem 3 casas decimais (81,150 kg), como no banco
 *   (pesos_corporais.peso_kg NUMERIC(6,3); services/peso_service.py).
 * - − e + mudam 0,1 kg e mantêm as outras casas (81,150 → 81,250).
 * - Faixa aceita: 30 a 300 kg.
 *
 * Visual do campo e dos botões: static/css/peso-card.css.
 */
(function () {
    'use strict';

    var MIN = 30, MAX = 300, PASSO = 0.1, CASAS = 3;

    function arred(v) { return Math.round(v * 1000) / 1000; }

    function fmt(n) {
        return Number(n).toFixed(CASAS).replace('.', ',');
    }

    function fmtVar(v) {
        v = arred(Number(v) || 0);
        if (v === 0) return fmt(0) + ' kg';
        return (v > 0 ? '+' : '−') + fmt(Math.abs(v)) + ' kg';
    }

    function fmtData(iso) {
        var p = String(iso || '').split('-');
        return p.length === 3 ? p[2] + '/' + p[1] : '';
    }

    // "81,15" / "81.150" -> 81.15; texto que não é número -> null.
    function ler(campo) {
        var txt = String((campo && campo.value) || '').trim().replace(',', '.');
        if (!/^\d+(\.\d*)?$|^\.\d+$/.test(txt)) return null;
        var v = parseFloat(txt);
        return isFinite(v) ? arred(v) : null;
    }

    // Peso muito longe do último: 90 no lugar de 80 também cai na faixa
    // aceita, muda a média, o gráfico e o alerta do professor. Devolve o
    // texto da pergunta, ou '' se está coerente ou se este valor já foi
    // confirmado. Tolera 5% e mais 2% por mês entre as pesagens.
    // "ultimo": { data: 'AAAA-MM-DD', peso } ou null.
    function duvida(campo, v, ultimo, dia) {
        if (!ultimo || !ultimo.peso || campo._confirmado === v) return '';
        var dias = dia && ultimo.data ? Math.abs(new Date(dia) - new Date(ultimo.data)) / 86400000 : 0;
        if (Math.abs(v / ultimo.peso - 1) <= Math.min(0.3, 0.05 + 0.02 * dias / 30)) return '';
        campo._confirmado = v;
        return 'Bem diferente do último (' + fmt(ultimo.peso) + ' kg' + (ultimo.data ? ' em ' + fmtData(ultimo.data) : '') +
            '). Se está certo, toque em Salvar de novo.';
    }

    function valido(v) { return v != null && v >= MIN && v <= MAX; }

    // − e +: parte do que está no campo (ou de "base", se vazio).
    function ajustar(campo, sinal, base) {
        var v = ler(campo);
        if (v == null) v = base != null ? Number(base) : 70;
        v = Math.min(MAX, Math.max(MIN, arred(v + sinal * PASSO)));
        campo.value = fmt(v);
        return v;
    }

    // Liga − / + / Enter / selecionar ao tocar. "aoMudar" limpa o erro.
    function ligar(opcoes) {
        var campo = opcoes.campo;
        function base() { return typeof opcoes.base === 'function' ? opcoes.base() : opcoes.base; }
        function mudou() { if (opcoes.aoMudar) opcoes.aoMudar(); }
        if (opcoes.menos) opcoes.menos.addEventListener('click', function () { ajustar(campo, -1, base()); mudou(); });
        if (opcoes.mais) opcoes.mais.addEventListener('click', function () { ajustar(campo, 1, base()); mudou(); });
        campo.addEventListener('focus', function () { this.select(); });
        campo.addEventListener('input', mudou);
        // Ao sair do campo, mostra com as 3 casas (81,15 → 81,150).
        campo.addEventListener('blur', function () {
            var v = ler(campo);
            if (valido(v)) campo.value = fmt(v);
        });
        if (opcoes.aoEnter) {
            campo.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') { e.preventDefault(); opcoes.aoEnter(); }
            });
        }
    }

    window.FitLogPeso = {
        MIN: MIN, MAX: MAX, PASSO: PASSO,
        MSG_FAIXA: 'Informe um peso entre 30 e 300 kg.',
        fmt: fmt, fmtVar: fmtVar, fmtData: fmtData,
        ler: ler, valido: valido, duvida: duvida, ajustar: ajustar, ligar: ligar
    };
})();

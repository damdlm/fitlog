/**
 * inicio-aluno-tour.js -- Tour guiado da tela Início (templates/aluno/dashboard.html),
 * usada pelo aluno e pelo professor no próprio treino. Usa o motor
 * static/js/fl-tour-core.js (Driver.js local) e o tema css/registrar-treino-tour.css.
 *
 * Passos cujo elemento não está na tela (sugestão do professor, últimos
 * treinos de quem ainda não treinou) são ignorados pelo motor.
 */
(function () {
    'use strict';
    if (!window.FlTour) return;

    var scriptEl = document.currentScript;

    function passos() {
        // Sem ficha ativa o cartão não tem treino sugerido.
        var temTreino = !!document.querySelector('#iniHoje .ini-hoje-ex');
        // Tela baixa: o cartão inteiro e o balão não cabem juntos.
        var baixa = window.innerHeight < 720;
        return [
            {
                element: '.dash-sugestao-ficha',
                popover: {
                    title: 'Ficha do seu professor',
                    description: 'Ele sugeriu uma ficha nova. Toque para ver os treinos e decidir se aceita.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: baixa ? '#iniHoje .ini-comecar' : '#iniHoje',
                popover: {
                    title: 'O que treinar hoje',
                    description: temTreino
                        ? 'O próximo treino da sua ficha, já na ordem certa. <b>Começar</b> abre ele direto.'
                        : 'Com uma ficha ativa, o app mostra aqui o treino de cada dia. O botão leva ao próximo passo.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: '#iniSemana',
                popover: {
                    title: 'Esta semana',
                    description: 'Os dias em que você já treinou.'
                        + (temTreino ? ' A conta usa o número de treinos da sua ficha.' : ''),
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#iniPeso',
                popover: {
                    title: 'Peso de hoje',
                    description: 'Anote o peso sem precisar estar treinando. A média de 7 dias aparece com as próximas pesagens.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#iniAvaliacao',
                popover: {
                    title: 'Avaliação física',
                    description: 'Registre as suas medidas e veja a mudança em um corpo 3D.',
                    side: 'top', align: 'center'
                }
            },
            {
                // Só o título: a lista passa da altura da tela no celular.
                element: '#iniUltimos .ini-card-titulo',
                popover: {
                    title: 'Últimos treinos',
                    description: 'Toque num treino para ver o que foi feito. O <b>calendário</b> tem todos.',
                    side: 'top', align: 'center'
                }
            }
        ];
    }

    var tour = window.FlTour.criar({
        tela: 'inicio-aluno',
        scriptEl: scriptEl,
        passos: { pagina: passos }
    });

    function init() {
        tour.ligarBotao('btnTourInicioAluno', 'pagina');
        if (document.getElementById('iniHoje')) {
            tour.iniciarAposAtraso('pagina', 1200);
        }
    }

    if (document.readyState === 'complete') init();
    else window.addEventListener('load', init);
})();

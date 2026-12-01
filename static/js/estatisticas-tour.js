/**
 * estatisticas-tour.js -- Tour guiado da tela de Estatísticas do aluno
 * (templates/aluno/estatisticas.html). Usa o motor static/js/fl-tour-core.js
 * (Driver.js local) e o tema css/registrar-treino-tour.css.
 *
 * Passeio único ("pagina"): filtro de período, mapa muscular, volume por
 * músculo (e compartilhar) e evolução do volume. Seções sem dados ficam de fora
 * (o motor ignora passos cujo elemento não está visível).
 */
(function () {
    'use strict';
    if (!window.FlTour) return;

    var scriptEl = document.currentScript;

    function passos() {
        return [
            {
                element: '#barraPeriodo',
                popover: {
                    title: 'Escolha o período',
                    description: 'Este filtro vale para as seções de baixo: 7 dias, 30 dias e outros intervalos, '
                        + 'ou um período <b>personalizado</b> com data inicial e final.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: '#mapaMuscular .card-header',
                popover: {
                    title: 'Mapa muscular',
                    description: 'O corpo de frente e de costas. <b>Séries</b>: quantas séries cada músculo recebeu na semana, contra uma faixa de referência (ou o que a ficha prevê). '
                        + '<b>Recuperação</b>: quem ainda está se recuperando e quem já pode treinar.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#volumeMusculo .card-header',
                popover: {
                    title: 'Volume por músculo',
                    description: 'Mostra como o seu volume se divide entre os grupos musculares, '
                        + 'em gráfico e em ranking. Ajuda a ver o que está sendo pouco trabalhado. '
                        + 'O botão <b>Compartilhar</b> gera uma imagem com esse resumo.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#filtrosEvolucao',
                popover: {
                    title: 'Evolução do volume',
                    description: 'Veja o volume de <b>todos</b> os treinos juntos ou só de um deles (A, B, C...).',
                    side: 'bottom', align: 'end'
                }
            },
            {
                element: '#filtroPeriodoEvolucao',
                popover: {
                    title: 'Período do gráfico',
                    description: 'Este gráfico tem o seu próprio período, separado do filtro do topo.',
                    side: 'bottom', align: 'start'
                }
            },
            {
                element: '#toolbarEvolucao',
                popover: {
                    title: 'Agrupar por semana ou por treino',
                    description: 'Alterne a forma de ver o gráfico: somando por semana ou treino a treino.',
                    side: 'top', align: 'center'
                }
            }
        ];
    }

    var tour = window.FlTour.criar({
        tela: 'estatisticas',
        scriptEl: scriptEl,
        passos: { pagina: passos }
    });

    function init() {
        tour.ligarBotao('btnTourEstatisticas', 'pagina');
        if (document.getElementById('barraPeriodo')) {
            // Espera o loader/transição e os gráficos carregarem.
            tour.iniciarAposAtraso('pagina', 1600);
        }
    }

    if (document.readyState === 'complete') init();
    else window.addEventListener('load', init);
})();

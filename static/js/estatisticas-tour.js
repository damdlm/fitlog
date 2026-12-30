/**
 * estatisticas-tour.js -- Tour guiado da tela de Estatísticas do aluno
 * (templates/aluno/estatisticas.html). Usa o motor static/js/fl-tour-core.js
 * (Driver.js local) e o tema css/registrar-treino-tour.css.
 *
 * Passeio único ("pagina"): atalhos, mapa muscular, volume por músculo,
 * evolução do volume (filtros e como ler o gráfico), cardio e peso.
 * Com data-contexto="professor" entra o desempenho por treino. Seções sem dados ficam de fora (o motor ignora passos cujo
 * elemento não está visível).
 */
(function () {
    'use strict';
    if (!window.FlTour) return;

    var scriptEl = document.currentScript;
    // O professor vê a mesma tela com os dados de um aluno, sem compartilhar.
    var doProfessor = (scriptEl && scriptEl.getAttribute('data-contexto')) === 'professor';

    function passos() {
        return [
            {
                element: '.est-atalhos',
                popover: {
                    title: 'Atalhos',
                    description: 'Vá direto ao mapa muscular, aos músculos, ao volume, ao cardio ou ao peso.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: '#mapaMuscular .card-header',
                popover: {
                    title: 'Mapa muscular',
                    description: '<b>Séries</b>: quantas séries cada músculo recebeu na semana, contra uma faixa de referência. '
                        + 'Troque a semana nas setas ou veja o <b>Previsto na ficha</b>. '
                        + '<b>Recuperação</b>: quem ainda se recupera e quem já pode treinar.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: '#btnCompartilharMapa',
                popover: {
                    title: 'Compartilhar',
                    description: 'Cada seção tem este botão: gera uma imagem pronta para o WhatsApp ou o '
                        + 'Instagram, nos temas Light, Tech ou Rock.',
                    side: 'left', align: 'center'
                }
            },
            {
                element: '#volumeMusculo .card-header',
                popover: {
                    title: 'Volume por músculo',
                    description: 'Como o volume se divide entre os músculos no período escolhido '
                        + '(7, 30 ou 90 dias, ou <b>Selecionar</b>), em gráfico e em ranking. '
                        + 'Mostra o que está sendo pouco trabalhado.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: '#filtrosEvolucao',
                popover: {
                    title: 'Evolução do volume',
                    description: 'Todos os treinos juntos ou só um deles (A, B, C...). '
                        + 'Logo abaixo, o período do gráfico: 7, 30 ou 90 dias, ou <b>Selecionar</b>.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: ['#evolucaoChart', '#toolbarEvolucao'],
                popover: {
                    title: 'Como ler o gráfico',
                    description: '<b>Barras</b>: carga média de cada treino. <b>Linha</b>: volume total '
                        + '(peso × repetições × séries). Abaixo, veja <b>por semana</b> ou <b>por treino</b>.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#cardioSemana .card-header',
                popover: {
                    title: 'Cardio da semana',
                    description: 'Tempo por dia e os últimos cardios. Toque num dia para ver o que foi feito.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: '#estDesempenhoTreino .card-header',
                popover: {
                    title: 'Desempenho por treino',
                    description: 'Um cartão por treino (A, B, C...) com exercícios, registros e volume. '
                        + 'Em <b>Ficha</b> você escolhe uma ficha do aluno ou todas.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: '#pesoCorporal .card-header',
                popover: {
                    title: 'Peso corporal',
                    description: (doProfessor ? '<b>Lançar peso</b> registra uma pesagem do aluno. '
                        : '<b>Pesagem</b> registra o peso de hoje ou de outro dia. ')
                        + 'O gráfico mostra a média de 7 dias, sem o sobe e desce de um dia para o outro.',
                    side: 'top', align: 'center'
                }
            }
        ];
    }

    var tour = window.FlTour.criar({
        tela: doProfessor ? 'professor-estatisticas-aluno' : 'estatisticas',
        scriptEl: scriptEl,
        // v2 (dez/2026): passos revistos (atalhos, leitura do gráfico,
        // cardio, compartilhar) -- abre de novo uma vez para todos.
        versao: 'v2',
        passos: { pagina: passos }
    });

    function init() {
        tour.ligarBotao('btnTourEstatisticas', 'pagina');
        if (document.getElementById('mapaMuscular')) {
            // Espera o loader/transição e os gráficos carregarem.
            tour.iniciarAposAtraso('pagina', 1600);
        }
    }

    if (document.readyState === 'complete') init();
    else window.addEventListener('load', init);
})();
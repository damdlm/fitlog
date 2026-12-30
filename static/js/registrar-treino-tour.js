/**
 * registrar-treino-tour.js -- Product tour da tela "Registrar Treino"
 * (Driver.js, servido localmente em static/vendor/driverjs/).
 *
 * Três passeios, um para cada momento da tela:
 *   1) "inicio": escolher data e treino (tela sem exercícios carregados).
 *   2) "preinicio": a lista do treino antes de começar, com "Selecionar
 *      dados" (último/melhor/meta) e o botão de iniciar.
 *   3) "treino": modo treino em tela cheia (cronômetro e ações, cartões
 *      de exercício, séries, avulso, cardio, cancelar e descanso).
 *
 * Cada passeio abre sozinho só na primeira vez (flag no localStorage,
 * separada por usuário) e pode ser reaberto pelos botões "Tutorial"
 * (#btnTourRegistrarInicio e #btnTourRegistrarTreino).
 *
 * Não mexe em nenhum fluxo da tela: só lê o DOM e desenha por cima.
 * disableActiveInteraction evita que um toque no elemento destacado
 * (ex: "Salvar") dispare a ação de verdade durante o tour.
 */
(function () {
    'use strict';
    if (!window.FlTour) return;

    var scriptEl = document.currentScript;
    var CLASSE_MODO_TREINO = 'fl-modo-treino-ativo';

    // ---------- passos ----------
    function passosInicio() {
        return [
            {
                element: '#campoDataTreino',
                popover: {
                    title: 'Data do treino',
                    description: 'Por padrão é hoje. Se esqueceu de registrar um treino, '
                        + 'toque aqui e escolha o dia em que ele aconteceu.',
                    side: 'bottom',
                    align: 'center'
                }
            },
            {
                element: '#linhaTreinoSelect',
                popover: {
                    title: 'Escolha o treino',
                    description: 'Toque no treino que você vai fazer. O <b>Sugerido</b> é o próximo da sua '
                        + 'ficha, mas você escolhe o que quiser. Na tela seguinte dá para conferir '
                        + 'os exercícios antes de começar.',
                    side: 'top',
                    align: 'center'
                }
            }
        ];
    }

    // Pré-início: a lista do treino, "Selecionar dados" (de onde vêm os
    // valores) e o botão de iniciar. Não roda com o alerta de "treino
    // realizado hoje" na tela.
    function passosPreInicio() {
        return [
            {
                element: '#preInicioTreinoOverlay .pre-inicio-lista',
                popover: {
                    title: 'Seu treino de hoje',
                    description: 'Os exercícios na ordem da ficha. Confira antes de começar.',
                    side: 'bottom',
                    align: 'center'
                }
            },
            {
                element: '#preInicioFonte',
                popover: {
                    title: 'De onde vêm os valores',
                    description: '<b>Último treino</b>: o que você fez da última vez. '
                        + '<b>Melhor treino</b>: a sua melhor sessão em cada exercício. '
                        + '<b>Meta</b>: a carga, as repetições e as séries da ficha. '
                        + 'A escolha fica salva para os próximos treinos.',
                    side: 'top',
                    align: 'center'
                }
            },
            {
                element: '#preInicioBtnPlay',
                popover: {
                    title: 'Iniciar treino',
                    description: 'Começa o cronômetro e abre o modo treino. '
                        + 'A tela fica acesa enquanto você treina.',
                    side: 'top',
                    align: 'center'
                }
            }
        ];
    }

    function passosTreino() {
        return [
            {
                element: '#top-save-bar',
                popover: {
                    title: 'Cronômetro e ações',
                    description: 'O tempo do treino corre aqui e é salvo junto. '
                        + '<b>Pausar</b> para o relógio e <b>Salvar</b> grava o treino e mostra o resumo, '
                        + 'pronto para compartilhar. A <b>seta</b> minimiza: use o resto do app e volte '
                        + 'pela barra laranja.',
                    side: 'bottom',
                    align: 'center'
                }
            },
            // Desktop (modo treino em 3 painéis): lista à esquerda e o exercício
            // aberto no centro. No celular estes elementos não existem e os
            // passos dos cartões (abaixo) entram no lugar.
            {
                element: '.mt3-lista',
                popover: {
                    title: 'Exercícios do treino',
                    description: 'Clique num exercício para abri-lo no centro. '
                        + 'Embaixo, quantos você já concluiu.',
                    side: 'right',
                    align: 'start'
                }
            },
            {
                element: '.mt3-centro',
                popover: {
                    title: 'O exercício aberto',
                    description: 'Carga e repetições de cada série, já preenchidas conforme a escolha do início '
                        + '(último treino, melhor treino ou meta); <b>Anterior</b> mostra a última vez e você '
                        + 'marca cada série ao terminar. <b>Adicionar série</b> aumenta a tabela. No alto: <b>Vou treinar hoje</b> (desligue para pular), '
                        + 'o <b>i</b> com o passo a passo e o ícone de imagem com o vídeo.',
                    side: 'right',
                    align: 'start'
                }
            },
            {
                element: '#registroForm .exercise-row',
                popover: {
                    title: 'Um cartão por exercício',
                    description: 'Toque no nome para ver os músculos trabalhados. '
                        + '<b>Última</b> mostra o que você fez da última vez, como referência. '
                        + 'O <b>i</b> abre o passo a passo e o ícone de imagem, a demonstração em vídeo.',
                    side: 'bottom',
                    align: 'center'
                }
            },
            {
                element: '#registroForm .exercise-row .exercicio-valores-grid',
                popover: {
                    title: 'Carga, repetições e séries',
                    description: 'Já vêm preenchidos conforme a escolha do início (último treino, '
                        + 'melhor treino ou meta). É só ajustar o que mudou hoje.',
                    side: 'top',
                    align: 'center'
                }
            },
            {
                element: '#registroForm .exercise-row .exercicio-switch-wrap',
                popover: {
                    title: 'Vou treinar hoje?',
                    description: 'Desmarque para pular o exercício: ele não entra no treino salvo.',
                    side: 'top',
                    align: 'start'
                }
            },
            {
                element: '#registroForm .exercise-row .btn-marcar-feito',
                popover: {
                    title: 'Marcar como feito',
                    description: 'Deixa o cartão verde para você ver o que já concluiu. '
                        + 'É só um lembrete: não muda o que é salvo.',
                    side: 'top',
                    align: 'end'
                }
            },
            {
                element: '#registroForm .btn-series-toggle',
                popover: {
                    title: 'Série por série',
                    description: 'Cargas ou repetições diferentes em cada série? A seta abre a tabela '
                        + 'aqui mesmo, com o que foi feito em cada série da última vez.',
                    side: 'left',
                    align: 'center'
                }
            },
            {
                element: '#registroForm .btn-adicionar-avulso',
                popover: {
                    title: 'Exercício avulso',
                    description: 'Aparelho ocupado ou quis trocar algo? Adicione um exercício só para '
                        + 'hoje, sem mexer na ficha. O <b>▶</b> da lista mostra o vídeo antes de escolher.',
                    side: 'top',
                    align: 'center'
                }
            },
            {
                element: '#btnAdicionarCardio',
                popover: {
                    title: 'Cardio',
                    description: 'Esteira, bike, corrida...: escolha o tipo, o tempo e, se quiser, a '
                        + 'distância e a intensidade. Entra no fim da lista e é salvo com o treino.',
                    side: 'top',
                    align: 'center'
                }
            },
            {
                element: '#btnCancelarTreino',
                popover: {
                    title: 'Desistir do treino',
                    description: 'Descarta o que foi registrado agora (pede confirmação). '
                        + 'Num treino já salvo que você está editando, vira <b>Cancelar edição</b>.',
                    side: 'top',
                    align: 'center'
                }
            },
            {
                element: '#cronoIntervaloBox',
                popover: {
                    title: 'Descanso entre séries',
                    description: 'Escolha um tempo e toque no play: ele avisa quando o descanso acabar.',
                    side: 'top',
                    align: 'center'
                }
            }
        ];
    }

    // Devolve a lista do modo treino ao topo (primeiro exercício): os últimos
    // passos rolam a lista até o fim (avulso, descanso).
    function voltarAoTopoDoModoTreino() {
        var corpo = document.getElementById('modoTreinoBody');
        if (!corpo) return;
        if (typeof corpo.scrollTo === 'function') {
            corpo.scrollTo({ top: 0, behavior: 'auto' });
        } else {
            corpo.scrollTop = 0;
        }
    }

    var tour = window.FlTour.criar({
        tela: 'registrar-treino',
        scriptEl: scriptEl,
        // v2 (dez/2026): passos revistos (minimizar, selecionar dados,
        // cancelar no fim da lista) -- abre de novo uma vez para todos.
        versao: 'v2',
        // A rolagem aqui é a do modo treino, não a da janela.
        fasesModal: ['inicio', 'preinicio', 'treino'],
        aoEncerrar: function (fase) {
            if (fase === 'treino') voltarAoTopoDoModoTreino();
        },
        passos: { inicio: passosInicio, preinicio: passosPreInicio, treino: passosTreino }
    });

    function observarModoTreino() {
        // revelarExercicios() liga a classe no <body> ao entrar no modo
        // treino (depois do toque no play da tela de pré-início, ou ao
        // restaurar um treino salvo).
        function abrir() {
            tour.iniciarAposAtraso('treino', 700, function () {
                return !!document.querySelector('#registroForm .exercise-row');
            });
        }
        if (document.body.classList.contains(CLASSE_MODO_TREINO)) { abrir(); return; }
        var observador = new MutationObserver(function () {
            if (document.body.classList.contains(CLASSE_MODO_TREINO)) {
                observador.disconnect();
                abrir();
            }
        });
        observador.observe(document.body, { attributes: true, attributeFilter: ['class'] });
    }

    function init() {
        tour.ligarBotao('btnTourRegistrarInicio', 'inicio');
        tour.ligarBotao('btnTourRegistrarTreino', 'treino');

        if (document.getElementById('exerciciosCard')) {
            // Pré-início na tela (e não o alerta de treino já realizado):
            // passeio curto dele primeiro; o do modo treino vem depois.
            if (document.getElementById('preInicioTreinoOverlay')
                    && !document.getElementById('preInicioEdicao')) {
                tour.iniciarAposAtraso('preinicio', 900, function () {
                    return !document.body.classList.contains(CLASSE_MODO_TREINO);
                });
            }
            observarModoTreino();
        } else if (!document.getElementById('rtAlertaVazio')
                   && document.getElementById('treinoPicker')) {
            // Tela de escolha (sem treino carregado). Espera o loader e a
            // transição de página terminarem antes de abrir.
            tour.iniciarAposAtraso('inicio', 900);
        }
    }

    if (document.readyState === 'complete') init();
    else window.addEventListener('load', init);
})();
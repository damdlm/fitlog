/**
 * index-tour.js -- Tour guiado da Tela inicial (templates/index.html).
 * Como a tela inicial é basicamente o ponto de partida do app, o passeio
 * apresenta a NAVEGAÇÃO (menu, registrar treino, sino, FitBot, perfil).
 * Usa o motor static/js/fl-tour-core.js (Driver.js local) e o tema
 * css/registrar-treino-tour.css.
 *
 * O menu muda conforme o dispositivo (barra inferior no celular, barra
 * superior no desktop) e conforme o perfil (aluno/professor). Cada passo
 * lista seletores alternativos e o motor usa o primeiro que estiver
 * visível; o que não existir para o perfil/dispositivo fica de fora.
 * data-contexto="professor" ajusta os textos.
 */
(function () {
    'use strict';
    if (!window.FlTour) return;

    var scriptEl = document.currentScript;
    var doProfessor = (scriptEl && scriptEl.getAttribute('data-contexto')) === 'professor';

    // Celular: barra de baixo (a do professor é diferente da do aluno).
    // Computador: menu lateral, pelo aria-label -- o title sai do item
    // enquanto o mouse está em cima dele (ver base.html).
    function noMenu(rotulo) { return 'a.mega-trigger[aria-label="' + rotulo + '"]'; }
    function naBarra(destino) { return '.bottom-nav a[href$="' + destino + '"]'; }

    function passos() {
        var celular = window.FlTour.visivel(document.querySelector('.bottom-nav'));
        var assinatura = document.querySelector('#userMenuDropdownWrapper a[href*="assinatura"]') ? ', assinatura' : '';
        return [
            {
                element: ['.bottom-nav', '.navbar-nav'],
                popover: {
                    title: 'Menu principal',
                    description: 'É por aqui que você navega pelo FitLog. Vamos ver os atalhos principais, um a um.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: [naBarra('/professor/dashboard'), noMenu('Painel')],
                popover: {
                    title: 'Painel',
                    description: 'O resumo dos seus alunos: quem treinou hoje, quem está parado e o que precisa de atenção.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: [naBarra('/professor/alunos'), noMenu('Meus Alunos')],
                popover: {
                    title: 'Seus alunos',
                    description: 'Monte fichas, veja o histórico e acompanhe cada aluno.'
                        + (celular ? ' O número vermelho mostra os pedidos de vínculo esperando resposta.' : ''),
                    side: 'top', align: 'center'
                }
            },
            {
                element: [noMenu('Solicitações')],
                popover: {
                    title: 'Solicitações',
                    description: 'Pedidos de novos alunos que querem treinar com você. O número vermelho indica quantos aguardam resposta.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: [naBarra('/aluno/dashboard'), noMenu('Início')],
                popover: {
                    title: doProfessor && celular ? 'Meu treino' : 'Início',
                    description: 'O seu <b>treino de hoje</b>, com o botão para começar, a semana, o peso e os últimos treinos.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: [noMenu('Cadastrar Treinos')],
                popover: {
                    title: 'Cadastrar treinos',
                    description: 'A sua ficha: os treinos A, B, C... e os exercícios de cada um.',
                    side: 'bottom', align: 'center'
                }
            },
            {
                element: ['.bottom-nav a[href*="calend"]', noMenu('Calendário')],
                popover: {
                    title: 'Calendário',
                    description: 'Veja os dias em que treinou, abra o que foi feito em cada um e corrija '
                        + 'um treino registrado.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: ['.bottom-nav-cta', '.btn-registrar-treino'],
                popover: {
                    title: 'Registrar treino',
                    description: (celular ? 'O botão <b>+</b>' : 'Este botão')
                        + ' abre o ' + (doProfessor ? 'seu próprio treino' : 'seu treino do dia')
                        + ' para anotar cargas, repetições e séries enquanto você treina.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: ['.bottom-nav a[href*="estatistica"]', noMenu('Estatísticas')],
                popover: {
                    title: 'Estatísticas',
                    description: 'Mapa muscular, volume, cardio e peso para você enxergar a sua evolução.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: ['.bottom-nav button[data-bs-target="#offcanvasMais"]'],
                popover: {
                    title: 'Ajustes',
                    description: 'O resto do menu: ' + (doProfessor ? 'o seu calendário, as suas estatísticas, ' : '')
                        + 'cadastrar treinos, seus exercícios e o ranking.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '.fitbot-toggle-btn',
                popover: {
                    title: 'FitBot',
                    description: 'O assistente do FitLog: tire dúvidas sobre treino e sobre o app, ou mande a '
                        + '<b>foto de um aparelho</b> para saber como usar.',
                    side: 'bottom', align: 'end'
                }
            },
            {
                element: '#notificacoesDropdownWrapper',
                popover: {
                    title: 'Notificações',
                    description: 'O sino avisa quando algo acontece, como ' + (doProfessor ? 'um novo pedido de vínculo. ' : 'mudanças no seu treino. ')
                        + 'O número vermelho mostra quantas você ainda não leu.',
                    side: 'bottom', align: 'end'
                }
            },
            {
                element: '#userMenuDropdownWrapper',
                popover: {
                    title: 'Seu perfil',
                    description: 'Seu perfil' + assinatura
                        + (doProfessor ? ', a sua página pública' + (celular ? ', a sua avaliação física' : '')
                            : (celular ? ', seu professor, a tabela de progresso e a avaliação física' : ''))
                        + ', o tema claro ou escuro e a opção de sair.',
                    side: 'bottom', align: 'end'
                }
            }
        ];
    }

    var tour = window.FlTour.criar({
        tela: 'inicio',
        scriptEl: scriptEl,
        // v2 (dez/2026) só para o professor: no celular o antigo explicava
        // "Início" apontando para o Painel, então abre de novo uma vez.
        versao: doProfessor ? 'v2' : 'v1',
        passos: { pagina: passos }
    });

    function init() {
        // O cartão de dicas captura o ponteiro (arrastar); sem isto o toque
        // no botão seria engolido e o clique nunca chegaria.
        var btn = document.getElementById('btnTourInicio');
        if (btn) btn.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
        tour.ligarBotao('btnTourInicio', 'pagina');
        // Só a tela inicial de aluno/professor tem .home-stage (o admin vê só o átomo).
        if (document.querySelector('.home-stage')) {
            tour.iniciarAposAtraso('pagina', 1200);
        }
    }

    if (document.readyState === 'complete') init();
    else window.addEventListener('load', init);
})();
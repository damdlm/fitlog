/**
 * avaliacao-fisica-tour.js -- Tour guiado da Avaliação Física
 * (templates/aluno/avaliacao_fisica.html; a tela é montada por
 * frontend/avaliacao3d/tela.js). Usa o motor static/js/fl-tour-core.js
 * (Driver.js local) e o tema css/registrar-treino-tour.css.
 *
 * O "?" abre o passeio do momento da tela:
 *   1) "pagina": o corpo, a linha do tempo, comparar e as abas. Abre sozinho
 *      uma vez, quando já há uma avaliação e o corpo está desenhado (também
 *      logo depois de salvar a primeira).
 *   2) "formulario": como preencher. Só pelo "?".
 *   3) "vazia": antes da primeira avaliação. Só pelo "?".
 * O que não existe no momento (comparar com uma avaliação só, poses e
 * compartilhar para menor de 18) fica de fora sozinho.
 */
(function () {
    'use strict';
    if (!window.FlTour) return;

    var scriptEl = document.currentScript;
    // 'aluno', 'professor' (o próprio corpo dele) ou 'leitura' (professor vendo um aluno).
    var contexto = (scriptEl && scriptEl.getAttribute('data-contexto')) || 'aluno';
    var leitura = contexto === 'leitura';

    function el(sel) { return document.querySelector(sel); }
    function noFormulario() { return !!el('#fAv'); }
    function temAvaliacao() { return !!el('#painel .abas'); }

    function passosPagina() {
        // Se o formulário abriu enquanto o corpo carregava, fica para depois.
        if (noFormulario() || !temAvaliacao()) return [];
        return [
            {
                element: '#avf .ang',
                popover: {
                    title: leitura ? 'O corpo do aluno em 3D' : 'O seu corpo em 3D',
                    description: (leitura ? 'Desenhado com as medidas do aluno. ' : 'Desenhado com as suas medidas. ') + '<b>Arraste</b> para girar, ou use estes botões, '
                        + (window.FlTour.visivel(el('#avf [data-z]')) ? 'e aproxime no <b>+</b>.' : 'e aproxime com dois dedos.')
                        + (leitura ? ' Aqui você só vê: quem lança é o aluno.'
                            : (contexto === 'professor' ? ' Só você vê esta tela.'
                                : ' Só você vê, e o seu professor, se você permitiu.')),
                    side: 'bottom', align: 'start'
                }
            },
            {
                // Celular: nomes ao lado do corpo. Computador: lista de medidas.
                element: ['#nomes .on', '#painel .med.on', '#painel .meds'],
                popover: {
                    title: 'Onde passa cada medida',
                    description: 'Toque numa medida e a fita aparece no lugar certo do corpo. '
                        + 'Serve também para medir sempre no mesmo ponto.',
                    side: 'left', align: 'center'
                }
            },
            {
                element: '#btAp',
                popover: {
                    title: 'Aparência',
                    description: 'Escolha pele, cabelo e roupa. Não muda as medidas e fica salvo na sua conta.',
                    side: 'bottom', align: 'end'
                }
            },
            {
                element: '#poses',
                visivelSe: function () { return !!el('#poses .rolo'); },
                popover: {
                    title: 'Poses',
                    description: 'Mude a pose do corpo ou pause o movimento. Arraste para o lado para ver todas: tem até Macarena.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#linha',
                popover: {
                    title: 'Linha do tempo',
                    description: 'Cada ponto é uma avaliação: toque para ver o corpo naquela data.'
                        + (window.FlTour.visivel(el('#tocar')) ? ' O <b>play</b> mostra a mudança do começo ao fim.' : ''),
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#btComp',
                popover: {
                    title: 'Comparar',
                    description: 'Duas datas lado a lado, com a diferença de cada medida.',
                    side: 'top', align: 'end'
                }
            },
            {
                element: '#btShare',
                popover: {
                    title: 'Compartilhar',
                    description: 'Gera uma imagem do corpo com as medidas. No Comparar, ela vira um antes e depois.',
                    side: 'bottom', align: 'end'
                }
            },
            {
                element: '#painel .abas',
                popover: {
                    title: 'Números',
                    description: '<b>Medidas</b>: os valores e o que mudou. <b>Composição</b>: gordura estimada e indicadores como o IMC. '
                        + '<b>Evolução</b>: o gráfico de cada medida.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#painel [data-nova]',
                visivelSe: function () { return !!el('#painel [data-nova]'); },
                popover: {
                    title: 'Nova avaliação',
                    description: 'Uma por mês já mostra bem a evolução. O peso também entra no seu histórico de peso.',
                    side: 'top', align: 'center'
                }
            }
        ];
    }

    function passosFormulario() {
        return [
            {
                element: '#fAv .grade',
                popover: {
                    title: 'Peso e altura',
                    description: 'Com os dois o corpo já aparece, e ele muda enquanto você digita. '
                        + 'A data pode ser de um dia que já passou.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#guia',
                popover: {
                    title: 'Como medir',
                    description: 'Ao tocar num campo, a explicação aparece aqui e a fita mostra o lugar no corpo.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#fAv h3',
                popover: {
                    title: 'Só as que quiser',
                    description: 'Nenhuma circunferência é obrigatória. Quanto mais medidas, mais fiel fica o corpo.',
                    side: 'top', align: 'start'
                }
            },
            {
                element: '#fAv .tresc',
                popover: {
                    title: 'Dobras cutâneas',
                    description: 'Só para quem tem adipômetro, em milímetros. Com as três, a gordura estimada fica mais precisa.',
                    side: 'top', align: 'center'
                }
            },
            {
                element: '#btSalvar',
                popover: {
                    title: 'Salvar',
                    description: 'Se algum valor parecer trocado, o app pede para conferir antes. Dá para editar depois.',
                    side: 'top', align: 'center'
                }
            }
        ];
    }

    function passosVazia() {
        return [{
            element: '#painel [data-nova]',
            popover: {
                title: 'Comece por aqui',
                description: 'Informe peso e altura e o corpo 3D aparece. As outras medidas são opcionais.',
                side: 'bottom', align: 'center'
            }
        }];
    }

    var tour = window.FlTour.criar({
        tela: leitura ? 'professor-avaliacao-aluno' : 'avaliacao-fisica',
        scriptEl: scriptEl,
        // No celular o corpo e a dica ficam presos no alto com o formulário aberto.
        barraTopo: ['.avf.edit .corpo', '.avf.edit .guia'],
        passos: { pagina: passosPagina, formulario: passosFormulario, vazia: passosVazia }
    });

    function abrirNaPrimeiraVez() {
        tour.iniciarAposAtraso('pagina', 1200, function () { return !el('#carrega'); });
    }

    function init() {
        var btn = document.getElementById('btnTourAvaliacao');
        if (btn) btn.addEventListener('click', function () {
            tour.iniciar(noFormulario() ? 'formulario' : (temAvaliacao() ? 'pagina' : 'vazia'));
        });
        var painel = document.getElementById('painel');
        if (!painel) return;
        // A pergunta sobre o professor vem antes do passeio.
        if (el('#avfPergunta')) return;
        if (temAvaliacao()) { abrirNaPrimeiraVez(); return; }
        // Ainda sem avaliação: espera a primeira ser salva.
        var observador = new MutationObserver(function () {
            if (!temAvaliacao()) return;
            observador.disconnect();
            abrirNaPrimeiraVez();
        });
        observador.observe(painel, { childList: true });
    }

    if (document.readyState === 'complete') init();
    else window.addEventListener('load', init);
})();

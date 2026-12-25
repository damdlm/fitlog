/* ============================================================
   FitBot · Assistente virtual de treino (chat com IA)
   ============================================================
   - Máquina de estados do robô: idle -> thinking (aguardando IA) ->
     talking ou error -> idle de novo. Só muda classes; os vídeos são
     sorteados enquanto o chat está aberto, sem depender do estado.
   - Antes de enviar uma foto, ela é redimensionada no navegador para
     no máximo 800x800px (canvas) e comprimida em JPEG, economizando
     a cota gratuita da API de visão (Gemini).
   - O histórico da conversa fica só em memória (não é salvo no
     servidor) e é reenviado truncado a cada mensagem para dar
     contexto ao modelo.
   ============================================================ */
(function () {
    'use strict';

    var MAX_DIMENSAO_IMAGEM = 800;
    var QUALIDADE_JPEG = 0.8;
    var MAX_HISTORICO = 10;
    var DURACAO_ESTADO_TALKING_MS = 2500;
    var DURACAO_ESTADO_ERROR_MS = 3000;

    // Vídeos do FitBot: enquanto o chat está aberto, um é sorteado do
    // pool a cada vez, sem nenhuma outra regra (só não repete o mesmo
    // vídeo duas vezes seguidas).
    var VIDEOS_POOL_IDLE = [
        'Agachamento.mp4', 'agua.mp4', 'alo.mp4', 'arremesso.mp4', 'beijo.mp4',
        'bracos.mp4', 'celular.mp4', 'danca.mp4', 'dancando.mp4', 'dancando2.mp4',
        'duvida.mp4', 'fortao.mp4', 'mao.mp4', 'padrao.mp4', 'pensando.mp4',
        'piscadinha.mp4', 'prancheta.mp4', 'pulso.mp4', 'saudacao.mp4', 'tchau.mp4',
        'terra.mp4',
    ];
    var PASTA_VIDEOS = '/static/videos/fitbot/';
    // Todos começam e terminam na mesma posição (8 s), para a troca não
    // aparecer. Ao trocar os arquivos, aumente a versão: o navegador guarda
    // os vídeos pelo endereço.
    var VERSAO_VIDEOS = '5';
    // Duração da troca: o vídeo novo aparece por cima do antigo, que
    // continua opaco embaixo até o fim. Se os dois ficassem transparentes
    // ao mesmo tempo, o fundo do chat apareceria como uma piscada.
    // Precisa bater com o CSS (.fitbot-avatar-frame video).
    var CROSSFADE_DURACAO_MS = 300;

    // Saudações iniciais do FitBot -- uma é sorteada e mostrada só na
    // primeira vez que o chat é aberto (ver onModalShown / primeiraVez).
    var SAUDACOES_INICIAIS = [
        '🤖 Olá! Eu sou o FitBot, seu parceiro de treino.\n\n' +
        'Prometo uma coisa: nunca vou dizer "só mais uma" quando ainda faltarem cinco. 😅\n\n' +
        'Posso explicar exercícios, sugerir treinos, identificar equipamentos por foto e tirar suas dúvidas para você treinar com mais segurança.\n\n' +
        'Então... qual vai ser o desafio de hoje? 💪',

        '👋 Olá! Eu sou o FitBot.\n\n' +
        'Não substituo seu personal... mas também não fico olhando o celular entre uma série e outra. 😏\n\n' +
        'Pergunte sobre exercícios, técnicas, treinos ou envie uma foto de um equipamento da academia.',

        '🤖 Bem-vindo! Eu sou o FitBot.\n\n' +
        'Pode perguntar qualquer coisa sobre treino. Só não me peça para fazer burpees... 😂\n\n' +
        'Também posso analisar fotos de equipamentos e explicar como utilizá-los.',

        '💪 Oi! Eu sou o FitBot.\n\n' +
        'Seu treino pode até falhar... eu não. 😎\n\n' +
        'Estou pronto para responder dúvidas, explicar exercícios e mostrar como usar os equipamentos da academia.',

        '🤖 E aí! Eu sou o FitBot.\n\n' +
        'Prometo que não vou pedir 100 flexões como aquecimento. 😅\n\n' +
        'Posso ajudar com exercícios, treinos, equipamentos da academia e até analisar uma foto para explicar como usar um aparelho.\n\n' +
        'Bora treinar? 💪',

        '🏋️ Olá! Eu sou o FitBot, seu personal trainer virtual com inteligência artificial.\n\n' +
        'Posso explicar a execução correta dos exercícios, sugerir treinos, esclarecer dúvidas sobre musculação e cardio, além de identificar equipamentos por foto e mostrar como utilizá-los com segurança.\n\n' +
        'Como posso ajudar você hoje?',

        '🤖 Bem-vindo! Eu sou o FitBot.\n\n' +
        'Estou aqui para deixar seus treinos mais fáceis e eficientes.\n\n' +
        'Pergunte sobre qualquer exercício, peça sugestões de treino, tire dúvidas ou envie uma foto de um equipamento da academia para que eu explique como usá-lo.',

        '👋 Olá! Eu sou o FitBot, seu assistente no FitLog.\n\n' +
        '💪 Posso ajudar com:\n' +
        '• Exercícios e execução correta\n' +
        '• Treinos de musculação e cardio\n' +
        '• Dúvidas sobre equipamentos da academia\n' +
        '• Dicas para melhorar seus resultados\n\n' +
        '📸 Você também pode enviar uma foto de um equipamento ou exercício que eu explico como utilizá-lo.',

        'Oi! Eu sou o FitBot 🤖\n' +
        'Seu personal trainer virtual aqui no FitLog.\n' +
        'Pode me perguntar sobre musculação, aeróbico, execução de exercícios ' +
        'ou me mandar uma foto de um equipamento que eu explico como usar.'
    ];

    function sortearSaudacaoInicial() {
        var indice = Math.floor(Math.random() * SAUDACOES_INICIAIS.length);
        return SAUDACOES_INICIAIS[indice];
    }

    var elWidget, elModal, elMessages, elForm, elTextarea, elSendBtn,
        elImageInput, elImageBtn, elImagePreview, elImagePreviewThumb,
        elImageRemoveBtn, elTyping, elIdleVideoA, elIdleVideoB, elCloseBtn;

    // elIdleAtivo é o buffer visível agora; elIdleInativo é onde o
    // próximo vídeo é pré-carregado antes do crossfade (double buffer).
    var elIdleAtivo = null;
    var elIdleInativo = null;
    var ultimoVideoAleatorioIdle = null;
    var chatAberto = false; // a rotação de vídeos só roda com o chat aberto
    var idleRotationTimeoutId = null;
    var idleBufferPreparado = null; // buffer (A ou B) já carregado/decodificado, pronto pra ativar sem espera de rede
    var idleBufferEmCarregamento = null; // buffer que está no meio de um load() ainda sem loadedmetadata (evita 2 loads concorrentes no mesmo buffer)
    var idleAoTerminarCarregamento = null; // callback de quem pediu o vídeo idle enquanto um load já estava em andamento (ver sortearVideoIdle)
    var DURACAO_ROTACAO_IDLE_FALLBACK_MS = 8000; // usado só se não der pra ler a duração do vídeo

    var historico = [];               // [{papel: 'usuario'|'bot', texto: '...'}]
    var mensagensNaTela = [];         // [{papel: 'user'|'bot'|'error', texto}] -- para restaurar a conversa
    var MAX_MENSAGENS_SALVAS = 30;
    var userIdAtual = (function () {
        var meta = document.querySelector('meta[name="fitlog-user-id"]');
        return meta ? meta.getAttribute('content') : '';
    })();
    var imagemSelecionadaDataUrl = null; // dataURL completo (para preview)
    var estadoTimeoutId = null;
    var conversaIniciada = false;

    // Consentimento LGPD (FitBot manda dados a IA de terceiros -- Groq/
    // Gemini). Guarda a última mensagem que ficou pendente de aceite,
    // pra poder reenviá-la assim que o usuário confirmar.
    var mensagemPendenteConsentimento = null;

    function byId(id) {
        return document.getElementById(id);
    }

    function init() {
        if (!userIdAtual) apagarConversasDeslogado();
        elWidget = byId('fitbotWidget');
        elModal = byId('fitbotModal');
        if (!elWidget || !elModal) return; // página sem o FitBot

        elMessages = byId('fitbotMessages');
        elForm = byId('fitbotForm');
        elTextarea = byId('fitbotTextarea');
        elSendBtn = byId('fitbotSendBtn');
        elImageInput = byId('fitbotImageInput');
        elImageBtn = byId('fitbotImageBtn');
        elImagePreview = byId('fitbotImagePreview');
        elImagePreviewThumb = byId('fitbotImagePreviewThumb');
        elImageRemoveBtn = byId('fitbotImageRemoveBtn');
        elTyping = byId('fitbotTyping');
        elIdleVideoA = byId('fitbotIdleVideoA');
        elIdleVideoB = byId('fitbotIdleVideoB');
        elIdleAtivo = elIdleVideoA;
        elIdleInativo = elIdleVideoB;

        setState('idle');

        elModal.addEventListener('show.bs.modal', onModalShown);
        elModal.addEventListener('hidden.bs.modal', onModalHidden);

        elForm.addEventListener('submit', onSubmit);

        elTextarea.addEventListener('keydown', function (evt) {
            if (evt.key === 'Enter' && !evt.shiftKey) {
                evt.preventDefault();
                elForm.requestSubmit ? elForm.requestSubmit() : onSubmit(evt);
            }
        });

        elImageBtn.addEventListener('click', function () {
            elImageInput.click();
        });

        elImageInput.addEventListener('change', onImageSelected);
        elImageRemoveBtn.addEventListener('click', limparImagemSelecionada);
    }

    function onModalShown() {
        var primeiraVez = !conversaIniciada;
        conversaIniciada = true;

        chatAberto = true;
        setState('idle');
        if (elIdleAtivo && elIdleAtivo.classList.contains('is-active')) {
            // Reabriu: recomeça o vídeo que tinha parado no meio. Trocar
            // agora mostraria um salto de posição.
            voltarAoInicio(elIdleAtivo, function () {
                if (!chatAberto) return;
                var retomada = elIdleAtivo.play();
                if (retomada && retomada.catch) retomada.catch(function () {});
                agendarProximaRotacaoIdle();
                if (idleBufferPreparado !== elIdleInativo) carregarVideoIdleNoBuffer(elIdleInativo, null);
            });
        } else {
            sortearVideoIdle();
        }

        if (primeiraVez && !restaurarConversa()) {
            adicionarMensagem('bot', sortearSaudacaoInicial());
        }
    }

    // Chat fechado: para de sortear/baixar vídeos e pausa os dois buffers.
    function onModalHidden() {
        chatAberto = false;
        pararRotacaoIdle();
        if (elIdleVideoA) elIdleVideoA.pause();
        if (elIdleVideoB) elIdleVideoB.pause();
    }

    /* ------------------------------------------------------------
       Máquina de estados do robô
       ------------------------------------------------------------ */
    // O estado só controla o visual do widget (classes is-*, indicador
    // "digitando..."). Os vídeos não dependem do estado.
    function setState(novoEstado) {
        if (estadoTimeoutId) {
            clearTimeout(estadoTimeoutId);
            estadoTimeoutId = null;
        }
        elWidget.classList.remove('is-idle', 'is-thinking', 'is-talking', 'is-error');
        elWidget.classList.add('is-' + novoEstado);

        if (novoEstado === 'thinking' && elTyping) {
            elMessages.appendChild(elTyping); // mantém o "digitando..." sempre por último
            elMessages.scrollTop = elMessages.scrollHeight;
        }

        if (novoEstado === 'talking') {
            estadoTimeoutId = setTimeout(function () { setState('idle'); }, DURACAO_ESTADO_TALKING_MS);
        } else if (novoEstado === 'error') {
            estadoTimeoutId = setTimeout(function () { setState('idle'); }, DURACAO_ESTADO_ERROR_MS);
        }
    }

    // Sorteia o próximo vídeo do pool, sem repetir o anterior.
    function escolherProximoVideoIdle() {
        var opcoes = VIDEOS_POOL_IDLE;
        if (opcoes.length > 1 && ultimoVideoAleatorioIdle) {
            opcoes = opcoes.filter(function (nome) { return nome !== ultimoVideoAleatorioIdle; });
        }
        var escolhido = opcoes[Math.floor(Math.random() * opcoes.length)];
        ultimoVideoAleatorioIdle = escolhido;
        return escolhido;
    }

    // Espera um evento do vídeo, com limite de tempo para nunca travar a troca.
    function aguardarEvento(video, evento, limiteMs, continuar) {
        var feito = false;
        function seguir() {
            if (feito) return;
            feito = true;
            clearTimeout(limite);
            video.removeEventListener(evento, seguir);
            continuar();
        }
        var limite = setTimeout(seguir, limiteMs);
        video.addEventListener(evento, seguir);
    }

    // Deixa o vídeo escondido parado no primeiro quadro. Só depois de o
    // navegador chegar lá é que ele pode aparecer; antes, surgia por um
    // instante no meio do movimento.
    function voltarAoInicio(video, continuar) {
        video.pause();
        if (video.currentTime < 0.02 && !video.seeking) {
            continuar();
            return;
        }
        aguardarEvento(video, 'seeked', 600, continuar);
        try {
            video.currentTime = 0;
        } catch (e) { /* o limite de tempo segue sem o seek */ }
    }

    var trocaEmAndamento = false;

    function iniciarCrossfadeIdle(bufferNovo) {
        if (trocaEmAndamento) return;
        trocaEmAndamento = true;
        voltarAoInicio(bufferNovo, function () {
            aguardarEvento(bufferNovo, 'playing', 400, function () {
                trocaEmAndamento = false;
                if (!chatAberto) {
                    bufferNovo.pause();
                    idleBufferPreparado = bufferNovo;
                    return;
                }
                mostrarBuffer(bufferNovo);
            });
            var tocar = bufferNovo.play();
            if (tocar && tocar.catch) tocar.catch(function () {});
        });
    }

    // Mostra o vídeo novo por cima do antigo.
    function mostrarBuffer(bufferNovo) {
        var bufferAnterior = elIdleAtivo;
        elIdleAtivo = bufferNovo;
        elIdleInativo = bufferAnterior;

        if (bufferAnterior !== bufferNovo && bufferAnterior.classList.contains('is-active')) {
            bufferAnterior.classList.add('is-leaving');
            bufferAnterior.classList.remove('is-active');
            setTimeout(function () {
                bufferAnterior.classList.remove('is-leaving');
                if (bufferAnterior !== elIdleAtivo) bufferAnterior.pause();
            }, CROSSFADE_DURACAO_MS + 50);
        }
        bufferNovo.classList.add('is-active');

        // Só agenda a próxima rotação AGORA, com o vídeo já reiniciado e
        // realmente visível -- contar a partir de antes (como acontecia
        // antes dessa correção) media a duração a partir de um instante
        // em que o vídeo podia já estar adiantado, cortando ele antes de
        // terminar.
        agendarProximaRotacaoIdle();

        // Pré-carrega o PRÓXIMO vídeo no buffer que acabou de sair de cena,
        // enquanto o atual ainda toca. Sem isso, o download só começava na
        // hora da troca: o vídeo atual (que tem "loop") reiniciava do zero
        // e ficava repetindo até o próximo chegar, o que parecia travar.
        // Espera o fim do fade para não trocar o src do buffer que ainda
        // está esmaecendo.
        setTimeout(function () {
            if (chatAberto && elIdleInativo === bufferAnterior && bufferAnterior &&
                !bufferAnterior.classList.contains('is-active')) {
                carregarVideoIdleNoBuffer(bufferAnterior, null);
            }
        }, CROSSFADE_DURACAO_MS + 400);
    }

    // Carrega um vídeo idle num buffer específico e decodifica o primeiro
    // frame, SEM ativar/crossfade ainda. Único caminho de carregamento de
    // vídeo idle (usado tanto pelo preload inicial da página em init()
    // quanto pela troca normal ao entrar em idle -- sortearVideoIdle) --
    // o guard de idleBufferEmCarregamento abaixo evita dois carregamentos
    // concorrentes no MESMO buffer, o que acontecia se o chat fosse
    // aberto (e sortearVideoIdle chamado de novo) antes do preload
    // inicial da página terminar de carregar (comum em conexão lenta).
    function carregarVideoIdleNoBuffer(bufferAlvo, aoPronto) {
        if (idleBufferPreparado === bufferAlvo) {
            if (aoPronto) aoPronto();
            return;
        }
        if (idleBufferEmCarregamento === bufferAlvo) return; // já tem um load() em andamento pra esse buffer -- não duplica

        idleBufferEmCarregamento = bufferAlvo;
        var proximoNome = escolherProximoVideoIdle();
        bufferAlvo.src = PASTA_VIDEOS + proximoNome + '?v=' + VERSAO_VIDEOS;
        bufferAlvo.load();

        // Assim que os metadados chegarem, dá play no buffer invisível
        // para decodificar o primeiro frame -- assim quando começarmos o
        // crossfade o browser já tem frame pra mostrar (sem isso, o fade
        // acontece sobre um quadro preto/parado, que é outra forma de
        // "piscar").
        // Se o download falhar (sem internet, por exemplo), libera o buffer
        // e tenta outro vídeo na próxima volta; o atual segue em loop.
        function aoFalhar() {
            bufferAlvo.removeEventListener('error', aoFalhar);
            bufferAlvo.removeEventListener('loadedmetadata', aoCarregar);
            if (idleBufferEmCarregamento === bufferAlvo) idleBufferEmCarregamento = null;
            idleAoTerminarCarregamento = null;
            if (chatAberto && !idleRotationTimeoutId) agendarProximaRotacaoIdle();
        }
        bufferAlvo.addEventListener('error', aoFalhar);
        bufferAlvo.addEventListener('loadedmetadata', aoCarregar);
        function aoCarregar() {
            bufferAlvo.removeEventListener('error', aoFalhar);
            bufferAlvo.removeEventListener('loadedmetadata', aoCarregar);
            if (idleBufferEmCarregamento === bufferAlvo) idleBufferEmCarregamento = null;

            var promessaPreload = bufferAlvo.play();
            function marcarPronto() {
                idleBufferPreparado = bufferAlvo;
                // Já fica parado no primeiro quadro, esperando a vez.
                voltarAoInicio(bufferAlvo, function () {});
                // Só um dos dois interessados é avisado -- os dois fariam
                // exatamente a mesma coisa (ativar esse mesmo buffer), e
                // como cada "ativarAgora" só aplica a classe depois de 2
                // requestAnimationFrame, chamar os dois deixava as duas
                // agendadas sem que uma visse o resultado da outra a
                // tempo, duplicando a ativação. Prioriza quem pediu por
                // último (idleAoTerminarCarregamento), por ser o pedido
                // mais recente/relevante.
                if (idleAoTerminarCarregamento) {
                    var cb = idleAoTerminarCarregamento;
                    idleAoTerminarCarregamento = null;
                    cb();
                } else if (aoPronto) {
                    aoPronto();
                }
            }
            if (promessaPreload && promessaPreload.then) {
                promessaPreload.then(marcarPronto).catch(marcarPronto);
            } else {
                marcarPronto();
            }
        }
    }

    function sortearVideoIdle() {
        if (!elIdleInativo || !chatAberto) return;

        var bufferAlvo = elIdleInativo;

        function ativarAgora() {
            // Idempotente: se esse buffer já é o idle ativo agora, não há
            // nada a fazer (pode acontecer se dois pedidos pelo mesmo
            // vídeo terminarem de carregar quase juntos -- ex.: o preload
            // inicial de init() e uma chamada de sortearVideoIdle logo
            // depois, ambos esperando o mesmo buffer).
            if (elIdleAtivo === bufferAlvo && bufferAlvo.classList.contains('is-active')) {
                return;
            }

            idleBufferPreparado = null;

            // Se o estado do robô mudou enquanto esse vídeo carregava (ex.:
            // usuário já fechou o chat, ou já entrou em "thinking"/"bye"
            // antes do load terminar -- comum em conexão lenta), NÃO ativa
            // por cima do que está na tela agora. Só marca como pronto:
            // na próxima vez que o idle realmente entrar de verdade, o
            // fast-path abaixo (idleBufferPreparado === bufferAlvo) usa
            // esse mesmo vídeo já carregado, sem gastar rede de novo.
            if (!chatAberto) {
                idleBufferPreparado = bufferAlvo;
                return;
            }

            // Consome o vídeo pré-carregado: se ele ainda for o buffer
            // "escondido" atual, ativa com crossfade. Aguarda dois frames
            // pintados antes do fade, garantindo que o primeiro frame já
            // está decodificado e visível assim que a opacidade começar
            // a subir. iniciarCrossfadeIdle é quem agenda a próxima
            // rotação, já com o vídeo reiniciado e de fato visível.
            requestAnimationFrame(function () {
                requestAnimationFrame(function () {
                    iniciarCrossfadeIdle(bufferAlvo);
                });
            });
        }

        if (idleBufferPreparado === bufferAlvo) {
            ativarAgora();
            return;
        }

        if (idleBufferEmCarregamento === bufferAlvo) {
            // Já tem um load em andamento pra esse buffer (ex.: o preload
            // inicial de init() ainda rodando) -- espera ele terminar em
            // vez de disparar um load() concorrente por cima (era essa
            // disputa que corrompia o carregamento e travava a troca).
            idleAoTerminarCarregamento = ativarAgora;
            return;
        }

        carregarVideoIdleNoBuffer(bufferAlvo, ativarAgora);
    }

    function agendarProximaRotacaoIdle() {
        pararRotacaoIdle();
        var duracaoMs = (elIdleAtivo && elIdleAtivo.duration && isFinite(elIdleAtivo.duration) && elIdleAtivo.duration > 0)
            ? elIdleAtivo.duration * 1000
            : DURACAO_ROTACAO_IDLE_FALLBACK_MS;

        // Antecipa a troca em CROSSFADE_DURACAO_MS para que o crossfade
        // termine bem no fim do loop do vídeo atual, sem cortar ele no meio.
        var duracaoComMargem = Math.max(duracaoMs - CROSSFADE_DURACAO_MS, 500);

        idleRotationTimeoutId = setTimeout(function conferir() {
            idleRotationTimeoutId = null;
            if (!chatAberto) return;
            // Se o vídeo engasgou, espera ele chegar ao fim: é lá que o robô
            // está na posição igual à do próximo.
            var faltaMs = elIdleAtivo ? duracaoMs - elIdleAtivo.currentTime * 1000 : 0;
            if (faltaMs < duracaoMs - 1000 && faltaMs > CROSSFADE_DURACAO_MS + 80) {
                idleRotationTimeoutId = setTimeout(conferir, faltaMs - CROSSFADE_DURACAO_MS);
                return;
            }
            sortearVideoIdle();
        }, duracaoComMargem);
    }

    function pararRotacaoIdle() {
        if (idleRotationTimeoutId) {
            clearTimeout(idleRotationTimeoutId);
            idleRotationTimeoutId = null;
        }
    }

    /* ------------------------------------------------------------
       Mensagens na tela
       ------------------------------------------------------------ */
    function adicionarMensagem(papel, texto, imagemDataUrl, opcoes) {
        var bolha = document.createElement('div');
        bolha.className = 'fitbot-msg from-' + papel;
        if (papel === 'bot') {
            renderizarMarkdownSeguro(bolha, texto);
        } else {
            bolha.textContent = texto;
        }

        if (imagemDataUrl) {
            var img = document.createElement('img');
            img.src = imagemDataUrl;
            img.alt = 'Foto enviada';
            img.className = 'fitbot-msg-thumb';
            bolha.appendChild(img);
        }

        elMessages.appendChild(bolha);
        elMessages.scrollTop = elMessages.scrollHeight;

        if (!(opcoes && opcoes.restaurando)) {
            mensagensNaTela.push({ papel: papel, texto: imagemDataUrl && !texto ? '(foto enviada)' : texto });
            mensagensNaTela = mensagensNaTela.slice(-MAX_MENSAGENS_SALVAS);
            salvarConversa();
        }
    }

    /* ------------------------------------------------------------
       Markdown mínimo e seguro nas respostas do bot
       ------------------------------------------------------------
       O modelo responde com **negrito** e listas "- item"; antes isso
       aparecia cru na tela. Aqui só **negrito**, _itálico_/*itálico*,
       listas e títulos viram formatação -- montados com createElement/
       textContent, nunca innerHTML, então nenhum HTML vindo da resposta
       é interpretado. Quebras de linha seguem pelo white-space: pre-wrap
       da bolha. */
    function adicionarTrechoFormatado(destino, linha) {
        var re = /(\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\s][^*\n]*\*|_[^_\s][^_\n]*_|`[^`\n]+`)/g;
        var ultimo = 0;
        var m;
        while ((m = re.exec(linha)) !== null) {
            if (m.index > ultimo) destino.appendChild(document.createTextNode(linha.slice(ultimo, m.index)));
            var token = m[0];
            var el;
            if (token.indexOf('**') === 0 || token.indexOf('__') === 0) {
                el = document.createElement('strong');
                el.textContent = token.slice(2, -2);
            } else if (token.charAt(0) === '`') {
                el = document.createElement('span');
                el.textContent = token.slice(1, -1);
            } else {
                el = document.createElement('em');
                el.textContent = token.slice(1, -1);
            }
            destino.appendChild(el);
            ultimo = m.index + token.length;
        }
        if (ultimo < linha.length) destino.appendChild(document.createTextNode(linha.slice(ultimo)));
    }

    function renderizarMarkdownSeguro(bolha, texto) {
        var linhas = String(texto || '').replace(/\r\n?/g, '\n').split('\n');
        linhas.forEach(function (linha, i) {
            var item = /^\s*(?:[-*•]|\d+[.)])\s+(.*)$/.exec(linha);
            var titulo = /^\s*#{1,6}\s+(.*)$/.exec(linha);
            if (item) {
                var numero = /^\s*(\d+[.)])/.exec(linha);
                bolha.appendChild(document.createTextNode(numero ? numero[1] + ' ' : '• '));
                adicionarTrechoFormatado(bolha, item[1]);
            } else if (titulo) {
                var forte = document.createElement('strong');
                adicionarTrechoFormatado(forte, titulo[1]);
                bolha.appendChild(forte);
            } else {
                adicionarTrechoFormatado(bolha, linha);
            }
            if (i < linhas.length - 1) bolha.appendChild(document.createTextNode('\n'));
        });
    }

    /* ------------------------------------------------------------
       Conversa preservada entre telas
       ------------------------------------------------------------
       Antes a conversa sumia a cada troca de página. Fica no
       sessionStorage (só esta aba, apagado ao fechar o navegador), com a
       chave do usuário logado -- e tudo é apagado quando não há usuário
       logado (logout), para não aparecer para a próxima pessoa. */
    function chaveConversa() {
        return userIdAtual ? 'fitbot:conversa:' + userIdAtual : null;
    }

    function salvarConversa() {
        var chave = chaveConversa();
        if (!chave) return;
        try {
            sessionStorage.setItem(chave, JSON.stringify({ historico: historico, mensagens: mensagensNaTela }));
        } catch (e) { /* storage cheio/bloqueado: segue sem persistir */ }
    }

    function apagarConversasDeslogado() {
        try {
            for (var i = sessionStorage.length - 1; i >= 0; i--) {
                var k = sessionStorage.key(i);
                if (k && k.indexOf('fitbot:conversa:') === 0) sessionStorage.removeItem(k);
            }
        } catch (e) { /* ignora */ }
    }

    function restaurarConversa() {
        if (!userIdAtual) return false;
        try {
            var salvo = JSON.parse(sessionStorage.getItem(chaveConversa()) || 'null');
            if (!salvo || !Array.isArray(salvo.mensagens) || !salvo.mensagens.length) return false;
            historico = Array.isArray(salvo.historico) ? salvo.historico.slice(-MAX_HISTORICO) : [];
            mensagensNaTela = salvo.mensagens.slice(-MAX_MENSAGENS_SALVAS);
            mensagensNaTela.forEach(function (m) {
                if (m && typeof m.texto === 'string' && /^(user|bot|error)$/.test(m.papel)) {
                    adicionarMensagem(m.papel, m.texto, null, { restaurando: true });
                }
            });
            return true;
        } catch (e) {
            return false;
        }
    }

    /* ------------------------------------------------------------
       Envio de mensagem
       ------------------------------------------------------------ */
    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.content : '';
    }

    function onSubmit(evt) {
        evt.preventDefault();

        var texto = elTextarea.value.trim();
        var imagem = imagemSelecionadaDataUrl;

        if (!texto && !imagem) return;
        if (elWidget.classList.contains('is-thinking')) return; // já tem uma pergunta em andamento

        adicionarMensagem('user', texto || '(foto enviada)', imagem);

        historico.push({ papel: 'usuario', texto: texto || '(usuário enviou uma foto de um equipamento)' });
        historico = historico.slice(-MAX_HISTORICO);

        var imagemBase64 = imagem ? imagem.split(',')[1] : null;

        elTextarea.value = '';
        limparImagemSelecionada();

        enviarAoServidor(texto, imagemBase64);
    }

    function enviarAoServidor(texto, imagemBase64) {
        setState('thinking');

        fetch('/fitbot/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                mensagem: texto,
                imagem_base64: imagemBase64,
                // Sem a última entrada: é a própria mensagem atual, que já
                // vai em "mensagem" (antes ela chegava duas vezes ao modelo).
                historico: historico.slice(0, -1),
            }),
        })
            .then(function (resp) {
                return resp.json().then(function (dados) {
                    return { status: resp.status, dados: dados };
                });
            })
            .then(function (resultado) {
                var dados = resultado.dados || {};

                if (dados.consentimento_necessario) {
                    mensagemPendenteConsentimento = { texto: texto, imagemBase64: imagemBase64 };
                    setState('idle');
                    perguntarConsentimentoFitbot(dados.resposta);
                    return;
                }

                if (dados.ok) {
                    adicionarMensagem('bot', dados.resposta);
                    historico.push({ papel: 'bot', texto: dados.resposta });
                    historico = historico.slice(-MAX_HISTORICO);
                    salvarConversa();
                    if (typeof dados.restantes_hoje === 'number' && dados.restantes_hoje <= 3) {
                        // Aviso discreto perto do fim da cota diária (Admin > FitBot).
                        // Não entra no histórico nem na conversa salva.
                        adicionarMensagem('aviso', dados.restantes_hoje === 0
                            ? 'Essa foi sua última mensagem com o FitBot hoje. Amanhã tem mais!'
                            : (dados.restantes_hoje === 1 ? 'Resta 1 mensagem' : 'Restam ' + dados.restantes_hoje + ' mensagens') + ' com o FitBot hoje.',
                            null, { restaurando: true });
                    }
                    setState('talking');
                } else {
                    adicionarMensagem('error', dados.resposta || 'Não consegui responder agora.');
                    setState('error');
                }
            })
            .catch(function () {
                adicionarMensagem('error', 'Não consegui falar com o FitBot. Verifica sua conexão.');
                setState('error');
            });
    }

    /* ------------------------------------------------------------
       Consentimento LGPD (uso de IA de terceiros pelo FitBot)
       ------------------------------------------------------------ */
    function perguntarConsentimentoFitbot(texto) {
        var bolha = document.createElement('div');
        bolha.className = 'fitbot-msg from-bot';
        bolha.textContent = texto;

        var botoes = document.createElement('div');
        botoes.className = 'mt-2 d-flex gap-2';

        var btnAceitar = document.createElement('button');
        btnAceitar.type = 'button';
        btnAceitar.className = 'btn btn-sm';
        btnAceitar.style.background = 'linear-gradient(135deg, #F28C33 0%, #FFB366 100%)';
        btnAceitar.style.color = '#fff';
        btnAceitar.textContent = 'Concordo, continuar';

        var btnRecusar = document.createElement('button');
        btnRecusar.type = 'button';
        btnRecusar.className = 'btn btn-sm btn-outline-secondary';
        btnRecusar.textContent = 'Agora não';

        btnAceitar.addEventListener('click', function () {
            botoes.remove();
            responderConsentimentoFitbot(true);
        });
        btnRecusar.addEventListener('click', function () {
            botoes.remove();
            responderConsentimentoFitbot(false);
        });

        botoes.appendChild(btnAceitar);
        botoes.appendChild(btnRecusar);
        bolha.appendChild(botoes);

        elMessages.appendChild(bolha);
        elMessages.scrollTop = elMessages.scrollHeight;
    }

    function responderConsentimentoFitbot(concedido) {
        fetch('/privacidade/fitbot-consentimento', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
            body: JSON.stringify({ concedido: concedido }),
        })
            .then(function () {
                if (concedido && mensagemPendenteConsentimento) {
                    var pendente = mensagemPendenteConsentimento;
                    mensagemPendenteConsentimento = null;
                    enviarAoServidor(pendente.texto, pendente.imagemBase64);
                } else {
                    mensagemPendenteConsentimento = null;
                    adicionarMensagem('bot', 'Tudo bem, sem problemas. Se mudar de ideia, é só perguntar de novo.');
                }
            })
            .catch(function () {
                adicionarMensagem('error', 'Não consegui salvar sua resposta agora. Tente de novo.');
                setState('error');
            });
    }

    /* ------------------------------------------------------------
       Captura + compressão de imagem (canvas, máx. 800x800)
       ------------------------------------------------------------ */
    function onImageSelected(evt) {
        var arquivo = evt.target.files && evt.target.files[0];
        elImageInput.value = ''; // permite selecionar o mesmo arquivo de novo depois
        if (!arquivo) return;

        comprimirImagem(arquivo)
            .then(function (dataUrl) {
                imagemSelecionadaDataUrl = dataUrl;
                elImagePreviewThumb.src = dataUrl;
                elImagePreview.classList.add('is-visible');
            })
            .catch(function () {
                adicionarMensagem('error', 'Não consegui processar essa imagem. Tenta outra foto.');
            });
    }

    function limparImagemSelecionada() {
        imagemSelecionadaDataUrl = null;
        elImagePreviewThumb.src = '';
        elImagePreview.classList.remove('is-visible');
    }

    function comprimirImagem(arquivo) {
        return new Promise(function (resolve, reject) {
            var leitor = new FileReader();
            leitor.onerror = reject;
            leitor.onload = function () {
                var img = new Image();
                img.onerror = reject;
                img.onload = function () {
                    var largura = img.width;
                    var altura = img.height;

                    if (largura > MAX_DIMENSAO_IMAGEM || altura > MAX_DIMENSAO_IMAGEM) {
                        var escala = Math.min(
                            MAX_DIMENSAO_IMAGEM / largura,
                            MAX_DIMENSAO_IMAGEM / altura
                        );
                        largura = Math.round(largura * escala);
                        altura = Math.round(altura * escala);
                    }

                    var canvas = document.createElement('canvas');
                    canvas.width = largura;
                    canvas.height = altura;
                    var ctx = canvas.getContext('2d');
                    ctx.drawImage(img, 0, 0, largura, altura);

                    resolve(canvas.toDataURL('image/jpeg', QUALIDADE_JPEG));
                };
                img.src = leitor.result;
            };
            leitor.readAsDataURL(arquivo);
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
/* ============================================================
   FitBot · Assistente virtual de treino (chat com IA)
   ============================================================
   - Estado do chat: idle -> thinking (aguardando IA) -> talking ou
     error -> idle de novo. Só muda classes. O robô (vídeos e reações)
     fica em fitbot-robo.js; aqui só o avisamos do que acontece.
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
    // O servidor espera até 20 s por IA (principal e reserva). Depois disso a
    // resposta não vem mais, e sem este limite o chat ficava preso pensando.
    var ESPERA_MAXIMA_MS = 60000;
    var ESPERA_DADOS_MS = 1500;

    // Recepção: o que aparece no chat enquanto não há conversa. Uma frase
    // curta é sorteada a cada vez.
    var FRASES_RECEPCAO = [
        'Nunca vou dizer "só mais uma" quando ainda faltarem cinco. 😅',
        'Não substituo seu personal, mas também não olho o celular entre as séries. 😏',
        'Pergunte o que quiser. Só não me peça burpees. 😂',
        'Seu treino pode até falhar. Eu, não. 😎',
        'Prometo não pedir 100 flexões de aquecimento. 😅',
        'Bora deixar o treino de hoje melhor que o de ontem? 💪',
    ];

    // Para quem abre e não sabe o que perguntar. Só o que o FitBot responde:
    // treino, execução e motivação (SYSTEM_INSTRUCTION_TEXTO, em
    // services/fitbot_service.py). Nada de comida, dieta ou suplemento, que
    // ele recusa. O terceiro item diz de que dado a pergunta depende: sem
    // ele (GET /fitbot/dados), a pergunta não aparece.
    var SUGESTOES = {
        aluno: [
            ['calendar-check', 'Qual é o meu treino de hoje?', 'ficha'], ['graph-up-arrow', 'Como foi meu último treino?', 'treino'],
            ['person-arms-up', 'Como fazer agachamento certo?'], ['stopwatch', 'Quanto descansar entre as séries?'],
            ['fire', 'Como aquecer antes do treino?'], ['trophy', 'Como melhorar o supino?'],
        ],
        professor: [
            ['people', 'Quais alunos precisam de atenção?', 'alunos'], ['clipboard-plus', 'Ideias de treino para iniciante'],
            ['stopwatch', 'Quanto descansar entre as séries?'], ['shuffle', 'Como variar o agachamento?'],
            ['person-arms-up', 'Como corrigir a postura no terra?'],
        ],
    };

    var elWidget, elModal, elMessages, elForm, elTextarea, elSendBtn,
        elImageInput, elImagePreview, elImagePreviewThumb,
        elImageRemoveBtn, elTyping, elRecepcao;

    // Se o arquivo do robô não carregar, o chat funciona sem ele.
    var SEM_ROBO = {};
    ['iniciar', 'abrir', 'sair', 'fechar', 'digitando', 'pensar', 'responder', 'erro', 'parar', 'receber'].forEach(function (f) {
        SEM_ROBO[f] = function () {};
    });
    var robo = window.FitBotRobo || SEM_ROBO;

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
    var elPerguntaConsentimento = null;   // o balão com os botões, um por vez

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
        elImagePreview = byId('fitbotImagePreview');
        elImagePreviewThumb = byId('fitbotImagePreviewThumb');
        elImageRemoveBtn = byId('fitbotImageRemoveBtn');
        elTyping = byId('fitbotTyping');
        elRecepcao = byId('fitbotRecepcao');
        robo.iniciar();

        setState('idle');

        elModal.addEventListener('show.bs.modal', onModalShown);
        elModal.addEventListener('hide.bs.modal', function () { robo.sair(); });
        // O "hidden" chega depois que o fundo escurecido some: se a pessoa já
        // reabriu o chat nesse meio-tempo, ele não vale mais.
        var fechando = false;
        elModal.addEventListener('show.bs.modal', function () { fechando = false; });
        elModal.addEventListener('hide.bs.modal', function () { fechando = true; });
        elModal.addEventListener('hidden.bs.modal', function () { if (fechando) robo.fechar(); });

        elForm.addEventListener('submit', onSubmit);

        elTextarea.addEventListener('keydown', function (evt) {
            if (evt.key === 'Enter' && !evt.shiftKey) {
                evt.preventDefault();
                elForm.requestSubmit ? elForm.requestSubmit() : onSubmit(evt);
            }
        });

        elTextarea.addEventListener('input', function () {
            robo.digitando();
            avisarLimite();
        });
        acompanharTeclado();

        // iPhone: sem "capture" ele mostra o menu Tirar Foto / Fototeca, em vez
        // de tentar só a câmera. No Android é o "capture" que abre a câmera.
        if (/iPhone|iPad|iPod/.test(navigator.userAgent) || (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1)) {
            elImageInput.removeAttribute('capture');
        }

        elImageInput.addEventListener('change', onImageSelected);

        // Robô fora da tela enquanto a câmera ou a galeria está aberta. Volta
        // com a foto escolhida, ao cancelar ou, em aparelho que não avisa o
        // cancelamento, no próximo toque na página.
        var comCamera = false;
        function voltarDaCamera() {
            if (!comCamera) return;
            comCamera = false;
            if (elModal.classList.contains('show')) robo.voltar();
        }
        elImageInput.addEventListener('click', function () {
            comCamera = true;
            robo.soltarTudo();
        });
        elImageInput.addEventListener('change', voltarDaCamera);
        elImageInput.addEventListener('cancel', voltarDaCamera);
        document.addEventListener('pointerdown', voltarDaCamera, true);
        elImageRemoveBtn.addEventListener('click', limparImagemSelecionada);
    }

    function onModalShown() {
        if (!conversaIniciada) {
            conversaIniciada = true;
            restaurarConversa();
        }
        setState('idle');
        if (!mensagensNaTela.length) mostrarRecepcao();
        else mostrarFim();
        robo.abrir();
    }

    // Reabriu com conversa: começa na última mensagem. Escondida, a lista não
    // guarda a rolagem, e neste momento a janela ainda não apareceu.
    function mostrarFim() {
        requestAnimationFrame(function () {
            if (elMessages.clientHeight) elMessages.scrollTo({ top: elMessages.scrollHeight, behavior: 'instant' });
            else if (elModal.classList.contains('show') || elModal.style.display !== 'none') mostrarFim();
        });
    }

    /* ------------------------------------------------------------
       Teclado do celular
       ------------------------------------------------------------
       O teclado cobre a página sem encolhê-la, e o iPhone empurra tudo
       para cima até o campo aparecer: o robô saía da tela. Aqui o chat
       passa a ocupar só a parte visível, acima do teclado. */
    function acompanharTeclado() {
        var vv = window.visualViewport;
        if (!vv) return;
        var alturaTeclado = 0;   // do último teclado aberto
        var espera = null;

        function caber(altura, topo) {
            var aberto = altura > 0, mudou = aberto !== elWidget.classList.contains('is-teclado');
            elModal.style.top = aberto ? topo + 'px' : '';
            elModal.style.height = aberto ? altura + 'px' : '';
            elWidget.style.setProperty('--fitbot-visivel', aberto ? altura + 'px' : '');
            elWidget.classList.toggle('is-teclado', aberto);
            if (mudou && mensagensNaTela.length) elMessages.scrollTop = elMessages.scrollHeight;
        }

        function ajustar() {
            var total = document.documentElement.clientHeight;
            var coberto = total - vv.height;
            // Menos que isso é a barra do navegador; com zoom, a conta não vale.
            var teclado = coberto > 120 && Math.abs(vv.scale - 1) < 0.05 && document.activeElement === elTextarea;
            if (teclado) { alturaTeclado = coberto; clearTimeout(espera); }
            passo('ajustar ao teclado', function () { caber(teclado ? vv.height : 0, vv.offsetTop); });
        }

        vv.addEventListener('resize', ajustar);
        vv.addEventListener('scroll', ajustar);
        // Da segunda vez em diante já abre espaço antes de o teclado subir,
        // e a página nem chega a ser empurrada.
        elTextarea.addEventListener('focus', function () {
            if (!alturaTeclado) return;
            caber(document.documentElement.clientHeight - alturaTeclado, vv.offsetTop);
            clearTimeout(espera);
            espera = setTimeout(ajustar, 800);
        });
        elTextarea.addEventListener('blur', function () {
            clearTimeout(espera);
            espera = setTimeout(ajustar, 100);
        });
        window.addEventListener('orientationchange', function () { alturaTeclado = 0; });
        elModal.addEventListener('hidden.bs.modal', function () { clearTimeout(espera); caber(0, 0); });
    }

    /* ------------------------------------------------------------
       Recepção
       ------------------------------------------------------------ */
    function mostrarRecepcao() {
        if (!elRecepcao) return;
        byId('fitbotRecepcaoFrase').textContent = FRASES_RECEPCAO[Math.floor(Math.random() * FRASES_RECEPCAO.length)];
        byId('fitbotSugestoes').textContent = '';
        elWidget.classList.add('is-recepcao');
        robo.receber(true);
        // Sem resposta logo (ou sem internet), só as que não dependem de dados.
        var pronto = false;
        function mostrar(dados) {
            if (pronto) return;
            pronto = true;
            mostrarSugestoes(dados || {});
        }
        setTimeout(mostrar, ESPERA_DADOS_MS);
        fetch('/fitbot/dados', { credentials: 'same-origin' })
            .then(function (r) { return r.ok && !r.redirected ? r.json() : null; })
            .then(mostrar, function () { mostrar(); });
    }

    function mostrarSugestoes(dados) {
        var lista = (SUGESTOES[elRecepcao.getAttribute('data-papel')] || SUGESTOES.aluno).filter(function (item) {
            return !item[2] || dados[item[2]] === true;
        });
        while (lista.length > 3) lista.splice(Math.floor(Math.random() * lista.length), 1);
        var opcoes = byId('fitbotSugestoes');
        opcoes.textContent = '';
        lista.forEach(function (item) {
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'fitbot-sugestao';
            var icone = document.createElement('i');
            icone.className = 'bi bi-' + item[0];
            icone.setAttribute('aria-hidden', 'true');
            b.appendChild(icone);
            b.appendChild(document.createTextNode(item[1]));
            b.addEventListener('click', function () { enviarPergunta(item[1], null); });
            opcoes.appendChild(b);
        });
    }

    function encerrarRecepcao() {
        if (!elWidget.classList.contains('is-recepcao')) return;
        elWidget.classList.remove('is-recepcao');
        robo.receber(false);
    }

    /* ------------------------------------------------------------
       Estado do chat
       ------------------------------------------------------------ */
    // O estado só controla o visual do widget (classes is-*, indicador
    // "digitando...").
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

    /* ------------------------------------------------------------
       Mensagens na tela
       ------------------------------------------------------------ */
    // Anota no detector de travamentos (só o nome do passo, nunca o texto).
    function passo(nome, fazer) {
        return window.FitLogPassos ? window.FitLogPassos.medir('chat: ' + nome, fazer) : fazer();
    }

    function adicionarMensagem(papel, texto, imagemDataUrl, opcoes) {
        return passo('mensagem de ' + papel, function () { return porMensagem(papel, texto, imagemDataUrl, opcoes); });
    }

    var lendoDoComeco = false;
    function porMensagem(papel, texto, imagemDataUrl, opcoes) {
        encerrarRecepcao();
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

        var noFim = elMessages.scrollHeight - elMessages.scrollTop - elMessages.clientHeight < 80;
        elMessages.appendChild(bolha);
        // Resposta maior que a tela: mostra do começo (abaixo do robô), para ler
        // sem ter de subir. O aviso que vem depois dela não puxa para o fim.
        var alto = parseFloat(getComputedStyle(elMessages).paddingTop) || 0;
        if (papel === 'bot' && !(opcoes && opcoes.restaurando) && bolha.offsetHeight > elMessages.clientHeight - alto) {
            lendoDoComeco = true;
            // No quadro seguinte: o "digitando..." acima dela ainda vai sumir.
            requestAnimationFrame(function () {
                elMessages.scrollTop = bolha.offsetTop - (bolha.offsetParent === elMessages ? 0 : elMessages.offsetTop) - alto;
            });
        } else if (papel !== 'aviso' || (noFim && !lendoDoComeco)) {
            lendoDoComeco = false;
            elMessages.scrollTop = elMessages.scrollHeight;
        }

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
            // Só a saudação de versões antigas, sem nenhuma pergunta: não é conversa.
            if (!salvo.mensagens.some(function (m) { return m && m.papel === 'user'; })) return false;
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
        if (!enviarPergunta(texto, imagem)) return;

        elTextarea.value = '';
        avisarLimite();
        limparImagemSelecionada();
    }

    // O campo para de aceitar letras no limite (maxlength): sem o aviso, um
    // texto colado era cortado sem a pessoa perceber.
    function avisarLimite() {
        var el = byId('fitbotLimite');
        if (el) el.hidden = elTextarea.value.length < elTextarea.maxLength;
    }

    // Devolve false se já há uma pergunta em andamento ou se precisa esperar.
    function enviarPergunta(texto, imagem) {
        if (elWidget.classList.contains('is-thinking') || esperaAte > Date.now()) return false;

        adicionarMensagem('user', texto || '(foto enviada)', imagem);

        historico.push({ papel: 'usuario', texto: texto || '(usuário enviou uma foto de um equipamento)' });
        historico = historico.slice(-MAX_HISTORICO);

        enviarAoServidor(texto, imagem);
        return true;
    }

    // A pergunta não foi respondida: sai do histórico (senão ia repetida na
    // tentativa seguinte). Com `devolver`, volta para o campo, para mandar de
    // novo com um toque.
    function falhou(aviso, texto, imagem, devolver) {
        if (historico.length && historico[historico.length - 1].papel === 'usuario') historico.pop();
        adicionarMensagem('error', aviso);
        if (devolver && !elTextarea.value && !imagemSelecionadaDataUrl) {
            elTextarea.value = texto;
            if (imagem) anexarImagem(imagem);
        }
        setState('error');
        robo.erro();
    }

    // Passou do limite por minuto: em vez de um balão de erro por tentativa, um
    // aviso só, com a contagem, e o envio desligado até lá. A pergunta sai da
    // conversa e volta para o campo.
    var esperaAte = 0, esperaRelogio = null;
    function esperar(espereS, texto, imagem) {
        if (historico.length && historico[historico.length - 1].papel === 'usuario') historico.pop();
        if (!elTextarea.value && !imagemSelecionadaDataUrl) {
            elTextarea.value = texto;
            if (imagem) anexarImagem(imagem);
            var bolhas = elMessages.querySelectorAll('.fitbot-msg.from-user');
            if (bolhas.length) bolhas[bolhas.length - 1].remove();
            for (var i = mensagensNaTela.length - 1; i >= 0; i--) {
                if (mensagensNaTela[i].papel === 'user') { mensagensNaTela.splice(i, 1); break; }
            }
        }
        salvarConversa();
        setState('idle');
        robo.parar();
        esperaAte = Date.now() + espereS * 1000;
        elSendBtn.disabled = true;
        byId('fitbotEspera').hidden = false;
        byId('fitbotEsperaTexto').textContent = 'Muitas mensagens seguidas.';
        clearInterval(esperaRelogio);
        esperaRelogio = setInterval(contarEspera, 250);
        contarEspera();
        if (!mensagensNaTela.length) mostrarRecepcao();
    }

    function contarEspera() {
        var falta = Math.ceil((esperaAte - Date.now()) / 1000);
        if (falta > 0) {
            byId('fitbotEsperaTempo').textContent = 'Espere ' + falta + (falta === 1 ? ' segundo.' : ' segundos.');
            return;
        }
        clearInterval(esperaRelogio);
        esperaAte = 0;
        elSendBtn.disabled = false;
        byId('fitbotEspera').hidden = true;
    }

    // Resposta que não é do chat: tela de login, erro do servidor...
    function lerResposta(resp) {
        return resp.text().then(function (corpo) {
            var dados = null;
            try { dados = JSON.parse(corpo); } catch (e) { /* tratado abaixo */ }
            if (dados && typeof dados === 'object') return dados;
            return {
                transitorio: true,
                resposta: resp.status === 401 || resp.redirected ? 'Sua sessão expirou. Entre de novo para continuar.'
                    : resp.status === 400 ? 'A página ficou aberta tempo demais. Recarregue e tente de novo.'
                    : 'O FitBot está fora do ar. Tente de novo daqui a pouco.',
            };
        });
    }

    function enviarAoServidor(texto, imagem) {
        setState('thinking');
        robo.pensar();

        var controle = window.AbortController ? new AbortController() : null;
        var demorou = false;
        var limite = setTimeout(function () {
            demorou = true;
            if (controle) controle.abort();
        }, ESPERA_MAXIMA_MS);

        fetch('/fitbot/chat', {
            method: 'POST',
            signal: controle ? controle.signal : undefined,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                mensagem: texto,
                imagem_base64: imagem ? imagem.split(',')[1] : null,
                // Sem a última entrada: é a própria mensagem atual, que já
                // vai em "mensagem" (antes ela chegava duas vezes ao modelo).
                historico: historico.slice(0, -1),
            }),
        })
            .then(function (resp) {
                return lerResposta(resp).then(function (dados) {
                    // Muitas perguntas no mesmo minuto ou IA fora: vale tentar de novo.
                    if (resp.status === 503 || (resp.status === 429 && !dados.limite_atingido)) dados.transitorio = true;
                    return dados;
                });
            })
            .then(function (dados) {
                clearTimeout(limite);
                if (dados.consentimento_necessario) {
                    mensagemPendenteConsentimento = { texto: texto, imagem: imagem };
                    setState('idle');
                    robo.parar();
                    perguntarConsentimentoFitbot(dados.resposta);
                    return;
                }

                if (dados.espere_s) {
                    esperar(dados.espere_s, texto, imagem);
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
                    if (dados.restantes_hoje !== 0 && typeof dados.fotos_restantes_hoje === 'number' && dados.fotos_restantes_hoje <= 2) {
                        adicionarMensagem('aviso', dados.fotos_restantes_hoje === 0
                            ? 'Essa foi sua última foto de hoje. Por texto, pode continuar.'
                            : (dados.fotos_restantes_hoje === 1 ? 'Resta 1 foto' : 'Restam ' + dados.fotos_restantes_hoje + ' fotos') + ' com o FitBot hoje.',
                            null, { restaurando: true });
                    }
                    setState('talking');
                    robo.responder(texto);
                } else {
                    falhou(dados.resposta || 'Não consegui responder agora.', texto, imagem, dados.transitorio);
                }
            })
            .catch(function () {
                clearTimeout(limite);
                falhou(demorou ? 'O FitBot demorou demais para responder. Tente de novo.'
                    : 'Não consegui falar com o FitBot. Confira sua conexão.', texto, imagem, true);
            });
    }

    /* ------------------------------------------------------------
       Consentimento LGPD (uso de IA de terceiros pelo FitBot)
       ------------------------------------------------------------ */
    function perguntarConsentimentoFitbot(texto) {
        // Perguntou outra coisa sem responder à primeira: fica só a última,
        // que é a pergunta que será enviada.
        if (elPerguntaConsentimento) elPerguntaConsentimento.remove();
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
            responderConsentimentoFitbot(true, texto);
        });
        btnRecusar.addEventListener('click', function () {
            botoes.remove();
            responderConsentimentoFitbot(false, texto);
        });

        botoes.appendChild(btnAceitar);
        botoes.appendChild(btnRecusar);
        bolha.appendChild(botoes);
        elPerguntaConsentimento = bolha;

        elMessages.appendChild(bolha);
        elMessages.scrollTop = elMessages.scrollHeight;
    }

    function responderConsentimentoFitbot(concedido, pergunta) {
        fetch('/privacidade/fitbot-consentimento', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
            body: JSON.stringify({ concedido: concedido }),
        })
            .then(function (resp) {
                if (!resp.ok || resp.redirected) throw new Error('não salvou');
                elPerguntaConsentimento = null;
                if (concedido && mensagemPendenteConsentimento) {
                    var pendente = mensagemPendenteConsentimento;
                    mensagemPendenteConsentimento = null;
                    enviarAoServidor(pendente.texto, pendente.imagem);
                } else {
                    mensagemPendenteConsentimento = null;
                    adicionarMensagem('bot', 'Tudo bem, sem problemas. Se mudar de ideia, é só perguntar de novo.');
                }
            })
            .catch(function () {
                adicionarMensagem('error', 'Não consegui salvar sua resposta agora. Tente de novo.');
                setState('error');
                perguntarConsentimentoFitbot(pergunta);   // os botões já tinham saído da tela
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
            .then(anexarImagem)
            .catch(function () {
                adicionarMensagem('error', 'Não consegui processar essa imagem. Tenta outra foto.');
            });
    }

    function anexarImagem(dataUrl) {
        imagemSelecionadaDataUrl = dataUrl;
        elImagePreviewThumb.src = dataUrl;
        elImagePreview.classList.add('is-visible');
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
                    ctx.fillStyle = '#fff';   // JPEG não tem transparência: viraria preto
                    ctx.fillRect(0, 0, largura, altura);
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
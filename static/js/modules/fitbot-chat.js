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

    // Para quem abre e não sabe o que perguntar. Só o que o FitBot consegue
    // responder (ver services/fitbot_context_service.py).
    var SUGESTOES = {
        aluno: ['Qual é o meu treino de hoje?', 'Como foi meu último treino?', 'Como fazer agachamento certo?',
            'Quanto descansar entre as séries?', 'O que comer antes do treino?', 'Como melhorar o supino?'],
        professor: ['Quais alunos precisam de atenção?', 'Ideias de treino para iniciante', 'Quanto descansar entre as séries?',
            'Como variar o agachamento?', 'Como corrigir a postura no terra?'],
    };

    function sugerirAssunto() {
        var cena = byId('fitbotCena');
        var lista = (SUGESTOES[cena && cena.getAttribute('data-papel')] || SUGESTOES.aluno).slice();
        while (lista.length > 3) lista.splice(Math.floor(Math.random() * lista.length), 1);
        robo.sugerir('Sobre o que vamos falar?', lista, function (texto) {
            if (elWidget.classList.contains('is-thinking')) return;
            elTextarea.value = texto;
            onSubmit(new Event('submit', { cancelable: true }));
        });
    }

    function sortearSaudacaoInicial() {
        var indice = Math.floor(Math.random() * SAUDACOES_INICIAIS.length);
        return SAUDACOES_INICIAIS[indice];
    }

    var elWidget, elModal, elMessages, elForm, elTextarea, elSendBtn,
        elImageInput, elImageBtn, elImagePreview, elImagePreviewThumb,
        elImageRemoveBtn, elTyping;

    // Se o arquivo do robô não carregar, o chat funciona sem ele.
    var SEM_ROBO = {};
    ['iniciar', 'abrir', 'sair', 'fechar', 'digitando', 'pensar', 'responder', 'erro', 'parar', 'sugerir'].forEach(function (f) {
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

        elTextarea.addEventListener('input', function () { robo.digitando(); });

        elImageBtn.addEventListener('click', function () {
            elImageInput.click();
        });

        elImageInput.addEventListener('change', onImageSelected);
        elImageRemoveBtn.addEventListener('click', limparImagemSelecionada);
    }

    function onModalShown() {
        var primeiraVez = !conversaIniciada;
        conversaIniciada = true;

        setState('idle');
        robo.abrir();

        if (primeiraVez && !restaurarConversa()) {
            adicionarMensagem('bot', sortearSaudacaoInicial());
        }
        if (!historico.length) sugerirAssunto();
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
        robo.pensar();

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
                    robo.parar();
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
                    robo.responder(texto);
                } else {
                    adicionarMensagem('error', dados.resposta || 'Não consegui responder agora.');
                    setState('error');
                    robo.erro();
                }
            })
            .catch(function () {
                adicionarMensagem('error', 'Não consegui falar com o FitBot. Verifica sua conexão.');
                setState('error');
                robo.erro();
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
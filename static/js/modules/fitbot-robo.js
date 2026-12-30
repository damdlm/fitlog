/* ============================================================
   FitBot · O robô do chat
   ============================================================
   Ele vive solto no palco, a faixa do alto do chat: anda, sai por um lado,
   volta pelo outro, dá para pegar e arrastar. O chat (fitbot-chat.js) avisa
   o que está acontecendo e ele reage:
     abrir / sair / fechar        entra andando, sai e para tudo
     receber                      na recepção fica no centro; na conversa, no canto
     digitando                    presta atenção em quem escreve
     pensar / responder / erro    acompanha a pergunta

   Vídeos: cada quadro traz a cor em cima e a transparência embaixo
   (vídeo transparente não funciona igual no iPhone e no Android); o
   desenho num canvas junta as duas (fitbot-tela.js), num processo à parte:
   se prender, o robô para e o chat continua. Aparelho que não aceita usa os
   <video> da página. Todos começam e terminam parados na
   mesma posição, por isso a troca no fim de um vídeo não aparece. No meio,
   ele dá uma pirueta e volta fazendo a cena nova.
   ============================================================ */
(function () {
    'use strict';

    // Sorteados quando não há nada acontecendo.
    var CENAS = [
        'Agachamento', 'agua', 'alo', 'arremesso', 'beijo', 'bracos', 'celular',
        'danca', 'dancando', 'dancando2', 'duvida', 'fortao', 'mao', 'padrao',
        'pensando', 'piscadinha', 'prancheta', 'pulso', 'saudacao', 'tchau', 'terra',
    ];
    var CENAS_PENSANDO = ['pensando', 'prancheta'];
    var CENAS_TOQUE = ['piscadinha', 'danca', 'fortao', 'dancando', 'beijo', 'alo', 'dancando2'];

    // Assunto da pergunta -> cena da resposta. Vale a primeira que bater.
    // Dor e lesão vêm antes de tudo: nada de dancinha nem beijo nessa hora.
    var ASSUNTOS = [
        [/\b(dor|dores|dolorid\w*|doi|doem|doendo|doeu|lesao|lesoes|lesion\w*|machu[cq]\w*|fratur\w*|quebrei|torci|torceu|torcao|entorse|luxa\w*|disten\w*|estir(ei|ou|amento)|fisgad\w*|inflama\w*|tendinite|bursite|caibras?|formig\w*|tontura|tont[oa]|desmai\w*|hernia\w*|falta de ar|pass(ei|ando|o) mal|mal estar|enjo\w*|cirurgia\w*|operei|operad\w*|gravid\w*|gestante|morreu|faleceu|luto)\b/, ['mao']],
        [/\b(obrigad\w*|valeu|vlw|brigad\w*|agradec\w*)\b/, ['piscadinha', 'beijo']],
        [/\b(agach\w*|leg press|afundo)\b/, ['Agachamento']],
        [/\b(terra|stiff)\b/, ['terra']],
        [/\b(arremesso|desenvolvimento|barra(?! de (cereal|proteina|chocolate))|supino)\b/, ['arremesso']],
        [/\b(biceps|triceps|rosca|muque|braco|bracos)\b/, ['fortao']],
        [/\b(agua|hidrat\w*|sede)\b/, ['agua']],
        [/\b(descans\w*|intervalo|cronometro|quanto tempo)\b/, ['pulso']],
        [/\b(recorde|consegui|bati)\b/, ['danca', 'fortao']],
        [/\b(danca\w*|musica)\b/, ['dancando', 'dancando2']],
        [/^(tchau|ate mais|ate logo|falou)\b/, ['tchau']],
        [/^(oi+|ola|opa|e ai|bom dia|boa tarde|boa noite)\b/, ['alo']],
        [/\b(ficha|treino de hoje|meu treino|ultimo treino|planilha|series|repeticoes)\b/, ['prancheta']],
    ];
    var CENAS_RESPOSTA = ['saudacao', 'mao'];

    var FRASES_TOQUE = [
        'Opa, cuidado com o parafuso!', 'Bora treinar?', 'Isso conta como cardio?',
        'Faz cócegas no processador!', 'Mais uma série?', 'Tô aquecendo!',
        'Beep boop. Quer dizer: oi!', 'Manda a dúvida!',
    ];
    var FRASES_MUITO_TOQUE = ['Assim eu perco a conta das repetições!', 'Descansa esse dedo um minuto!'];
    var FRASES_NO_AR = ['Ei, me põe no chão!', 'Uhuuu!', 'Tô voando!', 'Isso não estava na ficha!'];
    var FRASES_POUSO = ['Ufa!', 'Pouso perfeito.', 'De novo! De novo!', 'Contou como salto?'];
    var FRASE_PENSANDO = 'Só um instante, tô pensando…';

    var PASTA_VIDEOS = '/static/videos/fitbot/';
    // Ao trocar os arquivos, aumente a versão: o navegador guarda os vídeos
    // pelo endereço.
    var VERSAO_VIDEOS = '6';
    var NOVA_TENTATIVA_MS = 8000;      // sem internet
    var PASSO_S = 0.375;               // um passo no vídeo andar.mp4
    var RITMO = 1.3;                   // velocidade em que ele anda
    var PASSO_LARGURA = 0.24;          // quanto avança por passo, em larguras dele
    var PASSEIO_CHANCE = 0.45;         // ao fim de um vídeo, sem nada acontecendo
    var PASSEIO_INTERVALO_MS = 9000;
    var DIGITANDO_INTERVALO_MS = 25000;
    var SILENCIO_MAX_S = 4;            // worker mudo com a página viva

    var elPalcoTodo, elRobo, elPalco, elSombra, elBalao, elTela, pintor;
    var ativo, reserva, vAndar, desenhado = null;
    var larguraTotal = 0, largura = 0, altura = 0;
    var x = 0, y = 0;        // y < 0: no ar
    var aberto = false, presente = false;
    var ordem = 0;           // muda quando o que estava em andamento deixa de valer
    var ocupado = false;     // andando, na pirueta, no ar...
    var pensando = false, recebendo = false, foraDoCanto = false, decidiu = false;
    var pedido = null;       // cena pedida por uma reação
    var caminhada = null, voo = null, arrasto = null, movimento = null;
    var jaAbriu = false, ultimaCena = null, ultimoQuadro = 0, proximoQuadro = 0;
    var ultimaFalha = 0, ultimoPasseio = 0, ultimoDigitando = 0, irritadoAte = 0;
    var toques = [];
    // Desenho fora da página: o worker, os três canais e há quanto tempo está mudo.
    var fora = null, escolhendo = null, canais = [], silencio = 0, falhasFora = 0, jaFuncionou = false;
    var semFora = false, desligado = false, solto = false;
    var placa = null;        // placa de vídeo solta enquanto a câmera está aberta
    var balaoTimeout = null, digitandoTimeout = null;

    function sortear(lista, evitar) {
        var opcoes = lista.filter(function (v) { return v !== evitar; });
        if (!opcoes.length) opcoes = lista;
        return opcoes[Math.floor(Math.random() * opcoes.length)];
    }

    // Anota no detector de travamentos o que estava sendo feito, e quanto levou.
    function passo(nome, fazer, valor) {
        return window.FitLogPassos ? FitLogPassos.medir('robô: ' + nome, fazer, valor) : fazer(valor);
    }

    function limitar(v, min, max) { return Math.max(min, Math.min(max, v)); }

    function menosMovimento() {
        return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }

    /* ---------------- Desenho na página: junta a cor e a transparência ---------------- */
    function criarPintor2D(tela) {
        var ctx = tela.getContext('2d');
        if (!ctx) return null;
        var apoio = document.createElement('canvas');
        apoio.width = tela.width;
        apoio.height = tela.height * 2;
        var c = apoio.getContext('2d', { willReadFrequently: true });
        return function (video) {
            c.drawImage(video, 0, 0, apoio.width, apoio.height);
            var cor = c.getImageData(0, 0, tela.width, tela.height);
            var mascara = c.getImageData(0, tela.height, tela.width, tela.height).data;
            for (var i = 0; i < mascara.length; i += 4) cor.data[i + 3] = limitar((mascara[i] - 20) * 1.19, 0, 255);
            ctx.putImageData(cor, 0, 0);
        };
    }

    // Copiar o vídeo antes de haver imagem nova pode prender a página: espera
    // o aviso do navegador. Sem aviso por 1 s (vídeo recusado), desenha assim mesmo.
    var ultimoDesenho = { video: null, tempo: -1, desde: 0 };
    function avisarImagem(video) {
        if (!video.requestVideoFrameCallback) return;
        video.requestVideoFrameCallback(function () {
            video._imagem = true;
            avisarImagem(video);
        });
    }
    function desenhar() {
        if (fora) {
            if (ultimoDesenho.video !== desenhado && desenhado) desenhado.mostrar();
            ultimoDesenho.video = desenhado;
            return;
        }
        if (!desenhado || desenhado.readyState < 2 || !pintor) return;
        if (ultimoDesenho.video !== desenhado) {
            ultimoDesenho.video = desenhado;
            ultimoDesenho.tempo = -1;
            ultimoDesenho.desde = performance.now();
        }
        if (ultimoDesenho.tempo === desenhado.currentTime) return;
        if (desenhado.requestVideoFrameCallback && !desenhado._imagem && performance.now() - ultimoDesenho.desde < 1000) return;
        desenhado._imagem = false;
        passo('desenhar', pintor, desenhado);
        ultimoDesenho.tempo = desenhado.currentTime;
    }

    /* ---------------- Desenho fora da página (fitbot-tela.js) ---------------- */
    // Faz o papel de um <video> para o resto deste arquivo; quem toca é o worker.
    function criarCanal(id) {
        var base = 0, desde = 0, ritmo = 1, ordens = 0;
        function mandar(op, extra) {
            var m = extra || {};
            m.op = op;
            m.id = id;
            ordens++;
            fora.postMessage(m);
        }
        function agora() {
            // Entre uma notícia e outra (200 ms), calcula; não passa muito disso.
            return canal.paused ? base : base + Math.min(0.5, (performance.now() - desde) / 1000) * ritmo;
        }
        function marcar(t) { base = t; desde = performance.now(); }
        var canal = {
            fora: true, paused: true, ended: false, duration: 0, loop: false,
            play: function () {
                if (canal.ended) canal.voltar();
                marcar(agora());
                canal.paused = false;
                mandar('tocar', { ritmo: ritmo });
            },
            pause: function () {
                if (canal.paused) return;
                marcar(agora());
                canal.paused = true;
                mandar('pausar');
            },
            voltar: function () {
                canal.paused = true;
                canal.ended = false;
                marcar(0);
                mandar('inicio');
            },
            mostrar: function () { mandar('mostrar'); },
            baixar: function (url) {
                canal.paused = true;
                canal.ended = false;
                ritmo = 1;
                marcar(0);
                mandar('carregar', { ficha: canal._ficha, url: url, loop: canal.loop, denovo: ultimaFalha > 0 && Date.now() - ultimaFalha < 60000 });
            },
            largar: function () {
                canal.paused = true;
                mandar('esvaziar', { ficha: canal._ficha });
            },
            noticia: function (n) {
                if (n.n !== ordens) return;
                marcar(n.t);
                if (n.fim) canal.ended = canal.paused = true;
            },
            acabar: function () { canal.ended = canal.paused = true; },
        };
        Object.defineProperty(canal, 'currentTime', { get: agora });
        Object.defineProperty(canal, 'playbackRate', { set: function (r) {
            marcar(agora());
            ritmo = r;
            if (!canal.paused) mandar('tocar', { ritmo: r });
        } });
        return canal;
    }

    function aoOuvir(evt) {
        var m = evt.data, canal = canais[m.id];
        silencio = 0;
        if (m.vivo) {
            for (var id in m.canais) canais[id].noticia(m.canais[id]);
        } else if (m.semTela) desistirDeFora();
        else if (canal && canal._ficha === m.ficha) {
            if (m.pronto) {
                jaFuncionou = true;
                canal.duration = m.duracao;
                if (canal._aoPronto) canal._aoPronto();
            } else if (m.falha) {
                if (m.falha === 'decodificador' && (!jaFuncionou || ++falhasFora >= 3)) { desistirDeFora(); return; }
                // O que estava na tela para onde está; o próximo assume.
                if (canal === desenhado) canal.acabar();
                if (canal._aoFalhar) canal._aoFalhar();
            }
        }
    }

    // Decide uma vez por página onde desenhar. `continuar` é chamado já ou,
    // se for preciso perguntar ao worker, em seguida.
    function escolherDesenho(continuar) {
        if (pintor || fora) { continuar(); return; }
        if (escolhendo) escolhendo.terminate();
        var novo = null, limite = null;
        if (!semFora && window.Worker && window.VideoDecoder && elTela.transferControlToOffscreen) {
            try { novo = new Worker(window.FitBotTela.url); } catch (e) { novo = null; }
        }
        if (!novo) { usarPagina(); continuar(); return; }
        escolhendo = novo;
        function decidir(pode) {
            if (escolhendo !== novo) return;
            escolhendo = null;
            clearTimeout(limite);
            if (pode) usarFora(novo); else { novo.terminate(); usarPagina(); }
            continuar();
        }
        novo.onmessage = function (evt) { decidir(evt.data.pode); };
        novo.onerror = function (evt) { evt.preventDefault(); decidir(false); };
        limite = setTimeout(decidir, 3000, false);
        novo.postMessage({ op: 'conferir' });
    }

    function usarFora(worker) {
        fora = worker;
        silencio = 0;
        canais = [criarCanal(0), criarCanal(1), criarCanal(2)];
        fora.onmessage = aoOuvir;
        fora.onerror = function (evt) { evt.preventDefault(); desistirDeFora(); };
        var tela = elTela.transferControlToOffscreen();
        fora.postMessage({ op: 'tela', tela: tela }, [tela]);
        usarVideos(canais);
    }

    function usarPagina() {
        // Sem fitbot-tela.js (a internet falhou ao abrir a página), vai o jeito mais simples.
        pintor = (window.FitBotTela && window.FitBotTela.criarPintor(elTela)) || criarPintor2D(elTela);
        var videos = elPalcoTodo.querySelectorAll('video');
        for (var i = 0; i < videos.length; i++) {
            if (!videos[i]._avisando) avisarImagem(videos[i]);
            videos[i]._avisando = true;
        }
        usarVideos(videos);
    }

    function usarVideos(lista) {
        ativo = lista[0];
        reserva = lista[1];
        vAndar = lista[2];
        vAndar.loop = true;
        ultimoDesenho.video = null;
    }

    // Um canvas entregue ao worker não volta: põe outro igual no lugar.
    function encerrarFora() {
        if (escolhendo) { escolhendo.terminate(); escolhendo = null; }
        if (!fora) return;
        fora.terminate();
        fora = null;
        ativo = reserva = vAndar = desenhado = null;
        var nova = elTela.cloneNode(false);
        elTela.replaceWith(nova);
        elTela = nova;
    }

    // O aparelho dizia que aceitava, mas falhou: passa a desenhar na página.
    function desistirDeFora() {
        var estava = aberto;
        robo.fechar();
        encerrarFora();
        semFora = true;
        if (estava) robo.abrir();
    }

    // O worker emudeceu com a página viva: o desenho prendeu. Desenhar na
    // página prenderia o chat junto, então fica sem robô até recarregar.
    function vigiarFora(dt) {
        silencio += dt;
        if (!fora || silencio < SILENCIO_MAX_S) return;
        robo.fechar();
        encerrarFora();
        desligado = true;
        if (window.FitLogPassos) FitLogPassos.relatar('robo_parado', 'O desenho do robô parou de responder; o chat seguiu sem ele');
    }

    /* ---------------- Onde ele está ---------------- */
    function medir() {
        larguraTotal = elPalcoTodo.clientWidth;
        largura = elRobo.offsetWidth;
        altura = elRobo.offsetHeight;
    }

    // O quadro inteiro cabe na tela: a barra e os braços abertos usam toda a largura.
    function minX() { return 0; }
    function maxX() { return Math.max(0, larguraTotal - largura); }
    // O corpo fica um pouco à esquerda do meio do quadro.
    function casa() { return recebendo ? larguraTotal / 2 - largura * 0.46 : maxX(); }

    // O palco muda de altura entre a recepção e a conversa: acompanha sem
    // sair do lugar em que está.
    function aoMudarTamanho() {
        if (!aberto || !presente) return;
        var meio = x + largura * 0.46, antes = largura, noCanto = Math.abs(x - maxX()) < 2;
        medir();
        if (!largura) return;
        if (largura !== antes) {
            var novo = noCanto && !recebendo ? maxX() : meio - largura * 0.46;
            if (caminhada) caminhada.de += novo - x;
            x = novo;
        }
        if (!caminhada && !voo && !arrasto) {
            x = limitar(x, minX(), maxX());
            posicionar(0);
        }
        encostarBalao();
    }

    function posicionar(giro) {
        elRobo.style.transform = 'translate3d(' + x.toFixed(1) + 'px,' + y.toFixed(1) + 'px,0) rotate(' + (giro || 0).toFixed(1) + 'deg)';
        var alto = limitar(Math.abs(y) / (altura || 1), 0, 1);
        elSombra.style.transform = 'translate3d(' + x.toFixed(1) + 'px,0,0) scale(' + (1 - alto * 0.55).toFixed(2) + ')';
        elSombra.style.opacity = (1 - alto * 0.8).toFixed(2);
    }

    // Mexe só o corpo (amassar, girar), sem mudar o lugar.
    function mover(quadros, duracao, suavizacao, aoFim) {
        if (movimento) { movimento.onfinish = null; movimento.cancel(); movimento = null; }
        if (menosMovimento() || !elPalco.animate) {
            if (aoFim) aoFim();
            return;
        }
        movimento = elPalco.animate(quadros, { duration: duracao, easing: suavizacao || 'ease-in-out', fill: 'forwards' });
        movimento.onfinish = function () {
            var feito = movimento;
            movimento = null;
            if (aoFim) aoFim();
            if (feito) feito.cancel();
        };
    }

    function amassar(forca) {
        mover([{ transform: 'none' }, { transform: 'scale(' + (1 + 0.09 * forca) + ',' + (1 - 0.14 * forca) + ')', offset: 0.35 },
            { transform: 'scale(' + (1 - 0.04 * forca) + ',' + (1 + 0.06 * forca) + ')', offset: 0.7 }, { transform: 'none' }], 320, 'ease-out');
    }

    /* ---------------- Vídeos: um aparece, o outro carrega ---------------- */
    function tocar(video) {
        var p = passo('tocar', function () { return video.play(); });
        if (p && p.catch) p.catch(function () {});
    }

    // Parado no primeiro quadro: sem isso o vídeo surge por um instante no
    // meio do movimento.
    function voltarAoInicio(video, continuar) {
        if (video.fora) {
            video.voltar();
            continuar();
            return;
        }
        video.pause();
        if (video.currentTime < 0.02 && !video.seeking) {
            continuar();
            return;
        }
        var feito = false;
        function seguir() {
            if (feito) return;
            feito = true;
            clearTimeout(limite);
            video.removeEventListener('seeked', seguir);
            continuar();
        }
        var limite = setTimeout(seguir, 600);
        video.addEventListener('seeked', seguir);
        try { video.currentTime = 0; } catch (e) { /* o limite de tempo segue */ }
    }

    // Baixa a cena e deixa pronta no primeiro quadro. Um pedido novo no mesmo
    // vídeo cancela o anterior; se falhar, tenta de novo depois (ver viver).
    function carregar(video, cena, aoPronto) {
        if (video._cena === cena && video._pronto) {
            if (aoPronto) aoPronto();
            return;
        }
        var ficha = video._ficha = (video._ficha || 0) + 1;
        video._cena = cena;
        video._pronto = false;

        function falhou() {
            if (!video.fora) video.removeEventListener('error', falhou);
            if (video._ficha !== ficha) return;
            video._cena = null;
            ultimaFalha = Date.now();
            pedido = null;
        }
        function chegou() {
            if (video._ficha !== ficha || video.error) return;
            video.removeEventListener('error', falhou);
            voltarAoInicio(video, function () {
                if (video._ficha !== ficha) return;
                video._pronto = true;
                if (aoPronto) aoPronto();
            });
        }
        var url = PASTA_VIDEOS + cena + '.mp4?v=' + VERSAO_VIDEOS;
        if (video.fora) {
            video._aoFalhar = falhou;
            video._aoPronto = function () {
                video._pronto = true;
                if (aoPronto) aoPronto();
            };
            video.baixar(url);
            return;
        }
        video.addEventListener('error', falhou);
        passo('carregar ' + cena, function () { video.src = url; });
        // Toca já, escondido, só para o navegador ter o primeiro quadro. Tem de
        // ser aqui, sem esperar evento: o iPhone não baixa as imagens antes do
        // play e, com pouca energia, só o aceita dentro do toque da pessoa. Se
        // ainda assim recusar, fica pronto do mesmo jeito, parado na pose.
        var p = video.play();
        if (p && p.then) p.then(chegou, chegou); else video.addEventListener('loadeddata', chegou, { once: true });
    }

    function esvaziar(video) {
        video._ficha = (video._ficha || 0) + 1;
        video._cena = null;
        video._pronto = false;
        if (video.fora) video.largar(); else video.pause();
    }

    function preparar() {
        if (aberto && !pedido && !reserva._cena) carregar(reserva, sortear(pensando ? CENAS_PENSANDO : CENAS, ultimaCena));
    }

    // Passa a mostrar o vídeo que estava esperando.
    function trocar() {
        var antigo = ativo;
        ativo = reserva;
        reserva = antigo;
        ultimaCena = ativo._cena;
        passo('trocar para ' + ultimaCena, function () {});
        ativo._pronto = false;
        decidiu = false;
        desenhado = ativo;
        tocar(ativo);
        vAndar.pause();
        if (antigo) esvaziar(antigo);
        preparar();
    }

    // Parado, na posição em que todos os vídeos começam?
    function emPose() {
        if (!desenhado || desenhado === vAndar) return true;
        return desenhado.ended || desenhado.currentTime < 0.12 || desenhado.duration - desenhado.currentTime < 0.05;
    }

    function liberar() {
        ocupado = false;
        if (pedido) atender();
    }

    /* ---------------- Reações ---------------- */
    // `calmo`: espera o vídeo atual terminar.
    function reagir(cena, calmo) {
        if (!aberto) return;
        pedido = { cena: cena, calmo: !!calmo || menosMovimento() };
        if (!ativo) return;                      // ainda abrindo: liberar() atende
        if (caminhada) caminhada.parar = true;   // para no próximo passo
        atender();
    }

    function atender() {
        var p = pedido, o = ordem;
        if (presente && desenhado === ativo && ativo._cena === p.cena && ativo.currentTime < 4) {
            pedido = null;   // já está fazendo isso
            preparar();
            return;
        }
        carregar(reserva, p.cena, function () {
            if (pedido !== p || o !== ordem || ocupado || !presente) return;   // liberar() ou viver() retomam
            pedido = null;
            if (emPose()) { trocar(); return; }
            if (p.calmo) return;                                  // viver() troca no fim
            if (desenhado.duration - desenhado.currentTime < 1.2) {
                desenhado.playbackRate = 2;                       // está acabando: só apressa
                return;
            }
            pirueta();
        });
    }

    // De perfil ele some por um instante: é aí que o vídeo muda.
    function pirueta() {
        var o = ordem;
        ocupado = true;
        mover([{ transform: 'none' }, { transform: 'translateY(3%) scale(1.05,.92)', offset: 0.35 }, { transform: 'translateY(-14%) scale(.02,1.05)' }],
            230, 'ease-in', function () {
                if (o !== ordem) return;
                trocar();
                mover([{ transform: 'translateY(-14%) scale(.02,1.05)' }, { transform: 'translateY(-8%) scale(1.06,1)', offset: 0.45 },
                    { transform: 'scale(1.05,.93)', offset: 0.75 }, { transform: 'none' }], 360, 'ease-out', function () {
                    if (o === ordem) liberar();
                });
            });
    }

    /* ---------------- Andar ---------------- */
    // Anda até `destino` em passos inteiros, para acabar com os pés no chão.
    function andar(destino, aoChegar) {
        var passo = largura * PASSO_LARGURA;
        var n = Math.max(1, Math.round(Math.abs(destino - x) / passo));
        ocupado = true;
        calar();
        caminhada = { de: x, lado: destino < x ? -1 : 1, passo: Math.abs(destino - x) / n, n: n, t: 0, aoChegar: aoChegar, parar: false };
        vAndar.playbackRate = RITMO;
        desenhado = vAndar;
        tocar(vAndar);
        if (ativo) ativo.pause();
    }

    function continuarCaminhada(dt) {
        var c = caminhada, antes = c.t;
        c.t += dt * RITMO / PASSO_S;
        if (c.parar && Math.floor(c.t) > Math.floor(antes)) c.n = Math.min(c.n, Math.floor(c.t));
        var feito = Math.min(c.t, c.n);
        x = c.de + c.lado * c.passo * feito;
        posicionar(c.lado * 2.5);
        if (feito < c.n) return;
        caminhada = null;
        posicionar(0);
        voltarAoInicio(vAndar, function () {});
        if (c.aoChegar) c.aoChegar(c.parar); else liberar();
    }

    function passear() {
        ultimoPasseio = Date.now();
        var sorte = Math.random(), o = ordem;
        if (sorte < 0.25) {            // sai por um lado e volta pelo outro
            var direita = x > larguraTotal / 2 - largura / 2;
            andar(direita ? larguraTotal + 8 : -largura - 8, function (parou) {
                if (parou) { liberar(); return; }
                x = direita ? -largura - 8 : larguraTotal + 8;
                posicionar(0);
                andar(recebendo ? casa() : minX() + (maxX() - minX()) * (0.25 + Math.random() * 0.5));
            });
        } else if (sorte < 0.45 || recebendo) {   // sai, espia pela beirada e volta
            andar(larguraTotal + 8, function (parou) {
                if (parou) { liberar(); return; }
                setTimeout(function () { if (o === ordem) espiar(); }, 700);
            });
        } else {                       // vai para outro ponto
            var meio = (minX() + maxX()) / 2, vao = maxX() - minX();
            andar(x > meio ? minX() + vao * Math.random() * 0.4 : maxX() - vao * Math.random() * 0.4);
        }
    }

    function espiar() {
        var o = ordem, espia = larguraTotal - largura * 0.48;
        voar(espia, 0, 350, -9, function () {
            setTimeout(function () {
                if (o !== ordem) return;
                voar(larguraTotal + 8, 0, 260, 0, function () { andar(casa()); });
            }, 900);
        });
    }

    /* ---------------- No ar: arrastar, soltar ---------------- */
    // Desliza até um ponto.
    function voar(paraX, paraY, duracao, giro, aoFim) {
        voo = { x0: x, y0: y, x1: paraX, y1: paraY, t: 0, d: duracao / 1000, giro: giro || 0, aoFim: aoFim };
    }

    function continuarVoo(dt) {
        var v = voo;
        if (v.queda) {
            v.vy += 2600 * dt;
            y += v.vy * dt;
            if (y >= 0) {
                y = 0;
                if (v.quiques >= 2 || v.vy < 260) {
                    voo = null;
                    posicionar(0);
                    v.aoFim();
                    return;
                }
                if (!v.quiques) amassar(1.3);
                v.quiques++;
                v.vy = -v.vy * 0.32;
            }
            v.giro *= 0.9;
            posicionar(v.giro);
            return;
        }
        v.t = Math.min(1, v.t + dt / v.d);
        var k = v.t * v.t * (3 - 2 * v.t);
        x = v.x0 + (v.x1 - v.x0) * k;
        y = v.y0 + (v.y1 - v.y0) * k;
        posicionar(v.giro * k);
        if (v.t >= 1) {
            voo = null;
            v.aoFim();
        }
    }

    function aoPegar(e) {
        if (!aberto || !presente || (e.button && e.button !== 0)) return;
        arrasto = { id: e.pointerId, px: e.clientX, py: e.clientY, x0: x, y0: y, puxou: false, giro: 0, ux: e.clientX };
        try { elRobo.setPointerCapture(e.pointerId); } catch (err) { /* segue sem captura */ }
    }

    function aoPuxar(e) {
        if (!arrasto || arrasto.id !== e.pointerId) return;
        var dx = e.clientX - arrasto.px, dy = e.clientY - arrasto.py;
        if (!arrasto.puxou) {
            if (Math.abs(dx) + Math.abs(dy) < 9 || menosMovimento()) return;
            arrasto.puxou = true;
            // Larga o que estava fazendo e fica esperneando.
            ordem++;
            ocupado = true;
            caminhada = voo = null;
            mover([{ transform: 'none' }], 1);
            vAndar.playbackRate = 2;
            desenhado = vAndar;
            tocar(vAndar);
            if (ativo) ativo.pause();
            elRobo.classList.add('is-segurado');
            falar(sortear(FRASES_NO_AR));
        }
        arrasto.giro = limitar(arrasto.giro * 0.7 + (e.clientX - arrasto.ux) * 1.1, -24, 24);
        arrasto.ux = e.clientX;
        x = limitar(arrasto.x0 + dx, minX(), maxX());
        y = arrasto.y0 + dy;
        posicionar(arrasto.giro);
        encostarBalao();
    }

    function aoSoltar(e) {
        if (!arrasto || arrasto.id !== e.pointerId) return;
        var a = arrasto, o = ordem;
        arrasto = null;
        if (!a.puxou) return;          // foi só um toque: ver aoTocar
        elRobo.classList.remove('is-segurado');
        elRobo._arrastou = Date.now();
        function pousou() {
            voltarAoInicio(vAndar, function () {});
            if (o !== ordem) return;
            falar(sortear(FRASES_POUSO));
            reserva._cena || preparar();
            liberar();
        }
        if (y < 0) {
            voo = { queda: true, vy: 0, quiques: 0, giro: a.giro, aoFim: pousou };
        } else {
            voar(x, 0, 380, 0, function () { amassar(1); pousou(); });
        }
    }

    /* ---------------- Balão ---------------- */
    // Do lado dele em que há mais espaço.
    function encostarBalao() {
        var aDireita = x + largura / 2 > larguraTotal / 2;
        elBalao.classList.toggle('is-direita', !aDireita);
        var vao = largura * 0.06;
        elBalao.style.right = aDireita ? Math.max(8, larguraTotal - x - vao) + 'px' : 'auto';
        elBalao.style.left = aDireita ? 'auto' : Math.max(8, x + largura - vao) + 'px';
        elBalao.style.maxWidth = Math.max(120, (aDireita ? x + vao : larguraTotal - x - largura + vao) - 12) + 'px';
    }

    function falar(texto) {
        elBalao.textContent = texto;
        encostarBalao();
        elBalao.classList.add('is-visible');
        clearTimeout(balaoTimeout);
        balaoTimeout = setTimeout(calar, 2800);
    }

    function calar() {
        clearTimeout(balaoTimeout);
        elBalao.classList.remove('is-visible');
    }

    // Retoma o vídeo que o aparelho pausou por conta própria.
    function acordar() {
        if (!aberto || document.hidden || !desenhado || !desenhado.paused || desenhado.ended) return;
        if (desenhado === ativo || caminhada || arrasto) tocar(desenhado);
    }

    function aoTocar() {
        if (!aberto || !presente) return;
        acordar();
        var agora = Date.now();
        if (agora < irritadoAte || (elRobo._arrastou && agora - elRobo._arrastou < 400)) return;
        if (!ocupado) amassar(1);
        if (pensando) {
            falar(FRASE_PENSANDO);
            return;
        }
        toques = toques.filter(function (t) { return agora - t < 5000; });
        toques.push(agora);
        if (toques.length >= 4) {
            toques = [];
            irritadoAte = agora + 6000;
            falar(sortear(FRASES_MUITO_TOQUE));
            reagir('bracos');
            return;
        }
        falar(sortear(FRASES_TOQUE, elBalao.textContent));
        // Só o primeiro toque muda a cena; os seguidos só balançam o robô.
        if (toques.length === 1) reagir(sortear(CENAS_TOQUE, ultimaCena));
    }

    function semAcento(t) {
        t = String(t || '').toLowerCase().trim();
        return t.normalize ? t.normalize('NFD').replace(/[\u0300-\u036f]/g, '') : t;
    }

    function cenaDoAssunto(texto) {
        var t = semAcento(texto);
        for (var i = 0; i < ASSUNTOS.length; i++) {
            if (ASSUNTOS[i][0].test(t)) return sortear(ASSUNTOS[i][1], ultimaCena);
        }
        return sortear(CENAS_RESPOSTA, ultimaCena);
    }

    /* ---------------- A cada quadro ---------------- */
    function viver(agora) {
        if (!aberto) return;
        cancelAnimationFrame(proximoQuadro);   // nunca dois laços
        proximoQuadro = requestAnimationFrame(viver);
        var dt = Math.min(0.05, Math.max(0, (agora - ultimoQuadro) / 1000));
        ultimoQuadro = agora;
        if (caminhada) continuarCaminhada(dt);
        if (voo) continuarVoo(dt);
        decidir();
        desenhar();
        vigiarFora(dt);
    }

    // O que fazer agora? Pelo tempo do próprio vídeo, e não por relógio: se
    // ele engasgar, a troca espera.
    function decidir() {
        if (ocupado || arrasto) return;
        var podeTentar = Date.now() - ultimaFalha > NOVA_TENTATIVA_MS;
        if (!vAndar._cena && podeTentar) carregar(vAndar, 'andar');
        if (!reserva._cena && podeTentar) {
            if (presente) preparar(); else carregar(reserva, 'alo');
        }
        if (!presente) {
            medir();   // a janela do chat ainda pode estar abrindo
            if (largura && vAndar._pronto && reserva._pronto) entrar();
            return;
        }
        if (!(desenhado === vAndar || desenhado.ended)) return;
        var livre = !pensando && !pedido && !menosMovimento() &&
            !elBalao.classList.contains('is-visible') && !elPalco.classList.contains('is-atento');
        if (livre && !decidiu && !foraDoCanto && desenhado !== vAndar) {
            decidiu = true;
            if (Date.now() - ultimoPasseio > PASSEIO_INTERVALO_MS && Math.random() < PASSEIO_CHANCE) {
                passear();
                return;
            }
        }
        // A conversa começou e ele ainda está no meio: vai para o canto.
        if (!recebendo && foraDoCanto && !pedido && !menosMovimento()) {
            foraDoCanto = false;
            andar(casa());
            return;
        }
        if (reserva._pronto) trocar();
    }

    function entrar() {
        presente = true;
        y = 0;
        elPalcoTodo.classList.add('is-presente');
        if (menosMovimento()) {
            x = casa();
            posicionar(0);
            trocar();
            liberar();
            return;
        }
        x = larguraTotal + 8;
        posicionar(0);
        andar(casa());
    }

    function comecar() {
        presente = ocupado = decidiu = foraDoCanto = false;
        ordem++;
        desenhado = null;
        ultimoPasseio = Date.now();
        ultimoQuadro = performance.now();
        silencio = 0;
        ultimoDesenho.video = null;
        if (fora) fora.postMessage({ op: 'acordado', sim: true });
        if (!fora && !ativo.src) ativo.load();   // no toque: libera este também para tocar depois
        if (!vAndar._cena) carregar(vAndar, 'andar');
        carregar(reserva, jaAbriu ? sortear(['alo', 'tchau', 'saudacao'], ultimaCena) : 'alo');
        jaAbriu = true;
        viver(ultimoQuadro);
        // "pensando" é a reação mais urgente: deixa baixado, menos para
        // quem pediu economia de dados.
        var o = ordem, rede = navigator.connection;
        setTimeout(function () {
            if (o === ordem && !(rede && rede.saveData) && window.fetch) {
                fetch(PASTA_VIDEOS + 'pensando.mp4?v=' + VERSAO_VIDEOS).then(function (r) { return r.blob(); }).catch(function () {});
            }
        }, 2500);
    }

    /* ---------------- O que o chat chama ---------------- */
    var robo = {
        iniciar: function () {
            elPalcoTodo = document.getElementById('fitbotCena');
            elRobo = document.getElementById('fitbotRobo');
            elPalco = document.getElementById('fitbotPalco');
            elSombra = document.getElementById('fitbotSombra');
            elBalao = document.getElementById('fitbotBalao');
            elTela = document.getElementById('fitbotTela');
            if (!elPalcoTodo || !elRobo || !elPalco || !elSombra || !elBalao || !elTela) {
                elPalcoTodo = null;
                return;
            }
            elRobo.addEventListener('click', aoTocar);
            elRobo.addEventListener('pointerdown', aoPegar);
            elRobo.addEventListener('pointermove', aoPuxar);
            elRobo.addEventListener('pointerup', aoSoltar);
            elRobo.addEventListener('pointercancel', aoSoltar);
            // O iPhone pausa os vídeos quando o app vai para segundo plano.
            document.addEventListener('visibilitychange', acordar);
            // O worker não é pausado junto com a página: sem isso ele seguiria
            // desenhando em segundo plano.
            document.addEventListener('visibilitychange', function () {
                if (!fora || !aberto) return;
                if (document.hidden && desenhado) desenhado.pause();
                fora.postMessage({ op: 'acordado', sim: !document.hidden });
            });
            window.addEventListener('resize', aoMudarTamanho);
            if (window.ResizeObserver) new ResizeObserver(aoMudarTamanho).observe(elRobo);
        },
        abrir: function () {
            if (!elPalcoTodo) return;
            if (desligado) return;
            if (aberto) robo.fechar();   // reabriu antes de terminar de fechar
            aberto = true;
            var o = ordem;
            // Só ao abrir o chat: quem nunca abre não paga por isso.
            escolherDesenho(function () { if (aberto && o === ordem) comecar(); });
        },
        // Recepção (chat sem conversa): fica no centro do palco. Ao começar a
        // conversa, vai para o canto.
        receber: function (sim) {
            if (recebendo && !sim) foraDoCanto = true;
            recebendo = !!sim;
            if (!aberto || !presente || !foraDoCanto) return;
            if (menosMovimento()) {
                foraDoCanto = false;
                medir();
                x = casa();
                posicionar(0);
            }
        },
        // O chat começou a fechar: sai correndo enquanto a janela some.
        sair: function () {
            if (!aberto) return;
            ordem++;
            ocupado = true;
            caminhada = arrasto = null;
            calar();
            if (presente) voar(larguraTotal + 8, 0, 300, 9, function () {});
        },
        fechar: function () {
            if (!elPalcoTodo) return;
            aberto = presente = false;
            // Sem isto, ao voltar da câmera o quadro já marcado rodava com os
            // vídeos soltos (vAndar nulo) e dava erro.
            cancelAnimationFrame(proximoQuadro);
            ordem++;
            ocupado = pensando = false;
            pedido = caminhada = voo = arrasto = null;
            toques = [];
            clearTimeout(digitandoTimeout);
            calar();
            elRobo.classList.remove('is-segurado');
            elPalco.classList.remove('is-atento');
            elPalcoTodo.classList.remove('is-presente');
            if (movimento) { movimento.onfinish = null; movimento.cancel(); movimento = null; }
            if (!ativo) return;
            esvaziar(ativo);
            esvaziar(reserva);
            // A caminhada continua carregada para a próxima vez.
            if (vAndar._pronto) voltarAoInicio(vAndar, function () {});
            else esvaziar(vAndar);
            if (fora) fora.postMessage({ op: 'acordado', sim: false });
        },
        // A câmera do celular vai abrir por cima do chat: além de parar, solta
        // os vídeos e a placa de vídeo, que ela pode precisar. "voltar" traz
        // o robô de novo.
        soltarTudo: function () {
            if (!aberto) return;
            robo.fechar();
            solto = true;
            encerrarFora();
            if (!pintor) return;
            [ativo, reserva, vAndar].forEach(function (v) {
                esvaziar(v);
                v.removeAttribute('src');
                v.load();
            });
            var gl = elTela.getContext('webgl');
            placa = gl && !gl.isContextLost() && gl.getExtension('WEBGL_lose_context');
            if (placa) placa.loseContext();
        },
        voltar: function () {
            if (aberto || !solto) return;
            solto = false;
            if (placa) placa.restoreContext();
            placa = null;
            robo.abrir();
        },
        digitando: function () {
            if (!aberto || pensando) return;
            elPalco.classList.add('is-atento');
            clearTimeout(digitandoTimeout);
            digitandoTimeout = setTimeout(function () { elPalco.classList.remove('is-atento'); }, 2500);
            if (Date.now() - ultimoDigitando > DIGITANDO_INTERVALO_MS) {
                ultimoDigitando = Date.now();
                if (!pedido) reagir('mao', true);
            }
        },
        pensar: function () {
            if (!aberto) return;
            pensando = true;
            calar();
            elPalco.classList.remove('is-atento');
            reagir('pensando');
        },
        responder: function (pergunta) {
            pensando = false;
            reagir(cenaDoAssunto(pergunta));
        },
        erro: function () {
            pensando = false;
            reagir('duvida');
        },
        // A espera acabou sem resposta (ex.: pedido de consentimento).
        parar: function () {
            pensando = false;
            reagir('saudacao', true);
        },
        cenaDoAssunto: cenaDoAssunto,
        // Para os testes (tests/ux/fitbot.py).
        estado: function () {
            return {
                desenho: fora ? 'fora' : pintor ? 'página' : null, parado: !aberto || !desenhado || desenhado.paused,
                presente: presente, ocupado: ocupado, x: x, y: y, minX: minX(), maxX: maxX(), total: larguraTotal, largura: largura,
                cena: !presente || !desenhado ? null : (desenhado === vAndar ? (caminhada ? 'andar' : 'parado') : ativo._cena),
            };
        },
    };

    window.FitBotRobo = robo;
})();

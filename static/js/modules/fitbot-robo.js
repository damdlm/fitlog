/* ============================================================
   FitBot · O robô do chat (vídeos, entrada/saída e reações)
   ============================================================
   O chat (fitbot-chat.js) avisa o que está acontecendo e o robô reage:
     abrir / sair / fechar        entra, sai pulando e para tudo
     digitando                    presta atenção em quem escreve
     pensar / responder / erro    acompanha a pergunta
   Tocar nele também vale. Sem nada acontecendo, sorteia um vídeo atrás
   do outro e, de vez em quando, sai e espia pela lateral.

   Todos os vídeos têm 8 s e começam e terminam na mesma posição. No fim
   de um vídeo a troca não aparece; no meio, ele mergulha para baixo do
   quadro e volta fazendo a cena nova.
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
        [/\b(dor|dores|doi|doendo|doeu|lesao|lesoes|lesion\w*|machuc\w*|fratur\w*|tontura|desmai\w*|hernia)\b/, ['mao']],
        [/\b(obrigad\w*|valeu|vlw|brigad\w*|agradec\w*)\b/, ['piscadinha', 'beijo']],
        [/\b(agacha\w*|leg press|afundo)\b/, ['Agachamento']],
        [/\b(terra|stiff)\b/, ['terra']],
        [/\b(arremesso|desenvolvimento|barra|supino)\b/, ['arremesso']],
        [/\b(biceps|triceps|rosca|muque|braco|bracos)\b/, ['fortao']],
        [/\b(agua|hidrat\w*|sede)\b/, ['agua']],
        [/\b(descans\w*|intervalo|cronometro|quanto tempo)\b/, ['pulso']],
        [/\b(recorde|consegui|bati)\b/, ['danca', 'fortao']],
        [/\b(danca\w*|musica)\b/, ['dancando', 'dancando2']],
        [/^(tchau|ate mais|ate logo|falou)\b/, ['tchau']],
        [/^(oi+|ola|opa|e ai|bom dia|boa tarde|boa noite)\b/, ['alo']],
        [/\b(ficha|treino de hoje|meu treino|planilha|series|repeticoes)\b/, ['prancheta']],
    ];
    var CENAS_RESPOSTA = ['saudacao', 'mao'];

    var FRASES_TOQUE = [
        'Opa, cuidado com o parafuso!', 'Bora treinar?', 'Isso conta como cardio?',
        'Faz cócegas no processador!', 'Mais uma série?', 'Tô aquecendo!',
        'Beep boop. Quer dizer: oi!', 'Manda a dúvida!',
    ];
    var FRASES_MUITO_TOQUE = ['Assim eu perco a conta das repetições!', 'Descansa esse dedo um minuto!'];
    var FRASE_PENSANDO = 'Só um instante, tô pensando…';

    var PASTA_VIDEOS = '/static/videos/fitbot/';
    // Ao trocar os arquivos, aumente a versão: o navegador guarda os vídeos
    // pelo endereço.
    var VERSAO_VIDEOS = '5';
    var FADE_MS = 300;                 // precisa bater com o CSS (.fitbot-avatar-frame video)
    var NOVA_TENTATIVA_MS = 8000;      // sem internet
    var ESPIAR_CHANCE = 0.25;          // ao fim de um vídeo, sem nada acontecendo
    var ESPIAR_INTERVALO_MS = 40000;
    var DIGITANDO_INTERVALO_MS = 25000;
    var FORA = 'translateX(115%)';

    var elQuadro, elPalco, elBalao, ativo, reserva;
    var aberto = false;
    var sessao = 0;          // muda ao abrir/fechar; o que ficou pendente da anterior é descartado
    var ocupado = false;     // no meio de uma troca
    var pensando = false;
    var pedido = null;       // cena pedida por uma reação
    var vigia = null;
    var movimento = null;
    var jaAbriu = false;
    var ultimaCena = null;
    var ultimaFalha = 0, ultimaEspiada = 0, ultimoDigitando = 0, irritadoAte = 0;
    var toques = [];
    var balaoTimeout = null, digitandoTimeout = null;

    function sortear(lista, evitar) {
        var opcoes = lista.filter(function (x) { return x !== evitar; });
        if (!opcoes.length) opcoes = lista;
        return opcoes[Math.floor(Math.random() * opcoes.length)];
    }

    function menosMovimento() {
        return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }

    /* ---------------- Movimento do robô dentro do quadro ---------------- */
    function mover(quadros, duracao, suavizacao, aoFim) {
        var fim = quadros[quadros.length - 1].transform;
        if (movimento) { movimento.onfinish = null; movimento.cancel(); movimento = null; }
        elPalco.style.transform = fim;
        if (menosMovimento() || !elPalco.animate) {
            if (aoFim) aoFim();
            return;
        }
        movimento = elPalco.animate(quadros, { duration: duracao, easing: suavizacao || 'ease-in-out' });
        movimento.onfinish = function () {
            movimento = null;
            if (aoFim) aoFim();
        };
    }

    // Três pulinhos, inclinando para o lado que anda.
    function pulinhos(de, ate, inclinacao) {
        var q = [], n = 6;
        for (var i = 0; i <= n; i++) {
            var x = de + (ate - de) * (i / n);
            var noAr = i % 2 === 1;
            q.push({
                transform: 'translate(' + x.toFixed(1) + '%,' + (noAr ? -7 : 0) + '%) rotate(' +
                    (i === n || i === 0 ? 0 : (noAr ? inclinacao : -inclinacao * 0.4)) + 'deg)',
                easing: noAr ? 'ease-in' : 'ease-out',
            });
        }
        q[n].transform = ate === 0 ? 'none' : 'translateX(' + ate + '%)';
        return q;
    }

    function entrar(aoFim) { mover(pulinhos(115, 0, -5), 1000, 'linear', aoFim); }

    function mergulhar(aoFim) {
        mover([{ transform: 'none' }, { transform: 'translateY(4%) scaleY(.94)', offset: 0.3 }, { transform: 'translateY(105%)' }],
            260, 'ease-in', aoFim);
    }

    function emergir(aoFim) {
        mover([{ transform: 'translateY(105%)' }, { transform: 'translateY(-5%)', offset: 0.65 }, { transform: 'none' }],
            380, 'ease-out', aoFim);
    }

    /* ---------------- Vídeos: um aparece, o outro carrega ---------------- */
    function aguardar(video, evento, limiteMs, continuar) {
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

    function tocar(video) {
        var p = video.play();
        if (p && p.catch) p.catch(function () {});
    }

    // Parado no primeiro quadro: sem isso o vídeo surge por um instante no
    // meio do movimento.
    function voltarAoInicio(video, continuar) {
        video.pause();
        if (video.currentTime < 0.02 && !video.seeking) {
            continuar();
            return;
        }
        aguardar(video, 'seeked', 600, continuar);
        try { video.currentTime = 0; } catch (e) { /* o limite de tempo segue */ }
    }

    // Baixa a cena e deixa pronta. Um pedido novo no mesmo vídeo cancela o
    // anterior; se falhar, tenta de novo depois (ver vigiar).
    function carregar(video, cena, aoPronto) {
        if (video._cena === cena && video._pronto) {
            if (aoPronto) aoPronto();
            return;
        }
        var ficha = video._ficha = (video._ficha || 0) + 1;
        video._cena = cena;
        video._pronto = false;

        function limpar() {
            video.removeEventListener('loadeddata', chegou);
            video.removeEventListener('error', falhou);
        }
        function falhou() {
            limpar();
            if (video._ficha !== ficha) return;
            video._cena = null;
            ultimaFalha = Date.now();
            pedido = null;
        }
        function chegou() {
            limpar();
            if (video._ficha !== ficha) return;
            function pronto() {
                if (video._ficha !== ficha) return;
                voltarAoInicio(video, function () {
                    if (video._ficha !== ficha) return;
                    video._pronto = true;
                    if (aoPronto) aoPronto();
                });
            }
            // Toca escondido só para o navegador já ter o primeiro quadro.
            var p = video.play();
            if (p && p.then) p.then(pronto, pronto); else pronto();
        }
        video.addEventListener('loadeddata', chegou);
        video.addEventListener('error', falhou);
        video.src = PASTA_VIDEOS + cena + '.mp4?v=' + VERSAO_VIDEOS;
        video.load();
    }

    function proximaCena() {
        return sortear(pensando ? CENAS_PENSANDO : CENAS, ultimaCena);
    }

    function preparar() {
        if (aberto && !ocupado && !pedido && !reserva._cena) carregar(reserva, proximaCena());
    }

    // Troca o vídeo que aparece. O novo surge por cima do antigo, que segue
    // opaco embaixo: assim o fundo não pisca. `seco`: sem esmaecer, para
    // quando o robô está fora do quadro.
    function mostrar(seco, aoAparecer, aoFim) {
        var novo = reserva, antigo = ativo, s = sessao;
        ocupado = true;
        voltarAoInicio(novo, function () {
            if (s !== sessao) return;
            aguardar(novo, 'playing', 400, function () {
                if (s !== sessao) return;
                elPalco.classList.toggle('sem-fade', !!seco);
                ativo = novo;
                reserva = antigo;
                ultimaCena = novo._cena;
                if (antigo.classList.contains('is-active')) {
                    antigo.classList.add('is-leaving');
                    antigo.classList.remove('is-active');
                }
                novo.classList.add('is-active');
                if (aoAparecer) aoAparecer();
                setTimeout(function () {
                    if (s !== sessao) return;
                    antigo.classList.remove('is-leaving');
                    antigo.pause();
                    antigo._cena = null;
                    antigo._pronto = false;
                    if (aoFim) aoFim(); else liberar();
                }, seco ? 60 : FADE_MS + 50);
            });
            tocar(novo);
        });
    }

    function liberar() {
        ocupado = false;
        if (pedido) atender(); else preparar();
    }

    /* ---------------- Reações ---------------- */
    // `calmo`: espera o vídeo atual terminar, sem mergulhar.
    function reagir(cena, calmo) {
        if (!aberto) return;
        pedido = { cena: cena, calmo: !!calmo || menosMovimento() };
        if (!ocupado) atender();
    }

    function atender() {
        var p = pedido, s = sessao;
        if (ativo._cena === p.cena && ativo.classList.contains('is-active') && ativo.currentTime < 4) {
            pedido = null;   // já está fazendo isso
            preparar();
            return;
        }
        carregar(reserva, p.cena, function () {
            if (s !== sessao || pedido !== p || ocupado) return;
            pedido = null;
            if (!ativo.classList.contains('is-active')) return;   // vigiar() faz a entrada
            var falta = ativo.duration - ativo.currentTime;
            if (p.calmo || !(falta > 0.4)) return;                // vigiar() troca no fim
            if (ativo.currentTime < 0.3) {
                mostrar(false);
            } else if (falta < 1.5) {
                ativo.playbackRate = 2;                            // está acabando: só apressa
            } else {
                ocupado = true;
                mergulhar(function () {
                    if (s !== sessao) return;
                    mostrar(true, null, function () { emergir(liberar); });
                });
            }
        });
    }

    function espiar() {
        var s = sessao;
        ocupado = true;
        ultimaEspiada = Date.now();
        mover(pulinhos(0, 115, 5), 900, 'linear', function () {
            if (s !== sessao) return;
            mostrar(true, null, function () {
                mover([
                    { transform: FORA }, { transform: FORA, offset: 0.3 },
                    { transform: 'translateX(52%) rotate(-9deg)', offset: 0.5 },
                    { transform: 'translateX(52%) rotate(-9deg)', offset: 0.78 },
                    { transform: FORA },
                ], 2300, 'ease-in-out', function () {
                    if (s !== sessao) return;
                    entrar(liberar);
                });
            });
        });
    }

    // Olha o andamento do vídeo e decide a troca. Pelo tempo do próprio
    // vídeo, e não por relógio: se ele engasgar, a troca espera.
    function vigiar() {
        if (!aberto || ocupado) return;
        if (!ativo.classList.contains('is-active')) {
            if (reserva._pronto) {
                mostrar(true, null, function () { entrar(liberar); });
            } else if (!reserva._cena && Date.now() - ultimaFalha > NOVA_TENTATIVA_MS) {
                carregar(reserva, 'alo');
            }
            return;
        }
        if (!reserva._cena) {
            if (Date.now() - ultimaFalha > NOVA_TENTATIVA_MS) preparar();
            return;
        }
        var falta = ativo.duration - ativo.currentTime;
        if (!reserva._pronto || !(falta <= FADE_MS / 1000 + 0.05)) return;
        var livre = !pensando && !pedido && !menosMovimento() && !elPalco.classList.contains('is-atento');
        if (livre && Date.now() - ultimaEspiada > ESPIAR_INTERVALO_MS && Math.random() < ESPIAR_CHANCE) espiar();
        else mostrar(false);
    }

    function falar(texto) {
        elBalao.textContent = texto;
        elBalao.classList.add('is-visible');
        clearTimeout(balaoTimeout);
        balaoTimeout = setTimeout(calar, 2800);
    }

    function calar() {
        clearTimeout(balaoTimeout);
        elBalao.classList.remove('is-visible');
    }

    function aoTocar() {
        if (!aberto) return;
        var agora = Date.now();
        if (agora < irritadoAte) return;
        if (!ocupado) {
            mover([{ transform: 'none' }, { transform: 'scale(1.06,.9) translateY(5%)', offset: 0.35 },
                { transform: 'scale(.97,1.05) translateY(-3%)', offset: 0.7 }, { transform: 'none' }], 300, 'ease-out');
        }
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

    /* ---------------- O que o chat chama ---------------- */
    var robo = {
        iniciar: function () {
            elQuadro = document.getElementById('fitbotRobo');
            elPalco = document.getElementById('fitbotPalco');
            elBalao = document.getElementById('fitbotBalao');
            ativo = document.getElementById('fitbotIdleVideoA');
            reserva = document.getElementById('fitbotIdleVideoB');
            if (!elQuadro || !elPalco || !elBalao || !ativo || !reserva) return;
            elQuadro.addEventListener('click', aoTocar);
        },
        abrir: function () {
            if (!elPalco || aberto) return;
            aberto = true;
            sessao++;
            ocupado = false;
            elPalco.style.transform = FORA;
            ultimaEspiada = Date.now();
            carregar(reserva, jaAbriu ? sortear(['alo', 'tchau', 'saudacao'], ultimaCena) : 'alo');
            jaAbriu = true;
            vigia = setInterval(vigiar, 80);
            // "pensando" é a reação mais urgente: deixa baixado, menos para
            // quem pediu economia de dados.
            var s = sessao, rede = navigator.connection;
            setTimeout(function () {
                if (s === sessao && !(rede && rede.saveData) && window.fetch) {
                    fetch(PASTA_VIDEOS + 'pensando.mp4?v=' + VERSAO_VIDEOS).then(function (r) { return r.blob(); }).catch(function () {});
                }
            }, 2500);
        },
        // O chat começou a fechar: sai pulando enquanto a janela some.
        sair: function () {
            if (!aberto) return;
            sessao++;
            ocupado = true;
            calar();
            mover([{ transform: 'none' }, { transform: 'translate(45%,-7%) rotate(6deg)', offset: 0.5 }, { transform: FORA }], 320, 'ease-in');
        },
        fechar: function () {
            aberto = false;
            sessao++;
            ocupado = pensando = false;
            pedido = null;
            toques = [];
            clearInterval(vigia);
            clearTimeout(digitandoTimeout);
            if (!elPalco) return;
            calar();
            elPalco.classList.remove('is-atento');
            [ativo, reserva].forEach(function (v) {
                v._ficha = (v._ficha || 0) + 1;
                v._cena = null;
                v._pronto = false;
                v.pause();
                v.classList.remove('is-active', 'is-leaving');
            });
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
    };

    window.FitBotRobo = robo;
})();

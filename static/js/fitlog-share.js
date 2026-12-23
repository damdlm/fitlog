/**
 * fitlog-share.js
 * ---------------------------------------------------------------
 * Imagens de compartilhar (1080x1920, formato de story) nos temas Light,
 * Tech e Rock (o carrossel abre no último tema usado; na primeira vez, no Light). O servidor monta a arte em HTML/CSS
 * (routes/compartilhar_routes.py + services/arte_compartilhar.py, modelo
 * templates/compartilhar/arte.html) e o próprio navegador desenha a imagem
 * (JPEG): a arte abre num quadro (iframe, isolado do CSS do site) e a SnapDOM
 * (static/vendor/snapdom, carregada dentro do quadro) captura.
 * O modal mostra um carrossel com uma prévia por tema (arrastar troca o
 * tema), o seletor de tema e baixar/compartilhar.
 *
 * Velocidade:
 * - o modal abre na hora, com o átomo de carregamento em cada slide;
 * - a prévia é a própria arte encolhida no slide (aparece em uma fração de
 *   segundo); o JPEG, que é o pesado, é desenhado por trás -- o do tema na tela
 *   logo, os outros só com o carrossel parado -- e baixar/compartilhar
 *   habilitam quando ele fica pronto;
 * - com a página parada, baixa antes os arquivos da arte (script, fontes, logo e
 *   fundo do tema salvo), listados em data-recursos/data-fundos da tag <script>
 *   (templates/compartilhar/_script.html). Não baixa com "economia de dados".
 *
 * Usado por: templates/calendar/calendario.html
 * (FitLogShare.compartilharCalendario) e templates/aluno/estatisticas.html
 * (compartilharEstatisticas, compartilharEvolucao, compartilharMapa,
 * compartilharCardio), templates/aluno/avaliacao_fisica.html
 * (compartilharAvaliacao, chamada por frontend/avaliacao3d/tela.js) e templates/register/registrar_treino.html
 * (resumo do treino salvo: FitLogShare.criarCarrossel(..., 'treino', ...), com
 * o modal de lá). As funções compartilhar* abrem o modal e devolvem uma
 * Promise já resolvida (o carregamento aparece no próprio modal).
 */
(function () {
    'use strict';

    // Ordem do carrossel. Abre no último tema usado no aparelho; na primeira
    // vez, no Light. A chave do Light continua 'claro' (arquivo do fundo e servidor).
    const TEMAS = [['claro', 'Light'], ['tech', 'Tech'], ['rock', 'Rock']];
    const CHAVE_TEMA = 'fitlog:share:tema';
    const FORMATO = { format: 'jpg', quality: 0.92, dpr: 1, scale: 1 };
    const TIPO_ARQUIVO = 'image/jpeg';
    const SCRIPT = document.currentScript;

    function temaSalvo() {
        try {
            const tema = window.localStorage.getItem(CHAVE_TEMA);
            if (TEMAS.some(t => t[0] === tema)) return tema;
        } catch (e) { /* sem storage */ }
        return TEMAS[0][0];   // primeira vez: Light
    }

    function salvarTema(tema) {
        try { window.localStorage.setItem(CHAVE_TEMA, tema); } catch (e) { /* sem storage */ }
    }

    // iPhone/iPad (todo navegador lá é WebKit) e Safari: a primeira captura
    // às vezes sai sem a fonte ou sem uma imagem -- desenha uma vez antes.
    const WEBKIT = /iPad|iPhone|iPod/.test(navigator.userAgent)
        || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
        || (/AppleWebKit/.test(navigator.userAgent) && !/Chrome|Chromium|Edg|OPR|Android/.test(navigator.userAgent));

    // Baixa antes (cache do navegador) os arquivos que a arte usa.
    function preCarregar() {
        if (!SCRIPT || !window.fetch) return;
        const conexao = navigator.connection || {};
        if (conexao.saveData || /(^|-)2g$/.test(conexao.effectiveType || '')) return;
        let fundos = {};
        try { fundos = JSON.parse(SCRIPT.dataset.fundos || '{}'); } catch (e) { /* sem fundos */ }
        const urls = (SCRIPT.dataset.recursos || '').split(' ').filter(Boolean);
        if (fundos[temaSalvo()]) urls.push(fundos[temaSalvo()]);
        urls.forEach(function (url) {
            fetch(url, { credentials: 'same-origin', priority: 'low' }).catch(function () { /* tenta de novo no uso */ });
        });
    }
    if (document.readyState === 'complete') setTimeout(preCarregar, 1500);
    else window.addEventListener('load', function () { setTimeout(preCarregar, 1500); });

    function aguardarImagens(doc) {
        return Promise.all(Array.prototype.map.call(doc.images, function (img) {
            if (img.complete) return img.decode ? img.decode().catch(function () {}) : null;
            return new Promise(function (ok) { img.onload = img.onerror = ok; });
        }));
    }

    function buscarHtml(tipo, dados, tema) {
        return fetch('/compartilhar/arte/' + encodeURIComponent(tipo) + '?tema=' + encodeURIComponent(tema), {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'Accept': 'text/html' },
            body: JSON.stringify(dados)
        }).then(function (resposta) {
            if (!resposta.ok) throw new Error('HTTP ' + resposta.status);
            return resposta.text();
        });
    }

    // Abre o HTML da arte no quadro (iframe 1080x1920, isolado do CSS do site)
    // e espera fontes e imagens: a partir daí ele já serve de prévia.
    function abrirNoQuadro(quadro, html) {
        return new Promise(function (ok, erro) {
            quadro.onload = ok;
            setTimeout(function () { erro(new Error('quadro não carregou')); }, 20000);
            quadro.srcdoc = html;
        }).then(async function () {
            const doc = quadro.contentDocument;
            await Promise.all([
                doc.fonts.load('800 60px "FL Inter"'), doc.fonts.load('400 30px "FL Inter"'), doc.fonts.load('400 30px "FL Mono"')
            ]).catch(function () {});
            await doc.fonts.ready;
            await aguardarImagens(doc);
        });
    }

    // Desenha a arte do quadro (já aberta) como JPEG -- a parte pesada (no
    // celular, 1 a 3 s com a tela parada), por isso só roda quando preciso.
    async function capturar(quadro) {
        const win = quadro.contentWindow;
        if (!win || !win.snapdom) throw new Error('SnapDOM indisponível');
        const arte = quadro.contentDocument.querySelector('.arte');
        const opcoes = { dpr: 1, scale: 1, embedFonts: true };
        if (WEBKIT) await (await win.snapdom(arte, opcoes)).toCanvas({ dpr: 1, scale: 1 });
        const blob = await (await win.snapdom(arte, opcoes)).toBlob(FORMATO);
        // data: (e não blob:) -- a CSP do site só libera data: em img-src
        const url = await new Promise(function (resolve, reject) {
            const leitor = new FileReader();
            leitor.onload = () => resolve(leitor.result);
            leitor.onerror = reject;
            leitor.readAsDataURL(blob);
        });
        return { blob: blob, url: url };
    }

    // ------------------------------------------------------------------
    // Carrossel de prévias: um slide por tema; arrastar troca o tema. Cada
    // slide mostra o átomo de carregamento (.fl-atom, de
    // static/css/page-transition.css) até a prévia aparecer.
    //
    // A prévia é a própria arte (HTML) num quadro encolhido -- aparece na
    // hora. O JPEG (baixar/compartilhar) é desenhado depois, por trás: o do
    // tema na tela logo que ele assenta; os dos outros só com o carrossel
    // parado, para não travar o arrastar.
    // ------------------------------------------------------------------
    const ATOMO = '<div class="fl-atom" aria-hidden="true"><div class="fl-dot-orbit"></div>' +
        '<div class="fl-dot-orbit"></div><div class="fl-dot-orbit"></div><div class="fl-dot-orbit"></div></div>';
    // Cada JPEG trava a tela por 1 a 2 s no celular: só começa com o
    // carrossel parado e sem dedo na tela.
    const ASSENTAR_MS = 700;      // tema na tela: espera isso sem mexer
    const OCIOSO_MS = 2500;       // outros temas: só depois disso sem mexer

    function injetarEstilo() {
        if (document.getElementById('fitlogShareEstilo')) return;
        const estilo = document.createElement('style');
        estilo.id = 'fitlogShareEstilo';
        estilo.textContent =
            '.fl-share-trilho { display: flex; overflow-x: auto; scroll-snap-type: x mandatory; scrollbar-width: none;' +
            ' overscroll-behavior-x: contain; -webkit-overflow-scrolling: touch; outline: none; }' +
            '.fl-share-trilho::-webkit-scrollbar { display: none; }' +
            '.fl-share-slide { flex: 0 0 100%; display: flex; justify-content: center; padding: 2px 0 10px;' +
            ' scroll-snap-align: center; scroll-snap-stop: always; }' +
            '.fl-share-quadro { position: relative; height: min(58vh, 560px); aspect-ratio: 9 / 16; border-radius: 14px;' +
            ' overflow: hidden; background: #1c1c1c; box-shadow: 0 10px 30px rgba(0,0,0,.4); }' +
            '.fl-share-quadro iframe { position: absolute; left: 0; top: 0; width: 1080px; height: 1920px; border: 0;' +
            ' transform: scale(var(--fl-share-escala, .26)); transform-origin: 0 0; pointer-events: none; visibility: hidden; }' +
            '.fl-share-slide.pronto iframe { visibility: visible; }' +
            '.fl-share-carregando { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; }' +
            '.fl-share-falha { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;' +
            ' margin: 0; padding: 24px; font-size: .85rem; color: #ffb3a8; text-align: center; cursor: pointer; background: #1c1c1c; }' +
            '.fl-share-pontos { display: flex; justify-content: center; gap: 7px; }' +
            '.fl-share-pontos i { width: 7px; height: 7px; border-radius: 50%; background: rgba(160,160,160,.45);' +
            ' transition: background .2s, transform .2s; }' +
            '.fl-share-pontos i.ativo { background: #F28C33; transform: scale(1.25); }' +
            '#fitlogShareTemas .fl-share-tema-ativo { background: #F28C33; border-color: #F28C33; color: #fff; }';
        document.head.appendChild(estilo);
    }

    /**
     * Monta o carrossel em `raiz` (elemento vazio, já visível na tela).
     * opcoes.aoMudar(tema, pronta): chamado quando o tema visível muda ou o
     * JPEG dele fica pronto (pronta = true), está sendo preparado (null) ou
     * falhou (false).
     * Devolve { tema(), irPara(tema), imagem() -> Promise<{ blob, url }>, pronta(), encerrar() }.
     */
    function criarCarrossel(raiz, tipo, dados, opcoes) {
        injetarEstilo();
        opcoes = opcoes || {};
        // previas: tema -> Promise do quadro aberto; cache/pendentes: JPEG por tema
        const estado = { tema: temaSalvo(), previas: {}, cache: {}, pendentes: {}, vivo: true };
        // Carrossel infinito: uma cópia do último tema antes do primeiro e do
        // primeiro depois do último. Ao parar numa cópia, pula (sem animação)
        // para o slide de verdade -- do último volta ao primeiro e vice-versa.
        // A cópia mostra a mesma prévia (mesmo HTML, sem nova chamada ao
        // servidor); o JPEG sai sempre do slide de verdade.
        const htmlSlide = (t, copia) =>
            '<div class="fl-share-slide" data-tema="' + t[0] + '"' + (copia ? ' data-copia="1" aria-hidden="true"' : '') +
                ' role="group" aria-label="Tema ' + t[1] + '">' +
                '<div class="fl-share-quadro">' +
                    '<iframe title="Prévia da imagem no tema ' + t[1] + '" tabindex="-1" aria-hidden="true"></iframe>' +
                    '<div class="fl-share-carregando" role="status" aria-label="Carregando a prévia">' + ATOMO + '</div>' +
                    '<p class="fl-share-falha" hidden>Não consegui gerar esse tema agora. Toque para tentar de novo.</p>' +
                '</div>' +
            '</div>';
        raiz.innerHTML =
            '<div class="fl-share-trilho" tabindex="0" aria-roledescription="carrossel" aria-label="Temas da imagem">' +
            htmlSlide(TEMAS[TEMAS.length - 1], true) + TEMAS.map(t => htmlSlide(t, false)).join('') + htmlSlide(TEMAS[0], true) +
            '</div>' +
            '<div class="fl-share-pontos" aria-hidden="true">' + TEMAS.map(() => '<i></i>').join('') + '</div>';
        const trilho = raiz.querySelector('.fl-share-trilho');
        const chaves = TEMAS.map(t => t[0]);
        // slide de verdade do tema; slides() inclui as cópias
        const slide = tema => raiz.querySelector('.fl-share-slide[data-tema="' + tema + '"]:not([data-copia])');
        const slides = tema => raiz.querySelectorAll('.fl-share-slide[data-tema="' + tema + '"]');
        // posição no trilho: 0 = cópia do último, 1..n = temas, n+1 = cópia do primeiro
        const temaNaPosicao = i => i <= 0 ? chaves[chaves.length - 1] : (i > chaves.length ? chaves[0] : chaves[i - 1]);
        let ultimoToque = 0;
        let tocando = false;      // dedo na tela (touchstart..touchend)
        let timerCaptura = null;

        function avisar(tema) {
            if (estado.vivo && tema === estado.tema && opcoes.aoMudar) {
                const falhou = slide(tema).dataset.falhou === '1';
                opcoes.aoMudar(tema, estado.cache[tema] ? true : (falhou ? false : null));
            }
        }

        function mostrar(tema, situacao) {
            slides(tema).forEach(function (s) {
                s.classList.toggle('pronto', situacao === 'pronta');
                s.dataset.falhou = situacao === 'falhou' ? '1' : '';
                s.querySelector('.fl-share-carregando').hidden = situacao !== 'carregando';
                s.querySelector('.fl-share-falha').hidden = situacao !== 'falhou';
            });
        }

        // Prévia: a arte aberta no quadro do slide.
        function previa(tema) {
            if (!estado.previas[tema]) {
                mostrar(tema, 'carregando');
                const quadro = slide(tema).querySelector('iframe');
                const copias = Array.from(slides(tema)).filter(s => s.dataset.copia).map(s => s.querySelector('iframe'));
                estado.previas[tema] = buscarHtml(tipo, dados, tema).then(function (html) {
                    // a cópia (carrossel infinito) carrega o mesmo HTML, sem esperar por ela
                    copias.forEach(function (q) { abrirNoQuadro(q, html).catch(function () {}); });
                    return abrirNoQuadro(quadro, html);
                }).then(function () {
                    mostrar(tema, 'pronta');
                    avisar(tema);
                    return quadro;
                }, function (falha) {
                    delete estado.previas[tema];
                    mostrar(tema, 'falhou');
                    avisar(tema);
                    throw falha;
                });
            }
            return estado.previas[tema];
        }

        // JPEG do tema (baixar/compartilhar): desenhado a partir da prévia.
        function gerar(tema) {
            if (estado.cache[tema]) return Promise.resolve(estado.cache[tema]);
            if (!estado.pendentes[tema]) {
                estado.pendentes[tema] = previa(tema).then(capturar).then(function (imagem) {
                    estado.cache[tema] = imagem;
                    delete estado.pendentes[tema];
                    avisar(tema);
                    return imagem;
                }, function (falha) {
                    delete estado.pendentes[tema];
                    mostrar(tema, 'falhou');
                    avisar(tema);
                    throw falha;
                });
            }
            return estado.pendentes[tema];
        }

        // Fila dos JPEGs: o do tema na tela assim que ele assenta; os outros
        // só com o carrossel parado (cada um trava a tela por um instante).
        // Tema que falhou fica de fora -- inclusive o da tela: tenta de novo
        // só no toque do aviso (sem isso, repetia a cada 0,7 s e, com o limite
        // de pedidos do servidor, mantinha o próprio bloqueio).
        const falhou = t => slide(t).dataset.falhou === '1';
        function agendarCapturas() {
            clearTimeout(timerCaptura);
            timerCaptura = setTimeout(function () {
                if (!estado.vivo) return;
                const parado = performance.now() - ultimoToque;
                if (tocando || parado < ASSENTAR_MS) return agendarCapturas();
                let proximo = (estado.cache[estado.tema] || falhou(estado.tema)) ? null : estado.tema;
                if (!proximo && parado >= OCIOSO_MS) proximo = chaves.find(t => !estado.cache[t] && !falhou(t));
                if (!proximo) {
                    if (chaves.some(t => !estado.cache[t] && !falhou(t))) agendarCapturas();
                    return;
                }
                gerar(proximo).catch(function () {}).then(agendarCapturas);
            }, ASSENTAR_MS);
        }

        function definir(tema) {
            if (tema !== estado.tema) salvarTema(tema);
            estado.tema = tema;
            raiz.querySelectorAll('.fl-share-pontos i').forEach((p, i) => p.classList.toggle('ativo', chaves[i] === tema));
            previa(tema).catch(function () {});
            avisar(tema);
            agendarCapturas();
        }

        // rolagem pedida por toque no tema: os botões não piscam nos temas do meio
        let rolandoAte = null;
        function irPara(tema, suave) {
            const i = chaves.indexOf(tema);
            if (i < 0) return;
            ultimoToque = performance.now();
            if (trilho.clientWidth) {
                rolandoAte = suave ? tema : null;
                trilho.scrollTo({ left: (i + 1) * trilho.clientWidth, behavior: suave ? 'smooth' : 'auto' });
            }
            definir(tema);
        }

        // O modal do Bootstrap só aparece depois da animação do fundo: até lá o
        // carrossel não tem largura e não dá para rolar até o tema salvo. Ao
        // ganhar (ou mudar de) largura -- inclusive girando o celular --, volta
        // para o slide do tema atual e ajusta a escala das prévias.
        let largura = 0;
        function posicionar() {
            const w = trilho.clientWidth;
            if (!w || w === largura) return;
            largura = w;
            const q = raiz.querySelector('.fl-share-quadro');
            if (q && q.clientWidth) raiz.style.setProperty('--fl-share-escala', String(q.clientWidth / 1080));
            trilho.scrollTo({ left: (chaves.indexOf(estado.tema) + 1) * w, behavior: 'auto' });
        }
        const observador = window.ResizeObserver ? new ResizeObserver(posicionar) : null;
        if (observador) observador.observe(trilho);
        else window.addEventListener('resize', posicionar);

        // Arrastando: o tema muda junto com o dedo (botões e bolinhas na hora,
        // a cada quadro); o pesado (JPEG) espera o carrossel assentar. Ao parar
        // numa cópia, pula para o slide de verdade.
        let espera = null;
        let quadroPendente = 0;
        // Pulo da cópia para o slide de verdade. No iPhone, mudar a rolagem na
        // mão com o encaixe (scroll-snap) ligado pode deixar o carrossel preso
        // no encaixe antigo -- o próximo arrastar "volta" em vez de avançar.
        // Desliga o encaixe, pula e religa no quadro seguinte.
        function pular(posicao) {
            trilho.style.scrollSnapType = 'none';
            trilho.scrollLeft = posicao * largura;
            void trilho.offsetWidth;
            requestAnimationFrame(function () { trilho.style.scrollSnapType = ''; });
        }
        function assentar() {
            // nunca com o dedo na tela nem com a rolagem ainda andando (embalo)
            if (tocando) return;
            rolandoAte = null;
            if (!largura || trilho.clientWidth !== largura) return;  // reposicionando (posicionar)
            const i = Math.round(trilho.scrollLeft / largura);
            if (Math.abs(trilho.scrollLeft - i * largura) > 2) return;  // ainda não encaixou
            if (i <= 0) pular(chaves.length);
            else if (i > chaves.length) pular(1);
            const tema = temaNaPosicao(i);
            if (tema !== estado.tema) definir(tema);
        }
        trilho.addEventListener('scroll', function () {
            ultimoToque = performance.now();
            if (!quadroPendente) {
                quadroPendente = requestAnimationFrame(function () {
                    quadroPendente = 0;
                    if (rolandoAte || !largura || trilho.clientWidth !== largura) return;
                    const tema = temaNaPosicao(Math.round(trilho.scrollLeft / largura));
                    if (tema !== estado.tema) definir(tema);
                });
            }
            clearTimeout(espera);
            espera = setTimeout(assentar, 150);
        }, { passive: true });
        // fim da rolagem: o navegador avisa quando oferece (scrollend); senão,
        // vale o tempo sem rolagem acima
        if ('onscrollend' in window) trilho.addEventListener('scrollend', function () { clearTimeout(espera); assentar(); });
        trilho.addEventListener('touchstart', function () { tocando = true; ultimoToque = performance.now(); }, { passive: true });
        function soltar() {
            tocando = false;
            ultimoToque = performance.now();
            clearTimeout(espera);
            espera = setTimeout(assentar, 150);
        }
        trilho.addEventListener('touchend', soltar, { passive: true });
        trilho.addEventListener('touchcancel', soltar, { passive: true });
        trilho.addEventListener('pointerdown', function () { ultimoToque = performance.now(); }, { passive: true });
        trilho.addEventListener('keydown', function (evento) {
            const passo = evento.key === 'ArrowRight' ? 1 : evento.key === 'ArrowLeft' ? -1 : 0;
            if (!passo || !largura) return;
            evento.preventDefault();
            // anda um slide (passando pela cópia nas pontas: o assentar pula para o de verdade)
            trilho.scrollTo({ left: (chaves.indexOf(estado.tema) + 1 + passo) * largura, behavior: 'smooth' });
        });
        raiz.addEventListener('click', function (evento) {
            const falha = evento.target.closest('.fl-share-falha');
            if (!falha) return;
            const tema = falha.closest('.fl-share-slide').dataset.tema;
            delete estado.previas[tema];
            gerar(tema).catch(function () {});
        });

        irPara(estado.tema, false);
        posicionar();
        // prévia do tema na tela primeiro; as dos outros logo depois (são leves)
        previa(estado.tema).catch(function () {}).then(function () {
            // (tema que acabou de falhar fica com o aviso: tenta de novo só no toque)
            chaves.forEach(function (t) { if (estado.vivo && !falhou(t)) previa(t).catch(function () {}); });
        });

        return {
            tema: () => estado.tema,
            irPara: tema => irPara(tema, true),
            imagem: () => gerar(estado.tema),
            pronta: () => estado.cache[estado.tema] || null,
            // Fechou: para tudo e descarta os quadros (5 prévias de 1080x1920
            // ficavam na memória até a página recarregar).
            encerrar: function () {
                estado.vivo = false;
                clearTimeout(timerCaptura);
                clearTimeout(espera);
                if (quadroPendente) cancelAnimationFrame(quadroPendente);
                if (observador) observador.disconnect();
                else window.removeEventListener('resize', posicionar);
                raiz.innerHTML = '';
            }
        };
    }

    // ------------------------------------------------------------------
    // Modal de compartilhar (estatísticas e calendário)
    // ------------------------------------------------------------------
    let modalEl = null;
    let atual = null;   // { carrossel, nomeArquivo }

    function garantirModal() {
        if (modalEl) return modalEl;
        const botoesTema = TEMAS.map(t =>
            '<button type="button" class="btn btn-sm rounded-pill px-3" data-tema="' + t[0] + '">' + t[1] + '</button>'
        ).join('');
        const div = document.createElement('div');
        div.className = 'modal fade';
        div.id = 'fitlogShareModal';
        div.tabIndex = -1;
        div.innerHTML =
            '<div class="modal-dialog modal-dialog-centered">' +
                '<div class="modal-content" style="border-radius:20px; overflow:hidden; border:none;">' +
                    '<div class="modal-header" style="background: linear-gradient(135deg, #F28C33 0%, #FFB366 100%); color:white; border:none;">' +
                        '<h5 class="modal-title"><i class="bi bi-share-fill me-2"></i>Compartilhar</h5>' +
                        '<button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal" aria-label="Fechar"></button>' +
                    '</div>' +
                    '<div class="modal-body text-center" style="background:#161616; padding:16px 0 8px;">' +
                        '<div class="d-flex justify-content-center gap-2 mb-3" id="fitlogShareTemas" role="group" aria-label="Tema da imagem">' + botoesTema + '</div>' +
                        '<div id="fitlogShareCarrossel"></div>' +
                    '</div>' +
                    '<div class="modal-footer justify-content-center" style="background:#161616; border:none; padding-bottom:24px;">' +
                        '<button type="button" class="btn btn-outline-light" id="fitlogShareBaixar"><i class="bi bi-download"></i> Baixar imagem</button>' +
                        '<button type="button" class="btn" id="fitlogShareNativo" style="display:none; background:#F28C33; color:white;"><i class="bi bi-share-fill"></i> Compartilhar</button>' +
                    '</div>' +
                '</div>' +
            '</div>';
        document.body.appendChild(div);
        div.querySelector('#fitlogShareTemas').addEventListener('click', function (evento) {
            const botao = evento.target.closest('[data-tema]');
            if (botao && atual) atual.carrossel.irPara(botao.dataset.tema);
        });
        div.querySelector('#fitlogShareBaixar').addEventListener('click', function () {
            const imagem = atual && atual.carrossel.pronta();
            if (!imagem) return;
            const a = document.createElement('a');
            a.href = imagem.url;
            a.download = atual.nomeArquivo;
            document.body.appendChild(a);
            a.click();
            a.remove();
        });
        div.querySelector('#fitlogShareNativo').addEventListener('click', function () {
            // o File fica pronto antes do toque (atualizarBotoes): o iOS
            // recusa o share fora do gesto do usuário
            if (!atual || !atual.arquivo) return;
            navigator.share({ files: [atual.arquivo], title: 'FitLog', text: 'Confira meu progresso no FitLog! @fitlog.vip' })
                .catch(function () { /* usuário cancelou, sem problema */ });
        });
        div.addEventListener('hidden.bs.modal', function () {
            if (atual) atual.carrossel.encerrar();
            atual = null;
        });
        modalEl = div;
        return div;
    }

    function marcarTema(tema) {
        modalEl.querySelectorAll('#fitlogShareTemas [data-tema]').forEach(function (botao) {
            const ativo = botao.dataset.tema === tema;
            botao.classList.toggle('fl-share-tema-ativo', ativo);
            botao.classList.toggle('btn-outline-light', !ativo);
            botao.setAttribute('aria-pressed', ativo ? 'true' : 'false');
        });
    }

    // pronta: true (imagem do tema na tela), null (gerando) ou false (falhou)
    function atualizarBotoes(tema, pronta) {
        marcarTema(tema);
        const baixar = modalEl.querySelector('#fitlogShareBaixar');
        const nativo = modalEl.querySelector('#fitlogShareNativo');
        const imagem = pronta && atual ? atual.carrossel.pronta() : null;
        baixar.disabled = !imagem;
        nativo.disabled = !imagem;
        if (!imagem) return;
        atual.arquivo = new File([imagem.blob], atual.nomeArquivo, { type: TIPO_ARQUIVO });
        nativo.style.display = navigator.canShare && navigator.canShare({ files: [atual.arquivo] }) ? 'inline-block' : 'none';
    }

    function abrir(tipo, dados, nomeArquivo) {
        const modal = garantirModal();
        if (atual) atual.carrossel.encerrar();
        atual = { nomeArquivo: nomeArquivo, arquivo: null };
        modal.querySelector('#fitlogShareNativo').style.display = 'none';
        if (window.bootstrap) bootstrap.Modal.getOrCreateInstance(modal).show();
        // o modal já está na tela (display: block): o carrossel mede a largura
        const pedido = atual;
        pedido.carrossel = criarCarrossel(modal.querySelector('#fitlogShareCarrossel'), tipo, dados, {
            aoMudar: function (tema, pronta) { if (atual === pedido) atualizarBotoes(tema, pronta); }
        });
        return Promise.resolve();
    }

    window.FitLogShare = {
        compartilharCalendario: d => abrir('calendario', d, 'meu-mes-fitlog.jpg'),
        compartilharEstatisticas: d => abrir('estatisticas', d, 'volume-por-musculo-fitlog.jpg'),
        compartilharEvolucao: d => abrir('evolucao', d, 'evolucao-do-volume-fitlog.jpg'),
        compartilharMapa: d => abrir('mapa', d, 'mapa-muscular-fitlog.jpg'),
        compartilharAvaliacao: d => abrir('avaliacao', d, 'minhas-medidas-fitlog.jpg'),
        compartilharCardio: d => abrir('cardio', d, 'cardio-da-semana-fitlog.jpg'),
        // Para telas com modal próprio (resumo do treino, registrar_treino.html):
        // o mesmo carrossel.
        TEMAS: TEMAS.map(t => ({ chave: t[0], nome: t[1] })),
        criarCarrossel: criarCarrossel
    };
})();
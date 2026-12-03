/**
 * fitlog-share.js
 * ---------------------------------------------------------------
 * Imagens de compartilhar (1080x1920, formato de story) nos temas Light,
 * Tech e Rock (o carrossel abre no último tema usado; na primeira vez, no Light). O servidor monta a arte em HTML/CSS
 * (routes/compartilhar_routes.py + services/arte_compartilhar.py, modelo
 * templates/compartilhar/arte.html) e o próprio navegador desenha a imagem
 * (JPEG): a arte abre num quadro invisível (iframe, isolado do CSS do site)
 * e a SnapDOM (static/vendor/snapdom, carregada dentro do quadro) captura.
 * O modal mostra um carrossel com uma prévia por tema (arrastar troca o
 * tema), o seletor de tema e baixar/compartilhar.
 *
 * Velocidade:
 * - o modal abre na hora; cada slide mostra o átomo de carregamento até a
 *   imagem dele ficar pronta;
 * - o tema visível é gerado primeiro e os outros em seguida (trocar é instantâneo);
 * - com a página parada, baixa antes os arquivos da arte (script, fontes, logo e
 *   fundo do tema salvo), listados em data-recursos/data-fundos da tag <script>
 *   (templates/compartilhar/_script.html). Não baixa com "economia de dados".
 *
 * Usado por: templates/calendar/calendario.html
 * (FitLogShare.compartilharCalendario) e templates/aluno/estatisticas.html
 * (compartilharEstatisticas, compartilharEvolucao, compartilharMapa,
 * compartilharCardio), e templates/register/registrar_treino.html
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

    // Desenha o HTML da arte num quadro invisível e devolve a imagem (Blob JPEG).
    function desenhar(html) {
        const quadro = document.createElement('iframe');
        quadro.setAttribute('aria-hidden', 'true');
        quadro.tabIndex = -1;
        quadro.style.cssText = 'position:fixed; left:-12000px; top:0; width:1080px; height:1920px; border:0; pointer-events:none;';
        const carregou = new Promise(function (ok, erro) {
            quadro.onload = ok;
            setTimeout(function () { erro(new Error('quadro não carregou')); }, 20000);
        });
        quadro.srcdoc = html;
        document.body.appendChild(quadro);
        return carregou.then(async function () {
            const win = quadro.contentWindow;
            const doc = quadro.contentDocument;
            if (!win.snapdom) throw new Error('SnapDOM indisponível');
            await Promise.all([
                doc.fonts.load('800 60px "FL Inter"'), doc.fonts.load('400 30px "FL Inter"'), doc.fonts.load('400 30px "FL Mono"')
            ]).catch(function () {});
            await doc.fonts.ready;
            await aguardarImagens(doc);
            const arte = doc.querySelector('.arte');
            const opcoes = { dpr: 1, scale: 1, embedFonts: true };
            if (WEBKIT) await (await win.snapdom(arte, opcoes)).toCanvas({ dpr: 1, scale: 1 });
            const captura = await win.snapdom(arte, opcoes);
            return captura.toBlob(FORMATO);
        }).finally(function () {
            quadro.remove();
        });
    }

    function buscarImagem(tipo, dados, tema) {
        return fetch('/compartilhar/arte/' + encodeURIComponent(tipo) + '?tema=' + encodeURIComponent(tema), {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'Accept': 'text/html' },
            body: JSON.stringify(dados)
        }).then(function (resposta) {
            if (!resposta.ok) throw new Error('HTTP ' + resposta.status);
            return resposta.text();
        }).then(desenhar).then(function (blob) {
            // data: (e não blob:) -- a CSP do site só libera data: em img-src
            return new Promise(function (resolve, reject) {
                const leitor = new FileReader();
                leitor.onload = () => resolve({ blob: blob, url: leitor.result });
                leitor.onerror = reject;
                leitor.readAsDataURL(blob);
            });
        });
    }

    // ------------------------------------------------------------------
    // Carrossel de prévias: um slide por tema. Arrastar para o lado troca o
    // tema; cada slide mostra o átomo de carregamento (.fl-atom, de
    // static/css/page-transition.css) até a imagem dele ficar pronta. O tema
    // visível é gerado primeiro e os outros em seguida, um por vez.
    // ------------------------------------------------------------------
    const ATOMO = '<div class="fl-atom" aria-hidden="true"><div class="fl-dot-orbit"></div>' +
        '<div class="fl-dot-orbit"></div><div class="fl-dot-orbit"></div><div class="fl-dot-orbit"></div></div>';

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
            '.fl-share-quadro img { display: block; width: 100%; height: 100%; object-fit: cover; }' +
            '.fl-share-carregando { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; }' +
            '.fl-share-falha { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;' +
            ' margin: 0; padding: 24px; font-size: .85rem; color: #ffb3a8; text-align: center; cursor: pointer; }' +
            '.fl-share-pontos { display: flex; justify-content: center; gap: 7px; }' +
            '.fl-share-pontos i { width: 7px; height: 7px; border-radius: 50%; background: rgba(160,160,160,.45);' +
            ' transition: background .2s, transform .2s; }' +
            '.fl-share-pontos i.ativo { background: #F28C33; transform: scale(1.25); }';
        document.head.appendChild(estilo);
    }

    /**
     * Monta o carrossel em `raiz` (elemento vazio, já visível na tela).
     * opcoes.aoMudar(tema, pronta): chamado quando o tema visível muda ou a
     * imagem dele fica pronta (pronta = true) ou falha (pronta = false).
     * Devolve { tema(), irPara(tema), imagem() -> Promise<{ blob, url }>, encerrar() }.
     */
    function criarCarrossel(raiz, tipo, dados, opcoes) {
        injetarEstilo();
        opcoes = opcoes || {};
        const estado = { tema: temaSalvo(), cache: {}, pendentes: {}, vivo: true };
        raiz.innerHTML =
            '<div class="fl-share-trilho" tabindex="0" aria-roledescription="carrossel" aria-label="Temas da imagem">' +
            TEMAS.map(t =>
                '<div class="fl-share-slide" data-tema="' + t[0] + '" role="group" aria-label="Tema ' + t[1] + '">' +
                    '<div class="fl-share-quadro">' +
                        '<img alt="Prévia da imagem no tema ' + t[1] + '" hidden>' +
                        '<div class="fl-share-carregando" role="status" aria-label="Gerando a imagem">' + ATOMO + '</div>' +
                        '<p class="fl-share-falha" hidden>Não consegui gerar esse tema agora. Toque para tentar de novo.</p>' +
                    '</div>' +
                '</div>').join('') +
            '</div>' +
            '<div class="fl-share-pontos" aria-hidden="true">' + TEMAS.map(() => '<i></i>').join('') + '</div>';
        const trilho = raiz.querySelector('.fl-share-trilho');
        const chaves = TEMAS.map(t => t[0]);
        const slide = tema => raiz.querySelector('.fl-share-slide[data-tema="' + tema + '"]');

        function avisar(tema) {
            if (estado.vivo && tema === estado.tema && opcoes.aoMudar) {
                opcoes.aoMudar(tema, estado.cache[tema] ? true : (estado.pendentes[tema] ? null : false));
            }
        }

        function mostrar(tema, situacao) {
            const s = slide(tema);
            s.querySelector('.fl-share-carregando').hidden = situacao !== 'gerando';
            s.querySelector('.fl-share-falha').hidden = situacao !== 'falhou';
            const img = s.querySelector('img');
            if (situacao === 'pronta') {
                img.src = estado.cache[tema].url;
                img.hidden = false;
            }
        }

        function gerar(tema) {
            if (estado.cache[tema]) return Promise.resolve(estado.cache[tema]);
            if (!estado.pendentes[tema]) {
                mostrar(tema, 'gerando');
                estado.pendentes[tema] = buscarImagem(tipo, dados, tema).then(function (imagem) {
                    estado.cache[tema] = imagem;
                    delete estado.pendentes[tema];
                    mostrar(tema, 'pronta');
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

        // Os outros temas, um por vez, depois do que está na tela.
        function gerarRestantes() {
            chaves.filter(t => !estado.cache[t]).reduce(function (fila, tema) {
                return fila.then(function () {
                    if (!estado.vivo) return null;
                    return gerar(tema).catch(function () { /* tenta de novo ao tocar no slide */ });
                });
            }, Promise.resolve());
        }

        function definir(tema) {
            if (tema !== estado.tema) salvarTema(tema);
            estado.tema = tema;
            raiz.querySelectorAll('.fl-share-pontos i').forEach((p, i) => p.classList.toggle('ativo', chaves[i] === tema));
            if (!estado.cache[tema] && !estado.pendentes[tema]) gerar(tema).catch(function () {});
            avisar(tema);
        }

        function irPara(tema, suave) {
            const i = chaves.indexOf(tema);
            if (i < 0) return;
            if (trilho.clientWidth) trilho.scrollTo({ left: i * trilho.clientWidth, behavior: suave ? 'smooth' : 'auto' });
            definir(tema);
        }

        // O modal do Bootstrap só aparece depois da animação do fundo: até lá o
        // carrossel não tem largura e não dá para rolar até o tema salvo. Ao
        // ganhar (ou mudar de) largura -- inclusive girando o celular --, volta
        // para o slide do tema atual.
        let largura = 0;
        function posicionar() {
            const w = trilho.clientWidth;
            if (!w || w === largura) return;
            largura = w;
            trilho.scrollTo({ left: chaves.indexOf(estado.tema) * w, behavior: 'auto' });
        }
        if (window.ResizeObserver) new ResizeObserver(posicionar).observe(trilho);
        else window.addEventListener('resize', posicionar);

        // arrastou: o slide mais visível vira o tema
        let espera = null;
        trilho.addEventListener('scroll', function () {
            clearTimeout(espera);
            espera = setTimeout(function () {
                if (trilho.clientWidth !== largura) return;  // reposicionando (posicionar)
                const i = Math.round(trilho.scrollLeft / Math.max(1, trilho.clientWidth));
                const tema = chaves[Math.min(chaves.length - 1, Math.max(0, i))];
                if (tema !== estado.tema) definir(tema);
            }, 90);
        }, { passive: true });
        trilho.addEventListener('keydown', function (evento) {
            const passo = evento.key === 'ArrowRight' ? 1 : evento.key === 'ArrowLeft' ? -1 : 0;
            const i = chaves.indexOf(estado.tema) + passo;
            if (passo && i >= 0 && i < chaves.length) { evento.preventDefault(); irPara(chaves[i], true); }
        });
        raiz.addEventListener('click', function (evento) {
            const falha = evento.target.closest('.fl-share-falha');
            if (falha) gerar(falha.closest('.fl-share-slide').dataset.tema).catch(function () {});
        });

        irPara(estado.tema, false);
        posicionar();
        gerar(estado.tema).then(gerarRestantes, gerarRestantes);

        return {
            tema: () => estado.tema,
            irPara: tema => irPara(tema, true),
            imagem: () => gerar(estado.tema),
            pronta: () => estado.cache[estado.tema] || null,
            encerrar: function () { estado.vivo = false; }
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
            botao.classList.toggle('btn-warning', ativo);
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
        compartilharCardio: d => abrir('cardio', d, 'cardio-da-semana-fitlog.jpg'),
        // Para telas com modal próprio (resumo do treino, registrar_treino.html):
        // o mesmo carrossel.
        TEMAS: TEMAS.map(t => ({ chave: t[0], nome: t[1] })),
        criarCarrossel: criarCarrossel,
        gerarImagem: (tipo, dados, tema) => buscarImagem(tipo, dados, tema)  // Promise<{ blob, url (data:) }>
    };
})();
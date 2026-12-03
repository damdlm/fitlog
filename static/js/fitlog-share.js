/**
 * fitlog-share.js
 * ---------------------------------------------------------------
 * Imagens de compartilhar (1080x1920, formato de story) nos temas Rock,
 * Tech e Light. O servidor monta a arte em HTML/CSS
 * (routes/compartilhar_routes.py + services/arte_compartilhar.py, modelo
 * templates/compartilhar/arte.html) e o próprio navegador desenha a imagem
 * (JPEG): a arte abre num quadro invisível (iframe, isolado do CSS do site)
 * e a SnapDOM (static/vendor/snapdom, carregada dentro do quadro) captura.
 * O modal mostra a prévia, o seletor de tema e baixar/compartilhar.
 *
 * Velocidade:
 * - o modal abre na hora, com "carregando", e a prévia entra quando fica pronta;
 * - depois do primeiro tema, os outros são gerados por trás (trocar é instantâneo);
 * - com a página parada, baixa antes os arquivos da arte (script, fontes, logo e
 *   fundo do tema salvo), listados em data-recursos/data-fundos da tag <script>
 *   (templates/compartilhar/_script.html). Não baixa com "economia de dados".
 *
 * Usado por: templates/calendar/calendario.html
 * (FitLogShare.compartilharCalendario) e templates/aluno/estatisticas.html
 * (compartilharEstatisticas, compartilharEvolucao, compartilharMapa,
 * compartilharCardio), e templates/register/registrar_treino.html
 * (resumo do treino salvo: FitLogShare.gerarImagem('treino', ...), com o modal
 * de lá). Cada função devolve uma Promise: resolve quando a
 * prévia abre e rejeita se a imagem não pôde ser gerada (o modal fecha e a
 * tela avisa).
 */
(function () {
    'use strict';

    // a chave 'claro' continua igual (tema salvo no aparelho, arquivo do fundo, servidor)
    const TEMAS = [['rock', 'Rock'], ['tech', 'Tech'], ['claro', 'Light']];
    const CHAVE_TEMA = 'fitlog:share:tema';
    const FORMATO = { format: 'jpg', quality: 0.92, dpr: 1, scale: 1 };
    const TIPO_ARQUIVO = 'image/jpeg';
    // retângulo escuro 9:16 enquanto a primeira prévia não chega (data: -- a CSP libera)
    const VAZIO = 'data:image/svg+xml,' + encodeURIComponent(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1920"><rect width="1080" height="1920" fill="#222"/></svg>');
    const SCRIPT = document.currentScript;
    let modalEl = null;
    // { tipo, dados, nomeArquivo, tema, cache: { tema: { blob, url (data:) } }, pendentes: { tema: Promise } }
    let atual = null;

    function temaSalvo() {
        try {
            const tema = window.localStorage.getItem(CHAVE_TEMA);
            if (TEMAS.some(t => t[0] === tema)) return tema;
        } catch (e) { /* sem storage */ }
        return TEMAS[0][0];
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

    // Imagem do tema para o pedido aberto: do cache, da geração em andamento ou nova.
    function gerar(pedido, tema) {
        if (pedido.cache[tema]) return Promise.resolve(pedido.cache[tema]);
        if (!pedido.pendentes[tema]) {
            pedido.pendentes[tema] = buscarImagem(pedido.tipo, pedido.dados, tema).then(function (imagem) {
                pedido.cache[tema] = imagem;
                return imagem;
            }).finally(function () {
                delete pedido.pendentes[tema];
            });
        }
        return pedido.pendentes[tema];
    }

    // Depois do primeiro tema, gera os outros um por vez (para se o modal fechar).
    function gerarRestantes(pedido) {
        TEMAS.map(t => t[0]).filter(t => !pedido.cache[t]).reduce(function (fila, tema) {
            return fila.then(function () {
                if (pedido !== atual) return null;
                return gerar(pedido, tema).catch(function () { /* tenta de novo ao tocar no tema */ });
            });
        }, Promise.resolve());
    }

    function liberar() {
        atual = null;
    }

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
                    '<div class="modal-body text-center" style="background:#161616; padding:16px 20px 12px;">' +
                        '<div class="d-flex justify-content-center gap-2 mb-3" id="fitlogShareTemas" role="group" aria-label="Tema da imagem">' + botoesTema + '</div>' +
                        '<div style="position:relative; display:inline-block; max-width:100%;">' +
                            '<img id="fitlogSharePreview" src="" alt="Prévia da imagem" style="display:block; max-width:100%; max-height:62vh; border-radius:14px; box-shadow:0 10px 30px rgba(0,0,0,0.4);">' +
                            '<div id="fitlogShareCarregando" hidden style="position:absolute; inset:0; display:flex; align-items:center; justify-content:center; background:rgba(0,0,0,.45); border-radius:14px;">' +
                                '<span class="spinner-border text-light" role="status"><span class="visually-hidden">Gerando...</span></span>' +
                            '</div>' +
                        '</div>' +
                        '<p id="fitlogShareErro" class="small mt-2 mb-0" style="color:#ffb3a8;" hidden>Não consegui gerar esse tema agora. Tenta de novo.</p>' +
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
            if (botao && atual) trocarTema(botao.dataset.tema);
        });
        div.addEventListener('hidden.bs.modal', liberar);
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

    // Sem imagem pronta: esconde baixar/compartilhar e mostra o carregando.
    function aguardando(sim) {
        modalEl.querySelector('#fitlogShareCarregando').hidden = !sim;
        modalEl.querySelector('#fitlogShareBaixar').disabled = sim;
        modalEl.querySelector('#fitlogShareNativo').disabled = sim;
    }

    function exibir(tema) {
        const imagem = atual.cache[tema];
        atual.tema = tema;
        marcarTema(tema);
        aguardando(false);
        modalEl.querySelector('#fitlogSharePreview').src = imagem.url;

        modalEl.querySelector('#fitlogShareBaixar').onclick = function () {
            const a = document.createElement('a');
            a.href = imagem.url;
            a.download = atual.nomeArquivo;
            document.body.appendChild(a);
            a.click();
            a.remove();
        };

        // Web Share com arquivo (celular): o File fica pronto antes do toque,
        // senão o iOS recusa o share fora do gesto do usuário.
        const btnNativo = modalEl.querySelector('#fitlogShareNativo');
        const arquivo = new File([imagem.blob], atual.nomeArquivo, { type: TIPO_ARQUIVO });
        if (navigator.canShare && navigator.canShare({ files: [arquivo] })) {
            btnNativo.style.display = 'inline-block';
            btnNativo.onclick = function () {
                navigator.share({
                    files: [arquivo],
                    title: 'FitLog',
                    text: 'Confira meu progresso no FitLog! @fitlog.vip'
                }).catch(function () { /* usuário cancelou, sem problema */ });
            };
        } else {
            btnNativo.style.display = 'none';
        }
    }

    function trocarTema(tema) {
        salvarTema(tema);
        const erro = modalEl.querySelector('#fitlogShareErro');
        erro.hidden = true;
        const pedido = atual;
        pedido.escolhido = tema;
        if (pedido.cache[tema]) { exibir(tema); return; }
        marcarTema(tema);
        aguardando(true);
        gerar(pedido, tema)
            .then(function () {
                // só mostra se ainda é o tema escolhido (o aluno pode ter tocado em outro)
                if (pedido === atual && pedido.escolhido === tema) exibir(tema);
            })
            .catch(function () {
                if (pedido !== atual || pedido.escolhido !== tema) return;
                erro.hidden = false;
                if (pedido.cache[pedido.tema]) exibir(pedido.tema);
                else aguardando(false);
            });
    }

    function abrir(tipo, dados, nomeArquivo) {
        const tema = temaSalvo();
        liberar();
        const pedido = { tipo: tipo, dados: dados, nomeArquivo: nomeArquivo, tema: tema, escolhido: tema, cache: {}, pendentes: {} };
        atual = pedido;
        const modal = garantirModal();
        modal.querySelector('#fitlogShareErro').hidden = true;
        modal.querySelector('#fitlogSharePreview').src = VAZIO;
        modal.querySelector('#fitlogShareNativo').style.display = 'none';
        marcarTema(tema);
        aguardando(true);
        const instancia = window.bootstrap ? bootstrap.Modal.getOrCreateInstance(modal) : null;
        if (instancia) instancia.show();
        return gerar(pedido, tema).then(function () {
            if (pedido !== atual) return; // fechou antes de ficar pronta
            if (pedido.escolhido === tema) exibir(tema);
            gerarRestantes(pedido);
        }, function (falha) {
            if (pedido === atual) {
                liberar();
                if (instancia) instancia.hide();
            }
            throw falha;
        });
    }

    window.FitLogShare = {
        compartilharCalendario: d => abrir('calendario', d, 'meu-mes-fitlog.jpg'),
        compartilharEstatisticas: d => abrir('estatisticas', d, 'volume-por-musculo-fitlog.jpg'),
        compartilharEvolucao: d => abrir('evolucao', d, 'evolucao-do-volume-fitlog.jpg'),
        compartilharMapa: d => abrir('mapa', d, 'mapa-muscular-fitlog.jpg'),
        compartilharCardio: d => abrir('cardio', d, 'cardio-da-semana-fitlog.jpg'),
        // Para telas com modal próprio (resumo do treino, registrar_treino.html):
        // mesma arte e mesmo tema salvo, sem o modal daqui.
        TEMAS: TEMAS.map(t => ({ chave: t[0], nome: t[1] })),
        temaSalvo: temaSalvo,
        salvarTema: salvarTema,
        gerarImagem: (tipo, dados, tema) => buscarImagem(tipo, dados, tema)  // Promise<{ blob, url (data:) }>
    };
})();

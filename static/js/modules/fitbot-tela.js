/* ============================================================
   FitBot · O desenho do robô
   ============================================================
   Este arquivo roda em dois lugares:
     na página     só oferece o pintor (FitBotTela.criarPintor), usado quando
                   o aparelho não aceita o jeito de baixo;
     num worker    um processo à parte que baixa, decodifica e desenha os
                   vídeos sem passar pela página. Se o desenho prender, quem
                   fica parado é o robô: o chat continua respondendo.

   Quem manda é o fitbot-robo.js, por mensagens. Cada vídeo é um "canal":
     { op: 'conferir' }                    o aparelho aceita? -> { pode }
     { op: 'tela', tela }                  entrega o canvas
     { op: 'carregar', id, ficha, url, loop }   -> { id, ficha, pronto, duracao } ou { falha }
     { op: 'tocar' | 'pausar' | 'inicio' | 'esvaziar' | 'mostrar', id, ritmo }
     { op: 'acordado', sim }               chat aberto: manda notícias
   E, com o chat aberto, avisa a cada 200 ms { vivo, canais: {id: {n, t, fim}} },
   em que n é quantas ordens o canal já recebeu (notícia velha é ignorada).
   ============================================================ */
(function () {
    'use strict';

    // Cada quadro traz a cor em cima e a transparência embaixo: junta as duas.
    function criarPintor(tela) {
        var gl = tela.getContext('webgl', { alpha: true, premultipliedAlpha: true, antialias: false });
        if (!gl) return null;
        function parte(tipo, fonte) {
            var s = gl.createShader(tipo);
            gl.shaderSource(s, fonte);
            gl.compileShader(s);
            return s;
        }
        function montar() {
            var p = gl.createProgram();
            gl.attachShader(p, parte(gl.VERTEX_SHADER,
                'attribute vec2 a;varying vec2 v;void main(){v=vec2(a.x*.5+.5,.5-a.y*.5);gl_Position=vec4(a,0.,1.);}'));
            gl.attachShader(p, parte(gl.FRAGMENT_SHADER,
                'precision mediump float;uniform sampler2D t;varying vec2 v;void main(){' +
                'vec3 c=texture2D(t,vec2(v.x,v.y*.498)).rgb;' +
                'float m=smoothstep(.08,.92,texture2D(t,vec2(v.x,.502+v.y*.498)).r)*smoothstep(0.,.04,v.x)*smoothstep(0.,.04,1.-v.x);gl_FragColor=vec4(c*m,m);}'));
            gl.linkProgram(p);
            if (!gl.getProgramParameter(p, gl.LINK_STATUS)) return false;
            gl.useProgram(p);
            gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
            gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
            var a = gl.getAttribLocation(p, 'a');
            gl.enableVertexAttribArray(a);
            gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
            gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
            [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
                [gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR]].forEach(function (c) {
                gl.texParameteri(gl.TEXTURE_2D, c[0], c[1]);
            });
            return true;
        }
        if (!montar()) return null;
        // O celular pode tomar a placa de vídeo de volta com o app em segundo plano.
        tela.addEventListener('webglcontextlost', function (e) { e.preventDefault(); });
        tela.addEventListener('webglcontextrestored', montar);
        return function (imagem) {
            if (gl.isContextLost()) return;
            gl.viewport(0, 0, tela.width, tela.height);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, imagem);
            gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        };
    }

    if (typeof document !== 'undefined') {
        window.FitBotTela = { criarPintor: criarPintor, url: document.currentScript.src };
        return;
    }

    /* ---------------- Daqui para baixo, só no worker ---------------- */
    var CODEC = 'avc1.64001f';       // H.264 High 3.1: o formato dos vídeos do robô
    var FILA = 6;                    // quadros decodificados com antecedência
    var MUDO_MAX_S = 4;              // decodificador sem devolver nada
    var pintar = null, canais = {}, mostrando = null;
    var acordado = false, relogio = null, ultimaBatida = 0, ultimaNoticia = 0;

    // Lê o índice do MP4 (uma faixa de vídeo): onde está cada quadro e quando aparece.
    function lerMp4(buf) {
        var d = new DataView(buf), t = {};
        function nome(p) { return String.fromCharCode(d.getUint8(p), d.getUint8(p + 1), d.getUint8(p + 2), d.getUint8(p + 3)); }
        (function andar(p, fim) {
            while (p + 8 <= fim) {
                var tam = d.getUint32(p) || fim - p, tipo = nome(p + 4);
                if (tam < 8) throw new Error('vídeo corrompido');
                if (/^(moov|trak|mdia|minf|stbl)$/.test(tipo)) andar(p + 8, p + tam);
                else t[tipo] = p + 8;
                if (tipo === 'stsd') andar(p + 16 + 86, p + tam);
                p += tam;
            }
        })(0, buf.byteLength);
        function u(p) { return d.getUint32(p); }
        ['stsz', 'stsc', 'stco', 'stts', 'mdhd', 'avcC'].forEach(function (nome) {
            if (!t[nome]) throw new Error('não é um vídeo do robô');
        });
        // Quantos itens a tabela tem; arquivo estragado não vira contagem sem fim.
        function itens(p, tamanho) {
            var total = p ? u(p + 4) : 0;
            if (p + 8 + total * tamanho > buf.byteLength) throw new Error('vídeo corrompido');
            return total;
        }
        var n = u(t.stsz + 8), fixo = u(t.stsz + 4), i, k;
        if (n > 10000) throw new Error('vídeo corrompido');
        var chaves = {}, atrasos = [], blocos = [], quadros = [];
        for (i = itens(t.stss, 4) - 1; i >= 0; i--) chaves[u(t.stss + 8 + i * 4) - 1] = true;
        var nAtrasos = itens(t.ctts, 8), nBlocos = itens(t.stsc, 12), nPedacos = itens(t.stco, 4);
        for (i = 0; i < nAtrasos; i++) {
            for (k = u(t.ctts + 8 + i * 8); k > 0 && atrasos.length < n; k--) atrasos.push(d.getInt32(t.ctts + 12 + i * 8));
        }
        for (i = 0; i < nBlocos; i++) blocos.push([u(t.stsc + 8 + i * 12), u(t.stsc + 12 + i * 12)]);
        var escala = u(t.mdhd + 12), passo = u(t.stts + 12), q = 0;
        for (i = 0; i < nPedacos && q < n; i++) {
            var pos = u(t.stco + 8 + i * 4), por = 1;
            blocos.forEach(function (b) { if (i + 1 >= b[0]) por = b[1]; });
            for (k = 0; k < por && q < n; k++, q++) {
                var tam = fixo || u(t.stsz + 12 + q * 4);
                quadros.push({ pos: pos, tam: tam, chave: !t.stss || !!chaves[q], t: (q * passo + (atrasos[q] || 0)) / escala });
                pos += tam;
            }
        }
        if (!quadros.length || pos > buf.byteLength) throw new Error('vídeo incompleto');
        var inicio = Math.min.apply(null, quadros.map(function (x) { return x.t; }));
        quadros.forEach(function (x) { x.t -= inicio; });
        return { buf: buf, quadros: quadros, duracao: n * passo / escala, descricao: buf.slice(t.avcC, t.avcC - 8 + u(t.avcC - 8)) };
    }

    function criarCanal(id) {
        return { id: id, n: 0, ficha: 0, video: null, dec: null, fila: [], proximo: 0, voando: 0, folga: 0, seco: 0, mudo: 0,
            t: 0, ritmo: 1, tocando: false, loop: false, fim: false, pronto: false, sujo: false };
    }

    function soltarDecodificador(c) {
        c.fila.forEach(function (f) { f.close(); });
        c.fila = [];
        if (c.dec && c.dec.state !== 'closed') c.dec.close();
        c.dec = null;
    }

    function falhou(c, motivo, erro) {
        if (!c.video && !c.carregando) return;
        soltarDecodificador(c);
        c.video = c.carregando = null;
        c.pronto = c.tocando = false;
        postMessage({ id: c.id, ficha: c.ficha, falha: motivo, detalhe: String(erro && erro.message || erro) });
    }

    // Deixa o canal parado no primeiro quadro.
    function rebobinar(c) {
        soltarDecodificador(c);
        c.proximo = c.voando = c.folga = c.seco = c.mudo = c.t = 0;
        c.fim = c.sujo = c.acabou = false;
        var dec = c.dec = new VideoDecoder({
            output: function (f) {
                if (c.dec !== dec) { f.close(); return; }
                c.voando--;
                c.mudo = 0;
                c.fila.push(f);
                if (!c.pronto) {
                    c.pronto = true;
                    postMessage({ id: c.id, ficha: c.ficha, pronto: true, duracao: c.video.duracao });
                }
            },
            error: function (e) { if (c.dec === dec) falhou(c, 'decodificador', e); },
        });
        dec.configure({ codec: CODEC, description: c.video.descricao, optimizeForLatency: true });
        encher(c);
    }

    function encher(c) {
        var v = c.video, n = v.quadros.length;
        while (c.fila.length + c.voando < FILA + c.folga && (c.loop || c.proximo < n)) {
            var volta = Math.floor(c.proximo / n), q = v.quadros[c.proximo % n];
            c.dec.decode(new EncodedVideoChunk({
                type: q.chave ? 'key' : 'delta',
                timestamp: Math.round((q.t + volta * v.duracao) * 1e6),
                data: new Uint8Array(v.buf, q.pos, q.tam),
            }));
            c.voando++;
            c.proximo++;
        }
        if (!c.loop && c.proximo >= n && !c.acabou) {
            c.acabou = true;
            var dec = c.dec;
            dec.flush().catch(function () {}).then(function () { if (c.dec === dec) c.voando = 0; });
        }
    }

    function desenhar(f) {
        if (pintar) pintar(f);
        f.close();
    }

    // Avança o vídeo só enquanto há imagem: se o aparelho engasgar, ele espera.
    function avancar(c, dt) {
        if (!c.video || !c.dec) return;
        encher(c);
        if (!c.fila.length && c.voando > 0) {
            // Alguns aparelhos só devolvem imagem depois de receber muitas.
            c.seco += dt;
            c.mudo += dt;
            if (c.mudo > MUDO_MAX_S) { falhou(c, 'decodificador', 'sem resposta'); return; }
            if (c.seco > 0.3 && c.folga < 32) { c.folga += 8; c.seco = 0; }
        } else c.seco = 0;
        if (!c.tocando) {
            if (mostrando === c && !c.sujo && c.fila.length) {   // parado, mas na tela: mostra a pose
                c.sujo = true;
                desenhar(c.fila.shift());
            }
            return;
        }
        if (c.fila.length || !c.voando) c.t += dt * c.ritmo;
        var f = null;
        while (c.fila.length && c.fila[0].timestamp / 1e6 <= c.t) {
            if (f) f.close();
            f = c.fila.shift();
        }
        if (f) {
            c.sujo = true;
            if (mostrando === c) desenhar(f); else f.close();
        }
        if (!c.loop && c.t >= c.video.duracao && !c.fila.length && !c.voando) {
            c.t = c.video.duracao;
            c.fim = true;
            c.tocando = false;
        }
    }

    function bater() {
        var agora = performance.now(), dt = Math.min(0.1, (agora - ultimaBatida) / 1000);
        ultimaBatida = agora;
        Object.keys(canais).forEach(function (id) {
            try { avancar(canais[id], dt); } catch (e) { falhou(canais[id], 'decodificador', e); }
        });
        if (agora - ultimaNoticia >= 200) noticias(agora);
    }

    function noticias(agora) {
        ultimaNoticia = agora;
        var r = {};
        Object.keys(canais).forEach(function (id) { r[id] = { n: canais[id].n, t: canais[id].t, fim: canais[id].fim }; });
        postMessage({ vivo: true, canais: r });
    }

    function carregar(c, m) {
        soltarDecodificador(c);
        c.video = null;
        c.pronto = c.tocando = c.fim = false;
        c.carregando = true;
        c.ficha = m.ficha;
        c.loop = !!m.loop;
        c.ritmo = 1;
        // Depois de uma falha, sem reaproveitar o que ficou guardado.
        fetch(m.url, { cache: m.denovo ? 'reload' : 'default' }).then(function (r) {
            if (!r.ok) throw new Error('resposta ' + r.status);
            return r.arrayBuffer();
        }).then(function (buf) {
            if (c.ficha !== m.ficha || !c.carregando) return;
            // Arquivo pela metade ou uma página no lugar do vídeo é problema
            // da internet: tenta de novo depois.
            try { c.video = lerMp4(buf); } catch (e) { falhou(c, 'rede', e); return; }
            c.carregando = null;
            try { rebobinar(c); } catch (e) { falhou(c, 'decodificador', e); }
        }, function (e) { if (c.ficha === m.ficha) falhou(c, 'rede', e); });
    }

    function conferir() {
        function responder(pode) { postMessage({ pode: !!pode }); }
        try {
            if (!self.VideoDecoder || !self.OffscreenCanvas || !new OffscreenCanvas(1, 1).getContext('webgl')) { responder(false); return; }
            VideoDecoder.isConfigSupported({ codec: CODEC, codedWidth: 400, codedHeight: 1200 })
                .then(function (r) { responder(r.supported); }, function () { responder(false); });
        } catch (e) { responder(false); }
    }

    self.onmessage = function (evt) {
        var m = evt.data, c = m.id === undefined ? null : canais[m.id] || (canais[m.id] = criarCanal(m.id));
        if (c) c.n++;
        if (m.op === 'conferir') conferir();
        else if (m.op === 'tela') {
            pintar = criarPintor(m.tela);
            if (!pintar) postMessage({ semTela: true });
        } else if (m.op === 'acordado') {
            acordado = m.sim;
            clearInterval(relogio);
            relogio = null;
            if (!acordado) return;
            ultimaBatida = performance.now();
            relogio = setInterval(bater, 16);
        } else if (m.op === 'carregar') carregar(c, m);
        else if (m.op === 'esvaziar') {
            soltarDecodificador(c);
            c.ficha = m.ficha;
            c.video = c.carregando = null;
            c.pronto = c.tocando = false;
        } else if (m.op === 'mostrar') mostrando = c;
        else if (m.op === 'pausar') c.tocando = false;
        else if (m.op === 'tocar') {
            c.ritmo = m.ritmo;
            if (!c.fim) c.tocando = true;
        } else if (m.op === 'inicio') {
            c.tocando = false;
            if (c.video && (c.t || c.fim || c.sujo)) {
                try { rebobinar(c); } catch (e) { falhou(c, 'decodificador', e); }
            }
        }
    };
})();

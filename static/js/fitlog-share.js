/**
 * fitlog-share.js
 * ---------------------------------------------------------------
 * Gera imagens "compartilháveis" (formato 1080x1350, proporção 4:5 --
 * funciona bem tanto no feed quanto no story do Instagram) a partir
 * dos dados já carregados nas telas de Calendário e Estatísticas, e
 * abre um modal de preview com botões de baixar/compartilhar.
 *
 * Usado por: templates/calendar/calendario.html
 * (FitLogShare.compartilharCalendario) e templates/aluno/estatisticas.html,
 * que tem um ícone de compartilhar em cada seção: Volume por músculo
 * (compartilharEstatisticas), Evolução do volume (compartilharEvolucao),
 * Mapa muscular (compartilharMapa) e Cardio (compartilharCardio).
 *
 * Tudo desenhado via Canvas 2D -- não é um screenshot da tela real
 * (ficaria com UI/menus/recorte estranho), é uma arte própria, no
 * mesmo estilo visual (fundo escuro degradê + brilho laranja) que já
 * aparece nos cards "hero" do app.
 * ---------------------------------------------------------------
 */
(function () {
    'use strict';

    const LARANJA = '#F28C33';
    const LARANJA_CLARO = '#FFB366';
    const W = 1080;
    const H = 1920; // 9:16 -- formato de Stories do Instagram

    const PALETA_MUSCULOS = [
        '#F28C33', '#FFB366', '#e8e6e1', '#9a9a9a', '#5f6b7a',
        '#7fb3a0', '#c98fb0', '#8f8fd6', '#d6a05a', '#6fa8d6'
    ];

    function arredondar(ctx, x, y, w, h, r) {
        ctx.beginPath();
        ctx.moveTo(x + r, y);
        ctx.arcTo(x + w, y, x + w, y + h, r);
        ctx.arcTo(x + w, y + h, x, y + h, r);
        ctx.arcTo(x, y + h, x, y, r);
        ctx.arcTo(x, y, x + w, y, r);
        ctx.closePath();
    }

    function carregarImagem(src) {
        return new Promise(function (resolve) {
            const img = new Image();
            img.onload = function () { resolve(img); };
            img.onerror = function () { resolve(null); };
            img.src = src;
        });
    }

    function desenharBackground(ctx) {
        const grad = ctx.createLinearGradient(0, 0, W * 0.3, H);
        grad.addColorStop(0, '#2D2D2D');
        grad.addColorStop(1, '#161616');
        ctx.fillStyle = grad;
        ctx.fillRect(0, 0, W, H);

        // Brilho radial laranja no canto superior direito, igual ao
        // ::before dos cards "hero" do app (est-hero, exs-hero antigo).
        const glow = ctx.createRadialGradient(W - 40, 60, 20, W - 40, 60, 420);
        glow.addColorStop(0, 'rgba(242,140,51,0.35)');
        glow.addColorStop(1, 'rgba(242,140,51,0)');
        ctx.fillStyle = glow;
        ctx.fillRect(0, 0, W, H);
    }

    function desenharLogoComContorno(ctx, img, x, y, w, h) {
        // Efeito "sticker": contorno branco ao redor da logo (mesma
        // ideia de um adesivo com borda branca), com as cores originais
        // por cima -- assim ela flutua direto no fundo escuro do
        // poster, sem precisar de nenhuma placa/caixa atrás.
        const off = document.createElement('canvas');
        off.width = w;
        off.height = h;
        const octx = off.getContext('2d');
        octx.drawImage(img, 0, 0, w, h);
        octx.globalCompositeOperation = 'source-atop';
        octx.fillStyle = '#ffffff';
        octx.fillRect(0, 0, w, h);

        const espessura = Math.max(3, h * 0.022);
        const passos = 20;
        for (let i = 0; i < passos; i++) {
            const angulo = (i / passos) * Math.PI * 2;
            ctx.drawImage(off, x + Math.cos(angulo) * espessura, y + Math.sin(angulo) * espessura);
        }
        ctx.drawImage(img, x, y, w, h);
    }

    async function desenharCabecalho(ctx, nomeUsuario) {
        const logo = await carregarImagem('/static/images/logo.png');
        const x = 64, y = 64;
        const alturaLogo = 118;

        if (logo) {
            const larguraLogo = alturaLogo * (logo.width / logo.height);
            desenharLogoComContorno(ctx, logo, x, y, larguraLogo, alturaLogo);

            ctx.textBaseline = 'middle';
            ctx.font = '700 56px Arial, sans-serif';
            ctx.fillStyle = '#ffffff';
            ctx.fillText(nomeUsuario, x + larguraLogo + 34, y + alturaLogo / 2);
            ctx.textBaseline = 'alphabetic';

            return y + alturaLogo;
        }

        // Fallback (logo não carregou): mantém o wordmark desenhado.
        ctx.textBaseline = 'middle';
        ctx.font = '700 48px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        const fitW = ctx.measureText('Fit').width;
        ctx.fillText('Fit', x, y + alturaLogo / 2);
        ctx.fillStyle = LARANJA;
        ctx.fillText('Log', x + fitW, y + alturaLogo / 2);
        ctx.font = '700 52px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText(nomeUsuario, x + 300, y + alturaLogo / 2);
        ctx.textBaseline = 'alphabetic';
        return y + alturaLogo;
    }

    function desenharRodape(ctx) {
        const y = H - 96;
        ctx.strokeStyle = 'rgba(255,255,255,0.15)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(64, y);
        ctx.lineTo(W - 64, y);
        ctx.stroke();

        ctx.textAlign = 'center';
        ctx.textBaseline = 'alphabetic';
        ctx.font = '700 34px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText('@fitlog.vip', W / 2, y + 50);
        ctx.font = '400 26px Arial, sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,0.6)';
        ctx.fillText('www.fitlog.vip', W / 2, y + 86);
        ctx.textAlign = 'left';
    }

    function desenharTiles(ctx, tiles, top) {
        const gap = 20;
        const larguraTotal = W - 128;
        const larguraTile = (larguraTotal - gap * (tiles.length - 1)) / tiles.length;
        const altura = 190;

        tiles.forEach(function (tile, i) {
            const x = 64 + i * (larguraTile + gap);
            ctx.fillStyle = 'rgba(255,255,255,0.07)';
            arredondar(ctx, x, top, larguraTile, altura, 22);
            ctx.fill();
            ctx.strokeStyle = 'rgba(255,255,255,0.12)';
            ctx.lineWidth = 1;
            arredondar(ctx, x, top, larguraTile, altura, 22);
            ctx.stroke();

            ctx.textAlign = 'center';
            ctx.font = '700 56px Arial, sans-serif';
            ctx.fillStyle = '#ffffff';
            ctx.fillText(String(tile.valor), x + larguraTile / 2, top + 88);

            ctx.font = '400 24px Arial, sans-serif';
            ctx.fillStyle = 'rgba(255,255,255,0.65)';
            ctx.fillText(tile.rotulo, x + larguraTile / 2, top + 138);
        });

        ctx.textAlign = 'left';
        return top + altura;
    }

    // ---------------------------------------------------------------
    // CALENDÁRIO
    // ---------------------------------------------------------------
    async function desenharCalendario(ctx, dados, topoInicial) {
        let y = topoInicial + 96;

        ctx.font = '700 80px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText(dados.mesAno, 64, y);

        y += 70;
        y = desenharTiles(ctx, [
            { valor: dados.diasTreinados, rotulo: 'dias treinados' },
            { valor: dados.sequencia, rotulo: 'sequência atual' },
            { valor: dados.volumeKg, rotulo: 'kg no mês' }
        ], y);

        // Mini calendário -- grade de dias do mês, marcando os treinados.
        y += 70;
        const diasSemana = ['D', 'S', 'T', 'Q', 'Q', 'S', 'S'];
        const gridX = 64;
        const gridW = W - 128;
        const cel = gridW / 7;

        ctx.textAlign = 'center';
        ctx.font = '600 24px Arial, sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,0.5)';
        diasSemana.forEach(function (d, i) {
            ctx.fillText(d, gridX + cel * i + cel / 2, y);
        });

        y += 42;
        const raio = Math.min(cel, 130) * 0.42;
        dados.semanas.forEach(function (semana) {
            semana.forEach(function (dia, col) {
                if (!dia) return;
                const cx = gridX + cel * col + cel / 2;
                const cy = y + raio;
                ctx.beginPath();
                ctx.arc(cx, cy, raio, 0, Math.PI * 2);
                if (dia.treinou) {
                    const g = ctx.createLinearGradient(cx - raio, cy - raio, cx + raio, cy + raio);
                    g.addColorStop(0, LARANJA);
                    g.addColorStop(1, LARANJA_CLARO);
                    ctx.fillStyle = g;
                } else {
                    ctx.fillStyle = 'rgba(255,255,255,0.06)';
                }
                ctx.fill();

                ctx.font = (dia.treinou ? '700 ' : '400 ') + '26px Arial, sans-serif';
                ctx.fillStyle = dia.treinou ? '#1a1a1a' : 'rgba(255,255,255,0.55)';
                ctx.textBaseline = 'middle';
                ctx.fillText(String(dia.numero), cx, cy + 1);
                ctx.textBaseline = 'alphabetic';
            });
            y += raio * 2 + 18;
        });
        ctx.textAlign = 'left';
        return y;
    }

    // ---------------------------------------------------------------
    // EVOLUÇÃO -- mini gráfico "Acompanhe sua evolução" (só no calendário)
    // Usa o espaço que sobra abaixo da grade do mês; se não couber
    // (mês com 6 semanas + pouco espaço) simplesmente não desenha.
    // ---------------------------------------------------------------
    function formatarVariacao(primeiro, ultimo) {
        if (!(primeiro > 0)) return null;
        const pct = Math.round((ultimo / primeiro - 1) * 100);
        return { pct: pct, texto: (pct > 0 ? '+' : '') + pct + '%' };
    }

    function desenharEvolucao(ctx, evo, topo) {
        if (!evo || !evo.volumes || evo.volumes.length < 2) return;
        const rodapeY = H - 96;
        const disponivel = rodapeY - topo - 50;
        // título+subtítulo (88) + rótulos do eixo (34) + legenda (34) + gráfico mínimo
        const ALT_FIXA = 88 + 34 + 34;
        if (disponivel < ALT_FIXA + 150) return;

        const x0 = 64, larg = W - 128;
        const n = evo.volumes.length;
        const volumes = evo.volumes.map(Number);
        const cargas = (evo.cargas || []).map(Number);
        let y = topo + 16;

        ctx.textAlign = 'left';
        ctx.textBaseline = 'alphabetic';
        ctx.font = '700 40px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText('Acompanhe sua evolução', x0, y + 38);

        const variacao = formatarVariacao(volumes[0], volumes[n - 1]);
        if (variacao) {
            ctx.textAlign = 'right';
            ctx.font = '700 44px Arial, sans-serif';
            ctx.fillStyle = variacao.pct >= 0 ? LARANJA : '#e8e6e1';
            ctx.fillText(variacao.texto, x0 + larg, y + 38);
            ctx.textAlign = 'left';
        }

        ctx.font = '400 24px Arial, sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,0.6)';
        ctx.fillText(evo.subtitulo || '', x0, y + 72);

        const topoPlot = y + 96;
        const altPlot = Math.min(300, disponivel - ALT_FIXA);
        const baseY = topoPlot + altPlot;
        const px0 = x0 + 14, pw = larg - 28;
        const xi = function (i) { return px0 + (n === 1 ? 0 : i * pw / (n - 1)); };

        // grade horizontal
        ctx.strokeStyle = 'rgba(255,255,255,0.09)';
        ctx.lineWidth = 1;
        for (let g = 0; g <= 3; g++) {
            const gy = topoPlot + (altPlot * g) / 3;
            ctx.beginPath();
            ctx.moveTo(x0, gy);
            ctx.lineTo(x0 + larg, gy);
            ctx.stroke();
        }

        function yDe(valor, max) { return baseY - (max > 0 ? (valor / max) * (altPlot - 10) : 0); }

        // carga média (linha tracejada, escala própria)
        const maxCarga = Math.max.apply(null, cargas.concat([0]));
        if (cargas.length === n && maxCarga > 0) {
            ctx.setLineDash([14, 10]);
            ctx.strokeStyle = '#e8e6e1';
            ctx.lineWidth = 4;
            ctx.lineJoin = 'round';
            ctx.beginPath();
            cargas.forEach(function (v, i) {
                if (i === 0) ctx.moveTo(xi(i), yDe(v, maxCarga)); else ctx.lineTo(xi(i), yDe(v, maxCarga));
            });
            ctx.stroke();
            ctx.setLineDash([]);
        }

        // volume total (área + linha)
        const maxVol = Math.max.apply(null, volumes.concat([0]));
        const area = ctx.createLinearGradient(0, topoPlot, 0, baseY);
        area.addColorStop(0, 'rgba(242,140,51,0.38)');
        area.addColorStop(1, 'rgba(242,140,51,0)');
        ctx.beginPath();
        volumes.forEach(function (v, i) {
            if (i === 0) ctx.moveTo(xi(i), yDe(v, maxVol)); else ctx.lineTo(xi(i), yDe(v, maxVol));
        });
        ctx.lineTo(xi(n - 1), baseY);
        ctx.lineTo(xi(0), baseY);
        ctx.closePath();
        ctx.fillStyle = area;
        ctx.fill();

        ctx.strokeStyle = LARANJA;
        ctx.lineWidth = 6;
        ctx.lineJoin = 'round';
        ctx.beginPath();
        volumes.forEach(function (v, i) {
            if (i === 0) ctx.moveTo(xi(i), yDe(v, maxVol)); else ctx.lineTo(xi(i), yDe(v, maxVol));
        });
        ctx.stroke();

        if (n <= 14) {
            volumes.forEach(function (v, i) {
                ctx.beginPath();
                ctx.arc(xi(i), yDe(v, maxVol), 8, 0, Math.PI * 2);
                ctx.fillStyle = LARANJA;
                ctx.fill();
                ctx.lineWidth = 3;
                ctx.strokeStyle = '#1f1f1f';
                ctx.stroke();
            });
        }

        // rótulos do eixo X: primeiro, do meio e último
        const rotulos = evo.labels || [];
        ctx.font = '400 22px Arial, sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,0.55)';
        const yRotulo = baseY + 30;
        function rotulo(i, alinhamento) {
            if (rotulos[i] == null) return;
            ctx.textAlign = alinhamento;
            ctx.fillText(String(rotulos[i]).slice(0, 14), alinhamento === 'left' ? px0 - 14 : (alinhamento === 'right' ? px0 + pw + 14 : xi(i)), yRotulo);
        }
        rotulo(0, 'left');
        if (n >= 5) rotulo(Math.floor((n - 1) / 2), 'center');
        rotulo(n - 1, 'right');
        ctx.textAlign = 'left';

        // legenda
        const yLeg = yRotulo + 38;
        ctx.lineCap = 'round';
        ctx.lineWidth = 6;
        ctx.strokeStyle = LARANJA;
        ctx.beginPath(); ctx.moveTo(x0, yLeg - 8); ctx.lineTo(x0 + 40, yLeg - 8); ctx.stroke();
        ctx.font = '400 24px Arial, sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,0.8)';
        ctx.fillText('Volume total (kg)', x0 + 54, yLeg);
        if (cargas.length === n && maxCarga > 0) {
            const xl = x0 + 54 + ctx.measureText('Volume total (kg)').width + 40;
            ctx.setLineDash([10, 8]);
            ctx.lineWidth = 4;
            ctx.strokeStyle = '#e8e6e1';
            ctx.beginPath(); ctx.moveTo(xl, yLeg - 8); ctx.lineTo(xl + 40, yLeg - 8); ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillText('Carga média (kg)', xl + 54, yLeg);
        }
        ctx.lineCap = 'butt';
    }

    async function compartilharCalendario(dados) {
        const canvas = document.createElement('canvas');
        canvas.width = W;
        canvas.height = H;
        const ctx = canvas.getContext('2d');

        desenharBackground(ctx);
        const topo = await desenharCabecalho(ctx, dados.nomeUsuario);
        const fimCalendario = await desenharCalendario(ctx, dados, topo);
        desenharEvolucao(ctx, dados.evolucao, fimCalendario);
        desenharRodape(ctx);

        abrirPreview(canvas, 'meu-calendario-fitlog.png');
    }

    // ---------------------------------------------------------------
    // ESTATÍSTICAS
    // ---------------------------------------------------------------
    function desenharDonut(ctx, musculos, cx, cy, raioExterno, raioInterno) {
        const total = musculos.reduce(function (s, m) { return s + m.volume; }, 0);
        if (total <= 0) return;
        let anguloInicial = -Math.PI / 2;
        musculos.forEach(function (m, i) {
            const fatia = (m.volume / total) * Math.PI * 2;
            ctx.beginPath();
            ctx.moveTo(cx, cy);
            ctx.arc(cx, cy, raioExterno, anguloInicial, anguloInicial + fatia);
            ctx.closePath();
            ctx.fillStyle = PALETA_MUSCULOS[i % PALETA_MUSCULOS.length];
            ctx.fill();
            anguloInicial += fatia;
        });
        // Buraco do donut, na cor de fundo do card em volta pra "vazar"
        // pro fundo escuro por trás.
        ctx.beginPath();
        ctx.arc(cx, cy, raioInterno, 0, Math.PI * 2);
        ctx.fillStyle = '#232323';
        ctx.fill();
    }

    async function desenharEstatisticas(ctx, dados, topoInicial) {
        let y = topoInicial + 96;

        ctx.font = '700 64px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText('Volume por músculo', 64, y);

        y += 26;
        ctx.font = '400 28px Arial, sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,0.55)';
        ctx.fillText(dados.periodo ? 'Kg levantados ' + dados.periodo : 'Kg levantados por músculo', 64, y + 38);

        // Donut de volume por músculo
        const cx = W / 2, cyDonut = y + 340;
        desenharDonut(ctx, dados.musculos, cx, cyDonut, 230, 145);

        ctx.textAlign = 'center';
        ctx.font = '700 48px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText(dados.volumeTotalFormatado, cx, cyDonut + 8);
        ctx.font = '400 26px Arial, sans-serif';
        ctx.fillStyle = 'rgba(255,255,255,0.55)';
        ctx.fillText('kg no total', cx, cyDonut + 42);
        ctx.textAlign = 'left';

        // Ranking top 5
        let yList = cyDonut + 320;
        ctx.font = '700 36px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText('Top 5 músculos mais treinados', 64, yList);
        yList += 54;

        const maiorVolume = dados.musculos.length ? dados.musculos[0].volume : 0;
        dados.musculos.slice(0, 5).forEach(function (m, i) {
            const corBase = PALETA_MUSCULOS[i % PALETA_MUSCULOS.length];
            const barraX = 64, barraW = W - 128 - 190, barraY = yList + 10, barraH = 20;

            ctx.font = '600 30px Arial, sans-serif';
            ctx.fillStyle = '#ffffff';
            ctx.fillText((i + 1) + '. ' + m.nome, barraX, yList);

            ctx.textAlign = 'right';
            ctx.font = '600 27px Arial, sans-serif';
            ctx.fillStyle = 'rgba(255,255,255,0.6)';
            ctx.fillText((window.FitLogUtils ? FitLogUtils.formatarKg(m.volume, { casas: 0 }) : Math.round(m.volume) + ' kg'), W - 64, yList);
            ctx.textAlign = 'left';

            ctx.fillStyle = 'rgba(255,255,255,0.08)';
            arredondar(ctx, barraX, barraY, barraW, barraH, 10);
            ctx.fill();

            const largura = maiorVolume > 0 ? Math.max(barraW * (m.volume / maiorVolume), 12) : 0;
            ctx.fillStyle = corBase;
            arredondar(ctx, barraX, barraY, largura, barraH, 10);
            ctx.fill();

            yList += 80;
        });
    }

    async function compartilharEstatisticas(dados) {
        const canvas = document.createElement('canvas');
        canvas.width = W;
        canvas.height = H;
        const ctx = canvas.getContext('2d');

        desenharBackground(ctx);
        const topo = await desenharCabecalho(ctx, dados.nomeUsuario);
        await desenharEstatisticas(ctx, dados, topo);
        desenharRodape(ctx);

        abrirPreview(canvas, 'volume-por-musculo-fitlog.png');
    }

    // ---------------------------------------------------------------
    // Peças comuns das imagens de seção
    // ---------------------------------------------------------------
    function novaArte() {
        const canvas = document.createElement('canvas');
        canvas.width = W;
        canvas.height = H;
        const ctx = canvas.getContext('2d');
        desenharBackground(ctx);
        return { canvas: canvas, ctx: ctx };
    }

    // Título grande + subtítulo cinza. Devolve o y logo abaixo.
    function desenharTitulo(ctx, titulo, subtitulo, topo) {
        let y = topo + 96;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'alphabetic';
        ctx.font = '700 64px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText(titulo, 64, y);
        if (subtitulo) {
            ctx.font = '400 30px Arial, sans-serif';
            ctx.fillStyle = 'rgba(255,255,255,0.6)';
            linhasDeTexto(ctx, subtitulo, W - 128).slice(0, 2).forEach(function (l, i) {
                ctx.fillText(l, 64, y + 56 + i * 40);
            });
            y += 56 + 40 * Math.min(2, linhasDeTexto(ctx, subtitulo, W - 128).length);
        }
        return y + 24;
    }

    // Quebra o texto em linhas que cabem na largura (fonte atual do ctx).
    function linhasDeTexto(ctx, texto, largura) {
        const palavras = String(texto || '').split(/\s+/);
        const linhas = [];
        let atual = '';
        palavras.forEach(function (p) {
            const teste = atual ? atual + ' ' + p : p;
            if (ctx.measureText(teste).width > largura && atual) { linhas.push(atual); atual = p; } else { atual = teste; }
        });
        if (atual) linhas.push(atual);
        return linhas;
    }

    function cortar(ctx, texto, largura) {
        texto = String(texto || '');
        if (ctx.measureText(texto).width <= largura) return texto;
        while (texto.length > 1 && ctx.measureText(texto + '…').width > largura) texto = texto.slice(0, -1);
        return texto + '…';
    }

    // Lista "nome ...... valor" com bolinha de cor e nota opcional.
    function desenharLinhas(ctx, linhas, topo, limiteY) {
        let y = topo;
        linhas.forEach(function (l) {
            if (y + 70 > limiteY) return;
            const temCor = !!l.cor;
            if (temCor) {
                ctx.beginPath();
                ctx.arc(80, y - 11, 11, 0, Math.PI * 2);
                ctx.fillStyle = l.cor;
                ctx.fill();
            }
            const xNome = temCor ? 104 : 64;
            ctx.textAlign = 'right';
            ctx.font = '700 32px Arial, sans-serif';
            ctx.fillStyle = '#ffffff';
            ctx.fillText(l.valor || '', W - 64, y);
            const larguraValor = ctx.measureText(l.valor || '').width;
            ctx.textAlign = 'left';
            ctx.font = '600 32px Arial, sans-serif';
            ctx.fillStyle = '#ffffff';
            ctx.fillText(cortar(ctx, l.nome, W - 64 - larguraValor - 30 - xNome), xNome, y);
            if (l.nota) {
                ctx.font = '400 24px Arial, sans-serif';
                ctx.fillStyle = l.nota.indexOf('✓') === 0 ? '#7fd6a0' : 'rgba(255,255,255,0.55)';
                ctx.textAlign = 'right';
                ctx.fillText(l.nota, W - 64, y + 34);
                ctx.textAlign = 'left';
            }
            ctx.strokeStyle = 'rgba(255,255,255,0.1)';
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(64, y + (l.nota ? 56 : 28));
            ctx.lineTo(W - 64, y + (l.nota ? 56 : 28));
            ctx.stroke();
            y += l.nota ? 96 : 70;
        });
        return y;
    }

    function carregarSvg(texto) {
        return carregarImagem('data:image/svg+xml;charset=utf-8,' + encodeURIComponent(texto));
    }

    // ---------------------------------------------------------------
    // EVOLUÇÃO DO VOLUME
    // ---------------------------------------------------------------
    // Painel com fundo levemente claro e título dentro. Devolve o y do conteúdo.
    function painel(ctx, titulo, y, altura) {
        ctx.fillStyle = 'rgba(255,255,255,0.05)';
        arredondar(ctx, 64, y, W - 128, altura, 28);
        ctx.fill();
        ctx.textAlign = 'left';
        ctx.font = '700 36px Arial, sans-serif';
        ctx.fillStyle = '#ffffff';
        ctx.fillText(titulo, 100, y + 64);
        return y + 100;
    }

    // dados.grafico: o gráfico da tela (barras de carga média por treino +
    // linha do volume total) já desenhado num canvas com cores para o fundo
    // escuro -- ver graficoEvolucaoParaImagem em estatisticas.html.
    async function compartilharEvolucao(dados) {
        const arte = novaArte(), ctx = arte.ctx;
        const topo = await desenharCabecalho(ctx, dados.nomeUsuario);
        let y = desenharTitulo(ctx, 'Evolução do volume', dados.treino + ' · ' + dados.modo + ' · ' + dados.periodo, topo);

        const porTreino = dados.modo === 'por treino';
        y = desenharTiles(ctx, [
            { valor: dados.volumeTotalFormatado, rotulo: 'kg levantados' },
            { valor: dados.maiorFormatado, rotulo: porTreino ? 'kg na maior rodada' : 'kg na maior semana' },
            { valor: dados.pontos, rotulo: porTreino ? 'rodadas' : 'semanas' }
        ], y + 10);

        const yPainel = y + 40;
        const altPainel = H - 96 - 40 - yPainel;
        const conteudo = painel(ctx, 'Carga média e volume total', yPainel, altPainel);
        const g = dados.grafico;
        if (g) {
            const largura = W - 128 - 48;
            const altura = Math.min(altPainel - (conteudo - yPainel) - 30, g.height * largura / g.width);
            ctx.drawImage(g, 64 + 24, conteudo + 6, largura, altura);
        }
        desenharRodape(ctx);
        abrirPreview(arte.canvas, 'evolucao-do-volume-fitlog.png');
    }

    // ---------------------------------------------------------------
    // MAPA MUSCULAR
    // ---------------------------------------------------------------
    async function compartilharMapa(dados) {
        const arte = novaArte(), ctx = arte.ctx;
        const topo = await desenharCabecalho(ctx, dados.nomeUsuario);
        let y = desenharTitulo(ctx, dados.titulo, dados.subtitulo, topo);

        // os dois lados do corpo, lado a lado, num painel
        const imagens = await Promise.all(dados.svgs.map(carregarSvg));
        const painelY = y + 10, painelH = 760;
        ctx.fillStyle = 'rgba(255,255,255,0.05)';
        arredondar(ctx, 64, painelY, W - 128, painelH, 28);
        ctx.fill();
        const colW = (W - 128) / 2;
        imagens.forEach(function (img, i) {
            if (!img) return;
            const escala = Math.min((colW - 40) / img.width, (painelH - 60) / img.height);
            const w = img.width * escala, h = img.height * escala;
            ctx.drawImage(img, 64 + i * colW + (colW - w) / 2, painelY + (painelH - h) / 2, w, h);
        });
        y = painelY + painelH + 50;

        // legenda
        ctx.font = '400 26px Arial, sans-serif';
        let x = 64;
        (dados.legenda || []).forEach(function (item) {
            const larg = 30 + ctx.measureText(item.texto).width + 34;
            if (x + larg > W - 64) { x = 64; y += 44; }
            ctx.fillStyle = item.cor || '#888';
            arredondar(ctx, x, y - 20, 22, 22, 6);
            ctx.fill();
            ctx.fillStyle = 'rgba(255,255,255,0.75)';
            ctx.fillText(item.texto, x + 32, y);
            x += larg;
        });
        y += 70;

        const limite = H - 140 - (dados.rodape ? 110 : 0);
        y = desenharLinhas(ctx, dados.linhas || [], y, limite);
        if (dados.rodape) {
            ctx.font = '600 28px Arial, sans-serif';
            ctx.fillStyle = '#7fd6a0';
            linhasDeTexto(ctx, dados.rodape, W - 128).slice(0, 2).forEach(function (l, i) {
                ctx.fillText(l, 64, Math.min(y + 10, limite) + 40 + i * 38);
            });
        }
        desenharRodape(ctx);
        abrirPreview(arte.canvas, 'mapa-muscular-fitlog.png');
    }

    // ---------------------------------------------------------------
    // CARDIO DA SEMANA
    // ---------------------------------------------------------------
    async function compartilharCardio(dados) {
        const arte = novaArte(), ctx = arte.ctx;
        const topo = await desenharCabecalho(ctx, dados.nomeUsuario);
        let y = desenharTitulo(ctx, 'Cardio da semana', 'De segunda a domingo', topo);
        y = desenharTiles(ctx, [
            { valor: dados.minutos, rotulo: 'minutos' },
            { valor: dados.km, rotulo: 'km' },
            { valor: dados.sessoes, rotulo: dados.sessoes === 1 ? 'sessão' : 'sessões' }
        ], y + 10);

        // barras por dia
        const AZUL = '#3fb6cc';
        const graficoY = y + 60, graficoH = 380;
        const dias = dados.dias || [];
        const maximo = Math.max.apply(null, dias.map(function (d) { return d.minutos; }).concat([1]));
        const colW = (W - 128) / 7;
        dias.forEach(function (d, i) {
            const x = 64 + i * colW + colW * 0.18, w = colW * 0.64;
            ctx.fillStyle = 'rgba(63,182,204,0.12)';
            arredondar(ctx, x, graficoY, w, graficoH, 18);
            ctx.fill();
            if (d.minutos > 0) {
                const h = Math.max(24, graficoH * d.minutos / maximo);
                ctx.fillStyle = AZUL;
                arredondar(ctx, x, graficoY + graficoH - h, w, h, 18);
                ctx.fill();
                ctx.textAlign = 'center';
                ctx.font = '700 28px Arial, sans-serif';
                ctx.fillStyle = '#ffffff';
                ctx.fillText(d.minutos + "'", x + w / 2, graficoY + graficoH - h - 14);
            }
            ctx.textAlign = 'center';
            ctx.font = (d.hoje ? '700' : '400') + ' 26px Arial, sans-serif';
            ctx.fillStyle = d.hoje ? AZUL : 'rgba(255,255,255,0.65)';
            ctx.fillText(d.rotulo, x + w / 2, graficoY + graficoH + 44);
        });
        ctx.textAlign = 'left';
        y = graficoY + graficoH + 120;

        if ((dados.recentes || []).length) {
            ctx.font = '700 36px Arial, sans-serif';
            ctx.fillStyle = '#ffffff';
            ctx.fillText('Sessões recentes', 64, y);
            desenharLinhas(ctx, dados.recentes.slice(0, 6).map(function (r) {
                return { nome: r.nome, valor: r.data, nota: r.resumo, cor: AZUL };
            }), y + 70, H - 140);
        }
        desenharRodape(ctx);
        abrirPreview(arte.canvas, 'cardio-da-semana-fitlog.png');
    }

    // ---------------------------------------------------------------
    // Modal de preview (baixar / compartilhar) -- injetado 1x sob
    // demanda, reaproveitado pelas duas telas.
    // ---------------------------------------------------------------
    let modalEl = null;

    function garantirModal() {
        if (modalEl) return modalEl;
        const div = document.createElement('div');
        div.className = 'modal fade';
        div.id = 'fitlogShareModal';
        div.tabIndex = -1;
        div.innerHTML =
            '<div class="modal-dialog modal-dialog-centered">' +
                '<div class="modal-content" style="border-radius:20px; overflow:hidden; border:none;">' +
                    '<div class="modal-header" style="background: linear-gradient(135deg, #F28C33 0%, #FFB366 100%); color:white; border:none;">' +
                        '<h5 class="modal-title"><i class="bi bi-share-fill me-2"></i>Compartilhar</h5>' +
                        '<button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal"></button>' +
                    '</div>' +
                    '<div class="modal-body text-center" style="background:#161616; padding:20px;">' +
                        '<img id="fitlogSharePreview" src="" style="max-width:100%; border-radius:14px; box-shadow:0 10px 30px rgba(0,0,0,0.4); touch-action: none;">' +
                    '</div>' +
                    '<div class="modal-footer justify-content-center" style="background:#161616; border:none; padding-bottom:24px;">' +
                        '<button type="button" class="btn btn-outline-light" id="fitlogShareBaixar">' +
                            '<i class="bi bi-download"></i> Baixar imagem' +
                        '</button>' +
                        '<button type="button" class="btn" id="fitlogShareNativo" style="display:none; background:#F28C33; color:white;">' +
                            '<i class="bi bi-share-fill"></i> Compartilhar' +
                        '</button>' +
                    '</div>' +
                '</div>' +
            '</div>';
        document.body.appendChild(div);
        modalEl = div;
        return div;
    }

    function abrirPreview(canvas, nomeArquivo) {
        const modal = garantirModal();
        const dataUrl = canvas.toDataURL('image/png');
        modal.querySelector('#fitlogSharePreview').src = dataUrl;

        const btnBaixar = modal.querySelector('#fitlogShareBaixar');
        btnBaixar.onclick = function () {
            const a = document.createElement('a');
            a.href = dataUrl;
            a.download = nomeArquivo;
            a.click();
        };

        const btnNativo = modal.querySelector('#fitlogShareNativo');
        canvas.toBlob(function (blob) {
            if (!blob) return;
            const arquivo = new File([blob], nomeArquivo, { type: 'image/png' });
            if (navigator.canShare && navigator.canShare({ files: [arquivo] })) {
                btnNativo.style.display = 'inline-block';
                btnNativo.onclick = function () {
                    navigator.share({
                        files: [arquivo],
                        title: 'FitLog',
                        text: 'Confira meu progresso no FitLog! @fitlog.vip'
                    }).catch(function () { /* usuário cancelou, sem problema */ });
                };
            }
        }, 'image/png');

        if (window.bootstrap) {
            new bootstrap.Modal(modal).show();
        }
    }

    window.FitLogShare = {
        compartilharCalendario: compartilharCalendario,
        compartilharEstatisticas: compartilharEstatisticas,
        compartilharEvolucao: compartilharEvolucao,
        compartilharMapa: compartilharMapa,
        compartilharCardio: compartilharCardio
    };
})();
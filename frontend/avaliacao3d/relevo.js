// Relevo do corpo: volumes e sulcos dos músculos e dobras de gordura.
//
// A malha de base é lisa. Aqui cada músculo é uma forma simples no lugar
// anatômico, em coordenadas do corpo neutro: x lateral e z frente em dm,
// y altura de 0 (chão) a 1 (topo da cabeça). O resultado são três alturas por
// vértice (dm, ao longo da normal): `mus`, `gor` e `fixo` (o que todo corpo
// tem). `quanto()` diz a intensidade de cada uma para a pessoa.
//
// É só desenho: as medidas e os cálculos não usam nada daqui.
const ss = (a, b, x) => { const t = Math.max(0, Math.min(1, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
const lim = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));

const segmento = (px, py, ax, ay, bx, by) => {
  const vx = bx - ax, vy = by - ay, t = lim(((px - ax) * vx + (py - ay) * vy) / (vx * vx + vy * vy || 1));
  return Math.hypot(px - ax - vx * t, py - ay - vy * t);
};
// distância até a borda de um polígono (positiva dentro)
const dentro = (px, py, P) => {
  let d = 1e9, dd = false;
  for (let i = 0, j = P.length - 1; i < P.length; j = i++) {
    const [xi, yi] = P[i], [xj, yj] = P[j];
    d = Math.min(d, segmento(px, py, xi, yi, xj, yj));
    if ((yi > py) !== (yj > py) && px < (xj - xi) * (py - yi) / (yj - yi) + xi) dd = !dd;
  }
  return dd ? d : -d;
};
const sino = x => Math.exp(-x * x);
const cupula = d2 => d2 >= 1 ? 0 : (1 - d2) ** .8;
const linha = (px, py, L) => { let d = 1e9; for (let i = 1; i < L.length; i++) d = Math.min(d, segmento(px, py, ...L[i - 1], ...L[i])); return d; };

/** Alturas do relevo para os vértices `X` ([x, y, z, braço]) com normais `N`. */
export function esculpir(m, X, N) {
  const n = X.length, H = m.H, fem = m.sexo === 'f', v = m.neutro, q = m.n;
  const mus = new Float32Array(n), gor = new Float32Array(n), fixo = new Float32Array(n);
  const osso = nome => { const i = m.j0 + m.ossos.indexOf(nome); return [v[i], v[q + i] - m.y0, v[2 * q + i]]; };
  const ombro = osso('upperarm01.L'), cotovelo = osso('lowerarm01.L'), punho = osso('wrist.L');
  const quadril = osso('upperleg01.L'), joelho = osso('lowerleg01.L'), pe = osso('foot.L');
  // eixo da perna na altura Y (dm)
  const eixo = (Y, c) => { const [a, b] = Y > joelho[1] ? [quadril, joelho] : [joelho, pe], t = (Y - a[1]) / (b[1] - a[1]); return a[c] + (b[c] - a[c]) * t; };
  const P = L => L.map(([x, y]) => [x, y * H]);
  // coordenadas em volta de um osso do braço: t (0–1), ângulo (0 frente, 90 fora, 180 trás, -90 dentro)
  const volta = (p, a, b) => {
    const d = b.map((x, k) => x - a[k]), L = Math.hypot(...d), u = d.map(x => x / L), r = p.map((x, k) => x - a[k]);
    const t = (r[0] * u[0] + r[1] * u[1] + r[2] * u[2]) / L;
    const f = [-u[2] * u[0], -u[2] * u[1], 1 - u[2] * u[2]], lf = Math.hypot(...f); f.forEach((_, k) => { f[k] /= lf; });
    const e = [u[1] * f[2] - u[2] * f[1], u[2] * f[0] - u[0] * f[2], u[0] * f[1] - u[1] * f[0]], s = e[1] >= 0 ? 1 : -1;
    const o = r.map((x, k) => x - u[k] * t * L);
    return [t, Math.atan2(s * (o[0] * e[0] + o[1] * e[1] + o[2] * e[2]), o[0] * f[0] + o[1] * f[1] + o[2] * f[2]) * 180 / Math.PI, L];
  };
  const dAng = (a, b) => { let d = Math.abs(a - b) % 360; return d > 180 ? 360 - d : d; };

  const s = fem ? .55 : 1;   // músculos mais discretos no corpo feminino
  const peitoral = P([[.07, .806], [.07, .716], [.42, .703], [.86, .706], [1.22, .728], [1.62, .772], [1.55, .802], [.75, .822]]);
  const gomos = fem
    ? [[.045, .38, .664, .694], [.045, .39, .630, .659], [.045, .39, .596, .625], [.045, .36, .535, .589]]
    : [[.045, .47, .666, .696], [.045, .50, .635, .661], [.045, .50, .603, .630], [.045, .45, .530, .597]];
  const obliquo = P([[.52, .672], [1.05, .690], [1.5, .655], [1.5, .590], [1.05, .574], [.56, .600]]);
  const dorsal = P([[.20, .632], [.75, .640], [1.30, .678], [1.75, .752], [1.30, .772], [.62, .742], [.20, .706]]);
  const trapezio = P([[0, .872], [.40, .868], [1.25, .826], [1.05, .803], [.42, .775], [.05, .712], [0, .712]]);
  const virilha = P([[1.32, .580], [.95, .545], [.45, .500]]);
  const clavicula = P([[.16, .819], [.55, .823], [.95, .832], [1.35, .836]]);
  const esterno = P([[.10, .826], [.28, .862], [.48, .893]]);
  const escapula = P([[.42, .800], [.50, .762], [.72, .726]]);

  for (let i = 0; i < n; i++) {
    const [x, y, z, br] = X[i];
    if (br < 0 || y > .90 || y < .035) continue;
    const ax = Math.abs(x), Y = y * H, nx = N[i * 3] * (x < 0 ? -1 : 1), nz = N[i * 3 + 2];
    const fr = ss(-.05, .45, nz), tr = ss(-.05, .45, -nz), la = ss(.15, .70, nx);
    let M = 0, G = 0, S = 0;                      // músculo, gordura, sulco
    const mais = (h, k) => { if (h * k > M) M = h * k; };
    const gordo = (h, k) => { G = Math.max(G, h * k); };
    const elipse = (u, w, cu, cw, ru, rw, inc = 0) => {
      const a = u - cu, b = w - cw, c = Math.cos(inc), d = Math.sin(inc);
      return cupula(((a * c + b * d) / ru) ** 2 + ((b * c - a * d) / rw) ** 2);
    };
    const volume = (d, raio) => d <= 0 ? 0 : 1 - (1 - Math.min(1, d / raio)) ** 2;

    // ---- tronco
    const tr0 = 1 - ss(.30, .62, br);
    if (y > .47 && tr0 > 0) {
      if (!fem) mais(volume(dentro(ax, Y, peitoral), .42), .17 * fr * tr0);
      for (const [x0, x1, y0, y1] of gomos) {
        const d = Math.min(ax - x0, x1 - ax, (y - y0) * H, (y1 - y) * H);
        mais(volume(d, .15), (y1 < .6 ? .055 : .075) * fr);
      }
      mais(volume(dentro(ax, Y, obliquo), .22), .06 * Math.max(fr, la) * ss(-.7, -.1, z));
      S += .035 * sino((ax - .56) / .08) * fr * ss(.53, .57, y) * (1 - ss(.67, .69, y));   // linha semilunar
      S += .05 * sino(linha(ax, Y, virilha) / .085) * fr;
      for (let k = 0; k < 4; k++) mais(elipse(z, Y, .50 + k * .07, (.728 - k * .0185) * H, .30, .115, -.45), .085 * la * tr0);
      mais(volume(dentro(ax, Y, dorsal), .35), .13 * Math.max(tr, la * ss(.5, -.2, z)) * tr0);
      mais(volume(dentro(ax, Y, trapezio), .28), .10 * tr * tr0);
      mais(elipse(ax, Y, .98, .772 * H, .44, .46, .3), .10 * tr * tr0);
      mais(elipse(ax, Y, .27, .612 * H, .21, 1.05), .09 * tr);
      S += .05 * sino(linha(ax, Y, escapula) / .09) * tr;
      const coluna = sino(ax / .12) * tr * ss(.545, .59, y) * (1 - ss(.80, .84, y));
      S += .06 * coluna;
      fixo[i] -= .035 * coluna;
      const cl = sino(linha(ax, Y, clavicula) / .075) * ss(-.1, .35, nz + .4 * N[i * 3 + 1]) * tr0;
      mais(cl, .07);
      S += .05 * elipse(ax, Y, .72, .846 * H, .42, .17) * ss(-.2, .3, nz);
      mais(sino(linha(ax, Y, esterno) / .10), .075 * fr);
      S += .05 * elipse(ax, Y, 0, .828 * H, .13, .13) * fr;
      fixo[i] -= .10 * elipse(ax, Y, 0, .598 * H, .075, .095) * fr;                                     // umbigo

      gordo(elipse(ax, Y, .30, .580 * H, 1.25, .75), .09 * fr);
      gordo(elipse(z, Y, .05, .604 * H, 1.0, .46), .20 * la);
      gordo(elipse(ax, Y, .95, .604 * H, .75, .44), .15 * tr);
      gordo(elipse(z, Y, .0, .672 * H, .95, .36), .13 * la * tr0);
      gordo(elipse(ax, Y, .85, .675 * H, .75, .34), .11 * tr * tr0);
      if (!fem) gordo(elipse(ax, Y, .78, .727 * H, .62, .46), .24 * fr * tr0);
      const dobraC = (yd, larg, prof, masc) => { G -= prof * sino((y - yd) * H / larg) * masc; };
      dobraC(.638 - .006 * Math.cos(z), .065, .075, Math.max(la, tr * ss(.15, .6, ax)));
      dobraC(.703 + .010 * ss(.4, 1.3, ax), .06, .05, Math.max(la * .8, tr * ss(.3, .8, ax)) * tr0);
      if (!fem) dobraC(.700 + .016 * ss(.6, 1.35, ax), .06, .085, fr * ss(.25, .60, ax) * (1 - ss(1.15, 1.5, ax)) * tr0);
      gordo(elipse(ax, Y, 0, .868 * H, .42, .22), .13 * fr);                                            // papada
    }

    // ---- pernas
    if (y < .53) {
      const u = ax - eixo(Y, 0), dz = z - eixo(Y, 2), alto = 1 - ss(.495, .53, y), fora = ss(.1, .6, nx), den = ss(.1, .6, -nx);
      const vira = -.09;    // os músculos seguem a inclinação do fêmur
      mais(elipse(u, Y, .03, .415 * H, .27, 1.55, vira), .10 * fr * alto);
      mais(elipse(u, Y, .43, .400 * H, .27, 1.45, vira), .11 * Math.max(fr, fora) * alto);
      mais(elipse(u, Y, -.29, .335 * H, .23, .50, .25), .15 * Math.max(fr, den * ss(-.3, .2, dz)));
      mais(elipse(u, Y, .33, .330 * H, .16, .38, -.2), .09 * fr);
      mais(elipse(u, Y, -.42, .455 * H, .26, .75, -.2), .07 * Math.max(fr, den) * alto);
      mais(elipse(u, Y, .22, .395 * H, .23, 1.35), .10 * tr * alto);
      mais(elipse(u, Y, -.20, .395 * H, .23, 1.35), .10 * tr * alto);
      const pat = elipse(u, Y, -.02, .296 * H, .24, .34);
      mais(pat, .045 * fr);
      fixo[i] += .02 * pat * fr;
      S += .05 * (elipse(u, Y, -.27, .290 * H, .11, .22) + elipse(u, Y, .27, .290 * H, .11, .22)) * fr;
      S += .05 * elipse(u, Y, 0, .285 * H, .20, .30) * tr;
      mais(elipse(u, Y, -.21, .212 * H, .25, .74, .06), .15 * Math.max(tr, den * .9));
      mais(elipse(u, Y, .20, .222 * H, .23, .66, -.05), .13 * Math.max(tr, fora * .8));
      S += .035 * sino(u / .10) * tr * ss(.15, .18, y) * (1 - ss(.255, .28, y));
      mais(elipse(u, Y, .14, .190 * H, .13, .95, -.06), .06 * fr);
      fixo[i] += .02 * sino((u + .03) / .06) * fr * ss(.06, .10, y) * (1 - ss(.24, .27, y));  // canela

      gordo(elipse(u, Y, -.30, .425 * H, .50, 1.0), .16 * Math.max(den, fr * .5) * alto);
      gordo(elipse(u, Y, .30, .455 * H, .50, .95), .11 * fora * alto);
      gordo(elipse(u, Y, -.24, .318 * H, .34, .34), .14 * Math.max(den, fr));
      G -= .05 * sino((y - .272) * H / .07) * fr;
      gordo(elipse(u, Y, 0, .205 * H, .55, .85), .07);
      G -= .05 * sino((y - .062) * H / .08);
    }

    // ---- braços
    if (br > .25) {
      const p = [ax, Y, z], bb = ss(.28, .62, br), [t, a, L] = volta(p, ombro, cotovelo), [t2, a2, L2] = volta(p, cotovelo, punho), r = .46;
      const A = (tc, ac, rt, ra, inc = 0) => { const w = (t - tc) * L, g = dAng(a, ac) * Math.PI / 180 * r; return cupula((w / rt) ** 2 + ((g + inc * w) / ra) ** 2); };
      const B = (tc, ac, rt, ra) => cupula(((t2 - tc) * L2 / rt) ** 2 + (dAng(a2, ac) * Math.PI / 180 * .36 / ra) ** 2);
      const sup = 1 - ss(.93, 1.03, t);
      mais(A(.14, 88, .72, .30), .15 * bb * sup); mais(A(.13, 28, .62, .27), .13 * bb * sup); mais(A(.13, 150, .62, .27), .13 * bb * sup);
      mais(A(.64, 2, .66, .31), .17 * bb * sup); mais(A(.70, 62, .50, .17), .08 * bb * sup);
      mais(A(.52, 142, .78, .27), .14 * bb * sup); mais(A(.50, -142, .85, .30), .13 * bb * sup);
      if (t > .85) {
        const i2 = ss(.86, .98, t);
        mais(B(.24, 48, .62, .22), .11 * i2); mais(B(.27, -50, .75, .26), .10 * i2); mais(B(.30, 135, .75, .22), .10 * i2);
      }
      gordo(A(.48, -110, 1.0, .55), .16 * bb * sup); gordo(A(.42, 130, 1.0, .50), .09 * bb * sup);
      G -= .05 * sino((t - 1) * L / .08) * bb * ss(-.2, .5, nz);
      gordo(B(.30, 0, .9, .9), .05 * ss(.9, 1, t));
    }
    mus[i] = (M - S) * s;
    gor[i] = G;
  }
  return { mus, gor, fixo };
}

/**
 * Média com os vizinhos, `voltas` vezes. Usada para alisar o relevo e para
 * tirar dele a parte larga (o volume geral quem dá é o ajuste às medidas): o
 * que sobra sobe e desce em torno de zero, e a volta da fita quase não muda.
 * `viz` = [início, vizinhos] por vértice.
 */
export function alisar(h, [ini, viz], voltas, peso) {
  let a = Float32Array.from(h), b = new Float32Array(h.length);
  for (let k = 0; k < voltas; k++) {
    for (let i = 0; i < a.length; i++) {
      let s = 0; const j0 = ini[i], j1 = ini[i + 1];
      for (let j = j0; j < j1; j++) s += a[viz[j]];
      b[i] = j1 > j0 ? a[i] * (1 - peso) + s / (j1 - j0) * peso : a[i];
    }
    [a, b] = [b, a];
  }
  return a;
}

/**
 * Percentual de gordura usado só no desenho. Com as dobras, vem do cálculo da
 * tela; com a cintura, da fórmula de Woolcott e Bergman (2018), que usa altura
 * e cintura e não confunde músculo com gordura como o IMC; senão, pelo IMC.
 */
export function gorduraVisual(e, sexo, calculada) {
  if (calculada && calculada.dobras) return calculada.v;
  if (e.ci > 0) return lim((sexo === 'f' ? 76 : 64) - 20 * e.alt / e.ci, 4, 60);
  if (calculada) return calculada.v;
  return lim(1.2 * e.peso / (e.alt / 100) ** 2 - (sexo === 'f' ? 0 : 11), 6, 55);
}

/** Intensidade de músculo e de gordura (0 a 1) para o percentual e a musculatura do ajuste (-1 a 1). */
export function quanto(sexo, pct, musculatura = 0) {
  const f = sexo === 'f', seco = 1 - ss(f ? 15 : 7, f ? 33 : 24, pct), forte = lim(.66 + .50 * musculatura, .3, 1.1);
  return { mus: seco * forte, gor: ss(f ? 25 : 16, f ? 48 : 38, pct) };
}

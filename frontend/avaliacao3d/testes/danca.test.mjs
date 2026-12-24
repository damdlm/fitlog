// Macarena: a coreografia vale para qualquer corpo, sem salto entre quadros e sem braço dentro do tronco.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { Vector3 } from 'three';
import { Malha } from '../corpo.js';
import { Rig, nomePose, ORDEM, BOTOES } from '../pose.js';
import { quadro } from '../danca.js';

const CORPOS = {
  f: [{ peso: 48, alt: 167, tx: 79, ci: 60, ba: 65, qd: 84 }, { peso: 63, alt: 164, tx: 91, ci: 73, ba: 82, qd: 99 }, { peso: 108, alt: 164, tx: 122, ci: 112, ba: 124, qd: 130 }],
  m: [{ peso: 56, alt: 176, tx: 84, ci: 68, ba: 70, qd: 85 }, { peso: 82, alt: 179, tx: 109, ci: 79, ba: 81, qd: 97 }, { peso: 128, alt: 175, tx: 128, ci: 128, ba: 135, qd: 126 }],
};
const malhas = {};
for (const s of 'fm') malhas[s] = await Malha.carregar(JSON.parse(fs.readFileSync(new URL(`../../../static/data/avaliacao3d/corpo-${s}.json`, import.meta.url))), s);

// o que cena.js entrega ao esqueleto: superfície do tronco (aqui, direto da malha)
function montar(sexo, ev) {
  const m = malhas[sexo], v = m.misturar(m.ajustar(ev).p), e = m.escala(v, ev.alt), n = m.n, r = new Rig(m), T = [];
  for (let i = 0; i < m.nb; i++) if (m.aL[i] <= 40 && m.aR[i] <= 40) T.push([v[i] * e.k, (v[n + i] - e.y0) * e.k, v[2 * n + i] * e.k]);
  r.repouso(v, e, ev.alt, (a, b) => Math.max(...T.filter(p => p[1] / ev.alt > a && p[1] / ev.alt < b).map(p => Math.abs(p[0]))));
  const perto = (x, y, d) => T.filter(p => Math.abs(p[0] - x) < d && Math.abs(p[1] - y) < d);
  r.frente = (x, y) => Math.max(-99, ...perto(x, y, 3).map(p => p[2]));
  r.pele = (x, y, s) => ({ c: new Vector3(x, y, s * Math.max(...perto(x, y, 5).map(p => p[2] * s))), n: new Vector3(0, 0, s) });
  r.aperto = 1;
  return r;
}
const pontos = r => ['wrist.L', 'wrist.R', 'lowerarm01.L', 'lowerarm01.R', 'head', 'foot.L', 'foot.R'].map(k => r.p[r.i[k]].clone());
const em = (r, b) => { const P = quadro(r, b); r.aplicar(P, 0, false); return P; };

for (const sexo of 'fm') {
  test(`${sexo}: Macarena sem saltos e com cada mão no lugar`, () => {
    for (const ev of CORPOS[sexo]) {
      const r = montar(sexo, ev), H = ev.alt, i = r.i;
      let antes = null;
      for (let b = 0; b < 33; b += .02) {
        em(r, b);
        const p = pontos(r);
        assert.ok(p.every(q => Number.isFinite(q.x + q.y + q.z)), `tempo ${b}`);
        if (antes) p.forEach((q, k) => assert.ok(q.distanceTo(antes[k]) < 8, `tempo ${b.toFixed(2)}: ponto ${k} saltou`));
        antes = p;
      }
      const mao = s => r.p[i['wrist.' + s]], ombro = s => r.p[i['upperarm01.' + s]];
      em(r, 3.9);
      for (const s of 'LR') assert.ok(mao(s).z - ombro(s).z > .22 * H && Math.abs(mao(s).y - ombro(s).y) < .06 * H, 'braços à frente');
      em(r, 5.9);
      for (const s of 'LR') assert.ok(Math.abs(mao(s).y - ombro(s).y) < .1 * H && r.p[i['lowerarm01.' + s]].z > r.p[i.spine01].z + 5, 'mãos nos ombros');
      em(r, 7.9);
      for (const s of 'LR') assert.ok(mao(s).y > ombro(s).y + 3 && mao(s).z < r.p[i.head].z + 6, 'mãos na cabeça');
      em(r, 11.9);
      for (const s of 'LR') assert.ok(mao(s).y < .62 * H && mao(s).z < r.p[0].z + 4, 'mãos atrás');
    }
  });
}

test('a volta se repete, girando um quarto; no Comparar não gira', () => {
  const r = montar('f', CORPOS.f[1]);
  for (const b of [2.5, 9.3, 15.6]) {
    const a = em(r, 16 + b), pa = pontos(r), c = em(r, 32 + b), pc = pontos(r);
    assert.ok(Math.abs(c.yaw - a.yaw - 90) < 1e-9);
    pa.forEach((p, k) => assert.ok(p.distanceTo(pc[k]) < 1e-6));
    assert.equal(quadro(r, 32 + b, false).yaw, 0);
  }
});

test('nomes das poses por gênero e dança fora do automático', () => {
  assert.equal(nomePose('descontraida', 'f'), 'Descontraída');
  assert.equal(nomePose('descontraida', 'm'), 'Descontraído');
  assert.equal(nomePose('macarena', 'm'), 'Macarena');
  assert.ok(!ORDEM.includes('macarena') && BOTOES.includes('macarena'));
});

test('troca de pose sem tranco, mesmo interrompida no meio ou saindo da dança', () => {
  for (const sexo of 'fm') {
    const r = montar(sexo, CORPOS[sexo][1]);
    const mede = P => { r.aplicar(P, 0, false); return pontos(r); };
    const anda = (a, b, ate = 1) => {
      let antes = mede(typeof a === 'string' ? r.pronta(a) : a), P;
      for (let t = 0; t <= ate + 1e-9; t += .01) {
        P = r.misturar(a, b, t);
        const p = mede(P);
        p.forEach((q, k) => assert.ok(Number.isFinite(q.x + q.y + q.z) && q.distanceTo(antes[k]) < 6, `${sexo}: ponto ${k} saltou em ${t.toFixed(2)}`));
        antes = p;
      }
      if (ate === 1) mede(r.pronta(b)).forEach((q, k) => assert.ok(q.distanceTo(antes[k]) < .01, `${sexo}: não chega na pose`));
      return P;
    };
    anda('natural', 'forca');
    anda(anda('forca', 'natural', .45), 'forca');
    anda(quadro(r, 7.3), 'natural');
  }
});

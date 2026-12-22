// Relevo de músculo e gordura: é só desenho, e não pode deformar o corpo.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Malha } from '../corpo.js';
import { esculpir, gorduraVisual, quanto } from '../relevo.js';

for (const sexo of 'fm') {
  test(`${sexo}: relevo finito, discreto e igual dos dois lados`, async () => {
    const m = await Malha.carregar(JSON.parse(readFileSync(new URL(`../../../static/data/avaliacao3d/corpo-${sexo}.json`, import.meta.url))), sexo);
    const v = m.neutro, n = m.n, X = [], N = new Float32Array(m.nb * 6);
    // cada ponto e o seu espelho: o relevo tem de ser o mesmo
    for (const s of [1, -1]) for (let i = 0; i < m.nb; i++) {
      X.push([v[i] * s, (v[n + i] - m.y0) / m.H, v[2 * n + i], Math.max(m.aL[i], m.aR[i]) / 255]);
      const k = (X.length - 1) * 3, L = Math.hypot(v[i], v[2 * n + i]) || 1;
      N[k] = v[i] * s / L; N[k + 2] = v[2 * n + i] / L;
    }
    const r = esculpir(m, X, N);
    for (const [nome, h, max] of [['mus', r.mus, .25], ['gor', r.gor, .30], ['fixo', r.fixo, .12]]) {
      let usados = 0;
      for (let i = 0; i < m.nb; i++) {
        assert.ok(Number.isFinite(h[i]) && Math.abs(h[i]) <= max, `${nome} ${h[i]}`);
        assert.ok(Math.abs(h[i] - h[i + m.nb]) < 1e-5, `${nome} assimétrico`);
        if (h[i]) usados++;
        if (X[i][1] > .905) assert.equal(h[i], 0, 'mexeu no rosto');
      }
      assert.ok(usados > 20, nome);
    }
  });
}

test('menos gordura marca mais músculo; mais gordura marca mais dobra', () => {
  for (const s of 'fm') {
    let a = { mus: 9, gor: -1 };
    for (let p = 4; p <= 60; p += 2) {
      const q = quanto(s, p, 0);
      assert.ok(q.mus <= a.mus && q.gor >= a.gor && q.mus >= 0 && q.gor <= 1); a = q;
    }
    assert.ok(quanto(s, 15, .8).mus > quanto(s, 15, -.8).mus);
  }
});

test('% do desenho: dobras valem mais que a cintura, que vale mais que o IMC', () => {
  const forte = { peso: 95, alt: 180, ci: 84 };                             // IMC 29,3 com cintura fina
  assert.equal(gorduraVisual(forte, 'm', { v: 11, dobras: true }), 11);
  assert.ok(Math.abs(gorduraVisual(forte, 'm', { v: 26, dobras: false }) - 21.1) < .1);
  assert.equal(gorduraVisual({ peso: 95, alt: 180 }, 'm', { v: 26, dobras: false }), 26);
  for (const e of [{ peso: 30, alt: 230, ci: 40 }, { peso: 300, alt: 120, ci: 180 }, { peso: 60, alt: 165 }]) for (const s of 'fm') {
    const v = gorduraVisual(e, s, null); assert.ok(v >= 4 && v <= 60);
  }
});

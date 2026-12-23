// O corpo 3D precisa ter as medidas digitadas: simula centenas de corpos.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { Malha, MEDIDAS, SEIOS, completar } from '../corpo.js';

let semente = 7;
const sorte = () => (semente = semente * 16807 % 2147483647) / 2147483647;
const entre = (a, b) => a + sorte() * (b - a);
const malhas = {};
for (const s of 'fm') malhas[s] = await Malha.carregar(JSON.parse(readFileSync(new URL(`../../../static/data/avaliacao3d/corpo-${s}.json`, import.meta.url))), s);

for (const sexo of 'fm') {
  test(`${sexo}: 150 corpos coerentes ficam com as medidas digitadas`, () => {
    const erros = [];
    for (let i = 0; i < 150; i++) {
      const alt = Math.round(entre(145, 200)), e = { alt, peso: entre(16, 45) * (alt / 100) ** 2 };
      const tipico = completar(e, sexo).alvo, fator = 1 + entre(-.04, .04);
      MEDIDAS.forEach((k, j) => { if (sorte() > .2) e[k] = tipico[j] * (fator + entre(-.02, .02)); });
      const r = malhas[sexo].ajustar(e);
      assert.ok([...r.p, ...r.medido].every(Number.isFinite));
      MEDIDAS.forEach((k, j) => { if (e[k] && k !== 'an') erros.push(Math.abs(r.medido[j] - e[k])); });
    }
    erros.sort((a, b) => a - b);
    const p95 = erros[Math.floor(erros.length * .95)];
    assert.ok(p95 < 1, `erro p95 ${p95.toFixed(2)} cm`);
  });

  test(`${sexo}: valores absurdos dentro das faixas não travam nem geram NaN`, () => {
    const L = { tx: [50, 180], ci: [40, 180], ba: [45, 190], qd: [55, 190], cx: [25, 110], pt: [18, 70], br: [14, 70], an: [12, 50] };
    for (let i = 0; i < 60; i++) {
      const e = { peso: entre(30, 300), alt: entre(120, 230) };
      for (const k of MEDIDAS) if (sorte() > .4) e[k] = entre(...L[k]);
      const r = malhas[sexo].ajustar(e);
      assert.ok([...r.p, ...r.medido].every(x => Number.isFinite(x)) && r.medido.every(x => x > 5), JSON.stringify(e));
    }
  });

  test(`${sexo}: aumentar a cintura aumenta a cintura do corpo`, () => {
    let antes = 0;
    for (let ci = 60; ci <= 110; ci += 5) {
      const v = malhas[sexo].ajustar({ peso: 50 + (ci - 60) * 1.1, alt: 168, ci }).medido[MEDIDAS.indexOf('ci')];
      assert.ok(v > antes); antes = v;
    }
  });
}

// A medida tem de valer no ponto certo do corpo, não só na altura da fita.
for (const sexo of 'fm') {
  test(`${sexo}: cintura e quadril digitados são o ponto mais estreito e o mais largo do corpo`, () => {
    for (const [peso, ci, ba, qd] of [[62, 70, 78, 98], [80, 88, 99, 111], [78, 84, 87, 98]]) {
      const m = malhas[sexo], r = m.ajustar({ peso, alt: 170, ci, ba, qd }), v = m.misturar(r.p), e = m.escala(v, 170);
      const volta = (k, t) => m.fita(v, k, e, false, t), faixa = (a, b) => Array.from({ length: 12 }, (_, i) => a + (b - a) * i / 11);
      const menor = Math.min(...faixa(.62, .68).map(t => volta('ci', t))), maior = Math.max(...faixa(.485, .54).map(t => volta('qd', t)));
      assert.ok(Math.abs(menor - ci) < 2.5, `${sexo} cintura ${ci}: ${menor.toFixed(1)}`);
      assert.ok(Math.abs(maior - qd) < 1.5, `${sexo} quadril ${qd}: ${maior.toFixed(1)}`);
    }
  });

  test(`${sexo}: cintura e abdômen variam separados`, () => {
    for (const [ci, ba] of [[80, 84], [80, 100], [92, 94], [86, 104]]) {
      const r = malhas[sexo].ajustar({ peso: 80, alt: 172, ci, ba });
      assert.ok(Math.abs(r.medido[1] - ci) < .6 && Math.abs(r.medido[2] - ba) < .6, `${ci}/${ba}: ${r.medido[1].toFixed(1)}/${r.medido[2].toFixed(1)}`);
    }
  });
}

test('seios P, M e G: mesmo tórax, volume diferente na frente e costas menores', () => {
  const m = malhas.f, ev = { peso: 62, alt: 164, tx: 92, ci: 70, qd: 97 }, frente = [], costas = [];
  for (const s of SEIOS) {
    m.seio = s; const r = m.ajustar(ev), v = m.misturar(r.p), n = m.n, e = m.escala(v, 164);
    assert.ok(Math.abs(r.medido[0] - 92) < .3, `tórax ${r.medido[0]}`);
    let f = -9, c = 9;
    for (let i = 0; i < m.nb; i++) if (m.aL[i] < 40 && m.aR[i] < 40 && Math.abs((v[n + i] - e.y0) / e.H - .735) < .02) { f = Math.max(f, v[2 * n + i]); c = Math.min(c, v[2 * n + i]); }
    frente.push(f); costas.push(-c);
  }
  m.seio = 0;
  assert.ok(frente[0] + .1 < frente[1] && frente[1] + .1 < frente[2], frente.join());
  assert.ok(costas[2] <= costas[0] + .02, costas.join());
});

test('as mesmas medidas desenham sempre o mesmo corpo, em poucas medições', () => {
  const e = { peso: 62, alt: 164, ci: 68, qd: 95 }, m = malhas.f, um = m.ajustar(e).p;
  m.ajustar({ peso: 110, alt: 170, ci: 120 });
  let n = 0; const medir = m.medir.bind(m); m.medir = (...a) => { n++; return medir(...a); };
  assert.deepEqual(m.ajustar(e).p, um);
  delete m.medir;
  assert.ok(n < 160, `${n} medições: o ajuste ficou caro para o celular`);
});

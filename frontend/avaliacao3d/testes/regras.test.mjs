// node --test frontend/avaliacao3d/testes/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { FAIXAS, ler, conferir, conferirConjunto } from '../valida.js';
import { idade, imc, gordura, faixaImc, faixaRce, faixaRcq, faixaGord, rotulos, arred } from '../calc.js';

const ANT = { data: '2026-06-01', peso: 62, alt: 164, tx: 87, ci: 68, ba: 76, qd: 95, cx: 52, pt: 36, br: 26.5, an: 22, dTr: 14 };
const ctx = (x = {}) => ({ anterior: ANT, sexo: 'f', peso: 62, alt: 164, data: '2026-07-01', idade: 30, ...x });
const novo = (x = {}) => ({ anterior: {}, sexo: 'f', peso: 62, alt: 164, data: '2026-07-01', idade: 30, ...x });

test('lê número com vírgula, ponto e unidade; recusa o resto', () => {
  for (const [t, v] of [['64,5', 64.5], ['64.5', 64.5], [' 64 ', 64], ['64,5 cm', 64.5], ['61kg', 61], ['1,70 m', 1.7]]) assert.equal(ler(t), v);
  for (const t of ['', 'abc', '6,1,5', '-60', '1e2', '60-61', 'NaN', '٦٤', '6 4', ',5', '64,', null, undefined]) assert.equal(ler(t), null, String(t));
});

test('vírgula esquecida ou no lugar errado vem com a sugestão certa', () => {
  assert.equal(conferir('ci', '645', novo()).sugestao, 64.5);
  assert.equal(conferir('ci', '6,45', novo()).sugestao, 64.5);
  assert.equal(conferir('peso', '615', ctx()).sugestao, 61.5);
  assert.equal(conferir('br', '265', ctx()).sugestao, 26.5);
  for (const t of ['1,64', '1.64', '1,64 m']) assert.equal(conferir('alt', t, novo()).sugestao, 164);
  assert.equal(conferir('peso', '9999', ctx()).sugestao, undefined);
});

test('faixas: aceita as pontas, recusa logo fora', () => {
  for (const [k, [a, b]] of Object.entries(FAIXAS)) {
    for (const v of [a, b]) assert.ok(!conferir(k, String(v), {})?.erro, `${k} ${v}`);
    for (const v of [a - .1, b + .1]) assert.ok(conferir(k, String(arred(v, 1)), {}).erro, `${k} ${v}`);
  }
});

test('só peso e altura são obrigatórios', () => {
  for (const k in FAIXAS) assert.equal(!!conferir(k, '  ', {})?.erro, k === 'peso' || k === 'alt');
});

test('diferença grande da anterior pede conferência; mudança comum não', () => {
  assert.equal(conferir('ci', '66', ctx()), null);
  assert.equal(conferir('ci', '86', ctx()).erro, false);
  assert.ok(conferir('ci', '86', ctx()) && !conferir('ci', '82', ctx({ data: '2027-12-01' })));   // o prazo conta
  assert.ok(conferir('alt', '168', ctx()));
  assert.equal(conferir('alt', '168', ctx({ idade: 14, data: '2026-12-01' })), null);              // adolescente cresce
  assert.ok(conferir('alt', '160', ctx({ idade: 14 })));                                            // mas não encolhe
  assert.equal(conferir('dTr', '17', ctx()), null);
  assert.ok(conferir('dTr', '41', ctx()));                                                          // 14 trocado
});

test('primeira avaliação compara com o esperado para peso e altura', () => {
  assert.equal(conferir('ci', '70', novo()), null);
  assert.ok(conferir('ci', '107', novo()));
  assert.equal(conferir('ci', '107', novo({ peso: 105 })), null);
  assert.equal(conferir('ci', '107', { anterior: {}, sexo: 'f' }), null);                          // sem peso e altura não opina
});

test('valores que não combinam entre si', () => {
  const m = e => conferirConjunto({ ...ANT, ...e });
  assert.deepEqual(m({}), []);
  assert.match(m({ br: 22, an: 26.5 })[0].msg, /Antebraço \(26,5\) maior que braço \(22\)/);
  assert.match(m({ cx: 36, pt: 52 })[0].msg, /Panturrilha/);
  assert.equal(conferirConjunto({ peso: 300, alt: 130 })[0].erro, true);
  assert.equal(conferirConjunto({ peso: 140, alt: 160 })[0].erro, false);
  assert.deepEqual(conferirConjunto({ peso: 62 }), []);
});

test('% de gordura: valores calculados à parte, com as equações publicadas', () => {
  const perto = (a, b) => assert.ok(Math.abs(a - b) < .02, `${a} != ${b}`);
  perto(gordura({ data: '2026-12-10', peso: 77, alt: 178, dPe: 16, dAb: 20, dCx: 18 }, { sexo: 'm', nasc: '1994-05-12' }).v, 16.468);
  perto(gordura({ data: '2026-12-05', peso: 59, alt: 164, dTr: 14, dSi: 13, dCx: 21 }, { sexo: 'f', nasc: '1998-03-02' }).v, 19.981);
  perto(gordura({ data: '2026-12-05', peso: 70, alt: 175 }, { sexo: 'm', nasc: '1996-01-01' }).v, 18.13);
});

test('mais dobra nunca dá menos gordura, e o resultado fica num intervalo possível', () => {
  for (const [sexo, ks] of [['m', ['dPe', 'dAb', 'dCx']], ['f', ['dTr', 'dSi', 'dCx']]]) for (const nasc of ['2008-01-01', '1986-01-01', '1940-01-01']) {
    let antes = 0;
    for (let d = 2; d <= 80; d += .5) {
      const v = gordura({ data: '2026-12-01', peso: 70, alt: 170, ...Object.fromEntries(ks.map(k => [k, d])) }, { sexo, nasc }).v;
      assert.ok(v >= antes && v >= 3 && v < 60, `${sexo} ${d}: ${v}`); antes = v;
    }
  }
});

test('duas dobras não bastam e menor de 18 não tem %', () => {
  assert.equal(gordura({ data: '2026-12-05', peso: 59, alt: 164, dTr: 14, dSi: 13 }, { sexo: 'f', nasc: '1998-03-02' }).dobras, false);
  assert.equal(gordura({ data: '2026-12-05', peso: 59, alt: 164 }, { sexo: 'f', nasc: '2008-12-06' }), null);
  assert.ok(gordura({ data: '2026-12-06', peso: 59, alt: 164 }, { sexo: 'f', nasc: '2008-12-06' }));
});

test('idade, IMC e cortes das faixas', () => {
  assert.equal(idade('2000-02-29', '2026-02-28'), 25);
  assert.equal(idade('2000-02-29', '2026-03-01'), 26);
  assert.equal(arred(imc({ peso: 70, alt: 175 }), 1), 22.9);
  assert.deepEqual([18.4, 18.5, 24.9, 25, 29.9, 30].map(v => faixaImc(v)[1]), ['azul', 'verde', 'verde', 'amarelo', 'amarelo', 'vermelho']);
  assert.deepEqual([.39, .4, .49, .5, .6].map(v => faixaRce(v)[1]), ['azul', 'verde', 'verde', 'amarelo', 'vermelho']);
  assert.deepEqual([faixaRcq(.89, 'm')[1], faixaRcq(.9, 'm')[1], faixaRcq(.84, 'f')[1], faixaRcq(.85, 'f')[1]], ['verde', 'amarelo', 'verde', 'amarelo']);
  assert.ok(faixaGord(3, 'm') && faixaGord(60, 'f'));
});

test('textos do gráfico: sempre o último, e nunca encostados', () => {
  assert.deepEqual([...rotulos([], 50)], []);
  assert.deepEqual([...rotulos([10], 50)], [0]);
  assert.deepEqual([...rotulos([10, 30], 50)], [1]);
  const xs = Array.from({ length: 300 }, (_, i) => i * 1.6), r = [...rotulos(xs, 50)].sort((a, b) => a - b);
  assert.ok(r.includes(0) && r.includes(299)); r.slice(1).forEach((v, i) => assert.ok(xs[v] - xs[r[i]] >= 50));
});

test('as faixas são as mesmas do servidor', () => {
  const py = readFileSync(new URL('../../../services/avaliacao_fisica_service.py', import.meta.url), 'utf8');
  const s = Object.fromEntries([...py.matchAll(/'(\w+)': \('[^']+', (\d+), (\d+), '\wm'\)/g)].map(m => [m[1], [+m[2], +m[3]]]));
  const { peso, ...resto } = FAIXAS;
  assert.deepEqual(s, resto); assert.deepEqual(peso, [30, 300]);
});

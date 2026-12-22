// Regras de digitação da Avaliação Física. Sem tela: testado por testes/*.test.mjs.
//
// Dois níveis:
// - erro: não salva (texto que não é número, fora da faixa). Pode vir com uma
//   sugestão ("Faltou a vírgula? 64,5") que a tela oferece num toque.
// - aviso: possível, mas improvável. A tela pede para conferir antes de salvar.
//
// FAIXAS é a mesma do servidor (services/avaliacao_fisica_service.py).
import { MEDIDAS, completar } from './corpo.js';

export const FAIXAS = {
  peso: [30, 300], alt: [120, 230],
  tx: [50, 180], ci: [40, 180], ba: [45, 190], qd: [55, 190],
  cx: [25, 110], pt: [18, 70], br: [14, 70], an: [12, 50],
  dPe: [2, 80], dAb: [2, 80], dCx: [2, 80], dTr: [2, 80], dSi: [2, 80],
};
export const IMC_FAIXA = [9, 110];     // fora disso o servidor também recusa
const IMC_COMUM = [15, 50];
const NOMES = {
  tx: 'tórax', ci: 'cintura', ba: 'abdômen', qd: 'quadril',
  cx: 'coxa', pt: 'panturrilha', br: 'braço', an: 'antebraço',
};
const dobra = k => k.length === 3 && k[0] === 'd';
const br = (v, casas = 1) => Number(v).toLocaleString('pt-BR', { maximumFractionDigits: casas });

/** '64,5' | '64.5' | '64,5 cm' -> 64.5; null se não for um número simples. */
export function ler(texto) {
  const m = /^(\d{1,4}(?:[.,]\d{1,4})?)\s*(?:kg|cm|mm|m)?$/i.exec(String(texto ?? '').trim());
  return m ? parseFloat(m[1].replace(',', '.')) : null;
}

const meses = (de, ate) => Math.max(0, (new Date(ate) - new Date(de)) / 2629800000);

/** Valor esperado para o campo: o da avaliação anterior ou, sem ela, o típico para o peso e a altura. */
function esperado(k, { anterior, sexo, peso, alt }) {
  if (anterior && anterior[k] > 0) return anterior[k];
  const i = MEDIDAS.indexOf(k);
  return i >= 0 && peso > 0 && alt > 0 ? completar({ peso, alt }, sexo).alvo[i] : null;
}

function sugerir(k, x, ctx) {
  const [min, max] = FAIXAS[k], alvo = esperado(k, ctx) ?? (k === 'alt' ? 168 : k === 'peso' ? 75 : null);
  const opcoes = (k === 'alt' ? [x * 100, x / 10] : [x / 10, x * 10, x / 100])
    .map(v => Math.round(v * 1000) / 1000).filter(v => v >= min && v <= max);
  if (alvo == null) return opcoes.length === 1 ? opcoes[0] : null;
  const perto = opcoes.filter(v => Math.abs(v / alvo - 1) < (k === 'peso' ? .6 : .35));
  return perto.sort((a, b) => Math.abs(a - alvo) - Math.abs(b - alvo))[0] ?? null;
}

/**
 * Confere um campo. ctx: { anterior, sexo, peso, alt, data, idade }.
 * Devolve null (certo ou vazio opcional) ou { msg, erro: bool, sugestao? }.
 */
export function conferir(k, texto, ctx = {}) {
  if (String(texto ?? '').trim() === '') {
    return k === 'peso' || k === 'alt' ? { msg: 'Preencha para desenhar o corpo.', erro: true } : null;
  }
  const x = ler(texto);
  if (x == null) return { msg: 'Digite só o número.', erro: true };
  const [min, max] = FAIXAS[k], un = k === 'peso' ? 'kg' : dobra(k) ? 'mm' : 'cm';
  if (x < min || x > max) {
    const sugestao = sugerir(k, x, ctx);
    if (sugestao != null) {
      return { msg: k === 'alt' && x < 3 ? 'A altura é em centímetros.' : 'Confira a vírgula.', erro: true, sugestao };
    }
    return { msg: `Deve ficar entre ${min} e ${max} ${un}.`, erro: true };
  }
  const ant = ctx.anterior && ctx.anterior[k];
  if (ant > 0) {
    const m = meses(ctx.anterior.data || ctx.data, ctx.data || ctx.anterior.data);
    let demais;
    if (k === 'alt') {
      // adulto não muda de altura; adolescente cresce até ~1 cm por mês
      demais = (ctx.idade ?? 30) >= 20 ? Math.abs(x - ant) > 2 : x < ant - 1.5 || x > ant + 2 + m;
    } else if (dobra(k)) {
      demais = Math.abs(x - ant) > 5 && (x > ant * 1.8 || x < ant / 1.8);
    } else {
      demais = Math.abs(x / ant - 1) > Math.min(.3, .09 + .02 * m);
    }
    return demais ? { msg: `Bem diferente da anterior (${br(ant, 3)}).`, erro: false } : null;
  }
  const tipico = MEDIDAS.includes(k) ? esperado(k, ctx) : null;
  if (tipico && Math.abs(x / tipico - 1) > .28) {
    return { msg: `Fora do comum para o seu peso e altura (perto de ${Math.round(tipico)}).`, erro: false };
  }
  return null;
}

/** Confere os valores entre si (números já lidos). Devolve [{ campo, msg, erro }]. */
export function conferirConjunto(e) {
  const r = [];
  if (e.peso > 0 && e.alt > 0) {
    const imc = e.peso / (e.alt / 100) ** 2, texto = `Com ${br(e.peso, 3)} kg e ${br(e.alt)} cm o IMC dá ${br(imc)}.`;
    if (imc < IMC_FAIXA[0] || imc > IMC_FAIXA[1]) r.push({ campo: 'peso', msg: texto + ' Um dos dois está errado.', erro: true });
    else if (imc < IMC_COMUM[0] || imc > IMC_COMUM[1]) r.push({ campo: 'peso', msg: texto, erro: false });
  }
  const maior = (a, b, folga) => {
    if (e[a] > 0 && e[b] > 0 && e[a] > e[b] * folga) {
      const A = NOMES[a], B = NOMES[b];
      r.push({ campo: a, msg: `${A[0].toUpperCase() + A.slice(1)} (${br(e[a])}) maior que ${B} (${br(e[b])}). Os campos estão trocados?`, erro: false });
    }
  };
  maior('an', 'br', 1.03); maior('pt', 'cx', 1); maior('br', 'cx', 1); maior('cx', 'qd', .85);
  maior('ci', 'ba', 1.1); maior('ci', 'qd', 1.35); maior('ci', 'tx', 1.2);
  return r;
}

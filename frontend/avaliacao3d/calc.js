export const idade=(n,d)=>{const a=new Date(n+'T12:00'),b=new Date(d+'T12:00');let i=b.getFullYear()-a.getFullYear();if(b.getMonth()<a.getMonth()||(b.getMonth()===a.getMonth()&&b.getDate()<a.getDate()))i--;return i};
export const arred=(v,c)=>Math.round(v*10**c)/10**c;
export const imc=e=>e.peso/(e.alt/100)**2;
export const DOBRAS={m:[['dPe','Peitoral'],['dAb','Abdominal'],['dCx','Coxa']],f:[['dTr','Tríceps'],['dSi','Supra-ilíaca'],['dCx','Coxa']]};
export function gordura(e,u){const i=idade(u.nasc,e.data);if(i<18)return null;const d=DOBRAS[u.sexo].map(([k])=>e[k]);
  if(d.every(x=>x>0)){// a parábola volta a subir depois do vértice: além dele, mais dobra daria menos gordura
    const s=Math.min(d[0]+d[1]+d[2],u.sexo==='m'?258:215),D=u.sexo==='m'?1.10938-.0008267*s+.0000016*s*s-.0002574*i:1.0994921-.0009929*s+.0000023*s*s-.0001392*i;return{v:Math.max(3,495/D-450),dobras:true}}
  return{v:Math.max(3,Math.min(60,1.2*imc(e)+.23*i-(u.sexo==='m'?10.8:0)-5.4)),dobras:false}}
const cl=(v,l)=>l.find(x=>v<x[0]).slice(1);
export const faixaImc=v=>cl(v,[[18.5,'Abaixo da faixa','azul'],[25,'Na faixa','verde'],[30,'Sobrepeso','amarelo'],[1e9,'Obesidade','vermelho']]);
export const faixaRce=v=>cl(v,[[.4,'Abaixo da faixa','azul'],[.5,'Na faixa','verde'],[.6,'Risco aumentado','amarelo'],[1e9,'Risco alto','vermelho']]);
export const faixaRcq=(v,s)=>v<(s==='m'?.9:.85)?['Na faixa','verde']:['Risco aumentado','amarelo'];
export const faixaGord=(v,s)=>cl(v,s==='m'?[[6,'Muito baixa','azul'],[14,'Atleta','verde'],[18,'Boa forma','verde'],[25,'Média','neutro'],[1e9,'Acima da média','amarelo']]:[[14,'Muito baixa','azul'],[21,'Atleta','verde'],[25,'Boa forma','verde'],[32,'Média','neutro'],[1e9,'Acima da média','amarelo']]);

// Quais pontos do gráfico levam texto: sempre o último e o primeiro, e os que têm espaço entre eles.
export function rotulos(xs,vao){const r=new Set(),n=xs.length;if(!n)return r;r.add(n-1);let dir=xs[n-1];if(n>1&&xs[n-1]-xs[0]>=vao){r.add(0);let esq=xs[0];for(let i=1;i<n-1;i++)if(xs[i]-esq>=vao&&dir-xs[i]>=vao){r.add(i);esq=xs[i]}}return r}

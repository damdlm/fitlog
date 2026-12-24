// Macarena: a coreografia tradicional, 16 tempos por volta, com pulo e um quarto de giro no fim. Cada mão tem uma
// sequência de alvos presos ao corpo (ombro, cabeça, quadril), então funciona em qualquer medida.
import {Vector3 as V,Quaternion as Q} from 'three';
export const BPM=103,VOLTA=16;
const lerp=(a,b,t)=>a+(b-a)*t,suave=t=>{t=Math.max(0,Math.min(1,t));return t*t*(3-2*t)},DUR=.86;
// tempo em que a mão direita sai para cada alvo; a esquerda repete um tempo depois
const PASSOS=[[0,'frente'],[2,'vira'],[4,'ombro'],[6,'cabeca'],[8,'cruza'],[10,'atras']];
// desvio no meio do caminho (cm: para fora, para cima, para a frente), para a mão não atravessar o corpo
const ARCO={frente:[12,3,5],vira:[3,-5,-3],ombro:[10,-6,10],cabeca:[14,6,12],cruza:[28,18,23],atras:[30,-2,4]};

const punho=(a,s,vao)=>{const h=a.h.clone().addScaledVector(a.n,-a.h.dot(a.n)).normalize();return a.c.clone().addScaledVector(a.n,vao).addScaledVector(h,-s.palma*.85)};
// pontos do corpo em repouso onde cada mão pousa: c = ponto, n = para fora da pele, h = dedos, po = cotovelo, osso = quem carrega
function pontos(R,j){const s=R.lado[j],sg=s.sg,H=R.alt,i=R.i,o=R.rest[i['upperarm01.'+(j?'L':'R')]],lq=R.larg(.5,.56),e=(x,y,z)=>new V(x*sg,y,z).normalize(),f=(n,x,y,z)=>new V(n.x*x,n.y*y,n.z*z).normalize();
  const S=R.rest[i['upperarm01.'+s.s]];
  // folga entre o braço (metade de fora do braço, antebraço e punho) e a frente do corpo, em repouso
  const folga=(a,w)=>{const {u,f:g}=R.dobra(s,S,w,a.po),k=S.clone().addScaledVector(u,s.lu);let r=99;for(let t=.55;t<=2.001;t+=.145){const p=t<1?S.clone().addScaledVector(u,s.lu*t):k.clone().addScaledVector(g,s.lf*(t-1));r=Math.min(r,p.z-R.frente(p.x,p.y)-(t<1?H*.004:H*(.024-.007*(t-1))))}return r};
  // o ponto mais longe que o braço alcança sem entrar no peito ou na barriga
  const cabe=(t0,lista,fn,min=0)=>{let me=null,mg=-99;for(const t of lista){const a=fn(t);for(const va of[0,1.2,2.4])for(const pz of[0,.5,1]){const b={...a,vao:a.vao+va,po:a.po.clone().add(new V(0,0,pz*1.6)).normalize()},w=punho(b,s,b.vao+t0),g=folga(b,w);if(g>mg){mg=g;me=b}if(g>=min)return b}}return me};
  const qt=R.pele(sg*lq*.66,H*.528,-1),cb=R.pele(sg*H*.024,R.topo.y-H*.098,-1);
  const T=[0,.15,.3,.45,.6,.75,.9,1],mais=j?0:1.6;
  return{ombro:cabe(mais,T,t=>{const om=R.pele(-sg*Math.abs(o.x)*lerp(.78,.10,t),o.y-H*lerp(.012,.045,t),1);return{c:om.c,n:f(om.n,.5,.6,1),h:e(-.86,.44,-.10),po:e(.30,-.25,.88),osso:'spine01',vao:2.6,mao:'plana'}}),
    cabeca:{c:cb.c,n:f(cb.n,1,.2,1),h:e(-.92,.30,-.12),po:e(.98,-.02,.12),osso:'head',vao:4.2,mao:'apoio'},
    cruza:cabe(mais,T,t=>{const qf=R.pele(-sg*lq*lerp(.70,-.35,t),H*lerp(.550,.61,t),1);return{c:qf.c,n:f(qf.n,.8,.4,1),h:e(-.70,-.70,.0),po:e(.80,-.10,.58),osso:'root',vao:2.8,mao:'plana'}},-1.2),
    atras:{c:qt.c,n:f(qt.n,.7,.4,1),h:e(-.10,-.99,.0),po:e(.78,.05,-.62),osso:'root',vao:2.6,mao:'plana'}}}

// alvo no espaço do corpo já posado
function alvo(R,nome,j,P){const s=R.lado[j],sg=s.sg,S=R.p[R.i['upperarm01.'+s.s]],L=s.lu+s.lf,e=(x,y,z)=>new V(x*sg,y,z).normalize();
  if(nome==='solto'){const b=R.solto(j,S),w=S.clone().addScaledVector(b.u,s.lu).addScaledVector(b.f,s.lf);return{w,h:b.h,pal:b.pal,po:b.u.clone().sub(w.clone().sub(S).normalize().multiplyScalar(.98)).normalize(),mao:'solta'}}
  if(nome==='frente'||nome==='vira'){const q=R.q[R.i.spine01],d=e(-.05,-.02,1).applyQuaternion(q),cima=nome==='vira';return{w:S.clone().addScaledVector(d,L*(cima?.955:.97)),h:e(-.03,cima?-.04:.02,1).applyQuaternion(q),pal:e(cima?.10:-.05,cima?1:-1,0).applyQuaternion(q),po:(cima?e(.25,-1,0):e(.75,-.65,0)).applyQuaternion(q),mao:'leve'}}
  const o=(P.dn||(P.dn={}))[j]||(P.dn[j]=R.pontosDanca(j)),a=o[nome],k=a.osso==='root'?0:R.i[a.osso],q=R.q[k],c=a.c.clone().sub(R.rest[k]).applyQuaternion(q).add(R.p[k]),n=a.n.clone().applyQuaternion(q),h=a.h.clone().applyQuaternion(q);h.addScaledVector(n,-h.dot(n)).normalize();
  // braço esquerdo passa por cima do direito quando os dois cruzam
  const vao=a.vao+(j===0&&(nome==='ombro'||nome==='cruza')?1.6:0);
  return{w:c.addScaledVector(n,vao).addScaledVector(h,-s.palma*.85),h,pal:n.clone().negate(),po:a.po.clone().applyQuaternion(q),mao:a.mao}}

// quadro da dança no tempo b (em tempos da música); gira = um quarto de volta a cada 16 tempos.
// O que tira o jeito de robô: o corpo não para nunca. O peso passa de uma perna para a outra a cada tempo e o joelho
// livre dobra; o tronco responde ao quadril um pouco depois; o ombro acompanha a mão que sai; cotovelo, punho e
// cabeça chegam em instantes diferentes; e a mão passa do ponto e volta quando não vai encostar em nada.
const PI=Math.PI,ANTES=.16,vai=x=>Math.sin(PI*x+.27*Math.sin(2*PI*x)),passa=(t,c)=>{t=suave(t);return 1+(c+1)*(t-1)**3+c*(t-1)**2};
export function quadro(R,b,gira=true){const volta=Math.floor(b/VOLTA),k=b-volta*VOLTA,fp=Math.max(0,k-15),jan=(a,c,l=.7)=>suave((k-a)/l)-suave((k-c)/l);
  const A=.80+.38*jan(11.5,14.5,.9),s=vai(b-.1),tr=vai(b-.26),cb=vai(b-.38),bat=Math.cos(2*PI*b);
  // pulo: agacha, sobe girando e amortece
  const agacha=Math.sin(PI*suave(fp/.36)),ar=Math.max(0,Math.min(1,(fp-.27)/.46)),alto=Math.sin(PI*ar),cai=fp>.66?Math.sin(PI*suave((fp-.66)/.34)):0,q=1-suave((k-14.85)/.35)+suave((k-15.62)/.38);
  const mao=Math.cos(PI*(b-.40)),alcance=jan(-1,10.1),recua=jan(10.1,11.8,.5),cima=jan(6,8.5),frente=jan(8,10.3);
  const P={x:.026*A*s*q,z:(.020*jan(11.6,14.6)*Math.cos(PI*(b-.1))+.004*bat)*q,y:-(1.5+1.3*A)*(.5+.5*bat)*q-5*agacha*(fp<.36?1:0)+8*alto-3.2*cai,yaw:gira?90*(volta+suave((fp-.27)/.48)):0,
    pyaw:7*A*tr*q,tilt:6.2*A*s*q,lado:-9*A*tr*q,torce:-8*A*cb*q+8*mao*alcance-6*mao*recua,bend:-2+1.6*bat*q-4*cima+3.5*frente+5*agacha*(fp<.36?1:0)+4*cai,
    cy:-(6*A*tr*q+4*mao*alcance)-6*mao*alcance*(1-cima),cp:2.6*Math.cos(2*PI*(b-.12))*q-4*cima+3*frente,cr:3.4*A*cb*q,clav:9*cima+1.4*bat,cd:(-4.2*mao*alcance+2.4*A*tr)*q,
    pes:[0,1].map(j=>{const livre=Math.max(0,(j?1:-1)*vai(b-.04))**1.4*A*q;return{x:.024,z:.006*livre,yaw:12-9*livre,pitch:19*livre+20*alto,y:9.5*alto}})};
  R.tronco(P);R.fk();
  P.b=[0,1].map(j=>{const g=b-(j?0:1)+ANTES,vb=Math.floor(g/VOLTA),t=g-vb*VOLTA;let n=0;PASSOS.forEach(([x],i)=>{if(t>=x)n=i});
    const ini=vb>0?'atras':'solto',para=vb<0?'solto':PASSOS[n][1],de=vb<0?'solto':n?PASSOS[n-1][1]:ini,u=(t-PASSOS[n][0])/DUR,ar2=para==='frente'||para==='vira',lado=R.lado[j],
      // mão no ar ainda ondula; mão apoiada, o cotovelo abre e fecha com o balanço
      solta=(X,nome)=>{if(nome==='frente'||nome==='vira'){X.w.y+=1.5*Math.sin(2*PI*(b-.1-j*.08));X.w.x+=1.1*tr;X.h.y+=.10*Math.sin(2*PI*(b-.3-j*.1));X.h.normalize()}else if(nome!=='solto'){X.po.x+=lado.sg*.10*Math.cos(2*PI*(b-.1))+.12*tr;X.po.normalize()}return X},B=solta(alvo(R,para,j,P),para);
    if(u<1&&de!==para){const O=solta(alvo(R,de,j,P),de),c=ARCO[para],p=passa(u,ar2?1.1:0),m=Math.sin(PI*suave(u)),qa=R.giroMao(j,O.h,O.pal),qb=R.giroMao(j,B.h,B.pal);
      O.w.lerp(B.w,p);O.w.x+=c[0]*lado.sg*m;O.w.y+=c[1]*m;O.w.z+=c[2]*m;return R.fechar(j,O.w,O.po.lerp(B.po,suave(u*1.12)).normalize(),qa.slerp(qb,passa(u*1.1-.1,ar2?1.3:.25)),R.dedosEntre(j,O.mao,B.mao,suave(u*1.3-.2)))}
    return R.fechar(j,B.w,B.po,R.giroMao(j,B.h,B.pal),R.dedosEntre(j,B.mao,B.mao,1))});
  return P}
export {pontos};

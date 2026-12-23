// Macarena: a coreografia tradicional, 16 tempos por volta, com pulo e um quarto de giro no fim. Cada mão tem uma
// sequência de alvos presos ao corpo (ombro, cabeça, quadril), então funciona em qualquer medida.
import {Vector3 as V,Quaternion as Q} from 'three';
export const BPM=103,VOLTA=16;
const lerp=(a,b,t)=>a+(b-a)*t,suave=t=>{t=Math.max(0,Math.min(1,t));return t*t*(3-2*t)},DUR=.62;
// tempo em que a mão direita sai para cada alvo; a esquerda repete um tempo depois
const PASSOS=[[0,'frente'],[2,'vira'],[4,'ombro'],[6,'cabeca'],[8,'cruza'],[10,'atras']];
// desvio no meio do caminho (cm: para fora, para cima, para a frente), para a mão não atravessar o corpo
const ARCO={frente:[10,0,6],vira:[0,2,0],ombro:[4,4,4],cabeca:[14,6,12],cruza:[20,4,28],atras:[30,-2,4]};
const REBOLA=[1,-1,1,-1,1,-1,1,-1,1,-1,1,-1,4.4,-4.4,4.4,0];       // para que lado o quadril vai em cada tempo

const punho=(a,s,vao)=>{const h=a.h.clone().addScaledVector(a.n,-a.h.dot(a.n)).normalize();return a.c.clone().addScaledVector(a.n,vao).addScaledVector(h,-s.palma*.85)};
// pontos do corpo em repouso onde cada mão pousa: c = ponto, n = para fora da pele, h = dedos, po = cotovelo, osso = quem carrega
function pontos(R,j){const s=R.lado[j],sg=s.sg,H=R.alt,i=R.i,o=R.rest[i['upperarm01.'+(j?'L':'R')]],lq=R.larg(.5,.56),e=(x,y,z)=>new V(x*sg,y,z).normalize(),f=(n,x,y,z)=>new V(n.x*x,n.y*y,n.z*z).normalize();
  const S=R.rest[i['upperarm01.'+s.s]];
  // folga entre o braço (metade de fora do braço, antebraço e punho) e a frente do corpo, em repouso
  const folga=(a,w)=>{const {u,f:g}=R.dobra(s,S,w,a.po),k=S.clone().addScaledVector(u,s.lu);let r=99;for(let t=.55;t<=2.001;t+=.145){const p=t<1?S.clone().addScaledVector(u,s.lu*t):k.clone().addScaledVector(g,s.lf*(t-1));r=Math.min(r,p.z-R.frente(p.x,p.y)-(t<1?H*.026:H*(.024-.007*(t-1))))}return r};
  // o ponto mais longe que o braço alcança sem entrar no peito ou na barriga
  const cabe=(t0,lista,fn)=>{let me=null,mg=-99;for(const t of lista){const a=fn(t);for(const pz of[0,.5,1]){const b={...a,po:a.po.clone().add(new V(0,0,pz*1.6)).normalize()},w=punho(b,s,b.vao+t0),g=folga(b,w);if(g>mg){mg=g;me=b}if(g>=0)return b}}return me};
  const qt=R.pele(sg*lq*.55,H*.497,-1),cb=R.pele(sg*H*.024,R.topo.y-H*.098,-1);
  const T=[0,.15,.3,.45,.6,.75,.9,1],mais=j?0:1.6;
  return{ombro:cabe(mais,T,t=>{const om=R.pele(-sg*Math.abs(o.x)*lerp(.78,.10,t),o.y-H*lerp(.012,.045,t),1);return{c:om.c,n:f(om.n,.5,.6,1),h:e(-.86,.44,-.10),po:e(.30,-.25,.88),osso:'spine01',vao:2.6,mao:'plana'}}),
    cabeca:{c:cb.c,n:f(cb.n,1,.2,1),h:e(-.92,.30,-.12),po:e(.98,-.02,.12),osso:'head',vao:4.2,mao:'apoio'},
    cruza:cabe(mais,T,t=>{const qf=R.pele(-sg*lq*lerp(.62,-.35,t),H*lerp(.535,.61,t),1);return{c:qf.c,n:f(qf.n,.8,.4,1),h:e(-.70,-.70,.0),po:e(.80,-.10,.58),osso:'root',vao:2.8,mao:'plana'}}),
    atras:{c:qt.c,n:f(qt.n,.7,.4,1),h:e(-.30,-.94,.0),po:e(.72,.05,-.70),osso:'root',vao:2.6,mao:'plana'}}}

// alvo no espaço do corpo já posado
function alvo(R,nome,j,P){const s=R.lado[j],sg=s.sg,S=R.p[R.i['upperarm01.'+s.s]],L=s.lu+s.lf,e=(x,y,z)=>new V(x*sg,y,z).normalize();
  if(nome==='solto'){const b=R.solto(j,S),w=S.clone().addScaledVector(b.u,s.lu).addScaledVector(b.f,s.lf);return{w,h:b.h,pal:b.pal,po:b.u.clone().sub(w.clone().sub(S).normalize().multiplyScalar(.98)).normalize(),mao:'solta'}}
  if(nome==='frente'||nome==='vira'){const q=R.q[R.i.spine01],d=e(-.05,-.02,1).applyQuaternion(q),cima=nome==='vira';return{w:S.clone().addScaledVector(d,L*(cima?.965:.975)),h:e(-.03,cima?-.04:.02,1).applyQuaternion(q),pal:e(cima?.10:-.05,cima?1:-1,0).applyQuaternion(q),po:(cima?e(.25,-1,0):e(.75,-.65,0)).applyQuaternion(q),mao:'plana'}}
  const o=(P.dn||(P.dn={}))[j]||(P.dn[j]=R.pontosDanca(j)),a=o[nome],k=a.osso==='root'?0:R.i[a.osso],q=R.q[k],c=a.c.clone().sub(R.rest[k]).applyQuaternion(q).add(R.p[k]),n=a.n.clone().applyQuaternion(q),h=a.h.clone().applyQuaternion(q);h.addScaledVector(n,-h.dot(n)).normalize();
  // braço esquerdo passa por cima do direito quando os dois cruzam
  const vao=a.vao+(j===0&&(nome==='ombro'||nome==='cruza')?1.6:0);
  return{w:c.addScaledVector(n,vao).addScaledVector(h,-s.palma*.85),h,pal:n.clone().negate(),po:a.po.clone().applyQuaternion(q),mao:a.mao}}

// quadro da dança no tempo b (em tempos da música); gira = um quarto de volta a cada 16 tempos
export function quadro(R,b,gira=true){const volta=Math.floor(b/VOLTA),k=b-volta*VOLTA,i=Math.floor(k),fr=k-i,v=lerp(i?REBOLA[i-1]:0,REBOLA[i],suave(fr/.75)),pulo=i===15?Math.sin(Math.PI*Math.max(0,Math.min(1,(fr-.22)/.6))):0,cima=suave((k-6)/.6)-suave((k-8.4)/.8);
  const P={x:.0066*v,y:pulo*5-1.5*Math.sin(Math.PI*fr)**2*(pulo?0:1)-(i===15&&fr<.22?Math.sin(fr/.22*Math.PI)*1.6:0),z:0,yaw:gira?90*(volta+(i===15?suave((fr-.2)/.62):0)):0,pyaw:0,tilt:1.55*v,lado:-2.4*v,torce:-.5*v,bend:-1,cy:0,cp:i===15?0:1.5*Math.sin(Math.PI*fr),cr:.5*v,clav:11*cima,
    pes:[0,1].map(()=>({x:.020,z:0,yaw:9,pitch:pulo*14,y:pulo*5}))};
  R.tronco(P);R.fk();
  P.b=[0,1].map(j=>{const t=k-(j?0:1);let n=-1;PASSOS.forEach(([x],q)=>{if(t>=x)n=q});const ini=volta?'atras':'solto',de=n>0?PASSOS[n-1][1]:ini,para=n<0?ini:PASSOS[n][1],u=n<0?1:suave((t-PASSOS[n][0])/DUR),B=alvo(R,para,j,P);
    if(u<1&&de!==para){const A=alvo(R,de,j,P),c=ARCO[para],m=Math.sin(Math.PI*u),s=R.lado[j],qa=R.giroMao(j,A.h,A.pal),qb=R.giroMao(j,B.h,B.pal);
      A.w.lerp(B.w,u);A.w.x+=c[0]*s.sg*m;A.w.y+=c[1]*m;A.w.z+=c[2]*m;return R.fechar(j,A.w,A.po.lerp(B.po,u).normalize(),qa.slerp(qb,u),R.dedosEntre(j,A.mao,B.mao,u))}
    return R.fechar(j,B.w,B.po,R.giroMao(j,B.h,B.pal),R.dedosEntre(j,B.mao,B.mao,1))});
  return P}
export {pontos};

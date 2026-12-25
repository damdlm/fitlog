// Corpo paramétrico do FitLog: malha + ajuste às circunferências.
// Malha e formas: MakeHuman (CC0). Código próprio.
export const MEDIDAS=['tx','ci','ba','qd','cx','pt','br','an'];
// Altura da fita em cada volta do tronco (fração da altura), nos pontos da malha: mamilos (na mulher, sobre os
// seios), cintura mais estreita, umbigo e maior volta do quadril. Fora do ponto, a medida digitada saía certa
// numa altura e o corpo ficava maior ou menor logo ao lado (quadril de 98 cm aparecia com 102).
const FR={f:{tx:.737,ci:.652,ba:.605,qd:.505},m:{tx:.725,ci:.640,ba:.603,qd:.492}};
const MEMBRO={cx:[3,4,.42],pt:[4,5,.3],br:[0,1,.55],an:[1,2,.22]}; // juntas (índice) e posição
export const SEIOS=[.26,.46,.70]; // P, M, G: quanto o seio avança, em dm
const PEITO=[.21,.06]; // peitoral do homem, em dm: de base e a mais com muita musculatura
const QUADRIL={f:{desce:.014,cheio:.10,abre:.29,coxa:.10,frente:.24},m:{desce:.006,cheio:.05,abre:.05,coxa:.12,frente:.12}};
const LO=[-1,-1.2,-1.6,-1.6,-1.6,-1.6,-1.6,-1.6,-1.6,-1], HI=[1,1.7,3.6,2.4,3,2,2,2,2,2.2];
const LB=90;const NP=10, REG=[.45,.45,.7,.7,.7,.7,.7,.7,.7,2.2];
const b64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function abrir(s){return new Uint8Array(await new Response(new Blob([b64(s)]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer())}

export class Malha{
  // Pescoço, ombro e axila: o peso dos ossos muda de um vértice para o outro e a pele serrilha com o braço erguido.
  // Média com os vizinhos, só nessa região; ficam os 4 ossos mais fortes de cada ponto.
  _alisarPesos(voltas=6){const {pi,pw,nb,faces:tri}=this,R=new Set(['clavicle','shoulder01','upperarm01'].flatMap(b=>[this.ossos.indexOf(b+'.L'),this.ossos.indexOf(b+'.R')])),zona=new Set(),viz=new Map(),W=new Map();
    const le=i=>{const w=new Map();for(let j=0;j<4;j++)if(pw[i*4+j])w.set(pi[i*4+j],pw[i*4+j]/255);return w};
    for(let i=0;i<nb;i++)for(let j=0;j<4;j++)if(pw[i*4+j]>5&&R.has(pi[i*4+j])){zona.add(i);viz.set(i,new Set());break}
    for(let t=0;t<tri.length;t+=3)for(let k=0;k<3;k++){const v=viz.get(tri[t+k]);if(v){v.add(tri[t+(k+1)%3]);v.add(tri[t+(k+2)%3])}}
    const de=i=>W.get(i)||(W.set(i,le(i)),W.get(i));for(let n=0;n<voltas;n++){const novo=new Map();for(const i of zona){const v=viz.get(i),w=new Map();for(const [b,x] of de(i))w.set(b,x*.4);for(const q of v)for(const [b,x] of de(q))w.set(b,(w.get(b)||0)+x*.6/v.size);novo.set(i,w)}for(const [i,w] of novo)W.set(i,w)}
    for(const i of zona){const l=[...W.get(i)].sort((a,b)=>b[1]-a[1]).slice(0,4),s=l.reduce((a,x)=>a+x[1],0);let r=255;for(let j=3;j>=0;j--){const x=l[j],q=!x?0:j?Math.round(x[1]/s*255):r;pi[i*4+j]=x?x[0]:0;pw[i*4+j]=q;r-=q}}}
  static async carregar(m,sexo){
    const [c,d]=await Promise.all([abrir(m.c),abrir(m[sexo])]);const o=new Malha();
    o.sexo=sexo;o.FR=FR[sexo];o.nb=m.nb;o.nv=m.nb+m.ne;o.n=o.nv+7+m.ossos.length+13;o.j0=o.nv+7;o.ossos=m.ossos;o.pai=m.pai;o.nf=m.nf;
    o.faces=new Uint16Array(c.buffer.slice(0,m.nft*6));
    o.aL=c.subarray(m.nft*6,m.nft*6+o.nv);o.aR=c.subarray(m.nft*6+o.nv,m.nft*6+2*o.nv);
    let p=m.nft*6+2*o.nv;o.pi=c.slice(p,p+4*o.nv);p+=4*o.nv;o.pw=c.slice(p,p+4*o.nv);p+=4*o.nv;o.piscar=new Int16Array(c.buffer.slice(p,p+o.nv*6));o._alisarPesos();
    const h=m.cab[sexo],hb=await abrir(h.d),nh=h.na*h.nr;o.cab={na:h.na,nr:h.nr,n:nh,tri:new Uint16Array(hb.buffer.slice(0,nh*6)),off:new Int16Array(hb.buffer.slice(nh*6,nh*12)),bar:hb.slice(nh*12,nh*15)};
    const a=new Int16Array(d.buffer.slice(0,d.byteLength&~1)),q=o.n*3;
    o.alvos=[];for(let i=0;i*q<a.length;i++){const f=new Float32Array(q),b=a.subarray(i*q,i*q+q);for(let k=0;k<q;k++)f[k]=b[k]/1000;o.alvos.push(f)}
    o._barriga(25);o._separar();o._busto(11);o._quadril(QUADRIL[sexo]);o.seio=sexo==='f'?SEIOS[1]:0;o._neutro();o.seio=0;return o;
  }
  // Barriga: a forma original vem com uma quina em volta do umbigo. Esta é um volume redondo, mais cheio embaixo,
  // que emenda no tronco. O ajuste às medidas usa esta forma.
  _barriga(k){const n=this.n,nb=this.nb,b=this.alvos[0],t=this.alvos[k];let y0=1e9,y1=-1e9;for(let i=0;i<nb;i++){y0=Math.min(y0,b[n+i]);y1=Math.max(y1,b[n+i])}const H=y1-y0,s=(a,c,x)=>{const u=Math.max(0,Math.min(1,(x-a)/(c-a)));return u*u*(3-2*u)};
    for(let i=0;i<nb;i++){const x=b[i],y=(b[n+i]-y0)/H,z=b[2*n+i],Y=(y-.612)*H,r=(x/1.8)**2+(Y/(Y>0?2.35:1.75))**2,f=r<1?(1-r**1.4)**1.8*s(-.55,.75,z)*(1-s(8,110,Math.max(this.aL[i],this.aR[i])))*(1-.65*s(1.0,1.6,Math.abs(x))*s(.69,.74,y)):0;t[i]=x*.26*f;t[n+i]=-.02*f;t[2*n+i]=.80*f}}
  // Cintura e abdômen: duas faixas macias que engrossam ou afinam o tronco em volta do eixo e se misturam aos poucos.
  // As formas originais mexiam uma na outra (erro de até 5 cm); separadas por um corte, faziam um degrau acima do
  // umbigo em quem tem a cintura parecida com o abdômen.
  _separar(){const n=this.n,nb=this.nb,b=this.alvos[0],q=this.FR;let y0=1e9,y1=-1e9;for(let i=0;i<nb;i++){y0=Math.min(y0,b[n+i]);y1=Math.max(y1,b[n+i])}const s=(a,c,x)=>{const u=Math.max(0,Math.min(1,(x-a)/(c-a)));return u*u*(3-2*u)};
    for(const [k,c,cima,baixo,lat] of[[12,q.ci+.006,.052,.040,1],[14,q.ba-.006,.038,.044,.82]]){const A=this.alvos[k],B=this.alvos[k+1];A.fill(0);B.fill(0);
      for(let i=0;i<nb;i++){const t=(b[n+i]-y0)/(y1-y0),w=.17*Math.exp(-(((t-c)/(t>c?cima:baixo))**2))*(1-s(.690,.745,t))*(1-s(8,110,Math.max(this.aL[i],this.aR[i])));if(w<1e-4)continue;const z=b[2*n+i]-.55;B[i]=b[i]*w*lat;B[2*n+i]=z*w;A[i]=-B[i];A[2*n+i]=-B[2*n+i]}}}
  // Peito. A malha original já vem com um par de seios (no homem, dois montes redondos com um sulco fundo no meio),
  // que deformava qualquer volume somado por cima.
  // Primeiro a região vira parede do peito, em todas as formas (cada ponto = média dos vizinhos, com a borda fixa);
  // depois, na mulher, `seio` (P, M ou G) põe um volume redondo; no homem entra o peitoral (`_peitoral`). As
  // costelas se adaptam para a volta bater com o tórax.
  _busto(mais){const {n,nb,faces:F}=this,b=this.alvos[0],B=this.alvos[mais],S=new Float32Array(n*3);let y0=1e9,y1=-1e9;for(let i=0;i<nb;i++){y0=Math.min(y0,b[n+i]);y1=Math.max(y1,b[n+i])}const H=y1-y0,s=(a,c,x)=>{const u=Math.max(0,Math.min(1,(x-a)/(c-a)));return u*u*(3-2*u)},alt=i=>((b[n+i]-y0)/H-.7325)*H;
    const viz=new Map();for(let i=0;i<nb;i++){const x=Math.abs(b[i]),Y=alt(i);if(b[2*n+i]>.15&&x>(this.sexo==='m'?-1:.09)&&Math.max(this.aL[i],this.aR[i])<90&&((x-.74)/(this.sexo==='m'?.64:.86))**2+(Y/(Y>0?1.05:.80))**2<1)viz.set(i,new Set())}
    for(let t=0;t<this.nf*3;t+=3)for(let k=0;k<3;k++){const v=viz.get(F[t+k]);if(v){v.add(F[t+(k+1)%3]);v.add(F[t+(k+2)%3])}}
    // faixa larga em volta da região, alisada cada vez menos: se ela acabasse de repente, faria uma dobra na barriga
    const FAIXAS=9,forca=new Map(),anel=new Map(),nivel=new Uint8Array(n);for(const i of viz.keys()){forca.set(i,.6);nivel[i]=1}
    for(let k=1;k<=FAIXAS;k++)for(let t=0;t<this.nf*3;t+=3){const e=x=>nivel[x]&&nivel[x]<=k;if(e(F[t])||e(F[t+1])||e(F[t+2]))for(let q=0;q<3;q++){const i=F[t+q];if(!nivel[i]){nivel[i]=k+1;forca.set(i,.6*(1-k/(FAIXAS+1))**2)}}}
    for(const i of forca.keys())if(i<nb&&Math.max(this.aL[i],this.aR[i])<150)anel.set(i,new Set());for(let t=0;t<this.nf*3;t+=3)for(let k=0;k<3;k++){const v=anel.get(F[t+k]);if(v){v.add(F[t+(k+1)%3]);v.add(F[t+(k+2)%3])}}
    // vizinhos em vetores corridos: isto roda milhões de vezes ao abrir a página, e com Map e listas ficava 4x mais lento
    const plano=M=>{const id=Uint16Array.from(M.keys()),ini=new Uint32Array(id.length+1),v=[];let c=0;for(const q of M.values()){for(const k of q)v.push(k);ini[++c]=v.length}return{id,ini,v:Uint16Array.from(v)}};
    const alisar=(T,{id,ini,v},vezes,f)=>{for(;vezes--;)for(let c=0;c<id.length;c++){let m=0;const a=ini[c],z=ini[c+1];for(let q=a;q<z;q++)m+=T[v[q]];const i=id[c];T[i]+=f[c]*(m/(z-a)-T[i])}};
    const L=plano(viz),A=plano(anel),fL=new Float64Array(L.id.length).fill(1.75),fA=Float64Array.from(A.id,i=>forca.get(i));
    for(const T of this.alvos)for(let e=0;e<3;e++){const t=T.subarray(e*n,e*n+n);if(!L.id.some(i=>t[i]))continue;alisar(t,L,60,fL);alisar(t,A,10,fA)}
    if(this.sexo==='m')return this._peitoral(B,y0,H,s);
    for(let i=0;i<nb;i++){const x=Math.abs(b[i]),sg=b[i]<0?-1:1,Y=alt(i),r=((x-.80)/(x<.80?.70:.72))**2+((Y-.05)/(Y>.05?1.02:.68))**2;if(r>=1||b[2*n+i]<0)continue;
      // colo desce suave, embaixo é cheio; a passagem entre os dois é gradual, sem degrau
      const f=(1-r)**(.90+.40*s(-.40,.90,Y))*(1-s(40,120,Math.max(this.aL[i],this.aR[i])));S[i]=sg*.20*f;S[n+i]=-.16*f;S[2*n+i]=f}
    this.alvoSeio=this.alvos.push(S)-1;for(let i=0;i<n*3;i++)B[i]=B[i]*.80+S[i]*.15}
  // Peitoral: placa larga e quase plana, do osso do meio até a axila. Desce da clavícula sem degrau e termina embaixo
  // numa borda reta, que sobe para o lado: redondo e com dobra embaixo parece seio.
  _peitoral(B,y0,H,s){const {n,nb}=this,b=this.alvos[0],S=new Float32Array(n*3);
    for(let i=0;i<nb;i++){const x=Math.abs(b[i]),t=(b[n+i]-y0)/H,z=b[2*n+i];if(t<.66||t>.86||z<0)continue;const borda=.692+.034*s(.62,1.55,x);
      const f=(.45+.55*s(.02,.50,x))*(1-s(1.02,1.72,x))*s(borda,borda+.058,t)*(1-s(.750,.850,t))*s(0,.5,z)*(1-s(40,130,Math.max(this.aL[i],this.aR[i])));S[2*n+i]=f;S[i]=(b[i]<0?-1:1)*.10*f}
    this.alvoPeito=this.alvos.push(S)-1;for(let i=0;i<n;i++){const c=i<nb&&b[2*n+i]<.2?s(.2,-.5,b[2*n+i]):0;B[2*n+i]*=1-.45*c-(i<nb?.35*s(.6,1.2,b[2*n+i]):0);B[i]*=1.12}for(let i=0;i<n*3;i++)B[i]+=S[i]*.06}
  // Quadril: na malha original o bumbum fica alto, a lateral desce reta até a coxa e a frente afunda logo abaixo da
  // barriga. A volta do quadril dava o número certo, mas o corpo parecia ter mais barriga que quadril.
  _quadril(f){const n=this.n,nb=this.nb,b=this.alvos[0];let y0=1e9,y1=-1e9;for(let i=0;i<nb;i++){y0=Math.min(y0,b[n+i]);y1=Math.max(y1,b[n+i])}const H=y1-y0,s=(a,c,x)=>{const u=Math.max(0,Math.min(1,(x-a)/(c-a)));return u*u*(3-2*u)},g=(x,c,l)=>Math.exp(-(((x-c)/l)**2));
    const O=[];for(let i=0;i<nb;i++){if(this.aL[i]>40||this.aR[i]>40)continue;const x=b[i],z=b[2*n+i],t=(b[n+i]-y0)/H,ax=Math.abs(x),sg=x<0?-1:1;if(t<.24||t>.68)continue;
      const tras=s(.15,-.55,z),lado=s(.75,1.65,ax),fr=s(.35,1.0,z);
      let dx=0,dy=0,dz=0;
      dy-=f.desce*H*tras*s(.455,.55,t)*(1-s(.56,.66,t));                          // bumbum mais baixo
      dz-=f.cheio*tras*g(t,.512,.046)*g(ax,.75,.60)*.8-f.cheio*.8*tras*g(t,.565,.030);
      dx+=sg*f.abre*lado*g(t,.528,.050);                                          // curva do quadril
      dx-=sg*f.coxa*s(.35,1.5,ax)*s(.28,.40,t)*(1-s(.43,.495,t));                 // coxa afina para baixo
      dz+=f.frente*fr*g(t,.522,.034)*g(x,0,1.3);                                  // baixo ventre
      O.push([i,dx,dy,dz])}
    for(const [i,x,y,z] of O){b[i]+=x;b[n+i]+=y;b[2*n+i]+=z}}
  _neutro(){ // posições neutras e triângulos candidatos de cada medida
    const {n,nb,faces:F}=this;this.neutro=this.misturar(new Float64Array(NP));const v=this.neutro;
    let y0=1e9,y1=-1e9,i0=0,i1=0;for(let i=0;i<nb;i++){const y=v[n+i];if(y<y0){y0=y;i0=i}if(y>y1){y1=y;i1=i}}
    this.y0=y0;this.H=y1-y0;const base=[];for(let i=0;i<nb;i++){const t=(v[n+i]-y0)/this.H;if(t<.012||t>.992)base.push(i)}
    const J=k=>[v[this.nv+k],v[n+this.nv+k],v[2*n+this.nv+k]];
    const usa=new Uint8Array(n);base.forEach(i=>usa[i]=1);for(let k=0;k<7;k++)usa[this.nv+k]=1;
    this.cand={};
    for(const k of MEDIDAS){const l=[];let ok;
      if(this.FR[k])ok=i=>Math.abs((v[n+i]-y0)/this.H-this.FR[k])<.075&&this.aL[i]<LB&&this.aR[i]<LB;
      else{const [a,b,t]=MEMBRO[k],A=J(a),B=J(b),D=B.map((x,j)=>x-A[j]),L=D[0]**2+D[1]**2+D[2]**2,arm=k==='br'||k==='an';
        ok=i=>{if(v[i]<=0||(arm?this.aL[i]<120:this.aL[i]>40))return false;const s=((v[i]-A[0])*D[0]+(v[n+i]-A[1])*D[1]+(v[2*n+i]-A[2])*D[2])/L;return Math.abs(s-t)<.26}}
      const m=new Uint8Array(nb);for(let i=0;i<nb;i++)m[i]=ok(i)?1:0;
      for(let f=0;f<this.nf*3;f+=3)if(m[F[f]]&&m[F[f+1]]&&m[F[f+2]]){l.push(F[f],F[f+1],F[f+2]);usa[F[f]]=usa[F[f+1]]=usa[F[f+2]]=1}
      this.cand[k]=Uint16Array.from(l)}
    const s=[];for(let i=0;i<n;i++)if(usa[i])s.push(i);this.sub=Uint16Array.from(s);this.pontas=Uint16Array.from(base);this.tmp=new Float32Array(n*3);
  }
  coefs(p){const tri=x=>x<0?[-x,1+x,0]:[0,1-x,x],m=tri(p[0]),w=tri(p[1]),c=[[0,1]];
    for(let i=0;i<3;i++)for(let j=0;j<3;j++){const x=m[i]*w[j];if(x)c.push([1+i*3+j,x])}
    for(let i=0;i<8;i++){const x=p[2+i];if(x)c.push([10+i*2+(x>0?1:0),Math.abs(x)])}if(this.alvoPeito)c.push([this.alvoPeito,PEITO[0]+PEITO[1]*Math.max(0,p[0])]);if(this.seio)c.push([this.alvoSeio,this.seio*(1+.18*Math.max(0,p[1]))]);return c}
  misturar(p,out,idx){const n=this.n;out=out||new Float32Array(n*3);const c=this.coefs(p);
    if(idx){for(let e=0;e<3;e++){const o=e*n;for(let q=0;q<idx.length;q++){const i=idx[q]+o;let s=0;for(let k=0;k<c.length;k++)s+=this.alvos[c[k][0]][i]*c[k][1];out[i]=s}}}
    else{out.fill(0);for(const [a,x] of c){const t=this.alvos[a];for(let i=0;i<out.length;i++)out[i]+=t[i]*x}}
    return out}
  escala(v,alt){const n=this.n;let a=1e9,b=-1e9;for(const i of this.pontas){const y=v[n+i];if(y<a)a=y;if(y>b)b=y}return{y0:a,k:alt/(b-a),H:b-a}}
  // corte da malha + envoltória convexa = o caminho de uma fita métrica
  fita(v,k,esc,pontos,fr){const n=this.n,F=this.cand[k];let P,N;
    if(this.FR[k]){P=[0,esc.y0+esc.H*(fr||this.FR[k]),0];N=[0,1,0]}
    else{const [a,b,t]=MEMBRO[k],q=this.nv,A=[v[q+a],v[n+q+a],v[2*n+q+a]],B=[v[q+b],v[n+q+b],v[2*n+q+b]];N=B.map((x,i)=>x-A[i]);const L=Math.hypot(...N);N=N.map(x=>x/L);P=A.map((x,i)=>x+N[i]*L*t)}
    const dp=N[0]*P[0]+N[1]*P[1]+N[2]*P[2],d=i=>v[i]*N[0]+v[n+i]*N[1]+v[2*n+i]*N[2]-dp;
    let U=Math.abs(N[2])<.9?[N[1],-N[0],0]:[0,N[2],-N[1]];const lu=Math.hypot(...U);U=U.map(x=>x/lu);const W=[N[1]*U[2]-N[2]*U[1],N[2]*U[0]-N[0]*U[2],N[0]*U[1]-N[1]*U[0]];
    const pts=[],corta=(a,b,da,db)=>{if(a>b){let t=a;a=b;b=t;t=da;da=db;db=t}const t=da/(da-db),x=v[a]+(v[b]-v[a])*t,y=v[n+a]+(v[n+b]-v[n+a])*t,z=v[2*n+a]+(v[2*n+b]-v[2*n+a])*t;pts.push([x*U[0]+y*U[1]+z*U[2],x*W[0]+y*W[1]+z*W[2],a,b,t])};
    for(let f=0;f<F.length;f+=3){const a=F[f],b=F[f+1],c=F[f+2],da=d(a),db=d(b),dc=d(c),A=da>0,B=db>0,C=dc>0;if(A===B&&B===C)continue;if(A!==B)corta(a,b,da,db);if(B!==C)corta(b,c,db,dc);if(C!==A)corta(c,a,dc,da)}
    if(pts.length<6)return pontos?[]:0;
    pts.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);const X=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]),meia=l=>{const h=[];for(const p of l){while(h.length>1&&X(h[h.length-2],h[h.length-1],p)<=1e-9)h.pop();h.push(p)}h.pop();return h};
    const h=meia(pts).concat(meia(pts.slice().reverse()));if(pontos)return h;
    let s=0;for(let i=0;i<h.length;i++){const a=h[i],b=h[(i+1)%h.length];s+=Math.hypot(a[0]-b[0],a[1]-b[1])}return s*esc.k}
  medir(p,alt){const v=this.misturar(p,this.tmp,this.sub),e=this.escala(v,alt);return MEDIDAS.map(k=>this.fita(v,k,e))}
  // Levenberg-Marquardt com limites. ev: {peso,alt,tx,ci,...} em cm; as medidas que faltam são estimadas pelo IMC.
  // A derivada é medida uma vez e depois corrigida a cada passo (Broyden): medir o corpo é o que custa.
  // Parte sempre do mesmo lugar: as mesmas medidas desenham sempre o mesmo corpo.
  ajustar(ev){const t0=performance.now(),{alvo,peso}=completar(ev,this.sexo),imc=ev.peso/(ev.alt/100)**2;
    const w0=Math.max(-1.1,Math.min(1.5,(imc-21)/9)),ref=[0,w0,0,0,0,0,0,0,0,0],M=8+NP;
    const res=p=>{const y=this.medir(p,ev.alt),r=new Float64Array(M);for(let i=0;i<8;i++)r[i]=peso[i]*(y[i]-alvo[i]);for(let i=0;i<NP;i++)r[8+i]=REG[i]*(p[i]-ref[i]);return r},sq=r=>r.reduce((s,x)=>s+x*x,0);
    const derivar=(p,r)=>{const J=[];for(let j=0;j<NP;j++){const h=p[j]+.03>HI[j]?-.03:.03,q=p.slice();q[j]+=h;J.push(res(q).map((x,i)=>(x-r[i])/h))}return J};
    let p=ref.slice(),r=res(p),c=sq(r),lam=.05,J=derivar(p,r),fresca=true;
    for(let it=0;it<40;it++){
      const A=[],g=[];for(let a=0;a<NP;a++){A.push([]);let s=0;for(let i=0;i<M;i++)s+=J[a][i]*r[i];g.push(-s);for(let b=0;b<NP;b++){let t=0;for(let i=0;i<M;i++)t+=J[a][i]*J[b][i];A[a].push(t)}}
      let ganhou=false,dc=0;for(let k=0;k<(fresca?6:2);k++){const B=A.map((l,i)=>l.map((x,j)=>i===j?x*(1+lam)+1e-6:x)),d=resolver(B,g.slice()),q=p.map((x,i)=>Math.max(LO[i],Math.min(HI[i],x+d[i]))),rr=res(q),cc=sq(rr);
        const dx=q.map((x,i)=>x-p[i]),n2=dx.reduce((s,x)=>s+x*x,0);if(n2>1e-12)for(let i=0;i<M;i++){let e=rr[i]-r[i];for(let a=0;a<NP;a++)e-=J[a][i]*dx[a];e/=n2;for(let a=0;a<NP;a++)J[a][i]+=e*dx[a]}
        if(cc<c){dc=c-cc;p=q;r=rr;c=cc;lam=Math.max(1e-4,lam*.3);ganhou=true;break}lam*=4}
      const parou=!ganhou||dc<.002+c*.002;if(parou){if(fresca)break;J=derivar(p,r);fresca=true;lam=Math.min(lam,.05)}else fresca=false}
    return{p,c,medido:this.medir(p,ev.alt),alvo,ms:performance.now()-t0}}
}
function resolver(A,b){const n=b.length;for(let i=0;i<n;i++){let m=i;for(let r=i+1;r<n;r++)if(Math.abs(A[r][i])>Math.abs(A[m][i]))m=r;[A[i],A[m]]=[A[m],A[i]];[b[i],b[m]]=[b[m],b[i]];for(let r=i+1;r<n;r++){const f=A[r][i]/A[i][i];for(let c=i;c<n;c++)A[r][c]-=f*A[i][c];b[r]-=f*b[i]}}
  for(let i=n-1;i>=0;i--){for(let c=i+1;c<n;c++)b[i]-=A[i][c]*b[c];b[i]/=A[i][i]}return b}
// medida típica por IMC (só para desenhar o corpo quando a medida não foi tirada)
const TIP={f:{tx:[88,1.9],ci:[71,2.2],ba:[79,2.3],qd:[96,1.9],cx:[54,1.15],pt:[35.5,.7],br:[26.5,.9],an:[22.5,.4]},m:{tx:[93,1.9],ci:[77,2.4],ba:[80,2.5],qd:[92,1.7],cx:[52.5,1.1],pt:[36,.7],br:[29,.9],an:[25.5,.45]}};
export function completar(ev,sexo){const imc=ev.peso/(ev.alt/100)**2,alvo=[],peso=[];for(const k of MEDIDAS){const v=ev[k];if(v>0){alvo.push(v);peso.push(k==='an'?.5:1)}else{const [a,b]=TIP[sexo][k];alvo.push(Math.max(a*.6,(a+b*(imc-21.5))*ev.alt/170));peso.push(.2)}}return{alvo,peso}}

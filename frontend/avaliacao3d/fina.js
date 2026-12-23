// Malha fina (contorno liso) e roupas 3D recortadas do próprio corpo.
import {BufferGeometry,BufferAttribute,Vector3} from 'three';import {esculpir,alisar} from './relevo.js';import {esculpirRosto} from './rosto.js';
const ss=(a,b,x)=>{const t=Math.max(0,Math.min(1,(x-a)/((b-a)||1e-9)));return t*t*(3-2*t)},mix=(a,b,t)=>a+(b-a)*t;
const top4=l=>{const e=l.sort((a,b)=>b[1]-a[1]).slice(0,4);while(e.length<4)e.push([0,0]);const s=e.reduce((t,x)=>t+x[1],0)||1;return e.map(x=>[x[0],x[1]/s])};
export class Fina{
  constructor(m){this.m=m;const v=m.neutro,n=m.n,H=m.H;let F=Array.from(m.faces),nv=m.nv;this.meio=[];const X=[],W=[],B=[];
    for(let i=0;i<nv;i++){X.push([v[i],(v[n+i]-m.y0)/H,v[2*n+i],i<m.nb?Math.max(m.aL[i],m.aR[i])/255:-1]);const w=[];for(let j=0;j<4;j++)if(m.pw[i*4+j])w.push([m.pi[i*4+j],m.pw[i*4+j]/255]);W.push(w);B.push([m.piscar[i*3]/1000,m.piscar[i*3+1]/1000,m.piscar[i*3+2]/1000])}
    const comp=(a,b)=>Math.hypot(X[a][0]-X[b][0],(X[a][1]-X[b][1])*H,X[a][2]-X[b][2]);
    for(const lim of[.15,.13,.108]){const E=new Map(),md=(a,b)=>{const k=a<b?a*1e6+b:b*1e6+a;if(E.has(k))return E.get(k);let r=-1;const zy=(X[a][1]+X[b][1])/2,zb=(X[a][3]+X[b][3])/2;if(X[a][3]>=0&&X[a][1]<.90&&comp(a,b)>lim&&(lim>.1||(zb<.45&&((zy>.455&&zy<.565)||(zy>.68&&zy<.83))))){r=X.length;X.push(X[a].map((x,i)=>(x+X[b][i])/2));const w=new Map();for(const [i,q] of[...W[a],...W[b]])w.set(i,(w.get(i)||0)+q/2);W.push(top4([...w]).filter(x=>x[1]>0));B.push([0,0,0]);this.meio.push(a,b)}E.set(k,r);return r},N=[];
      for(let f=0;f<F.length;f+=3){const t=[F[f],F[f+1],F[f+2]],e=[md(t[0],t[1]),md(t[1],t[2]),md(t[2],t[0])],c=e.filter(x=>x>=0).length;
        if(!c)N.push(...t);else if(c===3)N.push(t[0],e[0],e[2],e[0],t[1],e[1],e[2],e[1],t[2],e[0],e[1],e[2]);
        else if(c===1){const k=e.findIndex(x=>x>=0),a=t[k],b=t[(k+1)%3],o=t[(k+2)%3];N.push(a,e[k],o,e[k],b,o)}
        else{const k=e.findIndex(x=>x<0),a=t[k],b=t[(k+1)%3],o=t[(k+2)%3],p=e[(k+1)%3],q=e[(k+2)%3];N.push(o,q,p);comp(a,p)<comp(b,q)?N.push(a,b,p,a,p,q):N.push(a,b,q,b,p,q)}}
      F=N}
    this.X=X;this.W=W;this.n=X.length;this.faces=Uint32Array.from(F);this.meio=Uint32Array.from(this.meio);
    this.rep=new Float32Array(this.n*4);this.si=new Uint8Array(this.n*4);this.sw=new Float32Array(this.n*4);this.bl=new Float32Array(this.n*3);
    for(let i=0;i<this.n;i++){this.rep.set(X[i],i*4);top4(W[i].slice()).forEach(([b,w],j)=>{this.si[i*4+j]=b;this.sw[i*4+j]=w});this.bl.set(B[i],i*3)}
    this.nor=new Float32Array(this.n*3);let vir=1;for(let i=0;i<m.nb;i++)if(Math.abs(X[i][0])<.03&&X[i][1]>.42&&X[i][1]<vir)vir=X[i][1];m.virilha=vir;const Pn=this.Pn=new Float32Array(this.n*3);for(let i=0;i<nv;i++){Pn[i*3]=v[i];Pn[i*3+1]=v[n+i]-m.y0;Pn[i*3+2]=v[2*n+i]}this.completar(Pn);this.Nn=this.nor.slice();this._relevo()}
  // relevo de músculo e gordura por vértice (relevo.js), calculado uma vez no corpo neutro
  _relevo(){const n=this.n,F=this.faces,g=new Uint32Array(n+1);for(let f=0;f<F.length;f++)g[F[f]+1]+=2;for(let i=0;i<n;i++)g[i+1]+=g[i];const viz=new Uint32Array(g[n]),c=g.slice(0,n);for(let f=0;f<F.length;f+=3)for(let k=0;k<3;k++){const a=F[f+k];viz[c[a]++]=F[f+(k+1)%3];viz[c[a]++]=F[f+(k+2)%3]}
    const v=[g,viz],r=esculpir(this.m,this.X,this.Nn),L=(h,q)=>alisar(h,v,q,q>20?.95:.6),alta=(h,fino,largo,pt)=>{const a=L(h,fino),b=L(h,largo);for(let i=0;i<n;i++)a[i]-=b[i]*pt;return a};
    {const a=this.mus=alta(r.mus,3,38,.9),b=L(a,14);for(let i=0;i<n;i++){const y=this.X[i][1],t=y<.28?1:y<.32?(.32-y)/.04:0;a[i]+=(b[i]*1.25-a[i])*t}}this.gor=alta(r.gor,8,38,.95);this.fix=L(r.fixo,1);this.rosto=esculpirRosto(this.X,this.m.H,this.m.sexo)}
  relevar(P,k,mus,gor){const N=this.nor,A=this.mus,B=this.gor,C=this.fix,R=this.rosto;for(let i=0;i<this.n;i++){const h=(A[i]*mus+B[i]*gor+C[i])*k;if(h){P[i*3]+=N[i*3]*h;P[i*3+1]+=N[i*3+1]*h;P[i*3+2]+=N[i*3+2]*h}if(this.X[i][1]>.8)for(let j=i*3;j<i*3+3;j++)P[j]+=R[j]*k}}
  // P: já traz os vértices da malha base; completa os intermediários curvando pela normal
  completar(P){const m=this.m,N=this.nor,F=m.faces,nv=m.nv;N.fill(0,0,nv*3);for(let f=0;f<F.length;f+=3){const a=F[f]*3,b=F[f+1]*3,c=F[f+2]*3,x=P[b]-P[a],y=P[b+1]-P[a+1],z=P[b+2]-P[a+2],u=P[c]-P[a],v=P[c+1]-P[a+1],w=P[c+2]-P[a+2],i=y*w-z*v,j=z*u-x*w,k=x*v-y*u;for(const q of[a,b,c]){N[q]+=i;N[q+1]+=j;N[q+2]+=k}}
    const un=q=>{const l=Math.hypot(N[q],N[q+1],N[q+2])||1;N[q]/=l;N[q+1]/=l;N[q+2]/=l};for(let i=0;i<nv;i++)un(i*3);
    const M=this.meio;for(let e=0;e<M.length;e+=2){const a=M[e]*3,b=M[e+1]*3,o=(nv+e/2)*3,dx=(P[b]-P[a])/2,dy=(P[b+1]-P[a+1])/2,dz=(P[b+2]-P[a+2])/2,ka=dx*N[a]+dy*N[a+1]+dz*N[a+2],kb=-(dx*N[b]+dy*N[b+1]+dz*N[b+2]),l=Math.hypot(dx,dy,dz)*.24,li=x=>Math.max(-l,Math.min(l,x))*.24;
      for(let k=0;k<3;k++){P[o+k]=(P[a+k]+P[b+k])/2-li(ka)*N[a+k]-li(kb)*N[b+k];N[o+k]=N[a+k]+N[b+k]}un(o)}}
  // recorta a peça onde campo(x,y,z,braço) > 0
  peca(campo){const X=this.X,F=this.faces,D=X.map(x=>x[3]<0?-1:campo(Math.abs(x[0]),x[1],x[2],x[3])),A=[],Bv=[],T=[],D2=[],mp=new Map(),vt=i=>{if(!mp.has(i)){mp.set(i,A.length);A.push(i);Bv.push(i);T.push(0);D2.push(D[i])}return mp.get(i)},
      ct=(a,b)=>{const k=a<b?'c'+a+'_'+b:'c'+b+'_'+a;if(!mp.has(k)){let p=a<b?a:b,q=a<b?b:a,lo=0,hi=1;const sg=D[p]>0;for(let i=0;i<14;i++){const t=(lo+hi)/2,x=X[p].map((y,j)=>y+(X[q][j]-y)*t);(campo(Math.abs(x[0]),x[1],x[2],x[3])>0)===sg?lo=t:hi=t}mp.set(k,A.length);A.push(p);Bv.push(q);T.push((lo+hi)/2);D2.push(0)}return mp.get(k)},I=[],bor=[];
    for(let f=0;f<F.length;f+=3){const t=[F[f],F[f+1],F[f+2]],pos=t.map(i=>D[i]>0),c=pos.filter(Boolean).length;if(!c)continue;const pg=[],cor=[];let sai=-1;for(let k=0;k<3;k++){const a=t[k],b=t[(k+1)%3];if(pos[k])pg.push(vt(a));if(pos[k]!==pos[(k+1)%3]){const q=ct(a,b);pg.push(q);cor.push(q);if(pos[k])sai=q}}for(let k=1;k<pg.length-1;k++)I.push(pg[0],pg[k],pg[k+1]);if(cor.length===2&&cor[0]!==cor[1])bor.push(sai===cor[0]?cor:[cor[1],cor[0]])}
    const n=A.length,viz=Array.from({length:n},()=>new Set()),bo=new Uint8Array(n);for(let i=0;i<I.length;i+=3)for(let k=0;k<3;k++){const a=I[i+k],b=I[i+(k+1)%3];if(a!==b){viz[a].add(b);viz[b].add(a)}}bor.flat().forEach(i=>bo[i]=1);
    // vizinhos só de borda, para alisar a linha do recorte
    const vb=Array.from({length:n},()=>[]);bor.forEach(([a,b])=>{vb[a].push(b);vb[b].push(a)});
    const aba=new Map(),nt=[];const dup=(i,q)=>{const k=i*2+q;if(!aba.has(k)){aba.set(k,n+nt.length);nt.push([i,q])}return aba.get(k)};bor.forEach(([a,b])=>{const p=dup(a,0),q=dup(b,0),r=dup(a,1),s=dup(b,1);I.push(p,q,r,q,s,r)});
    const prox=new Map();bor.forEach(([a,b])=>prox.set(a,b));const lacos=[],visto=new Set();for(const [a] of bor){if(visto.has(a))continue;const l=[];let q=a;while(q!=null&&!visto.has(q)){visto.add(q);l.push(q);q=prox.get(q)}if(l.length>8)lacos.push(l)}
    const N=n+nt.length,g=new BufferGeometry(),pos=new Float32Array(N*3),si=new Uint8Array(N*4),sw=new Float32Array(N*4),bd=new Float32Array(N*4);
    for(let i=0;i<N;i++){const j=i<n?i:nt[i-n][0],w=new Map(),t=T[j];for(const [o,f] of[[A[j],1-t],[Bv[j],t]])for(const [b,q] of this.W[o])w.set(b,(w.get(b)||0)+q*f);top4([...w]).forEach(([b,q],k)=>{si[i*4+k]=b;sw[i*4+k]=q});bd[i*4]=i<n?D2[j]:0;for(let e=0;e<3;e++)bd[i*4+1+e]=mix(X[A[j]][e],X[Bv[j]][e],t)}
    g.setAttribute('position',new BufferAttribute(pos,3));g.setAttribute('bd',new BufferAttribute(bd,4));g.setAttribute('skinIndex',new BufferAttribute(si,4));g.setAttribute('skinWeight',new BufferAttribute(sw,4));g.setIndex(I);
    return{lacos,si,sw,g,pos,n,A,B:Bv,T,bo,viz:viz.map(s=>Int32Array.from(s)),vb,nt}}
  // veste: afasta do corpo e estica o tecido sobre as reentrâncias
  vestir(p,P,op={},rapido){const esp0=op.esp||.3,it=rapido?Math.min(7,op.it||30):Math.round((op.it||30)*.7),{n,A,B,T,bo,viz,vb,nt,pos}=p,N=this.nor,q=new Float32Array(n*3),nn=p.nn||(p.nn=new Float32Array(n*3));let c=new Float32Array(n*3),d=new Float32Array(n*3);
    if(!p.E){p.E=new Float32Array(n);const X=this.X;for(let i=0;i<n;i++){const x=X[A[i]].map((y,k)=>mix(y,X[B[i]][k],T[i]));p.E[i]=op.folga?op.folga(x[0],x[1],x[2]):esp0}}const E=p.E;
    for(let i=0;i<n;i++){const a=A[i]*3,b=B[i]*3,t=T[i];let l=0;for(let k=0;k<3;k++){q[i*3+k]=mix(P[a+k],P[b+k],t);nn[i*3+k]=mix(N[a+k],N[b+k],t);l+=nn[i*3+k]**2}l=Math.sqrt(l)||1;for(let k=0;k<3;k++){nn[i*3+k]/=l;c[i*3+k]=q[i*3+k]+nn[i*3+k]*E[i]}}
    if(!p.csr){const I=new Int32Array(n+1);let t=0;for(let i=0;i<n;i++){I[i]=t;t+=(bo[i]?vb[i]:viz[i]).length}I[n]=t;const J=new Int32Array(t);for(let i=0;i<n;i++)J.set(bo[i]?vb[i]:viz[i],I[i]);p.csr=[I,J]}const [CI,CJ]=p.csr;
    for(let r=0;r<it;r++){for(let i=0;i<n;i++){const o=i*3,j0=CI[i],j1=CI[i+1],L=j1-j0;if(bo[i]&&(r>15||L<2)){d[o]=c[o];d[o+1]=c[o+1];d[o+2]=c[o+2];continue}let x=0,y=0,z=0;for(let q=j0;q<j1;q++){const j=CJ[q]*3;x+=c[j];y+=c[j+1];z+=c[j+2]}const f=bo[i]?.5:.6;x=mix(c[o],x/L,f);y=mix(c[o+1],y/L,f);z=mix(c[o+2],z/L,f);
        const h=(x-q[o])*nn[o]+(y-q[o+1])*nn[o+1]+(z-q[o+2])*nn[o+2],alvo=bo[i]?E[i]*.9:E[i],k=bo[i]?alvo-h:h<alvo?alvo-h:0;{const hh=h+k,tx=x-q[o]-nn[o]*h,ty=y-q[o+1]-nn[o+1]*h,tz=z-q[o+2]-nn[o+2]*h,g=.12;d[o]=q[o]+nn[o]*hh+tx*g;d[o+1]=q[o+1]+nn[o+1]*hh+ty*g;d[o+2]=q[o+2]+nn[o+2]*hh+tz*g}}const t=c;c=d;d=t}
    pos.set(c);nt.forEach(([i,k],j)=>{const o=(n+j)*3,b=i*3,h=k?-(op.folga?.25:E[i]*.9+.25):0;for(let e=0;e<3;e++)pos[o+e]=c[b+e]+nn[b+e]*h});p.g.attributes.position.needsUpdate=true;p.g.computeVertexNormals();if(op.vies!==0)this.vies(p,op.vies||.2)}
  // cordão fino costurado em toda a borda
  vies(p,r){const S=6;if(!p.vg){if(p.op&&p.op.viesTopo){const alt=l=>l.reduce((a,i)=>a+this.X[p.A[i]][1],0)/l.length;p.lacos=[p.lacos.slice().sort((a,b)=>alt(b)-alt(a))[0]]}let nv=0;const I=[];for(const l of p.lacos){for(let i=0;i<l.length;i++)for(let a=0;a<S;a++){const b=(a+1)%S,q=(i+1)%l.length;I.push(nv+i*S+a,nv+q*S+a,nv+i*S+b,nv+i*S+b,nv+q*S+a,nv+q*S+b)}nv+=l.length*S}const g=p.vg=new BufferGeometry(),si=new Uint8Array(nv*4),sw=new Float32Array(nv*4);let o=0;for(const l of p.lacos)for(const i of l)for(let a=0;a<S;a++,o++)for(let k=0;k<4;k++){si[o*4+k]=p.si[i*4+k];sw[o*4+k]=p.sw[i*4+k]}
      g.setAttribute('position',new BufferAttribute(new Float32Array(nv*3),3));g.setAttribute('skinIndex',new BufferAttribute(si,4));g.setAttribute('skinWeight',new BufferAttribute(sw,4));g.setIndex(I)}
    const V=p.vg.attributes.position.array,P=p.pos,N=p.nn;let o=0;const t=new Vector3(),n=new Vector3(),b=new Vector3();for(const l of p.lacos){const L=l.length;for(let i=0;i<L;i++){const c=l[i]*3,x=l[(i+2)%L]*3,y=l[(i-2+L)%L]*3;t.set(P[x]-P[y],P[x+1]-P[y+1],P[x+2]-P[y+2]).normalize();n.set(N[c],N[c+1],N[c+2]);b.crossVectors(t,n).normalize();n.crossVectors(b,t);for(let a=0;a<S;a++,o++){const f=a/S*Math.PI*2,u=Math.cos(f)*r,w=Math.sin(f)*r*.8;for(let k=0;k<3;k++)V[o*3+k]=P[c+k]+n.getComponent(k)*w+b.getComponent(k)*u}}}p.vg.attributes.position.needsUpdate=true;p.vg.computeVertexNormals()}
}
// ---------- modelagem (x lateral, y altura 0–1, z frente, b = peso do braço), distâncias em dm
const seg=(px,py,ax,ay,bx,by)=>{const vx=bx-ax,vy=by-ay,t=Math.max(0,Math.min(1,((px-ax)*vx+(py-ay)*vy)/(vx*vx+vy*vy)));return Math.hypot(px-ax-vx*t,py-ay-vy*t)};
const poli=(px,py,P,r)=>{let d=1e9,dentro=false;for(let i=0,j=P.length-1;i<P.length;j=i++){const [xi,yi]=P[i],[xj,yj]=P[j];d=Math.min(d,seg(px,py,xi,yi,xj,yj));if((yi>py)!==(yj>py)&&px<(xj-xi)*(py-yi)/(yj-yi)+xi)dentro=!dentro}return(dentro?d:-d)+r};
// abertura da perna: altura da barra conforme o ângulo em volta da coxa (0 fora, 90 frente, 180 dentro, 270 atrás)
const perna=(T)=>{const n=T.length;return(x,z)=>{let a=Math.atan2(z-.2,x-.92)*180/Math.PI;if(a<0)a+=360;const s=a/360*n,i=Math.floor(s)%n,f=s-Math.floor(s),p=k=>T[(i+k+n)%n],a0=p(-1),a1=p(0),a2=p(1),a3=p(2);return a1+.5*f*(a2-a0+f*(2*a0-5*a1+4*a2-a3+f*(3*(a1-a2)+a3-a0)))}};
const cos=(x,y,z,f,t)=>mix(t,f,ss(-.35,.55,z));
// curva suave por pontos [x, altura]
const curva=P=>x=>{if(x<=P[0][0])return P[0][1];const n=P.length;if(x>=P[n-1][0])return P[n-1][1];let i=0;while(x>P[i+1][0])i++;const d=k=>{const a=P[Math.max(0,k-1)],b=P[Math.min(n-1,k+1)];return(b[1]-a[1])/(b[0]-a[0])},[x0,y0]=P[i],[x1,y1]=P[i+1],h=x1-x0,t=(x-x0)/h,t2=t*t,t3=t2*t;return y0*(2*t3-3*t2+1)+d(i)*h*(t3-2*t2+t)+y1*(3*t2-2*t3)+d(i+1)*h*(t3-t2)};
const topAlca=(H,base,cen,costas)=>{const gola=curva([[0,cen],[.35,cen+.0015],[.62,cen+.0085],[.85,cen+.0225],[1.0,cen+.040]]);
  return(x,y,z,b)=>{if(b>.60)return-1;const cava=mix(1.98,1.075,Math.pow(ss(.738,cen+.036,y),.80))-x,fr=(gola(x)-y)*H*.75,tr=(costas+.004*ss(.5,1.4,x)-y)*H;return Math.min((y-base)*H,Math.min(cava,mix(tr,fr,ss(-.30,.30,z))))}};
export const PECAS={
  f:[(H,V)=>{ // biquíni: contorno medido na foto (x em dm a partir do centro, altura 0–1)
      const tras=curva([[0,V-.002],[.055,V-.002],[.075,.512],[.12,.526],[.20,.535],[.30,.5436],[.435,.552],[.585,.561],[.81,.570],[1.04,.579],[1.42,.5865],[1.6,.587]]),
      frente=curva([[0,V-.0015],[.17,V-.0015],[.27,.4785],[.42,.4975],[.60,.519],[.82,.5415],[1.08,.5655],[1.36,.5835],[1.6,.587]]);return[
      {f:(x,y,z,b)=>{if(b>.55)return-1;const bojo=z<.05?-1:poli(x,(y-.7387)*H,[[.20,-.50],[1.02,-.555],[1.76,-.53],[1.70,.00],[1.12,.62],[.96,.64],[.50,.14]],.10),alto=mix(.7315,.7125,ss(-.3,.5,z)),fx=z>.55&&x<.5?Math.min((.7115-y)*H,(y-.7000)*H):Math.min((alto-y)*H,(y-.6985)*H);return Math.max(bojo,fx)},it:50,tipo:5,vies:0,lustro:.35},
      {f:(x,y,z,b)=>{if(b>.3)return-1;const k=ss(-.10,.35,z),t=(mix(mix(.601,.6105,ss(0,1.3,x)),mix(.5665,.6095,Math.pow(ss(0,1.42,x),.9)),ss(-.35,.55,z))-y)*H,p=(y-mix(tras(x),frente(x),k))*H;return Math.min(t,Math.max(p,Math.min(.07-x,(y-V+.006)*H,(.53-y)*H)))},tipo:6,esp:.24,it:10,vies:0,lustro:.35}]},
     (H)=>[ // conjunto 1 (referência 2): lycra com risca, cós largo, perna curta
      {f:topAlca(H,.690,.7725,.742),tipo:1,topo:[.700,-1],it:60,esp:.30,cor:2,vies:0,lustro:.55},
      {f:(x,y,z,b)=>b>.3?-1:Math.min((cos(x,y,z,.638,.643)-y)*H,(y-.4325)*H),tipo:2,topo:[.5785,1],esp:.30,it:60,vies:0,lustro:.55}],
     (H)=>[ // conjunto 2 (referência 3): fosco, friso no cós, meia coxa
      {f:topAlca(H,.691,.7785,.746),tipo:1,topo:[.7045,-1],it:60,esp:.32,cor:2,vies:0},
      {f:(x,y,z,b)=>b>.3?-1:Math.min((cos(x,y,z,.630,.635)-y)*H,(y-.3835)*H),tipo:7,topo:[.5605,1],esp:.34,it:60,vies:0},
      {f:(x,y,z,b)=>b>.3?-1:Math.min((cos(x,y,z,.641,.646)-y)*H,(y-cos(x,y,z,.624,.629))*H),tipo:8,esp:.26,it:20,cor:2,vies:0}]],
  m:[(H,V)=>{const l=perna([.522,.519,.506,.491,V-.002,.479,.4715,.494]);return[ // sunga
      {f:(x,y,z,b)=>b>.3?-1:Math.min((cos(x,y,z,mix(.565,.572,ss(0,1.4,x)),.579)-y)*H,(y-l(x,z))*H),tipo:3,topo:[.5615,1],esp:.32,it:44,vies:0,lustro:.35}]},
     (H)=>[ // bermuda de praia, solta
      {f:(x,y,z,b)=>b>.3?-1:Math.min((cos(x,y,z,.584,.592)-y)*H,(y-.372)*H),tipo:4,topo:[.5705,1],it:26,vies:0,
       folga:(x,y,z)=>{const ax=Math.abs(x),d=ss(.560,.41,y),de=ss(.10,.75,ax),a=Math.atan2(z-.2,ax-.92);return .40+d*(.30+de*(1.6+.55*Math.sin(a*5+y*30)+.35*Math.sin(a*9-y*50)))}}]]
};

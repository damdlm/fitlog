// Esqueleto e poses. Tudo em cm, no espaço do avatar (x = esquerda da pessoa, z = frente).
import {Vector3 as V,Quaternion as Q,Matrix4} from 'three';import {quadro,pontos,BPM} from './danca.js';
const X=new V(1,0,0),Y=new V(0,1,0),Z=new V(0,0,1),v=(a)=>new V(a[0],a[1],a[2]),rad=Math.PI/180;
const eixo=(e,g)=>new Q().setFromAxisAngle(e,g*rad);
function base(d,n){const a=d.clone().normalize(),c=new V().crossVectors(a,n).normalize(),b=new V().crossVectors(c,a);return new Matrix4().makeBasis(a,b,c)}
const alinhar=(d0,n0,d1,n1)=>new Q().setFromRotationMatrix(base(d1,n1).multiply(base(d0,n0).transpose()));
const esp=(a,l)=>l>0?a.clone():new V(-a.x,a.y,a.z);           // espelha para o lado direito
export const POSES={
  natural:{nome:'Natural',b:['solto','solto']},
  descontraida:{nome:['Descontraída','Descontraído'],x:.016,tilt:4.5,lado:-7.5,cab:[-10,0,-4],b:['cintura','solto'],pes:[{x:-.004},{x:-.002,z:.028,yaw:16,pitch:14}],pyaw:-5,torce:6},
  cintura:{nome:'Mãos na cintura',bend:-4,cab:[0,-2,0],b:['cintura','cintura'],pes:[{x:.008,yaw:8},{x:.008,yaw:8}]},
  forca:{nome:'Força',bend:-4,cab:[14,0,0],clav:7,b:['biceps','biceps'],pes:[{x:.012,yaw:10},{x:.012,yaw:10}],torce:3},
  perfil:{nome:'Perfil',yaw:-68,x:-.008,tilt:-3,lado:4,cab:[34,0,0],torce:10,b:['solto','cintura'],pes:[{z:.035,yaw:4,pitch:10},{}]},
  costas:{nome:'Costas',yaw:180,x:-.014,tilt:-4,lado:6,cab:[26,0,2],b:['solto','cintura'],pes:[{z:.02,yaw:14,pitch:12},{}],torce:-5},
  macarena:{nome:'Macarena',danca:true}
};
// dedos: flexão [base, meio, ponta] do indicador ao mínimo; ab = abertura; pol = direção das 3 falanges do polegar [dedos, indicador, palma]
const GESTOS={
  solta:{fl:[[14,24,12],[20,30,15],[25,34,17],[29,36,18]],ab:[3,0,-3,-6],pol:[[.66,.50,.52],[.88,.20,.40],[.93,.02,.36]]},
  plana:{fl:[[4,8,5],[5,9,6],[6,10,6],[8,11,7]],ab:[3,0,-3,-6],pol:[[.72,.62,.20],[.88,.36,.18],[.95,.18,.16]]},
  apoio:{fl:[[30,30,15],[28,27,13],[29,28,14],[30,30,15]],ab:[4,0,-4,-9],pol:[[.50,.74,.45],[.62,.58,.53],[.66,.45,.60]]},
  punho:{fl:[[80,104,62],[78,100,60],[82,100,60],[86,98,58]],ab:[0,0,1,2],pol:[[.60,.42,.68],[.52,-.72,.46],[.22,-.97,-.08]]}
};
// ORDEM = rodízio do automático; a dança só começa quando a pessoa escolhe
export const ORDEM=['natural','descontraida','cintura','perfil','costas','forca'],BOTOES=[...ORDEM,'macarena'];
export const nomePose=(k,sexo)=>{const n=POSES[k].nome;return Array.isArray(n)?n[sexo==='m'?1:0]:n};
export class Rig{
  constructor(m){this.m=m;const o=m.ossos;this.nb=o.length;this.i={};o.forEach((n,k)=>this.i[n]=k);this.rest=o.map(()=>new V());this.q=o.map(()=>new Q());this.p=o.map(()=>new V());this.l=o.map(()=>new Q());this.mat=new Float32Array(this.nb*16);this.cache={}}
  // posições de repouso das juntas para o corpo atual
  repouso(ve,esc,alt,larg){const m=this.m,n=m.n,J=k=>new V(ve[m.j0+k]*esc.k,(ve[n+m.j0+k]-esc.y0)*esc.k,ve[2*n+m.j0+k]*esc.k);for(let k=0;k<this.nb;k++)this.rest[k].copy(J(k));this.pontaPe=[J(this.nb),J(this.nb+1)];this.topo=J(this.nb+2);this.alt=alt;this.k=esc.k;this.larg=larg;this.cache={};this.dn={};
    this.lado=['L','R'].map((s,j)=>{const i=this.i,r=b=>this.rest[i[b+'.'+s]],sg=j?-1:1,u=r('lowerarm01').clone().sub(r('upperarm01')),f=r('wrist').clone().sub(r('lowerarm01')),mc=r('finger3-1').clone().sub(r('wrist')),h=mc.clone().normalize();
      // referencial da mão: h = dedos, lat = lado do indicador, pal = para onde a palma olha
      const lat=r('finger2-1').clone().sub(r('finger5-1'));lat.addScaledVector(h,-lat.dot(h)).normalize();const pal=new V().crossVectors(h,lat),fd=r('finger3-3').clone().sub(r('finger3-1'));if(pal.dot(fd)<0)pal.negate();
      const dedos=[1,2,3,4,5].map(d=>{const a=[r(`finger${d}-1`),r(`finger${d}-2`),r(`finger${d}-3`),J(this.nb+3+j*5+d-1)],ds=[0,1,2].map(k=>a[k+1].clone().sub(a[k]).normalize()),dob=new V().crossVectors(ds[0],ds[2]),ref=new V().crossVectors(h,pal);let ax=dob.length()>.12?dob.normalize():ref.clone();if(d>1){if(ax.dot(ref)<0)ax.negate();ax.lerp(ref,.35).normalize()}return{ds,ax,comp:a[3].distanceTo(a[0])}});
      return{s,sg,u,f,n:new V().crossVectors(u,f).normalize(),h:mc,pal,lat,dedos,palma:mc.length(),lu:u.length(),lf:f.length(),cx:r('lowerleg01').clone().sub(r('upperleg01')),cn:r('foot').clone().sub(r('lowerleg01'))}})}
  // rotações locais dos 15 ossos dos dedos para um gesto
  mao(j,g){const s=this.lado[j],h=s.h.clone().normalize(),G=GESTOS[g],out=[],mix=(a,b,c)=>new V().addScaledVector(h,a).addScaledVector(s.lat,b).addScaledVector(s.pal,c).normalize();
    for(let d=0;d<5;d++){const D=s.dedos[d];let dirs,ax;if(d===0){dirs=G.pol.map(x=>mix(...x));ax=new V().crossVectors(dirs[0],dirs[2]);if(ax.length()<.1)ax=D.ax.clone();ax.normalize()}
      else{const [m,p,t]=G.fl[d-1].map(x=>x*rad),sp=G.ab[d-1]*rad,e=h.clone().multiplyScalar(Math.cos(sp)).addScaledVector(s.lat,Math.sin(sp)),em=a=>e.clone().multiplyScalar(Math.cos(a)).addScaledVector(s.pal,Math.sin(a));dirs=[em(m),em(m+p),em(m+p+t)];ax=new V().crossVectors(e,s.pal).normalize()}
      let ant=new Q();for(let k=0;k<3;k++){const w=alinhar(D.ds[k],D.ax,dirs[k],ax);out.push(ant.clone().invert().multiply(w));ant=w}}
    return out}
  par(k){return this.m.pai[k]}
  // tronco: escreve q/p de root..head a partir dos números da pose
  tronco(P){const i=this.i,L=this.l;for(const q of L)q.identity();
    L[0].copy(eixo(Y,P.pyaw)).multiply(eixo(Z,P.tilt));['spine05','spine04','spine03','spine02','spine01'].forEach(b=>L[i[b]].copy(eixo(Z,P.lado/5)).multiply(eixo(Y,P.torce/5)).multiply(eixo(X,P.bend/5)));
    ['neck01','neck02','neck03','head'].forEach((b,k)=>{const w=[.2,.2,.2,.4][k];L[i[b]].copy(eixo(Y,P.cy*w)).multiply(eixo(X,(P.cp-P.bend*.7)*w)).multiply(eixo(Z,(P.cr-(P.tilt+P.lado)*.6)*w))});
    L[i['clavicle.L']].copy(eixo(Z,P.clav));L[i['clavicle.R']].copy(eixo(Z,-P.clav));this.raiz=new V(P.x*this.alt,P.y,P.z*this.alt)}
  fk(de=0,ate=this.nb){const {q,p,l,rest}=this;for(let k=de;k<ate;k++){const a=this.par(k);if(a<0){q[k].copy(l[k]);p[k].copy(rest[k]).add(this.raiz)}else{q[k].multiplyQuaternions(q[a],l[k]);p[k].copy(rest[k]).sub(rest[a]).applyQuaternion(q[a]).add(p[a])}}}
  // braço de uma pose -> rotações locais (relativas ao ombro)
  braco(tipo,j){const s=this.lado[j],i=this.i,S=this.p[i['upperarm01.'+s.s]].clone(),qp=this.q[i['shoulder01.'+s.s]],e=a=>esp(v(a).normalize(),s.sg),H=this.alt;let u,f,h,pal,curl='solta';
    if(tipo==='biceps'){u=e([.96,.16,.06]);f=e([-.30,.94,.10]);h=e([-.40,.91,.06]);pal=e([-.88,-.42,-.20]);curl='punho'}
    else if(tipo==='cintura'){ // a palma encosta na crista do quadril, na direção da superfície
      const leva=x=>x.clone().sub(this.rest[0]).applyQuaternion(this.q[0]).add(this.p[0]),{c,n:nn}=this.apoio(j),C=leva(c),N=nn.clone().applyQuaternion(this.q[0]).normalize();h=e([-.10,-.42,.90]);h.addScaledVector(N,-h.dot(N)).normalize();pal=N.clone().negate();
      const w=C.addScaledVector(N,2.1).addScaledVector(h,-s.palma*.92);h.addScaledVector(N,.10).normalize();
      const d=w.clone().sub(S),L=Math.min(d.length(),(s.lu+s.lf)*.985),dn=d.normalize(),a=Math.acos(Math.max(-1,Math.min(1,(s.lu*s.lu+L*L-s.lf*s.lf)/(2*s.lu*L)))),po=e([.90,.05,-.42]);po.addScaledVector(dn,-po.dot(dn)).normalize();
      u=dn.clone().multiplyScalar(Math.cos(a)).addScaledVector(po,Math.sin(a));f=dn.clone().multiplyScalar(L).sub(u.clone().multiplyScalar(s.lu)).normalize();curl='apoio'}
    else ({u,f,h,pal}=this.solto(j,S));
    return{q:this.girosBraco(s,u,f,alinhar(s.h,s.pal,h,pal),qp),dedos:this.mao(j,curl)}}
  solto(j,S){const s=this.lado[j],e=a=>esp(v(a).normalize(),s.sg),as=x=>Math.asin(Math.max(.05,Math.min(.9,x))),al=Math.max(.13,as((this.larg(.44,.56)+5.2-Math.abs(S.x-this.p[0].x))/(s.lu+s.lf)),as((this.larg(.58,.68)+5-Math.abs(S.x-this.p[0].x))/s.lu));
    return{u:e([Math.sin(al),-Math.cos(al),-.05]),f:e([Math.sin(al*.72),-Math.cos(al*.72),.24]),h:e([Math.sin(al*.4),-Math.cos(al*.4),.2]),pal:e([-.90,-.05,-.42])}}
  // direções do braço (u), antebraço (f) e giro da mão (qh) -> rotações locais dos 5 ossos
  girosBraco(s,u,f,qh,qp){const n=new V().crossVectors(u,f).normalize();const qu=alinhar(s.u,s.n,u,n),qf=alinhar(s.f,s.n,f,n),sw=new Q().setFromUnitVectors(s.u.clone().normalize(),u);
    // torção repartida entre os ossos para a pele não "estrangular"
    const u1=sw.clone().slerp(qu,.5),rel=qf.clone().invert().multiply(qh),ax=s.f.clone().normalize(),pr=ax.multiplyScalar(rel.x*ax.x+rel.y*ax.y+rel.z*ax.z),tw=new Q(pr.x,pr.y,pr.z,rel.w).normalize();if(tw.w<0)tw.set(-tw.x,-tw.y,-tw.z,-tw.w);const f2=qf.clone().multiply(new Q().slerp(tw,.6)),inv=a=>a.clone().invert();
    return[inv(qp).multiply(u1),inv(u1).multiply(qu),inv(qu).multiply(qf),inv(qf).multiply(f2),inv(f2).multiply(qh)]}
  // dança: punho em w, cotovelo para o lado de po, mão no giro qh (danca.js)
  giroMao(j,h,pal){const s=this.lado[j];return alinhar(s.h,s.pal,h,pal)}
  pontosDanca(j){return this.dn[j]||(this.dn[j]=pontos(this,j))}
  dedosEntre(j,a,b,t){const g=n=>this.dn['m'+j+n]||(this.dn['m'+j+n]=this.mao(j,n)),A=g(a),B=g(b);return a===b?B:A.map((q,k)=>q.clone().slerp(B[k],t))}
  // dois ossos: ombro em S, punho em w, cotovelo para po
  dobra(s,S,w,po){const d=w.clone().sub(S),L=Math.max(Math.abs(s.lu-s.lf)*1.05,Math.min(d.length(),(s.lu+s.lf)*.985)),dn=d.normalize(),a=Math.acos(Math.max(-1,Math.min(1,(s.lu*s.lu+L*L-s.lf*s.lf)/(2*s.lu*L)))),p=po.clone().addScaledVector(dn,-po.dot(dn)).normalize(),
      u=dn.clone().multiplyScalar(Math.cos(a)).addScaledVector(p,Math.sin(a)),f=dn.clone().multiplyScalar(L).sub(u.clone().multiplyScalar(s.lu)).normalize();return{u,f}}
  fechar(j,w,po,qh,dedos){const s=this.lado[j],{u,f}=this.dobra(s,this.p[this.i['upperarm01.'+s.s]],w,po);return{q:this.girosBraco(s,u,f,qh,this.q[this.i['shoulder01.'+s.s]]),dedos}}
  // pose parada ou o instante da dança (seg = há quanto tempo dança)
  estado(nome,seg=0,gira=true){return POSES[nome].danca?quadro(this,seg*BPM/60,gira):this.pronta(nome)}
  // prepara a pose para este corpo (uma vez por forma)
  pronta(nome){if(this.cache[nome])return this.cache[nome];const D=POSES[nome],c=D.cab||[0,0,0],P={x:D.x||0,y:0,z:0,yaw:D.yaw||0,pyaw:D.pyaw||0,tilt:D.tilt||0,lado:D.lado||0,torce:D.torce||0,bend:D.bend||0,cy:c[0],cp:c[1],cr:c[2],clav:D.clav||0};
    const pe=D.pes||[{},{}];P.pes=pe.map(f=>({x:f.x||0,z:f.z||0,yaw:f.yaw||4,pitch:f.pitch||0}));this.tronco(P);this.fk();P.b=D.b.map((t,j)=>this.braco(t,j));return this.cache[nome]=P}
  misturar(a,b,t){const A=typeof a==='string'?this.pronta(a):a,B=typeof b==='string'?this.pronta(b):b,l=(x,y)=>x+(y-x)*t,P={};for(const k of['x','y','z','pyaw','tilt','lado','torce','bend','cy','cp','cr','clav'])P[k]=l(A[k],B[k]);let dy=((B.yaw-A.yaw)%360+540)%360-180;P.yaw=A.yaw+dy*t;P.giro=Math.abs(dy)>40?t:0;
    P.pes=[0,1].map(j=>{const o={};for(const k in A.pes[j])o[k]=l(A.pes[j][k]||0,B.pes[j][k]||0);return o});P.b=[0,1].map(j=>({q:A.b[j].q.map((q,k)=>q.clone().slerp(B.b[j].q[k],t)),dedos:A.b[j].dedos.map((q,k)=>q.clone().slerp(B.b[j].dedos[k],t))}));return P}
  aplicar(P,seg,vivo){const i=this.i,L=this.l,s=vivo?1:0,r=Math.sin(seg*1.55),o=Math.sin(seg*.73),o2=Math.sin(seg*.51+1);
    const p={...P,lado:P.lado+o*.7*s,torce:P.torce+o2*.9*s,bend:P.bend-r*.45*s,cy:P.cy+o2*2.6*s,cp:P.cp+o*1.2*s,clav:P.clav+(r+1)*.5*s,x:P.x+o*.0016*s,tilt:P.tilt+o*.5*s};this.tronco(p);
    this.lado.forEach((sd,j)=>{const nomes=['upperarm01','upperarm02','lowerarm01','lowerarm02','wrist'];nomes.forEach((b,k)=>L[i[b+'.'+sd.s]].copy(P.b[j].q[k]));if(s)L[i['upperarm01.'+sd.s]].premultiply(eixo(Z,sd.sg*(r*.5+o*.4)));
      const vv=eixo(new V().crossVectors(sd.h,sd.pal).normalize(),(o2*1.6+r*.8)*s);for(let d=0;d<5;d++)for(let f=0;f<3;f++){const q=L[i[`finger${d+1}-${f+1}.${sd.s}`]].copy(P.b[j].dedos[d*3+f]);if(d&&f===0)q.premultiply(vv)}});
    this.fk();
    // pés no chão: a bacia desce o que a perna pedir
    const pes=this.lado.map((sd,j)=>{const a=this.rest[i['foot.'+sd.s]],t=this.pontaPe[j],f=P.pes[j],q=eixo(Y,sd.sg*f.yaw).multiply(eixo(X,f.pitch+(P.giro?22*Math.max(0,Math.sin((P.giro*2-j*.9)*Math.PI*.9)):0))),base=new V(t.x*this.aperto+sd.sg*f.x*this.alt,t.y+(f.y||0),t.z+f.z*this.alt);const alvo=a.clone().sub(t).applyQuaternion(q).add(base);if(P.giro){const lev=Math.max(0,Math.sin((P.giro*2-j*.9)*Math.PI*.9));alvo.y+=lev*3}return{q,alvo}});
    let dy=0;this.lado.forEach((sd,j)=>{const h=this.p[i['upperleg01.'+sd.s]],a=pes[j].alvo,m=(sd.cx.length()+sd.cn.length())*.9975,hz=Math.hypot(h.x-a.x,h.z-a.z);dy=Math.min(dy,a.y+Math.sqrt(Math.max(1,m*m-hz*hz))-h.y)});if(dy<0)for(const x of this.p)x.y+=dy;
    this.lado.forEach((sd,j)=>{const h=this.p[i['upperleg01.'+sd.s]],a=pes[j].alvo,d=a.clone().sub(h),l1=sd.cx.length(),l2=sd.cn.length(),D=Math.min(d.length(),(l1+l2)*.9995),dn=d.normalize(),po=Z.clone().applyQuaternion(eixo(Y,sd.sg*(P.pes[j].yaw*.8)));po.addScaledVector(dn,-po.dot(dn)).normalize();
      const an=Math.acos(Math.max(-1,Math.min(1,(l1*l1+D*D-l2*l2)/(2*l1*D)))),u=dn.clone().multiplyScalar(Math.cos(an)).addScaledVector(po,Math.sin(an)),kn=h.clone().addScaledVector(u,l1),f=a.clone().sub(kn).normalize(),n=new V().crossVectors(po,dn).normalize(),qu=alinhar(sd.cx,X,u,n),qf=alinhar(sd.cn,X,f,n);
      const por=(b,q,ref,pos)=>{const k=i[b+'.'+sd.s];this.q[k].copy(q);this.p[k].copy(this.rest[k]).sub(ref).applyQuaternion(q).add(pos)};const rh=this.rest[i['upperleg01.'+sd.s]],rk=this.rest[i['lowerleg01.'+sd.s]];por('upperleg01',this.q[0].clone().slerp(qu,.8),rh,h.clone());por('upperleg02',qu,rh,h.clone());por('lowerleg01',qf,rk,kn);por('lowerleg02',qf,rk,kn);por('foot',pes[j].q,this.rest[i['foot.'+sd.s]],a)});
    const M=this.mat,e=1+.006*(r+1)*s;for(let k=0;k<this.nb;k++){const q=this.q[k],p=this.p[k],R=this.rest[k],b=k===i.spine01||k===i.spine02?e:1,x=q.x,y=q.y,z=q.z,w=q.w,o=k*16;
      const a=[1-2*(y*y+z*z),2*(x*y+w*z),2*(x*z-w*y),2*(x*y-w*z),1-2*(x*x+z*z),2*(y*z+w*x),2*(x*z+w*y),2*(y*z-w*x),1-2*(x*x+y*y)].map(n=>n*b);
      M[o]=a[0];M[o+1]=a[1];M[o+2]=a[2];M[o+3]=0;M[o+4]=a[3];M[o+5]=a[4];M[o+6]=a[5];M[o+7]=0;M[o+8]=a[6];M[o+9]=a[7];M[o+10]=a[8];M[o+11]=0;
      M[o+12]=p.x-(a[0]*R.x+a[3]*R.y+a[6]*R.z);M[o+13]=p.y-(a[1]*R.x+a[4]*R.y+a[7]*R.z);M[o+14]=p.z-(a[2]*R.x+a[5]*R.y+a[8]*R.z);M[o+15]=1}}
  ponto(P,idx,w){const M=this.mat,o=new V();for(let j=0;j<4;j++){if(!w[j])continue;const k=idx[j]*16;o.x+=w[j]*(M[k]*P.x+M[k+4]*P.y+M[k+8]*P.z+M[k+12]);o.y+=w[j]*(M[k+1]*P.x+M[k+5]*P.y+M[k+9]*P.z+M[k+13]);o.z+=w[j]*(M[k+2]*P.x+M[k+6]*P.y+M[k+10]*P.z+M[k+14])}return o}
}

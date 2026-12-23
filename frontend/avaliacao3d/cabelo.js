// Cabelos em mechas: lâminas finas com fios recortados no sombreador.
import {BufferGeometry,BufferAttribute,MeshStandardMaterial,Vector3,DoubleSide} from 'three';
const mix=(a,b,t)=>a+(b-a)*t,ss=(a,b,x)=>{const t=Math.max(0,Math.min(1,(x-a)/(b-a)));return t*t*(3-2*t)};
export const ESTILOS={f:['Rabo de cavalo','Coque','Solto'],m:['Curto','Topete','Raspado']};
const GLSL=`float hs(float n){return fract(sin(n*127.1)*43758.5);}float ns(float x){float i=floor(x),f=fract(x);return mix(hs(i),hs(i+1.),f*f*(3.-2.*f));}
vec3 brilho(vec3 c,vec3 T,vec3 N,vec3 V,float r){vec3 L=normalize(vec3(.25,.85,.55)),H=normalize(L+V);vec3 t1=normalize(T+N*(.06+r*.10)),t2=normalize(T-N*(.10-r*.12));float a=dot(t1,H),b=dot(t2,H);float s1=pow(sqrt(max(0.,1.-a*a)),130.),s2=pow(sqrt(max(0.,1.-b*b)),34.);float k=smoothstep(-.25,.45,dot(N,L));return k*(s1*.055*vec3(1.,.95,.88)+s2*(c*.75+.006)*(.35+.6*r));}`;
export function material(modo){const m=new MeshStandardMaterial({roughness:.95,envMapIntensity:.08,side:DoubleSide});m.uCap={value:0};m.customProgramCacheKey=()=>'fio-'+modo;
  m.onBeforeCompile=s=>{s.uniforms.uCap=m.uCap;
    s.vertexShader='attribute vec3 tg;attribute vec4 uvh;varying vec3 vTg;varying vec4 vU;\n'+s.vertexShader.replace('#include <skinnormal_vertex>',`#include <skinnormal_vertex>
      vec3 tq=tg;
      #ifdef USE_SKINNING
        tq=(mat3(boneMatX)*skinWeight.x+mat3(boneMatY)*skinWeight.y+mat3(boneMatZ)*skinWeight.z+mat3(boneMatW)*skinWeight.w)*tg;
      #endif
      vTg=normalMatrix*tq;vU=uvh;`);
    s.fragmentShader='varying vec3 vTg;varying vec4 vU;uniform float uCap;\n'+GLSL+'\n'+s.fragmentShader.replace('#include <color_fragment>',`#include <color_fragment>
      float rr;{float u=vU.x,t=vU.y,id=vU.z;${modo==='base'?`
        float n1=ns(u*420.),n2=ns(u*1100.+7.);rr=n1*.6+n2*.4;float bor=mix(uCap>.2?.95:.82,1.,hs(floor(u*900.)));
        if(uCap>1.5){float g=hs(floor(u*1300.)+floor(t*150.)*71.);if(t>.62&&g<smoothstep(.62,1.,t)*1.05)discard;rr=.35+.4*g;}
        else if(uCap>.5){float g=hs(floor(u*1100.)+floor(t*90.)*57.);if(t>.84&&g<smoothstep(.84,1.,t)*1.02)discard;rr=.45+.55*g;}
        else if(t>bor)discard;
        diffuseColor.rgb*=(.50+.55*rr)*(uCap>.5&&uCap<1.5?mix(.20,.72,smoothstep(.02,.30,dot(diffuse,vec3(.33)))):1.);`:`
        float f=ns(u*7.+id*91.)*.65+ns(u*17.+id*37.)*.35;rr=f*.6+hs(id*13.7)*.4;float bo=abs(u-.5)*2.;float cor=.10+.62*smoothstep(.72,1.,t)+.45*smoothstep(.55,1.,bo)+vU.w*.75*smoothstep(.30,.10,t);if(f<cor)discard;
        diffuseColor.rgb*=(.50+.80*rr)*mix(.62,1.08,smoothstep(0.,.35,t));`}}`)
      .replace('#include <normal_fragment_maps>','#include <normal_fragment_maps>\nnormal=normalize(vNormal)'+(modo==='base'?'*faceDirection;':';'))
      .replace('#include <opaque_fragment>','outgoingLight+=brilho(diffuseColor.rgb,normalize(vTg),normal,normalize(vViewPosition),rr);\n#include <opaque_fragment>')};return m}
const rng=s=>()=>{s|=0;s=s+0x6D2B79F5|0;let t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296};
// superfície neutra (corpo + touca) com busca do vértice mais próximo
class Sup{constructor(fi,filtro){const P=fi.Pn,N=fi.Nn;this.g=new Map();this.P=P;this.N=N;this.c=.3;for(let i=0;i<fi.n;i++)if(filtro(P[i*3],P[i*3+1],P[i*3+2],fi.X[i])){const k=this.k(P[i*3],P[i*3+1],P[i*3+2]);(this.g.get(k)||this.g.set(k,[]).get(k)).push(i)}}
  k(x,y,z){const c=this.c;return(Math.floor(x/c)+50)*1e6+(Math.floor(y/c))*1e3+Math.floor(z/c)+50}
  perto(p){const c=this.c,X=Math.floor(p[0]/c)+50,Y=Math.floor(p[1]/c),Z=Math.floor(p[2]/c)+50;let b=1e9,r=-1;for(let R=1;R<5;R++){for(let i=-R;i<=R;i++)for(let j=-R;j<=R;j++)for(let k=-R;k<=R;k++){if(R>1&&Math.max(Math.abs(i),Math.abs(j),Math.abs(k))<R)continue;const l=this.g.get((X+i)*1e6+(Y+j)*1e3+Z+k);if(l)for(const v of l){const d=(this.P[v*3]-p[0])**2+(this.P[v*3+1]-p[1])**2+(this.P[v*3+2]-p[2])**2;if(d<b){b=d;r=v}}}if(r>=0&&b<(R*c)**2)break}return r}
}
// Desce e arredonda a linha do cabelo na testa e nas têmporas. A borda volta a encostar na pele e fica presa ao vértice mais próximo.
export function linhaDoCabelo(m,fi){const c=m.cab,P=fi.Pn,N=fi.Nn,fem=m.sexo==='f',yc=(fem?.9254:.9286)*m.H,t=touca(m,fi),sup=new Sup(fi,(x,y,z,X)=>X[1]>.88&&X[3]<.3&&X[3]>=0);
  for(let a=0;a<c.na;a++){const b=(a*c.nr+c.nr-1)*3,bx=Math.abs(t.p[b]),bz=t.p[b+2];if(bz<.30)continue;const desce=(fem?mix(.05,.085,ss(.52,.05,bx)):mix(.035,.060,ss(.50,.10,bx)))*ss(.30,.70,bz);
    for(let j=Math.floor(c.nr*.55);j<c.nr;j++){const i=a*c.nr+j,o=i*3,w=ss(.50,1,j/(c.nr-1));const p=[t.p[o],t.p[o+1],t.p[o+2]],e=sup.perto(p),al=q=>(q[0]-P[e*3])*N[e*3]+(q[1]-P[e*3+1])*N[e*3+1]+(q[2]-P[e*3+2])*N[e*3+2],h=Math.max(al(p),mix(.055,.012,w*w)*(fem?1:1.4)),q=[p[0]*(1+.015*w),p[1]-desce*w,p[2]+desce*w*.25],g=sup.perto(q);if(e<0||g<0)continue;
      const k=(q[0]-P[g*3])*N[g*3]+(q[1]-P[g*3+1])*N[g*3+1]+(q[2]-P[g*3+2])*N[g*3+2];for(let u=0;u<3;u++){q[u]+=N[g*3+u]*(h-k);c.off[o+u]=Math.round((q[u]-P[g*3+u])*1000);c.tri[o+u]=g;c.bar[o+u]=85}}}}
export function touca(m,fi){ // touca neutra: posições e normais (dm)
  const c=m.cab,P=fi.Pn,p=new Float32Array(c.n*3),n=new Float32Array(c.n*3);for(let i=0;i<c.n;i++){const T=c.bar[i*3]+c.bar[i*3+1]+c.bar[i*3+2];for(let j=0;j<3;j++){let s=c.off[i*3+j]/1000;for(let q=0;q<3;q++)s+=P[c.tri[i*3+q]*3+j]*c.bar[i*3+q]/T;p[i*3+j]=s}}
  const ce=[0,0,0];for(let i=0;i<c.n;i++)for(let j=0;j<3;j++)ce[j]+=p[i*3+j]/c.n;const a=new Vector3(),b=new Vector3(),d=new Vector3();
  for(let x=0;x<c.na;x++)for(let j=0;j<c.nr;j++){const i=x*c.nr+j,e=((x+2)%c.na)*c.nr+j,f=((x-2+c.na)%c.na)*c.nr+j,g=x*c.nr+Math.min(c.nr-1,j+1),h=x*c.nr+Math.max(0,j-1);a.set(p[e*3]-p[f*3],p[e*3+1]-p[f*3+1],p[e*3+2]-p[f*3+2]);b.set(p[g*3]-p[h*3],p[g*3+1]-p[h*3+1],p[g*3+2]-p[h*3+2]);d.set(p[i*3]-ce[0],p[i*3+1]-ce[1],p[i*3+2]-ce[2]);a.cross(b);if(j<2||a.length()<1e-7)a.copy(d);if(a.dot(d)<0)a.negate();a.normalize();n.set([a.x,a.y,a.z],i*3)}
  return{p,n,ce}}
export class Fios{
  constructor(m,fi,to,estilo){this.m=m;this.fi=fi;this.L=[];const r=this.r=rng(11);this.to=to;this.yc=(m.sexo==='f'?.9254:.9286)*m.H;
    if(m.sexo==='f'){if(estilo===2)this.solto();else{this.preso();if(estilo===1)this.coque()}}else if(estilo<2)this.curto(estilo===1);
    this.montar()}
  cap(a,s){const c=this.m.cab,A=((a%1)+1)%1*c.na,i=Math.floor(A)%c.na,k=(i+1)%c.na,f=A-Math.floor(A),J=s*(c.nr-1),j=Math.min(c.nr-2,Math.floor(J)),g=J-j,o=(q)=>{const v=[0,0,0];for(const [x,y,w] of[[i,j,(1-f)*(1-g)],[k,j,f*(1-g)],[i,j+1,(1-f)*g],[k,j+1,f*g]])for(let e=0;e<3;e++)v[e]+=q[(x*c.nr+y)*3+e]*w;return v};return{p:o(this.to.p),n:o(this.to.n)}}
  // rabo e coque: mechas penteadas da testa até o elástico
  preso(){const r=this.r;for(let i=0;i<900;i++){let a=(i+r())/900,h=.004+.024*r(),P=[],N=[],de=(r()-.5)*.012,s0=1-.07*r()*r(),fim=.03+.05*r();for(let k=0;k<12;k++){const s=mix(s0,fim,k/11),c=this.cap(a+de*Math.sin(k*.5),s),e=h*Math.sin(Math.min(1,(1-s+.02)*6)*1.57);P.push(c.p.map((x,j)=>x+c.n[j]*e));N.push(c.n)}this.L.push({P,N,w:mix(.045,.085,r()),t0:.10,inv:0,mac:1})}
    // fios curtinhos na linha da testa
    for(let i=0;i<420;i++){const a=r(),s0=1.0-.012*r(),P=[],N=[],c0=this.cap(a,s0);if(c0.p[2]<.2)continue;const f=mix(.05,.12,r()),de=(r()-.5)*.02;for(let k=0;k<5;k++){const c=this.cap(a+de*k/4,s0-f*k/4),l=-.004+.010*k/4;P.push(c.p.map((x,j)=>x+c.n[j]*l-(j===1?(1-k/4)*.018*r():0)));N.push(c.n)}this.L.push({P,N,w:.014,t0:0})}
    // fiapos soltos na nuca e nas têmporas
    for(let i=0;i<70;i++){const a=r(),c=this.cap(a,.97),d=[c.n[0]*.5+(r()-.5)*.6,-.75,c.n[2]*.35-.25],P=[],N=[];if(c.p[2]>-.05)continue;let p=c.p.slice();const L=.05+.11*r();for(let k=0;k<5;k++){P.push(p.slice());N.push(c.n);p=p.map((x,j)=>x+d[j]*L/4+(j===1?-.004*k:0))}this.L.push({P,N,w:.016,t0:0})}}
  coque(){const r=this.r,b=this.cap(0,.0),n=new Vector3(...b.n).normalize(),c=b.p.map((x,j)=>x+n.getComponent(j)*.20),u=new Vector3(1,0,0),v=new Vector3().crossVectors(n,u).normalize();u.crossVectors(v,n);this.bola={c,n,u,v};
    for(let i=0;i<360;i++){const ax=new Vector3().copy(n).multiplyScalar(mix(.35,1,r())).addScaledVector(u,(r()-.5)*1.3).addScaledVector(v,(r()-.5)*1.3).normalize(),e1=new Vector3().crossVectors(ax,Math.abs(ax.y)<.9?new Vector3(0,1,0):u).normalize(),e2=new Vector3().crossVectors(ax,e1),R=mix(.40,.445,r()),f0=r()*6.28,arc=mix(2,3.6,r()),lat=(r()-.5)*.7,P=[],N=[];for(let k=0;k<12;k++){const f=f0+arc*k/11,q=new Vector3().addScaledVector(e1,Math.cos(f)*Math.cos(lat)).addScaledVector(e2,Math.sin(f)*Math.cos(lat)).addScaledVector(ax,Math.sin(lat)),al=q.dot(n);q.addScaledVector(n,-al*.24);P.push([c[0]+q.x*R,c[1]+q.y*R,c[2]+q.z*R]);N.push([q.x,q.y,q.z])}this.L.push({P,N,w:.075,t0:.2,cab:1})}}
  // solto: nasce na risca e desce contornando cabeça, pescoço e ombros
  solto(){const r=this.r,H=this.m.H,yc=this.yc,sup=new Sup(this.fi,(x,y,z,X)=>X[1]>.70&&X[3]<.55&&X[3]>=0),ce=this.to.ce,c=this.m.cab,risca=.10;const tp=[];for(let i=0;i<c.n;i++)if(this.to.p[i*3+1]>yc+.35)tp.push(i);
    const cp=p=>{let b=1e9,k=0;for(let i=0;i<c.n;i+=2){const d=(this.to.p[i*3]-p[0])**2+(this.to.p[i*3+1]-p[1])**2+(this.to.p[i*3+2]-p[2])**2;if(d<b){b=d;k=i}}return[k,b]};
    for(let i=0;i<900;i++){const a=r(),s0=mix(.72,1,Math.sqrt(r())),k0=this.cap(a,s0);if(k0.p[2]<.10)continue;const lado=k0.p[0]>=risca?1:-1;if(Math.abs(k0.p[0]-risca)<.30&&r()<.35)k0.p[0]=risca+lado*.012;const P=[],N=[],h=mix(.018,.055,r()),n0=9;let p=k0.p.slice();for(let k=0;k<n0;k++){let b=1e9,q=0;for(let j=0;j<c.n;j++){const d=(this.to.p[j*3]-p[0])**2+(this.to.p[j*3+1]-p[1])**2+(this.to.p[j*3+2]-p[2])**2;if(d<b){b=d;q=j}}const T=this.to,n=[T.n[q*3],T.n[q*3+1],T.n[q*3+2]],al=(p[0]-T.p[q*3])*n[0]+(p[1]-T.p[q*3+1])*n[1]+(p[2]-T.p[q*3+2])*n[2],e=h*Math.min(1,.25+k*.3);p=p.map((x,j)=>x+n[j]*(e-al));P.push(p.slice());N.push(n);const v=[lado*1,.10-.75*ss(.25,.6,Math.abs(p[0])),-.42],dn=v[0]*n[0]+v[1]*n[1]+v[2]*n[2],u=v.map((x,j)=>x-n[j]*dn),l=Math.hypot(...u)||1;p=p.map((x,j)=>x+u[j]/l*.062)}this.L.push({P,N,w:mix(.045,.09,r()),t0:.10,inv:0,mac:1})}
    for(let i=0;i<1500;i++){let q,frente=null;if(i>=980){const a=.5+(r()-.5)*.62,s=i%3?.955+.045*r():.80+.16*r(),k=this.cap(a,s);if(k.p[2]<.15){const b=this.cap(a+.5,s);frente=b.p[2]>.15?b:null}else frente=k;if(!frente)continue;q=0}else if(i<600){const z=mix(-.62,.98,r());let b=1e9,k=0;for(const j of tp){const d=(this.to.p[j*3]-risca)**2*3+(this.to.p[j*3+2]-z)**2-this.to.p[j*3+1]*.02;if(d<b){b=d;k=j}}q=k}else q=tp[Math.floor(r()*tp.length)];
      let p=frente?frente.p.slice():[this.to.p[q*3],this.to.p[q*3+1],this.to.p[q*3+2]],sd=p[0]>=risca?1:-1;if(i<600)sd=i%2?1:-1;const cort=p[2]>.42&&(frente||i<600);p[0]+=sd*.015;const cam=mix(.015,.13,r()),fim=H*mix(.735,.800,r()),P=[],N=[],v=frente?[sd*.7,.55,-.35]:[sd*.6,.1,0],onda=r()*6.28,am=mix(.0,.022,r());let n=[0,1,0];
      for(let k=0;k<78&&p[1]>fim;k++){P.push(p.slice());N.push(n.slice());const abre=cort&&Math.abs(p[0])<.70&&p[1]>yc-.1;const g=abre?[sd*1.15,frente&&k<4?.45:-.42,-.34]:[sd*.55*ss(yc+.55,yc+1.1,p[1])*1,-1,cort?-.05:-.30*ss(yc+1.1,yc+.2,p[1])*ss(-.75,.1,p[2])];const al=frente&&k<9?.35:.55;for(let j=0;j<3;j++)v[j]=mix(v[j],g[j],al);const l=Math.hypot(...v)||1,st=.095;let w=p.map((x,j)=>x+v[j]/l*st);w[0]+=Math.sin(onda+k*.5)*am*ss(yc+.3,yc-.6,p[1]);
        // afasta da touca, do rosto e do corpo
        if(w[1]>yc-.55){const [e,b]=cp(w),N0=this.to.n,Q=this.to.p,h=(w[0]-Q[e*3])*N0[e*3]+(w[1]-Q[e*3+1])*N0[e*3+1]+(w[2]-Q[e*3+2])*N0[e*3+2];if(b<.12&&h<cam)for(let j=0;j<3;j++)w[j]+=N0[e*3+j]*(cam-h);if(b<.12)n=[N0[e*3],N0[e*3+1],N0[e*3+2]]}
        const e=sup.perto(w);if(e>=0){const S=sup.P,M=sup.N,h=(w[0]-S[e*3])*M[e*3]+(w[1]-S[e*3+1])*M[e*3+1]+(w[2]-S[e*3+2])*M[e*3+2],mi=w[1]>yc-.5?.05+cam*.5:.07+cam;if(h<mi)for(let j=0;j<3;j++)w[j]+=M[e*3+j]*(mi-h);if(w[1]<yc-.5){const f=.35;n=n.map((x,j)=>mix(x,M[e*3+j],f))}}
        if(w[1]<yc+.62){const li=cort?mix(.86,.60,ss(yc+.6,yc-.2,w[1])):mix(.40,.16,ss(yc+.6,yc-.2,w[1]));if(w[2]>li)w[2]=mix(w[2],li,.45);const ab=(cort?mix(.60,.76,ss(yc+.62,yc+.1,w[1])):mix(.66,.80,ss(yc+.6,yc+.1,w[1])))*ss(yc-1.5,yc-.5,w[1]);if(w[2]>-.25&&Math.abs(w[0])<ab)w[0]=mix(w[0],sd*ab,.6)}
        for(let j=0;j<3;j++)v[j]=w[j]-p[j];p=w}
      if(P.length>8){const M=16,Q=[],R=[];for(let k=0;k<M;k++){const t=k/(M-1)*(P.length-1),a=Math.min(P.length-2,Math.floor(t)),f=t-a;Q.push(P[a].map((x,j)=>mix(x,P[a+1][j],f)));R.push(N[a].map((x,j)=>mix(x,N[a+1][j],f)))}for(let it=0;it<2;it++)for(let k=1;k<M-1;k++)Q[k]=Q[k].map((x,j)=>x*.5+(Q[k-1][j]+Q[k+1][j])*.25);this.L.push({P:Q,N:R,w:mix(.09,.16,r()),t0:.10,cai:1,mac:frente?1:0})}}}
  // curto: tufos com direção; topete: frente alta penteada para trás
  curto(top){const r=this.r,yc=this.yc;for(let i=0;i<(top?6000:6800);i++){const a=r(),s=Math.sqrt(r())*(i%5?.97:1),c=this.cap(a,s),n=c.n,Y=c.p[1]-yc,z=c.p[2],alto=ss(.52,.98,Y),fr=ss(.1,.95,z),la=1-alto,bx=ss(.45,-.15,Y);
      let f=top?[c.p[0]*.10+(r()-.5)*.16,.30*fr*alto,mix(-1,-.80,fr)]:[c.p[0]*.25+.30*fr+(r()-.5)*.38,0,mix(.60,1,fr)];f=[f[0]*alto+n[0]*.02,mix(f[1],-1,la),mix(f[2],-.35,la)];
      // lateral baixa (degradê até a orelha), topo com volume
      const L=mix(mix(.12,.065,bx),top?mix(.18,.40,fr):mix(.20,.17,fr),alto)*mix(.75,1.15,r()),er=mix(.02,top?mix(.25,.85,fr):.34,alto),P=[],N=[];let p=c.p.map((x,j)=>x-n[j]*.040+(r()-.5)*.008),d=n.map((x,j)=>x*er+f[j]);const lev=mix(.004,top?.055:.040,r()*alto);
      for(let k=0;k<5;k++){P.push(p.map((x,j)=>x+n[j]*lev*Math.min(1,k*.6)));N.push(n);const l=Math.hypot(...d);p=p.map((x,j)=>x+d[j]/l*L/4);const dn=d[0]*n[0]+d[1]*n[1]+d[2]*n[2];d=d.map((x,j)=>x-n[j]*dn*(top?.40:.55)+f[j]*.25-c.n[j]*.05*la)}
      this.L.push({P,N,w:mix(.030,.060,r())*mix(.85,1,alto),t0:.10})}}
  montar(){const L=this.L,fi=this.fi,sup=new Sup(fi,(x,y,z,X)=>X[1]>.70&&X[3]<.55&&X[3]>=0);let nn=0;L.forEach(l=>nn+=l.P.length);const nv=nn*2,g=this.g=new BufferGeometry(),uv=new Float32Array(nv*4),si=new Uint8Array(nv*4),sw=new Float32Array(nv*4),I=[],cb=this.m.ossos.indexOf('head'),r=this.r;this.nn=nn;this.ref=new Uint32Array(nn);this.off=new Float32Array(nn*3);this.nr=new Float32Array(nn*3);this.lar=new Float32Array(nn);this.ini=[];
    const topoCabeca=sup.perto([0,this.yc+.95,.1]);let o=0;L.forEach((l,q)=>{const M=l.P.length;this.ini.push([o,M]);const id=r();for(let k=0;k<M;k++,o++){const p=l.P[k],e=l.cab?topoCabeca:sup.perto(p);const ref=e<0?topoCabeca:e;this.ref[o]=ref;for(let j=0;j<3;j++){this.off[o*3+j]=p[j]-sup.P[ref*3+j];this.nr[o*3+j]=l.N[k][j]}const t=k/(M-1);this.lar[o]=l.w*(l.cai?mix(.55,1,ss(0,.3,t))*mix(1,.55,ss(.75,1,t)):mix(1,.35,t*t)*(l.mac?mix(.35,1,ss(0,.22,t)):1));
        const w=l.cai?ss(this.yc-.45,this.yc-1.35,p[1]):0;for(let s=0;s<2;s++){const v=o*2+s;uv.set([s,mix(l.t0,1,t)*(l.inv===0?.70:1),id,l.mac||0],v*4);if(w>0){const W=fi.W[ref].slice().sort((a,b)=>b[1]-a[1]).slice(0,3),S=W.reduce((a,b)=>a+b[1],0)||1;si[v*4]=cb;sw[v*4]=1-w;W.forEach(([b,u],x)=>{si[v*4+1+x]=b;sw[v*4+1+x]=u/S*w})}else{si[v*4]=cb;sw[v*4]=1}}
        if(k<M-1){const a=o*2;I.push(a,a+1,a+2,a+1,a+3,a+2)}}});
    this.pos=new Float32Array(nv*3);this.nor=new Float32Array(nv*3);this.tg=new Float32Array(nv*3);for(const [n,a] of[['position',this.pos],['normal',this.nor],['tg',this.tg]])g.setAttribute(n,new BufferAttribute(a,3));g.setAttribute('uvh',new BufferAttribute(uv,4));g.setAttribute('skinIndex',new BufferAttribute(si,4));g.setAttribute('skinWeight',new BufferAttribute(sw,4));g.setIndex(nv>65535?new BufferAttribute(Uint32Array.from(I),1):I);this.L=null}
  vestir(P,k){const {ref,off,nr,lar,pos,nor,tg}=this,c=new Float32Array(this.nn*3);for(let i=0;i<this.nn;i++)for(let j=0;j<3;j++)c[i*3+j]=P[ref[i]*3+j]+off[i*3+j]*k;
    for(const [a,M] of this.ini)for(let q=0;q<M;q++){const i=a+q,x=(q<M-1?i+1:i)*3,y=(q>0?i-1:i)*3,o=i*3;let tx=c[x]-c[y],ty=c[x+1]-c[y+1],tz=c[x+2]-c[y+2];const l=Math.hypot(tx,ty,tz)||1;tx/=l;ty/=l;tz/=l;const nx=nr[o],ny=nr[o+1],nz=nr[o+2];let sx=ty*nz-tz*ny,sy=tz*nx-tx*nz,sz=tx*ny-ty*nx;const s=Math.hypot(sx,sy,sz)||1,w=lar[i]*k*.5;sx/=s;sy/=s;sz/=s;for(let e=0;e<2;e++){const v=(i*2+e)*3,f=e?1:-1;pos[v]=c[o]+sx*w*f;pos[v+1]=c[o+1]+sy*w*f;pos[v+2]=c[o+2]+sz*w*f;const a1=nx+sx*f*.45,a2=ny+sy*f*.45,a3=nz+sz*f*.45,L=Math.hypot(a1,a2,a3)||1;nor[v]=a1/L;nor[v+1]=a2/L;nor[v+2]=a3/L;tg[v]=tx;tg[v+1]=ty;tg[v+2]=tz}}
    for(const n of['position','normal','tg'])this.g.attributes[n].needsUpdate=true}
}
// mechas do rabo, refeitas a cada quadro em volta da corda simulada
export class Rabo{
  constructor(){const r=rng(5),N=this.N=130,S=this.S=15,nv=N*S*2,uv=new Float32Array(nv*4),I=[];this.f=[];for(let i=0;i<N;i++){const a=r()*6.283,d=Math.sqrt(r());this.f.push({a,d,l:mix(.74,1.0,r()),o:r()*6.28,w:mix(.45,.95,r()),am:mix(.05,.22,r())});const id=r();for(let s=0;s<S;s++)for(let e=0;e<2;e++){const v=(i*S+s)*2+e;uv.set([e,mix(.2,1,s/(S-1)),id,0],v*4);if(s<S-1&&!e)I.push(v,v+1,v+2,v+1,v+3,v+2)}}
    const g=this.g=new BufferGeometry();this.pos=new Float32Array(nv*3);this.nor=new Float32Array(nv*3);this.tg=new Float32Array(nv*3);for(const [n,a] of[['position',this.pos],['normal',this.nor],['tg',this.tg]])g.setAttribute(n,new BufferAttribute(a,3));g.setAttribute('uvh',new BufferAttribute(uv,4));g.setIndex(I)}
  mover(cv,raio){const S=this.S,Q=[],X=new Vector3(1,0,0);for(let s=0;s<=40;s++){const t=s/40,c=cv.getPoint(t),T=cv.getTangent(t),U=new Vector3().crossVectors(T,X).normalize(),W=new Vector3().crossVectors(U,T).normalize();Q.push({c,T,U,W,r:raio(t)})}
    const {pos,nor,tg}=this;this.f.forEach((f,i)=>{let ant=null;for(let s=0;s<S;s++){const t=s/(S-1)*f.l,q=Q[Math.min(40,Math.round(t*40))],R=q.r*f.d*(1+.0*s)+.05,ca=Math.cos(f.a),sa=Math.sin(f.a),on=Math.sin(f.o+t*9)*f.am*t*2;const nx=q.W.x*ca+q.U.x*sa,ny=q.W.y*ca+q.U.y*sa,nz=q.W.z*ca+q.U.z*sa,sx=q.T.y*nz-q.T.z*ny,sy=q.T.z*nx-q.T.x*nz,sz=q.T.x*ny-q.T.y*nx,px=q.c.x+nx*R+sx*on,py=q.c.y+ny*R+sy*on,pz=q.c.z+nz*R+sz*on,w=f.w*.5*(s===0?.4:1)*mix(1,.45,(s/(S-1))**2);for(let e=0;e<2;e++){const v=((i*S+s)*2+e)*3,g=e?1:-1;pos[v]=px+sx*w*g;pos[v+1]=py+sy*w*g;pos[v+2]=pz+sz*w*g;const a1=nx+sx*g*.4,a2=ny+sy*g*.4,a3=nz+sz*g*.4,L=Math.hypot(a1,a2,a3);nor[v]=a1/L;nor[v+1]=a2/L;nor[v+2]=a3/L;tg[v]=q.T.x;tg[v+1]=q.T.y;tg[v+2]=q.T.z}}});
    for(const n of['position','normal','tg'])this.g.attributes[n].needsUpdate=true}
}

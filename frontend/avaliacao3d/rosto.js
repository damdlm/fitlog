// Rosto: expressão e traços esculpidos na malha neutra.
// Coordenadas em dm: x lateral, Y a partir da altura dos olhos (yc), z frente. O deslocamento vale para os dois lados.
const ss=(a,b,x)=>{const t=Math.max(0,Math.min(1,(x-a)/(b-a)));return t*t*(3-2*t)},gau=(x,y,cx,cy,sx,sy)=>Math.exp(-(((x-cx)/sx)**2+((y-cy)/sy)**2));
// yc: altura de referência; olho: [x, Y]; boca: [altura no meio, meia largura, subida do canto]
export const ROSTO={f:{yc:.9254,olho:[.284,.194],boca:[-.412,.235,.032]},m:{yc:.9286,olho:[.304,.182],boca:[-.522,.250,.034]}};
export function esculpirRosto(X,H,sexo){const R=ROSTO[sexo],fem=sexo==='f',[by,bw,bs]=R.boca,[ox,oy]=R.olho,d=new Float32Array(X.length*3);
  X.forEach(([x0,y,z,b],i)=>{const Y=(y-R.yc)*H;if(Y<-1.25||Y>1.0||b>.3)return;const s=x0<0?-1:1,x=Math.abs(x0);let dx=0,dy=0,dz=0;
    if(b<0){return} // olhos (peças soltas) ficam onde estão
    const fr=ss(.35,.8,z),face=ss(.75,1.05,z);
    // sorriso leve: canto da boca sobe e recua, bochecha enche, pálpebra de baixo acompanha
    {const f=fem?1:.85,c=gau(x,Y,bw+.02,by+bs,.10,.085)*face;dx+=.012*f*c;dy+=.014*f*c;dz-=.010*f*c;
      const li=by+bs*(x/bw)**2;if(Y<li)dy+=.010*Math.exp(-(((li-Y)/.07)**2)-(x/.17)**2)*face; // boca fechada no meio
      const q=gau(x,Y,bw+.13,by+.27,.13,.12)*face;dy+=.018*f*q;dz+=.028*f*q;
      const p=gau(x,Y,ox,oy-.060,.10,.030)*face;dy+=.010*f*p}
    // pálpebra de cima mais baixa: olhar relaxado
    {const p=gau(x,Y,ox,oy+.055,.115,.024)*face;dy-=.008*p}
    if(fem){
      // queixo e mandíbula mais finos, maçã do rosto marcada
      const q=ss(-.05,-.55,Y)*(1-ss(-.74,-1.0,Y)*.8)*ss(-.05,.45,z);dx-=x*.115*q;
      dx-=x*.045*ss(.45,.05,Y)*ss(-.40,-.15,Y)*ss(.30,.70,z);
      const ma=gau(x,Y,.46,-.03,.15,.10)*fr;dx+=.012*ma;dz+=.018*ma;
      // nariz menor e mais fino
      const n=ss(-.40,-.30,Y)*ss(.10,-.08,Y)*ss(1.10,1.24,z)*(1-ss(.17,.27,x));dx-=x*.20*n;dz-=.030*gau(x,Y,0,-.17,.11,.10)*face;dy+=.014*gau(x,Y,0,-.20,.12,.09)*face;
      // lábios cheios
      dz+=.026*gau(x,Y,0,by+.035,.11,.035)*face+.034*gau(x,Y,0,by-.065,.11,.045)*face;
      // testa e osso da sobrancelha lisos
      dz-=.016*gau(x,Y,.20,.36,.20,.08)*fr}
    else{
      // sobrancelha mais baixa, mandíbula e queixo firmes
      const t=gau(x,Y,.24,.37,.17,.07)*fr;dy-=.018*t;dz+=.016*t;
      const mj=gau(x,Y,.53,-.62,.14,.17)*ss(.15,.45,z)*(1-ss(1.05,1.25,z));dx+=.022*mj;dz+=.008*mj;
      dz+=.020*gau(x,Y,0,-.82,.20,.10)*face;
      const n=ss(-.46,-.36,Y)*ss(.05,-.12,Y)*ss(1.24,1.38,z)*(1-ss(.18,.28,x));dx-=x*.10*n;
      dz+=.014*gau(x,Y,0,by-.075,.12,.05)*face}
    d[i*3]=dx*s;d[i*3+1]=dy;d[i*3+2]=dz});
  return d}

// Tela Avaliação Física: medidas, composição, evolução e o corpo 3D.
// Gera static/js/avaliacao-fisica.min.js (ver README.md desta pasta).
import {Malha,MEDIDAS,SEIOS} from './corpo.js';import {Avatar,Palco,ORDEM,BOTOES,nomePose,ESTILOS} from './cena.js';import * as C from './calc.js';import {ler,conferir,conferirConjunto} from './valida.js';import {gorduraVisual} from './relevo.js';import {Vector3} from 'three';
const raiz=document.getElementById('avf'),D=JSON.parse(document.getElementById('avfDados').textContent),U=D.usuario;
// Só leitura: o professor vendo o aluno. Sem lançar, editar, compartilhar, trocar aparência nem fazer poses.
const L=!!D.leitura;
const $=(s,e=raiz)=>e.querySelector(s),$$=(s,e=raiz)=>[...e.querySelectorAll(s)],esc=s=>String(s??'').replace(/[&<>"']/g,c=>`&#${c.charCodeAt(0)};`);
const nf=(v,d=1)=>v==null||isNaN(v)?'–':Number(v).toLocaleString('pt-BR',{minimumFractionDigits:0,maximumFractionDigits:d});
const dt=(d,o={day:'2-digit',month:'short',year:'numeric'})=>new Date(d+'T12:00').toLocaleDateString('pt-BR',o).replace(/\./g,'').replace(/ de /g,' ');
const INFO={tx:['Tórax','Na altura dos mamilos, braços soltos ao lado do corpo.'],ci:['Cintura','Na parte mais estreita do tronco, no fim da expiração.'],ba:['Abdômen','Na altura do umbigo, sem prender a barriga.'],qd:['Quadril','Na maior volta dos glúteos, pés juntos.'],cx:['Coxa','No meio da coxa esquerda, peso nas duas pernas.'],pt:['Panturrilha','Na maior volta da panturrilha esquerda.'],br:['Braço','No meio do braço esquerdo, relaxado.'],an:['Antebraço','Na maior volta do antebraço esquerdo.']};
if(U.sexo==='f')INFO.tx[1]='Na altura dos mamilos, por cima dos seios, sem apertar a fita e com os braços soltos.';
const ROT_DOB={dPe:'Peitoral',dAb:'Abdominal',dCx:'Coxa',dTr:'Tríceps',dSi:'Supra-ilíaca'};
// Avaliações e aparência vêm do servidor (valem em qualquer aparelho); o gráfico escolhido fica só neste.
// A aparência também fica aqui, de reserva para quando o envio falhar.
const LS='fitlog:avaliacao3d:'+U.id,RASC=LS+':rascunho';let pref={};try{pref=JSON.parse(localStorage.getItem(LS))||{}}catch(e){}
if(L)pref={metrica:pref.metrica,ap:U.aparencia};else if(U.aparencia&&!pref.pendente)pref.ap=U.aparencia;
const S={avs:D.avaliacoes,av:null,aba:'medidas',medida:'ci',comp:false,form:null,metrica:pref.metrica||'peso'};
const salvarPref=()=>{if(L)return;try{localStorage.setItem(LS,JSON.stringify({ap:pref.ap,pendente:pref.pendente,metrica:S.metrica}))}catch(e){}};
// Espera a pessoa parar de experimentar e manda a escolha; o que falhar vai na próxima visita.
let tAp;function enviarAparencia(){clearTimeout(tAp);tAp=setTimeout(async()=>{const ap_=pref.ap,{ok}=await enviar('PUT',raiz.dataset.aparencia,ap_);if(ok&&pref.ap===ap_){pref.pendente=false;salvarPref()}},700)}
const lista=()=>S.avs.slice().sort((a,b)=>a.data<b.data?-1:a.data>b.data?1:0);
const atual=()=>{const l=lista();return l.find(a=>a.id===S.av)||l[l.length-1]};
const escuro=()=>document.documentElement.getAttribute('data-bs-theme')==='dark';
const EXPIROU='Sua sessão expirou. Entre de novo: o que você digitou fica guardado nesta aba.';
async function enviar(metodo,url,corpo){
  let resp,j=null;
  try{resp=await fetch(url,{method:metodo,credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content},body:corpo?JSON.stringify(corpo):undefined})}
  catch(e){return{ok:false,j:{erro:'Sem conexão. Tente de novo.'}}}
  try{j=await resp.json()}catch(e){}
  // Sem sessão, o servidor manda para o login: o fetch segue e recebe uma página com status 200.
  if(!j)return{ok:false,expirou:resp.redirected||resp.status===400,j:{erro:resp.status===429?'Muitas tentativas. Aguarde alguns minutos.':resp.redirected||resp.status===400?EXPIROU:'Não foi possível salvar. Tente de novo.'}};
  if(!resp.ok&&!j.erro)j.erro='Não foi possível salvar. Tente de novo.';
  if(j.erro==='assinatura_necessaria')j.erro='Assine o Plano Fit para continuar.';
  return{ok:resp.ok,status:resp.status,j}}
const calmo=matchMedia('(prefers-reduced-motion:reduce)').matches;
// ---------- 3D
let palco,malhas={},A,B,cache=new Map();
const PELES=[['#f0cfb4','Clara'],['#e3b796','Média clara'],['#cf9d74','Média'],['#a9744d','Morena'],['#7b4e33','Escura'],['#523324','Muito escura']],CABELOS=[['#231a16','Preto'],['#4c2f1e','Castanho'],['#8a5a32','Castanho claro'],['#c49a5b','Loiro'],['#8d8a86','Grisalho']],TECIDOS=[[null,'Cores originais do modelo'],['#1f7a8c','Azul-petróleo'],['#26304f','Azul-marinho'],['#2c2e33','Preto'],['#5a3a2c','Bege e marrom','#d9bd98'],['#b3243a','Vermelho'],['#8c2f55','Vinho'],['#4d6b3c','Verde']],ROUPAS={f:['Biquíni','Conjunto 1','Conjunto 2'],m:['Sunga','Bermuda']};
const menor=()=>C.idade(U.nasc,hoje())<18;
// Preferência guardada pode ser de outro corpo (gênero trocado no perfil) ou estar corrompida: só vale índice que existe.
const ap=u=>{const x={pele:u.sexo==='f'?1:2,cab:0,tec:0,modo:u.sexo==='f'?2:1,estilo:u.sexo==='f'?2:0,seios:1},n={pele:PELES,cab:CABELOS,tec:TECIDOS,modo:ROUPAS[u.sexo],estilo:ESTILOS[u.sexo],seios:SEIOS};for(const k in x){const v=pref.ap&&pref.ap[k];if(Number.isInteger(v)&&v>=0&&v<n[k].length)x[k]=v}if(L&&!x.modo)x.modo=1;return x};
const ORIG={f:[['#c4122f'],['#27304f'],['#5b4136','#d8bd9b']],m:[['#1c222c'],['#26345a']]};
const tecido=(u,x)=>{const t=TECIDOS[x.tec],o=ORIG[u.sexo][menor()?1:x.modo]||ORIG[u.sexo][0];return t[0]?{roupa:t[0],top:t[2]}:{roupa:o[0],top:o[1]}};
const cor=()=>{const u=U,x=ap(u),e=escuro();return{pele:PELES[x.pele][0],cabelo:CABELOS[x.cab][0],...tecido(u,x),estilo:x.estilo,modo:menor()?1:x.modo,fita:'#f28c33',fina:e?'#ffe0c2':'#fff3e6'}};
// ---------- poses
let auto=!calmo&&!L,poseAtual='natural',espera=0,ultTroca=0;
function ir(p){poseAtual=p;if(palco)palco.posar(p);$$('[data-pose]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.pose===(auto?'auto':p)))}
function segurar(ms=7000){if(menor())return;if(auto){espera=performance.now()+ms;if(poseAtual!=='natural')ir('natural')}}
function vez(){if(!auto||!palco||!palco.mover||menor()||S.form||anim)return;const t=performance.now();if(t<espera)return;if(t-ultTroca>4300){ultTroca=t;ir(ORDEM[(ORDEM.indexOf(poseAtual)+1)%ORDEM.length])}}
function telaPoses(){const el=$('#poses'),rl=($('.rolo')||{}).scrollLeft||0;el.hidden=!!S.form||!atual()||L;if(L)return;el.innerHTML=`<button class="ic" id="btPausa" aria-label="${palco&&!palco.mover?'Retomar movimento':'Pausar movimento'}">${palco&&!palco.mover?'▶':'❚❚'}</button>`+(menor()?'<small>Poses ficam desligadas para menores de 18 anos.</small>':`<div class="rolo"><button data-pose="auto" aria-pressed="${auto}">${U.sexo==='f'?'Automática':'Automático'}</button>${BOTOES.map(k=>`<button data-pose="${k}" aria-pressed="${!auto&&poseAtual===k}">${nomePose(k,U.sexo)}</button>`).join('')}</div>`);if($('.rolo'))$('.rolo').scrollLeft=rl}
// P, M ou G: quanto do tórax é seio. Aparece na Aparência e, no formulário, embaixo do Tórax. Menor de 18 não escolhe.
const temSeios=()=>U.sexo==='f'&&!menor(),segSeios=()=>`<div class="seg">${['P','M','G'].map((t,i)=>`<button type="button" data-ap="seios" data-i="${i}" aria-pressed="${ap(U).seios===i}" aria-label="Seios: ${['pequenos','médios','grandes'][i]}">${t}</button>`).join('')}</div>`;
const volume=()=>temSeios()?SEIOS[ap(U).seios]:0;
function telaAp(){const u=U,x=ap(u),g=(n,k,l)=>`<fieldset><legend>${n}</legend>${l.map(([c,t,c2],i)=>`<button class="cor" style="--c:${!c?'conic-gradient(#c4122f 33%,#27304f 0 66%,#d8bd9b 0)':c2?`linear-gradient(135deg,${c2} 50%,${c} 50%)`:c}" data-ap="${k}" data-i="${i}" aria-pressed="${x[k]===i}" aria-label="${t}" title="${t}"></button>`).join('')}</fieldset>`;$('#aparencia').innerHTML=g('Pele','pele',PELES)+`<fieldset><legend>Penteado</legend><div class="seg">${ESTILOS[u.sexo].map((t,i)=>`<button data-ap="estilo" data-i="${i}" aria-pressed="${x.estilo===i}">${t}</button>`).join('')}</div></fieldset>`+g('Cor do cabelo','cab',CABELOS)+g('Cor da roupa','tec',TECIDOS)+(menor()?'':`<fieldset><legend>Roupa</legend><div class="seg">${ROUPAS[u.sexo].map((t,i)=>`<button data-ap="modo" data-i="${i}" aria-pressed="${x.modo===i}">${t}</button>`).join('')}</div></fieldset>`)+(temSeios()?`<fieldset><legend>Seios</legend>${segSeios()}</fieldset>`:'')}
function preencher(ev){const e={...ev},de={};for(const a of lista().filter(a=>a.data<=ev.data&&a.id!==ev.id).reverse())for(const k of MEDIDAS)if(!(e[k]>0)&&a[k]>0){e[k]=a[k];de[k]=a.data}return{e,de}}
async function malha(s){return malhas[s]||(malhas[s]=await fetch(raiz.dataset.malha).then(r=>{if(!r.ok)throw new Error('arquivo do corpo');return r.json()}).then(m=>Malha.carregar(m,s)))}
function ajuste(ev){const {e}=preencher(ev);malhas[U.sexo].seio=volume();const k=JSON.stringify([U.sexo,volume(),e.peso,e.alt,...MEDIDAS.map(m=>e[m]||0)]);if(!cache.has(k)){if(cache.size>200)cache.clear();cache.set(k,malhas[U.sexo].ajustar(e))}return cache.get(k)}
// % de gordura do desenho (relevo.js). Menor de 18: corpo neutro, sem marcar músculo nem gordura.
const relevoDe=ev=>{if(menor())return U.sexo==='f'?27:20;const {e}=preencher(ev);return gorduraVisual(e,U.sexo,C.gordura(ev,U))};
let anim=null;
function fitas(av,ev){const c=cor();av.fitas(MEDIDAS.filter(k=>ev[k]>0||(S.form&&k===S.medida)).map(k=>({k,cor:k===S.medida?c.fita:c.fina,r:k===S.medida?.8:.2})))}
async function mostrar(imediato){const u=U,ev=S.form?S.form.prev:atual();const seq=mostrar.n=(mostrar.n||0)+1;$('#vazio').hidden=!!ev;$('.palco').classList.toggle('sem',!ev);if(!ev||!palco){palco&&palco.avatares([]);rotulos();return}
  if(!malhas[u.sexo])await malha(u.sexo);if(seq!==mostrar.n)return;
  const novo=!A||A.m!==malhas[u.sexo];if(!A)A=new Avatar(malhas[u.sexo],cor());else if(novo)A.trocar(malhas[u.sexo],cor());A.cores(cor());if(menor()&&poseAtual!=='natural')ir('natural');A.pose=novo?{a:poseAtual,b:poseAtual,t:1}:A.pose;
  if(S.comp){const l=lista(),a=l.find(x=>x.id===S.ca)||l[0],b=l.find(x=>x.id===S.cb)||l[l.length-1];if(!B)B=new Avatar(malhas[u.sexo],cor());else if(B.m!==malhas[u.sexo])B.trocar(malhas[u.sexo],cor());
    B.cores(cor());B.pose={...A.pose};anim=null;const ra=ajuste(a),rb=ajuste(b);A.definir(ra.p,a.alt,false,relevoDe(a));B.definir(rb.p,b.alt,false,relevoDe(b));A.ev=a;B.ev=b;fitas(A,a);fitas(B,b);palco.avatares([A,B]);foco();return}
  if(palco.av.length!==1||palco.av[0]!==A)palco.avatares([A]);const r=ajuste(ev);S.ultimoAjuste=r;A.ev=ev;
  if(imediato||calmo||novo||!A.p){anim=null;A.definir(r.p,ev.alt,false,relevoDe(ev));fitas(A,ev);foco()}else anim={de:A.p.slice(),da:A.alt,dg:A.gord,g:relevoDe(ev),p:r.p,alt:ev.alt,ev,t:performance.now(),d:S.form?260:650};palco.sujo=true}
function passo(){vez();if(!anim)return;const t=Math.min(1,(performance.now()-anim.t)/anim.d),e=t*t*(3-2*t);A.definir(anim.de.map((x,i)=>x+(anim.p[i]-x)*e),anim.da+(anim.alt-anim.da)*e,t<1,anim.dg+(anim.g-anim.dg)*e);fitas(A,anim.ev);palco.sujo=true;if(t>=1){anim=null;foco()}}
function foco(){const c=A&&A.centros[S.medida];palco.focoY=c?c.y:null;palco.sujo=true}
// Celular: os nomes das medidas ficam no canto do quadro e o valor aparece do outro lado do corpo. No Comparar não:
// os dois corpos ocupam a largura toda, e a lista de baixo já mostra o antes e o depois.
const estreito=matchMedia('(max-width:1199.98px)'),comNomes=()=>estreito.matches&&!S.comp&&!S.form&&!!atual();
function nomes(){const el=$('#nomes'),ev=atual(),v=comNomes()&&!!palco;el.hidden=!v;if(palco)palco.desloc=v?.08:0;if(v)el.innerHTML=['tx','ci','ba','qd','cx','pt','br','an'].filter(k=>ev[k]>0).map(k=>`<button type="button" data-m="${k}" class="${S.medida===k?'on':''}" aria-pressed="${S.medida===k}">${INFO[k][0]}</button>`).join('')}
estreito.addEventListener('change',()=>tudo(true));
function rotulos(){const o=$('#rot');if(!palco||!palco.av.length){o.innerHTML='';o.k='';return}const duo=palco.av.length>1,mob=duo,k=S.medida;
  const nm=comNomes(),chave=nm+palco.av.map(a=>a.ev.id+a.ev.data+a.ev[k]).join('|')+k+duo+mob;if(o.k!==chave){o.k=chave;o.innerHTML=palco.av.map(a=>`<span class="rdata" ${duo?'':'hidden'}>${dt(a.ev.data)}${mob&&a.ev[k]>0?`<br>${INFO[k][0]} ${nf(a.ev[k])} cm`:''}</span><span class="rval${nm?' guia-m':''}" ${mob||!(a.ev[k]>0)?'hidden':''}>${nm?'':INFO[k][0]+' '}<b>${nf(a.ev[k])} cm</b></span>`).join('')}
  palco.av.forEach((a,i)=>{const d=o.children[i*2],r=o.children[i*2+1];if(duo){const [x]=palco.projetar(a,new c0(0,0,0));d.style.left=x+'px'}if(r.hidden)return;const c=a.centro(k);if(!c){r.style.visibility='hidden';return}r.style.visibility='';const [x,y]=palco.projetar(a,c),rr=a.centros[k].raio*palco.h/(2*Math.tan(.192)*palco.c.position.z),dir=x+rr+130<palco.w||x<palco.w*.5;if(nm){const [m]=palco.projetar(a,new c0(0,0,0)),e=Math.max(78,m-34*palco.h/(2*Math.tan(.192)*palco.c.position.z));r.style.left=e+'px';r.style.top=y+'px';r.style.setProperty('--fio',Math.max(0,x-rr-e)+'px');return}r.classList.toggle('esq',!dir);r.style.left=(dir?x+rr+14:x-rr-14)+'px';r.style.top=y+'px'})}
const c0=Vector3;
const curta=d=>dt(d,d.slice(0,4)===hoje().slice(0,4)?{day:'2-digit',month:'short'}:{day:'2-digit',month:'short',year:'2-digit'});
function escolher(k,girar=true){S.medida=k;segurar();if(A&&A.p&&!anim){fitas(A,A.ev);if(S.comp&&B)fitas(B,B.ev);foco()}$$('[data-m]').forEach(b=>{b.classList.toggle('on',b.dataset.m===k);if(b.parentNode.id==='nomes')b.setAttribute('aria-pressed',b.dataset.m===k)})}
// ---------- telas
const chip=([t,c])=>`<span class="chip ${c}">${t}</span>`;
const seta=(d,un)=>d==null?'':Math.abs(d)<.05?'<span class="dif">igual</span>':`<span class="dif">${d>0?'+':'−'}${nf(Math.abs(d))}${un}</span>`;
function topo(){const u=U;const l=lista(),ev=atual();
  $('#linha').innerHTML=S.form||S.comp?'':l.map(a=>`<button class="pt ${ev&&a.id===ev.id?'on':''}" data-av="${a.id}"><i></i>${curta(a.data)}</button>`).join('');
  const on=$('#linha .on');if(on)$('#linha').scrollLeft=on.offsetLeft-$('#linha').clientWidth/2+on.offsetWidth/2;
  $('#tocar').hidden=S.form||S.comp||l.length<2;$('#btComp').hidden=!!S.form||l.length<2;$('#btShare').hidden=!!S.form||!ev||menor()||L;$('#btAp').hidden=L;$('#btComp').setAttribute('aria-pressed',S.comp);$('#btComp').textContent=S.comp?'Fechar':'Comparar';
  nomes();telaPoses();telaAp();$('#compSel').hidden=!S.comp;$('#linha').hidden=S.comp;if(S.comp){const op=s=>l.map(a=>`<option value="${a.id}" ${a.id===s?'selected':''}>${dt(a.data,{day:'2-digit',month:'2-digit',year:'2-digit'})}</option>`).join('');$('#compSel').innerHTML=`<select id="ca" aria-label="Avaliação da esquerda">${op(S.ca)}</select><span>com</span><select id="cb" aria-label="Avaliação da direita">${op(S.cb)}</select>`}}
function painel(){const p=$('#painel');if(S.form)return telaForm(p);const ev=atual(),u=U;
  if(!ev)return p.innerHTML=`<section class="quadro vaz"><h2>Nenhuma avaliação ainda</h2>${L?'<p>Quando o aluno fizer a primeira, ela aparece aqui.</p></section>':`<p>Com peso e altura o corpo já aparece. Cada circunferência deixa o desenho mais fiel.</p><button class="bt" data-nova>+ Nova avaliação</button></section>`}`;
  p.innerHTML=`<nav class="abas" aria-label="Seções">${[['medidas','Medidas'],['comp','Composição'],['evo','Evolução']].map(([k,t])=>`<button data-aba="${k}" class="${S.aba===k?'on':''}" ${S.aba===k?'aria-current="page"':''}>${t}</button>`).join('')}</nav>`+({medidas:telaMedidas,comp:telaComp,evo:telaEvo})[S.aba](ev,u)}
function telaMedidas(ev,u){const l=lista();let base,x=ev;if(S.comp){base=l.find(a=>a.id===S.ca)||l[0];x=l.find(a=>a.id===S.cb)||l[l.length-1]}else base=l[l.findIndex(a=>a.id===ev.id)-1];
  const li=k=>{const v=x[k],b=base&&base[k];return`<button class="med ${S.medida===k?'on':''}" data-m="${k}"><span>${INFO[k][0]}</span>${S.comp&&b?`<small>${nf(b)} →</small>`:''}<b>${v>0?nf(v)+' <small>cm</small>':'<small>não medida</small>'}</b>${v>0&&b>0?seta(v-b,''):'<span class="dif"></span>'}</button>`};
  const r=!S.comp&&S.ultimoAjuste,{de}=preencher(x);
  return`<section class="quadro"><header><h2>${S.comp?`${dt(base.data)} e ${dt(x.data)}`:dt(x.data)}</h2>${S.comp||L?'':`<span class="acoes"><button class="lk" data-editar="${x.id}">Editar</button><button class="lk" data-excluir="${x.id}">Excluir</button></span>`}</header>
  <div class="dois"><div><small>Peso</small><b>${nf(x.peso,3)} <small>kg</small></b>${base?seta(x.peso-base.peso,' kg'):''}</div><div><small>Altura</small><b>${nf(x.alt)} <small>cm</small></b></div></div>
  <p class="dica">Toque numa medida para ver onde ela passa no corpo.${base?` A diferença é em relação a ${dt(base.data)}.`:''}</p>
  <div class="meds">${['tx','ci','ba','qd','cx','pt','br','an'].map(li).join('')}</div></section>
  ${dobras(x,u)}${L?'':'<button class="bt larg" data-nova>+ Nova avaliação</button>'}
  ${r?`<details class="quadro det"><summary>Conferir o corpo desenhado</summary><p>Voltas medidas no próprio corpo 3D, comparadas com as digitadas. Ajuste feito em ${Math.round(r.ms)} ms neste aparelho.</p><table><tr><th>Medida</th><th>Digitada</th><th>No corpo</th></tr>${MEDIDAS.map((k,i)=>`<tr><td>${INFO[k][0]}</td><td>${x[k]>0?nf(x[k]):de[k]?`${nf(r.alvo[i])} (de ${dt(de[k],{day:'2-digit',month:'short'})})`:'estimada'}</td><td>${nf(r.medido[i])}</td></tr>`).join('')}</table></details>`:''}`}
function dobras(x,u){const d=C.DOBRAS[u.sexo].filter(([k])=>x[k]>0);return d.length?`<section class="quadro"><h2>Dobras cutâneas</h2><div class="dois tres">${d.map(([k,n])=>`<div><small>${n}</small><b>${nf(x[k])} <small>mm</small></b></div>`).join('')}</div></section>`:''}
function escala(v,min,max,cortes,cores){const p=x=>Math.max(0,Math.min(100,(x-min)/(max-min)*100)),b=[min,...cortes,max];return`<div class="esc" aria-hidden="true">${cores.map((c,i)=>`<i class="${c}" style="width:${p(b[i+1])-p(b[i])}%"></i>`).join('')}<em style="left:${p(v)}%"></em></div>`}
function telaComp(ev,u){if(S.comp){const l=lista();ev=l.find(a=>a.id===S.cb)||ev}const i=C.idade(u.nasc,ev.data),g=C.gordura(ev,u),im=C.arred(C.imc(ev),1),ad=i>=18,rce=ev.ci>0?C.arred(ev.ci/ev.alt,2):null,rcq=ev.ci>0&&ev.qd>0?C.arred(ev.ci/ev.qd,2):null,mg=g&&ev.peso*g.v/100;
  const it=(n,v,f,e,h)=>`<div class="ind"><div><b>${n}</b><small>${h}</small></div><strong>${v}</strong>${ad&&f?chip(f):''}${ad?e:''}</div>`;
  return`<section class="quadro"><header><h2>Peso por dentro</h2><small>${dt(ev.data)}</small></header>${g?`<div class="barra"><i class="magra" style="width:${100-g.v}%"></i><i class="gorda" style="width:${g.v}%"></i></div><div class="dois"><div><small><i class="q magra"></i>Massa magra</small><b>${nf(ev.peso-mg)} <small>kg</small></b></div><div><small><i class="q gorda"></i>Gordura</small><b>${nf(mg)} <small>kg</small></b><span class="dif">${nf(g.v)}% do peso</span></div></div>
  <p class="dica">${chip(C.faixaGord(C.arred(g.v,1),u.sexo))} ${g.dobras?'Calculado pelas 3 dobras (Jackson e Pollock).':'Estimativa pelo IMC e idade (Deurenberg). Com as 3 dobras o resultado fica mais preciso.'}</p>`:'<p class="dica">O percentual de gordura não é calculado para menores de 18 anos: as fórmulas são de adultos.</p>'}</section>
  <section class="quadro"><h2>Indicadores</h2>${it('IMC',nf(im),C.faixaImc(im),escala(im,15,40,[18.5,25,30],['azul','verde','amarelo','vermelho']),'peso ÷ altura²')}${rce?it('Cintura ÷ altura',nf(rce,2),C.faixaRce(rce),escala(rce,.3,.75,[.4,.5,.6],['azul','verde','amarelo','vermelho']),'ideal: menos da metade da altura'):''}${rcq?it('Cintura ÷ quadril',nf(rcq,2),C.faixaRcq(rcq,u.sexo),escala(rcq,.6,1.15,[u.sexo==='m'?.9:.85],['verde','amarelo']),`referência: até ${u.sexo==='m'?'0,90':'0,85'}`):''}
  ${ad?'':'<p class="dica">As faixas de referência são de adultos e não aparecem para menores de 18 anos.</p>'}<p class="dica">São triagens, não diagnóstico. Quem tem muita massa muscular pode ter IMC alto sem excesso de gordura.</p></section>`}
const METR=[['peso','Peso','kg'],['gord','Gordura','%'],['magra','Massa magra','kg'],...MEDIDAS.map(k=>[k,INFO[k][0],'cm'])];
const valor=(e,k,u)=>{if(k==='gord'||k==='magra'){const g=C.gordura(e,u);return g?(k==='gord'?g.v:e.peso*(1-g.v/100)):null}return e[k]>0?+e[k]:null};
function telaEvo(ev,u){const m=METR.find(x=>x[0]===S.metrica)||METR[0],gm=m[0]==='gord'||m[0]==='magra',todas=lista().map(e=>({e,v:valor(e,m[0],u),d:gm&&(C.gordura(e,u)||{}).dobras})).filter(x=>x.v!=null),
  // Dobras e IMC dão percentuais diferentes para a mesma pessoa: a linha só junta avaliações do mesmo método (o da mais nova).
  l=gm&&todas.length?todas.filter(x=>x.d===todas[todas.length-1].d):todas,fora=todas.length-l.length;
  const notaMetodo=fora?`<p class="dica">${fora===1?'1 avaliação ficou':fora+' avaliações ficaram'} de fora: o cálculo ${l[0].d?'delas é pelo IMC, e este é pelas dobras':'delas é pelas dobras, e este é pelo IMC'}. Os dois métodos não se comparam.</p>`:'';
  const ch=`<div class="mets">${METR.map(([k,n])=>`<button data-met="${k}" class="${k===m[0]?'on':''}">${n}</button>`).join('')}</div>`;if(l.length<2)return`<section class="quadro"><h2>Evolução</h2>${ch}<p class="dica">São precisas pelo menos duas avaliações com esta medida.</p>${notaMetodo}</section>`;
  const W=560,H=230,x0=44,x1=W-26,y0=26,y1=H-34,v=l.map(x=>x.v);let a=Math.min(...v),b=Math.max(...v);const f=Math.max((b-a)*.25,.8);a-=f;b+=f;const t0=+new Date(l[0].e.data),t1=+new Date(l[l.length-1].e.data)||1,X=e=>t1===t0?x0+30:x0+16+(+new Date(e.data)-t0)/(t1-t0)*(x1-x0-32),Y=z=>y1-(z-a)/(b-a)*(y1-y0),P=l.map(x=>[X(x.e),Y(x.v)]);
  const gr=[0,.5,1].map(t=>a+f*.4+(b-a-f*.8)*t),d=l[l.length-1].v-l[0].v,rot=C.rotulos(P.map(p=>p[0]),52),raio=l.length>24?3.5:6;
  return`<section class="quadro"><header><h2>${m[1]}</h2><small>${d>0?'+':d<0?'−':''}${nf(Math.abs(d))} ${m[2]} desde ${dt(l[0].e.data)}</small></header>${ch}<svg viewBox="0 0 ${W} ${H}" class="graf" role="img" aria-label="${m[1]}: ${l.map(x=>dt(x.e.data)+' '+nf(x.v)).join('; ')}">${gr.map(g=>`<line x1="${x0}" x2="${x1}" y1="${Y(g)}" y2="${Y(g)}" class="gr"/><text x="${x0-8}" y="${Y(g)+4}" text-anchor="end">${nf(g)}</text>`).join('')}<path d="M${P.map(p=>p.join(',')).join('L')}" class="ln"/>${l.map((x,i)=>`<g data-av="${x.e.id}" class="pg ${ev.id===x.e.id?'on':''}"><circle cx="${P[i][0]}" cy="${P[i][1]}" r="16" fill="transparent"/><circle cx="${P[i][0]}" cy="${P[i][1]}" r="${raio}" class="bo"/>${rot.has(i)?`<text x="${P[i][0]}" y="${P[i][1]-13}" text-anchor="middle" class="vl">${nf(x.v)}</text><text x="${P[i][0]}" y="${H-10}" text-anchor="middle">${curta(x.e.data)}</text>`:''}</g>`).join('')}</svg><p class="dica">Toque num ponto para ver o corpo naquela data.</p>${notaMetodo}</section>`}
// ---------- compartilhar: a arte (temas Light, Tech e Rock) é a mesma das outras telas (static/js/fitlog-share.js)
function compartilhar(){if(!window.FitLogShare||!A||!A.p||menor())return;const l=lista();let b=atual(),a=null;if(S.comp){a=l.find(x=>x.id===S.ca);b=l.find(x=>x.id===S.cb)}if(!b)return;
  const itens=[['peso','Peso','kg'],['alt','Altura','cm'],...['tx','ci','ba','qd','cx','pt','br','an'].map(k=>[k,INFO[k][0],'cm'])].filter(([k])=>b[k]>0);
  window.FitLogShare.compartilharAvaliacao({nomeUsuario:U.nome,data:b.data,anterior:a?a.data:'',imagem:a?palco.foto(900,560):palco.foto(500,1180),medidas:itens.map(([k,nome,unidade])=>({nome,unidade,valor:b[k],antes:a?a[k]:null}))})}
// ---------- formulário
const hoje=()=>{const d=new Date();return`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`};
const txt=v=>v>0?String(v).replace('.',','):'';
function abrirForm(id,rasc){const l=lista(),i=id?l.findIndex(a=>a.id===id):l.length,e=id&&l[i],u=l[i-1];if(poseAtual!=='natural')ir('natural');const volta=S.av;S.comp=false;S.av=null;
  const v={data:hoje(),alt:u?txt(u.alt):'',peso:D.peso_hoje?txt(D.peso_hoje):u?'':txt(D.peso)};if(e){v.data=e.data;for(const k of CHAVES)v[k]=txt(e[k])}if(rasc)Object.assign(v,rasc);
  S.form={id:id||null,ult:u,v,volta,prev:e?{...e}:u?{...u}:null};S.medida='ci';const m=montar();if((rasc||!S.form.prev)&&m.peso&&m.alt)S.form.prev=m;tudo();window.scrollTo({top:0});$('#f_peso').focus({preventScroll:true})}
// O que está sendo digitado fica nesta aba até salvar ou cancelar: recarregar, voltar ou a sessão expirar não perde nada.
const guardarRasc=()=>{try{sessionStorage.setItem(RASC,JSON.stringify({id:S.form.id,v:S.form.v,t:Date.now()}))}catch(e){}},limparRasc=()=>{try{sessionStorage.removeItem(RASC)}catch(e){}};
function lerRasc(){try{const r=JSON.parse(sessionStorage.getItem(RASC));if(!r||!r.v||Date.now()-r.t>432e5||(r.id&&!S.avs.some(a=>a.id===r.id))){limparRasc();return null}return r}catch(e){return null}}
function campo(k,n,un,extra=''){const f=S.form,u=f.ult&&f.ult[k];return`<div class="cp"><label for="f_${k}">${n}</label><div class="in"><input id="f_${k}" name="${k}" inputmode="decimal" autocomplete="off" value="${esc(f.v[k]||'')}" maxlength="12" enterkeyhint="next" placeholder="${u?'última: '+nf(u,3):''}" aria-describedby="e_${k}"><span>${un}</span></div><small id="e_${k}" class="av"></small>${extra}</div>`}
function telaForm(p){const u=U,ed=S.form.id;p.innerHTML=`<form class="quadro" id="fAv" novalidate><header><h2>${ed?'Editar avaliação':'Nova avaliação'}</h2><button type="button" class="lk" data-cancelar>Cancelar</button></header>
  <p class="guia" id="guia">O corpo muda enquanto você digita.</p>
  <div class="grade"><div class="cp"><label for="f_data">Data</label><div class="in"><input type="date" id="f_data" name="data" max="${hoje()}" value="${S.form.v.data}" ${ed?'disabled':''}></div><small id="e_data" class="av"></small></div><i></i>${campo('peso','Peso','kg')}${campo('alt','Altura','cm')}</div>
  <h3>Circunferências <small>meça as que quiser</small></h3><div class="grade">${['tx','ci','ba','qd','cx','pt','br','an'].map(k=>campo(k,INFO[k][0],'cm',k==='tx'&&temSeios()?`<div class="seios" role="group" aria-label="Tamanho dos seios"><span>Seios</span>${segSeios()}</div>`:'')).join('')}</div>
  <h3>Dobras cutâneas <small>opcional, com adipômetro</small></h3><div class="grade tresc">${C.DOBRAS[u.sexo].map(([k,n])=>campo(k,n,'mm')).join('')}</div><div id="conferencia" role="alert"></div><p class="av erro" id="erroGeral" role="alert"></p>
  <button class="bt larg" id="btSalvar">Salvar avaliação</button></form>`}
const CHAVES=['peso','alt',...MEDIDAS,...Object.keys(ROT_DOB)],ROT={peso:'Peso',alt:'Altura',...Object.fromEntries(MEDIDAS.map(k=>[k,INFO[k][0]])),...Object.fromEntries(Object.entries(ROT_DOB).map(([k,n])=>[k,'Dobra '+n.toLowerCase()]))};
// contexto das regras (valida.js): a avaliação anterior à data escolhida, peso, altura e idade
function ctx(){const f=S.form,data=f.v.data||hoje(),l=lista().filter(a=>a.data<data&&a.id!==f.id),anterior={};for(const a of l)for(const k of CHAVES)if(a[k]>0)anterior[k]=a[k];if(l.length)anterior.data=l[l.length-1].data;else if(D.peso>0&&!f.id){anterior.peso=D.peso;anterior.data=hoje()}
  return{anterior,sexo:U.sexo,peso:ler(f.v.peso),alt:ler(f.v.alt),data,idade:C.idade(U.nasc,data)}}
const camposForm=()=>['peso','alt',...MEDIDAS,...C.DOBRAS[U.sexo].map(d=>d[0])];
function aviso(k,forca,c=ctx()){const e=$('#e_'+k),i=$('#f_'+k);if(!e)return null;const r=conferir(k,S.form.v[k],c),m=r&&(forca||S.form.v[k])?r:null;
  e.textContent=m?m.msg:'';e.className='av'+(m&&m.erro?' erro':'');i.setAttribute('aria-invalid',!!(m&&m.erro));
  if(m&&m.sugestao!=null){const b=document.createElement('button');b.type='button';b.className='sug';b.dataset.usar=k;b.dataset.v=txt(m.sugestao);b.textContent='Usar '+nf(m.sugestao,3);e.append(' ',b)}return r}
function montar(){const f=S.form,c=ctx(),e={id:-1,data:f.v.data||hoje()};for(const k of CHAVES){const r=conferir(k,f.v[k],c);if(f.v[k]&&!(r&&r.erro))e[k]=ler(f.v[k])}return e}
function soltarConfirmacao(){const f=S.form;f.ciente=null;$('#conferencia').innerHTML='';$('#btSalvar').textContent='Salvar avaliação'}
let tmr;function aoDigitar(t){S.form.v[t.name]=t.value;guardarRasc();clearTimeout(tmr);tmr=setTimeout(()=>{if(!S.form)return;soltarConfirmacao();$('#erroGeral').textContent='';
  if(t.name==='data')$('#e_data').textContent='';
  // peso, altura e data mudam o que é esperado nas outras medidas
  const c=ctx();(t.name==='peso'||t.name==='alt'||t.name==='data'?camposForm():[t.name]).forEach(k=>aviso(k,false,c));
  const e=montar();if(e.peso&&e.alt||S.form.ult){S.form.prev={...e,peso:e.peso||S.form.ult.peso,alt:e.alt||S.form.ult.alt};mostrar()}},280)}
function erroData(m){const e=$('#e_data');e.textContent=m;e.className='av erro'}
function gravar(){clearTimeout(tmr);const f=S.form,c=ctx(),er=[],duvidas=[];
  if(!f.v.data||f.v.data>hoje()){erroData('Escolha uma data até hoje.');er.push('data')}else if(f.v.data<U.nasc){erroData('A data é anterior ao nascimento.');er.push('data')}
  for(const k of camposForm()){const r=aviso(k,true,c);if(!r)continue;if(r.erro)er.push(k);else duvidas.push(`${ROT[k]} ${f.v[k]}: ${r.msg[0].toLowerCase()+r.msg.slice(1)}`)}
  if(er.length){$('#f_'+er[0]).focus();return}
  const e=montar(),{id,...dados}=e;for(const x of conferirConjunto(e)){if(x.erro){$('#e_'+x.campo).textContent=x.msg;$('#e_'+x.campo).className='av erro';$('#f_'+x.campo).focus();return}duvidas.push(x.msg)}
  const ja=!f.id&&S.avs.find(a=>a.data===e.data);
  if(ja){for(const k of CHAVES)if(dados[k]==null&&ja[k]>0)dados[k]=ja[k];duvidas.unshift('Já existe uma avaliação nessa data. Os valores digitados substituem os dela, e os campos em branco continuam como estavam.')}
  else if(!f.id&&(new Date(hoje())-new Date(e.data))/864e5>365)duvidas.push(`A data é de ${e.data.slice(0,4)}. O ano está certo?`);
  // Dúvida não impede de salvar: mostra o que conferir e pede mais um toque.
  const marca=JSON.stringify(dados);if(duvidas.length&&f.ciente!==marca){f.ciente=marca;$('#conferencia').innerHTML=`<div class="conf"><b>Confira antes de salvar</b><ul>${duvidas.map(d=>`<li>${esc(d)}</li>`).join('')}</ul></div>`;$('#btSalvar').textContent=ja?'Atualizar avaliação':'Está certo, salvar';$('#conferencia').scrollIntoView({block:'center'});return}
  const b=$('#btSalvar');b.disabled=true;$('#erroGeral').textContent='';
  enviar('POST',raiz.dataset.api,{...dados,substituir:!!(f.id||ja)}).then(({ok,expirou,j})=>{
    if(ok&&j.avaliacao){guardar(j.avaliacao);limparRasc();if(j.avaliacao.data===hoje())D.peso_hoje=j.avaliacao.peso;if(S.form===f){S.form=null;S.aba='medidas';window.scrollTo({top:0})}tudo();avisar('Avaliação salva');return}
    if(S.form!==f)return avisar(j.erro);b.disabled=false;
    // outra aba ou aparelho gravou essa data: agora a tela sabe dela e pergunta
    if(j.existente){guardar(j.existente);S.av=null;return gravar()}
    const alvo=j.campo&&$('#e_'+j.campo);if(alvo){alvo.textContent=j.erro;alvo.className='av erro';$('#f_'+j.campo).focus();return}
    $('#erroGeral').textContent=j.erro;if(expirou){const a=document.createElement('a');a.href='/auth/login?next='+encodeURIComponent(location.pathname);a.textContent=' Entrar';$('#erroGeral').append(a)}})}
function guardar(a){S.avs=S.avs.filter(x=>x.data!==a.data);S.avs.push(a);S.av=a.id}
const apagando=new Set();
async function excluir(id){const x=S.avs.find(a=>a.id===id);if(!x||apagando.has(id))return;apagando.add(id);const {ok,status,j}=await enviar('DELETE',raiz.dataset.api+'/'+id);apagando.delete(id);if(!ok&&status!==404)return avisar(j.erro);
  S.avs=S.avs.filter(a=>a.id!==id);S.av=null;S.comp=false;tudo();
  const {id:_,...dados}=x,desfazer=async()=>{const q=await enviar('POST',raiz.dataset.api,dados);if(!q.ok)return avisar(q.j.erro,desfazer);guardar(q.j.avaliacao);tudo()};avisar('Avaliação excluída',desfazer)}
function avisar(t,desf){const e=$('#toast');e.innerHTML=esc(t)+(desf?' <button>Desfazer</button>':'');e.classList.add('on');if(desf)$('button',e).onclick=()=>{e.classList.remove('on');desf()};clearTimeout(avisar.t);avisar.t=setTimeout(()=>e.classList.remove('on'),desf?8000:2600)}
function tudo(im){raiz.classList.toggle('edit',!!S.form);raiz.classList.toggle('sem-avaliacao',!S.form&&!atual());topo();const p=mostrar(im);painel();if(p&&p.then)p.then(()=>{if(!S.form&&S.aba==='medidas'){const d=$('.det'),ab=d&&d.open;painel();if(ab)$('.det').open=true}}).catch(falha3d)}
function falha3d(e){console.warn('Corpo 3D:',e);const c=$('#carrega');if(c){c.innerHTML='Não foi possível abrir o corpo 3D. <button type="button" class="lk" id="bt3d">Tentar de novo</button>'}}
const l0=()=>lista().length;let seqT=0;async function tocar(){segurar(l0()*1300+3000);const l=lista(),n=++seqT;S.comp=false;for(const a of l){if(n!==seqT)return;S.av=a.id;tudo();await new Promise(r=>setTimeout(r,1150))}}
raiz.addEventListener('click',e=>{const t=e.target.closest('button,[data-av]');if(!t)return;const d=t.dataset;if(t.id!=='tocar')seqT++;
  if(t.id==='bt3d'){$('#carrega').textContent='Preparando o corpo 3D…';abrir3d()}else if(d.usar){const i=$('#f_'+d.usar);i.value=d.v;aoDigitar(i);i.focus()}
  else if(d.aba){S.aba=d.aba;painel()}else if(d.m){escolher(d.m)}else if(d.met){S.metrica=d.met;if(INFO[d.met])escolher(d.met);salvarPref();painel()}else if(d.av){S.av=+d.av;if(S.comp)S.comp=false;tudo()}
  else if('nova'in d)abrirForm();else if(d.editar)abrirForm(+d.editar);else if('cancelar'in d){S.av=S.form.volta;S.form=null;limparRasc();tudo()}else if(d.excluir)excluir(+d.excluir);
  else if(t.id==='btComp'){const l=lista();S.comp=!S.comp;S.ca=l[0].id;S.cb=l[l.length-1].id;if(palco)palco.zoom=1;tudo(true)}else if(t.id==='tocar')tocar();
  else if(!palco&&(d.ang||d.pose||d.z||t.id==='btPausa'||t.id==='btShare'))return;
  else if(d.ang){segurar();palco.girar(+d.ang)}else if(d.pose){auto=d.pose==='auto';espera=0;ultTroca=performance.now();palco.mover=true;ir(auto?(poseAtual==='natural'?ORDEM[1]:poseAtual):d.pose);telaPoses();const q=$(`[data-pose=${d.pose}]`);q&&q.scrollIntoView({inline:'center',block:'nearest'})}else if(t.id==='btPausa'){palco.mover=!palco.mover;telaPoses()}else if(d.ap){const u=U;pref.ap={...ap(u),[d.ap]:+d.i};if(d.ap==='seios'){$$('[data-ap=seios]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.i===d.i));mostrar()}[A,B].forEach(x=>x&&x.mesh&&x.cores(cor()));if(palco)palco.sujo=true;pref.pendente=true;salvarPref();enviarAparencia();telaAp()}else if(t.id==='btAp'){const x=$('#aparencia');x.hidden=!x.hidden;t.setAttribute('aria-expanded',!x.hidden)}else if(d.z){palco.darZoom(+d.z)}else if(t.id==='btShare')compartilhar()});
raiz.addEventListener('change',e=>{const t=e.target;if(t.id==='ca'||t.id==='cb'){S[t.id]=+t.value;{const p=k=>S.avs.find(a=>a.id===S[k]);if(p('ca')&&p('cb')&&p('ca').data>p('cb').data)[S.ca,S.cb]=[S.cb,S.ca]}tudo(true)}else if(t.name==='data'&&S.form)aoDigitar(t)});
raiz.addEventListener('input',e=>{if(S.form&&e.target.form&&e.target.form.id==='fAv'&&e.target.name!=='data')aoDigitar(e.target)});
raiz.addEventListener('focusin',e=>{const k=e.target.name;if(!S.form||!k)return;const g=$('#guia');if(INFO[k]){g.innerHTML=`<b>${INFO[k][0]}:</b> ${INFO[k][1]}`;S.medida=k;if(A&&A.p&&!anim){fitas(A,A.ev);foco()}}else if(ROT_DOB[k])g.innerHTML=`<b>Dobra ${ROT_DOB[k].toLowerCase()}:</b> três medidas do lado direito; anote a do meio.`;else g.textContent='O corpo muda enquanto você digita.'});
raiz.addEventListener('submit',e=>{e.preventDefault();if(e.target.id==='fAv')gravar()});
document.addEventListener('fitlog:tema',()=>{const c=cor();[A,B].forEach(a=>{if(a&&a.p){a.cores(c);if(a.ev)fitas(a,a.ev)}});if(palco)palco.sujo=true});
async function abrir3d(){try{await mostrar(true);const c=$('#carrega');if(c)c.remove();tudo(true)}catch(e){falha3d(e)}}
function iniciar(){raiz.classList.toggle('sem-avaliacao',!atual());topo();painel();try{palco=new Palco($('.palco'))}catch(e){$('#carrega').innerHTML='Este navegador não abriu o 3D. Ative a aceleração de hardware ou tente outro navegador.';return}
  palco.aoPasso=passo;palco.mover=!calmo;ultTroca=performance.now();palco.aoDesenhar=rotulos;palco.aoTocar=(x,y)=>{let m=null,md=34;for(const a of palco.av)for(const k in a.centros){const c=a.centros[k],[cx,cy]=palco.projetar(a,a.centro(k)),rr=c.raio*palco.h/(2*Math.tan(.192)*palco.c.position.z),d=Math.hypot(Math.max(0,Math.abs(x-cx)-rr),(y-cy)*1.6);if(d<md){md=d;m=k}}if(m)escolher(m)};
  abrir3d()}
const ra=L?null:lerRasc();iniciar();if(!L&&pref.pendente&&pref.ap)enviarAparencia();
if(ra){abrirForm(ra.id,ra.v);avisar('Recuperamos o que você tinha digitado')}

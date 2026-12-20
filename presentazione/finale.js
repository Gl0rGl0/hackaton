const pptxgen = require("pptxgenjs");
// npm install --no-save pptxgenjs@4.0.1 jszip && node finale.js

const THEME = {
  name: "CER Arena Light",
  headFontFace: "Arial",
  bodyFontFace: "Arial",
  colors: {
    dk1: "0A0A0A", lt1: "FFFFFF", dk2: "6B6B70", lt2: "F5F5F6",
    accent1: "15803D", accent2: "D97706", accent3: "A1A1AA",
    accent4: "2563EB", accent5: "E4E4E7", accent6: "DC2626",
    hlink: "15803D", folHlink: "6B6B70",
  },
};
const HEX = THEME.colors;
const MONO = "Courier New";

const pres = new pptxgen();
pres.layout = "LAYOUT_16x9"; // 10 x 5.625
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "CER Arena: la nostra soluzione";
pres.author = "Team EnGinEers";
const C = pres.SchemeColor;

const W = 10, M = 0.6;

// ---------- Layouts ----------
pres.defineSlideMaster({
  title: "COPERTINA",
  background: { color: HEX.lt1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: M, y: 1.45, w: 8.8, h: 1.5,
      fontSize: 44, bold: true, color: C.text1, margin: 0, valign: "top", align: "left" }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: M, y: 3.25, w: 8.8, h: 0.8,
      fontSize: 16, color: C.text2, margin: 0, valign: "top" }, text: "" } },
  ],
});

pres.defineSlideMaster({
  title: "CONTENUTO",
  background: { color: HEX.lt1 },
  margin: [0.5, M, 0.6, M],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: M, y: 0.55, w: 8.8, h: 0.65,
      fontSize: 28, bold: true, color: C.text1, margin: 0, valign: "top", align: "left" }, text: "" } },
  ],
  slideNumber: { x: 8.9, y: 5.17, w: 0.5, h: 0.25, fontSize: 9, color: C.accent3, align: "right" },
});

// ---------- helpers ----------
function card(slide, x, y, w, h, name, fill) {
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, {
    x, y, w, h, rectRadius: 0.08, objectName: name,
    fill: { color: fill || C.background2 }, line: { color: C.accent5, width: 0.75 },
  });
}
function txt(slide, text, o) {
  slide.addText(text, Object.assign({ isTextBox: true, margin: 0, valign: "top", color: C.text1, fontSize: 14 }, o));
}
function chip(slide, x, y, w, label, name) {
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h: 0.3, rectRadius: 0.15, objectName: name,
    fill: { color: C.background1 }, line: { color: C.accent5, width: 0.75 } });
  txt(slide, label, { x, y, w, h: 0.3, fontSize: 10, color: C.text2, align: "center", valign: "middle", objectName: name + " testo" });
}
function content(section, title) {
  const s = pres.addSlide({ masterName: "CONTENUTO", sectionTitle: section });
  s.addText(title, { placeholder: "title" });
  return s;
}


function lab(slide, text, x, y, w, name) {
  txt(slide, text, { x, y, w, h: 0.26, fontSize: 11, bold: true, color: C.text2, objectName: name });
}

const fs = require("node:fs"), path = require("node:path"), Zip = require("jszip");
const file = name => path.join(__dirname,name);
const notes = fs.readFileSync(file("traccia-finale.md"),"utf8").split(/^## /m).slice(1,10);
function write(s,t,x,y,w,h,size=14,bold=false,color=C.text1){
  txt(s,t,{x,y,w,h,fontSize:size,bold,color});
}
function label(s,i){
  s.addNotes(notes[i-1].trim());
}
function takeaway(s,t){
  card(s,M,4.05,8.8,.89,"Considerazione");
  write(s,t,.83,4.22,8.31,.64,13);
}
function three(s,data){
  data.forEach(([num,key,caption],i)=>{
    const x=M+i*3;
    write(s,num,x,1.58,2.85,.65,32,true,i===1?C.accent1:C.text1);
    write(s,key,x,2.37,2.85,.36,14,true);
    write(s,caption,x,2.87,2.68,1,13,false,C.text2);
  });
}
function righe(s,rows){
 rows.forEach(([k,d],i)=>{
  const y=1.44+.72*i;
  write(s,k,M,y,2.66,.62,14,true,i===0?C.accent1:C.text1);
  write(s,d,3.35,y,6.03,.66,12,false,C.text2);
 });
}
const N=(s,t)=>s.addNotes(t);
{
 const s=pres.addSlide({masterName:"COPERTINA"});
 s.addText("Quale membro serve alla comunità?",{placeholder:"title"});
 s.addText("Un agente che sceglie chi invitare e quali consumi premiare per condividere più energia senza compromettere la cassa.",{placeholder:"body"});
 chip(s,M,4.35,1.8,"100 kWh immessi","Produzione");
 chip(s,2.56,4.35,2.1,"30 kWh condivisi","Prima");
 chip(s,4.82,4.35,2.7,"70 kWh con la nuova PMI","Dopo");
 write(s,"Team EnGinEers · Hackathon EffAI × GDG Brescia",M,4.95,7,.3,11,false,C.text2);
 N(s,"Apertura: l'incentivo premia solo l'energia condivisa, quindi conta chi entra.");
}
{
 const s=content("","La nostra strategia in una frase");
 three(s,[["Chi","entra","Invitiamo i membri che aumentano l'energia condivisa: consumi di giorno dove c'è sole in eccesso."],
 ["Quanto","premiamo","Un listino orario che sposta i consumi nelle ore di produzione, senza regalare margine."],
 ["Quando","spendiamo","Ogni promessa è coperta dalla cassa prevista: l'incentivo arriva in acconto e conguaglio."]]);
 takeaway(s,"Un LLM decide la direzione, il codice garantisce i numeri: ogni scelta di Gemini passa da vincoli verificati in Python.");
 N(s,"Tre leve: acquisizione, listino, liquidità.");
}
{
 const s=content("","Manche 1 · Cosa ha funzionato");
 s.addChart(pres.charts.BAR,[{name:"Membri",labels:["Inizio","Fine manche 1"],values:[60,357]}],
  {x:M,y:1.35,w:4.1,h:2.6,barDir:"col",chartColors:[HEX.accent1],showValue:true,dataLabelFontSize:12,
   catAxisLabelFontSize:11,valAxisHidden:true,valGridLine:{style:"none"},showLegend:false});
 [["220.878 €","incentivi incassati"],["12%","al fondo sociale (26.408 €)"],["2,12","punteggio economico"]].forEach(([k,d],i)=>{
  const y=1.45+.85*i;write(s,k,5.3,y,4,.45,24,true,i?C.text1:C.accent1);write(s,d,5.3,y+.45,4,.3,12,false,C.text2);
 });
 takeaway(s,"Crescita aggressiva verso PMI e industrie che consumano di giorno: molta energia condivisa, cassa sempre positiva a fine anno.");
 N(s,"Manche 1: 60 a 357 membri.");
}
{
 const s=content("","Manche 2 · I freni che ci hanno fermato");
 s.addChart(pres.charts.BAR,[{name:"Incentivi (k€)",labels:["Manche 1","Manche 2"],values:[220.9,18.3]}],
  {x:M,y:1.35,w:3.4,h:2.6,barDir:"col",chartColors:[HEX.accent1,HEX.accent6],showValue:true,dataLabelFontSize:12,
   catAxisLabelFontSize:11,valAxisHidden:true,valGridLine:{style:"none"},showLegend:false,
   title:"Incentivi incassati (k€)",showTitle:true,titleFontSize:11});
 [["Limite di variazione","Il listino poteva salire poco per turno: premi troppo bassi per attirare."],
  ["Tetto premi e semaforo cassa","Tagli alla spesa in 20 turni su 24, anche con cassa sana."],
  ["Bersaglio sbagliato","277 offerte su 410 a famiglie: pochi kWh condivisi. Adesioni dal 52% al 9,5%."]].forEach(([k,d],i)=>{
  const y=1.38+.88*i;write(s,k,4.35,y,5,.3,14,true);write(s,d,4.35,y+.33,5,.5,12,false,C.text2);
 });
 takeaway(s,"Le protezioni aggiunte dopo la manche 1 hanno reso l'agente troppo prudente. In finale le abbiamo rimosse.");
 N(s,"Diagnosi via replay offline della manche 2.");
}
{
 const s=content("","Strategia finale · I nostri membri target");
 const h=[0,3,6,8,10,12,14,16,18,21,23];
 s.addChart(pres.charts.LINE,[
  {name:"Produzione",labels:h.map(x=>x+":00"),values:[0,0,5,30,70,100,85,45,8,0,0]},
  {name:"Consumo target",labels:h.map(x=>x+":00"),values:[10,8,20,60,80,85,80,60,30,15,10]}],
  {x:M,y:1.3,w:4.4,h:2.65,chartColors:[HEX.accent2,HEX.accent1],lineSize:2,lineDataSymbol:"none",
   catAxisLabelFontSize:9,valAxisHidden:true,valGridLine:{style:"none"},showLegend:true,legendPos:"b",legendFontSize:10});
 [["Apertura","Industrie e PMI consumatrici: consumo diurno che assorbe il sole."],
  ["Ottobre → marzo","Produttori: nuovi impianti quando i consumatori sono già dentro."],
  ["Campana","Produzione e consumo sovrapposti ora per ora: è l'energia condivisa."],
  ["Fido fino a 4.000 €","Spendiamo in anticipo, rientriamo col conguaglio."]].forEach(([k,d],i)=>{
  const y=1.3+.68*i;write(s,k,5.3,y,4.1,.28,13,true,i?C.text1:C.accent1);write(s,d,5.3,y+.28,4.1,.4,11,false,C.text2);
 });
 takeaway(s,"Prima i consumatori, poi i produttori: ogni kWh immesso trova subito qualcuno che lo usa.");
 N(s,"Campana illustrativa.");
}
{
 const s=content("","Come usiamo Gemini nel codice con Google ADK");
 const box=[["Osservazione","stato arena, rivali, meteo",C.background2],["Python","4 piani validi + cassa",C.background2],
  ["Gemini","schema ADK, JSON vincolato",C.accent1],["Validazione","vincoli, poi invio",C.background2]];
 box.forEach(([k,d,f],i)=>{
  const x=M+i*2.25,dark=f===C.accent1;
  card(s,x,1.35,1.95,.85,k,f);
  write(s,k,x+.12,1.43,1.75,.3,13,true,dark?C.background1:C.text1);
  write(s,d,x+.12,1.75,1.75,.4,10,false,dark?C.background1:C.text2);
  if(i<3) s.addShape(pres.shapes.LINE,{x:x+1.98,y:1.78,w:.24,h:0,line:{color:HEX.dk2,width:1.25,endArrowType:"triangle"}});
 });
 write(s,"Chiamata al 1° turno, ogni 3 turni, negli ultimi 2 o su evento (uscite, cassa vicina al fido, listino rivale, meteo). Altrimenti riuso dell'ultima scelta; senza risposta in tempo vale il piano calcolato.",M,2.32,8.8,.5,11,false,C.text2);
 const rows=[["","Modello","Chiamate","Latenza","Token in / out"],
  ["Manche 1","3.5 Flash Lite","20","0,7–1,5 s","~20–25k / 2–5k"],
  ["Manche 2","3.5 Flash Lite, ragion. high","25","2,8–4,9 s","~80–90k / 30–50k"],
  ["Finale","Gemini 4 Helium, Helium (riserva Flash Lite)","—","1–3,5 s","~1,1k / ~100 + ragion."]];
 rows.forEach((r,i)=>{
  const y=2.95+i*.38;
  if(i===0) s.addShape(pres.shapes.RECTANGLE,{x:M,y,w:8.8,h:.36,fill:{color:HEX.dk1},line:{transparency:100}});
  r.forEach((v,j)=>txt(s,v,{x:[.7,1.75,5.0,6.05,7.25][j],y,w:[1,3.2,1,1.15,2.1][j],h:.36,fontSize:10.5,bold:!i||!j,valign:"middle",color:!i?C.background1:C.text1}));
 });
 write(s,"Token stimati dalla lunghezza dei prompt (per chiamata, finale per turno). Zero errori e zero ripieghi in entrambe le manche.",M,4.55,8.8,.3,10,false,C.text2);
 N(s,"LLM per il giudizio sul contesto, codice per i numeri. Il testo dell'arena è trattato come dato.");
}
// Mantieni la palette del file originale anche fuori dall'ambiente di creazione.
(async()=>{
 const theme="ppt/theme/theme1.xml";
 const original=await Zip.loadAsync(fs.readFileSync(file("cer-arena-soluzione.pptx")));
 const deck=await Zip.loadAsync(await pres.write({outputType:"nodebuffer"}));
 deck.file(theme,await original.file(theme).async("nodebuffer"));
 fs.writeFileSync(file("cer-arena-finale.pptx"),await deck.generateAsync({type:"nodebuffer",compression:"DEFLATE"}));
})().catch(err=>{console.error(err);process.exitCode=1;});

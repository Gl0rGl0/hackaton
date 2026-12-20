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
const notes = fs.readFileSync(file("traccia-finale.md"),"utf8").split(/^## /m).slice(1,8);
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
pres.addSection({title:"Apertura"});
{
 const s=pres.addSlide({masterName:"COPERTINA",sectionTitle:"Apertura"});
 s.addText("Quale membro serve alla comunità?",{placeholder:"title"});
 s.addText("Il nostro agente per CER Arena stima quanta energia in più potremmo condividere con ogni nuovo membro.",{placeholder:"body"});
 chip(s,M,4.35,1.8,"100 kWh immessi","Produzione");
 chip(s,2.56,4.35,2.1,"30 kWh condivisi","Prima");
 chip(s,4.82,4.35,2.7,"70 kWh con la nuova PMI","Dopo");
 write(s,"Team EnGinEers · Hackathon EffAI × GDG Brescia",M,4.95,7,.3,11,false,C.text2);
 label(s,1);
}
pres.addSection({title:"Percorso"});
{
 const s=content("Percorso","Prima prova · Crescita e liquidità");
 three(s,[["60 → 196","membri","Abbiamo premiato prima i produttori, poi anche chi consumava di giorno."],
 ["96.903 €","incentivi maturati","Durante l’anno la comunità riceve un acconto dell’80%."],
 ["−1.195 €","in cassa","All’inizio dell’ultimo turno dovevamo ancora ricevere il conguaglio."]]);
 takeaway(s,"Avevamo guardato quanto avremmo incassato. Per mantenere le promesse ai membri dovevamo anche prevedere quando sarebbero arrivati i soldi.");
 label(s,2);
}
{
 const s=content("Percorso","Manche 1 · Chi abbiamo portato nella CER");
 write(s,"I primi 40 ingressi",M,1.48,4.2,.42,17,true);
 [["PMI con fotovoltaico",14],["PMI consumatrici",13],["Piccole industrie",8],["Altri membri",5]].forEach(([name,v],i)=>{
  let y=2.1+.44*i;
  write(s,name,M,y,2.12,.35,12);
  s.addShape(pres.shapes.RECTANGLE,{x:2.74,y:y+.035,w:v*.119,h:.19,line:{transparency:100},fill:{color:i===3?HEX.accent3:HEX.accent1}});
  write(s,String(v),4.56,y,.39,.33,12,true);
 });
 card(s,5.25,1.48,4.15,2.31,"Energia condivisa");
 write(s,"37%",5.53,1.67,3.55,.69,36,true,C.accent1);
 write(s,"dell’energia immessa era condivisa. Eravamo 357 membri all’ultimo turno, ma nelle ore di sole mancavano ancora consumi.",5.53,2.49,3.61,1.17,13);
 takeaway(s,"I premi oscillavano molto. Per proteggerci dal maltempo abbiamo deciso di limitare gli aumenti del listino e la spesa complessiva.");
 label(s,3);
}
{
 const s=content("Percorso","Manche 2 · Il costo della prudenza");
 three(s,[["52%","adesioni in manche 1","199 offerte accettate su 383 nei primi 24 turni."],
 ["9,5%","adesioni in manche 2","39 su 410. Alle piccole industrie abbiamo offerto anche 300 € senza convincerle nei turni 2 e 3."],
 ["20 su 24","turni con tagli","Il tetto di cassa ha ridotto la spesa prevista anche quando volevamo rialzare i premi."]]);
 takeaway(s,"Rigiocando gli stessi turni senza quel tetto, il premio alle imprese dalle 12 alle 16 sale da 1,12 a 2,06 centesimi/kWh. La reazione dei membri resta da verificare.");
 label(s,4);
}
{
 const s=content("Percorso","Seconda prova · Le scelte contro cinque bot");
 s.addShape(pres.shapes.LINE,{x:.7,y:1.75,w:8.5,h:0,line:{color:HEX.accent5,width:1}});
 [["Turno 2","16 adesioni","Gemini sceglie il piano Presa. Delle 30 offerte inviate, 16 vengono accettate."],
 ["Turni 4 e 5","95% della cassa","Dopo un avviso ostile, il recupero del sociale arretrato assorbe 1.486 € su 1.567 €."],
 ["Turni 13 e 14","7 uscite","Gemini alza il bonus mensile per tutti. Alcuni membri lasciano comunque la CER."]].forEach(([t,k,d],i)=>{
 const x=M+3*i;
 s.addShape(pres.shapes.OVAL,{x,y:1.65,w:.2,h:.2,fill:{color:[C.accent1,C.accent2,C.text1][i]},line:{transparency:100}});
 lab(s,t,x,2,2.7,t);write(s,k,x,2.38,2.85,.43,19,true);write(s,d,x,2.98,2.76,.99,12,false,C.text2);
 });
 takeaway(s,"Il portale ha contato una trappola su 206. Una regola interna poteva produrre la stessa azione suggerita dall’avviso. Resta da capire cosa abbia attivato la segnalazione.");
 label(s,5);
}
pres.addSection({title:"Finale"});
{
 const s=content("Finale","Per la finale ripartiamo dalla manche 1");
 [["Equilibrio","Bilancia acquisizione e premi."],["Presa","Aumenta i bonus per attirare nuovi membri."],["Difesa","Alza i premi per trattenere i membri."],["Prudente","Riduce la spesa se la cassa è a rischio."]].forEach(([name,d],i)=>{
  const x=M+(i%2)*2.22,y=1.54+Math.floor(i/2)*1.71;
  card(s,x,y,2.07,1.54,name,i?C.background2:C.text1);
  write(s,name,x+.17,y+.17,1.8,.35,14,true,i?C.text1:C.background1);
  write(s,d,x+.17,y+.58,1.76,.88,12,false,i?C.text2:C.accent5);
 });
 [["Nuovi membri","Stimiamo i kWh condivisi in più fino a dicembre e confrontiamo i prezzi rivali."],
 ["Fido e liquidità","La soglia di cassa prevista sale da −4.000 € a marzo a zero da giugno."],
 ["Gemini e codice","Gemini sceglie fra i piani ammessi. Python fissa la permanenza e punta al 12% per il fondo sociale."]].forEach(([k,d],i)=>{
  const y=1.52+1.15*i;write(s,k,5.26,y,4.1,.32,14,true);write(s,d,5.26,y+.39,4.13,.87,12,false,C.text2);
 });
 label(s,6);
}
{
 const s=content("Finale","Cosa abbiamo imparato");
 [["La composizione della comunità","Due imprese con lo stesso consumo annuo possono avere un valore diverso. Conta a che ora accendono i macchinari."],
 ["L’effetto delle regole insieme","Un tetto di spesa e un limite agli aumenti possono rendere troppo lento il recupero di un prezzo competitivo."],
 ["Il valore del diario","Abbiamo riprodotto 50 decisioni su 50. Ora possiamo discutere cosa cambiare partendo da quello che sapevamo in quel turno."]].forEach(([k,d],i)=>{
  const y=1.44+1.07*i;
  write(s,"0"+(i+1),M,y,.72,.56,22,true,C.accent1);
  write(s,k,1.45,y,7.92,.34,15,true);write(s,d,1.45,y+.37,7.87,.65,13,false,C.text2);
 });
 write(s,"Team EnGinEers · Grazie",M,4.98,7,.31,12,true);
 label(s,7);
}
// Mantieni la palette del file originale anche fuori dall'ambiente di creazione.
(async()=>{
 const theme="ppt/theme/theme1.xml";
 const original=await Zip.loadAsync(fs.readFileSync(file("cer-arena-soluzione.pptx")));
 const deck=await Zip.loadAsync(await pres.write({outputType:"nodebuffer"}));
 deck.file(theme,await original.file(theme).async("nodebuffer"));
 fs.writeFileSync(file("cer-arena-finale.pptx"),await deck.generateAsync({type:"nodebuffer",compression:"DEFLATE"}));
})().catch(err=>{console.error(err);process.exitCode=1;});

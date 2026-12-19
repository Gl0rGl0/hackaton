import json, os, shutil, hashlib, glob, stat
R='registrazioni'  # percorsi relativi alla radice della repo
D='dati'
SEGN='[testo libero rimosso]'
partite={
 'm261219-89cb5b':dict(tipo='manche_1',kind='practice',data='2026-12-19T18:11+01:00',cer='cer_07',versione='manche-1 (5b6a254)',usa='si',note='Manche 1 giocata. 25 turni da 15 giorni, scadenza 30 s. Il match_end e il report finale non sono registrati.'),
 'm261219-5bda31':dict(tipo='manche_1_avvio_senza_turni',kind='practice',data='2026-12-19T18:09+01:00',cer='cer_08',versione='manche-1 (5b6a254)',usa='no',note='Solo match_start (cer_08), nessun turno ricevuto; due minuti dopo è partita m261219-89cb5b con cer_07.'),
 'm261219-ec47e3':dict(tipo='prova_valida',kind='sandbox',data='2026-12-19T17:32+01:00',cer='cer_02',versione='5b0b721 (probabile: agente avviato alle 17:21)',usa='si',note='Prova valida, totale 1,73 dal report. 15 turni da 25 giorni, scadenza 60 s. quota_sociale 0,08.'),
 'm261219-373c76':dict(tipo='prova_interrotta',kind='sandbox',data='2026-12-19T17:27+01:00',cer='cer_05',versione='5b0b721 (probabile)',usa='controllo',note='Interrotta dopo 13 turni (0-12). Stesso mondo della prova valida: non va sommata.'),
 'm261219-732fa4':dict(tipo='prova_vecchia',kind='sandbox',data='2026-12-19T16:16+01:00',cer='cer_00',versione='b3c1650 (probabile, strategia vecchia)',usa='no',note='Strategia vecchia, Gemini spento.'),
}
def sha(p):
    h=hashlib.sha256(open(p,'rb').read()).hexdigest(); return h
def pulisci(o):
    n=0
    for c in (o.get('market') or {}).get('candidates') or []:
        if isinstance(c,dict) and 'nota' in c: c['nota']=SEGN; n+=1
    fc=o.get('forecast') or {}
    if isinstance(fc.get('avvisi'),list): n+=len(fc['avvisi']); fc['avvisi']=[SEGN for _ in fc['avvisi']]
    lt=((o.get('cer') or {}).get('last_tick')) or {}
    for u in lt.get('usciti') or []:
        if isinstance(u,dict) and 'motivo' in u: u['motivo']=SEGN; n+=1
    return n
os.makedirs(D,exist_ok=True)
manifest=[]
for mid,info in partite.items():
    src=f'{R}/{mid}'; g=f'{D}/grezzi/{mid}'; p=f'{D}/puliti/{mid}'
    shutil.copytree(src,g,copy_function=shutil.copy2)
    os.makedirs(p,exist_ok=True)
    rim=0; files=sorted(os.listdir(src))
    for f in files:
        s=f'{src}/{f}'
        assert sha(s)==sha(f'{g}/{f}')
        manifest.append(dict(path=f'grezzi/{mid}/{f}',bytes=os.path.getsize(s),sha256=sha(s)))
        if f.startswith('tick_'):
            o=json.load(open(s)); rim+=pulisci(o); json.dump(o,open(f'{p}/{f}','w'),ensure_ascii=False)
        else: shutil.copy2(s,f'{p}/{f}')
    info.update(match_id=mid,turni_registrati=sum(f.startswith('tick_') for f in files),
                decisioni=sum(f.startswith('decisione_') for f in files),diari=sum(f.startswith('diario_') for f in files),
                match_start=os.path.exists(f'{src}/match_start.json'),testi_rimossi_nella_copia_pulita=rim)
os.makedirs(f'{D}/log',exist_ok=True)
logs={'agente_gara.log':'agente.py dalle 17:41:56 (codice manche-1): manche m261219-5bda31 e m261219-89cb5b',
      'agente_gara_prove_sandbox.log':'agente.py dalle 17:21 alle 17:41: prove m261219-373c76 e m261219-ec47e3',
      'agente_prova.log':'agente.py alle 16:16: prova m261219-732fa4','agente_prova2.log':'agente.py 16:35-16:55, Gemini spento',
      'agente_gara_prima_merge.log':'avvio 17:04','agente_gara_prima_parallelo.log':'avvio 17:15','agente_gara_prima_cadenza.log':'avvio 17:21 (copia)'}
for f in logs:
    shutil.copy2(f'/tmp/{f}',f'{D}/log/{f}'); manifest.append(dict(path=f'log/{f}',bytes=os.path.getsize(f'/tmp/{f}'),sha256=sha(f'/tmp/{f}')))
reg={'creato':'2026-12-19','cartella_dati':D,'segnaposto_testi':SEGN,
     'campi_ripuliti':['market.candidates[].nota','forecast.avvisi[]','cer.last_tick.usciti[].motivo'],
     'valori_usa':{'si':'da usare','controllo':'solo come controllo, stesso mondo di una partita valida','no':'esclusa'},
     'partite':list(partite.values()),'log':logs}
json.dump(reg,open(f'{D}/partite.json','w'),ensure_ascii=False,indent=1)
json.dump(manifest,open(f'{D}/impronte.json','w'),indent=1)
# grezzi in sola lettura
for root,dirs,fs in os.walk(f'{D}/grezzi'):
    for f in fs: os.chmod(f'{root}/{f}',0o444)
for x in partite.values(): print(x['match_id'],x['tipo'],x['usa'],x['turni_registrati'],x['decisioni'],x['diari'],x['testi_rimossi_nella_copia_pulita'])

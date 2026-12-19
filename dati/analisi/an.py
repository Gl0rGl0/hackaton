import json,sys,glob,os,re
d=sys.argv[1]
ms=json.load(open(f'{d}/match_start.json'))
me=ms['cer_id']
rows=[]
for f in sorted(glob.glob(f'{d}/tick_*.json')):
    t=int(f[-8:-5])
    o=json.load(open(f))
    c=o['cer']; y=c.get('year_to_date',{}); lt=c.get('last_tick',{})
    try: di=json.load(open(f'{d}/diario_{t:03d}.json'))
    except: di={}
    try: de=json.load(open(f'{d}/decisione_{t:03d}.json'))
    except: de={}
    of=lt.get('offerte',[]); es={}
    for x in of: es[x.get('esito')]=es.get(x.get('esito'),0)+1
    mv=lt.get('movimenti_cents',{})
    fonte=di.get('fonte'); g=di.get('gemini',{}) or {}
    lat=re.search(r'([\d.]+)s',str(g.get('_fonte',''))) if fonte=='gemini' else None
    conc=sorted([(x['id'],x['members'],round(x.get('fiducia',0),3),round(x.get('reputazione_sociale',0),3)) for x in o['market']['cers']],key=lambda z:-z[1])
    rows.append(dict(t=t,cash=c['cash_cents']/100,debt=c['debt_cents']/100,missed=c.get('missed_ticks'),mem=len(c['members']),
      inc=y.get('incentivo_maturato'),pot=y.get('incentivo_potenziale'),imp=y.get('pagato_imprese'),soc=y.get('sociale'),
      cond=y.get('energia_condivisa_kwh'),imm=y.get('energia_immessa_kwh'),
      entr=len(lt.get('entrati',[])),usc=len(lt.get('usciti',[])),off=es,camp=len(lt.get('campagne',[])),err=len(lt.get('errori',[])),
      mv=mv,dec_soc=de.get('sociale_eur'),dec_off=len(de.get('offerte',[])),perm=de.get('permanenza',{}).get('non_impresa_eur_mese'),
      fonte=fonte,motivo=di.get('gemini_motivo'),gfonte=g.get('_fonte'),qs=g.get('quota_sociale'),agg=g.get('aggressivita'),fase=g.get('fase'),gperm=g.get('permanenza_eur_mese'),
      gerr=di.get('gemini_errore'),gsalt=di.get('gemini_saltato'),note=di.get('note'),errore=di.get('errore'),
      deadline=o.get('deadline_ms'),dl=lt.get('errori'),conc=conc))
json.dump(dict(match=ms['match_id'],cer=me,kind=ms['kind'],rows=rows),open(sys.argv[2],'w'),default=str)
print(f"{ms['match_id']} {me} {ms['kind']} turni registrati {len(rows)}")
print("t   cassa    debito mem  inc_ytd  soc_ytd  soc%  versato dec_soc  imp_ytd  ent usc offerte  movimenti")
for r in rows:
    sp=100*r['soc']/r['inc'] if r['inc'] else 0
    print(f"{r['t']:2d} {r['cash']:9.0f} {r['debt']:7.0f} {r['mem']:3d} {r['inc']:8.0f} {r['soc']:7.0f} {sp:5.1f} {r['dec_soc']} {r['imp']:8.0f} {r['entr']:3d} {r['usc']:3d} {r['off']} {r['mv']}")
print()
for r in rows:
    print(r['t'],r['fonte'],r['motivo'],r['gfonte'],'qs',r['qs'],'agg',r['agg'],r['fase'],'perm g/inv',r['gperm'],r['perm'],'err',r['gerr'],r['gsalt'],r['note'],r['errore'],'missed',r['missed'],'camp',r['camp'],'errori',r['dl'])

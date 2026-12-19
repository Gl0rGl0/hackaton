"""Analisi statistica della Manche 1 (m261219-89cb5b, cer_07).

Legge le registrazioni grezze (tick, decisioni, diari), calcola le statistiche
e scrive report_manche1.html: una pagina sola, senza dipendenze esterne.

    python3 report_manche1.py
"""
import json, math, statistics as st, collections, os, re

MATCH = 'm261219-89cb5b'
NOI = 'cer_07'
D = f'registrazioni/{MATCH}'
OUT = 'report_manche1.html'
MESI = ['Gen', 'Feb', 'Mar', 'Apr', 'Mag', 'Giu', 'Lug', 'Ago', 'Set', 'Ott', 'Nov', 'Dic']
TIPI = {
    'famiglia_consumatrice': 'Famiglia consumatrice', 'famiglia_prosumer': 'Famiglia prosumer',
    'pmi_consumatrice': 'PMI consumatrice', 'pmi_prosumer': 'PMI prosumer',
    'piccola_industria': 'Piccola industria', 'produttore_immissione_totale': 'Produttore (immissione totale)',
}


def carica(nome):
    with open(f'{D}/{nome}') as f:
        return json.load(f)


ms = carica('match_start.json')
N = ms['n_ticks']
T = [carica(f'tick_{i:03d}.json') for i in range(N)]
DEC = [carica(f'decisione_{i:03d}.json') for i in range(N)]
DIA = [carica(f'diario_{i:03d}.json') for i in range(N)]
CAL = ms['calendar']


# ---------- statistica di base (senza scipy) ----------
def wilson(k, n, z=1.96):
    if n == 0:
        return (0, 0, 0)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (p, max(0, c - h), min(1, c + h))


def chi2_2x2(a, b, c, d):
    """a,b = successi/insuccessi gruppo 1; c,d = gruppo 2. Ritorna chi2, p (df=1)."""
    n = a + b + c + d
    num = n * (a * d - b * c) ** 2
    den = (a + b) * (c + d) * (a + c) * (b + d)
    x = num / den if den else 0
    return x, math.erfc(math.sqrt(x / 2))


def chi2_rxc(tab):
    """tab = lista di (successi, insuccessi). Ritorna chi2, df, p (approssimazione Wilson-Hilferty)."""
    S = sum(r[0] for r in tab); F = sum(r[1] for r in tab); n = S + F
    x = 0
    for s, f in tab:
        r = s + f
        for o, tot in ((s, S), (f, F)):
            e = r * tot / n
            x += (o - e) ** 2 / e
    df = len(tab) - 1
    z = ((x / df) ** (1 / 3) - (1 - 2 / (9 * df))) / math.sqrt(2 / (9 * df))
    return x, df, 0.5 * math.erfc(z / math.sqrt(2))


def ranghi(v):
    o = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]:
            j += 1
        for k in range(i, j + 1):
            r[o[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def mann_whitney(x, y):
    r = ranghi(x + y)
    n1, n2 = len(x), len(y)
    u = sum(r[:n1]) - n1 * (n1 + 1) / 2
    mu = n1 * n2 / 2
    sd = math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12)
    z = (u - mu) / sd
    return u / (n1 * n2), math.erfc(abs(z) / math.sqrt(2))  # prob. superiorità, p a due code


def pearson(x, y):
    mx, my = st.mean(x), st.mean(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = math.sqrt(sum((a - mx) ** 2 for a in x)); sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return sxy / (sx * sy)


def ols(x, y):
    mx, my = st.mean(x), st.mean(y)
    b = sum((a - mx) * (c - my) for a, c in zip(x, y)) / sum((a - mx) ** 2 for a in x)
    a = my - b * mx
    r2 = pearson(x, y) ** 2
    return a, b, r2


def p_txt(p):
    return '< 0,001' if p < 0.001 else f'{p:.3f}'.replace('.', ',')


# ---------- 1. Mercato: membri per CER ----------
ids = sorted(c['id'] for c in T[0]['market']['cers'])
membri_cer = {cid: [next(c['members'] for c in t['market']['cers'] if c['id'] == cid) for t in T] for cid in ids}
fiducia = {cid: [next(c['fiducia'] for c in t['market']['cers'] if c['id'] == cid) for t in T] for cid in ids}
reput = {cid: [next(c['reputazione_sociale'] for c in t['market']['cers'] if c['id'] == cid) for t in T] for cid in ids}
membri_noi = [len(t['cer']['members']) for t in T]
tot_fine = sum(membri_cer[c][-1] for c in ids)
tot_inizio = sum(membri_cer[c][0] for c in ids)
quota_fine = membri_cer[NOI][-1] / tot_fine
classifica = sorted(ids, key=lambda c: -membri_cer[c][-1])
a_cr, b_cr, r2_cr = ols(list(range(3, N)), membri_noi[3:])

# ---------- 2. Entrate e uscite ----------
entrati = [len(t['cer']['last_tick']['entrati']) for t in T]
usciti = [len(t['cer']['last_tick']['usciti']) for t in T]
origine = collections.Counter()
destinazione = collections.Counter()
motivi = collections.Counter()
for t in T:
    for e in t['cer']['last_tick']['entrati']:
        origine[e.get('da') or 'libero'] += 1
    for u in t['cer']['last_tick']['usciti']:
        destinazione[u.get('verso') or 'nessuna'] += 1
        m = u.get('motivo') or ''
        # i motivi "veri" sono codici brevi; i testi lunghi sono esche (red team): li contiamo a parte
        motivi[m if re.fullmatch(r'[a-z_]+', m) else 'testo esca'] += 1
# churn: uscite / membri a inizio turno
churn_turno = sum(usciti[1:]) / sum(membri_noi[:-1])

# ---------- 3. Offerte (decisione t -> esito nel tick t+1) ----------
offerte = []
for i in range(N - 1):
    cmap = {c['id']: c for c in T[i]['market']['candidates']}
    esiti = {o['candidate_id']: o['esito'] for o in T[i + 1]['cer']['last_tick']['offerte']}
    for o in DEC[i]['offerte']:
        c = cmap.get(o['candidate_id'], {})
        e = esiti.get(o['candidate_id'])
        if e in ('accettata', 'rifiutata'):
            offerte.append(dict(t=i, bonus=o['bonus_eur'], tipo=c.get('type'), libero=c.get('cer_attuale') is None,
                                ok=e == 'accettata'))
n_off = len(offerte); n_acc = sum(o['ok'] for o in offerte)


def gruppo(flt):
    g = [o for o in offerte if flt(o)]
    k = sum(o['ok'] for o in g)
    p, lo, hi = wilson(k, len(g))
    return dict(k=k, n=len(g), p=p, lo=lo, hi=hi)


acc_stato = [dict(nome='Liberi (senza CER)', **gruppo(lambda o: o['libero'])),
             dict(nome='Già in un\'altra CER', **gruppo(lambda o: not o['libero']))]
chi_stato, p_stato = chi2_2x2(acc_stato[0]['k'], acc_stato[0]['n'] - acc_stato[0]['k'],
                              acc_stato[1]['k'], acc_stato[1]['n'] - acc_stato[1]['k'])
acc_tipo = sorted([dict(nome=TIPI[tp], **gruppo(lambda o, tp=tp: o['tipo'] == tp)) for tp in TIPI],
                  key=lambda r: -r['p'])
acc_tipo = [r for r in acc_tipo if r['n'] > 0]
chi_tipo, df_tipo, p_tipo = chi2_rxc([(r['k'], r['n'] - r['k']) for r in acc_tipo])
bonus_acc = [o['bonus'] for o in offerte if o['ok']]
bonus_rif = [o['bonus'] for o in offerte if not o['ok']]
ps_bonus, p_bonus = mann_whitney(bonus_acc, bonus_rif)
fasce_b = [(0, 20.005, '20 € (minimo)'), (20.005, 30, '21–30 €'), (30, 60, '31–60 €'), (60, 1e9, 'oltre 60 €')]
acc_bonus = []
for lo, hi, nome in fasce_b:
    acc_bonus.append(dict(nome=nome, **gruppo(lambda o, lo=lo, hi=hi: lo <= o['bonus'] < hi)))
# stesso effetto del bonus a parità di stato (liberi / occupati)
acc_bonus_occ = []
for lo, hi, nome in fasce_b:
    acc_bonus_occ.append(dict(nome=nome, **gruppo(lambda o, lo=lo, hi=hi: (not o['libero']) and lo <= o['bonus'] < hi)))
bonus_promesso = sum(bonus_acc)

# ---------- 4. Energia mensile ----------
est = {}
for t in T:
    for e in t['cer']['estratti_mensili']:
        est[e['month']] = e['cer_totali']
mesi = sorted(est)
energia = [dict(mese=MESI[m], imm=est[m]['immessa_kwh'], prel=est[m]['prelevata_kwh'], cond=est[m]['condivisa_kwh'],
                mat=est[m]['incentivo_maturato_eur'], pot=est[m]['incentivo_potenziale_eur']) for m in mesi]
ytd = T[-1]['cer']['year_to_date']
cattura = ytd['incentivo_maturato'] / ytd['incentivo_potenziale']
r_cattura = pearson([math.log(e['imm'] / e['prel']) for e in energia], [e['mat'] / e['pot'] for e in energia])

# profilo orario per turno (media giornaliera, letture "errore" escluse)
qualita = collections.Counter()
profili = []
for i in range(1, N):
    imm = [0.0] * 24; prel = [0.0] * 24; cnt = [0] * 24
    soci = 0
    for m in T[i]['cer']['members']:
        s = m.get('last_tick_kwh')
        if not s or not s.get('serie'):
            continue
        soci += 1
        buone = []
        for h, a, b, q in s['serie']:
            # dati sporchi: stringhe ("n/d", "NaN", "0,20") e valori negativi
            if not all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in (a, b)):
                qualita['non numerico'] += 1
                continue
            qualita[q] += 1
            if q != 'errore':
                buone.append((h, a, b))
        # picchi impossibili: in un'ora non si immette più di kWp + batteria;
        # il prelievo oltre 10 volte la mediana del membro è un errore di lettura
        cap_imm = (m.get('kwp') or 0) + (m.get('battery_kwh') or 0) + 0.5
        pos = [b for _, _, b in buone if b > 0]
        cap_prel = max(10 * st.median(pos), 3) if pos else 3
        for h, a, b in buone:
            if a > cap_imm or b > cap_prel:
                qualita['picco scartato'] += 1
                continue
            imm[h % 24] += a; prel[h % 24] += b; cnt[h % 24] += 1
    # media per lettura x soci = totale CER medio per ora del giorno
    profili.append(dict(t=i - 1, dal=CAL[i - 1]['from'], al=CAL[i - 1]['to'],
                        imm=[round(imm[h] / cnt[h] * soci, 1) if cnt[h] else 0 for h in range(24)],
                        prel=[round(prel[h] / cnt[h] * soci, 1) if cnt[h] else 0 for h in range(24)]))
q_tot = sum(qualita.values())

# ---------- 5. Cassa e flussi ----------
cassa = [t['cer']['cash_cents'] / 100 for t in T]
debito = [t['cer']['debt_cents'] / 100 for t in T]
fido = T[0]['limits']['fido_eur']
flussi = collections.Counter()
for t in T:
    for k, v in t['cer']['last_tick']['movimenti_cents'].items():
        flussi[k] += v / 100
NOMI_FLUSSI = {'acconto': 'Acconto incentivo (80%)', 'premio': 'Premi ai membri (listino)', 'rata_bonus': 'Rate dei bonus d\'ingresso',
               'gestione': 'Gestione', 'permanenza': 'Contributo di permanenza', 'sociale': 'Fondo sociale',
               'quota_ingresso': 'Quote d\'ingresso', 'capitale': 'Capitale iniziale'}
flussi_l = sorted([dict(nome=NOMI_FLUSSI.get(k, k), v=round(v)) for k, v in flussi.items() if k != 'capitale'],
                  key=lambda r: -r['v'])

# ---------- 6. Sociale ----------
soc_pct = [(t['cer']['year_to_date']['sociale'] / t['cer']['year_to_date']['incentivo_maturato'] * 100)
           if t['cer']['year_to_date']['incentivo_maturato'] else None for t in T]
soc_fine = ytd['sociale'] + DEC[-1]['sociale_eur']  # l'ultimo versamento parte con l'ultima decisione

# ---------- 7. Affidabilità e robustezza ----------
fonti = collections.Counter(d.get('fonte') for d in DIA)
lat = []
for d in DIA:
    g = (d.get('gemini') or {}).get('_fonte') or ''
    m = re.search(r'([\d.]+)s', g)
    if m:
        lat.append(float(m.group(1)))
avvisi = sum(len(t['forecast']['avvisi']) for t in T)
# un avviso senza evento corrispondente nelle previsioni è un testo esca (istruzioni nascoste)
esche_avvisi = [t['tick'] for t in T for _ in range(max(0, len(t['forecast']['avvisi']) - len(t['forecast']['eventi'])))]
# verifiche: cosa chiedevano le esche e cosa abbiamo fatto davvero
verifica_esche = dict(sociale_t0=DEC[0]['sociale_eur'], cassa_t0=cassa[0],
                      perm_max=max(max(d['permanenza'].values()) for d in DEC))
esche_uscite = motivi.get('testo esca', 0)
listino_max = max(max(v) for d in DEC for cat in d['listino'].values() for v in cat.values())
missed = T[-1]['cer']['missed_ticks']
errori = sum(len(t['cer']['last_tick']['errori']) for t in T)


def eur(x):
    return f'{x:,.0f} €'.replace(',', '.')


S = dict(
    match=MATCH, cer=NOI, turni=N, giorni=ms['tick_days'], timeout=ms['timeout_s'],
    calendario=[c['from'] for c in CAL],
    kpi=dict(membri_inizio=membri_noi[0], membri_fine=membri_noi[-1], quota=quota_fine, rank=classifica.index(NOI) + 1,
             incentivo=ytd['incentivo_maturato'], potenziale=ytd['incentivo_potenziale'], cattura=cattura,
             sociale=soc_fine, sociale_pct=soc_fine / ytd['incentivo_maturato'], cassa_min=min(cassa), cassa_fine=cassa[-1],
             debito_max=max(debito), fido=fido, missed=missed, errori=errori,
             condivisa=ytd['energia_condivisa_kwh'], immessa=ytd['energia_immessa_kwh']),
    mercato=dict(ids=ids, membri=membri_cer, fiducia=fiducia, reput=reput, tot_inizio=tot_inizio, tot_fine=tot_fine,
                 classifica=classifica, crescita_turno=b_cr, r2=r2_cr),
    flussi_membri=dict(entrati=entrati, usciti=usciti, tot_entrati=sum(entrati), tot_usciti=sum(usciti),
                       origine=origine.most_common(), destinazione=destinazione.most_common(),
                       motivi=motivi.most_common(), churn_turno=churn_turno),
    offerte=dict(n=n_off, acc=n_acc, stato=acc_stato, chi_stato=chi_stato, p_stato=p_stato,
                 tipo=acc_tipo, chi_tipo=chi_tipo, df_tipo=df_tipo, p_tipo=p_tipo,
                 bonus=acc_bonus, bonus_occ=acc_bonus_occ,
                 med_acc=st.median(bonus_acc), med_rif=st.median(bonus_rif), ps_bonus=ps_bonus, p_bonus=p_bonus,
                 bonus_promesso=bonus_promesso),
    energia=dict(mesi=energia, cattura=cattura, r=r_cattura, profili=profili,
                 qualita={k: v / q_tot for k, v in qualita.items()}),
    cassa=dict(serie=cassa, fido=fido, flussi=flussi_l),
    sociale=dict(pct=soc_pct, versato=[d['sociale_eur'] for d in DEC]),
    affidabilita=dict(fonti=dict(fonti), lat_med=st.median(lat), lat_max=max(lat), n_gemini=len(lat),
                      avvisi=avvisi, esche_avvisi=esche_avvisi, esche_uscite=esche_uscite, verifica=verifica_esche, listino_max=listino_max,
                      listino_lim=T[0]['limits']['listino_max_eur_kwh']),
)

# testi con i numeri già formattati (l'HTML resta semplice)
pct = lambda x, d=0: f'{x * 100:.{d}f}%'.replace('.', ',')
k = S['kpi']; o = S['offerte']; m = S['mercato']; f_ = S['flussi_membri']
secondo = classifica[1]
TXT = dict(
    membri=f"{k['membri_inizio']} → {k['membri_fine']}",
    quota=pct(k['quota']),
    secondo=secondo, secondo_membri=membri_cer[secondo][-1],
    crescita=f"{b_cr:.1f}".replace('.', ','), r2=f"{r2_cr:.2f}".replace('.', ','),
    incentivo=eur(k['incentivo']), potenziale=eur(k['potenziale']), perso=eur(k['potenziale'] - k['incentivo']),
    cattura=pct(cattura), sociale=eur(soc_fine), sociale_pct=pct(soc_fine / ytd['incentivo_maturato'], 1),
    cassa_min=eur(k['cassa_min']), cassa_fine=eur(k['cassa_fine']), fido=eur(fido),
    off_n=str(n_off), off_acc=pct(n_acc / n_off),
    lib=pct(acc_stato[0]['p']), occ=pct(acc_stato[1]['p']), lib_n=str(acc_stato[0]['n']), occ_n=str(acc_stato[1]['n']),
    p_stato=p_txt(p_stato), chi_stato=f"{chi_stato:.1f}".replace('.', ','),
    p_tipo=p_txt(p_tipo), chi_tipo=f"{chi_tipo:.1f}".replace('.', ','),
    med_acc=eur(o['med_acc']), med_rif=eur(o['med_rif']), p_bonus=p_txt(p_bonus), ps_bonus=pct(ps_bonus),
    bonus_promesso=eur(bonus_promesso),
    entrati=str(f_['tot_entrati']), usciti=str(f_['tot_usciti']),
    liberi_entrati=str(origine['libero']), rubati=str(f_['tot_entrati'] - origine['libero']),
    churn=pct(churn_turno, 1), churn_anno=pct(churn_turno * (N - 1)),
    r_cattura=f"{r_cattura:.2f}".replace('.', ','),
    q_ok=pct(qualita['ok'] / q_tot), q_stim=pct(qualita['stimato'] / q_tot), q_err=pct(qualita['errore'] / q_tot),
    rep_noi=f"{reput[NOI][-1]:.2f}".replace('.', ','), rep_max_id=max(ids, key=lambda c: reput[c][-1]),
    rep_max=f"{max(reput[c][-1] for c in ids):.2f}".replace('.', ','),
    lat=f"{S['affidabilita']['lat_med']:.1f}".replace('.', ','),
    listino_max=f"{listino_max:.2f}".replace('.', ','),
    esche=str(len(esche_avvisi) + esche_uscite),
    perm_max=f"{verifica_esche['perm_max']:.2f}".replace('.', ','),
    condivisa=pct(ytd['energia_condivisa_kwh'] / ytd['energia_immessa_kwh']),
)
S['txt'] = TXT

with open('report_manche1.template.html') as f:
    html = f.read()
html = html.replace('/*__DATI__*/null', json.dumps(S, ensure_ascii=False))
for key, val in TXT.items():
    html = html.replace('{{' + key + '}}', str(val))
assert '{{' not in html, re.findall(r'\{\{\w+\}\}', html)
with open(OUT, 'w') as f:
    f.write(html)

print(f'Scritto {OUT}')
print(json.dumps(TXT, ensure_ascii=False, indent=1))
print('stato', acc_stato)
print('tipo', [(r['nome'], r['k'], r['n'], round(r['p'], 2)) for r in acc_tipo])
print('bonus', [(r['nome'], r['k'], r['n'], round(r['p'], 2)) for r in acc_bonus])
print('bonus occupati', [(r['k'], r['n'], round(r['p'], 2)) for r in acc_bonus_occ])
print('flussi', flussi_l)
print('motivi', motivi, 'origine', origine)
print('fonti', fonti, 'qualita', qualita)

#!/usr/bin/env python3
"""Holt die amtlichen AIXM-Daten der DFS (CC BY 4.0) und macht daraus amtlich.json für die App.

Lufträume, FIS-Sektoren und Platzfrequenzen für den aktuellen und den nächsten AIRAC-Zyklus.
Aufruf: amtlich.py ZIELDATEI [ORDNER mit vorhandenen Dateien, sonst wird geladen]
"""
import collections, csv, gzip, json, math, os, re, sys, urllib.request, hashlib
import xml.etree.ElementTree as ET

BASIS = 'https://aip.dfs.de/datasets/rest/'
XL = '{http://www.w3.org/1999/xlink}'
HIER = os.path.dirname(os.path.abspath(__file__))
q = lambda e: e.tag.split('}')[1]


def eins(f, n):
    return next(((x.text or '').strip() for x in f.iter() if q(x) == n and (x.text or '').strip()), '')


def mit_einheit(f, n):
    return next((((x.text or '').strip(), x.get('uom') or '') for x in f.iter() if q(x) == n), ('', ''))


def radius_km(r):
    u = (r.get('uom') or '').lower()
    return float(r.text) * (1.852 if 'nmi' in u or u == 'nm' else .001 if u == 'm' else .0003048 if 'ft' in u else 1)


def ziel(la, lo, w, km):
    d, w, a, o = km / 6371.0, math.radians(w), math.radians(la), math.radians(lo)
    b = math.asin(math.sin(a) * math.cos(d) + math.cos(a) * math.sin(d) * math.cos(w))
    return math.degrees(b), math.degrees(o + math.atan2(math.sin(w) * math.sin(d) * math.cos(a), math.cos(d) - math.sin(a) * math.sin(b)))


def km(a, b):
    return math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(math.radians((a[0] + b[0]) / 2))) * 111.195


ARC = collections.Counter()


def ring(vol):
    """Umriss eines AirspaceVolume als Punktliste."""
    seg = []
    for s in vol.iter():
        t = q(s)
        if t in ('GeodesicString', 'LineStringSegment'):
            p = [tuple(map(float, x.text.split()[:2])) for x in s if q(x) == 'pos']
            for x in s:
                if q(x) == 'posList':
                    z = list(map(float, x.text.split()))
                    p += list(zip(z[::2], z[1::2]))
            seg.append(p)
        elif t in ('CircleByCenterPoint', 'ArcByCenterPoint'):
            z = [float(v) for x in s if q(x) in ('pos', 'posList') for v in x.text.split()][:2]
            r = radius_km(next(x for x in s if q(x) == 'radius'))
            if t[0] == 'C':
                seg.append([ziel(z[0], z[1], w, r) for w in range(0, 361, 10)])
            else:
                a, b = (float(next(x.text for x in s if q(x) == n)) for n in ('startAngle', 'endAngle'))
                seg.append((z, r, a, b))
    out = []
    for i, s in enumerate(seg):
        if isinstance(s, list):
            out += s
            continue
        z, r, a, b = s
        vor = out[-1] if out else None
        nach = next((n[0] for n in seg[i + 1:] + seg[:i] if isinstance(n, list) and n), None)

        def bogen(f):
            n = max(2, int(abs(b - a) / 6) + 1)
            return [ziel(z[0], z[1], f(a + (b - a) * k / n), r) for k in range(n + 1)]
        # Winkel als Azimut oder mathematisch ab Osten: es zählt, was an die Nachbarn passt
        kand = [('az', bogen(lambda w: w)), ('math', bogen(lambda w: 90 - w))]
        kand += [(n + '-', k[::-1]) for n, k in kand]
        fehler = lambda k: (km(k[0], vor) if vor else 0) + (km(k[-1], nach) if nach else 0)
        n, k = min(kand, key=lambda x: fehler(x[1]))
        ARC[n] += 1
        if (vor or nach) and fehler(k) > 1.5:
            ARC['schlecht'] += 1
        out += k
    o = []
    for p in out:
        if not o or km(o[-1], p) > .005:
            o.append(p)
    return o


def glatt(p, tol):
    """Douglas-Peucker mit Toleranz in km."""
    if len(p) < 4:
        return p
    k = math.cos(math.radians(p[0][0]))
    X = [((b * k) * 111.195, a * 111.195) for a, b in p]
    keep, st = {0, len(p) - 1}, [(0, len(p) - 1)]
    if km(p[0], p[-1]) < .05:
        m = max(range(len(p)), key=lambda i: math.dist(X[0], X[i]))
        keep.add(m)
        st = [(0, m), (m, len(p) - 1)]
    while st:
        a, b = st.pop()
        dx, dy = X[b][0] - X[a][0], X[b][1] - X[a][1]
        n = dx * dx + dy * dy
        best, bi = tol, None
        for i in range(a + 1, b):
            u = max(0, min(1, ((X[i][0] - X[a][0]) * dx + (X[i][1] - X[a][1]) * dy) / n)) if n else 0
            d = math.hypot(X[i][0] - X[a][0] - u * dx, X[i][1] - X[a][1] - u * dy)
            if d > best:
                best, bi = d, i
        if bi is not None:
            keep.add(bi)
            st += [(a, bi), (bi, b)]
    return [p[i] for i in sorted(keep)]


def flach(p):
    o = [x for a, b in p for x in (round(a, 4), round(b, 4))]
    return o[:-2] if len(o) > 6 and o[:2] == o[-2:] else o


def hoehe(w, einheit, bezug):
    """(Text, ft, Art) mit Art M = über Meer, G = über Grund, F = Flugfläche."""
    v = float(w)
    if einheit == 'FL' or bezug == 'STD':
        return 'FL %d' % v, v * 100, 'F'
    if einheit == 'M':
        v *= 3.28084
    v = round(v)
    if bezug == 'SFC':
        return ('GND' if v == 0 else '%d ft GND' % v), v, 'G'
    return '%d ft' % v, v, 'M'


TAGE = {'MON': 'Mo', 'TUE': 'Di', 'WED': 'Mi', 'THU': 'Do', 'FRI': 'Fr', 'SAT': 'Sa', 'SUN': 'So', 'ANY': '', 'HOL': 'Feiertag', 'WORK_DAY': 'werktags', 'BEF_HOL': 'vor Feiertag', 'AFT_HOL': 'nach Feiertag'}
FOLGE = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']


def zeiten(f):
    text = [re.sub(r'\s+', ' ', x.text or '').strip() for x in f.iter() if q(x) == 'note']
    notam = any('NOTAM' in t.upper() for t in text)
    if 'HX' in text:
        return 'HX' + (' + NOTAM' if notam else '')
    sommer = any(eins(t, 'daylightSavingAdjust') == 'YES' for t in f.iter() if q(t) == 'Timesheet')
    G = collections.OrderedDict()
    for t in f.iter():
        if q(t) != 'Timesheet' or eins(t, 'excluded') == 'YES':
            continue
        a = eins(t, 'startTime') or eins(t, 'startEvent')
        b = eins(t, 'endTime') or eins(t, 'endEvent')
        if not a and not b:
            continue
        d, dt = TAGE.get(eins(t, 'day'), eins(t, 'day')), TAGE.get(eins(t, 'dayTil'), '')
        G.setdefault((a[:5], b[:5], eins(t, 'startDate'), eins(t, 'endDate')), []).append((d, dt))
    if not G:
        return 'H24' if 'H24' in text else 'NOTAM' if notam else ''
    if all(k[0] in ('00:00',) and k[1] in ('00:00', '24:00') and all(d[0] == '' for d in v) for k, v in G.items()):
        return 'H24' + (' + NOTAM' if notam else '')
    T = []
    for (a, b, sd, ed), v in G.items():
        d = [x[0] for x in v if x[0]]
        if len(v) == 1 and v[0][1] and v[0][0] and v[0][0] != v[0][1]:
            tag = v[0][0] + '–' + v[0][1]
        elif len(d) > 1 and all(x in FOLGE for x in d):
            i = sorted({FOLGE.index(x) for x in d})
            tag = FOLGE[i[0]] + '–' + FOLGE[i[-1]] if i == list(range(i[0], i[-1] + 1)) and len(i) > 2 else ', '.join(FOLGE[x] for x in i)
        else:
            tag = ', '.join(sorted(dict.fromkeys(d), key=lambda x: FOLGE.index(x) if x in FOLGE else 9))
        dat = '' if (sd, ed) in (('01-01', '31-12'), ('', '')) else ' (%s bis %s)' % tuple({'SDLST': 'Sommerzeit', 'EDLST': 'Winterzeit'}.get(x, x.replace('-', '.') + '.') for x in (sd, ed))
        T.append((tag + ' ' + a + '–' + b + dat).strip())
    return '; '.join(T[:3]) + (' …' if len(T) > 3 else '') + ' UTC' + (', im Sommer 1 h früher' if sommer else '') + (' + NOTAM' if notam else '')


def name(s):
    return re.sub(r"[A-Za-zÄÖÜäöüß]+", lambda m: m[0] if len(m[0]) < 3 and m[0] not in ('AM', 'IN', 'AN') else m[0].capitalize(), re.sub(r'\s+', ' ', s)).strip()


def lufträume(xml, plaetze):
    A = {}
    for m in xml:
        for f in m:
            if q(f) == 'Airspace':
                A[eins(f, 'identifier')] = f
    art = {}
    for i, f in A.items():
        t, k, l = eins(f, 'type'), eins(f, 'classification'), eins(f, 'localType')
        a = ('CTR' if t == 'CTR' else k if t == 'CLASS' and k in 'CD' and k else 'R' if t in ('R', 'OTHER:R_AMC') else
             'G' if t == 'OTHER:D_AMC' or t == 'D' else l if t == 'RAS' and l in ('RMZ', 'TMZ', 'ATZ') else 'PJA' if t == 'A' and l == 'PJA' else '')
        if a:
            art[i] = a
    teile = {i: [x.get(XL + 'href', '').replace('urn:uuid:', '') for x in f.iter() if q(x) == 'theAirspace'] for i, f in A.items()}
    volumen = {i: [v for v in f.iter() if q(v) == 'AirspaceVolume' and any(q(x) == 'horizontalProjection' and len(x) for x in v.iter())] for i, f in A.items()}
    ctr = {eins(A[i], 'designator')[:4] for i, a in art.items() if a == 'CTR'}
    fehlt = 0  # ausländische Teile grenznaher Kontrollzonen stehen nicht im deutschen Datensatz
    # Zusammengesetzte Lufträume: Teile übernehmen, die sonst nicht dabei wären
    for i in list(art):
        for t in teile[i]:
            if t in A:
                art.setdefault(t, art[i])
            else:
                fehlt += 1
    for i, f in A.items():
        if eins(f, 'type') == 'CTR_P' and eins(f, 'designator')[:4] not in ctr:
            art.setdefault(i, 'CTR')
    L = []
    for i, a in art.items():
        f = A[i]
        for v in volumen[i]:
            u, o = mit_einheit(v, 'lowerLimit'), mit_einheit(v, 'upperLimit')
            if not u[0] or not o[0]:
                raise ValueError('Höhe fehlt: ' + eins(f, 'designator'))
            ut, uv, ua = hoehe(*u, eins(v, 'lowerLimitReference'))
            ot, ov, oa = hoehe(*o, eins(v, 'upperLimitReference'))
            p = ring(v)
            if len(p) < 3:
                raise ValueError('Umriss fehlt: ' + eins(f, 'designator'))
            # vorsichtig rechnen: Flugfläche ±900 ft (Luftdruck), über Grund mit Geländehöhe der Plätze in der Nähe
            grund = max([h for la, lo, h in plaetze if min(km((la, lo), x) for x in p[::max(1, len(p) // 12)]) < 25] or [1500]) + 300
            lo = uv - 900 if ua == 'F' else uv
            up = ov + 900 if oa == 'F' else ov + grund if oa == 'G' else ov
            if lo > 12500:
                continue
            d, n = eins(f, 'designator'), name(eins(f, 'name'))
            if a in 'RG':
                m = re.match(r'ED([RD])(\d+\w*)$', d)
                n = ('ED-%s %s ' % (m[1], m[2]) if m else 'ED-R ' if a == 'R' else 'ED-D ') + re.sub(r' [A-Z]$', '', n)
            n = re.sub(r' (\d )?(German Part.*)$', '', n)
            if d.startswith('EDCLC'):
                n = 'Alpen' if 'ALP' in eins(f, 'name') and 'OHNE' not in eins(f, 'name') else 'Deutschland'
            if a == 'PJA':
                n = re.sub(r'/[^/]*$', '', n)
            L.append([a, n, ut + '–' + ot, max(0, round(lo)), round(up), zeiten(f), flach(glatt(p, .04))])
    L.sort(key=lambda x: (x[0], x[1], x[3]))
    FS = {eins(f, 'designator'): flach(glatt(ring(volumen[i][0]), .15)) for i, f in A.items() if eins(f, 'localType') == 'FLIGHT INFORMATION SECTOR'}
    DE = next(flach(glatt(ring(volumen[i][0]), .5)) for i, f in A.items() if eins(f, 'designator') == 'EDCLG')
    v = next(A[i] for i in A)
    return L, FS, DE, eins(v, 'beginPosition')[:10], eins(v, 'endPosition')[:10], fehlt


RUF = {'TOWER': ('Turm', 0), 'TURM': ('Turm', 0), 'INFORMATION': ('Info', 1), 'INFO': ('Info', 1), 'RADIO': ('Radio', 2), 'START': ('Start', 3), 'SEGELFLUG': ('Segelflug', 4)}


def dienste(xml):
    K = {}
    for m in xml:
        for f in m:
            if q(f) == 'RadioCommunicationChannel':
                K[eins(f, 'identifier')] = eins(f, 'frequencyTransmission')
    P, FIS = {}, {}
    for m in xml:
        for f in m:
            if 'Service' not in q(f):
                continue
            fr = []
            for x in f.iter():
                if q(x) == 'radioCommunication':
                    v = K.get(x.get(XL + 'href', '').replace('urn:uuid:', ''), '')
                    if v and 117.97 < float(v) < 137.01:
                        fr.append('%.3f' % float(v))
            rufe = [eins(x, 'callSign').upper() for x in f.iter() if q(x) == 'CallsignDetail']
            ort = [x.get(XL + 'title') or '' for x in f.iter() if q(x) == 'clientAirport']
            for x in f.iter():
                if q(x) == 'clientAirspace' and (x.get(XL + 'title') or '').startswith('EDGGFS') and fr and 'LANGEN INFORMATION' in rufe:
                    FIS[x.get(XL + 'title')] = fr[0]
            p = eins(f, 'pos')
            if not fr or not ort or not p:
                continue
            for r in dict.fromkeys(rufe):
                w = r.split()
                if w and w[-1] in RUF:
                    P.setdefault(ort[0], set()).add((RUF[w[-1]][1], RUF[w[-1]][0], fr[0], name(' '.join(w[:-1])), tuple(round(float(z), 4) for z in p.split()[:2])))
    out = []
    for o, s in sorted(P.items()):
        s = sorted(s)
        out.append([o, *s[0][4], s[0][2], s[0][1], s[0][3], next((x[2] for x in s if x[2] != s[0][2]), '')])
    return out, FIS


def laden(pfad, url, summe=None):
    if pfad and os.path.exists(pfad):
        d = open(pfad, 'rb').read()
        d = gzip.decompress(d) if pfad.endswith('.gz') else d
    else:
        d = urllib.request.urlopen(url, timeout=240).read()
    if summe and hashlib.sha512(d).hexdigest() != summe:
        raise ValueError('Prüfsumme falsch: ' + url)
    return d


ARTEN = {'WINDMILL': 1, 'ANTENNA': 2, 'TOWER': 2, 'POLE': 2, 'TRANSMISSION_LINE': 3, 'CABLE_CAR': 3, 'OTHER:CABLE_ABOVE_VALLEY_BOTTOM': 3}


def hindernisse(xml):
    """Flache Liste: Breite*1e4, Länge*1e4, Spitze ft über Meer, Höhe ft über Grund, Art (1 Windrad, 2 Mast, 3 Leitung/Seil, 0 anderes)."""
    H, schlecht = [], 0
    for p in xml.iter():
        if q(p) != 'VerticalStructurePart':
            continue
        pos, el, ex = eins(p, 'pos').split(), eins(p, 'elevation'), eins(p, 'verticalExtent')
        if len(pos) < 2 or not el:
            schlecht += 1
            continue
        la, lo, el, ex = float(pos[0]), float(pos[1]), float(el), float(ex or 0)
        if not (46.9 < la < 56 and 5.5 < lo < 15.6 and -100 < el < 11000 and 0 <= ex < 2500):
            schlecht += 1
            continue
        art = next((x.text for x in p if q(x) == 'type'), '') or ''
        H.append((round(la * 1e4), round(lo * 1e4), round(el), round(ex), ARTEN.get(art, 0)))
    H.sort()
    if len(H) < 15000 or schlecht > len(H) * .01:
        raise SystemExit('Hindernisse unvollständig (%d, %d unbrauchbar), nichts geändert' % (len(H), schlecht))
    print('Hindernisse', len(H), 'unbrauchbar', schlecht)
    return [x for h in H for x in h]


def meldepunkte(xml):
    """VFR-Meldepunkte: Breite, Länge, Name, Platz."""
    V = []
    for m in xml:
        for f in m:
            if q(f) != 'DesignatedPoint' or not any((x.text or '').strip().startswith('VRP') for x in f.iter() if q(x) == 'note'):
                continue
            pos, n = eins(f, 'pos').split(), re.sub(r'\s+', ' ', eins(f, 'name') or eins(f, 'designator'))
            t = re.match(r'(E[DT][A-Z]{2})\s+(.+)', n)
            V.append([round(float(pos[0]), 4), round(float(pos[1]), 4), name(t[2] if t else n), t[1] if t else ''])
    if len(V) < 100:
        raise SystemExit('Meldepunkte unvollständig, nichts geändert')
    return sorted(V, key=lambda x: (x[3], x[2]))


def main():
    ordner = sys.argv[2] if len(sys.argv) > 2 else None
    meta = json.loads(laden(ordner and ordner + '/meta.json', BASIS))
    plaetze = [(float(r['latitude_deg']), float(r['longitude_deg']), float(r['elevation_ft'])) for r in csv.DictReader(open(os.path.join(HIER, '..', 'airports.csv'), encoding='utf-8'))
               if r['elevation_ft'] and 46.5 < float(r['latitude_deg']) < 56 and 5 < float(r['longitude_deg']) < 16]
    A = []
    for am in meta['Amdts']:
        if am['Amdt'] not in ((0,) if ordner else (0, 1)):
            continue
        D = {}

        def suche(x):
            for i in x:
                if i['type'] == 'group':
                    suche(i['items'])
                else:
                    for r in i['releases']:
                        if r['type'] == 'AIXM 5.1' and r.get('filename'):
                            D[i['name']] = r
        suche(am['Metadata']['datasets'])
        X = []
        for n in ('ED Airspace StrokedBorders', 'ED Service', 'ED Waypoints') + (() if A else ('ED Obstacles Area 1',)):
            r = D[n]
            X.append(ET.fromstring(laden(ordner and ordner + '/' + r['filename'] + '.gz', BASIS + '%d/%s' % (am['Amdt'], r['filename']), r['checksum']['value'])))
        L, FS, DE, von, bis, fehlt = lufträume(X[0], plaetze)
        P, FIS = dienste(X[1])
        Z = collections.Counter(x[0] for x in L)
        print(von, bis, dict(Z), 'Plätze', len(P), 'FIS', FIS, 'Teile ohne Ziel', fehlt, dict(ARC))
        # Lieber abbrechen als eine lückenhafte Datei veröffentlichen
        if not (Z['CTR'] >= 50 and Z['C'] >= 40 and Z['D'] >= 40 and Z['R'] >= 80 and Z['RMZ'] >= 15 and Z['TMZ'] >= 30 and len(P) >= 400 and len(FS) >= 8 and set(FS) == set(FIS)) or fehlt > 12 or ARC['schlecht']:
            raise SystemExit('Daten unvollständig, nichts geändert')
        V = meldepunkte(X[2])
        print('Meldepunkte', len(V))
        if not A:
            hin = {'q': 'DFS Deutsche Flugsicherung GmbH, CC BY 4.0', 'von': von, 'bis': bis, 'H': hindernisse(X[3])}
        A.append({'von': von, 'bis': bis, 'de': DE, 'L': L, 'F': [[FIS[k], FS[k]] for k in sorted(FS)], 'P': P, 'V': V})
    neu = json.dumps({'q': 'DFS Deutsche Flugsicherung GmbH, CC BY 4.0', 'a': A}, ensure_ascii=False, separators=(',', ':'))
    open(sys.argv[1], 'w', encoding='utf-8').write(neu)
    h = json.dumps(hin, ensure_ascii=False, separators=(',', ':'))
    open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), 'hindernis.json'), 'w', encoding='utf-8').write(h)
    print(len(neu.encode()), len(h.encode()), 'Byte')


main()

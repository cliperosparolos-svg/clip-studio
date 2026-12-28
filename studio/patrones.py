"""Análisis de patrones: qué se distingue del azar en las vistas de este nicho y qué no.

Las vistas tienen dos trampas: unos pocos videos se llevan casi todo (el promedio engaña) y cada cuenta y cada época
tienen su propio nivel. Por eso aquí todo se mide sobre el logaritmo de las vistas contra los videos vecinos de la misma
cuenta (`z`), y se prueba barajando dentro de cada cuenta:

1. Factores: diferencia de medias de z, 3.000 barajadas dentro de cada cuenta y corrección de Benjamini-Hochberg, porque
   al mirar 40 cosas a la vez dos o tres "salen" por pura suerte.
2. Ritmo: ¿subir más al día baja las vistas de cada video? (Spearman por cuenta, combinado con Stouffer).
3. Racha: ¿un video que pega empuja a los siguientes? (autocorrelación y ventana de 24 h contra barajadas).
4. Cambio de nivel de nuestra cuenta: CUSUM con barajadas.
5. Vida del video: a qué edad ya llegó la mayoría de las vistas.
6. Probabilidad de pegar: intervalo de Jeffreys. La simulación del mes la hace la página con las vistas reales.

Escribe docs/patrones.json, que lee docs/analisis.html.   python -m studio.patrones
"""
import collections, csv, datetime as dt, json, math, os, re

import numpy as np
from scipy import stats

from .aprender import BOG, DURS, GENERICO, fila, leer_registros, limpio, tramo, unir
from .metrics import DATA, NOW, ROOT, cfg

rng = np.random.default_rng(11); B = 3000
MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
VACIAS = set("para pero como cuando este esta esto todo toda todos porque quien donde desde hasta sobre entre tiene hace dice dijo solo cada muy mas más que los las una uno del con por sin sus les nos ese esa eso fue ser hay the and".split())


def cargar():
    v = [fila(r["cuenta"], {"id": r["id"], "views": int(r["vistas"]), "shares": int(r["compartidos"] or 0), "ts": int(r["ts"]), "duration": float(r["dur"]), "title": r["texto"]}) for r in csv.DictReader(open(os.path.join(DATA, "estudio.csv"), encoding="utf-8"))]
    ahora = NOW.timestamp(); por = collections.defaultdict(list)
    for r in v:
        if 2 * 86400 < ahora - r["ts"] < 200 * 86400: por[r["cuenta"]].append(r)
    por = {c: sorted(L, key=lambda r: r["ts"]) for c, L in por.items() if len(L) >= 30}
    for L in por.values():
        y = np.log([r["vistas"] + 1 for r in L]); n = len(L)
        for i, r in enumerate(L):
            r["y"] = float(y[i]); r["z"] = float(y[i] - np.median([y[j] for j in range(max(0, i - 15), min(n, i + 16)) if j != i]))
            r["dia"] = sum(0 <= r["ts"] - q["ts"] < 86400 for q in L[max(0, i - 120):i]); r["antes"] = (r["ts"] - L[i - 1]["ts"]) / 3600 if i else None
        m = np.mean([r["z"] for r in L])
        for r in L: r["z"] -= m
    return por


def rasgos(r):
    """Lo que se puede decidir antes de publicar."""
    p = dt.datetime.fromtimestamp(r["ts"], BOG); t = limpio(r["texto"]); n = len(re.findall(r"#\w+", r["texto"])); h = p.hour
    out = [("Duración", tramo(r["dur"], DURS)), ("Día", "fin de semana" if p.weekday() >= 5 else "entre semana"), ("Título", r["titulo"]),
           ("Hora", next(q for a, b, q in ((0, 6, "12 a 6 a. m."), (6, 12, "6 a. m. a 12 m."), (12, 15, "12 a 3 p. m."), (15, 18, "3 a 6 p. m."), (18, 21, "6 a 9 p. m."), (21, 24, "9 p. m. a 12")) if a <= h < b)),
           ("Hashtags", "ninguno" if not n else "1 a 3" if n < 4 else "4 a 6" if n < 7 else "7 o más")]
    if r["antes"] is not None: out.append(("Separación", "menos de 15 min del anterior" if r["antes"] < .25 else "15 min a 1 h" if r["antes"] < 1 else "1 a 4 h" if r["antes"] < 4 else "más de 4 h"))
    if "?" in t or "¿" in t: out.append(("Título", "con pregunta"))
    if t and len(t) > 8 and t.upper() == t and re.search(r"[A-Z]", t): out.append(("Título", "todo en mayúsculas"))
    if re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", r["texto"]): out.append(("Título", "con emoji"))
    out += [("Persona o tema", "#" + x) for x in r["tags"] if not GENERICO.search(x)]
    out += [("Palabra", w) for w in {w for w in re.findall(r"[a-záéíóúñ]{4,}", t.lower())} - VACIAS if not GENERICO.search(w)]
    return set(out)


def bh(p):
    o = np.argsort(p); q = np.empty(len(p)); m = 1.0
    for k in range(len(p) - 1, -1, -1): m = min(m, p[o[k]] * len(p) / (k + 1)); q[o[k]] = m
    return q


def factores(por, propia):
    F = [r for L in por.values() for r in L]; z = np.array([r["z"] for r in F]); cu = np.array([r["cuenta"] for r in F]); R = [rasgos(r) for r in F]
    cuenta = collections.Counter(x for s in R for x in s); claves = [k for k, n in cuenta.items() if n >= (25 if k[0] in ("Palabra", "Persona o tema") else 15) and n <= len(F) * .93]
    X = np.array([[k in s for k in claves] for s in R], float); n1 = X.sum(0); n0 = len(F) - n1
    grupos = [np.where(cu == c)[0] for c in por]
    # cada factor contra el resto DE SU MISMA CUENTA: así una cuenta grande no se disfraza de "buena duración"
    C = np.zeros_like(X); peso = np.zeros((len(grupos), len(claves)))
    for g, i in enumerate(grupos):
        a = X[i].sum(0); b = len(i) - a; ok = (a >= 4) & (b >= 4); w = np.where(ok, a * b / len(i), 0); peso[g] = w
        C[i] = np.where(ok, w * (X[i] / np.maximum(a, 1) - (1 - X[i]) / np.maximum(b, 1)), 0)
    C /= np.maximum(peso.sum(0), 1e-9); d = z @ C
    nul = np.empty((B, len(claves)))
    for b in range(B):
        zz = z.copy()
        for i in grupos: zz[i] = z[rng.permutation(i)]
        nul[b] = zz @ C
    p = (1 + (np.abs(nul) >= np.abs(d) - 1e-12).sum(0)) / (B + 1); q = bh(p); se = nul.std(0)
    out = []
    for j, (g, v) in enumerate(claves):
        if not peso[:, j].sum(): continue
        signos = [np.sign(z[i][X[i, j] > 0].mean() - z[i][X[i, j] == 0].mean()) for k, i in enumerate(grupos) if peso[k, j] > 0]
        firme = sum(x == np.sign(d[j]) for x in signos) >= 2 / 3 * len(signos)  # además debe repetirse en la mayoría de las cuentas donde se vio
        mia = [r["z"] for r, s in zip(F, R) if r["cuenta"] == propia and (g, v) in s]
        out.append({"grupo": g, "valor": v, "x": round(math.exp(d[j]), 2), "lo": round(math.exp(d[j] - 1.645 * se[j]), 2), "hi": round(math.exp(d[j] + 1.645 * se[j]), 2), "n": int(n1[j]), "p": round(float(p[j]), 4), "q": round(float(q[j]), 4),
                    "cuentas": len(signos), "iguales": int(sum(x == np.sign(d[j]) for x in signos)), "mios": len(mia),
                    "veredicto": "comprobado" if q[j] < .05 and firme else "indicio" if q[j] < .2 else "azar"})
    return sorted(out, key=lambda f: (f["q"], -abs(math.log(f["x"])))), len(F)


def stouffer(rs):
    """Combina correlaciones de varias cuentas (Fisher z) en una sola, con su p."""
    w = np.array([n - 3 for _, n in rs], float); f = np.array([math.atanh(max(-.99, min(.99, r))) for r, _ in rs]); m = (w * f).sum() / w.sum(); return round(math.tanh(m), 3), round(float(2 * stats.norm.sf(abs(m) * math.sqrt(w.sum()))), 4)


def ritmo(por):
    cu, rs = [], []
    for c, L in por.items():
        a = np.array([r["dia"] for r in L]); z = np.array([r["z"] for r in L]); dias = max(1, (L[-1]["ts"] - L[0]["ts"]) / 86400)
        s = stats.spearmanr(a, z).statistic if a.std() > 0 else 0; rs.append((s, len(L)))
        cu.append({"cuenta": c, "videos": len(L), "por_dia": round(len(L) / dias, 1), "max_dia": int(a.max()) + 1, "rho": round(float(s), 3), "mediana": int(np.median([r["vistas"] for r in L])), "pega": round(float(np.mean([r["vistas"] >= 15000 for r in L])), 3)})
    r, p = stouffer(rs); F = [r for L in por.values() for r in L]; tr = []
    for a, b, q in ((0, 2, "1 a 2"), (2, 5, "3 a 5"), (5, 10, "6 a 10"), (10, 20, "11 a 20"), (20, 40, "21 a 40"), (40, 999, "más de 40")):
        z = np.array([f["z"] for f in F if a <= f["dia"] < b])
        if len(z) >= 15: e = z.std() / math.sqrt(len(z)); tr.append({"tramo": q, "n": len(z), "x": round(math.exp(z.mean()), 2), "lo": round(math.exp(z.mean() - 1.645 * e), 2), "hi": round(math.exp(z.mean() + 1.645 * e), 2)})
    return {"rho": r, "p": p, "cuentas": sorted(cu, key=lambda c: -c["por_dia"]), "tramos": tr}


def racha(por):
    rs, cu = [], []; obs = []; nul = np.zeros(1000); nn = 0
    for c, L in por.items():
        z = np.array([r["z"] for r in L]); a = float(np.corrcoef(z[:-1], z[1:])[0, 1]); ps = np.array([np.corrcoef(*(lambda q: (q[:-1], q[1:]))(rng.permutation(z)))[0, 1] for _ in range(1000)])
        rs.append((a - ps.mean(), len(L))); cu.append({"cuenta": c, "r": round(a, 3), "p": round(float((1 + (ps >= a).sum()) / 1001), 4), "n": len(L)})
        t = np.array([r["ts"] for r in L]); u = np.quantile(z, .9); pares = [(i, j) for i in range(len(L)) for j in range(i + 1, min(len(L), i + 6)) if t[j] - t[i] < 86400]
        if pares:
            I, J = np.array(pares).T; f = lambda y: y[J][y[I] >= np.quantile(y, .9)]
            o = f(z); obs.append((o.sum(), len(o)))
            for b in range(1000): q = f(rng.permutation(z)); nul[b] += q.sum() * len(o) / max(1, len(q))
            nn += len(o)
    r, p = stouffer(rs); m = sum(o for o, _ in obs) / max(1, nn)
    return {"r": r, "p": p, "cuentas": cu, "despues": {"x": round(math.exp(m), 2), "p": round(float((1 + (nul / max(1, nn) >= m).sum()) / 1001), 4), "n": nn}}


def cambio(L):
    """¿Nuestra cuenta cambió de nivel en algún momento? El punto que más separa el antes del después, contra barajadas."""
    y = np.array([r["y"] for r in L]); n = len(y)
    if n < 40: return None
    k = np.arange(10, n - 10)
    def f(v): s = np.cumsum(v)[k - 1]; return np.abs(s / k - (v.sum() - s) / (n - k)) * np.sqrt(k * (n - k) / n)
    o = f(y); j = int(k[o.argmax()]); p = (1 + sum(f(rng.permutation(y)).max() >= o.max() for _ in range(2000))) / 2001; v = np.array([r["vistas"] for r in L])
    return {"p": round(p, 4), "fecha": f"{dt.datetime.fromtimestamp(L[j]['ts'], BOG):%Y-%m-%d}", "antes": int(np.median(v[:j])), "despues": int(np.median(v[j:])), "n_antes": j, "n_despues": n - j}


def vida():
    """Curva típica: con qué velocidad crecen las vistas según la edad del video (lecturas repetidas del mismo video)."""
    obs = collections.defaultdict(dict)
    def leer(ruta, fecha, idv, vistas, pub):
        if not os.path.exists(ruta): return
        for r in csv.DictReader(open(ruta, encoding="utf-8")):
            try:
                t = dt.datetime.fromisoformat(r[fecha]); t = (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp(); a = (t - float(r[pub])) / 3600
                if a > .5: obs[r[idv]][a] = float(r[vistas])
            except (ValueError, KeyError): pass
    leer(os.path.join(DATA, "metrics", "snapshots.csv"), "fecha", "video", "vistas", "publicado")
    B_ = [1, 6, 12, 24, 48, 96, 168, 336]; tasa = {i: [] for i in range(len(B_) - 1)}
    for s in obs.values():
        e = sorted(s)
        for a, b in zip(e, e[1:]):
            if s[a] < 20 or s[b] < s[a] * .98 or b / a < 1.05: continue
            for i in tasa:
                if B_[i] <= math.sqrt(a * b) < B_[i + 1]: tasa[i].append(math.log(max(1, s[b] / s[a])) / math.log(b / a))
    if sum(len(v) for v in tasa.values()) < 40: return None
    cur, acu = {168: 1.0}, 0
    for i in range(B_.index(168) - 1, -1, -1):
        if len(tasa[i]) < 5: break
        acu += float(np.median(tasa[i])) * math.log(B_[i + 1] / B_[i]); cur[B_[i]] = round(math.exp(-acu), 3)
    return {"curva": [{"h": h, "f": cur[h]} for h in sorted(cur)], "lecturas": sum(len(v) for v in tasa.values()), "videos": len(obs)}


def retencion():
    """Videos publicados con Buffer: qué parte del video ve la gente y si eso acompaña a las vistas."""
    ruta = os.path.join(DATA, "buffer.csv"); L = []
    if os.path.exists(ruta):
        for r in csv.DictReader(open(ruta, encoding="utf-8")):
            try: L.append({"dur": float(r["dur"]), "s": float(r["promedio_s"]), "v": float(r["vistas"]), "titular": r.get("titular", "")[:60], "plantilla": r.get("plantilla", "")})
            except (TypeError, ValueError, KeyError): pass
    L = [r for r in L if r["dur"] > 0 and r["v"] >= 50]
    if len(L) < 15: return {"n": len(L), "faltan": 15 - len(L)}
    a = [r["s"] / r["dur"] for r in L]; s = stats.spearmanr(a, [math.log(r["v"]) for r in L]); return {"n": len(L), "faltan": 0, "mediana": round(float(np.median(a)), 2), "rho": round(float(s.statistic), 2), "p": round(float(s.pvalue), 4), "videos": [{**r, "parte": round(x, 2)} for r, x in zip(L, a)]}


def pares_exactos(mios):
    """Lo programado desde el editor ya trae el número del video: no hay que adivinar cuál es."""
    ruta = os.path.join(DATA, "buffer.csv"); por = {r["id"]: r for r in mios}
    return [(r, por[r["video"]]) for r in csv.DictReader(open(ruta, encoding="utf-8")) if r.get("plantilla") and r.get("video") in por] if os.path.exists(ruta) else []


def plantillas(pares):
    """Comparación de plantillas con lo publicado. Mientras haya pocos clips lo honesto es decir cuántos faltan."""
    g = collections.defaultdict(list);
    for r, v in pares:
        if NOW.timestamp() - v["ts"] > 2 * 86400: g[r["plantilla"]].append(math.log(v["vistas"] + 1))
    todo = [x for q in g.values() for x in q]
    if not todo: return {"clips": 0, "filas": [], "faltan": 49}
    m, s2 = float(np.mean(todo)), 1.21 ** 2; t2 = .35 ** 2  # encogimiento: las plantillas no suelen separarse más de ×2
    f = [{"plantilla": k, "n": len(q), "x": round(math.exp(t2 / (t2 + s2 / len(q)) * (np.mean(q) - m)), 2), "mediana": int(np.median(np.exp(q)))} for k, q in g.items()]
    return {"clips": len(todo), "filas": sorted(f, key=lambda r: -r["x"]), "faltan": max(0, 49 - min(len(q) for q in g.values()))}


def conclusiones(o):
    """Frases para actuar. Solo se recomienda lo que pasó la prueba; lo demás se dice como lo que es."""
    c = []; m = o["mia"]; f = o["factores"]; si = [x for x in f if x["veredicto"] == "comprobado"]
    r = o["ritmo"]; mx = r["cuentas"][0]
    if r["p"] < .05 and r["rho"] < 0: c.append({"tono": "cuidado", "t": "Subir más al día sí baja las vistas de cada video", "d": f"Relación de {r['rho']} (p {r['p']}). Conviene espaciar."})
    else: c.append({"tono": "si", "t": "Puede subir muchos videos al día sin castigo", "d": f"En {len(r['cuentas'])} cuentas del nicho, tener más videos el mismo día no bajó las vistas de cada uno (relación {r['rho']:+.2f}). La que más sube, @{mx['cuenta']}, publica {mx['por_dia']:.0f} al día."})
    c.append({"tono": "dato", "t": f"1 de cada {round(1 / m['pega'])} videos suyos pasa de 15 mil vistas" if m["pega"] else "Todavía ningún video suyo pasó de 15 mil vistas", "d": f"{m['pegaron']} de {m['videos']}. El valor real está entre {m['pega_lo'] * 100:.0f} % y {m['pega_hi'] * 100:.0f} %. El 10 % de sus videos trae el {m['top10'] * 100:.0f} % de las vistas: es un juego de cantidad de intentos buenos."})
    for x in si[:4]:
        nom = {"Duración": "Videos de", "Hora": "Publicar de", "Día": "Publicar en", "Persona o tema": "Con", "Palabra": "Con la palabra", "Título": "Título", "Hashtags": "Hashtags:", "Separación": "Subir"}[x["grupo"]]
        c.append({"tono": "probar" if x["x"] > 1 else "cuidado", "t": f"{nom} {x['valor']}: ×{x['x']} vistas", "d": f"{x['n']} videos; se repite en {x['iguales']} de {x['cuentas']} cuentas. Probable entre ×{x['lo']} y ×{x['hi']}."})
    h = [x for x in f if x["grupo"] == "Hora"]
    if h and all(x["veredicto"] == "azar" for x in h): c.append({"tono": "no", "t": "La hora de publicar no muestra diferencia", "d": "Ninguna franja se separa del azar. No vale la pena desvelarse por la hora «perfecta»."})
    a = o["racha"]["despues"]
    if a["p"] < .05: c.append({"tono": "si", "t": f"Cuando un video pega, suba más ese mismo día (×{a['x']})", "d": f"Los videos publicados en las 24 horas siguientes rinden más que lo normal de su cuenta ({a['n']} casos, p {a['p']}). Puede ser el algoritmo o que el tema está caliente."})
    w = o["vida"]; w24 = next((q["f"] for q in (w or {}).get("curva", []) if q["h"] == 24), None)
    if w24: c.append({"tono": "dato", "t": f"A las 24 horas ya llegó el {w24 * 100:.0f} % de las vistas", "d": "Si un video no despegó el primer día, lo normal es que ya no despegue. No lo espere: suba el siguiente."})
    k = o["cambio"]
    if k and k["p"] < .05: c.append({"tono": "si" if k["despues"] > k["antes"] else "cuidado", "t": f"Su cuenta cambió de nivel el {int(k['fecha'][8:])} de {MESES[int(k['fecha'][5:7]) - 1]}", "d": f"Mediana de {k['antes']:,} vistas antes y {k['despues']:,} después.".replace(",", ".")})
    for q in c:  # decimales con coma, como se escribe en Colombia
        for z in ("t", "d"): q[z] = re.sub(r"(?<=\d)\.(?=\d{1,2}(?!\d))|(?<=[ (×+-]0)\.(?=\d)", ",", q[z])
    return c


def main():
    propia = cfg()["cuenta_tiktok"]; por = cargar(); mios = por.get(propia, []); v = np.array([r["vistas"] for r in mios]); f, n = factores(por, propia); g = int((v >= 15000).sum()); s = np.sort(v)[::-1]
    lo, hi = stats.beta.ppf([.05, .95], g + .5, len(v) - g + .5)
    o = {"actualizado": NOW.isoformat(timespec="minutes"), "videos": n, "cuentas": len(por), "pruebas": len(f), "factores": f, "ritmo": ritmo(por), "racha": racha(por), "cambio": cambio(mios), "vida": vida(),
         "mia": {"cuenta": propia, "videos": len(v), "mediana": int(np.median(v)), "media": int(v.mean()), "top10": round(float(s[:max(1, len(s) // 10)].sum() / s.sum()), 2), "pegaron": g, "pega": round(g / len(v), 3), "pega_lo": round(float(lo), 3), "pega_hi": round(float(hi), 3), "vistas": [int(x) for x in v],
                 "serie": [{"t": r["ts"], "v": r["vistas"], "txt": limpio(r["texto"])[:60], "id": r["id"]} for r in mios]},
         "retencion": retencion()}
    ex = pares_exactos(mios); ya = {v["id"] for _, v in ex}; o["plantillas"] = plantillas(ex + [(r, v) for r, v in unir(leer_registros(), list(mios)) if v["id"] not in ya])
    o["conclusiones"] = conclusiones(o); json.dump(o, open(os.path.join(ROOT, "docs", "patrones.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print(f"{n} videos, {len(f)} pruebas:", collections.Counter(x["veredicto"] for x in f)); [print("-", c["t"], "|", c["d"]) for c in o["conclusiones"]]
    return o


if __name__ == "__main__":
    main()

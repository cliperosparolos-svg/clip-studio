"""Aprende qué hace que un clip de este nicho tenga más vistas y se lo pasa al robot y al editor.

1. Lee cientos de videos públicos de las cuentas grandes y de la nuestra (yt-dlp).
2. Regresión sobre el logaritmo de las vistas: cuánto multiplica cada duración, hora, persona y forma de título,
   comparando cada video solo con los de su misma cuenta y su misma época. Encoge los efectos con pocos datos
   y saca el margen de error remuestreando.
3. Une lo exportado desde el editor (registros en Drive) con lo publicado, y reparte las plantillas con Thompson sampling.

Escribe docs/aprendido.json: lo leen live/clipper.py (al juzgar) y docs/editor.html (al escoger plantilla).
python -m studio.aprender
"""
import csv, datetime as dt, json, math, os, random, re, statistics as st, urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .metrics import DATA, NOW, ROOT, cfg, profile

BOG = dt.timezone(dt.timedelta(hours=-5))
DURS = [(0, 9.5, "hasta 9 s"), (9.5, 15.5, "10 a 15 s"), (15.5, 21.5, "16 a 21 s"), (21.5, 30.5, "22 a 30 s"),
        (30.5, 45.5, "31 a 45 s"), (45.5, 60.5, "46 a 60 s"), (60.5, 9999, "más de 60 s")]
HORAS = [(0, 6, "madrugada (12 a 6 a. m.)"), (6, 12, "mañana (6 a. m. a 12 m.)"), (12, 16, "tarde (12 a 4 p. m.)"),
         (16, 20, "final de la tarde (4 a 8 p. m.)"), (20, 24, "noche (8 p. m. a 12)")]
GENERICO = re.compile(r"west|kick|fyp|viral|parati|foryou|colombia|clips|tiktok|humor|meme|stream|mexico|argentina|risa|ganga|xyz", re.I)
PLANTILLAS = {"cine": 0, "cuadro": 0, "noticia": 0, "retrato": 0, "tension": 0,
              "c_llena": 0, "c_centro": 0, "c_tarjeta": 0, "c_marco": 0, "p_trivia": 0, "p_var": 0, "p_marcador": 0, "p_caso": 0, "p_traduce": 0, "p_medidor": 0}  # todas empiezan iguales: ninguna ha demostrado rendir más
COMPLETO = os.environ.get("COMPLETO") == "true" or not os.path.exists(os.path.join(DATA, "portadas.csv"))  # vuelve a leer todo, no solo lo nuevo
SD = 1.21  # dispersión medida del logaritmo de las vistas en nuestra cuenta


def tramo(v, tabla):
    return next((n for a, b, n in tabla if a <= v < b), tabla[-1][2])


def limpio(t):
    return re.sub(r"\s+", " ", re.sub(r"[#@]\S+", "", t or "")).strip(" |.-")


def forma(t):
    t = limpio(t); n = len(t.split())
    if n < 2: return "sin título"
    if re.match(r"(yo |cuando|pov|el socio y yo|mi (ex|novi|mam)|t[uú] cuando|asi |así )", t, re.I): return "meme (Yo cuando..., Cuando...)"
    return "título corto (2 a 4 palabras)" if n < 5 else "cuenta qué pasó (5 palabras o más)"


def fila(cuenta, v):
    p = dt.datetime.fromtimestamp(v["ts"], BOG)
    return {"cuenta": cuenta, "id": v["id"], "vistas": v["views"], "compartidos": v["shares"], "ts": v["ts"], "dur": v["duration"], "texto": v["title"],
            "duracion": tramo(v["duration"], DURS), "hora": tramo(p.hour, HORAS), "titulo": forma(v["title"]),
            "tags": {h.lower().strip("#") for h in re.findall(r"#\w+", v["title"])}}


def ajustar(filas, propia, vueltas=300):
    """Regresión con encogimiento. Devuelve {grupo: {valor: {x, lo, hi, n}}}: x = por cuánto multiplica las vistas."""
    cuenta_tags = Counter(t for f in filas for t in f["tags"] if not GENERICO.search(t))
    personas = [t for t, n in cuenta_tags.most_common(25) if n >= 12]
    cols = [("duracion", d[2]) for d in DURS] + [("hora", h[2]) for h in HORAS] + [("titulo", t) for t in sorted({f["titulo"] for f in filas})] + [("persona", p) for p in personas]
    cols = [c for c in cols if c[0] == "persona" or sum(f[c[0]] == c[1] for f in filas) >= 8]
    cuentas = sorted({f["cuenta"] for f in filas}); hoy = NOW.timestamp()
    X = np.array([[float(v in f["tags"]) if g == "persona" else float(f[g] == v) for g, v in cols] for f in filas])
    # base propia de cada cuenta: nivel y tendencia en el tiempo, sin encoger
    edad = np.array([math.log(max(3, (hoy - f["ts"]) / 86400)) for f in filas])
    B = np.array([[float(f["cuenta"] == c) for c in cuentas] + [float(f["cuenta"] == c) * e for c in cuentas] + [float(f["cuenta"] == c) * e * e for c in cuentas] for f, e in zip(filas, edad)])
    y = np.log(np.array([f["vistas"] for f in filas]) + 1.0); w = np.array([2.0 if f["cuenta"] == propia else 1.0 for f in filas])
    A = np.hstack([B, X]); pen = np.diag([1e-3] * B.shape[1] + [12.0] * X.shape[1])

    def resolver(i):
        a, yy, ww = A[i], y[i], w[i][:, None]
        c = np.linalg.solve(a.T @ (a * ww) + pen, a.T @ (yy * ww[:, 0]))[B.shape[1]:]
        for g in ("duracion", "hora", "titulo"):  # cada grupo se mide contra su promedio
            k = [j for j, q in enumerate(cols) if q[0] == g]
            if k: c[k] -= np.average(c[k], weights=X[i][:, k].sum(0) + 1e-9)
        return c
    rng = np.random.default_rng(7); n = len(filas); base = resolver(np.arange(n))
    R = np.array([resolver(rng.integers(0, n, n)) for _ in range(vueltas)])
    lo, hi = np.percentile(R, [5, 95], axis=0); out = defaultdict(dict)
    for j, (g, v) in enumerate(cols):
        out[g][v] = {"x": round(float(np.exp(base[j])), 2), "lo": round(float(np.exp(lo[j])), 2), "hi": round(float(np.exp(hi[j])), 2), "n": int(X[:, j].sum())}
    pred = A @ np.linalg.solve(A.T @ (A * w[:, None]) + pen, A.T @ (y * w)); b0 = B @ np.linalg.lstsq(B, y, rcond=None)[0]
    return {g: dict(sorted(v.items(), key=lambda q: -q[1]["x"])) for g, v in out.items()}, float(1 - ((y - pred) ** 2).sum() / ((y - b0) ** 2).sum())


# ---------------------------------------------------------------- lo que sale del editor
def leer_registros():
    """Lo que el editor anotó en Drive al exportar. Se guarda en data/registros.csv."""
    ruta = os.path.join(DATA, "registros.csv"); reg = {}
    if os.path.exists(ruta):
        for r in csv.DictReader(open(ruta, encoding="utf-8")): reg[r["id"]] = r
    url = os.environ.get("DRIVE_WEBHOOK")
    if url:
        try:
            for c in json.loads(urllib.request.urlopen(url, timeout=90).read())["clips"]:
                if not c["name"].startswith("REGISTRO"): continue
                r = json.loads(c["note"]); reg[c["id"]] = {"id": c["id"], "t": str(int(r["t"])), **{k: str(r.get(k, ""))[:200] for k in ("plantilla", "titular", "dur", "nota", "pred", "filtro", "zoom", "origen")}}
        except Exception as e: print("No pude leer los registros:", type(e).__name__)
    if reg:
        with open(ruta, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, ["id", "t", "plantilla", "titular", "dur", "nota", "pred", "filtro", "zoom", "origen"], extrasaction="ignore"); w.writeheader(); w.writerows(sorted(reg.values(), key=lambda r: r["t"]))
    return list(reg.values())


def unir(registros, mios):
    """Cada registro con su video: misma duración, publicado después de exportar y, si hay, palabras en común."""
    pares, usados = [], set()
    for r in sorted(registros, key=lambda r: int(r["t"])):
        t, d, pal = int(r["t"]) / 1000, float(r["dur"] or 0), set(limpio(r["titular"]).lower().split()); mejor = None
        for v in mios:
            if v["id"] in usados or abs(v["dur"] - d) > 1.3 or not -900 < v["ts"] - t < 5 * 86400: continue
            p = 3 * len(pal & set(limpio(v["texto"]).lower().split())) / max(1, len(pal)) - abs(v["dur"] - d) / 2 - (v["ts"] - t) / 86400 / 3
            if mejor is None or p > mejor[0]: mejor = (p, v)
        if mejor: usados.add(mejor[1]["id"]); pares.append((r, mejor[1]))
    return pares


def thompson(pares, mios, rondas=4000):
    """Probabilidad de que cada plantilla sea la mejor, con lo que se sabe hoy. El editor sortea con esos pesos."""
    base = st.mean(math.log(v["vistas"] + 1) for v in mios) if mios else 6.7
    datos = defaultdict(list)
    for r, v in pares:
        if NOW.timestamp() - v["ts"] > 2 * 86400: datos[r["plantilla"]].append(math.log(v["vistas"] + 1))
    rnd = random.Random(7); gana = Counter()
    for _ in range(rondas):
        gana[max(PLANTILLAS, key=lambda p: rnd.gauss((2 * (base + PLANTILLAS[p]) + sum(datos[p])) / (2 + len(datos[p])), SD / math.sqrt(2 + len(datos[p]))))] += 1  # cada una arranca con 2 videos imaginarios
    return {p: {"peso": round(max(0.04, gana[p] / rondas), 2), "clips": len(datos[p]), "mediana": int(math.exp(st.median(datos[p]))) if datos[p] else None} for p in PLANTILLAS}


def textos(ef, filas, propia):
    """Frases cortas para el juez: solo lo que se distingue del azar (el margen del 90 % no toca el 1)."""
    seguro = [(g, v, e) for g, d in ef.items() for v, e in d.items() if e["lo"] > 1 or e["hi"] < 1]
    nom = {"duracion": "dura", "hora": "publicado en la", "titulo": "título:", "persona": "sale"}
    return [f"{nom[g]} {v}: {'×' + str(e['x'])} vistas ({e['n']} videos)" for g, v, e in sorted(seguro, key=lambda q: -abs(math.log(q[2]["x"])))]


def main():
    c = cfg(); propia = c["cuenta_tiktok"]; filas = []; leidos = []; viejo = os.path.join(DATA, "estudio.csv"); prev = {}
    if os.path.exists(viejo):
        for r in csv.DictReader(open(viejo, encoding="utf-8")): prev[r["id"]] = r
    vistas = {r["cuenta"] for r in prev.values()}
    cuentas = [(propia, 100 if prev and not COMPLETO else 200)] + [(x, 120 if prev and not COMPLETO else 450) for x in c.get("competidores", [])] + [(x, 30 if x in vistas and not COMPLETO else 200) for x in c.get("cuentas_estudio", [])]  # la primera vez lee mucho; después solo lo nuevo
    with ThreadPoolExecutor(4) as ex: perfiles = list(ex.map(lambda q: profile(*q), cuentas))
    for (h, lim), vs in zip(cuentas, perfiles):
        print(f"@{h}: {len(vs)} videos leídos")
        leidos += vs
        for v in vs:
            if v["ts"] and v["duration"] and v["views"]: prev[v["id"]] = {"cuenta": h, "id": v["id"], "vistas": v["views"], "compartidos": v["shares"], "ts": int(v["ts"]), "dur": v["duration"], "texto": v["title"].replace("\n", " ")}
    with open(viejo, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["cuenta", "id", "vistas", "compartidos", "ts", "dur", "texto"]); w.writeheader(); w.writerows(sorted(prev.values(), key=lambda r: int(r["ts"])))
    try:
        from . import portadas; portadas.guardar(leidos)
    except Exception as e: print("Portadas:", type(e).__name__, str(e)[:200])
    todas = [fila(r["cuenta"], {"id": r["id"], "views": int(r["vistas"]), "shares": int(r["compartidos"] or 0), "ts": int(r["ts"]), "duration": float(r["dur"]), "title": r["texto"]}) for r in prev.values()]
    ahora = NOW.timestamp(); filas = [f for f in todas if 2 * 86400 < ahora - f["ts"] < 200 * 86400]  # con menos de 2 días las vistas no han terminado de llegar
    if len(filas) < 60: print("Muy pocos videos para aprender:", len(filas)); return
    ef, r2 = ajustar(filas, propia); mios = [f for f in todas if f["cuenta"] == propia]
    pares = unir(leer_registros(), mios); med = {q: st.median(f["vistas"] for f in filas if f["cuenta"] == q) for q in {f["cuenta"] for f in filas}}
    buenos = sorted((f for f in filas if len(limpio(f["texto"]).split()) >= 3 and ahora - f["ts"] < 90 * 86400), key=lambda f: -f["vistas"] / med[f["cuenta"]])[:14]
    out = {"actualizado": NOW.isoformat(timespec="minutes"), "videos": len(filas), "explicado": round(r2, 3), "medianas": {k: int(v) for k, v in med.items()}, "efectos": ef,
           "frases": textos(ef, filas, propia), "plantillas": thompson(pares, mios), "clips_medidos": len(pares),
           "ejemplos": [f"{limpio(f['texto'])[:90]} ({f['vistas'] / 1000:.0f} mil, {f['dur']:.0f} s, {f['vistas'] / med[f['cuenta']]:.0f} veces lo normal de su cuenta)" for f in buenos]}
    json.dump(out, open(os.path.join(ROOT, "docs", "aprendido.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

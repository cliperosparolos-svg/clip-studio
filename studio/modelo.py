"""Nuestro propio "algoritmo": predice, antes de publicar, cuánto puede rendir un clip en este nicho.

Qué predice: cuántas veces lo normal de su cuenta (vistas / mediana de los 30 videos anteriores de esa cuenta).
Así no confunde "cuenta grande" con "clip bueno".
Con qué: solo lo que se sabe ANTES de publicar: duración, hora, formato, titular en pantalla, personas y temas.
Cómo se examina: siempre aprende del pasado y se prueba con videos posteriores que nunca vio. Si en ese examen
no le gana al azar, se marca como no útil y ni el robot ni el editor lo usan.

Es una regresión regularizada (se guarda en docs/modelo.json y corre igual en Python y en el navegador);
se compara con árboles potenciados para saber si se está perdiendo algo.
python -m studio.modelo
"""
import csv, datetime as dt, json, math, os, re, unicodedata
from collections import Counter

import numpy as np

from .metrics import DATA, NOW, ROOT, cfg

BOG = dt.timezone(dt.timedelta(hours=-5))
GENERICO = re.compile(r"^(west|kick|fyp|viral|parati|foryou|colombia|clips|tiktok|stream|video|para|como|esta|este|cuando|pero|porque|desde|hace|todo|sobre|tiene|lagang)")


def plano(t):
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")


def raices(texto):
    """Palabras recortadas a 6 letras: 'novia' y 'novias' cuentan igual; '#katycardona' y 'Katy' también."""
    return {w[:6] if len(w) > 4 else w for w in re.findall(r"[a-zñ]{4,}", plano(texto).replace("#el", "#").replace("#la", "#")) if not GENERICO.match(w)}


def rasgos(dur, hora, dia, texto, etiquetas="", p=None):
    """Lo que se sabe de un clip antes de publicarlo. p: medidas de la portada."""
    t = plano(re.sub(r"[#@]\S+", "", texto or "")).strip(); n = len(t.split()); p = p or {}
    f = {"dur_log": math.log(max(3, dur)), "dur_corto": float(dur < 9.5), "dur_largo": float(dur > 60), "hora_sen": math.sin(2 * math.pi * hora / 24), "hora_cos": math.cos(2 * math.pi * hora / 24),
         "finde": float(dia >= 5), "titular": float(n >= 3), "titular_largo": float(n >= 10), "meme": float(bool(re.match(r"(yo |cuando |mood|pov|el socio y yo|tu cuando)", t))), "pregunta": float("?" in (texto or "")),
         "nombra": float(bool(re.search(r"westcol|chanty|mazza|piquina|lonche|willito|leandro|sami|katy|blessd|kris r", t)))}
    for k in ("cuadrado", "ancho", "dividido"): f["formato_" + k] = float(p.get("formato") == k)
    f["caja"] = float(p.get("caja") or 0); f["con_cara"] = float(float(p.get("caras") or 0) > 0); f["varias_caras"] = float(float(p.get("caras") or 0) > 1); f["cara_grande"] = float(p.get("cara_max") or 0)
    f["sin_portada"] = float(not p)
    return f, raices((texto or "") + " " + etiquetas)


def cargar():
    from . import portadas
    por = portadas.cargar(); filas = []
    for r in csv.DictReader(open(os.path.join(DATA, "estudio.csv"), encoding="utf-8")):
        t = int(r["ts"]); p = por.get(r["id"]); d = dt.datetime.fromtimestamp(t, BOG); en_pantalla = (p or {}).get("texto") or ""; desc = re.sub(r"[#@]\S+", "", r["texto"]).strip()
        f, w = rasgos(float(r["dur"]), d.hour + d.minute / 60, d.weekday(), en_pantalla if len(en_pantalla) > len(desc) else desc, " ".join(re.findall(r"#\w+", r["texto"])) + " " + desc + " " + en_pantalla, p)
        filas.append({"c": r["cuenta"], "id": r["id"], "t": t, "v": int(r["vistas"]), "f": f, "w": w, "dur": float(r["dur"]), "txt": en_pantalla or desc})
    filas.sort(key=lambda x: x["t"]); out = []
    for c in {x["c"] for x in filas}:  # lo normal de la cuenta = mediana de sus 30 anteriores
        q = [x for x in filas if x["c"] == c]
        for i, x in enumerate(q):
            ant = [y["v"] for y in q[max(0, i - 30):i]]
            if len(ant) >= 10 and NOW.timestamp() - x["t"] > 2 * 86400: x["y"] = math.log((x["v"] + 1) / (np.median(ant) + 1)); out.append(x)
    return sorted(out, key=lambda x: x["t"])


def matriz(filas, vocab, nombres):
    return np.array([[x["f"][k] for k in nombres] + [float(w in x["w"]) for w in vocab] for x in filas])


def entrenar(filas, lam):
    nombres = list(filas[0]["f"]); df = Counter(w for x in filas for w in x["w"]); vocab = sorted(w for w, n in df.items() if n >= 12 and n < 0.7 * len(filas))
    X = matriz(filas, vocab, nombres); mu, sd = X.mean(0), X.std(0) + 1e-6; Z = np.clip((X - mu) / sd, -4, 4)
    y = np.clip(np.array([x["y"] for x in filas]), -3, 4); c = {q: np.mean([x["y"] for x in filas if x["c"] == q]) for q in {x["c"] for x in filas}}
    yy = y - np.array([c[x["c"]] for x in filas]); b = np.linalg.solve(Z.T @ Z + lam * np.eye(Z.shape[1]), Z.T @ yy)
    return {"nombres": nombres, "vocab": vocab, "mu": mu, "sd": sd, "b": b}


def predecir(m, filas):
    return np.clip((matriz(filas, m["vocab"], m["nombres"]) - m["mu"]) / m["sd"], -4, 4) @ m["b"]


def aplicar(M, dur, hora, dia, texto, formato="cuadrado", caja=1, caras=1, cara_max=0.2):
    """Usa docs/modelo.json: (veces lo normal, probabilidad de quedar en el 25 % mejor) o None si no pasó el examen."""
    if not M or not M.get("sirve"): return None
    f, w = rasgos(dur, hora, dia, texto, "", {"formato": formato, "caja": caja, "caras": caras, "cara_max": cara_max})
    x = [f[k] for k in M["nombres"]] + [float(v in w) for v in M["vocab"]]
    p = sum(max(-4, min(4, (a - m) / s)) * b for a, m, s, b in zip(x, M["mu"], M["sd"], M["b"]))
    return round(math.exp(M["pendiente"] * p), 2), next(t[1] for t in reversed(M["tramos"]) if p >= t[0] or t is M["tramos"][0])


def rango(a):
    o = np.argsort(np.argsort(a)); return o / max(1, len(a) - 1)


def notas(filas, p):
    """Se califica dentro de cada cuenta: ¿puso arriba a los que de verdad rindieron más?"""
    rp, ry = np.zeros(len(filas)), np.zeros(len(filas)); y = np.array([x["y"] for x in filas])
    for c in {x["c"] for x in filas}:
        i = np.array([k for k, x in enumerate(filas) if x["c"] == c]); rp[i], ry[i] = rango(p[i]), rango(y[i])
    top = ry >= 0.75; a, b = rp[top], rp[~top]; auc = float((a[:, None] > b[None]).mean() + 0.5 * (a[:, None] == b[None]).mean())
    med = lambda k: float(np.exp(np.median(y[k])))
    return {"orden": round(float(np.corrcoef(rp, ry)[0, 1]), 3), "auc": round(auc, 3), "acierto_top": round(float(top[rp >= 0.8].mean()), 3), "arriba": round(med(rp >= 0.8), 2), "abajo": round(med(rp <= 0.2), 2)}, rp, ry


def examen(filas, hacer, partes=5):
    """Aprende de lo viejo, predice lo que vino después; así cinco veces."""
    n = len(filas); ini = int(n * 0.4); cortes = np.linspace(ini, n, partes + 1).astype(int); P, F = [], []
    for a, b in zip(cortes[:-1], cortes[1:]): P.append(hacer(filas[:a], filas[a:b])); F += filas[a:b]
    return np.concatenate(P), F


def lineal(lam):
    return lambda tr, te: predecir(entrenar(tr, lam), te)


def arboles(tr, te):
    from sklearn.ensemble import HistGradientBoostingRegressor as G
    m = entrenar(tr, 100.0); X = matriz(tr, m["vocab"], m["nombres"]); y = np.clip([x["y"] for x in tr], -3, 4)
    return np.mean([G(max_iter=120, learning_rate=0.04, max_leaf_nodes=8, min_samples_leaf=25, l2_regularization=5, random_state=s, max_features=0.4).fit(X, y).predict(matriz(te, m["vocab"], m["nombres"])) for s in range(3)], 0)


def main():
    filas = cargar(); propia = cfg()["cuenta_tiktok"]; con = sum(not x["f"]["sin_portada"] for x in filas); print(f"{len(filas)} videos con base, {con} con portada leída")
    if len(filas) < 200: return
    # la fuerza de la regularización se escoge solo con la primera mitad; el examen final usa la segunda
    mitad = filas[:int(len(filas) * 0.6)]; pr = {l: notas(*(lambda r: (r[1], r[0]))(examen(mitad, lineal(l), 3)))[0]["orden"] for l in (100, 300, 1000, 3000)}; lam = max(pr, key=pr.get); print("regularización", pr, "→", lam)
    p, F = examen(filas, lineal(float(lam))); r, rp, ry = notas(F, p); rng = np.random.default_rng(3)
    cu = np.array([x["c"] for x in F]); azar = []
    for _ in range(2000):
        q = ry.copy()
        for c in set(cu): i = np.flatnonzero(cu == c); q[i] = rng.permutation(q[i])
        azar.append(np.corrcoef(rp, q)[0, 1])
    r["p_azar"] = round(float((np.array(azar) >= r["orden"]).mean()), 4)
    try: pa, _ = examen(filas, arboles); ra = notas(F, pa)[0]
    except Exception as e: ra = {"error": str(e)[:80]}
    print("EXAMEN lineal", r); print("EXAMEN árboles", ra)
    for c in sorted(set(cu)): i = [k for k in range(len(F)) if cu[k] == c]; print("  ", c, len(i), notas([F[k] for k in i], p[i])[0])
    y = np.array([x["y"] for x in F]); pend = float(np.clip((p @ (y - y.mean())) / (p @ p + 1e-9), 0, 1.5))  # cuánto creerle: 1 = tal cual, 0 = nada
    tramos = [[round(float(np.quantile(p, a)), 4), round(float((ry[(p >= np.quantile(p, a)) & (p <= np.quantile(p, b))] >= 0.75).mean()), 3), round(float(np.exp(np.median(y[(p >= np.quantile(p, a)) & (p <= np.quantile(p, b))]))), 2)] for a, b in ((0, .2), (.2, .4), (.4, .6), (.6, .8), (.8, 1))]
    m = entrenar(filas, float(lam)); peso = {n: round(float(b), 4) for n, b in zip(m["nombres"] + ["w:" + w for w in m["vocab"]], m["b"])}
    sirve = r["orden"] > 0.08 and r["p_azar"] < 0.02
    json.dump({"actualizado": NOW.isoformat(timespec="minutes"), "videos": len(filas), "con_portada": con, "examen": {**r, "videos": len(F)}, "arboles": ra, "sirve": sirve, "pendiente": round(pend, 3), "tramos": tramos,
               "nombres": m["nombres"], "vocab": m["vocab"], "mu": [round(float(v), 5) for v in m["mu"]], "sd": [round(float(v), 5) for v in m["sd"]], "b": [round(float(v), 5) for v in m["b"]]},
              open(os.path.join(ROOT, "docs", "modelo.json"), "w", encoding="utf-8"), ensure_ascii=False)
    q = sorted(peso.items(), key=lambda k: -k[1]); print("SUBE", q[:14]); print("BAJA", q[-14:]); print("tramos", tramos, "sirve", sirve, "pendiente", round(pend, 2))


if __name__ == "__main__":
    main()

"""Señal temprana: guarda cada hora las vistas de los últimos videos propios y avisa cuando uno despega.

"Despega" = va al menos al doble de lo que llevaban los otros videos propios a esa misma edad. Mientras no haya 8 videos
para comparar, usa una regla provisional: en menos de 24 h ya pasó 1,5 veces la mediana final de la cuenta.
La regla no está validada todavía: `aciertos()` cuenta cuántos de los avisados terminaron por encima de lo normal.
"""
import csv, json, os, subprocess
from statistics import median

from .metrics import DATA, NOW, ROOT, cfg, profile

RUTA = os.path.join(DATA, "temprana.csv"); SALIDA = os.path.join(ROOT, "docs", "temprana.json")


def a_la_edad(puntos, h):
    """Vistas a las h horas, interpolando entre dos mediciones cercanas; None si no hay."""
    ant = [p for p in puntos if p[0] <= h]; sig = [p for p in puntos if p[0] >= h]
    if not ant or not sig or sig[0][0] - ant[-1][0] > max(3, h * .5): return None
    (a, x), (b, y) = ant[-1], sig[0]
    return x if a == b else x + (y - x) * (h - a) / (b - a)


def evaluar(series, ultimos, mediana_final):
    """ultimos: [{id, horas, vistas, ...}] -> los que despegan."""
    out = []
    for v in ultimos:
        if not .5 <= v["horas"] <= 48: continue
        pares = [q for k, s in series.items() if k != v["id"] and (q := a_la_edad(sorted(s), v["horas"])) is not None]
        if len(pares) >= 8: veces, ok = v["vistas"] / max(30, median(pares)), v["vistas"] >= 200
        else: veces, ok = v["vistas"] / max(1, mediana_final), v["horas"] <= 24
        if ok and veces >= (2 if len(pares) >= 8 else 1.5): out.append({**v, "veces": round(veces, 2), "comparado_con": len(pares)})
    return sorted(out, key=lambda q: -q["veces"])


def main():
    c = cfg(); vs = [v for v in profile(c["cuenta_tiktok"], 30) if v["ts"]]; ahora = NOW.timestamp()
    if not vs: return print("TikTok no respondió")
    filas = list(csv.DictReader(open(RUTA, encoding="utf-8"))) if os.path.exists(RUTA) else []
    nuevos = [{"id": v["id"], "horas": round((ahora - v["ts"]) / 3600, 2), "vistas": v["views"]} for v in vs if ahora - v["ts"] < 96 * 3600]
    if nuevos:
        with open(RUTA, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, ["id", "horas", "vistas"]); w.writeheader(); w.writerows(filas + nuevos)
    series = {}
    for r in filas + nuevos: series.setdefault(r["id"], []).append((float(r["horas"]), int(r["vistas"])))
    viejos = [v["views"] for v in vs if ahora - v["ts"] > 72 * 3600]; med = median(viejos) if viejos else 790; t = {v["id"]: v for v in vs}
    ya = json.load(open(SALIDA, encoding="utf-8")) if os.path.exists(SALIDA) else {"avisados": {}}
    d = [{**q, "texto": t[q["id"]]["title"][:120], "ts": t[q["id"]]["ts"]} for q in evaluar(series, nuevos, med)]; avis = ya.get("avisados", {})
    for q in d:
        if q["id"] in avis: continue
        avis[q["id"]] = q["veces"]; url = f"https://www.tiktok.com/@{c['cuenta_tiktok']}/video/{q['id']}"
        cuerpo = f"{q['texto']}\n\nLleva {q['vistas']} vistas en {q['horas']:.0f} horas: {q['veces']} veces lo normal.\n\nSaque una segunda parte hoy.\n\n{url}"
        if os.environ.get("GH_TOKEN"): subprocess.run(["gh", "issue", "create", "--title", f"Un video está despegando: {q['vistas']} vistas", "--body", cuerpo], check=False)
    fin = {v["id"]: v["views"] for v in vs if ahora - v["ts"] > 72 * 3600}; cont = [fin[k] > med for k in avis if k in fin]
    json.dump({"despegan": d, "avisados": avis, "mediana": med, "aciertos": sum(cont), "comprobados": len(cont)}, open(SALIDA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{len(nuevos)} videos recientes, mediana {med}, despegan {len(d)}, acertó {sum(cont)} de {len(cont)}")


if __name__ == "__main__": main()

"""Robot de directos: evalúa el directo COMPLETO de cada streamer y entrega solo los mejores 10.

No graba video. Kick guarda el directo desde el primer segundo aunque siga en vivo, así que basta con leer el chat de
todos los canales a la vez (texto, casi gratis), ordenar los momentos por cuánta gente se rió y bajar 80 s de los
mejores. La IA solo revisa esos: unos 20 por directo.

- Mientras está en vivo adelanta hasta 5 clips, solo si el momento es tan fuerte como los 5 mejores de los directos
  completos anteriores de ese canal (casi seguro queda en el top 10 final).
- Cuando el directo termina compara todos los momentos y completa los 10.
"""
import argparse, json, math, os, statistics, time
from datetime import datetime
from pathlib import Path

from live import clipper as K, cosecha as C

CFG, log, BOG = K.CFG, K.log, C.BOG
D = CFG["directo"]
ESTADO = K.RAIZ.parent / "data" / "directo.json"


def leer_json(ruta):
    try: return json.loads(ruta.read_text(encoding="utf-8"))
    except Exception: return {}


def videos(slug):
    """El directo de ahora y los que terminaron hace poco."""
    out, ahora = [], time.time()
    for v in C.pedir("GET", f"https://kick.com/api/v2/channels/{slug}/videos"):
        x = v.get("video") or {}
        if x.get("is_private") or x.get("is_pruned") or x.get("deleted_at") or not x.get("uuid"): continue
        t0 = C.hora(v["start_time"]); vivo = bool(v.get("is_live")); largo = ahora - t0 - 45 if vivo else (v.get("duration") or 0) / 1000
        if largo > 1200 and (vivo or ahora - t0 - largo < D["horas_atras"] * 3600):
            out.append({"id": x["uuid"], "canal": v["channel_id"], "t0": t0, "largo": largo, "titulo": v.get("session_title") or "", "vivo": vivo})
    return out


class Directo:
    def __init__(self, slug, v, est, historia, probar=False):
        self.slug, self.v, self.est, self.probar = slug, v, est, probar; self.r = []; self.juzgados = {}; self.malos = {}; self.fallos = 0; self.t_fallo = self.t_url = 0
        self.hechos = list(est.get(v["id"], {}).get("clips", [])); self.dir = Path("directo") / v["id"]; self.dir.mkdir(parents=True, exist_ok=True)
        fuertes = [sorted((p[1] for p in d["picos"]), reverse=True)[D["adelantos"] - 1] for d in historia.values() if d["canal"] == slug and len(d["picos"]) >= 20]
        self.vara = statistics.median(fuertes) if fuertes else None
        log(f"{slug}: sigo «{v['titulo'][:50]}», empezó a las {datetime.fromtimestamp(v['t0'], BOG):%H:%M} · para adelantar un clip pide fuerza {self.vara or 'sin historia: solo al final'}")

    @property
    def meta(self): return min(D["clips"], max(2, round(self.v["largo"] / 3600 * 2.5)))  # un directo cortico no da para 10

    def leer(self):
        n = int(self.v["largo"] // C.TRAMO)
        if n > len(self.r): self.r += C.leer_chat(self.v, len(self.r))
        self.picos = C.buscar_picos(self.r, 400)
        for i, p in enumerate(self.picos): p.append(i + 1)  # puesto en todo el directo

    def libre(self, t): return all(abs(t - u) >= 75 for u in [*self.hechos, *self.juzgados])

    def juzgar(self, p, activos):
        """Baja el momento y lo pasa por los jueces. Queda guardado para no gastar IA dos veces."""
        t = self.v["t0"] + p[0] * C.TRAMO; ancho = self.dir / f"{int(t)}.mp4"
        if time.time() - self.t_url > 600: self.v.pop("url", None); self.t_url = time.time()
        rel = p[0] * C.TRAMO - CFG["retraso_chat"]; ini = max(0, rel - 62)
        C.bajar_pedazo(C.fuente(self.v), ini, 80, ancho)
        if self.repetido(t, ini, ancho, activos): self.juzgados[t] = None; ancho.unlink(missing_ok=True); return None
        det = {"risa": p[2], "grito": C.grito(ancho, rel - ini), "chat": p[3]}
        x = K.auditar(ancho, C.NOMBRES.get(self.slug, self.slug), p[4], rel - ini, p[2], det)
        log(f"{self.slug} {datetime.fromtimestamp(t, BOG):%H:%M} puesto {p[5]} de {len(self.picos)} · fuerza {p[1]} · " + K.linea(f"risas x{p[2]}", x))
        self.juzgados[t] = (p, x, det, ancho); return t

    def repetido(self, t, ini, ancho, activos):
        """Si a esa hora un canal más importante pasaba la misma señal, el clip sale de allá."""
        for o in activos:
            if o.slug == self.slug or D["canales"].index(o.slug) >= D["canales"].index(self.slug) or not o.v["t0"] < t < o.v["t0"] + o.v["largo"]: continue
            f = ancho.with_name("otro.mp4")
            try:
                C.bajar_pedazo(C.fuente(o.v), max(0, self.v["t0"] + ini - o.v["t0"] - 25), 130, f); s = K.parecido(K._pcm(["-ss", "30", "-t", "12", "-i", str(ancho)]), K._pcm(["-i", str(f)]))
                if s > .6: log(f"{self.slug}: es la misma señal de {o.slug} ({s:.2f}); no lo repito"); return True
            except Exception as e: log("no pude comparar canales:", type(e).__name__, str(e)[:100])
            finally: f.unlink(missing_ok=True)
        return False

    def valor(self, t):
        """Para escoger: primero lo que se entiende y da risa, luego lo que solo se ve, al final lo dudoso."""
        p, x, _, _ = self.juzgados[t]; f = 30 * p[1] / max(1, self.picos[0][1])
        if x.get("musica") is True or x.get("ini") is None: return 0
        if x["nota"] >= CFG["nota_minima"]: return (60 if x.get("tipo") == "visual" else 100 + x["nota"]) + f
        return (10 + x.get("previa", 0) / 4 + f) if len(x.get("texto", "").split()) >= 7 else 0

    def entregar(self, t):
        p, x, det, ancho = self.juzgados.pop(t); p = min(self.picos, key=lambda q: abs(q[0] - p[0])); pasa = x["nota"] >= CFG["nota_minima"]
        ok = C.subir(self.slug, t, x, ancho, ("" if pasa else "🟡 Dudoso: ") + (x.get("titular") or "👀 Chiste visual, sin titular"),
                     f"del directo del {datetime.fromtimestamp(t, BOG):%d/%m} · {C.PUESTO} {p[5]} de {len(self.picos)} momentos · risas x{det['risa']} · gritos {det['grito']}/5 · chat x{det['chat']}", self.probar)
        ancho.unlink(missing_ok=True)
        if ok: self.hechos.append(t); self.guardar()
        return ok

    def guardar(self, fin=False):
        self.est[self.v["id"]] = {"canal": self.slug, "t0": self.v["t0"], "clips": [int(t) for t in self.hechos], "fin": fin, "picos": [p[:5] for p in self.picos[:40]] if fin else []}
        if not self.probar: ESTADO.write_text(json.dumps(self.est, ensure_ascii=False), encoding="utf-8")

    def en_vivo(self, activos):
        if not self.vara: return
        for p in self.picos:
            t = self.v["t0"] + p[0] * C.TRAMO
            if p[1] < self.vara or len(self.hechos) >= min(D["adelantos"], self.meta): break
            if p[0] > len(self.r) - 24 or not self.libre(t): continue  # espera 2 minutos para saber si de verdad fue el punto más alto
            if self.malos.get(p[0], 0) >= 2: continue
            try: j = self.juzgar(p, activos)
            except Exception: self.malos[p[0]] = self.malos.get(p[0], 0) + 1; raise
            if j and self.juzgados[j][1]["nota"] >= CFG["nota_minima"]: self.entregar(j)

    def cierre(self, activos):
        """El directo terminó: revisa los mejores momentos de principio a fin y completa los clips."""
        faltan = self.meta - len(self.hechos); tope = math.ceil(faltan * 2)
        log(f"{self.slug}: terminó ({self.v['largo'] / 3600:.1f} h, {len(self.picos)} momentos). Ya hay {len(self.hechos)} clips; busco los {max(0, faltan)} que faltan")
        for p in self.picos:
            if faltan <= 0 or sum(j is not None for j in self.juzgados.values()) >= tope: break
            if list(self.juzgados.values()).count(None) >= 8: log(f"{self.slug}: casi todo es repetido o no se puede bajar; paro"); break
            t = self.v["t0"] + p[0] * C.TRAMO
            if not self.libre(t): continue
            try: self.juzgar(p, activos)
            except Exception as e: self.juzgados[t] = None; log(f"{self.slug}: momento perdido:", type(e).__name__, str(e)[:160])
        for t in sorted((t for t, j in self.juzgados.items() if j), key=self.valor, reverse=True):
            if faltan <= 0 or self.valor(t) <= 0: break
            faltan -= bool(self.entregar(t))
        for j in self.juzgados.values():
            if j: j[3].unlink(missing_ok=True)
        self.guardar(fin=True); log(f"DIRECTO LISTO: {self.slug} {len(self.hechos)}/{self.meta} clips")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--horas", type=float, default=CFG["horas_por_corrida"]); ap.add_argument("--canal", default=""); a = ap.parse_args()
    canales = [a.canal] if a.canal else D["canales"]; fin = time.time() + a.horas * 3600; hoy, t_log, avisado = {}, 0, False
    est = leer_json(ESTADO); est = {k: v for k, v in est.items() if v["t0"] > time.time() - 30 * 86400}
    historia = {**leer_json(C.ESTADO).get("directos", {}), **{k: v for k, v in est.items() if v.get("picos")}}; drive = C.ya_en_drive()
    while time.time() < fin:
        vivos = 0
        for slug in canales:
            try: lista = videos(slug)
            except Exception as e: log(f"Kick no respondió por {slug}:", type(e).__name__, str(e)[:80]); vivos += any(d.slug == slug for d in hoy.values()); continue
            for v in lista:
                if est.get(v["id"], {}).get("fin"): continue
                d = hoy.get(v["id"])
                if not d:
                    d = hoy[v["id"]] = Directo(slug, v, est, historia)
                    d.hechos += [t for t in drive.get(slug, []) if v["t0"] <= t <= v["t0"] + v["largo"] and all(abs(t - u) > 5 for u in d.hechos)]
                d.v.update({k: v[k] for k in ("largo", "vivo")}); vivos += 1
                if d.fallos and time.time() - d.t_fallo < 300: continue
                try:
                    d.leer()
                    if v["vivo"]: d.en_vivo(list(hoy.values()))
                    elif time.time() - v["t0"] - v["largo"] > 180: d.cierre(list(hoy.values()))  # Kick tarda un momento en cerrar el video
                    d.fallos = 0
                except Exception as e:
                    d.fallos += 1; d.t_fallo = time.time(); log(f"{slug}: falló ({d.fallos}):", type(e).__name__, str(e)[:200])
                    if d.fallos >= 6 and not v["vivo"]: d.picos = getattr(d, "picos", []); d.guardar(fin=True)
        if time.time() - t_log > 600:
            t_log = time.time()
            for d in hoy.values():
                if d.v["vivo"] and getattr(d, "picos", None): log(f"{d.slug}: {d.v['largo'] / 3600:.1f} h leídas · {len(d.picos)} momentos · los más fuertes {[p[1] for p in d.picos[:6]]} · clips {len(d.hechos)}")
        if not vivos:
            if not K.hora_de_guardia(): log("nadie en directo y fuera del horario; termino"); break
            if not avisado: log("nadie en directo; espero y reviso cada minuto"); avisado = True
        else: avisado = False
        time.sleep(CFG["guardia_cada_s"])
    resumen = " · ".join(f"{C.NOMBRES.get(d.slug, d.slug)} {len(d.hechos)}" + (" (sigue en vivo)" if d.v["vivo"] else "") for d in hoy.values()) or "nadie en directo"; log("RESUMEN:", resumen)
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as f: f.write(f"### Directos: {resumen}\n")


if __name__ == "__main__":
    main()

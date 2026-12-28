"""Robot de directos: el Drive solo recibe clips de quien está en vivo, repartidos por todo el directo.

No graba video. Kick guarda el directo desde el primer segundo aunque siga en vivo, así que basta con leer el chat de
todos los canales a la vez (texto, casi gratis) y bajar 80 s de los momentos en que más gente se rió.

- Avisa al celular (ntfy) y por correo (issue de GitHub) cuando alguien prende.
- Cada canal tiene su cantidad por día (`clips`). El 80 % sale durante el directo, en tandas: el tiempo entre tandas es
  la duración típica de sus directos repartida entre esos clips. En cada tanda compara los momentos más fuertes de ese
  tramo y entrega el mejor; un segundo solo si es excepcional.
- Si el directo dura más de lo normal, sigue sacando un clip por tramo hasta el final, aunque pase de la cantidad del día.
- De madrugada, si a alguien le faltaron clips para su meta (o no prendió), se completa con directos pasados, sin pasarse.
- Lo que falta sale al terminar, comparando el directo completo; primero van los tramos que quedaron sin clip.
- Con el primer clip nuevo de un canal, los de sus directos anteriores van a la papelera de Drive (a los 2 días se borran del todo).
"""
import argparse, hashlib, json, os, re, statistics, subprocess, time
from datetime import datetime
from pathlib import Path

from live import clipper as K, cosecha as C, encargos

CFG, log, BOG = K.CFG, K.log, C.BOG
D = CFG["directo"]
ESTADO = K.RAIZ.parent / "data" / "directo.json"
EDITOR = "https://cliperosparolos-svg.github.io/clip-studio/editor.html"


def tema():
    """Nombre privado del canal de avisos. Sale del enlace secreto de Drive: el editor calcula el mismo y nadie tiene que pegar claves."""
    m = re.search(r"/s/([\w-]+)/", os.environ.get("DRIVE_WEBHOOK", "")); return "giga-clips-" + hashlib.sha256(m[1].encode()).hexdigest()[:10] if m else None


def avisar(titulo, texto, fuerte=False):
    if not tema(): return
    try: log("aviso al celular:", C.creq.post("https://ntfy.sh/", json={"topic": tema(), "title": titulo, "message": texto, "priority": 5 if fuerte else 3, "click": EDITOR}, timeout=20).status_code, "·", titulo)
    except Exception as e: log("no pude avisar al celular:", type(e).__name__)


def correo(*args):
    """Issue de GitHub: le llega por correo al dueño sin instalar nada."""
    if not os.environ.get("GH_TOKEN"): return ""
    r = subprocess.run(["gh", "issue", *args], capture_output=True, text=True, timeout=60)
    if r.returncode: log("no pude avisar por correo:", r.stderr[-150:])
    return r.stdout.strip()


def leer_json(ruta):
    try: return json.loads(ruta.read_text(encoding="utf-8"))
    except Exception: return {}


def videos(slug):
    """El directo de ahora y los que terminaron hace poco."""
    out, ahora = [], time.time(); lista = C.pedir("GET", f"https://kick.com/api/v2/channels/{slug}/videos")
    largos = [v["duration"] / 1000 for v in lista[:12] if (v.get("duration") or 0) > 3.6e6]; tipico = statistics.median(largos) if len(largos) > 3 else D["horas_tipicas"][slug] * 3600
    for v in lista:
        x = v.get("video") or {}
        if x.get("is_private") or x.get("is_pruned") or x.get("deleted_at") or not x.get("uuid"): continue
        t0 = C.hora(v["start_time"]); vivo = bool(v.get("is_live")); largo = ahora - t0 - 45 if vivo else (v.get("duration") or 0) / 1000
        if largo > 1200 and (vivo or ahora - t0 - largo < D["horas_atras"] * 3600):
            out.append({"id": x["uuid"], "canal": v["channel_id"], "t0": t0, "largo": largo, "titulo": v.get("session_title") or "", "vivo": vivo, "tipico": tipico})
    return out


class Directo:
    def __init__(self, slug, v, est, historia):
        self.slug, self.v, self.est = slug, v, est; self.nombre = C.NOMBRES.get(slug, slug); self.r = []; self.picos = []; self.juzgados = {}; self.fallos = 0; self.t_fallo = self.t_url = 0
        e = est.get(v["id"], {}); self.hechos = list(e.get("clips", [])); self.tandas = set(e.get("tandas", [])); self.issue = e.get("issue")
        antes = sum(len(x.get("clips", [])) for k, x in est.items() if x["canal"] == slug and k != v["id"] and 0 < v["t0"] - x["t0"] < 10 * 3600)  # si apaga y vuelve a prender, sigue la misma cuenta del día
        self.desde = v["t0"]  # si apagó y volvió a prender la misma noche, los clips de antes todavía no son pasados
        for x in sorted((x for k, x in est.items() if x["canal"] == slug and x["t0"] < v["t0"]), key=lambda x: -x["t0"]):
            if self.desde - x["t0"] < 10 * 3600 or self.desde - max([x["t0"], *x.get("clips", [])]) < 6 * 3600: self.desde = x["t0"]
        self.limpio = bool(e.get("limpio")); self.meta = max(0, D["clips"][slug] - antes); self.enVivo = round(.8 * self.meta)
        self.paso = e.get("paso") or int(min(120, max(20, v["tipico"] / 60 / max(1, self.enVivo)))) * 60 // C.TRAMO  # tiempo entre tandas
        self.dir = Path("directo") / v["id"]; self.dir.mkdir(parents=True, exist_ok=True)
        orden = [sorted((p[1] for p in d["picos"]), reverse=True) for d in historia.values() if d["canal"] == slug and len(d["picos"]) >= 20]
        self.vara, self.piso = (statistics.median(o[4] for o in orden), round(.6 * statistics.median(o[19] for o in orden), 1)) if orden else (1e9, None)  # excepcional = 5.º mejor momento de sus directos anteriores; piso = 60 % del 20.º, para que casi todo tramo entregue algo
        log(f"{slug}: sigo «{v['titulo'][:50]}», empezó a las {datetime.fromtimestamp(v['t0'], BOG):%H:%M} · {self.meta} clips, uno cada {self.paso * C.TRAMO // 60} min · piso {self.piso} · excepcional {self.vara}")
        if v["vivo"] and self.issue is None:
            min_ = int(v["largo"] // 60); hace = f"lleva {min_} min" if min_ < 90 else f"lleva {min_ / 60:.1f} h"
            avisar(f"🔴 {self.nombre} prendió directo", f"{v['titulo']} ({hace}). El robot ya está sacando clips.", True)
            self.issue = correo("create", "--title", f"🔴 {self.nombre} prendió directo: {v['titulo'][:80]}", "--assignee", "@me" if not os.environ.get("GITHUB_REPOSITORY_OWNER") else os.environ["GITHUB_REPOSITORY_OWNER"],
                                "--body", f"Empezó a las {datetime.fromtimestamp(v['t0'], BOG):%H:%M} ({hace}).\n\n- Ver el directo: https://kick.com/{slug}\n- Clips a medida que salen: {EDITOR}"); self.guardar()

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
        try: x = K.auditar(ancho, self.nombre, p[4], rel - ini, p[2], det)
        except RuntimeError as e:
            x = C.sin_ia(e, p[2], rel - ini)  # sin cupo de IA el directo se sigue cubriendo: manda la risa del chat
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
        manda = lambda: C.subir(self.slug, t, x, ancho, ("" if pasa else "🟡 Dudoso: ") + (x.get("titular") or "👀 Chiste visual, sin titular"),
                     f"{'' if not self.v['vivo'] else 'EN VIVO · '}del directo del {datetime.fromtimestamp(t, BOG):%d/%m} · {C.PUESTO} {p[5]} de {len(self.picos)} momentos · risas x{det['risa']} · gritos {det['grito']}/5 · chat x{det['chat']}", False)
        ok = manda()
        if not ok: C.limpiar_drive(); ok = manda()  # casi siempre es el Drive lleno
        ancho.unlink(missing_ok=True)
        if ok: self.hechos.append(t); self.guardar(); self.quitar_pasados()
        return ok

    def quitar_pasados(self):
        """Ya hay un clip nuevo: los de directos anteriores de este canal salen de la carpeta."""
        if self.limpio: return
        try:
            n = encargos.puente({"pasados": self.slug, "antes": f"{datetime.fromtimestamp(self.desde, BOG):%Y%m%d_%H%M%S}"}).get("quitados")
            if n is None: raise RuntimeError("falta actualizar el puente de Drive")
            self.limpio = True; self.guardar(); log(f"{self.slug}: {n} clips de directos pasados a la papelera")
        except Exception as e: log("no pude quitar los clips pasados:", type(e).__name__, str(e)[:100])

    def guardar(self, fin=False):
        self.est[self.v["id"]] = {"canal": self.slug, "t0": self.v["t0"], "clips": [int(t) for t in self.hechos], "tandas": sorted(self.tandas), "paso": self.paso, "issue": self.issue, "limpio": self.limpio, "fin": fin, "picos": [p[:5] for p in self.picos[:40]] if fin else []}
        ESTADO.write_text(json.dumps(self.est, ensure_ascii=False), encoding="utf-8")

    def soltar(self):
        for t, j in self.juzgados.items():
            if j: j[3].unlink(missing_ok=True); self.juzgados[t] = None

    def bueno(self, t): return self.juzgados.get(t) and self.juzgados[t][1]["nota"] >= CFG["nota_minima"]

    def tanda(self, b, activos):
        """Compara los momentos más fuertes de un tramo y entrega el mejor; el segundo solo si es excepcional. Los demás quedan en reserva para el final."""
        n = 0; hora = lambda k: f"{datetime.fromtimestamp(self.v['t0'] + k * C.TRAMO, BOG):%H:%M}"; quienes = f"{hora(b * self.paso)} a {hora(min(len(self.r), (b + 1) * self.paso))}"
        cola = [p for p in self.picos if b * self.paso <= p[0] < (b + 1) * self.paso and (p[1] >= self.piso if self.piso else p[2] >= 4) and self.libre(self.v["t0"] + p[0] * C.TRAMO)]; vistos = []
        lleno = len(self.hechos) >= max(self.enVivo, b + 1); error = None  # ya salió lo del directo: solo entra algo excepcional. Pero si dura más de lo normal, sigue a un clip por tramo
        for p in cola[:3]:
            if sum(bool(self.bueno(t)) for t in vistos) >= 2 or lleno and p[1] < self.vara: break
            try: t = self.juzgar(p, activos)
            except Exception as e: error = e; log(f"{self.slug}: momento perdido:", type(e).__name__, str(e)[:160]); continue
            if t: vistos.append(t)
        if error and not vistos and self.fallos < 3: raise error  # Kick falló: repite el tramo en 5 minutos; a la cuarta sigue con el resto del directo
        for t in sorted(filter(self.bueno, vistos), key=self.valor, reverse=True):
            if len(self.hechos) >= self.tope(b) or n >= 2 or (n == 1 or lleno) and self.juzgados[t][0][1] < self.vara: break
            n += bool(self.entregar(t))
        self.tandas.add(b); self.guardar(); log(f"TANDA {self.slug} {quienes}: {n} clips ({len(cola)} momentos fuertes) · van {len(self.hechos)} de {self.meta}")
        if n and self.v["vivo"]: avisar(f"🎬 {n} clip{'s' * (n > 1)} de {self.nombre}", f"Tramo de {quienes}. Van {len(self.hechos)} de {self.meta}.")

    def tope(self, b): return max(self.meta, b + 1)  # al menos un clip por tramo, dure lo que dure

    def repartir(self, activos, cerrado=False):
        """Hace las tandas que ya se completaron. Si el robot llega tarde, se pone al día desde el primer minuto."""
        n = len(self.r)
        for b in range(n // self.paso + 1):
            ini, fin = b * self.paso, (b + 1) * self.paso
            if b in self.tandas or len(self.hechos) >= self.tope(b): continue
            if any(ini <= (t - self.v["t0"]) / C.TRAMO < fin for t in self.hechos): self.tandas.add(b); continue
            if n >= fin + 12 or cerrado and n - ini >= 120: self.tanda(b, activos)

    def cierre(self, activos):
        """El directo terminó: compara todo de principio a fin y completa la cantidad con lo mejor que quedó por fuera."""
        self.repartir(activos, True); faltan = self.meta - len(self.hechos); nuevos = 0
        cual = lambda t: int((t - self.v["t0"]) // C.TRAMO // self.paso); con = {cual(t) for t in self.hechos}; vacios = {b for b in range(len(self.r) // self.paso + 1) if b not in con and len(self.r) - b * self.paso >= 120}
        primero = {b: next((p for p in self.picos if p[0] // self.paso == b and self.libre(self.v["t0"] + p[0] * C.TRAMO)), None) for b in vacios}; primero = [p for p in primero.values() if p]
        for p in primero + [p for p in self.picos if p not in primero]:  # empieza por los tramos sin clip
            if p in primero: pass
            elif faltan <= 0 or nuevos >= 2 * faltan + len(primero) or sum(bool(self.bueno(t)) for t in self.juzgados) >= 2 * faltan or list(self.juzgados.values()).count(None) >= 8 + len(self.tandas): break
            if not self.libre(self.v["t0"] + p[0] * C.TRAMO): continue
            nuevos += 1
            try: self.juzgar(p, activos)
            except Exception as e: self.juzgados[self.v["t0"] + p[0] * C.TRAMO] = None; log(f"{self.slug}: momento perdido:", type(e).__name__, str(e)[:160])
        tramo = lambda t: int((t - self.v["t0"]) // 1800)
        while faltan > 0:  # lo mejor primero, sin amontonar clips de la misma media hora
            t = max((t for t, j in self.juzgados.items() if j and self.valor(t) > 0), key=lambda t: self.valor(t) + 80 * (cual(t) in vacios - {cual(u) for u in self.hechos}) - 15 * sum(tramo(u) == tramo(t) for u in self.hechos), default=None)
            if t is None: break
            faltan -= bool(self.entregar(t))
        for b in sorted(vacios - {cual(u) for u in self.hechos}):  # ya está la cantidad del día: un tramo vacío solo recibe algo bueno
            t = max((t for t in self.juzgados if cual(t) == b and self.bueno(t)), key=self.valor, default=None)
            if t is not None: self.entregar(t)
        self.soltar(); self.guardar(fin=True); log(f"DIRECTO LISTO: {self.slug} {len(self.hechos)}/{self.meta} clips de {len(self.picos)} momentos en {self.v['largo'] / 3600:.1f} h")
        if self.issue is not None:
            avisar(f"✅ Terminó el directo de {self.nombre}", f"{len(self.hechos)} clips listos en la plataforma.")
            if self.issue: correo("close", self.issue, "--comment", f"Terminó el directo. Quedaron {len(self.hechos)} clips listos: {EDITOR}")


def completar(est, vivos):
    """Una vez al día, de madrugada: si a un creador le faltaron clips en vivo para su meta, pide solo esos de directos pasados (cosecha.yml, aparte)."""
    h = datetime.now(BOG); dia = f"{h:%F}"
    if not 3 <= h.hour < 12 or est.get("relleno", {}).get("dia") == dia or vivos and h.hour < 9: return
    fin = h.replace(hour=3, minute=0, second=0, microsecond=0).timestamp()
    van = {s: sum(len(x.get("clips", [])) for x in est.values() if x["canal"] == s and fin - 86400 <= x["t0"] < fin) for s in D["canales"]}
    faltan = {s: D["clips"][s] - n for s, n in van.items() if s not in vivos and n < D["clips"][s]}; log("clips en vivo del día:", van, "→ completo con directos pasados:", faltan or "nada")
    if faltan:
        r = subprocess.run(["gh", "workflow", "run", "cosecha.yml", "-f", "cuota=" + ",".join(f"{s}={n}" for s, n in faltan.items())], capture_output=True, text=True, timeout=60)
        if r.returncode: log("no pude pedir el relleno:", r.stderr[-150:]); return
    est["relleno"] = {"canal": "", "t0": time.time(), "dia": dia, "fin": True, "clips": [], "pedidos": faltan}; ESTADO.write_text(json.dumps(est, ensure_ascii=False), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--horas", type=float, default=CFG["horas_por_corrida"]); ap.add_argument("--canal", default=""); a = ap.parse_args()
    canales = [a.canal] if a.canal else D["canales"]; fin = time.time() + a.horas * 3600; hoy, t_log, avisado = {}, 0, False
    est = leer_json(ESTADO); est = {k: v for k, v in est.items() if v["t0"] > time.time() - 30 * 86400}
    historia = {**leer_json(C.ESTADO).get("directos", {}), **{k: v for k, v in est.items() if v.get("picos")}}; drive = C.ya_en_drive()
    dia = f"{datetime.now(BOG):%F}"
    if datetime.now(BOG).hour >= 3 and est.get("limpieza", {}).get("dia") != dia:  # una vez al día borra lo de hace más de 2 días
        C.limpiar_drive(); est["limpieza"] = {"canal": "", "t0": time.time(), "dia": dia, "fin": True, "clips": []}; ESTADO.write_text(json.dumps(est, ensure_ascii=False), encoding="utf-8")
    if not a.canal: encargos.en_segundo_plano()
    while time.time() < fin:
        vivos = 0; ocupados = set()
        for slug in canales:
            try: lista = videos(slug)
            except Exception as e: log(f"Kick no respondió por {slug}:", type(e).__name__, str(e)[:80]); ocupados.add(slug); vivos += any(d.slug == slug for d in hoy.values()); continue
            for v in lista:
                if est.get(v["id"], {}).get("fin"): continue
                d = hoy.get(v["id"])
                if not d:
                    d = hoy[v["id"]] = Directo(slug, v, est, historia)
                    d.hechos += [t for t in drive.get(slug, []) if v["t0"] <= t <= v["t0"] + v["largo"] and all(abs(t - u) > 5 for u in d.hechos)]
                d.v.update({k: v[k] for k in ("largo", "vivo")}); vivos += 1; ocupados.add(slug)
                if d.fallos and time.time() - d.t_fallo < 300: continue
                try:
                    d.leer()
                    if v["vivo"]: d.repartir(list(hoy.values()))
                    elif time.time() - v["t0"] - v["largo"] > 180: d.cierre(list(hoy.values()))  # Kick tarda un momento en cerrar el video
                    d.fallos = 0
                except Exception as e:
                    d.fallos += 1; d.t_fallo = time.time(); log(f"{slug}: falló ({d.fallos}):", type(e).__name__, str(e)[:200])
                    if d.fallos >= 6 and not v["vivo"]: d.guardar(fin=True)
        if time.time() - t_log > 600:
            t_log = time.time()
            for d in hoy.values():
                if d.v["vivo"] and d.picos: log(f"{d.slug}: {d.v['largo'] / 3600:.1f} h leídas · {len(d.picos)} momentos · los más fuertes {[p[1] for p in d.picos[:6]]} · clips {len(d.hechos)}")
        if not a.canal: completar(est, ocupados)
        if not vivos:
            if not K.hora_de_guardia(): log("nadie en directo y fuera del horario; termino"); break
            if not avisado: log("nadie en directo; espero y reviso cada minuto"); avisado = True
        else: avisado = False
        time.sleep(CFG["guardia_cada_s"])
    if not a.canal:  # los encargos que falten no esperan al próximo turno
        if encargos.candado.acquire(timeout=900): encargos.candado.release()
        encargos.atender()
    resumen = " · ".join(f"{C.NOMBRES.get(d.slug, d.slug)} {len(d.hechos)}" + (" (sigue en vivo)" if d.v["vivo"] else "") for d in hoy.values()) or "nadie en directo"; log("RESUMEN:", resumen)
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as f: f.write(f"### Directos: {resumen}\n")


if __name__ == "__main__":
    main()

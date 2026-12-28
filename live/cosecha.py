"""Relleno: clips de directos ya grabados. Desde el 28 dic 2026 solo corre cuando el robot de directos (directo.completar) ve que a un
creador le faltaron clips para su meta del día, y saca exactamente esos. Antes era una cosecha diaria de 30.


- Kick (West, Lonche, Chanty, Mazza): lee el chat guardado de los últimos directos, busca dónde se rió más la gente,
  baja solo ese pedazo del video y lo pasa por los mismos jueces del robot en vivo.
- Twitch (AuronPlay): toma los clips que cortó su público, del más visto al menos visto.
Lo ya usado queda en data/cosecha.json, para no repetir.

  python -m live.cosecha                       # la cuota de live/config.json
  python -m live.cosecha --cuota westcol=2     # otra cantidad
"""
import argparse, collections, concurrent.futures as cf, json, math, os, re, statistics, subprocess, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from curl_cffi import requests as creq

from live import clipper as K

CFG, log, BOG = K.CFG, K.log, ZoneInfo("America/Bogota")
ESTADO = K.RAIZ.parent / "data" / "cosecha.json"
NOMBRES = {"westcol": "WestCOL", "lonche": "Lonche", "chanty": "Chanty", "mazzatomas": "Tomás Mazza", "auronplay": "AuronPlay"}
TRAMO = 5
PUESTO = "puesto"  # marca en la nota los clips que entregó el robot de directos (live/directo.py)
RELLENO = "para completar la meta"  # el puente de Drive no los trata como pasados durante su primer día
EN_VIVO = {}
local = threading.local()


def ses():
    if not hasattr(local, "s"): local.s = creq.Session(impersonate="chrome")
    return local.s


def pedir(metodo, url, **kw):
    for i in range(4):
        try:
            r = ses().request(metodo, url, timeout=25, **kw)
            if r.status_code == 429: time.sleep(4 * (i + 1)); continue
            r.raise_for_status(); return r.json()
        except Exception as e:
            if i == 3: raise
            time.sleep(1 + i)
    raise RuntimeError("Kick pidió bajar el ritmo")


def hora(s): return datetime.fromisoformat(s.replace(" ", "T").replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()


# ---------------------------------------------------------------- Kick
def directos(slug, dias=45):
    """Directos grabados y públicos, del más nuevo al más viejo."""
    out = []
    for v in pedir("GET", f"https://kick.com/api/v2/channels/{slug}/videos"):
        x = v.get("video") or {}
        if v.get("is_live") or x.get("is_private") or x.get("is_pruned") or x.get("deleted_at") or not v.get("duration"): continue
        t0 = hora(v["start_time"]); largo = v["duration"] / 1000
        if largo > 1200 and time.time() - t0 < dias * 86400: out.append({"id": x["uuid"], "canal": v["channel_id"], "t0": t0, "largo": largo, "titulo": v.get("session_title") or ""})
    return sorted(out, key=lambda v: -v["t0"])


def leer_chat(v, desde=0):
    """Una muestra del chat cada 5 segundos de todo el directo. Kick entrega hasta unos 25 mensajes por pedido, así que se mide el ritmo, no la cantidad."""
    def uno(k):
        t = v["t0"] + k * TRAMO
        try: d = pedir("GET", f"https://kick.com/api/v2/channels/{v['canal']}/messages", params={"start_time": datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}).get("data") or {}
        except Exception: return k, None
        ms = []
        for m in d.get("messages") or []:
            h = datetime.fromisoformat(m["created_at"].replace("Z", "+00:00")).timestamp() - t
            if 0 <= h < TRAMO: ms.append((h, str((m.get("sender") or {}).get("id") or m.get("user_id") or m["id"]), re.sub(r"\[emote:\d+:([^\]]+)\]", r"\1 ", m.get("content") or "").strip()))
        dura = TRAMO if len(ms) < 22 else max(1.0, max(x[0] for x in ms) + 1)  # si se llenó la página, el tramo medido es más corto
        rie = len({q for _, q, t2 in ms if K.RISA.search(t2)}) * TRAMO / dura; habla = sum(not K.BAILE.search(t2) for _, _, t2 in ms) * TRAMO / dura
        return k, (rie, habla, [t2[:80] for _, _, t2 in ms if t2][:12])
    n = int(v["largo"] // TRAMO) - desde; r = [None] * n; malos = 0
    with cf.ThreadPoolExecutor(8) as ex:
        for k, x in ex.map(uno, range(desde, desde + n)): r[k - desde] = x; malos += x is None
    if malos > n * .3: raise RuntimeError(f"el chat no respondió ({malos} de {n})")
    return r


def buscar_picos(r, cuantos=40):
    """[(tramo, fuerza, risas x lo normal, chat x lo normal, textos)]. Lo normal es la mediana de los 12 minutos de alrededor."""
    risa = [x[0] if x else 0 for x in r]; chat = [x[1] if x else 0 for x in r]; out = []
    for k in range(3, len(r) - 3):
        a, b = max(0, k - 72), min(len(r), k + 72); br = max(1.0, statistics.median(risa[a:b])); bc = max(1.5, statistics.median(chat[a:b]))
        x = (risa[k - 1] + risa[k]) / 2; y = (chat[k - 1] + chat[k]) / 2
        if x < 3: continue
        fuerza = (x - br) / math.sqrt(br + 1) + .25 * max(0, (y - bc) / math.sqrt(bc + 1))  # premia que se rían muchos, no solo que se rían más que antes
        if x / br >= 1.8: out.append((k, round(fuerza, 2), round(x / br, 1), round(y / bc, 1)))
    out.sort(key=lambda p: -p[1]); elegidos = []
    for p in out:
        if all(abs(p[0] - q[0]) * TRAMO > 150 for q in elegidos): elegidos.append(p)
        if len(elegidos) == cuantos: break
    return [[*p, " · ".join(t for j in range(p[0] - 3, p[0] + 2) if r[j] for t in r[j][2])[:700]] for p in elegidos]


def fuente(v):
    if "url" not in v:
        d = pedir("POST", f"https://web.kick.com/api/v1/stream/{v['id']}/playback", json={"video_player": {"player": {}}, "video_session": {}, "user_session": {"non_personalised_ads": True}})
        v["url"] = (d.get("playback_url") or {}).get("vod")
        if not v["url"]: raise RuntimeError("Kick no entregó el video: " + json.dumps(d)[:160])
    return v["url"]


def bajar_pedazo(url, ini, largo, salida):
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-live_start_index", "0", "-ss", f"{max(0, ini):.1f}", "-i", url, "-t", f"{largo:.1f}", "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", str(salida)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode or not Path(salida).exists() or Path(salida).stat().st_size < 100_000: raise RuntimeError("no se pudo bajar el pedazo: " + r.stderr[-160:])


def grito(ruta, t):
    """0 a 5: qué tan fuerte es el golpe de voz cerca de la reacción, contra el volumen normal del pedazo."""
    import numpy as np
    pcm = K._pcm(["-i", str(ruta)]); n = 4000
    if len(pcm) < n * 20: return 0.0
    db = 20 * np.log10(np.sqrt((pcm[:len(pcm) // n * n].reshape(-1, n) ** 2).mean(1)) + 1); a, b = max(0, int((t - 9) * 2)), int((t + 1) * 2)
    return round(float(max(0, min(5, (db[a:b].max() - np.percentile(db, 80)) / 2))), 1) if b > a and len(db[a:b]) else 0.0


# ---------------------------------------------------------------- Twitch
def sin_ia(e, risa, t):
    """Se acabó el cupo gratis de Groq: el momento sale igual, sin titular, si el chat se rió de verdad."""
    if "Groq" not in str(e): raise e
    return {"nota": CFG["nota_minima"], "ini": max(0, t - 13), "fin": t + 7, "tipo": "visual", "titular": "", "texto": "", "fallas": [], "motivo": f"Se acabó el cupo gratis de la IA. El chat se rió {risa:.0f} veces más de lo normal: mírelo y póngale usted el titular"}


def clips_twitch(canal):
    """Clips del público: primero los de la semana y, si no alcanzan, los del mes. Ya vienen del más visto al menos visto."""
    vistos, out = set(), []
    for rango in ("7d", "30d"):
        r = subprocess.run(["yt-dlp", "--flat-playlist", "-J", "--playlist-end", "60", f"https://www.twitch.tv/{canal}/clips?filter=clips&range={rango}"], capture_output=True, text=True, timeout=180)
        if r.returncode: log("Twitch:", r.stderr[-200:]); continue
        for e in json.loads(r.stdout).get("entries") or []:
            if e["id"] not in vistos: vistos.add(e["id"]); out.append({"id": e["id"], "url": e["url"], "titulo": e.get("title") or "", "vistas": e.get("view_count") or 0, "dur": e.get("duration") or 30, "t": e.get("timestamp") or time.time()})
    return out


# ---------------------------------------------------------------- entrega
def ya_en_drive():
    """Horas de los clips que ya están en Drive, para no repetir lo que sacó el robot en vivo."""
    out = collections.defaultdict(list)
    try:
        for c in creq.get(os.environ["DRIVE_WEBHOOK"], timeout=90).json()["clips"]:
            m = re.match(r"(\w+?)_(\d{8}_\d{6})_", c["name"])
            if m: out[m[1]].append(datetime.strptime(m[2], "%Y%m%d_%H%M%S").replace(tzinfo=BOG).timestamp())
            if m and f"· {PUESTO} " in (c.get("note") or "") and time.time() - c["t"] / 1000 < 20 * 3600: EN_VIVO[m[1]] = EN_VIVO.get(m[1], 0) + 1
    except Exception as e: log("no pude leer el Drive:", type(e).__name__)
    return out


def limpiar_drive():
    """Pide al puente de Drive que borre los clips de más de 2 días (los días están fijos en live/drive_apps_script.js)."""
    try:
        r = creq.post(os.environ["DRIVE_WEBHOOK"], data=json.dumps({"limpiar": True}).encode(), headers={"Content-Type": "application/json"}, timeout=340, allow_redirects=True).json()
        log(f"limpieza de Drive: {r.get('borrados')} clips viejos borrados, {r.get('mb')} MB libres" + (f", {r['fallaron']} fallaron" if r.get("fallaron") else "") if r.get("ok") and "borrados" in r else f"limpieza de Drive: respuesta rara {str(r)[:120]}")
    except Exception as e: log("limpieza de Drive:", type(e).__name__, str(e)[:120])


def subir(slug, t, v, ancho, encabezado, fuente_txt, probar):
    nombre = f"{slug}_{datetime.fromtimestamp(t, BOG):%Y%m%d_%H%M%S}"; ruta = ancho.with_name(nombre + ".mp4")
    if not K.Grabador.recortar(ancho, v["ini"], v["fin"], ruta): log("no se pudo recortar", nombre); return False
    limpio = re.sub(r"[^\w\s-]", "", v.get("titular") or "sin titular").strip().replace(" ", "_")[:60]
    nota = f"{encabezado}\n{'Nota ' + str(v['nota']) + '/100' if v['nota'] >= 40 else 'Sin nota: lo escogió el público'} · {fuente_txt} · canal {slug}\n{v.get('motivo', '')}\n{v.get('texto', '')[:600]}"
    ok = K.a_drive(ruta, f"{'PRUEBA_' if probar else ''}{nombre}_{v['nota']}_{limpio}.mp4", nota); ruta.unlink(missing_ok=True); return ok


class Kick:
    """Va entregando clips de un canal, del mejor momento al peor."""

    def __init__(self, slug, meta, est, probar):
        self.slug, self.meta, self.est, self.probar = slug, meta, est, probar; self.n = self.intentos = 0; self.reserva = []; self.cola = []; self.tope = max(3, math.ceil(meta * 2.4))
        self.dir = Path("cosecha") / slug; self.dir.mkdir(parents=True, exist_ok=True)

    def preparar(self, drive):
        usados = self.est["usados"].setdefault(self.slug, []); listos = 0
        usados += [int(t) for t in drive.get(self.slug, []) if not any(abs(t - u) < 5 for u in usados)]  # el Drive se vacía a los 2 días: se anotan los del robot en vivo para no repetirlos
        for v in directos(self.slug):
            if listos >= self.meta * 5: break  # ya hay momentos de sobra
            try: fuente(v)  # Kick borra las grabaciones viejas pero las sigue mostrando en la lista
            except Exception as e: log(f"{self.slug}: Kick ya no tiene el directo del {datetime.fromtimestamp(v['t0'], BOG):%d/%m} ({str(e)[:40]}); lo salto"); continue
            if v["id"] not in self.est["directos"]:
                try: r = leer_chat(v); p = buscar_picos(r)
                except Exception as e: log(f"{self.slug}: no pude leer el chat de «{v['titulo'][:40]}»:", str(e)[:120]); continue
                self.est["directos"][v["id"]] = {"t0": v["t0"], "canal": self.slug, "picos": p}; log(f"{self.slug} · {datetime.fromtimestamp(v['t0'], BOG):%d/%m} · {v['largo'] / 3600:.1f} h · {len(p)} momentos, el más fuerte x{p[0][2] if p else 0}")
            for p in self.est["directos"][v["id"]]["picos"]:
                t = v["t0"] + p[0] * TRAMO
                if any(abs(t - u) < 75 for u in usados + drive.get(self.slug, [])): continue
                edad = (time.time() - t) / 86400; self.cola.append((p[1] * math.exp(-edad / 12), t, p, v)); listos += 1
        self.cola.sort(key=lambda q: -q[0])

    def paso(self):
        """Prueba un momento. Devuelve False cuando no hay más que hacer."""
        if self.n >= self.meta or not self.cola or self.intentos >= self.tope: return False
        _, t, p, v = self.cola.pop(0); self.intentos += 1; self.est["usados"][self.slug].append(int(t)); ancho = self.dir / f"{int(t)}.mp4"
        try:
            rel = p[0] * TRAMO - CFG["retraso_chat"]; ini = max(0, rel - 62); bajar_pedazo(fuente(v), ini, 80, ancho); tr = rel - ini
            det = {"risa": p[2], "grito": grito(ancho, tr), "chat": p[3]}
            try: x = K.auditar(ancho, NOMBRES[self.slug], p[4], tr, p[2], det)
            except RuntimeError as e: x = sin_ia(e, p[2], tr)
            pasa = x["nota"] >= CFG["nota_minima"]
            log(("✅ " if pasa else "· reserva: ") + K.linea(f"{self.slug} {datetime.fromtimestamp(t, BOG):%d/%m %H:%M} risas x{p[2]}", x))
            if pasa: self.n += bool(self.entregar(t, x, ancho, det))
            elif x.get("musica") is not True and len(x.get("texto", "").split()) >= 7 and x.get("ini") is not None: self.reserva.append((x.get("previa", 0) + 6 * x.get("real", 0) + 4 * min(p[2], 8), t, x, ancho, det)); return True
        except Exception as e: log(f"{self.slug}: momento perdido:", type(e).__name__, str(e)[:200])
        ancho.unlink(missing_ok=True); return True

    def entregar(self, t, x, ancho, det, dudoso=False):
        tit = x.get("titular") or "👀 Chiste visual, sin titular"
        return subir(self.slug, t, x, ancho, ("🟡 Dudoso: " if dudoso else "") + tit, f"{RELLENO} · del directo del {datetime.fromtimestamp(t, BOG):%d/%m} · risas x{det['risa']} · gritos {det['grito']}/5 · chat x{det['chat']}", self.probar)

    def cerrar(self):
        """Completa la cuota con lo mejor de lo que no convenció, marcado como dudoso."""
        for _, t, x, ancho, det in sorted(self.reserva, key=lambda r: -r[0]):
            if self.n < self.meta: self.n += bool(self.entregar(t, x, ancho, det, True))
            ancho.unlink(missing_ok=True)
        self.reserva = []


class Twitch(Kick):
    donde = "Twitch"

    def preparar(self, drive):
        usados = set(self.est["usados"].setdefault(self.slug, [])); self.cola = [c for c in clips_twitch(self.slug) if c["id"] not in usados and 7 <= c["dur"] <= 62]
        log(f"{self.slug}: {len(self.cola)} clips del público sin usar" + (f", el más visto con {self.cola[0]['vistas']} vistas" if self.cola else ""))

    def paso(self):
        if self.n >= self.meta or not self.cola or self.intentos >= self.tope: return False
        c = self.cola.pop(0); self.intentos += 1; self.est["usados"][self.slug].append(c["id"]); ancho = self.dir / f"{self.intentos}.mp4"
        try:
            r = subprocess.run(["yt-dlp", "-q", "-f", "b[height<=1080]/b", "-o", str(ancho), "--force-overwrites", c["url"]], capture_output=True, text=True, timeout=240)
            if not ancho.exists(): raise RuntimeError(r.stderr[-160:])
            x = K.auditar(ancho, NOMBRES[self.slug], f"(clip que cortó el público; lo tituló «{c['titulo'][:80]}» y tiene {c['vistas']} vistas)", c["dur"] * .7, 0, None)
            if x.get("musica") is True: log(f"{self.slug}: «{c['titulo'][:40]}» es música; lo salto")
            else:
                if x["nota"] < CFG["nota_minima"]: x.update(ini=0.0, fin=float(c["dur"]))  # el público ya lo escogió: va completo
                tit = x.get("titular") or c["titulo"]; log(f"✅ {self.slug} {c['vistas']} vistas · juez {x['nota']} · {tit}")
                self.n += bool(subir(self.slug, c["t"], x, ancho, tit, f"{RELLENO} · clip del público en {self.donde} con {c['vistas']} vistas («{c['titulo'][:60]}»)", self.probar))
        except Exception as e: log(f"{self.slug}: clip perdido:", type(e).__name__, str(e)[:200])
        ancho.unlink(missing_ok=True); return True


def clips_kick(canal):
    """Clips que cortó el público en Kick durante el último mes, del más visto al menos visto."""
    d = pedir("GET", f"https://kick.com/api/v2/channels/{canal}/clips", params={"cursor": 0, "sort": "view", "time": "month"}).get("clips") or []
    return [{"id": c["id"], "url": c["clip_url"], "titulo": c.get("title") or "", "vistas": c.get("views") or 0, "dur": c.get("duration") or 30, "t": hora(c["created_at"])} for c in d if c.get("clip_url") and c.get("privacy") == "public"]


class PublicoKick(Twitch):
    """Repuesto para cuando a un canal de Kick no le alcanzan sus grabaciones (Lonche pasa semanas sin transmitir)."""
    donde = "Kick"

    def preparar(self, drive):
        usados = self.est["usados"].setdefault(self.slug, []); self.cola = [c for c in clips_kick(self.slug) if c["id"] not in usados and 7 <= c["dur"] <= 75]
        log(f"{self.slug}: completo con clips del público en Kick, {len(self.cola)} sin usar")


def repuesto(c, est, probar):
    """Pide los que le faltan a un canal de Kick a los clips del público. Se anotan aparte: los de Kick se anotan por hora y estos por nombre."""
    otro = {"usados": {c.slug: est["usados"].setdefault(c.slug + " público", [])}}
    try:
        p = PublicoKick(c.slug, c.meta - c.n, otro, probar); p.preparar({})
        while p.paso(): pass
        c.n += p.n
    except Exception as e: log(f"{c.slug}: sin clips del público:", type(e).__name__, str(e)[:160])


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--cuota", default=""); ap.add_argument("--probar", action="store_true"); a = ap.parse_args()
    cuota = {k: int(n) for k, n in (x.split("=") for x in a.cuota.replace(" ", "").split(",") if x)} or CFG["cosecha"]
    if a.probar: cuota = {k: 1 for k in cuota}
    CFG["mb_max"] = CFG.get("cosecha_mb", 14)
    try: est = json.loads(ESTADO.read_text(encoding="utf-8"))
    except Exception: est = {"usados": {}, "directos": {}}
    drive = ya_en_drive()
    try:
        for k, v in json.loads((ESTADO.parent / "directo.json").read_text(encoding="utf-8")).items():
            if v.get("fin") and v.get("picos") and k not in est["directos"]: est["directos"][k] = {"t0": v["t0"], "canal": v["canal"], "picos": v["picos"]}  # el robot de directos ya leyó ese chat
            u = est["usados"].setdefault(v["canal"], []) if v.get("canal") else []; u += [int(t) for t in v.get("clips", []) if v.get("canal") and not any(isinstance(q, int) and abs(t - q) < 5 for q in u)]  # no repetir lo que ya salió en vivo
    except Exception as e: log("no pude leer el estado de los directos:", type(e).__name__)
    if EN_VIVO and not a.cuota and not a.probar: cuota = {k: max(0, n - EN_VIVO.get(k, 0)) for k, n in cuota.items()}; log("ya entregados por el robot de directos:", EN_VIVO, "→ faltan", cuota)
    canales = [(Twitch if s == "auronplay" else Kick)(s, n, est, a.probar) for s, n in cuota.items()]
    if not a.probar: limpiar_drive()
    for c in canales:
        try: c.preparar(drive)
        except Exception as e: log(f"{c.slug}: no pude preparar:", type(e).__name__, str(e)[:200])
    vivos = list(canales); fin = time.time() + 4.6 * 3600
    while vivos and time.time() < fin: vivos = [c for c in vivos if c.paso()]  # un turno por canal: si algo se corta, hay clips de todos
    for c in canales:
        if type(c) is Kick and c.n < c.meta: repuesto(c, est, a.probar)
        c.cerrar()
    faltan = sum(c.meta - c.n for c in canales); metas = {c.slug: c.meta for c in canales}
    for c in canales:  # si a uno no le alcanzó, los demás completan el total del día, en orden de prioridad
        if a.cuota or faltan <= 0 or c.n < c.meta or not c.cola: continue  # con cantidades pedidas, a nadie se le pasa de la suya
        log(f"faltan {faltan}: los completo con {c.slug}"); antes = c.n; c.meta += faltan; c.tope = c.intentos + math.ceil(faltan * 2.4)
        while time.time() < fin and c.paso(): pass
        c.cerrar(); faltan -= c.n - antes
    corte = time.time() - 50 * 86400
    est["directos"] = {k: v for k, v in est["directos"].items() if v["t0"] > corte}
    est["usados"] = {k: v[-400:] for k, v in est["usados"].items()}
    if not a.cuota: est["dia"] = f"{datetime.now(BOG):%F}"  # el workflow lo mira para no repetir la cosecha del día
    if not a.probar: ESTADO.write_text(json.dumps(est, ensure_ascii=False), encoding="utf-8")
    resumen = " · ".join(f"{NOMBRES.get(c.slug, c.slug)} {c.n}/{metas[c.slug]}" for c in canales); log("COSECHA:", resumen)
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as f: f.write(f"### Cosecha: {resumen}\n")


if __name__ == "__main__":
    main()

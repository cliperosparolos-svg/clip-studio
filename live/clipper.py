"""Clipper en vivo de Kick para GIGA CLIPS.

Graba el directo de un canal, escucha el chat y, cuando el chat explota
(risas, "clip", emotes), corta el momento y lo manda a Drive.

Uso:
  python -m live.clipper --canal westcol            # trabaja mientras haya directo
  python -m live.clipper --canal westcol --probar   # solo revisa que todo conecte
"""
import argparse, asyncio, base64, collections, json, os, re, shutil, statistics, subprocess, sys, threading, time, urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from curl_cffi import requests as creq

RAIZ = Path(__file__).resolve().parent
CFG = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))
RISA = re.compile(r"(ja){2,}|(je){2,}|jsj|xd+\b|lol|kekw|lul|omegalul|😂|🤣|💀|clip|clipp|nooo+|wtf|que es eso|jaja", re.I)
SEG = 6  # segundos por pedazo de grabación


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def canal_info(slug):
    r = creq.get(f"https://kick.com/api/v2/channels/{slug}", impersonate="chrome", timeout=20)
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------- grabación
class Grabador:
    """ffmpeg copia el directo en pedazos de 6 s; así se puede recortar cualquier momento reciente."""

    def __init__(self, url, carpeta):
        self.dir = Path(carpeta).resolve(); self.dir.mkdir(parents=True, exist_ok=True)
        self.t0 = time.time()
        self.p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10",
                                   "-i", url, "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-f", "segment", "-segment_time", str(SEG),
                                   "-reset_timestamps", "1", str(self.dir / "s%06d.ts")])

    def vivo(self):
        return self.p.poll() is None

    def limpiar(self, conservar_s=240):
        """Borra pedazos viejos para no llenar el disco del servidor."""
        n = int((time.time() - self.t0 - conservar_s) / SEG)
        for f in sorted(self.dir.glob("s*.ts")):
            if int(f.stem[1:]) < n: f.unlink(missing_ok=True)

    def cortar(self, ini, fin, salida):
        """ini/fin en segundos desde que empezó la grabación."""
        a, b = int(ini // SEG), int(fin // SEG)
        partes = [self.dir / f"s{i:06d}.ts" for i in range(max(0, a), b + 1) if (self.dir / f"s{i:06d}.ts").exists()]
        if len(partes) < 2: return False
        lista = Path(salida).with_suffix(".lista"); lista.write_text("".join(f"file '{p}'\n" for p in partes))
        dur = fin - ini; off = max(0.0, ini - a * SEG)
        # se recomprime a H.264 para que pese poco y lo acepte el editor y Drive
        tope = int(min(8_000_000, CFG["mb_max"] * 8_000_000 / dur * 0.9))
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-ss", f"{off:.2f}", "-t", f"{dur:.2f}",
                            "-vf", "scale=-2:'min(1080,ih)'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-maxrate", str(tope), "-bufsize", str(tope * 2),
                            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(salida)])
        lista.unlink(missing_ok=True)
        return r.returncode == 0 and Path(salida).exists()


# ---------------------------------------------------------------- chat
class Chat:
    """Lee el chat completo por la API pública de Kick y mide su ritmo con la hora exacta de cada mensaje.

    La lista de últimos mensajes trae solo 25 y se renueva cada ~10 s, así que contar mensajes nuevos
    da siempre lo mismo. Por eso se retrocede con el cursor hasta empatar con lo ya leído.
    """
    TRAMO = 5  # segundos por barra

    def __init__(self, channel_id):
        self.channel_id = channel_id
        self.msgs = {}  # id -> (hora, puntos, texto)
        self.total = 0
        self.revisado = 0  # último tramo ya evaluado
        self.lock = threading.Lock()
        self.ses = creq.Session(impersonate="chrome")

    def _pagina(self, cursor=""):
        r = self.ses.get(f"https://kick.com/api/v2/channels/{self.channel_id}/messages", params={"cursor": cursor} if cursor else None, timeout=15)
        if r.status_code == 429: raise RuntimeError("Kick pidió bajar el ritmo")
        r.raise_for_status()
        d = r.json().get("data") or {}
        return d.get("messages") or [], str(d.get("cursor") or "")

    def leer(self):
        cursor, primera = "", not self.msgs
        for _ in range(50 if primera else 12):  # al arrancar lee minutos anteriores, para saber qué es normal
            arr, sig = self._pagina(cursor)
            empata = False
            with self.lock:
                for m in arr:
                    if m["id"] in self.msgs: empata = True; continue
                    txt = m.get("content") or ""
                    pts = 1 + (2 if RISA.search(txt) else 0) + min(2, txt.count("[emote:"))
                    t = datetime.fromisoformat(m["created_at"].replace("Z", "+00:00")).timestamp()
                    self.msgs[m["id"]] = (t, pts, re.sub(r"\[emote:\d+:([^\]]+)\]", r"\1", txt)); self.total += 1
            if empata or not arr or not sig or sig == cursor: break
            cursor = sig
        with self.lock:
            if self.msgs:
                lim = max(v[0] for v in self.msgs.values()) - 720
                self.msgs = {k: v for k, v in self.msgs.items() if v[0] >= lim}

    async def escuchar(self, parar):
        while not parar.is_set():
            espera = 5
            try: await asyncio.to_thread(self.leer)
            except Exception as e: log("chat:", type(e).__name__, str(e)[:80]); espera = 15
            await asyncio.sleep(espera)

    def razones(self):
        """[(hora, veces más rápido que lo normal)] de los tramos nuevos y completos, y el ritmo normal por segundo."""
        with self.lock: vals = [(v[0], v[1]) for v in self.msgs.values()]
        if not vals: return [], 0
        b = collections.Counter()
        for t, p in vals: b[int(t // self.TRAMO)] += p
        ini, fin = min(b), max(b)  # el último tramo puede estar incompleto: no se evalúa
        if fin - ini < 24: return [], 0  # hacen falta 2 minutos para saber qué es normal
        base = max(0.2 * self.TRAMO, statistics.median(b[k] for k in range(ini + 1, fin)))
        out = [((k + 1) * self.TRAMO, (b[k - 1] + b[k]) / 2 / base) for k in range(max(ini + 2, self.revisado + 1), fin)]
        self.revisado = max(self.revisado, fin - 1)
        return out, base / self.TRAMO

    def textos(self, desde, hasta):
        with self.lock: v = sorted(x for x in self.msgs.values() if desde <= x[0] <= hasta)
        return "\n".join(x[2] for x in v)


# ---------------------------------------------------------------- titulares y Drive
def transcribir(ruta):
    """Lo que se dice en el clip (Groq whisper). Devuelve '' si no se puede."""
    key = os.environ.get("GROQ_API_KEY")
    if not key: return ""
    audio = Path(ruta).with_suffix(".mp3")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio)], check=True)
        lim = "gigaclips7f3a"
        campos = "".join(f'--{lim}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in
                         {"model": "whisper-large-v3-turbo", "language": "es", "response_format": "json"}.items())
        cuerpo = (campos + f'--{lim}\r\nContent-Disposition: form-data; name="file"; filename="a.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n').encode() \
            + audio.read_bytes() + f"\r\n--{lim}--\r\n".encode()
        req = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", data=cuerpo, method="POST",
                                     headers={"Authorization": "Bearer " + key, "Content-Type": f"multipart/form-data; boundary={lim}", "User-Agent": "giga-clips"})
        return json.loads(urllib.request.urlopen(req, timeout=90).read()).get("text", "").strip()
    except Exception as e:
        log("transcripción:", type(e).__name__, str(e)[:100]); return ""
    finally:
        audio.unlink(missing_ok=True)


def titular(canal, dicho, chat_txt):
    key = os.environ.get("GROQ_API_KEY")
    if not key or not (dicho or chat_txt): return None
    prompt = (f"Clip de 40 segundos del directo de {canal} en Kick. Personas que suelen aparecer: {CFG['nombres']}.\n\n"
              f"LO QUE SE DICE EN EL CLIP (transcripción automática, puede tener errores):\n{dicho[:2500] or '(no se entendió)'}\n\n"
              f"REACCIÓN DEL CHAT:\n{chat_txt[:1200]}\n\n"
              "Escribe UN titular tipo noticia en español de Colombia, de 4 a 9 palabras, con la fórmula quién + qué pasó, concreto "
              "(ej: 'WestCOL le hace un regalo a Sami'). Cuenta solo lo que se dice en el clip; no inventes hechos ni acuses a nadie. "
              "Si no es claro quién habla, usa el nombre del canal. Nada genérico como 'provoca polémica'. Sin comillas ni hashtags. Responde solo el titular.")
    for model in ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
        try:
            req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions", method="POST",
                                         headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "giga-clips"},
                                         data=json.dumps({"model": model, "temperature": 0.6, "max_tokens": 1500, "messages": [{"role": "user", "content": prompt}]}).encode())
            t = json.loads(urllib.request.urlopen(req, timeout=60).read())["choices"][0]["message"]["content"].strip().strip('"').splitlines()[0]
            if 3 < len(t) < 90: return t
        except Exception as e:
            log("groq:", e)
    return None


def a_drive(ruta, nombre, nota):
    url = os.environ.get("DRIVE_WEBHOOK")
    if not url: log("sin DRIVE_WEBHOOK: el clip queda solo en GitHub"); return False
    body = json.dumps({"name": nombre, "mime": "video/mp4", "note": nota, "data": base64.b64encode(Path(ruta).read_bytes()).decode()}).encode()
    for i in range(3):
        try:
            r = creq.post(url, data=body, headers={"Content-Type": "application/json"}, timeout=300, allow_redirects=True)
            if r.status_code == 200 and '"ok":true' in r.text.replace(" ", ""):
                log("subido a Drive:", nombre); return True
            log("Drive respondió", r.status_code, r.text[:150])
        except Exception as e:
            log("Drive error:", e)
        time.sleep(10 * (i + 1))
    return False


# ---------------------------------------------------------------- repetidos
def _pcm(args):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-loglevel", "error", *args, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True, timeout=60)
    return np.frombuffer(r.stdout, dtype=np.int16).astype("float32")


def parecido(corto, largo):
    """Correlación normalizada máxima: cerca de 1 si `corto` suena dentro de `largo`, cerca de 0 si son audios distintos."""
    import numpy as np
    if len(corto) < 8000 * 4 or len(largo) <= len(corto) or corto.std() < 1: return 0.0
    c = corto - corto.mean(); l = largo - largo.mean(); n = len(c)
    f = 1 << (len(l) + n).bit_length()
    x = np.fft.irfft(np.fft.rfft(l, f) * np.conj(np.fft.rfft(c, f)), f)[:len(l) - n + 1]
    ac = np.concatenate([[0.0], np.cumsum(l.astype("float64") ** 2)]); e = np.sqrt(np.maximum(ac[n:] - ac[:-n], 1))
    return float(np.max(x / (e * np.sqrt((c.astype("float64") ** 2).sum()))))


def es_el_mismo_directo(rec, principal):
    """True si este canal está pasando la misma señal que el canal principal (pasa cuando salen juntos)."""
    try:
        info = canal_info(principal)
        if not info.get("livestream"): return False
        otro = _pcm(["-i", info["playback_url"], "-t", "10"])
        time.sleep(2 * SEG)  # el otro canal puede ir unos segundos atrás
        partes = sorted(rec.dir.glob("s*.ts"))[:-1][-14:]
        mio = _pcm(["-i", "concat:" + "|".join(map(str, partes))])
        r = parecido(otro, mio); log(f"parecido con {principal}: {r:.2f}")
        return r > 0.6
    except Exception as e:
        log("no pude comparar canales:", type(e).__name__, str(e)[:100]); return False


# ---------------------------------------------------------------- bucle principal
def procesar(rec, chat, slug, outdir, p):
    """Corta el momento, le pone titular y lo sube. p = (hora del pico, cuántas veces más rápido)."""
    try:
        principal = CFG["canales"][0]
        if slug != principal and es_el_mismo_directo(rec, principal):
            log(f"{slug} está pasando el mismo directo que {principal}: ese momento sale de allá, aquí no lo repito"); return False
        t_pico = p[0] - rec.t0 - CFG["retraso_chat"]
        ini, fin = max(0, t_pico - CFG["segundos_antes"]), t_pico + CFG["segundos_despues"]
        nombre = f"{slug}_{datetime.fromtimestamp(p[0], ZoneInfo('America/Bogota')):%Y%m%d_%H%M%S}"
        ruta = outdir / f"{nombre}.mp4"
        if not rec.cortar(ini, fin, ruta): log("no se pudo cortar", nombre); return False
        txt = chat.textos(p[0] - 20, p[0] + 5)
        dicho = transcribir(ruta)
        tit = titular({"westcol": "WestCOL", "chanty": "Chanty"}.get(slug, slug), dicho, txt) or ""
        nota = f"{tit}\nPico de chat x{p[1]:.1f} · canal {slug}\n{dicho[:600]}"
        (outdir / f"{nombre}.txt").write_text(nota, encoding="utf-8")
        limpio = re.sub(r"[^\w\s-]", "", tit).strip().replace(" ", "_")[:60]
        a_drive(ruta, f"{nombre}{'_' + limpio if limpio else ''}.mp4", nota)
        log(f"✂️ clip: {ruta.name} · {tit}"); return True
    except Exception as e:
        log("error procesando clip:", type(e).__name__, str(e)[:120]); return False


async def trabajar(slug, horas, probar):
    info = canal_info(slug)
    chat_id = info["chatroom"]["id"]; ls = info.get("livestream")
    log(f"{slug}: seguidores={info.get('followers_count')} en_vivo={bool(ls)} chat={chat_id}")
    if not ls:
        log("no está en vivo; termino"); return 0
    url = info["playback_url"]
    outdir = Path("out_live") / slug; outdir.mkdir(parents=True, exist_ok=True)
    rec = Grabador(url, Path("rec") / slug)
    chat = Chat(info["id"]); parar = asyncio.Event()
    tarea = asyncio.create_task(chat.escuchar(parar))
    fin_trabajo = time.time() + (60 if probar else horas * 3600)
    n_clips, pendientes, trabajos, candidato = 0, [], [], None
    # el umbral sube con cada clip y baja solo con el tiempo: así salen los mejores momentos y no decenas
    umbral, ultimo_clip, mayor, t_log = CFG["factor_pico"], 0.0, 0.0, 0.0

    try:
        while time.time() < fin_trabajo:
            await asyncio.sleep(5)
            now = time.time()
            if not rec.vivo():
                log("la grabación paró (fin del directo o caída); reviso de nuevo")
                await asyncio.sleep(10)
                try: info = canal_info(slug)
                except Exception as e: log("Kick no respondió:", e); continue
                if not info.get("livestream"): break
                rec = Grabador(info["playback_url"], Path("rec") / f"{slug}_{int(now)}")
                continue
            umbral = max(CFG["umbral_min"], umbral - CFG["baja_por_minuto"] * 5 / 60)
            nuevos, base = chat.razones()
            for t, x in nuevos:
                mayor = max(mayor, x)
                if candidato and x > candidato[1]: candidato = (t, x)
                elif not candidato and x >= umbral and t - ultimo_clip > CFG["espera_entre_clips"] and t - rec.t0 > CFG["segundos_antes"]: candidato = (t, x)
                if candidato and t - candidato[0] >= 10:  # ya pasó el punto más alto
                    log(f"🔥 pico de chat: {candidato[1]:.1f} veces lo normal")
                    pendientes.append(candidato); ultimo_clip = candidato[0]; umbral = min(CFG["umbral_max"], umbral + CFG["sube_por_clip"]); candidato = None
            if now - t_log >= (10 if probar else 60):
                t_log = now
                log(f"chat {chat.total} mensajes · normal {base:.1f} puntos/s · mayor pico x{mayor:.1f} · umbral x{umbral:.1f} · pedazos {len(list(rec.dir.glob('s*.ts')))}"); mayor = 0.0
            for p in list(pendientes):
                if now - p[0] >= CFG["segundos_despues"] + 2 * SEG:  # espera a que ese pedazo termine de grabarse
                    pendientes.remove(p)
                    # en otro hilo, para no dejar de leer el chat mientras corta y sube
                    trabajos.append(asyncio.create_task(asyncio.to_thread(procesar, rec, chat, slug, outdir, p))); n_clips += 1
            rec.limpiar()
        if probar:
            prueba = outdir / "prueba.mp4"
            ok = rec.cortar(5, 25, prueba)
            log("PRUEBA: chat mensajes =", chat.total, "| clip de prueba =", ok, prueba.stat().st_size if ok else 0)
            if ok and os.environ.get("DRIVE_WEBHOOK"): a_drive(prueba, f"PRUEBA_{slug}.mp4", "Prueba del clipper en vivo")
    finally:
        hechos = sum(r is True for r in await asyncio.gather(*trabajos, return_exceptions=True))
        parar.set(); tarea.cancel(); rec.p.terminate()
    return hechos


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--canal", required=True)
    ap.add_argument("--horas", type=float, default=CFG["horas_por_corrida"])
    ap.add_argument("--probar", action="store_true")
    a = ap.parse_args()
    n = asyncio.run(trabajar(a.canal, a.horas, a.probar))
    log("clips hechos:", n)
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as f:
        f.write(f"### {a.canal}: {n} clips\n")


if __name__ == "__main__":
    main()

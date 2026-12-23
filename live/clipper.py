"""Clipper en vivo de Kick para GIGA CLIPS.

Graba el directo de un canal, escucha el chat y, cuando el chat explota
(risas, "clip", emotes), corta el momento y lo manda a Drive.

Uso:
  python -m live.clipper --canal westcol            # trabaja mientras haya directo
  python -m live.clipper --canal westcol --probar   # solo revisa que todo conecte
"""
import argparse, asyncio, base64, collections, json, os, re, shutil, statistics, subprocess, sys, threading, time, urllib.error, urllib.request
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
        """Une los pedazos de ese rato, sin recomprimir. ini/fin en segundos desde que empezó la grabación."""
        a, b = int(ini // SEG), int(fin // SEG)
        partes = [f for f in (self.dir / f"s{i:06d}.ts" for i in range(max(0, a), b + 1)) if f.exists()]
        if len(partes) < 2: return False
        lista = Path(salida).with_suffix(".lista"); lista.write_text("".join(f"file '{p}'\n" for p in partes))
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", "-movflags", "+faststart", str(salida)])
        lista.unlink(missing_ok=True)
        return r.returncode == 0 and Path(salida).exists()

    @staticmethod
    def recortar(origen, ini, fin, salida):
        """Corte exacto, volumen parejo (-14 LUFS, como TikTok) y peso controlado."""
        dur = fin - ini; tope = int(min(6_000_000, CFG["mb_max"] * 8_000_000 / dur * 0.9))
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{ini:.2f}", "-i", str(origen), "-t", f"{dur:.2f}",
                            "-vf", "scale=-2:'min(1080,ih)',fps=30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-maxrate", str(tope), "-bufsize", str(tope * 2),
                            "-pix_fmt", "yuv420p", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(salida)])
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
def groq(ruta_api, cuerpo, tipo):
    """Llama a Groq; si pide esperar (429), espera y reintenta."""
    for i in range(4):
        req = urllib.request.Request("https://api.groq.com/openai/v1/" + ruta_api, data=cuerpo, method="POST",
                                     headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"], "Content-Type": tipo, "User-Agent": "giga-clips"})
        try: return json.loads(urllib.request.urlopen(req, timeout=120).read())
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == 3: raise RuntimeError(f"Groq {e.code}: {e.read()[:160]!r}")
            time.sleep(min(60, float(e.headers.get("retry-after") or 20) + 1))


def transcribir(ruta):
    """Frases con tiempo y confianza: ([{s, e, t, conf}], [{w, s, e}])."""
    audio = Path(ruta).with_suffix(".mp3")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio)], check=True)
        lim = "gigaclips7f3a"
        campos = [("model", "whisper-large-v3"), ("language", "es"), ("response_format", "verbose_json"), ("prompt", CFG["vocabulario"]),
                  ("timestamp_granularities[]", "word"), ("timestamp_granularities[]", "segment")]
        cuerpo = ("".join(f'--{lim}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in campos)
                  + f'--{lim}\r\nContent-Disposition: form-data; name="file"; filename="a.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n').encode() \
            + audio.read_bytes() + f"\r\n--{lim}--\r\n".encode()
        j = groq("audio/transcriptions", cuerpo, f"multipart/form-data; boundary={lim}")
        frases = [{"s": x["start"], "e": x["end"], "t": x["text"].strip(), "conf": x.get("avg_logprob", 0)} for x in j.get("segments") or []
                  if x.get("no_speech_prob", 0) < 0.7 and x.get("compression_ratio", 1) < 2.6 and x["text"].strip()]
        dentro = lambda w: any(f["s"] - 0.3 <= w["start"] <= f["e"] + 0.3 for f in frases)
        return frases, [{"w": w["word"].strip(), "s": w["start"], "e": w["end"]} for w in j.get("words") or [] if dentro(w)]
    finally:
        audio.unlink(missing_ok=True)


# ---------------------------------------------------------------- juez
CRITERIOS = {"entiende": 20, "gancho": 20, "emocion": 25, "tema": 20, "remate": 15}


def juzgar(canal, frases, chat_txt, t_reaccion, total):
    """La IA decide si el momento vale la pena, dónde empieza, dónde termina y cómo se titula."""
    guion = "\n".join(f"[{f['s']:.1f}-{f['e']:.1f}] {f['t']}" for f in frases)
    prompt = f"""Eres el editor jefe de una cuenta de TikTok de clips de streamers colombianos de Kick. Eres exigente: de cada 10 momentos solo publicas 2 o 3.
Directo de {canal}. Personas que suelen aparecer: {CFG['nombres']}.

TRANSCRIPCIÓN (segundos; automática, puede tener errores), {total:.0f} s en total:
{guion}

CHAT EN ESE MOMENTO:
{chat_txt[:1200]}

El chat reaccionó a algo que pasó cerca del segundo {t_reaccion:.0f}.

TITULARES REALES con millones de vistas en las cuentas grandes, para que copies el tipo de momento y la forma de titular:
{CFG['ejemplos']}

Lo que funciona: alguien se enoja, queda mal o lo ponen en evidencia; coqueteos, celos y exparejas; plata, regalos y lujos; bromas pesadas y respuestas ingeniosas; confesiones; llanto; famosos invitados.
Lo que NO funciona: hablar de logística, saludar, leer el chat sin gracia, manejar o caminar sin que pase nada, ruido o gritos que no se entienden, frases sueltas sin contexto.

Califica con dureza:
- entiende (0-20): alguien que no vio el directo entiende qué pasa solo con el clip.
- gancho (0-20): los primeros 2 segundos atrapan.
- emocion (0-25): risa, tensión, sorpresa, vergüenza o ternura de verdad.
- tema (0-20): se parece a lo que funciona.
- remate (0-15): termina en un punto fuerte, no en el aire.

Elige inicio y fin: UNA sola historia completa, de {CFG['duracion_min']} a {CFG['duracion_max']} segundos (lo ideal es 12 a 30). Empieza justo en la frase que engancha, sin introducción, y corta apenas termina el remate.
Titular: español de Colombia, 4 a 10 palabras, quién + qué pasó, concreto y CIERTO según la transcripción. No exageres, no inventes hechos, no acuses a nadie de delitos y no uses frases genéricas ("hace un comentario extraño", "provoca polémica"). Si no es claro quién habla, usa {canal}.

Responde SOLO este JSON:
{{"entiende":0,"gancho":0,"emocion":0,"tema":0,"remate":0,"inicio":0.0,"fin":0.0,"titular":"","tipo":"noticia|pelea|risa","motivo":"una frase corta"}}"""
    ult = None
    for model in ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
        try:
            j = groq("chat/completions", json.dumps({"model": model, "temperature": 0.2, "max_tokens": 3000, "reasoning_effort": "medium",
                                                     "response_format": {"type": "json_object"}, "messages": [{"role": "user", "content": prompt}]}).encode(), "application/json")
            r = json.loads(j["choices"][0]["message"]["content"])
            r["nota"] = sum(max(0, min(m, float(r.get(k, 0)))) for k, m in CRITERIOS.items())
            r["inicio"], r["fin"] = float(r["inicio"]), float(r["fin"])
            r["titular"] = re.sub(r'["#]', "", str(r.get("titular", ""))).strip()
            return r
        except Exception as e: ult = e
    raise RuntimeError(f"juez: {ult}")


def ajustar(ini, fin, palabras, total):
    """Lleva el corte a bordes de palabra y a la duración permitida, para no empezar ni terminar a media frase."""
    mn, mx = CFG["duracion_min"], CFG["duracion_max"]
    ini = max(0.0, min(ini, total - mn)); fin = min(total, max(fin, ini + mn)); fin = min(fin, ini + mx)
    if palabras:
        cerca = min(palabras, key=lambda w: abs(w["s"] - ini)); ini = max(0.0, cerca["s"] - 0.12) if abs(cerca["s"] - ini) < 3 else ini
        c = [w for w in palabras if w["e"] > ini + mn - 1]
        if c:
            ult = min(c, key=lambda w: abs(w["e"] - fin))
            if abs(ult["e"] - fin) < 3: fin = min(total, ult["e"] + 0.5)
    return round(ini, 2), round(min(max(fin, ini + mn), ini + mx + 1, total), 2)


def brillo(ruta):
    r = subprocess.run(["ffmpeg", "-i", str(ruta), "-vf", "fps=1,scale=160:-2,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-", "-an", "-f", "null", "-"], capture_output=True, text=True)
    v = [float(x) for x in re.findall(r"YAVG=([0-9.]+)", r.stdout)]
    return statistics.mean(v) if v else 0.0


def auditar(ruta, canal, chat_txt, t_reaccion):
    """Nota final de 0 a 100 = juez + revisión técnica. Devuelve el veredicto con el corte recomendado."""
    total = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(ruta)], capture_output=True, text=True).stdout or 0)
    frases, palabras = transcribir(ruta)
    if len(palabras) < 8: return {"nota": 0, "motivo": "casi no se entiende lo que dicen", "titular": "", "tipo": "noticia", "fallas": []}
    v = juzgar(canal, frases, chat_txt, t_reaccion, total)
    ini, fin = ajustar(v["inicio"], v["fin"], palabras, total)
    dentro = [w for w in palabras if ini <= w["s"] < fin]; fr = [f for f in frases if f["e"] > ini and f["s"] < fin]
    voz = sum(min(1.2, w["e"] - w["s"]) for w in dentro) / (fin - ini); conf = statistics.mean(f["conf"] for f in fr) if fr else -2; luz = brillo(ruta)
    fallas = []
    if voz < 0.25: fallas.append(("mucho silencio", 10))
    if conf < -0.75: fallas.append(("audio difícil de entender", 12))
    if luz < 28: fallas.append(("imagen muy oscura", 6))
    if len(v["titular"].split()) < 3: fallas.append(("titular malo", 8))
    v.update({"ini": ini, "fin": fin, "fallas": [f[0] for f in fallas], "voz": round(voz, 2), "conf": round(conf, 2), "luz": round(luz),
              "juez": v["nota"], "nota": round(max(0, v["nota"] - sum(f[1] for f in fallas))), "texto": " ".join(w["w"] for w in dentro)})
    return v


def linea(nombre, v):
    det = "/".join(str(int(float(v.get(k, 0)))) for k in CRITERIOS)
    return f"{nombre} · nota {v['nota']} ({det}) · {v.get('fin', 0) - v.get('ini', 0):.0f} s · {v.get('titular')} · {v.get('motivo')}" + (f" · fallas: {', '.join(v['fallas'])}" if v["fallas"] else "")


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
INFORME = []


def procesar(rec, chat, slug, outdir, p):
    """Toma el momento ancho, lo juzga y, si pasa, corta lo mejor y lo sube. p = (hora del pico, cuántas veces más rápido)."""
    ancho = rec.dir / f"ancho_{int(p[0])}.mp4"
    try:
        principal = CFG["canales"][0]
        t_pico = p[0] - rec.t0 - CFG["retraso_chat"]
        a, b = max(0, t_pico - CFG["segundos_antes"]), t_pico + CFG["segundos_despues"]
        if not rec.cortar(a, b, ancho): log("no se pudo cortar el momento"); return False
        if slug != principal and es_el_mismo_directo(rec, principal):
            log(f"{slug} está pasando el mismo directo que {principal}: ese momento sale de allá, aquí no lo repito"); return False
        nombre = f"{slug}_{datetime.fromtimestamp(p[0], ZoneInfo('America/Bogota')):%Y%m%d_%H%M%S}"
        canal = {"westcol": "WestCOL", "chanty": "Chanty"}.get(slug, slug)
        v = auditar(ancho, canal, chat.textos(p[0] - 20, p[0] + 5), t_pico - (a // SEG) * SEG - 3)
        pasa = v["nota"] >= CFG["nota_minima"]
        log(("✅ " if pasa else "🗑️ descartado: ") + linea(nombre, v)); INFORME.append((pasa, nombre, v))
        if not pasa: return False
        ruta = outdir / f"{nombre}.mp4"
        if not rec.recortar(ancho, v["ini"], v["fin"], ruta): log("no se pudo recortar", nombre); return False
        nota = f"{v['titular']}\nNota {v['nota']}/100 · tipo {v['tipo']} · chat x{p[1]:.1f} · canal {slug}\n{v['motivo']}\n{v['texto'][:600]}"
        (outdir / f"{nombre}.txt").write_text(nota, encoding="utf-8")
        limpio = re.sub(r"[^\w\s-]", "", v["titular"]).strip().replace(" ", "_")[:60]
        a_drive(ruta, f"{nombre}_{v['nota']}_{limpio}.mp4", nota)
        return True
    except Exception as e:
        log("error procesando clip:", type(e).__name__, str(e)[:200]); return False
    finally:
        ancho.unlink(missing_ok=True)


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
                elif not candidato and x >= umbral and t - ultimo_clip > CFG["espera_entre_clips"] and t - rec.t0 > 40: candidato = (t, x)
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
            ancho = rec.dir / "prueba_ancho.mp4"
            ok = rec.cortar(5, 30, ancho) and rec.recortar(ancho, 0, 15, prueba)
            log("PRUEBA: chat mensajes =", chat.total, "| clip de prueba =", ok, prueba.stat().st_size if ok else 0)
            if ok and os.environ.get("DRIVE_WEBHOOK"): a_drive(prueba, f"PRUEBA_{slug}.mp4", "Prueba del clipper en vivo")
    finally:
        hechos = sum(r is True for r in await asyncio.gather(*trabajos, return_exceptions=True))
        parar.set(); tarea.cancel(); rec.p.terminate()
    return hechos


def auditar_drive():
    """Califica los clips que ya están en Drive (no los borra ni los cambia)."""
    url = os.environ["DRIVE_WEBHOOK"]; lista = creq.get(url, timeout=60).json()["clips"]
    for c in lista[:12]:
        try:
            d = creq.get(url, params={"id": c["id"]}, timeout=300).json(); f = Path("aud.mp4"); f.write_bytes(base64.b64decode(d["data"]))
            canal = "Chanty" if c["name"].startswith("chanty") else "WestCOL"
            v = auditar(f, canal, "(no disponible)", 30); log(linea(c["note"].splitlines()[0] if c["note"] else c["name"], v)); log("   dicen:", v.get("texto", "")[:400])
        except Exception as e: log(c["name"], type(e).__name__, str(e)[:200])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--canal", default="")
    ap.add_argument("--auditar-drive", action="store_true")
    ap.add_argument("--horas", type=float, default=CFG["horas_por_corrida"])
    ap.add_argument("--probar", action="store_true")
    a = ap.parse_args()
    if a.auditar_drive: return auditar_drive()
    n = asyncio.run(trabajar(a.canal, a.horas, a.probar))
    log("clips hechos:", n)
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as f:
        f.write(f"### {a.canal}: {n} clips publicados de {len(INFORME)} momentos revisados\n\n| | Hora | Nota | Titular | Motivo |\n|---|---|---|---|---|\n")
        for ok, nom, v in INFORME: f.write(f"| {'✅' if ok else '🗑️'} | {nom} | {v['nota']} | {v.get('titular')} | {v.get('motivo')} {', '.join(v['fallas'])} |\n")


if __name__ == "__main__":
    main()

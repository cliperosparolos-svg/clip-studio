"""Clipper en vivo de Kick para GIGA CLIPS.

Graba el directo de un canal, escucha el chat y, cuando el chat explota
(risas, "clip", emotes), corta el momento y lo manda a Drive.

Uso:
  python -m live.clipper                            # guardia: West, si no Lonche (desde las 8 p. m.), si no Chanty
  python -m live.clipper --canal westcol            # solo ese canal
  python -m live.clipper --canal westcol --probar   # solo revisa que todo conecte
"""
import argparse, asyncio, base64, collections, json, math, os, re, shutil, statistics, subprocess, sys, threading, time, urllib.error, urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from curl_cffi import requests as creq

RAIZ = Path(__file__).resolve().parent
CFG = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))
try: APRENDIDO = json.loads((RAIZ.parent / "docs" / "aprendido.json").read_text(encoding="utf-8"))  # lo escribe studio/aprender.py cada mañana
except Exception: APRENDIDO = {}
try: MODELO = json.loads((RAIZ.parent / "docs" / "modelo.json").read_text(encoding="utf-8"))  # studio/modelo.py
except Exception: MODELO = {}
# Solo cuenta la risa y la vergüenza ajena. Los aplausos y bailes (HYPERCLAP, vibePls...) son más de la mitad del chat cuando suena música y no dicen nada del momento.
RISA = re.compile(r"kek|lul|lmao|jaja|jeje|(?:ja){2,}|(?:aj){2,}|jsj|\bxd+\b|\blol\b|clown|payaso|😂|🤣|💀|😭|stare|monkas?\b|awkward|inc[oó]mod|silencio|cringe|\bqu[eé] oso\b|qued[oó] (?:mal|callad)|lo dej[oó] (?:en visto|callad)|\bclip|no+ pues", re.I)
BAILE = re.compile(r"clap|vibe|dance|dj|jam|catjam|pepeds", re.I)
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


# ---------------------------------------------------------------- oído
class Oido:
    """Las señales clásicas del sonido: gritos (sube el volumen y la voz se pone chillona) y golpes (del silencio al ruido).

    Todo se compara con el minuto anterior del mismo directo; si lleva rato fuerte es música o bulla, no un grito.
    """
    PASO = 0.5

    def __init__(self, rec): self.rec, self.sig, self.v = rec, 0, []  # lo normal = volumen al hablar fuerte (percentil 80), no el silencio. v: (segundo de grabación, dB, agudeza)

    def leer(self):
        import numpy as np
        for f in sorted(self.rec.dir.glob("s*.ts"))[:-1]:  # el último todavía se está escribiendo
            i = int(f.stem[1:])
            if i < self.sig: continue
            self.sig = i + 1; x = _pcm(["-i", str(f)]); n = int(8000 * self.PASO); x = x[:len(x) // n * n].reshape(-1, n)
            if not len(x): continue
            e = np.abs(np.fft.rfft(x * np.hanning(n), axis=1)) ** 2; hz = np.fft.rfftfreq(n, 1 / 8000)
            agudo = e[:, hz > 1200].sum(1) / (e[:, hz > 80].sum(1) + 1); db = 20 * np.log10(np.sqrt((x ** 2).mean(1)) + 1)
            self.v += [(i * SEG + k * self.PASO, float(db[k]), float(agudo[k])) for k in range(len(x))]
        self.v = self.v[-1200:]

    def fuerza(self, a, b):
        """De 0 a 5: el grito o golpe más fuerte entre los segundos a y b."""
        mejor = 0.0
        for k, (t, d, ag) in enumerate(self.v):
            if not a <= t <= b or k < 40: continue
            ant = self.v[max(0, k - 120):k]; base = sorted(x[1] for x in ant)[int(len(ant) * .8)]; ab = statistics.median(x[2] for x in ant)
            if sum(x[1] > base + 3 for x in ant[-16:]) > 9: continue  # 5 de los últimos 8 s ya venían fuertes
            f = max(0.0, min(4.0, (d - base - 3) / 2)) * (1 if ag > ab * 1.15 else 0.6)
            if f and self.v[k - 1][1] < d - 9: f += 1  # golpe: arrancó de una
            mejor = max(mejor, f)
        return round(mejor, 1)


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
                    pts = 1 if RISA.search(txt) else 0
                    t = datetime.fromisoformat(m["created_at"].replace("Z", "+00:00")).timestamp()
                    self.msgs[m["id"]] = (t, pts and str((m.get("sender") or {}).get("id") or m.get("user_id") or m["id"]), re.sub(r"\[emote:\d+:([^\]]+)\]", r"\1", txt)); self.total += 1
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
        """[(hora, risas sobre lo normal, velocidad del chat sobre lo normal)] de los tramos nuevos y completos, y el ritmo normal por segundo."""
        with self.lock: vals = [(v[0], v[1], v[2]) for v in self.msgs.values()]
        if not vals: return [], 0
        b = collections.Counter(); m = collections.Counter()
        vistos = set()
        for t, quien, txt in vals:
            k = int(t // self.TRAMO); b[k] += 0; m[k] += not BAILE.search(txt)  # velocidad: todos los mensajes menos los aplausos y bailes de la música
            if quien and (k, quien) not in vistos: vistos.add((k, quien)); b[k] += 1  # una risa por persona: no cuenta el que repite
        ini, fin = min(b), max(b)  # el último tramo puede estar incompleto: no se evalúa
        if fin - ini < 24: return [], 0  # hacen falta 2 minutos para saber qué es normal
        base = max(2.0, statistics.median(b[k] for k in range(ini + 1, fin)))
        bm = max(3.0, statistics.median(m[k] for k in range(ini + 1, fin)))
        out = [((k + 1) * self.TRAMO, (b[k - 1] + b[k]) / 2 / base, (m[k - 1] + m[k]) / 2 / bm) for k in range(max(ini + 2, self.revisado + 1), fin)]
        self.revisado = max(self.revisado, fin - 1)
        return out, base / self.TRAMO

    def textos(self, desde, hasta):
        with self.lock: v = sorted((x[0], x[2]) for x in self.msgs.values() if desde <= x[0] <= hasta)
        return "\n".join(x[1] for x in v)


# ---------------------------------------------------------------- titulares y Drive
def groq(ruta_api, cuerpo, tipo):
    """Llama a Groq; si pide esperar (429), espera y reintenta."""
    for i in range(4):
        req = urllib.request.Request("https://api.groq.com/openai/v1/" + ruta_api, data=cuerpo, method="POST",
                                     headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"], "Content-Type": tipo, "User-Agent": "giga-clips"})
        try: return json.loads(urllib.request.urlopen(req, timeout=120).read())
        except urllib.error.HTTPError as e:
            esperar = float(e.headers.get("retry-after") or 20) + 1
            if e.code != 429 or i == 3 or esperar > 90: raise RuntimeError(f"Groq {e.code}: {e.read()[:200]!r}")  # si se acabó el cupo del día, pasa al otro modelo
            time.sleep(esperar)


def transcribir(ruta):
    """Frases con tiempo y confianza: ([{s, e, t, conf}], [{w, s, e}])."""
    audio = Path(ruta).with_suffix(".mp3")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio)], check=True)
        lim = "gigaclips7f3a"
        campos = [("language", "es"), ("response_format", "verbose_json"), ("prompt", CFG["vocabulario"]),
                  ("timestamp_granularities[]", "word"), ("timestamp_granularities[]", "segment")]
        cuerpo = lambda modelo: ("".join(f'--{lim}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in [("model", modelo)] + campos)
                  + f'--{lim}\r\nContent-Disposition: form-data; name="file"; filename="a.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n').encode() \
            + audio.read_bytes() + f"\r\n--{lim}--\r\n".encode()
        try: j = groq("audio/transcriptions", cuerpo("whisper-large-v3"), f"multipart/form-data; boundary={lim}")
        except RuntimeError as e: log("transcripción:", str(e)[:120], "→ uso turbo"); j = groq("audio/transcriptions", cuerpo("whisper-large-v3-turbo"), f"multipart/form-data; boundary={lim}")
        frases = [{"s": x["start"], "e": x["end"], "t": x["text"].strip(), "conf": x.get("avg_logprob", 0)} for x in j.get("segments") or []
                  if x.get("no_speech_prob", 0) < 0.7 and x.get("compression_ratio", 1) < 2.6 and x["text"].strip()]
        dentro = lambda w: any(f["s"] - 0.3 <= w["start"] <= f["e"] + 0.3 for f in frases)
        return frases, [{"w": w["word"].strip(), "s": w["start"], "e": w["end"]} for w in j.get("words") or [] if dentro(w)]
    finally:
        audio.unlink(missing_ok=True)


# ---------------------------------------------------------------- juez
CRITERIOS = {"entiende": 15, "gancho": 15, "humor": 40, "estilo": 10, "remate": 20}


def guion(ruta, frases, palabras, total):
    """Transcripción con los silencios y la bulla marcados: en el humor de West lo que no se dice importa tanto como lo que se dice."""
    import numpy as np
    pcm = _pcm(["-i", str(ruta)]); n = 800; rms = np.sqrt((pcm[:len(pcm) // n * n].reshape(-1, n) ** 2).mean(1)) + 1  # cada 0,1 s
    nivel = lambda a, b: float(np.median(rms[int(a * 10):max(int(a * 10) + 1, int(b * 10))])) if int(a * 10) < len(rms) else 1.0
    habla = statistics.median([nivel(w["s"], w["e"]) for w in palabras]) if palabras else 500
    ev = [(f["s"], f"[{f['s']:.1f}-{f['e']:.1f}] {f['t']}") for f in frases]; huecos = []
    bordes = [0.0] + [x for w in palabras for x in (w["s"], w["e"])] + [total]
    for a, b in zip(bordes[::2], bordes[1::2]):
        if b - a >= 1.2:
            que = "HUECO MUERTO: no se habla, puede ser música o camino, NO es silencio incómodo" if b - a > 7 else "SILENCIO" if nivel(a, b) < habla * 0.35 else "RISAS O BULLA SIN PALABRAS" if nivel(a, b) > habla * 0.9 else "PAUSA, nadie habla"
            ev.append((a, f"[{a:.1f}-{b:.1f}] *** {que}, {b - a:.1f} s ***")); huecos.append((a, b, que))
    return "\n".join(t for _, t in sorted(ev)), huecos


def pedazo(frases, palabras, huecos, ini, fin):
    """Lo que se oye dentro del corte. Una frase larga puede empezar antes: se dejan solo las palabras de adentro (antes se perdía entera y el segundo juez recibía el texto vacío)."""
    ev = [(a, f"[{a:.1f}-{b:.1f}] *** {q}, {b - a:.1f} s ***") for a, b, q in huecos if b > ini + 0.3 and a < fin - 0.3]
    for f in frases:
        ws = [w for w in palabras if f["s"] - 0.05 <= w["s"] < f["e"] + 0.05 and ini - 0.3 <= w["s"] < fin]
        if ws: ev.append((ws[0]["s"], f"[{ws[0]['s']:.1f}-{ws[-1]['e']:.1f}] " + " ".join(w["w"] for w in ws)))
    return "\n".join(t for _, t in sorted(ev))


def aprendido_txt():
    if not APRENDIDO: return ""
    return "LO QUE MÁS HA RENDIDO ÚLTIMAMENTE en el nicho:\n" + "\n".join("- " + e for e in APRENDIDO.get("ejemplos", [])[:8]) \
        + (("\nMEDIDO (por cuánto se multiplican las vistas): " + "; ".join(APRENDIDO.get("frases", [])[:8]) + ". Úsalo solo para desempatar: nunca alargues, recortes ni cambies la verdad por esto.") if MODELO.get("sirve") else "") + "\n"


def potencial(dur, titular, texto):
    """Puntos extra o de menos (hasta 6) según nuestro modelo, y solo si pasó el examen con videos que nunca vio."""
    from studio.modelo import aplicar
    h = datetime.now(ZoneInfo("America/Bogota")); r = aplicar(MODELO, dur, h.hour + h.minute / 60, h.weekday(), titular)
    return round(max(-6, min(6, 9 * math.log(r[0])))) if r else 0


def juzgar(canal, texto, chat_txt, t_reaccion, total, det=None):
    """La IA decide si el momento da risa, dónde empieza, dónde termina y cómo se titula."""
    prompt = f"""Eres el editor de una cuenta de TikTok que vive del HUMOR de WestCOL y su combo en Kick. Conoces ese humor y eres muy difícil de hacer reír: de cada 10 momentos publicas 1 o 2.
Este es el directo de {canal}: el que habla casi siempre es {canal}. Personas que suelen aparecer: {CFG['nombres']}.
{"" if canal == "WestCOL" else "OJO: West NO está en este directo. Nunca digas que West dijo o hizo algo; si no sabes quién habla, es " + canal + "."}

ASÍ ES EL HUMOR DE WEST:
{CFG['humor']}

TRANSCRIPCIÓN (segundos; automática, con errores; los silencios y la bulla van marcados con ***), {total:.0f} s en total:
{texto}

LO QUE ESCRIBIÓ EL CHAT:
{chat_txt[:1200]}

La gente reaccionó por algo que pasó cerca del segundo {t_reaccion:.0f}.{f" Señales de ese momento: risas del chat x{det['risa']}, gritos o golpes de voz {det['grito']} de 5, velocidad del chat x{det['chat']} (1 es lo normal)." if det else ""}

TITULARES REALES con millones de vistas en cuentas como esta (vistas, duración):
{CFG['ejemplos']}
{aprendido_txt()}
TAMBIÉN SIRVE UNA EMOCIÓN FUERTE, aunque no sea chiste: pelea o discusión, susto, sorpresa grande, rabia, celebración, una confesión que deja a todos fríos. Condición: que con lo que se oye se entienda QUÉ pasó y POR QUÉ. Gritos sin contexto no sirven.
Primero escribe en "chiste" exactamente qué da risa o qué emociona y por qué, citando la frase o el silencio. Si no puedes señalar un chiste, una respuesta absurda, un oso, una tensión incómoda o una emoción fuerte concreta, "humor" vale máximo 8, aunque el chat esté movido.
Califica con dureza:
- entiende (0-15): se entiende sin haber visto el directo.
- gancho (0-15): la primera frase, en los 2 o 3 segundos iniciales, ya crea una pregunta o un conflicto. Si arranca con saludo, relleno o silencio, máximo 5.
- humor (0-40), la fuerza del momento, sea risa o emoción: 0-8 no hay nada; 9-18 apenas simpático; 19-28 da risa; 29-40 para mandárselo a un amigo.
- estilo (0-10): es de este combo, no un comentario cualquiera.
- remate (0-20): termina en el golpe, en la cara o en el silencio después del golpe.
UN SILENCIO SOLO ES CHISTE si justo antes alguien le dijo algo a otra persona (una pregunta, una pulla, un piropo, una confesión) y el otro se queda sin respuesta de 1,5 a 6 segundos. Un rato sin hablar, música, o alguien que dice "gracias" y se calla NO es chiste: humor 0.
UNA FRASE SIN SENTIDO NO ES UN CHISTE: la transcripción es automática y, si una frase no se entiende o mezcla palabras raras ("la obleburría", "¡No les maquen!"), es un error de transcripción o la letra de una canción: humor 0. "Absurdo" es algo que SÍ se entiende y es una burrada.
MÚSICA: si la mayor parte de lo que se oye en el pedazo elegido es letra de canción (versos, rimas, frases repetidas, alguien cantando), pon "musica": true.
{CFG['anclas']}
Aburrido, y por lo tanto humor bajo: logística, agradecer, saludar, cantar o bailar música, prometer plata sin que pase nada chistoso, manejar, gritos que no se entienden.

CORTE: la duración la decide el chiste, no la rellenes ni la recortes por costumbre. Una frase con su silencio puede durar {CFG['duracion_min']} a 12 s; un intercambio, 12 a 25 s; una historia con remate, 25 a {CFG['duracion_max']} s. Empieza en la frase que prepara el chiste. Si después del remate hay un silencio incómodo o una reacción, DÉJALO dentro y termina ahí; si no, corta apenas cae el remate.
TITULAR, en español de Colombia, 4 a 12 palabras, sin dañar el remate. Dos formas válidas: (1) quién + qué pasó, concreto y CIERTO según la transcripción; (2) meme con el que la gente se identifique: "Yo cuando...", "Cuando te preguntan...". Si la gracia es una cara, una reacción o una frase corta, prefiere el meme. No exageres, no inventes hechos, no acuses de delitos, nada genérico ("hace un comentario extraño"). Si no es claro quién habla, usa {canal}.

Responde SOLO este JSON:
{{"chiste":"","musica":false,"entiende":0,"gancho":0,"humor":0,"estilo":0,"remate":0,"inicio":0.0,"fin":0.0,"titular":"","tipo":"silencio|absurdo|burla|oso|confesion|pelea|otro"}}"""
    ult = None
    for model in ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]:
        try:
            j = groq("chat/completions", json.dumps({"model": model, "temperature": 0.3, "max_tokens": 4000, **({"reasoning_effort": "medium"} if "gpt-oss" in model else {}),
                                                     "response_format": {"type": "json_object"}, "messages": [{"role": "user", "content": prompt}]}).encode(), "application/json")
            r = json.loads(j["choices"][0]["message"]["content"])
            r["nota"] = sum(max(0, min(m, float(r.get(k, 0)))) for k, m in CRITERIOS.items())
            r["inicio"], r["fin"] = float(r["inicio"]), float(r["fin"])
            r["motivo"] = str(r.get("chiste", ""))[:220]
            r["titular"] = re.sub(r'["#]', "", str(r.get("titular", ""))).strip()
            return r
        except Exception as e: ult = e
    raise RuntimeError(f"juez: {ult}")


def escuchar_en_frio(extracto, chiste, risa=0.0):
    """Segundo juez, escéptico: ve solo el pedazo elegido y dice de 0 a 10 si de verdad da risa."""
    prompt = f"""Eres un espectador colombiano de 20 años pasando videos en TikTok. No conoces al streamer y no le debes nada. Este es TODO lo que se oye en un clip:

{extracto}

Un editor entusiasta dice que da risa o emociona por esto: "{chiste}"
Ese editor tiene la mala costumbre de inventarse chistes donde solo hay frases sueltas, pausas normales o errores de transcripción. ¿Tiene razón? Si las frases no se entienden o parecen letra de canción, es 0: no es humor absurdo, es que se oyó mal.
Escala: 0 no hay nada; 2 frases sueltas; 4 toca esforzarse para verle la gracia; 5 simpático pero lo pasas; 7 te ríes, te asustas o te enganchas y lo ves completo; 9 se lo mandas a un amigo. La mayoría de clips merece entre 1 y 4, pero una frase corta también puede ser buenísima: el humor de este streamer es soltar burradas serias, exageraciones y respuestas absurdas.
Ejemplos: "Todo súper bien organizado, mira la logística" → 1. "Gracias." y silencio → 0. "Pero sí, esa es la vuelta." → 1. "Llegué, papi, que tengo el español perfecto" → 5. "Y aprietan los calzoncillos, porque son los mismos de ayer" → 7. "¿Cuál fue el último libro? [silencio] El de... ese grande" → 8.{f" Dato: en ese momento el chat en vivo se rió {risa:.0f} veces más de lo normal, así que algo gracioso pudo pasar; aun así, júzgalo por lo que se oye." if risa >= 5 else ""}
Responde SOLO un JSON con dos campos: "razon" (tu explicación en una frase, con tus palabras) y "real" (el número de la escala)."""
    for model in ["qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"]:  # otro modelo distinto al primer juez: opina aparte y reparte el cupo gratis
        try:
            j = groq("chat/completions", json.dumps({"model": model, "temperature": 0, "max_tokens": 2000 if "gpt-oss" in model else 900, **({"reasoning_effort": "medium"} if "gpt-oss" in model else {}),
                                                     "response_format": {"type": "json_object"}, "messages": [{"role": "user", "content": prompt}]}).encode(), "application/json")
            r = json.loads(j["choices"][0]["message"]["content"])
            if len(str(r.get("razon", ""))) < 15: raise ValueError("respuesta vacía")
            return max(0.0, min(10.0, float(r["real"]))), str(r.get("razon", ""))[:200]
        except Exception as e: log("escéptico:", str(e)[:420])
    return 5.0, "no se pudo comprobar"


def ajustar(ini, fin, palabras, total):
    """Respeta el corte del juez, silencios incluidos; solo evita empezar o terminar a mitad de palabra y arrancar en vacío."""
    mn, mx = CFG["duracion_min"], CFG["duracion_max"]
    ini = max(0.0, min(ini, total - mn)); fin = min(total, max(fin, ini + mn), ini + mx)
    sig = [w for w in palabras if w["e"] > ini + 0.05]
    if sig and sig[0]["s"] - ini < 1.5: ini = max(0.0, sig[0]["s"] - 0.12)
    med = [w for w in palabras if w["s"] < fin < w["e"] + 0.15]
    if med: fin = med[-1]["e"] + 0.35
    return round(ini, 2), round(min(max(fin, ini + mn), total), 2)


def brillo(ruta):
    r = subprocess.run(["ffmpeg", "-i", str(ruta), "-vf", "fps=1,scale=160:-2,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-", "-an", "-f", "null", "-"], capture_output=True, text=True)
    v = [float(x) for x in re.findall(r"YAVG=([0-9.]+)", r.stdout)]
    return statistics.mean(v) if v else 0.0


def auditar(ruta, canal, chat_txt, t_reaccion, risa=0.0, det=None):
    """Nota final de 0 a 100 = juez + revisión técnica. Devuelve el veredicto con el corte recomendado."""
    total = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(ruta)], capture_output=True, text=True).stdout or 0)
    frases, palabras = transcribir(ruta)
    if len(palabras) < 4: return por_risa({"nota": 0, "motivo": "casi no se entiende lo que dicen", "titular": "", "tipo": "otro", "fallas": []}, risa, t_reaccion, palabras, total)
    texto, huecos = guion(ruta, frases, palabras, total)
    v = juzgar(canal, texto, chat_txt, t_reaccion, total, det)
    ini, fin = ajustar(v["inicio"], v["fin"], palabras, total)
    if v.get("musica") is True:  # canciones: ni es chiste ni conviene por derechos de autor
        v.update({"nota": 0, "ini": ini, "fin": fin, "real": 0, "razon": "es una canción", "fallas": ["música"]}); return v
    dentro = [w for w in palabras if ini <= w["s"] < fin]; fr = [f for f in frases if f["e"] > ini and f["s"] < fin]
    voz = sum(min(1.2, w["e"] - w["s"]) for w in dentro) / (fin - ini); conf = statistics.mean(f["conf"] for f in fr) if fr else -2; luz = brillo(ruta)
    fallas = []
    if voz < 0.08: fallas.append(("casi todo es silencio", 10))
    if conf < -0.75: fallas.append(("audio difícil de entender", 12))
    if luz < 28: fallas.append(("imagen muy oscura", 6))
    muerto = sum(min(b, fin) - max(a, ini) for a, b, _ in huecos if b - a > 7 and min(b, fin) > max(a, ini))
    if muerto > 3: fallas.append(("un rato largo sin que pase nada", 25))
    if len(dentro) < 7: fallas.append(("casi no dicen nada", 25))
    real, razon = escuchar_en_frio(pedazo(frases, palabras, huecos, ini, fin), v["motivo"], risa) if v["nota"] - sum(f[1] for f in fallas) >= 50 else (0.0, "no pasó el primer juez")
    v["previa"] = v["nota"] - sum(f[1] for f in fallas)
    v["nota"], v["real"], v["razon"] = min(v["nota"], real * 10 + 5), real, razon
    if len(v["titular"].split()) < 3: fallas.append(("titular malo", 8))
    v.update({"ini": ini, "fin": fin, "fallas": [f[0] for f in fallas], "voz": round(voz, 2), "conf": round(conf, 2), "luz": round(luz),
              "juez": v["nota"], "nota": round(max(0, v["nota"] - sum(f[1] for f in fallas))), "texto": " ".join(w["w"] for w in dentro), "silencios": [f"{b - a:.1f}" for a, b, q in huecos if a >= ini - 0.2 and b <= fin + 0.2 and "BULLA" not in q]})
    clas, v["clasicas"] = clasicas(dentro, ini, fin, det)
    if v["nota"] >= 40:
        v["nota"] = max(0, min(100, v["nota"] + clas))
        v["nota"] = min(100, v["nota"] + round(max(0, min(12, 3 * (risa - 3)))))  # si el chat se rió mucho, sube
        v["potencial"] = potencial(fin - ini, v["titular"], v["texto"]); v["nota"] = max(0, min(100, v["nota"] + v["potencial"]))
    return por_risa(v, risa, t_reaccion, palabras, total)


def clasicas(dentro, ini, fin, det):
    """Métricas clásicas de retención, sin IA. Suman o restan poco (de -8 a +8) porque en nuestra cuenta no están comprobadas."""
    if not dentro: return -8, "sin voz"
    arranque = dentro[0]["s"] - ini; ritmo = len(dentro) / max(1, fin - ini); en3 = sum(w["s"] < ini + 3 for w in dentro); cola = fin - dentro[-1]["e"]
    p = (3 if arranque < 0.6 and en3 >= 5 else -4 if arranque > 1.5 or en3 < 2 else 0) + (2 if ritmo >= 2.2 else -2 if ritmo < 1 else 0) - (2 if cola > 5 else 0)
    if det: p += (2 if det["grito"] >= 2.5 else 0) + (1 if det["chat"] >= 2 else 0)
    return max(-8, min(8, p)), f"arranca en {max(0, arranque):.1f} s, {en3} palabras en los primeros 3 s, {ritmo:.1f} palabras por segundo"


def por_risa(v, risa, t_reaccion, palabras, total):
    """Chistes que se ven y no se oyen: la IA no ve el video, pero si el chat entero se muere de risa, la gente ya lo juzgó."""
    if v["nota"] >= CFG["nota_minima"] or risa < CFG["risa_visual"]: return v
    if v.get("previa", 0) >= 60 and v.get("titular") and v.get("real", 0) >= 3:  # el primer juez sí halló un chiste y el chat le dio la razón
        v["nota"] = CFG["nota_minima"]; return v
    ini, fin = ajustar(t_reaccion - 12, t_reaccion + 7, palabras, total)
    v.update({"nota": CFG["nota_minima"], "ini": ini, "fin": fin, "tipo": "visual", "titular": "", "fallas": [],
              "motivo": f"El chat se rió {risa:.0f} veces más de lo normal, pero el chiste no se oye: mírelo y póngale usted el titular", "texto": " ".join(w["w"] for w in palabras if ini <= w["s"] < fin)})
    return v


def linea(nombre, v):
    det = "/".join(str(int(float(v.get(k, 0)))) for k in CRITERIOS)
    return f"{nombre} · nota {v['nota']} ({det}) · {v.get('fin', 0) - v.get('ini', 0):.0f} s · {v.get('tipo')} · {v.get('titular')} · CHISTE: {v.get('motivo')} · RITMO {v.get('clasicas')} · ESCÉPTICO {v.get('real')}: {v.get('razon')}" + (f" · silencios {v['silencios']}" if v.get("silencios") else "") + (f" · fallas: {', '.join(v['fallas'])}" if v["fallas"] else "")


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
RESERVA = []  # los mejores descartados: si pasa media hora sin clip, sale el mejor, marcado como dudoso
ULTIMO = {"t": 0.0}


def entregar(rec, slug, outdir, p, v, ancho, dudoso=False):
    nombre = f"{slug}_{datetime.fromtimestamp(p[0], ZoneInfo('America/Bogota')):%Y%m%d_%H%M%S}"; ruta = outdir / f"{nombre}.mp4"
    if not rec.recortar(ancho, v["ini"], v["fin"], ruta): log("no se pudo recortar", nombre); return False
    tit = v["titular"] or "👀 Chiste visual, sin titular"
    nota = f"{'🟡 Dudoso: ' if dudoso else ''}{tit}\nNota {v['nota']}/100 · tipo {v['tipo']} · risas x{p[2]['risa']} · gritos {p[2]['grito']}/5 · chat x{p[2]['chat']} · canal {slug}\n{'Lo mejor de la última media hora, pero no convenció: ' + str(v.get('razon', '')) if dudoso else v['motivo']}\n{('Ritmo: ' + v['clasicas'] + chr(10)) if v.get('clasicas') else ''}{v['texto'][:600]}"
    (outdir / f"{nombre}.txt").write_text(nota, encoding="utf-8")
    limpio = re.sub(r"[^\w\s-]", "", v["titular"] or "chiste visual").strip().replace(" ", "_")[:60]
    a_drive(ruta, f"{nombre}_{v['nota']}_{limpio}.mp4", nota); ULTIMO["t"] = time.time()
    return True


def guardar_reserva(slug, p, v, ancho):
    """Solo entra algo con un chiste posible: ni canciones, ni silencios vacíos, ni frases que no se entienden."""
    if v.get("musica") is True or v.get("previa", 0) < 50 or v.get("real", 0) < 2 or len(v.get("texto", "").split()) < 7: return
    copia = ancho.with_name("reserva_" + ancho.name); shutil.copy(ancho, copia)
    RESERVA.append((v["previa"] + 6 * v["real"] + 2 * min(p[1], 12), slug, p, v, copia))


def rescatar(rec, slug, outdir):
    """Cada media hora sin clips entrega el mejor descartado."""
    if time.time() - ULTIMO["t"] < CFG["rescate_min"] * 60: return
    lista = sorted((r for r in RESERVA if r[1] == slug), key=lambda r: -r[0])
    if not lista: return  # todavía no hay nada digno; sigue esperando
    try:
        _, _, p, v, f = lista[0]; log("🟡 media hora sin clips: entrego el mejor descartado"); entregar(rec, slug, outdir, p, v, f, dudoso=True)
    except Exception as e: log("rescate:", type(e).__name__, str(e)[:150])
    ULTIMO["t"] = time.time()
    for r in RESERVA: r[4].unlink(missing_ok=True)
    RESERVA.clear()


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
        canal = {"westcol": "WestCOL", "chanty": "Chanty", "lonche": "Lonche"}.get(slug, slug)
        v = auditar(ancho, canal, chat.textos(p[0] - 20, p[0] + 5), t_pico - (a // SEG) * SEG - 3, p[2]["risa"], p[2])
        pasa = v["nota"] >= CFG["nota_minima"]
        log(("✅ " if pasa else "🗑️ descartado: ") + linea(nombre, v)); INFORME.append((pasa, nombre, v))
        if not pasa: guardar_reserva(slug, p, v, ancho); return False
        if not entregar(rec, slug, outdir, p, v, ancho): return False
        return True
    except Exception as e:
        log("error procesando clip:", type(e).__name__, str(e)[:200]); return False
    finally:
        ancho.unlink(missing_ok=True)


def senales(oido, t_rel, risa, vel):
    """Junta las señales. La risa vale sola; un grito o un chat rápido solo cuentan si otra señal los confirma, porque
    en un directo de calle hay ruido todo el tiempo. Devuelve el puntaje en la misma escala de la risa (veces lo normal)."""
    g = oido.fuerza(t_rel - CFG["retraso_chat"] - 9, t_rel - CFG["retraso_chat"] + 1)
    extra = 0.0
    if g >= 2 and (vel >= 1.5 or risa >= 1.3): extra += 0.5 * g
    if vel >= 1.8 and (g >= 1.5 or risa >= 1.3): extra += min(2.0, 0.6 * (vel - 1))
    return risa + extra, {"risa": round(risa, 1), "grito": g, "chat": round(vel, 1)}


def disponible(c):
    d = CFG["desde"].get(c); h = datetime.now(ZoneInfo("America/Bogota")).hour
    return d is None or h >= d or h < 5


def en_vivo(slug):
    if not disponible(slug): return False
    try: return bool(canal_info(slug).get("livestream"))
    except Exception as e: log(f"Kick no respondió por {slug}:", type(e).__name__, str(e)[:80]); return False


def hora_de_guardia():
    a, b = CFG["guardia_horas"]; h = datetime.now(ZoneInfo("America/Bogota")).hour
    return a <= h < b if a < b else h >= a or h < b


def guardia(canales, horas):
    """Un solo robot: graba al primer canal de la lista que esté en directo; si prende uno más importante, se pasa a ese."""
    fin, hechos, avisado = time.time() + horas * 3600, 0, False
    while time.time() < fin - 60:
        slug = next((c for c in canales if en_vivo(c)), None)
        if slug:
            avisado = False
            try: hechos += asyncio.run(trabajar(slug, (fin - time.time()) / 3600, False, canales[:canales.index(slug)]))
            except Exception as e: log("se cayó la grabación, vuelvo a empezar:", type(e).__name__, str(e)[:200]); time.sleep(20)
            continue
        if not hora_de_guardia(): log("nadie en directo y fuera del horario de guardia; termino"); break
        if not avisado: log("nadie en directo; espero y reviso cada minuto"); avisado = True
        time.sleep(CFG["guardia_cada_s"])
    return hechos


async def trabajar(slug, horas, probar, antes=()):
    info = canal_info(slug)
    chat_id = info["chatroom"]["id"]; ls = info.get("livestream")
    log(f"{slug}: seguidores={info.get('followers_count')} en_vivo={bool(ls)} chat={chat_id}")
    if not ls:
        log("no está en vivo; termino"); return 0
    url = info["playback_url"]
    outdir = Path("out_live") / slug; outdir.mkdir(parents=True, exist_ok=True)
    rec = Grabador(url, Path("rec") / slug)
    chat = Chat(info["id"]); parar = asyncio.Event()
    tarea = asyncio.create_task(chat.escuchar(parar)); oido = Oido(rec)
    fin_trabajo = time.time() + (60 if probar else horas * 3600)
    n_clips, pendientes, trabajos, candidato, t_resc = 0, [], [], None, 0.0; ULTIMO["t"] = ULTIMO["t"] or time.time()
    # el umbral sube con cada clip y baja solo con el tiempo: así salen los mejores momentos y no decenas
    umbral, ultimo_clip, mayor, t_log, t_prio = CFG["factor_pico"], 0.0, 0.0, 0.0, time.time()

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
                rec = Grabador(info["playback_url"], Path("rec") / f"{slug}_{int(now)}"); oido = Oido(rec)
                continue
            if antes and now - t_prio >= CFG["guardia_cada_s"]:
                t_prio = now
                if any([await asyncio.to_thread(en_vivo, c) for c in antes]): log(f"prendió un canal más importante; dejo {slug}"); break
            umbral = max(CFG["umbral_min"], umbral - CFG["baja_por_minuto"] * 5 / 60)
            try: await asyncio.to_thread(oido.leer)
            except Exception as e: log("oído:", type(e).__name__, str(e)[:80])
            nuevos, base = chat.razones()
            for t, risa, vel in nuevos:
                x, det = senales(oido, t - rec.t0, risa, vel)
                mayor = max(mayor, x)
                if candidato and x > candidato[1]: candidato = (t, x, det)
                elif not candidato and x >= umbral and t - ultimo_clip > CFG["espera_entre_clips"] and t - rec.t0 > 40: candidato = (t, x, det)
                if candidato and t - candidato[0] >= 10:  # ya pasó el punto más alto
                    log(f"📈 momento: {candidato[1]:.1f} · risas x{candidato[2]['risa']} · gritos {candidato[2]['grito']}/5 · chat x{candidato[2]['chat']}")
                    pendientes.append(candidato); ultimo_clip = candidato[0]; umbral = min(CFG["umbral_max"], umbral + CFG["sube_por_clip"]); candidato = None
            if now - t_log >= (10 if probar else 60):
                t_log = now
                log(f"chat {chat.total} mensajes · normal {base:.1f} risas/s · mayor momento {mayor:.1f} · grito más fuerte {oido.fuerza(now - rec.t0 - 70, now - rec.t0):.1f}/5 ({len(oido.v)} medidas) · umbral x{umbral:.1f} · pedazos {len(list(rec.dir.glob('s*.ts')))}"); mayor = 0.0
            for p in list(pendientes):
                if now - p[0] >= CFG["segundos_despues"] + 2 * SEG:  # espera a que ese pedazo termine de grabarse
                    pendientes.remove(p)
                    # en otro hilo, para no dejar de leer el chat mientras corta y sube
                    trabajos.append(asyncio.create_task(asyncio.to_thread(procesar, rec, chat, slug, outdir, p))); n_clips += 1
            if now - t_resc > 60 and time.time() - ULTIMO["t"] > CFG["rescate_min"] * 60 and all(x.done() for x in trabajos):
                t_resc = now; trabajos.append(asyncio.create_task(asyncio.to_thread(rescatar, rec, slug, outdir)))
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
    for c in [x for x in lista if not x["name"].startswith("REGISTRO")][:12]:
        try:
            d = creq.get(url, params={"id": c["id"]}, timeout=300).json(); f = Path("aud.mp4"); f.write_bytes(base64.b64decode(d["data"]))
            canal = next((n for k, n in (("chanty", "Chanty"), ("lonche", "Lonche")) if c["name"].startswith(k)), "WestCOL")
            v = auditar(f, canal, "(no disponible)", 30); log(linea(c["note"].splitlines()[0] if c["note"] else c["name"], v)); log("   dicen:", v.get("texto", "")[:400])
        except Exception as e: log(c["name"], type(e).__name__, str(e)[:200])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--canal", default="")
    ap.add_argument("--auditar-drive", action="store_true")
    ap.add_argument("--horas", type=float, default=CFG["horas_por_corrida"])
    ap.add_argument("--probar", action="store_true")
    ap.add_argument("--programado", action="store_true", help="arrancó solo: respeta el horario de guardia")
    a = ap.parse_args()
    if a.auditar_drive: return auditar_drive()
    if a.programado and not hora_de_guardia(): return log("fuera del horario; no reviso nada")
    canales = [a.canal] if a.canal else CFG["canales"]
    n = asyncio.run(trabajar(canales[0], a.horas, True)) if a.probar else guardia(canales, a.horas)
    log("clips hechos:", n)
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as f:
        f.write(f"### {a.canal or 'guardia'}: {n} clips publicados de {len(INFORME)} momentos revisados\n\n| | Hora | Nota | Titular | Motivo |\n|---|---|---|---|---|\n")
        for ok, nom, v in INFORME: f.write(f"| {'✅' if ok else '🗑️'} | {nom} | {v['nota']} | {v.get('titular')} | {v.get('motivo')} {', '.join(v['fallas'])} |\n")


if __name__ == "__main__":
    main()

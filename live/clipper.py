"""Clipper en vivo de Kick para GIGA CLIPS.

Graba el directo de un canal, escucha el chat y, cuando el chat explota
(risas, "clip", emotes), corta el momento y lo manda a Drive.

Uso:
  python -m live.clipper --canal westcol            # trabaja mientras haya directo
  python -m live.clipper --canal westcol --probar   # solo revisa que todo conecte
"""
import argparse, asyncio, base64, collections, json, os, re, shutil, statistics, subprocess, sys, time, urllib.request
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
    """Lee los últimos mensajes del chat cada segundo (API pública de Kick) y mide qué tan rápido va."""

    def __init__(self, channel_id):
        self.channel_id = channel_id
        self.msgs = collections.deque()  # (t, puntos)
        self.total = 0
        self.textos = collections.deque(maxlen=600)
        self.vistos = collections.deque(maxlen=3000); self._set = set()
        self.ses = creq.Session(impersonate="chrome")

    def _leer(self):
        r = self.ses.get(f"https://kick.com/api/v2/channels/{self.channel_id}/messages", timeout=15)
        if r.status_code == 429: return None
        r.raise_for_status()
        return (r.json().get("data") or {}).get("messages") or []

    async def escuchar(self, parar):
        espera = 1.0
        while not parar.is_set():
            try:
                arr = await asyncio.to_thread(self._leer)
                if arr is None: espera = min(10, espera * 2); log("Kick pidió bajar el ritmo; espero", espera)
                else:
                    espera = 1.0; now = time.time()
                    for m in arr:
                        if m["id"] in self._set: continue
                        if len(self.vistos) == self.vistos.maxlen: self._set.discard(self.vistos[0])
                        self.vistos.append(m["id"]); self._set.add(m["id"])
                        txt = m.get("content", "")
                        pts = 1 + (2 if RISA.search(txt) else 0) + min(2, txt.count("[emote:"))
                        self.msgs.append((now, pts)); self.total += 1; self.textos.append((now, re.sub(r"\[emote:\d+:([^\]]+)\]", r"\1", txt)))
                    while self.msgs and now - self.msgs[0][0] > 600: self.msgs.popleft()
            except Exception as e:
                log("chat:", type(e).__name__, str(e)[:80]); espera = 5
            await asyncio.sleep(espera)

    def ritmo(self, desde, hasta):
        return sum(p for t, p in self.msgs if desde <= t < hasta) / max(1, hasta - desde)


# ---------------------------------------------------------------- titulares y Drive
def titular(clip_txt):
    key = os.environ.get("GROQ_API_KEY")
    if not key or not clip_txt: return None
    prompt = (f"Clip del directo de {CFG['nombres']}. Mensajes del chat en ese momento:\n{clip_txt[:2500]}\n\n"
              "Escribe UN titular tipo noticia en español de Colombia, 4 a 9 palabras, fórmula quién + qué pasó (ej: 'WestCOL le hace un regalo a Sami'). "
              "Sin comillas ni hashtags. Responde solo el titular.")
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


# ---------------------------------------------------------------- bucle principal
def procesar(rec, chat, slug, outdir, p):
    """Corta el momento, le pone titular y lo sube. p = (hora del pico, cuántas veces más rápido)."""
    try:
        t_pico = p[0] - rec.t0 - CFG["retraso_chat"]
        ini, fin = max(0, t_pico - CFG["segundos_antes"]), t_pico + CFG["segundos_despues"] - 2
        nombre = f"{slug}_{datetime.fromtimestamp(p[0], ZoneInfo('America/Bogota')):%Y%m%d_%H%M%S}"
        ruta = outdir / f"{nombre}.mp4"
        if not rec.cortar(ini, fin, ruta): log("no se pudo cortar", nombre); return False
        txt = "\n".join(t for (t0, t) in list(chat.textos) if p[0] - 25 <= t0 <= p[0] + 5)
        tit = titular(txt) or ""
        nota = f"{tit}\nPico de chat x{p[1]:.1f} · canal {slug}"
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
    ultimo_clip, n_clips, pendientes, trabajos = 0.0, 0, [], []
    base_hist = collections.deque(maxlen=120)  # ritmo cada 5 s de los últimos 10 min

    try:
        while time.time() < fin_trabajo:
            await asyncio.sleep(5)
            now = time.time()
            if not rec.vivo():
                log("la grabación paró (fin del directo o caída); reviso de nuevo")
                info = canal_info(slug)
                if not info.get("livestream"): break
                rec = Grabador(info["playback_url"], Path("rec") / f"{slug}_{int(now)}")
                continue
            r = chat.ritmo(now - 8, now); base_hist.append(r)
            base = statistics.median(base_hist) if len(base_hist) >= 12 else None
            if probar or int(now) % 60 < 5:
                log(f"chat: {chat.total} mensajes, ritmo {r:.1f}/s, base {base if base is None else round(base, 1)}, pedazos {len(list(rec.dir.glob('s*.ts')))}")
            # pico: el chat va al menos 2,3 veces más rápido que lo normal
            if base is not None and r >= max(CFG["ritmo_minimo"], base * CFG["factor_pico"]) and now - ultimo_clip > CFG["espera_entre_clips"]:
                ultimo_clip = now
                log(f"🔥 pico de chat: {r:.1f}/s (normal {base:.1f}/s)")
                pendientes.append((now, r / max(base, 0.1)))
            # el clip se corta unos segundos después del pico, para incluir la reacción
            for p in list(pendientes):
                if now - p[0] >= CFG["segundos_despues"]:
                    pendientes.remove(p)
                    # en otro hilo, para no dejar de leer el chat mientras corta y sube
                    trabajos.append(asyncio.create_task(asyncio.to_thread(procesar, rec, chat, slug, outdir, p)))
                    n_clips += 1
                    if n_clips >= CFG["clips_max_por_corrida"]: fin_trabajo = 0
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

"""Encargos que deja el editor en Drive. Corre en segundo plano dentro del robot de directos y no gasta IA.

- PEDIDO_…  un enlace de Kick, Twitch, TikTok, X…: lo baja y lo deja en la carpeta como `pegado_…mp4`.
- PROG_…    un video por publicar en TikTok (sus partes son PROGV_…): lo entrega a Buffer con la hora y la descripción que
            puso el dueño. Buffer es un programa auditado por TikTok: los que no lo están solo pueden publicar en privado.
            Plan gratis de Buffer: 10 en espera a la vez. Aquí la cola es más larga y se van entregando a medida que salen.

La clave de Buffer la pega el dueño en los secretos de GitHub (BUFFER_KEY). Nunca va en el repositorio.
"""
import base64, csv, json, os, re, subprocess, tempfile, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from live import clipper as K

log, creq = K.log, K.creq
API, SUBIR, CUPO, ANTES = "https://api.buffer.com", "https://uploads.buffer.com/uploads", 10, 120
REDES = {"kick.com": "Kick", "twitch.tv": "Twitch", "tiktok.com": "TikTok", "x.com": "X", "twitter.com": "X", "instagram.com": "Instagram", "facebook.com": "Facebook", "fb.watch": "Facebook", "youtube.com": "YouTube", "youtu.be": "YouTube", "reddit.com": "Reddit", "streamable.com": "Streamable"}
candado = threading.Lock(); _canal = {}


def red(url):
    m = re.match(r"https://([\w.-]+)/\S+$", url or ""); h = m[1].lower() if m else ""
    return next((n for d, n in REDES.items() if h == d or h.endswith("." + d)), None)


def puente(cuerpo=None, **q):
    url = os.environ["DRIVE_WEBHOOK"]
    r = creq.post(url, data=json.dumps(cuerpo).encode(), headers={"Content-Type": "application/json"}, timeout=300, allow_redirects=True) if cuerpo else creq.get(url, params=q or None, timeout=300)
    j = r.json()
    if not j.get("ok"): raise RuntimeError(f"Drive: {str(j.get('error'))[:120]}")
    return j


def anotar(e, **cambios):
    e["d"].update(cambios); puente({"anotar": e["id"], "note": json.dumps(e["d"], ensure_ascii=False)})


# ---------------------------------------------------------------- enlaces
def bajar(url, carpeta):
    r = subprocess.run(["yt-dlp", "-q", "--no-playlist", "--no-warnings", "--impersonate", "chrome", "--match-filter", "duration<=?900", "--max-filesize", "400M", "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/bv*[height<=1080]+ba/b",
                        "--merge-output-format", "mp4", "--write-info-json", "-o", str(carpeta / "v.%(ext)s"), "--", url], capture_output=True, text=True, timeout=600)
    v = next((f for f in carpeta.glob("v.*") if f.suffix in (".mp4", ".mkv", ".webm", ".mov")), None)
    if not v: raise RuntimeError(r.stderr[-300:] or "dura más de 15 minutos")
    try: info = json.loads((carpeta / "v.info.json").read_text())
    except Exception: info = {}
    return v, info


def aligerar(v, carpeta, tope=32):
    """MP4 normal y por debajo de lo que aguanta el puente de Drive."""
    p = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name", "-of", "json", str(v)], capture_output=True, text=True).stdout); dur = float(p["format"].get("duration") or 30)
    cod = {s["codec_type"]: s["codec_name"] for s in p["streams"]}
    if v.suffix == ".mp4" and cod.get("video") == "h264" and cod.get("audio", "aac") == "aac" and v.stat().st_size < tope * 1e6: return v
    s = carpeta / "listo.mp4"; kb = min(9000, int(tope * 8000 / max(1, dur)) - 160)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(v), "-vf", "scale='min(1920,iw)':-2", "-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{kb}k", "-maxrate", f"{int(kb * 1.2)}k", "-bufsize", f"{kb * 2}k", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(s)], check=True, timeout=900)
    return s


def enlace(e):
    url = e["d"].get("url", ""); r = red(url)
    if not r: return anotar(e, estado="error", error="No reconozco ese enlace.")
    log("enlace de", r)
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        try: v, info = bajar(url, t); v = aligerar(v, t)
        except Exception as x:
            m = str(x); log("  no se pudo:", m[-160:].replace("\n", " "))
            por = {"YouTube": "YouTube no deja bajar videos desde la nube.", "Instagram": "Instagram pide iniciar sesión.", "Facebook": "Facebook pide iniciar sesión."}.get(r) or ("Ese video es privado o ya no existe." if re.search(r"private|not available|404|removed|login", m, re.I) else "Dura más de 15 minutos." if "15 minutos" in m else f"{r} no lo dejó bajar.")
            return anotar(e, estado="error", error=por + " Descárguelo usted y péguelo aquí con Ctrl+V.")
        tit = re.sub(r"\s+", " ", info.get("title") or info.get("description") or f"Video de {r}")[:110]; nom = f"pegado_{datetime.now(timezone(timedelta(hours=-5))):%Y%m%d_%H%M%S}_{re.sub(r'[^A-Za-z0-9]+', '_', r)}.mp4"
        if not K.a_drive(v, nom, f"{tit}\nPegado desde {r} · {info.get('uploader') or info.get('channel') or ''}\n{url[:300]}"): return anotar(e, estado="error", error="No pude guardarlo en Drive. Intente de nuevo.")
        anotar(e, estado="listo", archivo=nom)


# ---------------------------------------------------------------- Buffer
def buffer(q, **v):
    r = creq.post(API, json={"query": q, "variables": v}, headers={"Authorization": "Bearer " + os.environ["BUFFER_KEY"].strip()}, timeout=60)
    if r.status_code == 401: raise PermissionError("Buffer no aceptó la clave. Genere otra y péguela de nuevo en GitHub.")
    if r.status_code == 429: raise RuntimeError("Buffer pidió esperar")
    j = r.json()
    if j.get("errors"): raise RuntimeError("Buffer: " + str(j["errors"][0].get("message"))[:200])
    return j["data"]


def canal():
    """La organización y el canal de TikTok conectados."""
    if _canal: return _canal
    for o in buffer("query{account{organizations{id name}}}")["account"]["organizations"]:
        for c in buffer("query($i:ChannelsInput!){channels(input:$i){id name service}}", i={"organizationId": o["id"]})["channels"]:
            if str(c["service"]).lower() == "tiktok": _canal.update(org=o["id"], id=c["id"], nombre=c["name"]); log("Buffer: TikTok conectado"); return _canal
    raise PermissionError("Buffer no tiene conectada una cuenta de TikTok. Conéctela en Buffer.")


def subir_video(datos, nombre, org):
    b = lambda x: base64.b64encode(x.encode()).decode()
    r = creq.post(SUBIR, data=datos, headers={"Authorization": "Bearer " + os.environ["BUFFER_KEY"].strip(), "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream", "Upload-Length": str(len(datos)), "Upload-Metadata": f"filename {b(nombre)},organizationId {b(org)}"}, timeout=600)
    if r.status_code not in (200, 201): raise RuntimeError(f"Buffer no recibió el video ({r.status_code}): {r.text[:150]}")
    return r.json()["id"]


CREAR = "mutation($i:CreatePostInput!){createPost(input:$i){__typename ... on PostActionSuccess{post{id dueAt status}} ... on MutationError{message}}}"


def entregar(e, partes):
    d = e["d"]; c = canal(); hora = max(d["hora"] / 1000, time.time() + ANTES)
    if not d.get("video"):
        trozos = sorted(partes.get(d["clave"], []), key=lambda p: p["name"])
        if len(trozos) < d.get("partes", 1):
            if time.time() - d["creado"] / 1000 > 1800: anotar(e, estado="error", error="El video no terminó de subir. Prográmelo de nuevo.")
            return False
        datos = b"".join(base64.b64decode(puente(id=p["id"])["data"]) for p in trozos); d["video"] = subir_video(datos, d["clave"] + ".mp4", c["org"])
        anotar(e)
    i = {"text": d["texto"][:2200], "channelId": c["id"], "schedulingType": "automatic", "mode": "customScheduled", "dueAt": datetime.fromtimestamp(hora, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"), "assets": [{"video": {"id": d["video"]}}]}
    for k in range(6):
        p = buffer(CREAR, i=i)["createPost"]
        if p.get("post"): break
        m = str(p.get("message") or p.get("__typename"))
        if re.search(r"process|not ready|ready", m, re.I) and k < 5: time.sleep(12); continue
        if re.search(r"limit", m + str(p.get("__typename")), re.I): log("Buffer lleno por ahora:", m[:120]); return None
        anotar(e, estado="error", error="Buffer: " + m[:200]); return False
    anotar(e, estado="en_buffer", post=p["post"]["id"], sale=int(hora * 1000), error="")
    for t in partes.get(d["clave"], []):
        try: puente({"borrar": t["id"]})
        except Exception as x: log("no pude borrar una parte:", type(x).__name__)
    log(f"TikTok: programado para las {datetime.fromtimestamp(hora).strftime('%H:%M')} UTC"); return True


def revisar(e):
    """Después de la hora, pregunta a Buffer si salió."""
    d = e["d"]; ahora = time.time()
    if ahora < d.get("sale", d["hora"]) / 1000 + 420 or ahora - d.get("visto", 0) < 900: return
    p = buffer("query($i:PostInput!){post(input:$i){id status sentAt externalLink error{message}}}", i={"id": d["post"]})["post"]; s = str(p["status"]).lower()
    if s == "sent": anotar(e, estado="publicado", url=p.get("externalLink") or "", salio=p.get("sentAt") or ""); log("TikTok: publicado")
    elif s == "error": anotar(e, estado="error", error="TikTok no lo aceptó: " + str((p.get("error") or {}).get("message"))[:200])
    else: anotar(e, visto=int(ahora))


def publicar(cola):
    L = [e for e in cola if e["name"].startswith("PROG_")]
    if not L: return
    partes = {}
    for p in cola:
        if p["name"].startswith("PROGV_"): partes.setdefault(p["name"][6:].rsplit("_", 1)[0], []).append(p)
    if not os.environ.get("BUFFER_KEY", "").strip():
        for e in L:
            if e["d"].get("estado") == "pendiente" and not e["d"].get("error"): anotar(e, error="Falta conectar TikTok: siga los pasos de «Conectar mi TikTok».")
        return
    try: canal()
    except PermissionError as x:
        for e in L:
            if e["d"].get("estado") == "pendiente" and e["d"].get("error") != str(x): anotar(e, error=str(x))
        return
    for e in L:
        d = e["d"]
        try:
            if d.get("estado") == "cancelar":
                if d.get("post"): buffer("mutation($i:DeletePostInput!){deletePost(input:$i){__typename}}", i={"id": d["post"]})
                for t in partes.get(d["clave"], []): puente({"borrar": t["id"]})
                puente({"borrar": e["id"]}); log("TikTok: cancelado uno"); d["estado"] = "borrado"
            elif d.get("estado") == "en_buffer": revisar(e)
            elif d.get("estado") in ("publicado", "error") and time.time() - d["creado"] / 1000 > 12 * 86400:
                for t in partes.get(d["clave"], []): puente({"borrar": t["id"]})
                puente({"borrar": e["id"]})
        except Exception as x: log("encargo:", type(x).__name__, str(x)[:160])
    libres = CUPO - sum(e["d"].get("estado") == "en_buffer" for e in L)
    for e in sorted((e for e in L if e["d"].get("estado") == "pendiente"), key=lambda e: e["d"]["hora"]):
        if libres <= 0: break
        if time.time() - e["d"]["hora"] / 1000 > 3 * 3600: anotar(e, estado="error", error="Se pasó la hora antes de poder entregarlo. Prográmelo de nuevo."); continue
        try:
            r = entregar(e, partes)
            if r is None: break
            libres -= bool(r)
        except Exception as x: log("programar:", type(x).__name__, str(x)[:200]); e["d"].get("fallos", 0) >= 4 and anotar(e, estado="error", error=str(x)[:200]) or anotar(e, fallos=e["d"].get("fallos", 0) + 1)


def atender():
    if not os.environ.get("DRIVE_WEBHOOK") or not candado.acquire(blocking=False): return
    try:
        cola = puente(list=1).get("cola") or []
        for e in cola:
            try: e["d"] = json.loads(e["note"] or "{}")
            except ValueError: e["d"] = {}
        for e in cola:
            if e["name"].startswith("PEDIDO_"):
                if e["d"].get("estado") == "pendiente": enlace(e)
                elif time.time() - e["t"] / 1000 > 2 * 86400: puente({"borrar": e["id"]})
        publicar(cola)
    except Exception as x: log("encargos:", type(x).__name__, str(x)[:160])
    finally: candado.release()


def en_segundo_plano(cada=75):
    """Mientras el robot sigue los directos, atiende los encargos sin hacerlos esperar."""
    def ciclo():
        while True: atender(); time.sleep(cada)
    threading.Thread(target=ciclo, daemon=True).start()


def resultados(ruta):
    """Lo publicado por Buffer con lo que TikTok no muestra en la página pública: tiempo promedio visto. Lo usa studio/patrones.py."""
    if not os.environ.get("BUFFER_KEY", "").strip(): return
    c = canal(); reg = {}
    for e in puente(list=1).get("cola") or []:
        if e["name"].startswith("PROG_"):
            d = json.loads(e["note"] or "{}")
            if d.get("post"): reg[d["post"]] = d
    viejo = {r["post"]: r for r in csv.DictReader(open(ruta, encoding="utf-8"))} if os.path.exists(ruta) else {}
    q = "query($i:PostsInput!){posts(first:100,input:$i){edges{node{id text sentAt externalLink metrics{type value}}}}}"
    for n in (x["node"] for x in buffer(q, i={"organizationId": c["org"], "filter": {"status": ["sent"], "channelIds": [c["id"]]}})["posts"]["edges"]):
        d = reg.get(n["id"], {}); m = {str(k["type"]): k["value"] for k in n.get("metrics") or []}; v = re.search(r"/video/(\d+)", n.get("externalLink") or ""); r = viejo.setdefault(n["id"], {"post": n["id"]})
        r.update({"video": v[1] if v else r.get("video", ""), "salio": n.get("sentAt") or "", "vistas": m.get("views", ""), "promedio_s": m.get("averageTimeWatched", ""), "likes": m.get("likes", ""), "compartidos": m.get("shares", "")})
        for k in ("plantilla", "titular", "dur", "origen", "nota"):
            if d.get(k) not in (None, ""): r[k] = d[k]
    if viejo:
        with open(ruta, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, ["post", "video", "salio", "plantilla", "titular", "dur", "origen", "nota", "vistas", "promedio_s", "likes", "compartidos"], extrasaction="ignore"); w.writeheader(); w.writerows(viejo.values())


if __name__ == "__main__":
    atender()

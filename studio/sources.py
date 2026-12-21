"""Descarga de fuentes: YouTube, Kick, Twitch, TikTok (yt-dlp) y Google Drive (gdown).

Para transmisiones largas primero se baja solo el audio (para transcribir y elegir momentos)
y después solo los tramos de video que se van a usar.
"""
import glob, os, re, subprocess


def is_drive(url):
    return "drive.google.com" in url or "docs.google.com" in url


def _cookies():
    """Si existe el secreto YT_COOKIES (formato Netscape), yt-dlp lo usa para que YouTube no bloquee el servidor."""
    txt = os.environ.get("YT_COOKIES", "").strip()
    if not txt:
        return []
    path = os.path.join(os.path.expanduser("~"), ".yt_cookies.txt")
    if not os.path.exists(path):
        open(path, "w").write(txt + "\n")
    return ["--cookies", path]


def run(cmd):
    if cmd and cmd[0] == "yt-dlp":
        cmd = [cmd[0], *_cookies(), "--extractor-args", "youtube:player_client=default,tv,web_safari", *cmd[1:]]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(" ".join(cmd[:4]) + "...\n" + (p.stderr or p.stdout)[-2000:])
    return p.stdout


def info(url):
    if is_drive(url):
        return {"title": "drive", "duration": None, "uploader": "", "url": url}
    import json
    out = run(["yt-dlp", "-J", "--no-playlist", "--no-warnings", url])
    d = json.loads(out)
    return {"title": d.get("title", ""), "duration": d.get("duration"), "uploader": d.get("uploader") or d.get("channel", ""),
            "url": url, "id": d.get("id"), "extractor": d.get("extractor_key")}


def download_full(url, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "source.mp4")
    if os.path.exists(dst):
        return dst
    if is_drive(url):
        flag = ["--folder"] if "/folders/" in url else ["--fuzzy"]
        run(["gdown", *flag, url, "-O", out_dir + "/"])
        vids = [f for f in glob.glob(out_dir + "/**/*", recursive=True) if f.lower().endswith((".mp4", ".mov", ".mkv", ".webm"))]
        if not vids:
            raise RuntimeError("El enlace de Drive no tiene videos (o no es público: compártelo como 'cualquiera con el enlace').")
        os.rename(max(vids, key=os.path.getsize), dst)
        return dst
    run(["yt-dlp", "--no-playlist", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b", "--merge-output-format", "mp4",
         "-o", dst, url])
    return dst


def download_audio(url, out_dir):
    """Solo audio (rápido) para transcribir transmisiones largas."""
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "audio.m4a")
    if os.path.exists(dst):
        return dst
    run(["yt-dlp", "--no-playlist", "-f", "ba/b", "-x", "--audio-format", "m4a", "-o", os.path.join(out_dir, "audio.%(ext)s"), url])
    return dst


def download_section(url, start, end, out_path):
    """Solo el tramo [start, end] del video (con 2 s de margen)."""
    if os.path.exists(out_path):
        return out_path
    a, b = max(0, start - 2), end + 2
    run(["yt-dlp", "--no-playlist", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b", "--merge-output-format", "mp4",
         "--download-sections", f"*{a:.2f}-{b:.2f}", "--force-keyframes-at-cuts", "-o", out_path, url])
    return out_path


def download_folder(url, out_dir, limit=12):
    """Carpeta pública de Drive: devuelve la lista de videos (uno por fuente)."""
    os.makedirs(out_dir, exist_ok=True)
    run(["gdown", "--folder", "--remaining-ok", url, "-O", out_dir + "/"])
    vids = sorted(f for f in glob.glob(out_dir + "/**/*", recursive=True) if f.lower().endswith((".mp4", ".mov", ".mkv", ".webm")))
    return vids[:limit]

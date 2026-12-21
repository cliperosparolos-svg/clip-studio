"""Render vertical 1080x1920 de un clip con una receta de edición.

Cada fotograma se arma en Python (encuadre, zoom, gradación, sacudida) y se envía a ffmpeg,
que añade el audio (con los mismos recortes de silencio) y los subtítulos ASS.
"""
import json, os, re, subprocess
import numpy as np
import cv2

W, H, FPS = 1080, 1920, 30
FONTS = os.path.join(os.path.dirname(__file__), "fonts")


# ------------------------------------------------------------------ recortes de silencio
def keep_intervals(words, start, end, max_gap=0.45, pad=0.12):
    """Intervalos (relativos al inicio) que se conservan quitando silencios largos."""
    dur = end - start
    if not words:
        return [(0.0, dur)]
    out, a = [], max(0.0, words[0]["start"] - pad)
    last = words[0]["end"]
    for w in words[1:]:
        if w["start"] - last > max_gap:
            out.append((a, min(dur, last + pad)))
            a = max(0.0, w["start"] - pad)
        last = w["end"]
    out.append((a, min(dur, last + pad + 0.25)))
    return [(x, y) for x, y in out if y - x > 0.05]


def remap(t, keeps):
    """Tiempo original -> tiempo de salida tras los recortes."""
    acc = 0.0
    for a, b in keeps:
        if t < a:
            return acc
        if t <= b:
            return acc + (t - a)
        acc += b - a
    return acc


# ------------------------------------------------------------------ gradación
def _lut(gamma=1.0, contrast=1.0, lift=0):
    x = np.arange(256, dtype=np.float32) / 255
    y = np.clip(((x ** (1 / gamma)) - 0.5) * contrast + 0.5 + lift / 255, 0, 1)
    return (y * 255).astype(np.uint8)


GRADES = {
    "ninguna": None,
    "natural": {"lut": (_lut(1.0, 1.06), _lut(1.0, 1.06), _lut(1.0, 1.06)), "sat": 1.05},
    "viva": {"lut": (_lut(1.0, 1.15), _lut(1.0, 1.15), _lut(1.05, 1.15)), "sat": 1.25},
    "calida": {"lut": (_lut(0.97, 1.08, -6), _lut(1.0, 1.08), _lut(1.04, 1.08, 8)), "sat": 1.08},
    "cine": {"lut": (_lut(1.0, 1.12, 6), _lut(1.0, 1.1), _lut(1.0, 1.12, -4)), "sat": 0.9},
}


def grade(fr, name):
    g = GRADES.get(name)
    if not g:
        return fr
    b, gch, r = cv2.split(fr)
    fr = cv2.merge([cv2.LUT(b, g["lut"][0]), cv2.LUT(gch, g["lut"][1]), cv2.LUT(r, g["lut"][2])])
    if abs(g["sat"] - 1) > 0.01:
        gray = cv2.cvtColor(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        fr = cv2.addWeighted(fr, g["sat"], gray, 1 - g["sat"], 0)
    return fr


# ------------------------------------------------------------------ encuadre
def _crop_to(fr, cx, cy, ow, oh, zoom=1.0, face_w=None):
    """Recorta alrededor de (cx, cy) normalizados con la proporción ow:oh y escala a ow x oh."""
    sh, sw = fr.shape[:2]
    ar = ow / oh
    ch = sh / zoom
    cw = ch * ar
    if cw > sw:
        cw = sw / zoom; ch = cw / ar
    if face_w:  # con caras pequeñas, acercar para que la cara ocupe ~45 % del ancho
        target = face_w * sw / 0.45
        if target < cw:
            cw = max(target, cw / 2.2); ch = cw / ar
    x = np.clip(cx * sw - cw / 2, 0, sw - cw)
    y = np.clip(cy * sh - ch * 0.42, 0, sh - ch)
    M = np.float32([[ow / cw, 0, -x * ow / cw], [0, oh / ch, -y * oh / ch]])
    return cv2.warpAffine(fr, M, (ow, oh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _fit(fr, zoom=1.0, bg_cache={}):
    """Cuadro completo al ancho, con fondo del mismo video desenfocado."""
    sh, sw = fr.shape[:2]
    small = cv2.resize(fr, (W // 8, H // 8))
    bg = cv2.GaussianBlur(cv2.resize(_crop_to(small, 0.5, 0.5, W // 8, H // 8), (W, H)), (0, 0), 18)
    bg = cv2.addWeighted(bg, 0.55, np.zeros_like(bg), 0.45, 0)
    nh = int(sh * W / sw * zoom) // 2 * 2
    fg = cv2.resize(fr, (int(W * zoom) // 2 * 2, nh))
    if fg.shape[1] > W:
        off = (fg.shape[1] - W) // 2; fg = fg[:, off:off + W]
    y = (H - fg.shape[0]) // 2 - 80
    bg[y:y + fg.shape[0], :fg.shape[1]] = fg
    return bg


def compose(fr, shot, zoom, cam=None):
    m = shot["mode"]
    if m == "stack":
        a = _crop_to(fr, shot["cx"], shot["cy"], W, H // 2, zoom, shot.get("fw"))
        s2 = shot["second"]
        b = _crop_to(fr, s2["cx"], s2["cy"], W, H // 2, zoom, s2.get("fw"))
        out = np.vstack([a, b]); out[H // 2 - 3:H // 2 + 3] = 0
        return out
    if m == "cam_top":  # webcam arriba, juego/escena abajo
        a = _crop_to(fr, shot["cx"], shot["cy"], W, int(H * 0.42), 1.0, shot.get("fw"))
        b = _crop_to(fr, 0.5, 0.5, W, H - int(H * 0.42), zoom)
        return np.vstack([a, b])
    if m == "fit":
        return _fit(fr, zoom)
    return _crop_to(fr, cam[0] if cam else shot["cx"], cam[1] if cam else shot["cy"], W, H, zoom, shot.get("fw"))


# ------------------------------------------------------------------ subtítulos
def _t(t):
    t = max(0.0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def _wrap(text, width):
    out, line = [], ""
    for wd in text.split():
        if line and len(line) + 1 + len(wd) > width:
            out.append(line); line = wd
        else:
            line = (line + " " + wd).strip()
    if line:
        out.append(line)
    return "\\N".join(out)


CAPTION_STYLES = {
    # nombre: (tamaño, mayúsculas, color resaltado, borde, caja, palabras por bloque)
    "karaoke": dict(size=88, upper=True, hi="&H0000E5FF&", outline=7, box=False, words=3),
    "caja": dict(size=78, upper=False, hi="&H00FFFFFF&", outline=14, box=True, words=4),
    "grande": dict(size=110, upper=True, hi="&H0038D7FF&", outline=9, box=False, words=2),
    "minimal": dict(size=68, upper=False, hi="&H00FFFFFF&", outline=5, box=False, words=5),
}


def build_ass(words, recipe, layout, dur):
    st = CAPTION_STYLES[recipe.get("captions", "karaoke")]
    font = "Montserrat Black" if recipe.get("captions") == "grande" else "Montserrat ExtraBold"
    sub_y = {"stack": 960, "cam_top": 820, "fit": 1500}.get(layout, 1280)
    hook_y = 250 if layout != "stack" else 120
    back = "&H002A2AC8" if st["box"] else "&H64000000"
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},{st['size']},&H00FFFFFF,&H00FFFFFF,{back if st['box'] else '&H00000000'},{back},-1,0,0,0,100,100,0,0,{3 if st['box'] else 1},{st['outline']},{0 if st['box'] else 3},5,70,70,0,1
Style: Hook,Montserrat ExtraBold,64,&H00111111,&H00111111,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,22,0,8,90,90,{hook_y},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    hook = recipe.get("hook", "")
    if hook:
        ev.append(f"Dialogue: 2,{_t(0)},{_t(min(3.2, dur))},Hook,,0,0,0,,{{\\fad(80,200)\\fscx85\\fscy85\\t(0,120,\\fscx100\\fscy100)}}{_wrap(_esc(hook.upper()), 18)}")
    for k, txt in enumerate(recipe.get("textos", [])):  # textos fijos en pantalla (p. ej. la marca)
        ev.append(f"Dialogue: 3,{_t(0)},{_t(dur)},Hook,,0,0,{560 + 90 * k},,{{\\an2\\fs72}}{_esc(txt)}")
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= st["words"] or w["start"] - cur[-1]["end"] > 0.4 or re.search(r"[.,!?;:]$", cur[-1]["w"])):
            chunks.append(cur); cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    for ci, ch in enumerate(chunks):
        toks = [_esc(x["w"].upper() if st["upper"] else x["w"]) for x in ch]
        nxt = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else dur
        for k, w in enumerate(ch):
            t0 = w["start"]
            t1 = ch[k + 1]["start"] if k + 1 < len(ch) else min(w["end"] + 0.15, nxt)
            if t1 <= t0:
                continue
            parts = [f"{{\\c{st['hi']}\\fscx110\\fscy110}}{tok}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}" if j == k and not st["box"] else tok for j, tok in enumerate(toks)]
            pop = "{\\fscx90\\fscy90\\t(0,70,\\fscx100\\fscy100)}" if k == 0 else ""
            ev.append(f"Dialogue: 1,{_t(t0)},{_t(t1)},Sub,,0,0,0,,{{\\pos(540,{sub_y})}}{pop}{' '.join(parts)}")
    return head + "\n".join(ev) + "\n"


# ------------------------------------------------------------------ énfasis (para zooms y sacudidas)
def emphasis_times(video, start, end, words, keeps, top=0.08):
    sr = 16000
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", video,
                          "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], capture_output=True).stdout
    a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    hop = sr // 10
    rms = np.array([np.sqrt(np.mean(a[i:i + hop] ** 2) + 1e-12) for i in range(0, max(len(a) - hop, 1), hop)])
    if len(rms) < 5:
        return []
    thr = np.quantile(rms, 1 - top)
    peaks, last = [], -9
    for i, v in enumerate(rms):
        t = i / 10
        if v >= thr and t - last > 2.5:
            peaks.append(remap(t, keeps)); last = t
    return peaks


# ------------------------------------------------------------------ render
def render(video, words_all, clip, recipe, speaker_info, out_path, preset="veryfast", crf=21):
    start, end = float(clip["start"]), float(clip["end"])
    dur_src = end - start
    words = [dict(w, start=w["start"] - start, end=w["end"] - start) for w in words_all if w["end"] > start and w["start"] < end]
    keeps = keep_intervals(words, start, end) if recipe.get("jumpcut") else [(0.0, dur_src)]
    out_dur = sum(b - a for a, b in keeps)
    wout = [dict(w, start=remap(w["start"], keeps), end=remap(w["end"], keeps)) for w in words]
    shots = speaker_info["shots"]
    emph = emphasis_times(video, start, end, words, keeps) if recipe.get("zoom") in ("golpe",) or recipe.get("shake") else []
    base = os.path.splitext(out_path)[0]
    ass_path = base + ".ass"
    layout_main = max(shots, key=lambda s: s["t1"] - s["t0"])["mode"]
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(build_ass(wout, recipe, layout_main, out_dur))
    # audio con los mismos cortes
    sel = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in keeps)
    music = recipe.get("music_path")
    ass_arg = ass_path.replace(":", "\\:").replace("'", "\\'")
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-ss", f"{start:.3f}", "-t", f"{dur_src:.3f}", "-i", music or video,
           "-filter_complex", f"[0:v]subtitles='{ass_arg}':fontsdir='{FONTS}',format=yuv420p[v];"
                              + (f"[1:a]atrim=0:{out_dur:.3f},loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]" if music else
                                 f"[1:a]aselect='{sel}',asetpts=N/SR/TB,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"),
           "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    cap = cv2.VideoCapture(video)
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30
    cam = None
    n_out = int(out_dur * FPS)
    cur_src = -1.0
    frame = None
    ki, acc = 0, 0.0
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    pos = start
    for i in range(n_out):
        to = i / FPS
        while ki < len(keeps) - 1 and to >= acc + (keeps[ki][1] - keeps[ki][0]):
            acc += keeps[ki][1] - keeps[ki][0]; ki += 1
        ts = keeps[ki][0] + (to - acc)  # tiempo en el tramo original
        want = start + ts
        if want + 0.5 / src_fps < pos or want - pos > 1.0:  # salto (recorte) -> buscar
            cap.set(cv2.CAP_PROP_POS_MSEC, want * 1000); pos = want; frame = None
        while frame is None or pos + 0.5 / src_fps < want:
            ok, fr = cap.read()
            if not ok:
                break
            frame = fr; pos = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        if frame is None:
            break
        shot = next((s for s in shots if s["t0"] <= ts < s["t1"]), shots[-1])
        # cámara suave dentro de un plano; corte seco al cambiar de plano
        target = (shot["cx"], shot["cy"])
        if cam is None or shot is not getattr(compose, "_last", None):
            cam = target
        else:
            cam = (cam[0] * 0.9 + target[0] * 0.1, cam[1] * 0.9 + target[1] * 0.1)
        compose._last = shot
        z = 1.0
        if recipe.get("zoom") == "empuje":
            z = 1.0 + 0.06 * (to / max(out_dur, 1))
        elif recipe.get("zoom") == "golpe":
            for p in emph:
                d = to - p
                if 0 <= d < 1.2:
                    z = max(z, 1.0 + 0.14 * (min(d / 0.12, 1.0) if d < 0.12 else max(0.0, 1 - (d - 0.6) / 0.6) if d > 0.6 else 1.0))
        img = compose(frame, shot, z, cam)
        if recipe.get("shake"):
            for p in emph:
                d = to - p
                if 0 <= d < 0.25:
                    amp = 14 * (1 - d / 0.25)
                    M = np.float32([[1, 0, amp * np.sin(d * 90)], [0, 1, amp * np.cos(d * 70)]])
                    img = cv2.warpAffine(img, M, (W, H), borderMode=cv2.BORDER_REPLICATE)
                    if d < 0.06:
                        img = cv2.addWeighted(img, 0.75, np.full_like(img, 255), 0.25, 0)
        img = grade(img, recipe.get("grade", "natural"))
        if recipe.get("progress", True):
            cv2.rectangle(img, (0, 0), (int(W * to / max(out_dur, 1e-3)), 9), (255, 139, 46), -1)
        try:
            proc.stdin.write(img.tobytes())
        except BrokenPipeError:
            break
    cap.release()
    proc.stdin.close()
    err = proc.stderr.read().decode(errors="ignore")
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg: " + err[-1500:])
    return {"out": out_path, "duration": round(out_dur, 2), "cut_seconds": round(dur_src - out_dur, 2),
            "emphasis": [round(e, 2) for e in emph], "shots": len(shots), "layout": layout_main}

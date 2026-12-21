"""Clips sin voz (gameplay, videos de marca en otro idioma): elegir tramos por acción visual
y generar una pista musical propia (sin derechos de autor)."""
import random, subprocess, wave
import numpy as np
import cv2


def pick(video, n, camp, length=(18, 28)):
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
    step = 0.5
    energy, prev, t = [], None, 0.0
    while t < total:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(cv2.resize(fr, (160, 90)), cv2.COLOR_BGR2GRAY).astype(np.float32)
        energy.append(float(np.abs(g - prev).mean()) if prev is not None else 0.0)
        prev = g; t += step
    cap.release()
    e = np.array(energy)
    hooks = camp.get("ganchos_por_nombre", {})
    import os as _os
    name = _os.path.basename(video).lower()
    named = [h for k, h in hooks.items() if k in name]
    hooks = named + camp.get("ganchos", ["Top momentos XSHOT en Roblox", "POV: eres pro de XSHOT", "¿Quién gana este duelo XSHOT?",
                                 "El mejor tiro con XSHOT", "Esto pasó en XSHOT Blitz FPS"])
    win = max(1, min(int(length[1] / step), len(e) - 1))
    scores = [(e[i:i + win].mean(), i * step) for i in range(0, max(1, len(e) - win), max(1, int(4 / step)))]
    out, used = [], []
    for sc, a in sorted(scores, reverse=True):
        b = min(a + random.uniform(*length), total - 0.2)
        if b - a >= 10 and all(b < u0 or a > u1 for u0, u1 in used):
            used.append((a, b))
            k = len(out)
            out.append({"inicio": round(a, 2), "fin": round(b, 2), "gancho": hooks[k % len(hooks)],
                        "descripcion": camp.get("descripcion_base", ""), "hashtags": camp.get("hashtags_fijos", []),
                        "puntaje": round(sc, 2), "tipo": "visual"})
        if len(out) >= n:
            break
    return sorted(out, key=lambda c: c["inicio"])


def music(path, dur, seed=0, sr=44100):
    """Base electrónica simple (bombo, caja, bajo y acordes) generada aquí: libre de derechos."""
    rng = np.random.default_rng(seed)
    bpm = rng.choice([100, 110, 120, 128]); beat = 60 / bpm
    n = int(dur * sr); t = np.arange(n) / sr
    out = np.zeros(n, np.float32)
    roots = rng.choice([[55, 65.4, 73.4, 49], [61.7, 55, 82.4, 73.4], [55, 49, 65.4, 61.7]])
    for b in range(int(dur / beat) + 1):
        i0 = int(b * beat * sr)
        if i0 >= n:
            break
        kt = np.arange(int(0.2 * sr)) / sr
        kick = np.sin(2 * np.pi * (50 + 90 * np.exp(-kt * 25)) * kt) * np.exp(-kt * 12)
        j = min(n, i0 + len(kick)); out[i0:j] += 0.9 * kick[:j - i0]
        if b % 2 == 1:
            st = rng.standard_normal(int(0.12 * sr)).astype(np.float32) * np.exp(-np.arange(int(0.12 * sr)) / sr * 30)
            j = min(n, i0 + len(st)); out[i0:j] += 0.35 * st[:j - i0]
        h0 = i0 + int(beat / 2 * sr)
        if h0 < n:
            hh = rng.standard_normal(int(0.03 * sr)).astype(np.float32) * 0.12
            j = min(n, h0 + len(hh)); out[h0:j] += hh[:j - h0]
        f = roots[(b // 4) % 4]
        bl = np.arange(int(beat * sr)) / sr
        bass = 0.35 * np.sign(np.sin(2 * np.pi * f * bl)) * np.exp(-bl * 3)
        j = min(n, i0 + len(bass)); out[i0:j] += bass[:j - i0]
    out = np.convolve(out, np.ones(6) / 6, "same")
    out /= np.abs(out).max() + 1e-9
    pcm = (out * 0.8 * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())
    return path

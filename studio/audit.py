"""Auditoría automática de cada clip: hoja de contactos y puntaje 0-100 con motivos."""
import json, re, subprocess
import numpy as np
import cv2


def loudness(path):
    p = subprocess.run(["ffmpeg", "-i", path, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr, re.S)
    if not m:
        return None, None
    d = json.loads(m.group(0))
    return float(d["input_i"]), float(d["input_tp"])


def sheet(mp4, out_jpg, n=6):
    cap = cv2.VideoCapture(mp4)
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1
    tiles, dark = [], 0
    for k in range(n):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (k + 0.5) / n))
        ok, fr = cap.read()
        if not ok:
            fr = np.zeros((1920, 1080, 3), np.uint8)
        dark += fr.mean() < 18
        fr = cv2.resize(fr, (216, 384))
        ov = fr.copy()  # zonas que tapa la interfaz de TikTok
        cv2.rectangle(ov, (0, 384 - 70), (216, 384), (0, 0, 255), -1)
        cv2.rectangle(ov, (216 - 34, 120), (216, 320), (0, 0, 255), -1)
        tiles.append(cv2.addWeighted(ov, 0.22, fr, 0.78, 0))
    cap.release()
    cv2.imwrite(out_jpg, cv2.hconcat(tiles), [cv2.IMWRITE_JPEG_QUALITY, 82])
    return dark


def audit(mp4, clip, render_info, speaker_info, words_in_clip):
    lufs, tp = loudness(mp4)
    dark = sheet(mp4, mp4[:-4] + "_hoja.jpg")
    dur = render_info["duration"]
    first_word = min((w["start"] for w in words_in_clip), default=9) - float(clip["start"])
    modes = {}
    for s in speaker_info["shots"]:
        modes[s["mode"]] = modes.get(s["mode"], 0) + s["t1"] - s["t0"]
    total = sum(modes.values()) or 1
    checks = {
        "duracion_15_60s": 15 <= dur <= 60,
        "habla_en_el_primer_segundo": first_word <= 1.0,
        "volumen_-16_a_-12_LUFS": lufs is not None and -16.5 <= lufs <= -11.5,
        "sin_cuadros_negros": dark == 0,
        "subtitulos": len(words_in_clip) >= dur * 1.2,
        "gancho_escrito": bool(clip.get("gancho")),
        # nunca un plano de una sola persona sin evidencia clara de que es quien habla
        "encuadre_seguro": all(s.get("certainty", 9) >= 1.5 for s in speaker_info["shots"] if s["mode"] == "speaker"),
    }
    if clip.get("sin_voz"):  # gameplay con música: no aplica voz ni subtítulos
        checks["habla_en_el_primer_segundo"] = True
        checks["subtitulos"] = True
    checks = {k: bool(v) for k, v in checks.items()}
    weights = {"duracion_15_60s": 15, "habla_en_el_primer_segundo": 20, "volumen_-16_a_-12_LUFS": 10, "sin_cuadros_negros": 10,
               "subtitulos": 15, "gancho_escrito": 15, "encuadre_seguro": 15}
    score = sum(weights[k] for k, v in checks.items() if v)
    return {"puntaje": score, "aprobado": score >= 75, "checks": checks, "lufs": lufs, "true_peak": tp,
            "duracion": float(dur), "planos": {k: round(v / total, 2) for k, v in modes.items()},
            "deteccion": speaker_info.get("detector"), "metodo_hablante": speaker_info.get("method")}

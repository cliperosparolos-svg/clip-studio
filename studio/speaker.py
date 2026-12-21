"""Encuadre por hablante activo.

Idea: en cada instante encuadrar a la persona que está hablando, no a la cara más grande.
Señales por cara: movimiento de la zona de la boca (diferencia entre fotogramas) y,
como respaldo, tamaño y posición. Se cruza con la energía del audio: si nadie habla,
se mantiene el plano anterior. Cambios de plano con histéresis para evitar saltos.

Salida: lista de planos [{"t0","t1","cx","cy","w","h","track","mode"}] en segundos
relativos al inicio del tramo, más un resumen de calidad para la auditoría.
"""
import os, subprocess, math
import numpy as np
import cv2

SAMPLE_FPS = 15.0
ANALYSIS_W = 800


def _cascades():
    here = os.path.join(os.path.dirname(__file__), "models")
    base = getattr(getattr(cv2, "data", None), "haarcascades", "") or ""
    out = []
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml"):
        p = os.path.join(here, name)
        if not os.path.exists(p):
            p = os.path.join(base, name)
        if os.path.exists(p):
            c = cv2.CascadeClassifier(p)
            if not c.empty():
                out.append((name, c))
    return out


def _yunet():
    """Detector DNN opcional (más preciso). Se usa si el modelo está disponible."""
    p = os.environ.get("YUNET_MODEL", os.path.join(os.path.dirname(__file__), "models", "face_detection_yunet_2023mar.onnx"))
    if os.path.exists(p) and os.path.getsize(p) > 100000 and hasattr(cv2, "FaceDetectorYN"):
        try:
            return cv2.FaceDetectorYN.create(p, "", (320, 320), 0.7, 0.3, 50)
        except Exception:
            return None
    return None


_LM = None
def _landmarker():
    """Malla facial de 468 puntos (MediaPipe, empaquetada en face-detection-tflite) con LiteRT."""
    global _LM
    if _LM is not None:
        return _LM or None
    try:
        import importlib.util
        from ai_edge_litert.interpreter import Interpreter
        d = os.path.dirname(importlib.util.find_spec("fdlite").origin)
        it = Interpreter(model_path=os.path.join(d, "data", "face_landmark.tflite"), num_threads=2)
        it.allocate_tensors()
        _LM = (it, it.get_input_details()[0]["index"], it.get_output_details()[0]["index"])
    except Exception:
        _LM = False
    return _LM or None


def lip_aperture(frame, box_full):
    """Apertura de labios normalizada por la altura de la cara (0 = cerrada)."""
    lm = _landmarker()
    if lm is None:
        return None
    it, inp, out = lm
    x, y, w, h = box_full
    cx, cy, sz = x + w / 2, y + h / 2, max(w, h) * 1.6
    H, W = frame.shape[:2]
    x0, y0, x1, y1 = int(max(0, cx - sz / 2)), int(max(0, cy - sz / 2)), int(min(W, cx + sz / 2)), int(min(H, cy + sz / 2))
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0 or min(crop.shape[:2]) < 24:
        return None
    im = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB), (192, 192)).astype(np.float32) / 255.0
    it.set_tensor(inp, im[None]); it.invoke()
    p = it.get_tensor(out).reshape(468, 3)
    fh = np.linalg.norm(p[10, :2] - p[152, :2])
    # giro de la cabeza: nariz (1) respecto al punto medio de los ojos (33, 263)
    eye_mid = (p[33, 0] + p[263, 0]) / 2
    eye_d = abs(p[263, 0] - p[33, 0])
    yaw = float(abs(p[1, 0] - eye_mid) / max(eye_d, 1e-3))
    return float(np.linalg.norm(p[13, :2] - p[14, :2]) / max(fh, 1e-3)), yaw


def audio_rms(video, start, end, fps=SAMPLE_FPS):
    sr = 16000
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", video,
                          "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], capture_output=True).stdout
    a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
    hop = int(sr / fps)
    n = max(1, len(a) // hop)
    r = np.array([np.sqrt(np.mean(a[i * hop:(i + 1) * hop] ** 2) + 1e-12) for i in range(n)])
    db = 20 * np.log10(r + 1e-9)
    thr = max(np.percentile(db, 20) + 4, np.percentile(db, 95) - 22)  # voz: por encima del ruido y cerca del nivel del habla
    return db, db > thr


def _detect(frame_small, cascades, yunet):
    h, w = frame_small.shape[:2]
    boxes = []
    if yunet is not None:
        yunet.setInputSize((w, h))
        _, faces = yunet.detect(frame_small)
        if faces is not None:
            for f in faces:
                x, y, bw, bh = f[:4]
                boxes.append((float(x), float(y), float(bw), float(bh)))
        return boxes
    gray = cv2.equalizeHist(cv2.cvtColor(frame_small, cv2.COLOR_BGR2GRAY))
    for name, c in cascades:
        found = list(c.detectMultiScale(gray, 1.12, 5, minSize=(44, 44)))
        if "profile" in name:  # perfiles mirando al otro lado
            flip = c.detectMultiScale(cv2.flip(gray, 1), 1.12, 5, minSize=(44, 44))
            found += [(w - x - bw, y, bw, bh) for (x, y, bw, bh) in flip]
        boxes += [tuple(map(float, b)) for b in found]
    # descartar "caras" sin piel (textos, logos, cajas del gancho)
    ycc = cv2.cvtColor(frame_small, cv2.COLOR_BGR2YCrCb)
    def skin(b):
        x, y, bw, bh = [int(v) for v in b]
        p = ycc[max(0, y + bh // 4):y + bh * 3 // 4, max(0, x + bw // 4):x + bw * 3 // 4]
        if p.size == 0:
            return 0
        m = (p[..., 1] > 133) & (p[..., 1] < 178) & (p[..., 2] > 77) & (p[..., 2] < 130)
        return float(m.mean())
    boxes = [b for b in boxes if skin(b) > 0.3]
    # fusionar duplicados (frontal y perfil de la misma cara)
    merged = []
    for b in sorted(boxes, key=lambda b: -b[2] * b[3]):
        cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
        if all(abs(cx - (m[0] + m[2] / 2)) > m[2] * 0.6 or abs(cy - (m[1] + m[3] / 2)) > m[3] * 0.6 for m in merged):
            merged.append(b)
    return merged


class _Track:
    def __init__(self, tid, box, i):
        self.id, self.box, self.last, self.hits = tid, box, i, 1
        self.motion = {}   # índice de muestra -> energía de boca
        self.aper = {}     # índice -> apertura de labios
        self.yaw = {}      # índice -> giro de cabeza (0 = de frente)
        self.app = None    # histograma de color de la cara (para no confundir personas)
        self.boxes = {}

    def center(self):
        x, y, w, h = self.box
        return x + w / 2, y + h / 2


def analyze(video, start, end, sample_fps=SAMPLE_FPS):
    cap = cv2.VideoCapture(video)
    src_w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
    src_h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
    scale = ANALYSIS_W / src_w
    cascades, yunet = _cascades(), _yunet()
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    tracks, prev_gray, next_id = [], None, 0
    prev_hist, cuts = None, []
    n_samples = int((end - start) * sample_fps)
    t_next = start
    i = 0
    detector = "yunet" if yunet is not None else "haar"
    while i < n_samples:
        ok = cap.grab()
        if not ok:
            break
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        if t + 1e-3 < t_next:
            continue
        ok, fr = cap.retrieve()
        if not ok:
            break
        small = cv2.resize(fr, (ANALYSIS_W, int(src_h * scale)))
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (3, 3), 0)
        hist = cv2.calcHist([cv2.cvtColor(small, cv2.COLOR_BGR2HSV)], [0, 1], None, [24, 24], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        if prev_hist is not None and cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA) > 0.35:
            cuts.append(i)
            for tr in tracks:
                tr.last = -10 ** 6  # tras un corte de cámara nadie hereda la pista anterior
            prev_gray = None
        prev_hist = hist
        if i % 3 == 0 or not tracks:
            dets = _detect(small, cascades, yunet)
        else:
            dets = [tr.box for tr in tracks if i - tr.last <= 1]
        # asociar detecciones a pistas por cercanía del centro
        used = set()
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        def app_of(b):
            x, y, w, h = [int(v) for v in b]
            patch = hsv[max(0, y):y + h, max(0, x):x + w]
            if patch.size == 0:
                return None
            hh = cv2.calcHist([patch], [0, 1], None, [16, 16], [0, 180, 0, 256]); cv2.normalize(hh, hh)
            return hh
        for d in dets:
            ad = app_of(d)
            dcx, dcy = d[0] + d[2] / 2, d[1] + d[3] / 2
            best, bd = None, 1e9
            for tr in tracks:
                if tr.id in used or i - tr.last > sample_fps * 3:
                    continue
                cx, cy = tr.center()
                dist = math.hypot(dcx - cx, dcy - cy) / max(d[2], 1)
                if dist < 0.9 and dist < bd:
                    if ad is not None and tr.app is not None and cv2.compareHist(tr.app, ad, cv2.HISTCMP_BHATTACHARYYA) > 0.42:
                        continue  # misma posición pero otra persona
                    best, bd = tr, dist
            if best is None:
                best = _Track(next_id, d, i); next_id += 1; tracks.append(best)
            else:
                a = 0.6
                best.box = tuple(a * o + (1 - a) * n for o, n in zip(best.box, d)); best.last = i; best.hits += 1
            if ad is not None:
                best.app = ad if best.app is None else cv2.addWeighted(best.app, 0.9, ad, 0.1, 0)
            used.add(best.id)
            best.boxes[i] = best.box
        # energía de movimiento en la boca de cada pista visible
        if prev_gray is not None:
            for tr in tracks:
                if i - tr.last > 2:
                    continue
                x, y, w, h = tr.box
                mx0, mx1 = int(x + w * 0.22), int(x + w * 0.78)
                my0, my1 = int(y + h * 0.62), int(min(gray.shape[0], y + h * 1.05))
                if mx1 - mx0 < 6 or my1 - my0 < 4:
                    continue
                d = cv2.absdiff(gray[my0:my1, mx0:mx1], prev_gray[my0:my1, mx0:mx1]).astype(np.float32)
                # restar el movimiento global de la cabeza (frente) para aislar la boca
                fy0, fy1 = int(y + h * 0.15), int(y + h * 0.45)
                fd = cv2.absdiff(gray[fy0:fy1, mx0:mx1], prev_gray[fy0:fy1, mx0:mx1]).astype(np.float32)
                tr.motion[i] = max(0.0, float(d.mean()) - 0.8 * float(fd.mean() if fd.size else 0))
        for tr in tracks:
            if tr.last == i:
                ap = lip_aperture(fr, tuple(v / scale for v in tr.box))
                if ap is not None:
                    tr.aper[i], tr.yaw[i] = ap
        prev_gray = gray
        i += 1
        t_next = start + i / sample_fps
    cap.release()
    n = i
    tracks = [t for t in tracks if t.hits >= max(3, n * 0.08)]
    db, voiced = audio_rms(video, start, end, sample_fps)
    voiced = np.pad(voiced, (0, max(0, n - len(voiced))))[:n]
    if not tracks:
        return {"shots": [{"t0": 0.0, "t1": end - start, "cx": 0.5, "cy": 0.45, "fw": 0.0, "track": -1, "mode": "center"}],
                "faces": 0, "detector": detector, "src": (src_w, src_h), "confidence": 0.0}
    # matriz pistas x muestras
    M = np.zeros((len(tracks), n), np.float32)
    present = np.zeros((len(tracks), n), bool)
    for k, tr in enumerate(tracks):
        for j, v in tr.motion.items():
            if j < n:
                M[k, j] = v
        for j in tr.boxes:
            if j < n:
                present[k, j] = True
        # rellenar presencia en huecos cortos
        idx = np.where(present[k])[0]
        for a, b in zip(idx[:-1], idx[1:]):
            if b - a <= sample_fps * 1.5:
                present[k, a:b] = True
    # al empezar una escena, una cara detectada en el primer segundo y medio cuenta desde el corte
    sc = sorted(set([0] + [c for c in cuts if 0 < c < n])) + [n]
    for a, nxt in zip(sc[:-1], sc[1:]):
        for k in range(len(tracks)):
            idx = np.where(present[k, a:min(nxt, a + int(sample_fps * 1.5))])[0]
            if len(idx):
                present[k, a:a + idx[0]] = True
    # normalizar por pista (cada boca tiene su propio nivel de ruido)
    for k in range(len(tracks)):
        vals = M[k][present[k]]
        if len(vals) > 5:
            lo, hi = np.percentile(vals, 20), np.percentile(vals, 95)
            M[k] = np.clip((M[k] - lo) / max(hi - lo, 1e-3), 0, 1.5)
    win = int(sample_fps * 0.8)
    ker = np.ones(win) / win
    S_mov = np.array([np.convolve(M[k] * present[k], ker, "same") for k in range(len(tracks))])
    # sincronía boca-voz: la boca de quien habla se mueve al ritmo de las sílabas
    env = np.pad(db, (0, max(0, n - len(db))))[:n].astype(np.float32)
    env = np.abs(np.diff(env, prepend=env[:1]))
    cw = int(sample_fps * 2.0)
    S_sync = np.zeros_like(S_mov)
    for k in range(len(tracks)):
        mk = M[k]
        for j in range(n):
            a, b = max(0, j - cw // 2), min(n, j + cw // 2)
            if present[k, a:b].mean() < 0.6 or b - a < 8:
                continue
            x, y = mk[a:b], env[a:b]
            if x.std() < 1e-4 or y.std() < 1e-4:
                continue
            S_sync[k, j] = max(0.0, float(np.corrcoef(x, y)[0, 1]))
    use_lips = sum(len(t.aper) for t in tracks) > n * 0.3
    if use_lips:
        A = np.full((len(tracks), n), np.nan, np.float32)
        for k, tr in enumerate(tracks):
            for j, v in tr.aper.items():
                if j < n:
                    A[k, j] = v
        hw = int(sample_fps * 0.6)
        S_lip = np.zeros((len(tracks), n), np.float32)
        for k in range(len(tracks)):
            for j in range(n):
                seg = A[k, max(0, j - hw):j + hw]
                seg = seg[~np.isnan(seg)]
                if len(seg) >= 5:
                    S_lip[k, j] = float(seg.std())
        # sincronía apertura-voz: corr(apertura, nivel de audio) en ventanas de 2 s
        lvl = np.pad(db, (0, max(0, n - len(db))))[:n].astype(np.float32)
        S_async = np.zeros_like(S_lip)
        for k in range(len(tracks)):
            for j in range(0, n):
                a, b = max(0, j - cw // 2), min(n, j + cw // 2)
                x = A[k, a:b]; ok = ~np.isnan(x)
                if ok.sum() < 10:
                    continue
                xv, yv = x[ok], lvl[a:b][ok]
                if xv.std() < 1e-4 or yv.std() < 1e-3:
                    continue
                S_async[k, j] = max(0.0, float(np.corrcoef(xv, yv)[0, 1]))
        # una cara de perfil da puntos inestables: se pondera por qué tan de frente está
        Fr = np.ones((len(tracks), n), np.float32)
        for k, tr in enumerate(tracks):
            ys = np.full(n, np.nan, np.float32)
            for j, v in tr.yaw.items():
                if j < n:
                    ys[j] = v
            for j in range(n):
                seg = ys[max(0, j - hw):j + hw]; seg = seg[~np.isnan(seg)]
                if len(seg):
                    Fr[k, j] = float(np.clip(1.0 - (np.median(seg) - 0.15) / 0.45, 0.25, 1.0))
        S = np.minimum(S_lip / 0.02, 1.5) * (0.35 + S_async) * Fr
    else:
        S = 0.4 * S_mov + 1.0 * S_sync
    # quien habla tiende a seguir hablando: sumar la evidencia media de la pista en su escena
    bounds = sorted(set([0] + [c for c in cuts if 0 < c < n] + [n]))
    SM = np.zeros_like(S)
    for a, b in zip(bounds[:-1], bounds[1:]):
        if b > a:
            seg0 = S[:, a:b] * voiced[None, a:b]
            SM[:, a:b] = (seg0.sum(1) / np.maximum(present[:, a:b].sum(1), 1))[:, None] * present[:, a:b]
    for a, b in zip(bounds[:-1], bounds[1:]):
        if b - a < 3:
            continue
        seg = S[:, a:b] * voiced[None, a:b]
        cnt = np.maximum(present[:, a:b].sum(1), 1)
        S[:, a:b] += 0.8 * (seg.sum(1) / cnt)[:, None] * present[:, a:b]
    method = "labios" if use_lips else "movimiento"
    S = S * voiced[None, :]  # sólo cuenta cuando hay voz
    # decisión con histéresis
    total = S.sum(1) + 0.02 * present.sum(1)
    weak = S.max(0) < (0.35 if use_lips else 0.08)  # nadie muestra señal clara: quedarse con quien más habla en el clip
    main = int(np.argmax(total))
    first = [k for k in range(len(tracks)) if present[k, : int(sample_fps * 2)].any()]
    cur = max(first, key=lambda k: total[k]) if first else main
    assign = np.zeros(n, int)
    hold, min_shot = 0, int(sample_fps * 1.4)
    since = 0
    for j in range(n):
        cand = int(np.argmax(S[:, j])) if not weak[j] else int(np.argmax(SM[:, j] + 1e-3 * present[:, j]))
        if cand != cur and S[cand, j] > S[cur, j] * 1.3 + (0.01 if use_lips else 0.05) and present[cand, j]:
            hold += 1
        else:
            hold = 0
        if not present[cur, j] and present[:, j].any():
            cur, hold, since = int(np.argmax(SM[:, j] + 1e-3 * present[:, j])), 0, 0
        elif hold >= int(sample_fps * 0.5) and since >= min_shot:
            cur, hold, since = cand, 0, 0
        assign[j] = cur
        since += 1
    # planos: se decide por escena (entre cortes de cámara)
    H_an = src_h * scale
    def box_of(k, j0, j1):
        bx = [tracks[k].boxes[q] for q in range(j0, j1) if q in tracks[k].boxes] or [tracks[k].box]
        x, y, w, h = np.median(np.array(bx), axis=0)
        return {"cx": float((x + w / 2) / ANALYSIS_W), "cy": float((y + h / 2) / H_an), "fw": float(w / ANALYSIS_W)}
    shots = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        if b <= a:
            continue
        here = [k for k in range(len(tracks)) if present[k, a:b].mean() > 0.4]
        if not here:
            shots.append({"t0": a / sample_fps, "t1": b / sample_fps, "mode": "fit", "track": -1, "cx": 0.5, "cy": 0.5, "fw": 0.0})
            continue
        ev = sorted(here, key=lambda k: -SM[k, a:b].max())
        if len(ev) == 1:
            bx = box_of(ev[0], a, b)
            mode = "cam_top" if bx["fw"] < 0.11 else "speaker"  # cara pequeña = webcam encima del juego
            shots.append({"t0": a / sample_fps, "t1": b / sample_fps, "mode": mode, "track": int(tracks[ev[0]].id), **bx})
            continue
        s1, s2 = SM[ev[0], a:b].max(), SM[ev[1], a:b].max()
        if s1 < 1.5 * s2 + 1e-6 or s1 <= 0:
            # no hay certeza de quién habla: mostrar a los dos (nunca encuadrar solo al que calla)
            top, bot = box_of(ev[0], a, b), box_of(ev[1], a, b)
            shots.append({"t0": a / sample_fps, "t1": b / sample_fps, "mode": "stack", "track": int(tracks[ev[0]].id),
                          **top, "second": bot, "certainty": float(s1 / max(s2, 1e-6))})
            continue
        j0 = a
        for j in range(a + 1, b + 1):
            if j == b or assign[j] != assign[j0]:
                k = assign[j0] if assign[j0] in here else ev[0]
                shots.append({"t0": j0 / sample_fps, "t1": j / sample_fps, "mode": "speaker", "track": int(tracks[k].id),
                              **box_of(k, j0, j), "certainty": float(s1 / max(s2, 1e-6))})
                j0 = j
    # unir planos contiguos iguales y absorber planos de menos de 0,5 s
    merged = []
    for sh in shots:
        if merged and (sh["t1"] - sh["t0"] < 0.5 or (sh["mode"] == merged[-1]["mode"] and sh["track"] == merged[-1]["track"])):
            merged[-1]["t1"] = sh["t1"]
        else:
            merged.append(sh)
    shots = merged
    shots[-1]["t1"] = end - start
    talk = S.max(0)[voiced]
    conf = float(np.clip(np.mean(talk > (0.5 if use_lips else 0.15)) if len(talk) else 0, 0, 1))
    both = 0.0
    if len(tracks) >= 2:  # diálogo rápido: dos personas hablando en la misma ventana de 3 s
        top2 = np.sort(S, 0)[-2:]
        both = float(np.mean((top2[0] > (0.6 if use_lips else 0.25)) & (top2[1] > (0.6 if use_lips else 0.25))))
    if os.environ.get("SPEAKER_DEBUG"):
        for j in range(0, n, int(sample_fps)):
            print(f"{j/sample_fps:5.1f}s voz={int(voiced[j])} " + " ".join(f"t{tracks[k].id}@{tracks[k].center()[0]/ANALYSIS_W:.2f}:{'%.2f'%S[k,j] if present[k,j] else '  - '}" for k in range(len(tracks))) + f" -> t{tracks[assign[j]].id}")
        print("cortes", [round(c / sample_fps, 1) for c in cuts])
    return {"shots": shots, "faces": len(tracks), "detector": detector, "src": (src_w, src_h),
            "confidence": conf, "overlap_talk": both, "method": method,
            "tracks": [{"id": t.id, "cx": float(t.center()[0] / ANALYSIS_W), "fw": float(t.box[2] / ANALYSIS_W)} for t in tracks]}

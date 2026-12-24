"""Lee la portada de cada video: texto en pantalla, formato, caras y luz.

En este nicho casi nadie escribe el titular en la descripción: va pintado en el video. Sin leer la portada, un modelo
no sabría de qué trata el clip. Guarda solo medidas y texto en data/portadas.csv, nunca la imagen.
"""
import csv, os, re, subprocess, tempfile, threading, urllib.request
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .metrics import DATA

RUTA = os.path.join(DATA, "portadas.csv")
CAMPOS = ["id", "formato", "caja", "caras", "cara_max", "luz", "color", "texto"]
cv2.setNumThreads(1); HILO = threading.local()


def detector():
    """Uno por hilo: compartirlo tumba el programa."""
    if not hasattr(HILO, "d"): HILO.d = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    return HILO.d


SOBRA = re.compile(r"\b(kick|rainbet|colclips\w*|wcol\w*|tiktok|gigaclips)\b", re.I)


def ocr(img, psm=6):
    """Palabras que Tesseract lee con seguridad: (texto, confianza total)."""
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        cv2.imwrite(f.name, img)
        t = subprocess.run(["tesseract", f.name, "-", "-l", "spa", "--psm", str(psm), "tsv"], capture_output=True, text=True, timeout=40, env={**os.environ, "OMP_THREAD_LIMIT": "1"}).stdout  # sin esto, los hilos de Tesseract se estorban
    pal = []
    for l in t.splitlines()[1:]:
        c = l.split("\t")
        if len(c) == 12 and float(c[10]) >= 55 and re.search(r"[a-záéíóúñ0-9]", c[11], re.I): pal.append((c[11], float(c[10])))
    return " ".join(p for p, _ in pal), sum(c for p, c in pal if len(p) > 1)


def cajas_blancas(img):
    """Rectángulos blancos con letra negra (el titular tipo noticia)."""
    H, W = img.shape[:2]; m = (img.min(2) > 222).astype("uint8"); m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((max(3, H // 90), max(3, W // 45)), "uint8"))
    out = []
    for x, y, w, h, a in cv2.connectedComponentsWithStats(m)[2][1:]:
        if w > 0.28 * W and 0.02 * H < h < 0.26 * H and a > 0.72 * w * h:
            r = img[y:y + h, x:x + w].max(2)
            if 0.04 < (r < 110).mean() < 0.5: out.append((x, y, w, h))
    return out


def medir(img):
    img = cv2.resize(img, (540, round(img.shape[0] * 540 / img.shape[1])), interpolation=cv2.INTER_AREA if img.shape[1] > 540 else cv2.INTER_CUBIC); H, W = img.shape[:2]
    gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY); lado = np.concatenate([gris[:, :W // 12], gris[:, -W // 12:]], 1)  # en los bordes no estorba el titular
    neg = (np.percentile(lado, 85, axis=1) < 7); franjas = np.flatnonzero(np.diff(np.concatenate([[0], (~neg).astype(int), [0]]))).reshape(-1, 2)
    ini, fin = max(franjas, key=lambda k: k[1] - k[0]) if len(franjas) else (0, H); arriba, abajo = int(ini), int(H - fin)  # el tramo más alto que no es negro: así no engaña un logo en la esquina
    alto = H - arriba - abajo; prop = W / max(1, alto)
    formato = "lleno" if arriba < 0.06 * H and abajo < 0.06 * H else "cuadrado" if 0.8 < prop < 1.4 else "ancho" if prop >= 1.4 else "alto"
    zona = img[arriba:H - abajo] if alto > 40 else img
    g2 = cv2.cvtColor(zona, cv2.COLOR_BGR2GRAY)
    if formato == "lleno":  # ¿son dos mitades? un corte horizontal de lado a lado
        d = np.abs(np.diff(g2.astype("float32"), axis=0)); f = (d > 22).mean(1); k = int(np.argmax(f[int(.3 * H):int(.7 * H)])) + int(.3 * H)
        if f[k] > 0.6: formato = "dividido"
    cj = cajas_blancas(img); caras = detector().detectMultiScale(cv2.equalizeHist(g2), 1.12, 6, minSize=(W // 11, W // 11))
    cand = []
    for x, y, w, h in cj[:3]: cand.append(ocr(cv2.resize(img[max(0, y - 4):y + h + 4, max(0, x - 4):x + w + 4], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)))
    t, c = " ".join(p[0] for p in cand), sum(p[1] for p in cand)
    if c < 120:  # letra blanca con borde negro dentro del clip
        grande = cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC); m = (grande.min(2) > 205).astype("uint8") * 255
        n, lab, est, _ = cv2.connectedComponentsWithStats(m); malo = [i for i in range(1, n) if est[i][3] > 0.05 * 2 * H or est[i][2] > 0.2 * 2 * W or est[i][4] < 12]; m[np.isin(lab, malo)] = 0
        t2, c2 = ocr(255 - m, 11)
        if c2 > c: t = t2
    t = re.sub(r"\s+", " ", re.sub(r"[^\wáéíóúñÁÉÍÓÚÑ¿?¡!%$ ]", " ", SOBRA.sub("", t))).strip()
    return {"formato": formato, "caja": int(bool(cj)), "caras": len(caras), "cara_max": round(float(max([w / W for _, _, w, _ in caras], default=0)), 2), "luz": round(float(g2.mean())),
            "color": round(float(cv2.cvtColor(zona, cv2.COLOR_BGR2HSV)[..., 1].mean())), "texto": t[:160]}


def cargar():
    return {r["id"]: r for r in csv.DictReader(open(RUTA, encoding="utf-8"))} if os.path.exists(RUTA) else {}


def guardar(vids):
    """Mide las portadas que falten."""
    ya = cargar(); faltan = [v for v in vids if v.get("portada") and v["id"] not in ya]

    def uno(v):
        try:
            b = urllib.request.urlopen(urllib.request.Request(v["portada"], headers={"User-Agent": "Mozilla/5.0"}), timeout=25).read()
            return {"id": v["id"], **medir(cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR))}
        except Exception as e: return type(e).__name__
    with ThreadPoolExecutor(4) as ex:
        res = []
        for r in ex.map(uno, faltan):
            res.append(r)
            if len(res) % 200 == 0: print(f"  {len(res)} de {len(faltan)} portadas", flush=True)
    for r in res:
        if isinstance(r, dict): ya[r["id"]] = r
    with open(RUTA, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, CAMPOS); w.writeheader(); w.writerows(ya.values())
    print(f"Portadas: {sum(isinstance(r, dict) for r in res)} nuevas, {sum(isinstance(r, str) for r in res)} fallaron {set(r for r in res if isinstance(r, str))}, {len(ya)} en total")

"""Elegir los mejores momentos de una transcripción.

Con GROQ_API_KEY: un modelo rápido (llama-3.1-8b) revisa la transmisión por bloques y propone
candidatos; un modelo grande (llama-3.3-70b) elige los finales y escribe gancho, descripción
y hashtags. Sin clave: heurística de energía del audio y palabras de reacción.
"""
import json, os, re, time, urllib.request

FAST, BIG = "llama-3.1-8b-instant", "llama-3.3-70b-versatile"


def _chat(model, system, user, key, max_tokens=1800):
    body = json.dumps({"model": model, "temperature": 0.4, "max_tokens": max_tokens,
                       "response_format": {"type": "json_object"},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
    for _ in range(6):
        req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions", data=body,
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            r = json.loads(urllib.request.urlopen(req, timeout=180).read())
            return json.loads(r["choices"][0]["message"]["content"])
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(min(float(e.headers.get("retry-after") or 20), 90) + 1); continue
            raise RuntimeError(f"Groq {e.code}: {e.read()[:300]}")
        except (json.JSONDecodeError, KeyError):
            continue
    return {}


def _blocks(segments, size=480):
    out, cur, t0 = [], [], None
    for s in segments:
        if t0 is None:
            t0 = s["start"]
        cur.append(f"[{s['start']:.1f}] {s['text']}")
        if s["end"] - t0 > size:
            out.append("\n".join(cur)); cur, t0 = [], None
    if cur:
        out.append("\n".join(cur))
    return out


SCAN = """Eres editor de clips virales para TikTok. Recibes un trozo de transcripción con marcas de tiempo en segundos.
Devuelve JSON {"candidatos":[{"inicio":s,"fin":s,"puntaje":1-10,"porque":"...","tipo":"reaccion|historia|opinion|dato|humor|conflicto"}]}.
Reglas: entre 15 y 50 s; debe entenderse sin contexto; empezar justo en la frase fuerte (no en un saludo);
terminar en un remate, risa o conclusión. Máximo 4 candidatos; si nada vale la pena, lista vacía."""

PICK = """Eres el jefe de contenido de una página de clips en TikTok para público {mercado}.
Elige los {n} mejores clips de esta lista (ya revisados) y devuelve JSON {{"clips":[{{"inicio":s,"fin":s,"gancho":"...","descripcion":"...","hashtags":["#..."],"puntaje":1-10,"tipo":"..."}}]}}.
- gancho: máximo 7 palabras, en {idioma}, que genere curiosidad sin mentir.
- descripcion: 1 frase en {idioma}, natural, sin emojis de más.
- hashtags: exactamente 5 (2 del nicho, 2 del tema, y #fyp).
- No elijas dos clips que se pisen en el tiempo.
Reglas de la campaña: {reglas}"""


def pick_llm(transcript, n, market, language, rules, key):
    cands = []
    for b in _blocks(transcript["segments"]):
        r = _chat(FAST, SCAN, b, key, 900)
        cands += [c for c in r.get("candidatos", []) if isinstance(c, dict) and "inicio" in c]
    cands = sorted(cands, key=lambda c: -float(c.get("puntaje", 0)))[:40]
    if not cands:
        return []
    listing = "\n".join(f"- {c['inicio']:.1f}-{c['fin']:.1f} ({c.get('puntaje')}): {c.get('porque', '')}" for c in cands)
    texts = []
    for c in cands:
        t = " ".join(s["text"] for s in transcript["segments"] if s["end"] > c["inicio"] and s["start"] < c["fin"])
        texts.append(f"{c['inicio']:.1f}-{c['fin']:.1f}: {t[:600]}")
    r = _chat(BIG, PICK.format(n=n, mercado=market, idioma="español" if language.startswith("es") else "inglés", reglas=rules or "ninguna"),
              listing + "\n\nTextos:\n" + "\n".join(texts), key, 2500)
    return r.get("clips", [])


def pick_heuristic(transcript, n):
    """Sin LLM: ventanas de 30 s con más palabras de reacción y más densidad de habla."""
    hot = re.compile(r"(jaja|jsjs|no puede ser|qué|que hp|mk|marica|parce|wow|what|no way|bro|dios|increíble|¡|!|\?)", re.I)
    segs = transcript["segments"]
    if not segs:
        return []
    end = segs[-1]["end"]
    scored = []
    t = 0.0
    while t < end - 15:
        win = [s for s in segs if s["start"] >= t and s["end"] <= t + 32]
        txt = " ".join(s["text"] for s in win)
        score = len(hot.findall(txt)) * 2 + len(txt.split()) / 20
        if win:
            scored.append((score, win[0]["start"], win[-1]["end"]))
        t += 8
    out, used = [], []
    for sc, a, b in sorted(scored, reverse=True):
        if all(b < u0 or a > u1 for u0, u1 in used):
            used.append((a, b))
            out.append({"inicio": a, "fin": b, "gancho": "", "descripcion": "", "hashtags": ["#fyp"], "puntaje": round(sc, 1), "tipo": "auto"})
        if len(out) >= n:
            break
    return out


def snap(clip, words, min_len=12, max_len=58):
    """Ajusta inicio y fin a límites de palabra y a pausas naturales."""
    a, b = float(clip["inicio"]), float(clip["fin"])
    ws = [w for w in words if w["end"] > a - 1.5 and w["start"] < b + 2.5]
    if ws:
        first = min(ws, key=lambda w: abs(w["start"] - a))
        a = first["start"] - 0.08
        enders = [w for w in ws if w["end"] >= b - 1.5 and re.search(r"[.!?]$", w["w"])]
        last = enders[0] if enders else min(ws, key=lambda w: abs(w["end"] - b))
        b = last["end"] + 0.35
    b = min(max(b, a + min_len), a + max_len)
    return dict(clip, inicio=round(max(0, a), 2), fin=round(b, 2))


def choose(transcript, n, market="Colombia y México", language="es", rules=""):
    key = os.environ.get("GROQ_API_KEY")
    clips = []
    if key:
        try:
            clips = pick_llm(transcript, n, market, language, rules, key)
        except Exception as e:
            print("LLM falló, uso heurística:", e)
    if not clips:
        clips = pick_heuristic(transcript, n)
    return [snap(c, transcript["words"]) for c in clips[:n]]

"""Transcripción con marcas por palabra.

1) Groq (gratis, Whisper large-v3-turbo) si hay GROQ_API_KEY: rápido incluso con horas de audio.
2) faster-whisper local en CPU (modelo 'small') como respaldo.
"""
import json, os, subprocess, tempfile, time
import urllib.request

CHUNK = 600  # segundos por trozo enviado a Groq


def _ffmpeg_chunk(src, start, dur, dst):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", src, "-vn", "-ac", "1",
                    "-ar", "16000", "-c:a", "libopus", "-b:a", "24k", dst], check=True)


def _duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout
    return float(out.strip() or 0)


def _groq_chunk(path, language, key):
    boundary = "----clipstudio" + str(int(time.time() * 1000))
    fields = {"model": "whisper-large-v3-turbo", "response_format": "verbose_json", "temperature": "0"}
    if language and language != "auto":
        fields["language"] = language
    body = b""
    for k, v in fields.items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    for g in ("word", "segment"):
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"timestamp_granularities[]\"\r\n\r\n{g}\r\n".encode()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.ogg\"\r\n"
             f"Content-Type: audio/ogg\r\n\r\n").encode() + open(path, "rb").read() + f"\r\n--{boundary}--\r\n".encode()
    for attempt in range(6):
        req = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", data=body,
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            return json.loads(urllib.request.urlopen(req, timeout=300).read())
        except urllib.error.HTTPError as e:
            if e.code == 429:  # límite del plan gratis: esperar y reintentar
                wait = float(e.headers.get("retry-after") or 30)
                print(f"Groq pide esperar {wait:.0f}s"); time.sleep(min(wait, 120) + 1); continue
            raise RuntimeError(f"Groq {e.code}: {e.read()[:300]}")
    raise RuntimeError("Groq: demasiados reintentos")


def transcribe(src, out_json, language="es"):
    if os.path.exists(out_json):
        return json.load(open(out_json))
    key = os.environ.get("GROQ_API_KEY")
    words, segments, lang = [], [], language
    total = _duration(src)
    if key:
        with tempfile.TemporaryDirectory() as td:
            t = 0.0
            while t < total:
                p = os.path.join(td, f"c{int(t)}.ogg")
                _ffmpeg_chunk(src, t, CHUNK + 2, p)
                r = _groq_chunk(p, language, key)
                lang = r.get("language", lang)
                for w in r.get("words", []):
                    if w["start"] < CHUNK or t + CHUNK >= total:
                        words.append({"w": w["word"].strip(), "start": round(t + w["start"], 3), "end": round(t + w["end"], 3)})
                for s in r.get("segments", []):
                    if s["start"] < CHUNK or t + CHUNK >= total:
                        segments.append({"start": round(t + s["start"], 2), "end": round(t + s["end"], 2), "text": s["text"].strip()})
                print(f"transcrito {min(t + CHUNK, total):.0f}/{total:.0f}s", flush=True)
                t += CHUNK
        engine = "groq-whisper-large-v3-turbo"
    else:
        from faster_whisper import WhisperModel
        m = WhisperModel(os.environ.get("WHISPER_MODEL", "small"), device="cpu", compute_type="int8")
        segs, inf = m.transcribe(src, language=None if language == "auto" else language, word_timestamps=True, vad_filter=True)
        for s in segs:
            segments.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()})
            words += [{"w": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)} for w in (s.words or [])]
        lang, engine = inf.language, "faster-whisper-" + os.environ.get("WHISPER_MODEL", "small")
    d = {"language": lang, "engine": engine, "duration": total, "words": words, "segments": segments}
    json.dump(d, open(out_json, "w"), ensure_ascii=False)
    return d

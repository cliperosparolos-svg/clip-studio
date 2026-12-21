"""Orquestador: link -> clips editados, auditados y listos para publicar.

python -m studio.run --url LINK --clips 6 --tipo streamer --idioma es --campana xshot
"""
import argparse, csv, datetime, json, os, re, shutil, sys
from . import sources, transcribe, moments, recipes, speaker, render, audit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_campaign(cid):
    path = os.path.join(ROOT, "campaigns.json")
    if cid and os.path.exists(path):
        for c in json.load(open(path, encoding="utf-8")):
            if c["id"] == cid:
                return c
    return {"id": cid or "libre", "reglas": "", "mercado": "Colombia y México", "cpm": 0, "hashtags_fijos": [], "mencion": ""}


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "fuente"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--clips", type=int, default=6)
    ap.add_argument("--tipo", default="streamer", choices=list(recipes.PROFILES))
    ap.add_argument("--idioma", default="es")
    ap.add_argument("--campana", default="")
    ap.add_argument("--desde", type=float, default=0, help="segundo desde el que buscar (0 = todo)")
    ap.add_argument("--hasta", type=float, default=0)
    ap.add_argument("--out", default=os.path.join(ROOT, "out"))
    ap.add_argument("--preset", default="veryfast")
    ap.add_argument("--sin_voz", action="store_true", help="gameplay o video en otro idioma: silenciar, poner música y textos en español")
    a = ap.parse_args(argv)

    camp = load_campaign(a.campana)
    meta = sources.info(a.url) if not os.path.exists(a.url) else {"title": os.path.basename(a.url), "duration": None, "url": a.url}
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M") + "-" + slug(meta.get("title", ""))
    work = os.path.join(ROOT, "work", slug(meta.get("title", "")))
    out = os.path.join(a.out, run_id)
    os.makedirs(work, exist_ok=True); os.makedirs(out, exist_ok=True)
    print("Fuente:", meta.get("title"), meta.get("duration"), flush=True)

    long_vod = (meta.get("duration") or 0) > 1800 and not sources.is_drive(a.url) and not os.path.exists(a.url)
    if os.path.exists(a.url):
        full = a.url
    elif a.sin_voz and "/folders/" in a.url:
        full = None
    elif long_vod:
        full = None
    else:
        full = sources.download_full(a.url, work)
    audio_src = None if a.sin_voz else (full or sources.download_audio(a.url, work))
    if a.sin_voz:
        tr = {"words": [], "segments": [], "engine": "sin voz", "duration": 0}
    else:
        tr = transcribe.transcribe(audio_src, os.path.join(work, "transcript.json"), a.idioma)
    print(f"Transcripción: {len(tr['words'])} palabras ({tr['engine']})", flush=True)
    if a.desde or a.hasta:
        tr = dict(tr, segments=[s for s in tr["segments"] if s["start"] >= a.desde and (not a.hasta or s["end"] <= a.hasta)])

    vids_by_pick = {}
    if a.sin_voz and "/folders/" in a.url:  # carpeta de la campaña: un clip por cada video
        from . import visual
        picks = []
        for k, v in enumerate(sources.download_folder(a.url, os.path.join(work, "carpeta"), a.clips)):
            for c in visual.pick(v, 1, camp):
                vids_by_pick[len(picks)] = v
                picks.append(c)
        full = None
    elif a.sin_voz:
        from . import visual
        full = full or sources.download_full(a.url, work)
        picks = visual.pick(full, a.clips, camp)
    else:
        picks = moments.choose(tr, a.clips, camp.get("mercado", "Colombia y México"), a.idioma, camp.get("reglas", ""))
    print(f"Momentos elegidos: {len(picks)}", flush=True)
    plans = recipes.plan(len(picks), a.tipo, seed=run_id)
    results = []
    for i, (c, rec) in enumerate(zip(picks, plans), 1):
        cid = f"{run_id}-{i:02d}"
        if (i - 1) in vids_by_pick:
            vid, off = vids_by_pick[i - 1], 0.0
        elif full:
            vid, off = full, 0.0
        else:  # transmisión larga: bajar solo este tramo
            vid = sources.download_section(a.url, c["inicio"], c["fin"], os.path.join(work, f"tramo_{i:02d}.mp4"))
            off = max(0, c["inicio"] - 2)
        start, end = c["inicio"] - off, c["fin"] - off
        words = [dict(w, start=w["start"] - off, end=w["end"] - off) for w in tr["words"] if w["end"] > c["inicio"] and w["start"] < c["fin"]]
        rec = dict(rec, hook=c.get("gancho", ""))
        if a.sin_voz:
            from . import visual
            rec.update(jumpcut=False, captions="minimal", textos=camp.get("textos_fijos", []),
                       music_path=visual.music(os.path.join(work, "musica.wav"), c["fin"] - c["inicio"] + 2, seed=i))
        print(f"[{i}/{len(picks)}] {c['inicio']:.0f}-{c['fin']:.0f}s receta={rec['id']}", flush=True)
        try:
            spk = speaker.analyze(vid, start, end)
            mp4 = os.path.join(out, f"clip_{i:02d}.mp4")
            ri = render.render(vid, words, {"start": start, "end": end}, rec, spk, mp4, preset=a.preset)
            au = audit.audit(mp4, {"start": start, "gancho": c.get("gancho"), "sin_voz": a.sin_voz}, ri, spk, words)
        except Exception as e:
            print("  error:", e, flush=True)
            continue
        tags = list(dict.fromkeys((camp.get("hashtags_fijos") or []) + (c.get("hashtags") or [])))[:5]
        caption = " ".join(x for x in [c.get("descripcion", ""), camp.get("mencion", ""), " ".join(tags)] if x).strip()
        rep = {"id": cid, "fuente": meta.get("url"), "titulo_fuente": meta.get("title"), "inicio": c["inicio"], "fin": c["fin"],
               "campana": camp["id"], "tipo": a.tipo, "receta": rec, "gancho": c.get("gancho", ""), "descripcion_tiktok": caption,
               "puntaje_llm": c.get("puntaje"), "tipo_momento": c.get("tipo"), "render": ri, "auditoria": au,
               "hablante": {"confianza": spk.get("confidence"), "caras": spk.get("faces"), "metodo": spk.get("method")}}
        json.dump(rep, open(mp4[:-4] + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        open(mp4[:-4] + "_descripcion.txt", "w", encoding="utf-8").write(caption + "\n")
        print(f"  listo: {ri['duration']}s puntaje={au['puntaje']} {'APROBADO' if au['aprobado'] else 'REVISAR'}", flush=True)
        results.append(rep)
    # registro para el panel
    reg = os.path.join(ROOT, "data", "clips.csv")
    os.makedirs(os.path.dirname(reg), exist_ok=True)
    new = not os.path.exists(reg)
    with open(reg, "a", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        if new:
            wr.writerow(["id", "fecha", "campana", "tipo", "receta", "subtitulos", "zoom", "gradacion", "sacudida", "recorte_silencios",
                         "duracion", "puntaje_auditoria", "gancho", "descripcion", "url_tiktok"])
        for r in results:
            rc = r["receta"]
            wr.writerow([r["id"], run_id[:8], r["campana"], r["tipo"], rc["id"], rc["captions"], rc["zoom"], rc["grade"], rc.get("shake"),
                         rc.get("jumpcut"), r["render"]["duration"], r["auditoria"]["puntaje"], r["gancho"], r["descripcion_tiktok"], ""])
    json.dump({"run": run_id, "fuente": meta, "clips": results}, open(os.path.join(out, "resumen.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print(f"LISTO: {len(results)} clips en {out}", flush=True)
    return out


if __name__ == "__main__":
    main()

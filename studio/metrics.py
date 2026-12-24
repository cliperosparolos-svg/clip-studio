"""Métricas de TikTok + tendencias del nicho -> docs/data.json para el panel.

Fuentes:
  1. Perfil público (yt-dlp): vistas, likes, comentarios y compartidos de cada video, una foto por día.
  2. Exportaciones de TikTok Studio que dejes en data/studio/ (CSV o XLSX): retención y % visto completo.
  3. Cuentas competidoras (config.json): videos que más rápido suben en las últimas 72 h y sus hashtags.

python -m studio.metrics
"""
import csv, datetime as dt, glob, json, os, re, statistics as st, subprocess
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
NOW = dt.datetime.now(dt.timezone.utc)


def cfg():
    return json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))


def profile(handle, limit=60):
    """Lista de videos del perfil con sus contadores públicos."""
    p = subprocess.run(["yt-dlp", "-J", "--ignore-errors", "--playlist-end", str(limit), "--no-warnings",
                        f"https://www.tiktok.com/@{handle}"], capture_output=True, text=True, timeout=1500)
    try:
        d = json.loads(p.stdout or "{}") or {}
    except json.JSONDecodeError:
        d = {}
    vids = []
    for e in d.get("entries") or []:
        if not e:
            continue
        vids.append({"id": str(e.get("id")), "views": e.get("view_count") or 0, "likes": e.get("like_count") or 0,
                     "comments": e.get("comment_count") or 0, "shares": e.get("repost_count") or 0,
                     "ts": e.get("timestamp") or 0, "title": (e.get("description") or e.get("title") or "")[:300],
                     "duration": e.get("duration") or 0, "url": e.get("webpage_url") or "",
                     "portada": next((t["url"] for k in ("originCover", "cover") for t in e.get("thumbnails") or [] if t.get("id") == k and t.get("url")), e.get("thumbnail") or "")})
    if not vids:
        print(f"Aviso: no pude leer @{handle} ({(p.stderr or '')[-200:].strip()})")
    return vids


def save_snapshot(handle, vids):
    path = os.path.join(DATA, "metrics", "snapshots.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["fecha", "cuenta", "video", "vistas", "likes", "comentarios", "compartidos", "publicado", "duracion", "texto"])
        for v in vids:
            w.writerow([NOW.isoformat(timespec="minutes"), handle, v["id"], v["views"], v["likes"], v["comments"], v["shares"],
                        v["ts"], v["duration"], v["title"]])


def load_snapshots():
    path = os.path.join(DATA, "metrics", "snapshots.csv")
    if not os.path.exists(path):
        return []
    return list(csv.DictReader(open(path, encoding="utf-8")))


def import_studio():
    """Lee exportaciones de TikTok Studio. Reconoce columnas por nombre (español o inglés)."""
    rows = []
    for f in glob.glob(os.path.join(DATA, "studio", "*")):
        try:
            if f.lower().endswith((".xlsx", ".xls")):
                import openpyxl
                wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
                for ws in wb.worksheets:
                    it = ws.iter_rows(values_only=True)
                    head = [str(h or "").strip().lower() for h in next(it, [])]
                    rows += [dict(zip(head, r)) for r in it]
            elif f.lower().endswith(".csv"):
                rows += [{k.strip().lower(): v for k, v in r.items()} for r in csv.DictReader(open(f, encoding="utf-8-sig"))]
        except Exception as e:
            print("No pude leer", f, e)
    def pick(r, *names):
        for k, v in r.items():
            if any(n in k for n in names):
                return v
        return None
    out = {}
    for r in rows:
        link = str(pick(r, "link", "enlace", "url") or "")
        vid = re.search(r"video/(\d+)", link)
        vid = vid.group(1) if vid else str(pick(r, "video id", "id del video") or "")
        if not vid:
            continue
        num = lambda x: float(str(x).replace("%", "").replace(",", ".")) if x not in (None, "") else None
        out[vid] = {"retencion_media_s": num(pick(r, "average watch", "tiempo medio", "tiempo de reproducción promedio")),
                    "visto_completo_pct": num(pick(r, "full video", "completo", "watched full")),
                    "vistas_studio": num(pick(r, "total views", "visualizaciones", "vistas"))}
    return out


def rising(vids, hours=72):
    out = []
    for v in vids:
        if not v["ts"]:
            continue
        age = (NOW.timestamp() - v["ts"]) / 3600
        if 1 <= age <= hours:
            out.append(dict(v, age_h=round(age, 1), vph=round(v["views"] / age)))
    return sorted(out, key=lambda v: -v["vph"])


def hashtags(vids, top=15):
    c = Counter()
    for v in vids:
        for h in re.findall(r"#\w+", v["title"].lower()):
            c[h] += max(1, v.get("vph", v["views"] / 1000))
    return [{"hashtag": h, "peso": round(w)} for h, w in c.most_common(top)]


def match_clips(vids):
    """Une los clips producidos (data/clips.csv) con los videos publicados por texto de la descripción."""
    path = os.path.join(DATA, "clips.csv")
    if not os.path.exists(path):
        return {}
    clips = list(csv.DictReader(open(path, encoding="utf-8")))
    norm = lambda s: re.sub(r"[^a-z0-9áéíóúñ ]", "", (s or "").lower())[:40].strip()
    out = {}
    for c in clips:
        url = c.get("url_tiktok") or ""
        m = re.search(r"video/(\d+)", url)
        if m:
            out[m.group(1)] = c; continue
        key = norm(c.get("descripcion"))
        for v in vids:
            if key and norm(v["title"]).startswith(key[:25]):
                out[v["id"]] = c
    return out


def main():
    c = cfg()
    me = c["cuenta_tiktok"]
    mine = profile(me, c.get("videos_a_leer", 80))
    if mine:
        save_snapshot(me, mine)
    comp = {}
    for h in c.get("competidores", []):
        vs = profile(h, 30)
        if vs:
            save_snapshot(h, vs); comp[h] = vs
    studio = import_studio()
    snaps = load_snapshots()
    if not mine:  # sin lectura nueva: usar la última foto guardada
        last = max((r["fecha"] for r in snaps if r["cuenta"] == me), default=None)
        mine = [{"id": r["video"], "views": int(r["vistas"] or 0), "likes": int(r["likes"] or 0), "comments": int(r["comentarios"] or 0),
                 "shares": int(r["compartidos"] or 0), "ts": int(float(r["publicado"] or 0)), "title": r["texto"],
                 "duration": float(r["duracion"] or 0), "url": f"https://www.tiktok.com/@{me}/video/{r['video']}"}
                for r in snaps if r["cuenta"] == me and r["fecha"] == last]
    # serie diaria de vistas totales de mi cuenta (última foto de cada día)
    by_day = defaultdict(dict)
    for r in snaps:
        if r["cuenta"] == me:
            by_day[r["fecha"][:10]][r["video"]] = int(r["vistas"] or 0)
    daily = [{"dia": d, "vistas_totales": sum(v.values()), "videos": len(v)} for d, v in sorted(by_day.items())]
    clipmap = match_clips(mine)
    # por video
    videos = []
    for v in mine:
        cl = clipmap.get(v["id"], {})
        s = studio.get(v["id"], {})
        posted = dt.datetime.fromtimestamp(v["ts"], dt.timezone(dt.timedelta(hours=-5))) if v["ts"] else None
        er = (v["likes"] + v["comments"] + v["shares"]) / v["views"] * 100 if v["views"] else 0
        videos.append({"id": v["id"], "url": v["url"], "texto": v["title"][:90], "vistas": v["views"], "likes": v["likes"],
                       "comentarios": v["comments"], "compartidos": v["shares"], "engagement_pct": round(er, 2),
                       "publicado": posted.isoformat(timespec="minutes") if posted else "", "hora": posted.hour if posted else None,
                       "duracion": v["duration"], "receta": cl.get("receta", ""), "subtitulos": cl.get("subtitulos", ""),
                       "zoom": cl.get("zoom", ""), "gradacion": cl.get("gradacion", ""), "campana": cl.get("campana", ""),
                       **{k: s.get(k) for k in ("retencion_media_s", "visto_completo_pct")}})
    def med_by(key):
        g = defaultdict(list)
        for v in videos:
            if v.get(key) not in ("", None):
                g[str(v[key])].append(v["vistas"])
        return sorted([{"grupo": k, "mediana_vistas": int(st.median(x)), "videos": len(x)} for k, x in g.items()],
                      key=lambda r: -r["mediana_vistas"])
    camps = {x["id"]: x for x in json.load(open(os.path.join(ROOT, "campaigns.json"), encoding="utf-8"))} if os.path.exists(os.path.join(ROOT, "campaigns.json")) else {}
    earn = defaultdict(float)
    for v in videos:
        cp = camps.get(v["campana"])
        if cp:
            earn[v["campana"]] += min(v["vistas"] / 1000 * cp.get("cpm", 0), cp.get("tope_por_clip", 1e9)) * 0.9
    allcomp = [x for vs in comp.values() for x in vs]
    rise = rising(allcomp)
    vs_sorted = sorted(v["vistas"] for v in videos) or [0]
    out = {"actualizado": NOW.isoformat(timespec="minutes"), "cuenta": me,
           "resumen": {"videos": len(videos), "vistas_totales": sum(v["vistas"] for v in videos),
                       "mediana_vistas": int(st.median(vs_sorted)), "videos_10k": sum(v["vistas"] >= 10000 for v in videos),
                       "ganancia_estimada_usd": round(sum(earn.values()), 2)},
           "diario": daily, "videos": sorted(videos, key=lambda v: v["publicado"], reverse=True),
           "por_hora": med_by("hora"), "por_subtitulos": med_by("subtitulos"), "por_zoom": med_by("zoom"),
           "por_gradacion": med_by("gradacion"), "por_campana": med_by("campana"),
           "ganancias": [{"campana": k, "usd": round(v, 2)} for k, v in earn.items()],
           "tendencias": {"subiendo": [{k: r[k] for k in ("url", "title", "views", "vph", "age_h")} for r in rise[:15]],
                          "hashtags": hashtags(rise or allcomp)}}
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    json.dump(out, open(os.path.join(ROOT, "docs", "data.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Panel actualizado: {len(videos)} videos propios, {len(allcomp)} de competidores")


if __name__ == "__main__":
    main()

"""Recetas de edición: cada clip recibe una combinación distinta, elegida según el tipo de contenido
y repartida en rotación para que el panel pueda comparar qué estilo da más vistas (prueba A/B)."""
import hashlib, itertools

# opciones permitidas por tipo de contenido
PROFILES = {
    "streamer": {"captions": ["karaoke", "grande"], "zoom": ["golpe", "empuje"], "grade": ["viva", "natural"],
                 "shake": [True, False], "jumpcut": [True]},
    "podcast": {"captions": ["karaoke", "caja"], "zoom": ["golpe", "empuje"], "grade": ["natural", "calida", "cine"],
                "shake": [False], "jumpcut": [True]},
    "serie": {"captions": ["minimal", "caja"], "zoom": ["ninguno", "empuje"], "grade": ["ninguna", "cine"],
              "shake": [False], "jumpcut": [False]},
}


def plan(n, content_type="streamer", seed="", fixed=None):
    """Devuelve n recetas distintas en lo posible (rota por todas las combinaciones)."""
    prof = PROFILES.get(content_type, PROFILES["streamer"])
    keys = list(prof)
    combos = list(itertools.product(*[prof[k] for k in keys]))
    off = int(hashlib.sha1(seed.encode()).hexdigest(), 16) % len(combos)
    out = []
    for i in range(n):
        c = dict(zip(keys, combos[(off + i * 7) % len(combos)]))
        c.update(fixed or {})
        c["id"] = "-".join(str(c[k])[0:4] for k in ("captions", "zoom", "grade")) + ("-sac" if c.get("shake") else "")
        out.append(c)
    return out

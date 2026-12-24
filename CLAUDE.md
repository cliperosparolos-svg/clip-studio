# Clip Studio · GIGA CLIPS

Proyecto para ganar dinero y seguidores con clips de TikTok de WestCOL y su grupo (Kick Colombia).
El dueño es colombiano, escribe en español y prefiere respuestas cortas y simples. Respóndele siempre en español, tratándolo de "usted".

## Cuentas y objetivos
- TikTok principal: **@giga_clips_** (antes @awebardo_clips). 34 seguidores, 66 videos visibles. Meta: 100 seguidores para QuantiClips.
- Content Rewards (Whop): campaña XSHOT México/LATAM, CPM USD 1,40–1,50, tope USD 600. La cuenta @onchaincapital.clips12 no puede cambiar el usuario hasta el 15 ene 2027.
- Meta de ingresos: USD 500 al mes. Solo paga Claude Pro: todo debe ser gratis y en la nube (sin Codespaces, que ya no tiene cuota).

## Reglas
- No uses VPN, bots, interacción falsa ni cookies de YouTube (el dueño las rechazó por tediosas).
- Las claves de API (Groq) las pega él mismo. Nunca las escribas ni las subas al repositorio.
- Publicar en TikTok, borrar videos o aceptar términos necesita su permiso explícito.

## Lo principal: el editor web
`docs/editor.html` es un solo archivo publicado en GitHub Pages:
https://cliperosparolos-svg.github.io/clip-studio/editor.html

Funciona todo en el navegador del usuario:
- Lienzo de 1080×1920. Exporta con MediaRecorder a MP4 H.264; selector de peso: 3,5 / 5 (por defecto) / 8 Mbps de video y audio a 128 kbps (antes 12 Mbps, demasiado pesado). La grabación usa su propio reloj de 30 fps (Worker + MediaStreamTrackGenerator) para no trabarse si la ventana queda tapada. Si el navegador no lo soporta, usa `canvas.captureStream`.
- Al exportar no se descarga solo: aparece el botón «⬇ Descargar video». Chrome bloqueaba las descargas automáticas repetidas.
- El letrero "Sube un clip para empezar" es HTML encima del lienzo. **Nunca** debe dibujarse en el lienzo, porque se colaba en los videos.
- Plantillas: **Cuadrado viral** (por defecto) y **Meme**, sacadas el 23 dic 2026 de las portadas de los 30 más vistos de @colclips___ y 30 de @wcol_clipss: clip casi cuadrado (y 476, alto 968) sobre negro, caja blanca montada en el borde de arriba y KICK en el borde de abajo; el meme lleva «Yo cuando…» en letra blanca dentro del clip. También Noticia llena, Doble (Lonche), Dividido (clip arriba e imagen abajo), Viral West, Pelea, Risa y Limpio.
- Edición automática al subir un clip:
  - Groq whisper-large-v3-turbo hace la transcripción con tiempos por palabra.
  - Un modelo de chat de Groq escribe el titular y elige el tipo de clip. Prueba en orden `openai/gpt-oss-120b`, luego `openai/gpt-oss-20b`, luego `qwen/qwen3.8-27b`. Llama 3.3 ya no existe en Groq.
  - Recorta el silencio del inicio y del final y agrega efectos de sonido.
- Marca de agua: el logo GIGA real (WebP embebido en base64) y el logo oficial de Kick (SVG verde).
- Letras: TikTok Sans, Montserrat, Anton, Bangers y Oswald.
- 14 filtros, con miniaturas del propio clip.
- Zoom: "golpe" acerca en los picos de volumen; "lento" acerca poco a poco durante todo el clip.

### Cómo probar
Antes de publicar, prueba con Playwright usando `/usr/bin/google-chrome` (si existe) o el Chromium de Playwright:
1. Sube un clip MP4 al input `#file`.
2. Toca `#export` y espera a que se vea `#dl`.
3. Revisa con ffprobe que la duración del video sea igual a la del audio, que sea fluido y que el primer cuadro no salga negro.

## Clips en vivo de Kick (`live/`, `.github/workflows/en-vivo.yml`)
Un solo robot ("guardia"): graba a West; si no está, a Chanty; si prende West mientras graba a Chanty, se pasa solo. Trabaja solo de 5 p. m. a 3 a. m. (`guardia_horas` y el cron; lo pidió el dueño): revisa Kick cada minuto. Fuera de ese horario solo arranca a mano. Si un directo sigue después de las 3 a. m., lo graba hasta que termine su turno. GitHub atrasa el cron, por eso hay varios intentos a las 5 p. m. Cada turno dura 5,6 h y el siguiente queda en cola.
- Cupo gratis de Groq (dic 2026): 100 llamadas al día por modelo y 7.200 s de audio por modelo de voz. Por eso el segundo juez usa `qwen/qwen3.8-27b` y la voz pasa a turbo si se acaba.
- Canciones (`"musica": true`) y frases sin sentido (errores de transcripción) no son chiste: nota 0.
- Chat: `/api/v2/channels/{id}/messages`, retrocediendo con `cursor`. La primera página va en caché ~10 s: hay que usar la hora de cada mensaje, no contar mensajes nuevos. Pusher ya no sirve.
- Pico = risas del chat (KEKW, jaja, etc.) sobre lo normal, una por persona cada 5 s. Los aplausos (HYPERCLAP) no cuentan: son spam de música. Parámetros en `live/config.json`.
- Dos jueces de Groq: el primero explica el chiste y califica (humor 40, remate 20, entiende 15, gancho 15, estilo 10); el segundo es escéptico y pone tope (`real*10+5`). Pasa con 65 o más. Ninguno ve el video, solo lo oye.
- Si el chat se ríe 7 veces más de lo normal (`risa_visual`) y los jueces no lo entienden, pasa como "👀 Chiste visual, sin titular" para que el dueño decida.
- Un silencio solo es incómodo si alguien esperaba respuesta y dura entre 1,5 y 6 s. Los huecos de más de 7 s restan. Duración libre: 6 a 75 s.
- Si chanty pasa la misma señal que westcol (correlación de audio > 0,6), no repite el clip.
- `--auditar-drive` (casilla "auditar" del workflow) califica los clips que ya están en Drive sin cambiarlos.
- Referencia medida el 22 dic 2026: 7 de los 8 videos propios con más de 15K vistas duran 11 a 21 s; en @wcol_clipss la mediana de los 120 mejores es 24 s y en @colclips___ 36 s.
- El editor sigue la cara (MediaPipe) y muestra "Revisión antes de publicar" en 🟢🟡🔴 con los mismos dos jueces.
- Drive: Apps Script "GIGA CLIPS Drive" (`live/drive_apps_script.js`), carpeta "GIGA CLIPS en vivo". Su URL es secreta: secreto `DRIVE_WEBHOOK` en GitHub y localStorage en el editor. Nunca subirla al repositorio.
- El editor lista los clips en el panel "Clips en vivo". Para subtítulos envía solo el audio.
- La release pública `en-vivo` guarda copia de los clips; falta que el dueño decida si se quita.

## Otras partes
- `studio/`: fábrica automática en Python que corre en GitHub Actions (`.github/workflows/producir.yml`). Encuadra a quien habla, pone subtítulos y hace auditoría. YouTube bloquea los servidores de GitHub, así que úsala solo con Drive o Kick.
- `studio/metrics.py` y `docs/index.html`: panel de métricas. `data/metrics/snapshots.csv` tiene 99 videos, pero solo vistas, hora y texto.
- `studio/moments.py` ya usa `openai/gpt-oss-20b` y `openai/gpt-oss-120b` de Groq.

## Datos medidos (99 videos)
- Mediana 788 vistas, media 3.173. El 10 % de los videos trae el 69 % de todas las vistas.
- Desviación estándar del logaritmo de las vistas: 1,21. Para detectar que una plantilla rinde el doble hacen falta unos 49 clips por variante; para el triple, unos 20.
- Hora: a las 3 p. m. la mediana fue 1.420 (9 videos), contra unas 700 entre 6 y 7 p. m. Son pocos videos para confirmarlo.
- Cuentas de referencia: @colclips___ (482K seguidores; titular tipo noticia en caja blanca), @wcol_clipss (201K; "KICK" grande abajo), @lonchediario (dos planos y titular condensado en la mitad).

## Sistema que aprende (`studio/aprender.py`, corre a diario en `metricas.yml`)
Detectar → filtrar → editar → publicar → medir → aprender.
- Lee videos de nuestra cuenta y de los competidores (yt-dlp), guarda `data/estudio.csv` y hace una regresión sobre el logaritmo de las vistas, con efecto de cuenta y época, encogimiento y margen del 90 %. Escribe `docs/aprendido.json`.
- El robot lee ese archivo: ejemplos y efectos van al juez, y `potencial()` suma o resta hasta 6 puntos.
- El editor sortea la plantilla con los pesos de Thompson sampling y, al tocar "Descargar", anota en Drive un archivo `REGISTRO_…` (plantilla, titular, duración, nota). `aprender.py` lo une con el video publicado por duración, fecha y palabras.
- El panel (`docs/index.html`) muestra "Qué está funcionando".

- Primer estudio (23 dic 2026, 914 videos): más de 60 s ×1,65 (54 videos); 22 a 30 s ×0,85; Katy Cardona ×1,58; Párense de Manos ×1,65; La Granja del Borrego ×1,76; Rey de la City ×0,68. Todo eso explica solo el 11 % de la diferencia de vistas: lo demás es el contenido del clip.

## Próximo trabajo
1. Señal temprana: vistas de la primera hora. Retención: solo si el dueño exporta los CSV de TikTok Studio a `data/studio/`.
2. No usar machine learning pesado hasta tener unos 300 clips etiquetados.

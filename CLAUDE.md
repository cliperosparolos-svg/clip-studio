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
- Rediseño del 26 dic 2026 (pedido del dueño: elegante, de cine, nada infantil). **No volver** al verde neón, al logo caricatura, a los bordes negros gruesos en las letras ni a la barra verde.
- Lienzo de 1080×1920. **Exporta cuadro por cuadro** (`exportarExacto()`, 26 dic 2026): `docs/mp4.js` (mp4box + mp4-muxer) abre el clip, `Fuente` saca cada cuadro con WebCodecs, `lineaTiempo()` ordena tramos, pausas y repeticiones, `sonidoFinal()` mezcla el sonido aparte. Siempre 30 fps exactos, sin trabas ni desfase. Antes se grababa la pantalla con MediaRecorder y todos los videos salían con 0,3 a 0,4 s congelados al comienzo. Ese método queda solo como respaldo (archivos girados, WebM o navegadores sin WebCodecs). Para medir: comparar cuadros seguidos y tiempos con ffprobe; en Chrome de Linux no hay AAC, así que las pruebas usan `window.PRUEBA_OPUS = 1`.
- Color: `revelador()` es un shader WebGL (`GRADO`: curva, tintes en sombras y luces, halo, grano, enfoque). "Color que cambia con la escena" lo hace respirar y tensarse en los gritos. Sin WebGL usa `ctx.filter`.
- `pinta(s, t, revelador, tamaño)` dibuja todo; también hace las miniaturas de plantillas y colores con el clip del usuario.
- Plantillas (`TPL`): cine, cuadro (Estudio), lonche (Dos tomas), noticia (Titular), meme (Momento), tension, retrato (Blanco y negro), completo, split.
- Tres secciones de plantillas (`SEC`): **Clásica** (`c_…`, colores naturales, TikTok Sans, la que abre por defecto; incluye `c_imagen`, clip y foto arriba o abajo), **Vaca púrpura** (`p_…`) y **Cine**. La sección «Viral EE. UU.» se quitó el 26 dic 2026: el dueño dijo que no era distinta de las clásicas. La edición automática sortea solo dentro de la sección abierta (localStorage `seccion`). `titularN`, `escribirN` y `perfil` dibujan la letra normal con contorno fino. No usar verde.
- Vaca púrpura: formatos inventados por nosotros donde la IA edita. `armarPlan()` hace UNA llamada a Groq que escribe los seis (`trivia`, `var`, `marcador`, `caso`, `traduce`, `medidor`) y dice cuál le queda mejor al clip (`encaja`); `ubicar()` ajusta los tiempos a la palabra exacta y `sanear()` descarta lo incompleto. `pausas()` define los congelados y la repetición lenta; `dirigir()` detiene el video mientras la grabación sigue. El dueño corrige los textos en «Lo que escribió la IA». Sirve también para la regla de originalidad de TikTok (vigente desde el 24 sep 2026: poner solo subtítulos cuenta como contenido no original). Son hipótesis: todavía no hay datos de que rindan más. Groq cuenta `max_tokens` dentro del límite de 8.000 por minuto: no pasar de ~5.000, y con `reasoning_effort: low`; con el normal, gpt-oss-120b gasta todo pensando, se corta y contesta el modelo pequeño, sin gracia. La respuesta correcta de `trivia` la decide `cualDijo()` con la transcripción, no la IA.
- Estrategia medida el 26 dic 2026: en @colclips___ los clips de eventos (La Granja, Párense de Manos) pasan de 50K vistas 4 a 5 veces más que los de días normales; 8 de 94 videos nuestros (8,5 %) pasaron de 15K.
- **Rostro** (28 dic 2026, pedido del dueño): `c_rostro` (solo la cara) y `c_pantalla` (cara arriba, su pantalla abajo). `hallarVentana()` encuentra el recuadro de la cámara por sus bordes quietos (`huella`: bordes y movimiento sumados de todos los cuadros); `buscarRostro()` busca la cara ampliando cada esquina, y si no se ve (mira hacia abajo) acepta un recuadro 16:9 pegado a una esquina con más movimiento que el resto. `sigue` = recorrido suave a 4 cuadros por segundo dentro del recuadro. `hallarZona()` escoge qué parte de la pantalla mostrar (texto y movimiento, sin tapar la cámara); se corrige con ↔ ↕ Acercar. Sin recuadro y con varias personas, `quienHabla()` compara el movimiento de la boca: es aproximado, por eso existe «A quién seguir». Con recuadro detectado, la edición automática de Clásica usa solo estas dos (dos de cada tres veces `c_pantalla`). Prueba: `hallarVentana` con cuadros reales de West da x 0,703, y 0, ancho 0,297, alto 0,294.
- Dos tomas: `ruta` sigue a la persona principal y `rutaB` a otra. Si no hay otra, abajo va un plano abierto que recorre la escena.
- Letra: Inter Tight + Instrument Serif cursiva para la palabra clave (*asteriscos* o el final de la frase).
- Marca: "giga CLIPS | KICK" en marfil, pequeña.
- Al exportar no se descarga solo: aparece «Descargar video». El letrero "Suba un clip" es HTML; **nunca** va en el lienzo.
- Edición automática: Groq transcribe y dos jueces califican (`gpt-oss-120b`, `gpt-oss-20b`, `qwen3.8-27b`).

### Pegar, publicar y analizar (28 dic 2026)
- **Pegar**: Ctrl+V o «Pegar» acepta un video copiado, una imagen (va a clip e imagen) o un enlace. `redDe()` reconoce la red; el enlace viaja como `PEDIDO_…` por el puente de Drive y `live/encargos.py` lo baja con yt-dlp y deja `pegado_…mp4`. YouTube, Instagram y Facebook casi nunca dejan bajar desde la nube.
- **Unir clips** (28 dic 2026, pedido del dueño: muy básico, sin recortar): pestaña `unir`. `piezas` es la lista (orden, titular opcional por clip); «+ Unir» en la lista del robot. `pegarClips()` arma un solo MP4 a 30 fps y empareja el volumen; clips de formas distintas van sobre fondo desenfocado; WebM o girados pasan por `FuenteLenta`. «Unir y poner plantilla» abre el resultado con `tramos`: `mirarCaras()` busca la cámara y las caras de cada clip por aparte y `ponerTramo(t)` las cambia en cada corte (también titular, luz y zona). «Unir tal como están» es para videos ya terminados.
- **Abrir al instante** (31 dic 2026, pedido del dueño): el Drive tarda ~2,5 s + 0,8 s por MB por clip. La lista sale de localStorage (`listaClips`) y se actualiza sola cada 3 min; `adelantar()` baja 3 clips a la vez en el orden de la lista (hilo `OBRERO`) y los guarda en IndexedDB (`Alm`, base `giga`); `bajarLive()` da prioridad al que se toca y pausa los demás. No baja con datos móviles ni con la pestaña oculta. Lo que sale del Drive se borra de aquí. Las palabras y las caras ya halladas también se guardan (`recordar`, 4 días): reabrir no gasta Groq; «Rehacer edición» las ignora. `abrirOjo()` lee cuadros con `Fuente.salta()` si hay tarjeta de video (en su equipo, 8 veces más rápido) y si no, salta en un `<video>`; los dos dan el mismo resultado (`window.OJO_DIRECTO = 1` fuerza el primero en pruebas).
- **Publicar en TikTok**: por **Buffer** (gratis, auditado por TikTok). TikTok obliga a los programas sin auditar a publicar en privado y no aprueba programas de uso propio: no intentar la API directa ni automatizar la página con cookies. El editor deja el video en partes (`PROGV_…`) y la ficha `PROG_…` (hora, texto, estado, plantilla); `encargos.publicar()` los entrega a Buffer (`api.buffer.com` GraphQL, `uploads.buffer.com` tus). Límites: 10 en espera en Buffer gratis (nuestra cola es más larga), unos 15 al día por cuenta de TikTok, 5 hashtags. Clave: secreto `BUFFER_KEY`, la pega el dueño. Cada video solo sale si él toca «Programar».
- **Análisis**: `docs/analisis.html` lee `docs/patrones.json`, que escribe `studio/patrones.py` cada mañana (`metricas.yml`). Todo sobre el logaritmo de las vistas contra 30 vecinos de la misma cuenta; barajadas dentro de cada cuenta y corrección de Benjamini-Hochberg; «comprobado» exige q < 0,05 y repetirse en 2 de cada 3 cuentas. Validado: 2 falsos de 492 con datos al azar y 8 de 8 con un efecto puesto de ×1,7. No relajar los umbrales para que «salga» algo. `data/buffer.csv` (cuando haya clave) trae el tiempo promedio visto y une cada video con su plantilla sin adivinar.
- Resultado del 28 dic (1.491 videos, 41 pruebas): solo la duración de más de 60 s pasó (×2,07; 1,6 a 2,7). Subir más al día no baja las vistas por video (relación +0,03, 7 cuentas). La hora no muestra diferencia. Tras un video que pega, los de las 24 h siguientes rinden ×1,16. A las 24 h ya llegó el 83 % de las vistas. Nuestra cuenta bajó de nivel el 8 dic (mediana de 1.242 a 683).

### Cómo probar
Antes de publicar, prueba con Playwright usando `/usr/bin/google-chrome` (si existe) o el Chromium de Playwright:
1. Sube un clip MP4 al input `#file`.
2. Toca `#export` y espera a que se vea `#dl`.
3. Revisa con ffprobe que la duración del video sea igual a la del audio, que sea fluido y que el primer cuadro no salga negro.

## Clips en vivo de Kick (`live/`, `.github/workflows/en-vivo.yml`)
**Manda `live/directo.py`.** Desde el 28 dic 2026 lo principal son los clips de directos en vivo, con aviso y durante todo el directo; lo grabado solo completa la meta del día, sin pasarse: West 13, Mazza 10, Chanty 7, Lonche 5 por día (`directo.clips`; el dueño los cambió el 28 dic y dejó que se ajusten), escogidos entre todo el directo y no amontonados. Sin gastar tokens de Claude. No graba video: Kick guarda el directo desde el primer segundo aunque siga en vivo (`playback_url.vod`, lista HLS tipo EVENT), así que lee el chat completo de los cuatro a la vez y baja 80 s solo de los mejores momentos.
- **Reparto**: el 80 % sale durante el directo, en tandas; el tiempo entre tandas es la duración mediana de sus directos ÷ esos clips (20 a 120 min). En cada tanda los jueces comparan hasta 3 momentos y sale el mejor; un segundo solo si es excepcional (`vara`: 5.º mejor de sus directos anteriores). `piso`: 60 % del 20.º mejor. Al terminar, `cierre()` compara todo y completa la cantidad (primero lo que se entiende, luego lo visual, al final lo dudoso; penaliza repetir la misma media hora). Si apaga y vuelve a prender antes de 10 h, sigue la misma cuenta.
- **Todo el directo** (28 dic 2026, pedido del dueño: «que no quiero solo una fracción»): `tope(b)` garantiza al menos un clip por tramo aunque se pase la cantidad del día; `cierre()` llena primero los tramos vacíos. Un fallo de Kick repite el tramo 3 veces y sigue; sin cupo de Groq manda la risa del chat (antes un solo momento sin IA trababa el resto del directo). Simulado: directo de 15 h de West, antes el último clip salía en la hora 11,6 y ahora en la 15.
- **Clips pasados** (28 dic 2026, pedido del dueño): con el primer clip de un directo nuevo, `quitar_pasados()` pide al puente (`pasados_`) mandar a la papelera los de directos anteriores de ese canal. No cuenta como pasado lo de la misma noche (`desde`). `limpiar_` borra del todo lo de más de 2 días, también en la papelera, y si queda menos de 1 GB libre borra los pasados de una vez. Corre con cada directo nuevo y una vez al día: el dueño quiere que el Drive se vacíe solo, sin él.
- El límite real es el cupo de Groq (100 llamadas al día por modelo, compartidas con el editor); si se acaba, los momentos con risas ×5 salen sin titular.
- **Avisos**: `avisar()` manda a ntfy.sh (tema = `giga-clips-` + hash del id del enlace secreto de Drive; el editor calcula el mismo en «Avisos en el celular») y `correo()` abre un issue asignado al dueño, que se cierra al terminar. Nunca escribir el tema en el repositorio.
- **Turnos**: cada turno enciende al siguiente (`gh workflow run`), porque el reloj de GitHub se atrasa horas (el 26 dic el de las 5 p. m. arrancó a las 8:13). De 12 m. a 3 a. m. revisa cada minuto; el resto, cada 10 minutos con el entorno `espera` (temporizador de 10 min en Settings → Environments, no gasta máquina). Para apagar todo: desactivar el workflow «Clips en vivo (Kick)».
- Estado en `data/directo.json`. Evalúa también directos que terminaron hace menos de 6 h. Si dos canales pasan la misma señal, el clip sale del más importante.
- En segundo plano atiende los encargos del editor (`live/encargos.py`: enlaces y TikTok) cada 75 s.
- La limpieza de Drive (más de 2 días) la hace este robot una vez al día después de las 3 a. m.
- Prueba sin red: simular `C.pedir`, `C.leer_chat`, `C.bajar_pedazo`, `K.auditar` y el reloj `directo.time`.
- `live/clipper.py` aporta jueces, corte y Drive; su grabador en vivo (`guardia`, `trabajar`) quedó sin uso. Lo que sigue describe sus jueces y señales.

- Señales (`Oido` y `senales()`): risas del chat, gritos y golpes de voz (0 a 5, contra el volumen de voz normal del último minuto) y velocidad del chat. La risa vale sola; un grito o un chat rápido necesitan que otra señal los confirme. Los jueces también aceptan emoción fuerte (pelea, susto, rabia) si se entiende qué pasó.
- `clasicas()`: arranque, palabras en los primeros 3 s, ritmo y cola; mueve la nota entre -8 y +8. No está comprobado en nuestra cuenta.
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

## Cosecha de grabados (`live/cosecha.py`, `.github/workflows/cosecha.yml`) — SOLO COMPLETA
Desde el 28 dic 2026 no tiene horario. `directo.completar()` la enciende una vez al día (3 a 9 a. m. si nadie está en vivo; de 9 a 12 aunque alguien siga, sin contarlo) con la cantidad exacta que le faltó a cada creador (`--cuota`). Con `--cuota` nadie se pasa de la suya. Esos clips llevan «para completar la meta» en la nota y `pasados_` los respeta su primer día. `directo.py` usa sus funciones (`leer_chat`, `buscar_picos`, `bajar_pedazo`, `subir`, `limpiar_drive`). No ponerle horario propio.
- Kick: lee el chat guardado de los directos (`/api/v2/channels/{id}/messages?start_time=`, unos 25 mensajes por pedido, cada 5 s), busca picos de risa contra los 12 minutos de alrededor, baja solo 80 s del video (`web.kick.com/api/v1/stream/{uuid}/playback`) y usa los mismos jueces. Si no alcanzan los buenos, completa con «🟡 Dudoso».
- Kick deja en la lista directos cuyo video ya borró (404): `preparar()` los salta. Lonche no transmite desde el 11 dic 2026. Si a un canal no le alcanza, `repuesto()` usa los clips del público en Kick y, si aún falta, los demás canales completan los 30.
- Twitch: clips del público con yt-dlp, del más visto al menos visto.
- `data/cosecha.json` guarda los momentos ya usados y los picos de cada directo, para no repetir ni releer el chat.
- El editor separa los clips por streamer (`CANALES`), marca ✓ los descargados (localStorage `hechos`), cuenta «X de 30» y pone TWITCH en la marca de los de Auron.
- El Drive gratis es de **5 GB** (la papelera también cuenta) y entran unos 360 MB al día. Limpieza automática (pedida por el dueño el 26 dic 2026): `limpiar_drive()` le pide al puente que borre para siempre los `.mp4` de más de 2 días de «GIGA CLIPS en vivo»; los REGISTRO se quedan. Los días están fijos en `live/drive_apps_script.js` (`DIAS`), no en el pedido. El puente muestra hasta 120 clips. No tocar la carpeta «Clipping IA». Si cambia el puente: Implementar → Gestionar implementaciones → editar → Versión nueva (así la URL no cambia).
- Arreglo del 26 dic 2026: el segundo juez recibía el texto vacío cuando una frase larga empezaba antes del corte, y por eso rechazaba casi todo. Ahora usa `pedazo()` (Python) y `guionDe()` (editor).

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
- El robot lee ese archivo: los ejemplos van al juez. `potencial()` y los efectos medidos solo se usan si el modelo pasa el examen (`docs/modelo.json`, `sirve`).
- El editor sortea la plantilla con los pesos de Thompson sampling y, al tocar "Descargar", anota en Drive un archivo `REGISTRO_…` (plantilla, titular, duración, nota). `aprender.py` lo une con el video publicado por duración, fecha y palabras.
- El panel (`docs/index.html`) muestra "Qué está funcionando".

- Primer estudio (23 dic 2026, 914 videos): más de 60 s ×1,65 (54 videos); 22 a 30 s ×0,85; Katy Cardona ×1,58; Párense de Manos ×1,65; La Granja del Borrego ×1,76; Rey de la City ×0,68. Todo eso explica solo el 11 % de la diferencia de vistas: lo demás es el contenido del clip.

## Modelo propio (`studio/modelo.py`, `studio/portadas.py`)
- Predice antes de publicar cuántas veces lo normal de su cuenta rendirá un clip. Lee portadas (OCR, formato, caras) y 12 cuentas (`config.json`: `competidores` y `cuentas_estudio`). Mismo cálculo en Python y en el editor (`predecir`).
- Se examina siempre con videos posteriores que no vio. **23 dic 2026: 1.882 videos y NO le gana al azar** (AUC 0,49; orden 0,03; p 0,22). Por eso `sirve` es false y nadie lo usa. Los efectos del primer estudio (Katy ×1,58, etc.) describen el pasado, no predicen.
- No relajar el examen para que "pase". Decírselo claro al dueño.
- Experimento a medias: `studio/experimentos/tema_y_racha.py` (tema caliente en otras cuentas y racha de la cuenta).

## Próximo trabajo
1. Señal temprana (`studio/temprana.py`, `temprana.yml`, cada hora): avisa en el editor y con un issue de GitHub cuando un video propio va al doble de lo normal. La regla **no está validada**: revisar `aciertos` en `docs/temprana.json` cuando haya 20 comprobados.
2. No usar machine learning pesado hasta tener unos 300 clips etiquetados.

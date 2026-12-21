# Clip Studio

Tu fábrica de clips para TikTok. Pegas un link de YouTube, Kick, Twitch o Drive y en la nube (GitHub Actions, gratis) se hace todo:
transcribir, elegir los mejores momentos, encuadrar a quien habla, editar cada clip con un estilo distinto, auditarlo y dejarlo listo para descargar.
Cada mañana, además, se actualiza un panel con las métricas de tu cuenta y las tendencias de tu nicho.

## Qué hace cada pieza

| Pieza | Qué hace |
| --- | --- |
| Encuadre por hablante | Detecta las caras y mide la apertura de los labios (malla facial de 468 puntos) y su sincronía con la voz. Encuadra a quien habla. Si no hay certeza, muestra a las dos personas, una arriba y otra abajo: nunca deja sola en pantalla a la persona que calla. Detecta la webcam pequeña de un streamer y la pone arriba, con el juego abajo. |
| Recetas de edición | Cada clip recibe una combinación distinta: subtítulos (karaoke, caja, grande, mínimo), zoom (golpe en los picos de voz o empuje lento), gradación (natural, viva, cálida, cine), sacudida en los momentos fuertes y recorte de silencios. Se reparten en rotación para comparar cuál rinde más. |
| Elección de momentos | Con la clave gratuita de Groq, un modelo revisa toda la transmisión y otro elige los mejores 15–55 s, con gancho, descripción y 5 hashtags. Sin clave, usa una heurística. |
| Auditoría | Puntaje de 0 a 100 por clip: duración, voz en el primer segundo, volumen (-14 LUFS), cuadros negros, subtítulos, gancho y encuadre seguro. Incluye una hoja de contactos con las zonas que tapa la interfaz de TikTok. |
| Panel | `docs/index.html`, publicado con GitHub Pages: vistas por video, mejor hora, prueba A/B de estilos, ganancias estimadas por campaña, videos que más rápido suben en las cuentas de referencia y hashtags que están empujando. |

## Puesta en marcha (una sola vez, unos 10 minutos)

1. **Crea el repositorio.** En github.com crea un repositorio llamado `clip-studio`. Si lo haces público, los minutos de Actions y el panel en GitHub Pages son gratis sin límite, pero los clips de las Releases también quedan públicos. Si es privado, tienes 2.000 minutos gratis al mes (cada lote de 6 clips gasta unos 15–25) y el panel no se puede publicar con GitHub Pages en el plan gratuito.
2. **Sube los archivos.** Usa *Add file → Upload files* y arrastra todo el contenido de esta carpeta. También puedes darle acceso a Claude al repositorio para que lo suba por ti.
3. **Clave gratuita de Groq.** Entra a console.groq.com, crea una cuenta y abre *API Keys → Create API Key*. En el repositorio ve a *Settings → Secrets and variables → Actions → New repository secret*, ponle de nombre `GROQ_API_KEY` y pega la clave.
4. **Activa el panel.** En *Settings → Pages* elige *Deploy from a branch*, rama `main` y carpeta `/docs`. El panel queda en `https://TU-USUARIO.github.io/clip-studio/`.
5. **Ajusta `config.json`.** Pon tu cuenta de TikTok y 2–5 cuentas de referencia de tu nicho.
6. **Ajusta `campaigns.json`.** Pega las reglas exactas de cada campaña a la que te unas, con su CPM, su tope y los hashtags obligatorios.

## Uso diario

- **Producir:** entra a *Actions → Producir clips → Run workflow*, pega el link, elige cuántos clips, el tipo (streamer, podcast o serie) y la campaña. En unos 15–25 minutos aparece una Release con los videos, sus hojas de contactos y la descripción lista para copiar. Desde el teléfono funciona igual con la app de GitHub.
- **Publicar:** sube el clip desde el teléfono y pega la descripción tal cual: así el panel reconoce cuál clip es y con qué estilo se editó.
- **Métricas de retención:** una vez por semana descarga el informe de *TikTok Studio → Analytics* y súbelo a la carpeta `data/studio/` con *Add file → Upload files*. El panel suma el porcentaje visto completo y el tiempo medio de reproducción.
- **Panel:** se actualiza solo cada día a las 7:17 a. m. hora de Colombia. También puedes actualizarlo desde *Actions → Métricas y tendencias → Run workflow*.

## Límites conocidos

- TikTok a veces bloquea la lectura pública del perfil desde servidores. Si el panel no se actualiza, se mantiene la última medición y Claude puede leer tu perfil desde Chrome.
- Las transmisiones de más de 30 minutos solo bajan el audio completo y los tramos de video elegidos, para ahorrar tiempo.
- El encuadre usa detección por cascadas de Haar y YuNet, más la malla facial de MediaPipe. Con caras muy de perfil o tapadas con la mano, prefiere mostrar a las dos personas antes que arriesgarse.
- Respeta las reglas de cada campaña: si una campaña prohíbe la edición con IA, no la uses ahí.

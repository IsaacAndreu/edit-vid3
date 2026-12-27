# Subida automática a YouTube (API)

Portado de AmazonMark (`amazonmark/youtube_upload.py`). Código: `pipeline/youtube_upload.py`; ajustes: `youtube_upload`
en `config.yaml` y, por canal, en `canales/<canal>.yaml`.

## Reglas

- **Nunca se publica directamente.** Todo sube en privado y programado (`publishAt`); el código se niega a mandar
  otra cosa.
- Los secretos (`client_secret.json` y los tokens) solo están en la máquina, en `data/youtube-auth/`, que está en
  `.gitignore`.
- Mientras se desarrolla no se toca YouTube real: `youtube_upload: {dry_run: true}`.
- Nada de cookies de cuentas de Google para esto.

## 1. Preparación (una vez)

1. **Un solo proyecto de Google Cloud** con la YouTube Data API v3 (y YouTube Analytics) activadas. Las normas de la
   API no permiten repartir la app en varios proyectos para tener más cuota.
2. **Cliente OAuth de tipo «Aplicación de escritorio».** Su JSON va en `data/youtube-auth/client_secret.json`.
   Puede ser el mismo cliente que usa AmazonMark: es el mismo proyecto y comparte su cuota de 100 subidas al día.
3. **Autorizar cada canal**, una vez:

   ```bash
   python main.py --youtube-auth --canal glow-up
   ```

   Abres el enlace, eliges la cuenta o el canal de marca, pulsas «Permitir» y la página `http://localhost:8765/?…`
   no carga, que es lo normal. Copias esa dirección y la pegas. El token queda en `data/youtube-auth/<canal>.json`.
   Desde el estudio es lo mismo: «Para subir» → «Canales de YouTube» → elige el canal → «Conectar con YouTube» y
   pega la dirección. Un socio solo puede conectar sus propios canales.
4. Si caduca («La autorización de X ya no vale»), se repite el paso 3 con ese canal («Volver a conectar»).

Permisos que se piden: `youtube.upload`, `youtube.readonly`, `youtube.force-ssl`, `yt-analytics.readonly` y, solo al dueño,
`yt-analytics-monetary.readonly` (lo que gana el canal). A un socio nunca se le pide el de ingresos.

### Lo que se lee solo (`pipeline/analitica.py`)

Una vez al día, de cada canal conectado: RPM de los vídeos largos de los últimos 28 días, visitas y CTR de cada vídeo, y
la curva de retención a los 4 y a los 28 días. YouTube cierra sus cifras con unos dos días de retraso.

- En Google Cloud, además de la YouTube Data API v3, tiene que estar activada la **YouTube Analytics API**.
- Un canal conectado antes del 27-12-2026 no tiene el permiso de ingresos: «Para subir» → «Canales de YouTube» →
  **«Volver a conectar»**, y acepta todos los permisos. La retención y el CTR no lo necesitan.
- A mano: `python main.py --analitica`.

## 2. Qué se sube

- El vídeo es `out/<vídeo>/video-final.mp4`. Título, descripción (con capítulos) y etiquetas salen de
  `out/<vídeo>/youtube.txt`; se usa el título nº `title_option` de los tres.
- Miniatura, la primera que exista y pese menos de 2 MB: `materiales/<vídeo>/miniatura.jpg|png` (la tuya),
  `out/<vídeo>/miniaturas-ia/*.jpg`, `out/<vídeo>/miniaturas/miniatura-1.jpg`.
- El resultado queda en `out/<vídeo>/published.json` (`youtubeId`, `publishAt`, `uploadedAt`) y llega un Telegram con
  el enlace a YouTube Studio. Un vídeo programado se marca además en `publicado.json`, así el estudio lo cuenta como
  subido el día que sale.
- A mano: `python main.py --upload <vídeo>`, o el botón «Subir a YouTube» de cada vídeo en «Para subir» (sube en
  segundo plano; la página dice si falló y por qué).
- Automático: con `youtube_upload.auto: true` (en la VPS, en `config.local.yaml`), el vigilante (`--vigilar`) hace
  una ronda cada hora y sube cada vídeo terminado de los canales autorizados.
- **Solo se suben solos los vídeos terminados después de autorizar el canal.** Los anteriores, uno a uno con
  `--upload`, o todos con `backlog_all: true`.

## 3. Calendario

Hay un solo calendario: el del estudio (Calendario → Días de publicación). Lo que ves allí y en «Para subir» es el
día en que la subida programa cada vídeo.

- Un vídeo normal sale en el **siguiente día de publicación libre de su canal, a la hora del canal**. Días y hora se
  cambian en el estudio; si el canal no tiene nada guardado allí, valen los de su perfil
  (`calendario: {days: [0, 2, 4], time: "18:00"}` en `canales/<canal>.yaml`, 0 = lunes) y, si tampoco, lunes,
  miércoles y viernes a las 18:00. `glow-up` trae los siete días.
- **Un vídeo fijado a un día** en el calendario sale ese día, sea o no día de publicación, y ese día queda guardado
  para él: los demás lo saltan.
- `per_day: 1` son los vídeos normales por día de publicación.
- Un canal apagado en el calendario no tiene días propios: cualquier día, a su hora.
- `timezone` es la zona de las horas del calendario. Tiene que ser la del servidor, que es la que usa el estudio.
- `fill_ahead: true`: sube ya todos los terminados y programa cada uno en su día. `max_days_ahead: 0` = sin límite.
- `min_lead_hours: 2`: nunca con menos de dos horas de margen; si ya es tarde para hoy, pasa al siguiente día.
- **Tendencias** (lo que en AmazonMark eran las ofertas): un vídeo con `tendencia: true` en su
  `materiales/<vídeo>/config.yaml` sale lo antes posible, cualquier día de la semana, además del normal.
  `trend_extra` son los de tendencia que caben cada día (un número o `{canal: n}`), `max_per_day` el tope total y
  `gap_hours` la separación. En la ronda van siempre los primeros.

## 4. Cuota

- `videos.insert` tiene su propio cupo de 100 subidas al día por proyecto; el resto de llamadas sale de las 10.000
  unidades (`thumbnails.set` cuesta 50, `videos.list` 1). Todo se reinicia a medianoche del Pacífico.
- `uploads_per_day: 20` es el tope del programa, sumando vídeos largos y Shorts de todos los canales. Si AmazonMark
  usa el mismo proyecto, sus subidas gastan del mismo cupo de 100 y este contador no las ve.

## 5. Shorts

Con `shorts: true` (global o por canal) se suben los `out/<vídeo>/shorts/short-N.mp4` de los vídeos ya programados:
`shorts_per_day` al día por canal a `shorts_time`, nunca antes que su vídeo largo, con «Vídeo completo: <enlace>» al
principio de la descripción y `#shorts` en el título. Solo usan la cuota que sobra a última hora (desde las
`shorts_after_hour` h de California) y dejan `shorts_reserve` subidas libres. `python main.py --youtube-shorts` hace
la ronda ahora.

Ojo con `cleanup.published_days`: borra los Shorts de un vídeo esos días después de salir; los que no se hayan subido
para entonces ya no se suben.

## 6. Revisión humana

Con `review.enabled: true` (por defecto) algunas subidas quedan en privado **sin fecha**: la primera de cada canal
(`first`) y 1 de cada `every` (10). Llega el Telegram con el enlace.

En «Para subir», el vídeo retenido lleva «Verlo en YouTube Studio», «Aprobar» y «Rechazar con motivo». Por consola:

```bash
python main.py --youtube-approve <vídeo>                 # se programa en el siguiente hueco
python main.py --youtube-reject <vídeo> --motivo "…"     # se queda privado; se borra a mano en YouTube
```

## 7. Mantenimiento

- `fix_private: true`: en cada ronda se pregunta a YouTube por nuestras subidas y las que estén privadas sin fecha, o
  pasadas de fecha, van al siguiente hueco (un Telegram 🛟). Con la revisión apagada también suelta las retenidas.
- `python main.py --youtube-audit` lista cada subida y dónde está; `--youtube-audit fix` enseña el arreglo sin tocar
  nada; `--youtube-audit apply` lo aplica.
- `python main.py --youtube-status`: por canal, cuántos esperan, cuántos hay programados y el siguiente hueco. No
  llama a YouTube.
- `python main.py --youtube-round`: la ronda de cada hora, ahora.

## Lo que no se ha portado de AmazonMark

Comentario con enlace, playlists, enlaces a los
más vistos en la descripción, `--youtube-reschedule compact`, la retención de vídeos con avisos de QA, la caducidad de
la revisión (`expire_hours`), la alarma de silencio, `autopilot.match_uploads` y las estadísticas por dispositivo.

# Generar vídeos en tu PC

Guía para ejecutar el pipeline completo en local (Windows, Mac o Linux).

## 1. Programas necesarios (una sola vez)

| Programa | Versión | Windows | Mac |
|---|---|---|---|
| Python | 3.11 o 3.12 | python.org → marcar "Add to PATH" | `brew install python@3.11` |
| Node.js | 20 o superior | nodejs.org (LTS) | `brew install node` |
| ffmpeg | 6 o superior | `winget install Gyan.FFmpeg` | `brew install ffmpeg` |
| Git | cualquiera | git-scm.com | `brew install git` |

Comprueba en una terminal nueva: `python --version`, `node --version`, `ffmpeg -version`.

## 2. Descargar el proyecto

```bash
git clone https://github.com/IsaacAndreu/edit-vid3.git
cd edit-vid3
git checkout claude/pensive-bell-5pi66r
python -m pip install -r requirements.txt
npm install
```

La primera ejecución descarga además el modelo de transcripción (Whisper medium, ~1,5 GB) y el de
imágenes (CLIP, ~600 MB). Remotion descarga su propio Chrome si no encuentra uno.

## 3. Claves (`.env` en la carpeta del proyecto)

Copia `.env.example` a `.env` y rellena las mismas claves que tienes en la nube:

```
LLM_PROVIDER=...        # planner (DeepSeek)
LLM_MODEL=...
LLM_API_KEY=...
ANTHROPIC_API_KEY=...   # juez de visión y planner (claude-haiku-5-5), guion (Claude)
OPENAI_API_KEY=...      # imágenes generadas, Whisper y lo que siga en modelos gpt-…
PEXELS_API_KEY=...      # último recurso de metraje
SERPER_API_KEY=...      # opcional: fotos de Google Imágenes. Sin ella usa DuckDuckGo (gratis, funciona desde casa)
```

`.env` nunca se sube a GitHub.

## 4. YouTube (cookies de varias cuentas)

Si aparece «YouTube bloquea este equipo (Sign in to confirm you're not a bot)», YouTube está
frenando las búsquedas automáticas desde tu conexión. Se soluciona con cookies de cuentas de
YouTube (mejor secundarias, nunca la del canal); con varias, las peticiones se reparten entre ellas
y si YouTube bloquea una se aparta y siguen las demás.

1. Con cada cuenta secundaria abierta en el navegador (una ventana/perfil por cuenta), entra en
   youtube.com y exporta las cookies con la extensión «Get cookies.txt LOCALLY» → Export.
2. Guarda cada archivo (formato Netscape .txt o JSON, da igual), con el nombre que quieras, en la
   carpeta `cookies` del proyecto: `edit-vid3\cookies\cuenta1.txt`, `cuenta2.txt`… (no se sube a
   GitHub). También vale `~/.config/edit-vid3/cookies/`.
3. Al lanzar verás «YouTube: 4 cuenta(s) de cookies, por turnos».

**Cookies que no caducan (Firefox con contenedores).** En vez de exportar a mano, el programa puede
leer las cookies de Firefox en cada ejecución, siempre frescas:

1. Instala Firefox y la extensión oficial **Firefox Multi-Account Containers**.
2. Crea un contenedor por cuenta (p. ej. `Cuenta1`, `Cuenta2`, `Cuenta3`) y, dentro de cada uno,
   entra en youtube.com con esa cuenta secundaria.
3. En `config.yaml` → `sourcing: youtube:` pon:
   `browser_accounts: ["firefox::Cuenta1", "firefox::Cuenta2", "firefox::Cuenta3"]`
4. Abre Firefox de vez en cuando (y mira algún vídeo con cada cuenta) para que las sesiones sigan vivas.

Solo se leen las cookies de YouTube/Google, nada más del navegador. Con Chrome no funciona
(desde 2024 cifra las cookies para que otros programas no puedan leerlas).

**Búsquedas con la API.** Con `YOUTUBE_API_KEY` en `.env`, las búsquedas van por la API oficial (sin
bloqueos). Con la cuota por defecto (100 búsquedas al día) no llega para un documental entero: lo que
falta NO se busca con yt-dlp: el vídeo espera a la cuota nueva (`api_overflow: esperar`, por defecto).
La búsqueda por escenas (`sourcing.youtube.scene_search`) reduce mucho las búsquedas.

**Piloto de la búsqueda por escenas.** Está apagada para todos. Para probarla en UN vídeo nuevo (nunca dos a la vez):
en su página, «🧪 Hacer de piloto por escenas» (o `python main.py --piloto-escenas <vídeo> --referencia <vídeo hecho>`).
La referencia se elige a mano: un vídeo terminado de tema y complejidad parecidos.
Solo ese vídeo lleva `scene_search: true`, `judge.variety_margin: 0.02` y `api_overflow: esperar` en su config.yaml:
si las búsquedas de la API que quedan hoy no bastan (se mira antes de empezar y antes de cada llamada, contando cada
página de `search.list`), **solo ese vídeo** espera a la cuota nueva — medianoche de Los Ángeles: las 9:00 en España,
las 8:00 en las semanas del cambio de hora — y la cola sigue con los demás; nunca busca el resto con yt-dlp ni se sube
el límite local de 100 hasta que Google conceda más. Cada llamada a la API queda apuntada en
`cache/ytapi/registro-<día>.jsonl`, y si Google dice «sin cuota» antes que nuestra cuenta, sale un aviso para revisar la
cuota real en Google Cloud Console. No lo empieces con YouTube en cuarentena.
Al terminar: «Revisar clips» (30 o más, al menos 5 en cada cuarto del documental) y «Informe del piloto» (o `--informe-piloto <vídeo>`): peticiones reales,
fuentes distintas y repetidas, planos sin metraje, tiempos y tu revisión, frente a la referencia. «Quitar piloto» (o
`--quitar-piloto`) lo devuelve a la búsqueda por plano.

Las cookies duran semanas o meses; cuando una caduca verás «YouTube bloqueó cuenta2.txt» y basta
con volver a exportarla. Mantén yt-dlp al día: `pip install -U yt-dlp`.

## 5. Hacer un vídeo

1. Crea `materiales/<canal>/<nombre>/` (carpetas `gimnasia`, `negocios`, `robots`, `aviacion`: su `config.yaml`
   pone el canal a todos sus vídeos) o `materiales/<nombre>/` (canal por defecto) con `guion.txt` y `voz.mp3`.
   Los nombres de vídeo no se pueden repetir entre carpetas. Lo que esté en `materiales/_hechos/` (o en una carpeta
   que empiece por `_`) la cola no lo toca. `titulo.txt` es opcional: los títulos para YouTube
   se escriben solos a partir del guion (en `out/<nombre>/`).
2. Opcional, `materiales/<nombre>/config.yaml` con ajustes solo para ese vídeo, por ejemplo:
   ```yaml
   timeline:
     cold_open_seconds: 10   # 10 s de los mejores momentos del protagonista con su sonido original
     moments: 2              # 2 pausas en el clímax con el sonido original de la competición (0 = ninguna)
   ```
3. Ejecuta:
   ```bash
   python main.py --slug <nombre>
   ```
   Con `--review` se para tras la QA para revisar antes de renderizar.

Resultado en `out/<nombre>/`:

- `video-final.mp4` — el vídeo (1080p, audio a −16 LUFS)
- `creditos.txt` — fuentes para la descripción de YouTube
- `qa/report.md` y `qa/contact-sheet.jpg` — revisión: planos flojos, reparto por fuente, coste
- `manifest.json` — de dónde sale cada plano
- `verificacion.md` — datos del guion comprobados (❌ a corregir, ⚠️ sin confirmar, ✅ confirmados)
- `miniaturas/miniatura-1..3.jpg` — 3 miniaturas (recorte del atleta + frame de su gran momento + frase corta)
- `subtitulos.es.srt` — subtítulos para subir en YouTube Studio → Subtítulos
- `youtube.txt` — para YouTube Studio: 3 títulos a elegir, comentario para fijar, post de comunidad, descripción, capítulos con minutos, fuentes y etiquetas (copiar y pegar)

Si algo falla, vuelve a lanzar el mismo comando: cada etapa terminada se salta y continúa donde
se quedó. `--force <etapa>` rehace una etapa concreta (y las siguientes).

## 5b. Estudio web: todo sin comandos

```powershell
python main.py --web
```

Se abre `http://127.0.0.1:8080` en el navegador (solo desde este PC; no pide contraseña). Desde ahí:

- **Nuevo vídeo**: canal, nombre, guion (pegado o un .txt) y voz (mp3, wav o m4a) → queda en
  `materiales/<canal>/<nombre>/`. Si no hay nada vigilando, **Inicio → «Hacer la cola ahora»** lo lanza.
- **Inicio**: qué está haciendo (vídeo, etapa N/15, minutos), en cola, con error y hechos; el gasto de hoy.
- **Un vídeo**: el vídeo (se ve y se descarga), textos para YouTube, miniaturas, Shorts, diagnóstico, verificación,
  registro y etapas con tiempo, RAM y CPU; **Reintentar** si falló; **Revisar clips**.
- **Errores** («para ir mejorando»): cada clip del vídeo con su frase y su fuente, y tres botones: **Correcta**,
  **Incorrecta** (con el motivo: otra persona, no tiene que ver, dibujo, roto, texto/marca de agua, repetido) y
  **Dudosa**. Lo que marcas mal **no se vuelve a usar en ningún vídeo** (otra persona: ese tramo y unos segundos
  alrededor; dibujo o marca de agua: todo ese vídeo de origen). **«Rehacer con correcciones»** cambia esos planos y
  vuelve a montar el vídeo. La página de Errores dice qué parte del programa falla más (juez, relleno del
  protagonista, stock…) y por qué motivos.
- **Decisiones del relleno** (en cada vídeo, o desde Errores): los planos donde el programa no pudo usar la
  primera elección y buscó otra cosa (el juez no aceptó ninguna opción, salía otra persona, repetía imagen, no se
  descargó…). Ves por qué, lo que puso y las demás opciones analizadas con su imagen: «Bien así» o «Usar esta», y
  **«Aplicar y rehacer»** monta el vídeo con tus elecciones. Aprende: un clip que una comprobación había tirado y tú
  recuperas no se vuelve a tirar, y si eliges a menudo opciones que el juez rechazó te dice que es demasiado estricto.
- **Competencia**: el radar del día por canal (los vídeos que más superan a su canal en los últimos 30 días, de tus
  competidores y de las búsquedas del nicho, con «nuevo» en lo que no estaba ayer) y **nichos nuevos** medidos en
  YouTube (cuántos vídeos superan 3× a su canal y cuántos son de canales pequeños). «Buscar ahora» o, con el servidor
  vigilando, solo cada mañana (`radar:` en config.yaml). Necesita `YOUTUBE_API_KEY`. Por comando: `--radar`.
  - **💡 Ideas para este nicho** (y **💡 Ideas como este** en cada vídeo de la competencia): 5 ideas de vídeo sacadas
    de lo que funciona ahí, cada una con título, formato, enfoque, gancho, esquema por capítulos, qué metraje hay y
    qué comprobar antes de escribir. «Más ideas» pide otras sin repetir. Cada idea: **Crear vídeo** (abre «Nuevo
    vídeo» con título, nombre, formato y canal puestos, y guarda el esquema como `idea.md` junto al guion) o
    **Guardar** (salen arriba en «Ideas guardadas»).
  - **Convertir este nicho en canal**: crea `canales/<nombre>.yaml` con la búsqueda del nicho y, como competidores,
    los canales que más ganan en él, más su carpeta en `materiales/`. Desde el día siguiente el radar lo sigue.
- **Mi canal**: pon tu @canal en Ajustes y pulsa «Analizar ahora»: números, evolución por mes, ganadores y
  perdedores, mapa de calor día × hora (cuándo publicar), constancia, qué tienen tus títulos que funcionan, duración
  y ranking de temas (la IA los agrupa; los números son tus visitas reales). Por comando: `--mi-canal gimnasia`.
- **Estadísticas** (YouTube y gasto por día) y **Ajustes** (pausar, límite de gasto diario, tu canal por perfil).
- **Nuevo canal** (Ajustes → «+ Añadir canal», o «+ nuevo canal» al crear un vídeo): nombre, de qué va, tus
  competidores, las búsquedas del nicho, el formato habitual y de qué canal copiar el aspecto (colores, música,
  gráficos). Crea `canales/<nombre>.yaml` y su carpeta en `materiales/`; el radar lo sigue desde el día siguiente.

## 6. Cola nocturna (varios vídeos seguidos)

**Registro y diagnóstico de cada vídeo.** Todo lo que sale por pantalla se guarda con la hora en
`out/<vídeo>/log.txt`. Al terminar, o si falla, se escribe `out/<vídeo>/diagnostico.md` con:
- **Qué mejorar:** consejos concretos según lo que pasó (descargas lentas y su causa, cuentas bloqueadas,
  descargas fallidas agrupadas por motivo, demasiado stock, datos del guion incorrectos, render lento, poco
  disco…).
- **Detalles:** tiempo por etapa, tiempos de YouTube, de dónde salió el relleno, qué hay en pantalla, coste y
  versiones del entorno.

Si falla, también está el error completo. En `out/_cola.md` sale lo primero a mejorar de cada vídeo.
Cuando algo vaya mal, pásame ese `diagnostico.md`: es lo más rápido para arreglarlo.

**Dos vídeos a la vez.** Con `queue: {parallel_videos: 2}` en `config.yaml` (viene así por defecto),
la cola trabaja con dos vídeos a la vez por turnos: mientras uno busca o descarga de YouTube, el otro
analiza o renderiza, así que el PC no se queda parado esperando a YouTube. Cada línea lleva delante el
nombre de su vídeo y el registro completo queda en `out/_cola/<vídeo>.log`. Con `parallel_videos: 1`
vuelve a ir de uno en uno.

**Por qué iba tan lento en casa (30-09-2026):** cada tramo se bajaba por HTTPS con ffmpeg, que hace
una única petición sin límite de tamaño, y YouTube frena a unos 30 KB/s las peticiones de más de unos
10 MB (issues #17612 y #15036 de yt-dlp). Se comprobó con curl: un rango de 8 MB bajaba a 8 MB/s y la
petición abierta a 0,7 MB/s. No era la IP ni las cuentas. Ahora los tramos se piden por HLS (m3u8,
cliente `web_safari`): son unas pocas peticiones pequeñas y el corte es exacto. El método de antes
queda solo para vídeos sin HLS (`sourcing.youtube.hls_ranges`).

**Comprobación rápida:** `python main.py --probar-youtube` tarda un minuto. Descarga 10 s de un vídeo
de prueba como la cola de noche, con y sin tus cookies, y te dice la causa y qué ejecutar: falta el
solucionador de retos, tu cuenta está frenada, YouTube te limita (429) o es la conexión.

**Si la descarga en HD va lenta** (la etapa `ingest` tarda más de 20-30 min), casi siempre es que
yt-dlp no puede resolver los «retos» de YouTube y este sirve los vídeos a paso de tortuga. La cola ya
actualiza todo lo necesario al empezar y lo muestra en la primera línea
(`yt-dlp … · retos (yt-dlp-ejs) … · JavaScript: deno`). Si sale `FALTA` o `NINGUNO`:

```powershell
pip install -U "yt-dlp[default]" deno
```

Al final de la descarga aparece `Tiempos YouTube: download N× X s …`: menos de 10 s por tramo es normal.

Deja por la tarde cada vídeo en su carpeta (`materiales/<nombre>/` con `guion.txt` y `voz.mp3`;
`titulo.txt` opcional) y lanza:

```bash
python main.py --all            # todos los pendientes, uno detrás de otro
python main.py --all --limit 3  # como mucho 3 esta noche
```

- Pendiente = tiene guion y voz pero aún no tiene `out/<nombre>/video-final.mp4`. Se procesan
  por orden de llegada.
- Si uno falla, se apunta y la cola **sigue con el siguiente**. Al terminar (y tras cada vídeo)
  queda un resumen en `out/_cola.md`: estado, tiempo y motivo de cada fallo. Para reintentar
  uno fallido basta con volver a lanzar la cola: retoma donde se quedó.
- No se pueden lanzar dos colas a la vez. Si el PC se apagó en mitad de una, borra
  `work/.cola.lock` antes de volver a lanzarla.

Antes de empezar, la cola comprueba claves, espacio libre (mínimo 20 GB), ffmpeg/Node y que YouTube
responda; si algo falla no arranca y lo dice (mejor saberlo a las 0:00 que a las 3:00).

**Aviso al móvil (Telegram):** cada vídeo terminado te llega como una tarjeta: la miniatura, el título, la
duración, cuánto tardó y costó, «✅ Listo para subir» o «⚠️ Revisar: …», y dos botones: **🔎 Revisar clips** (la
página de Errores de ese vídeo, para marcar Correcta / Incorrecta / Dudosa desde el móvil) y **▶️ Ver y descargar**.
Debajo, un segundo mensaje con el detalle y los 3 títulos. Si un vídeo falla: en qué etapa, el error y un botón al
registro. Al final de la cola, el resumen de siempre.

Se configura en el estudio → **Ajustes → Avisos al móvil**:
1. En Telegram, **@BotFather** → `/newbot` → copia el token.
2. Abre tu bot nuevo y pulsa **Iniciar**.
3. Pega el token y pulsa «Conectar y probar»: el estudio encuentra tu chat solo, lo guarda en `.env`
   (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `STUDIO_URL`) y te manda un mensaje de prueba.

Los botones necesitan la dirección del estudio en https (la de la VPS, que `install-web.sh` ya guarda en `.env`). En el
PC el estudio solo se abre en el propio PC: el aviso llega igual, pero sin botón útil. Si cambias el token con el
servidor vigilando, reinícialo (`sudo systemctl restart edit-vid3`).

**Que el PC no se duerma:** si entra en suspensión, la cola se pausa.

- Windows: Configuración → Sistema → Inicio/apagado y suspensión → «Nunca» (al menos enchufado),
  o en una terminal de administrador: `powercfg /change standby-timeout-ac 0`.
- Mac: lanza la cola con `caffeinate -i python main.py --all`.

**Que empiece sola a una hora** (opcional):

- Windows (Programador de tareas), una sola vez desde la carpeta del proyecto:
  ```
  schtasks /create /tn "Videos cola" /sc daily /st 01:00 /tr "cmd /c cd /d %CD% && python main.py --all > out\cola.log 2>&1"
  ```
- Mac/Linux (`crontab -e`):
  ```
  0 1 * * * cd /ruta/a/edit-vid3 && python3 main.py --all > out/cola.log 2>&1
  ```

Con un PC de 6–8 núcleos, 2–3 vídeos de 10 min caben de sobra en una noche (1–1,5 h cada uno).

**Aviso por email (opcional):** con Gmail crea una *contraseña de aplicación* (Cuenta de Google →
Seguridad → Verificación en dos pasos → Contraseñas de aplicaciones) y añade a `.env`:

```
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=tucuenta@gmail.com
SMTP_PASSWORD=la-contraseña-de-aplicación
EMAIL_TO=tucuenta@gmail.com
```

Al terminar cada vídeo te llegan las 3 miniaturas y los 3 títulos (por email y/o Telegram).

## 7. Tres ideas diarias

En `config.yaml`, sección `ideas:`, pon tu canal (`my_channel: "@tucanal"`) y los canales de la
competencia (`competitors`). Luego:

```bash
python main.py --ideas
```

Mira los últimos vídeos de cada canal (sin API de YouTube), calcula cuántas veces supera cada uno
la mediana de su canal (outliers ≥ `min_ratio`) y propone 3 ideas (título, enfoque, hook y qué
comprobar) que no repiten temas ya hechos o ya sugeridos. Resultado en `out/_ideas/<fecha>.md` y
por email/Telegram. Los títulos que mejor funcionan también sirven de patrón para los títulos y
miniaturas de cada vídeo.

Cada mañana a las 9 (Windows, una vez desde la carpeta del proyecto):

```
schtasks /create /tn "Ideas videos" /sc daily /st 08:52 /tr "cmd /c cd /d %CD% && python main.py --ideas > out\ideas.log 2>&1"
```

## 7a. Acabado visual (color, archivo, ritmo, cámara)

Todo va solo; cada punto se puede ajustar o apagar en `config.yaml` o en el perfil del canal.

- **Color igualado** (`grade`): cada clip y foto se acerca al mismo brillo, contraste, saturación y
  balance de blancos, más un tono común del canal (`grade.look`: `cine` en gimnasia, `frio` en robots,
  `neutral` en negocios). El blanco y negro no se tiñe. Se aplica al preparar los clips, no alarga el render.
- **Metraje antiguo como archivo** (`timeline.archive_auto`): un clip cuyo título nombra un año anterior a
  1995 (`archive_before_year`) o que viene en ≤ 480p (`archive_max_height`) sale con aspecto de película
  (bandas negras si es 4:3, grano, viñeta, tono cálido) y un poco más nítido, en vez de estirado.
- **Ritmo** (`pacing`): la IA marca las frases emotivas y las de acción. Las emotivas tienen planos
  largos (hasta 5 s) con un zoom lento; las de acción, cortes rápidos. El plano normal dura 3 s
  (~19 cortes/min). Al entrar en cada capítulo la voz para medio segundo (`chapter_pause`).
  Cambiar `pacing` no rehace vídeos ya planificados: para eso, `--force planner`.
- **Zoom de énfasis** (`timeline.emphasis_zoom`): cuando el narrador remarca una cifra o una palabra
  clave (se oye más fuerte que el resto de la frase), el plano se acerca un 7 %.
- **Entrada de capítulo**: un destello de película con grano antes del rótulo «CAPÍTULO …».

## 7a2. Gráficos: selección e identidad de cada canal

- **Selección**: la IA propone unos 2 candidatos por gráfico y se eligen los mejores: variados (nunca dos del
  mismo tipo seguidos, máx. 2 por tipo, `graphics.max_per_type`), repartidos por el vídeo, primero donde el
  metraje es flojo y **nunca encima del mejor metraje** (el 15 % de clips con mejor nota, `graphics.best_share`),
  salvo repetición, estroboscopia o pantalla partida, que usan ese metraje. Cada gráfico dura lo que se tarda
  en leerlo.
- **Revisión**: tras el render, `out/<vídeo>/graficos.md` con una imagen de cada gráfico, su minuto y lo que dice.
- **Paquete de movimiento** (`brand.motion`), cambia letra, entradas, salidas, decoración y sonido de todos los gráficos:
  - `sport` (gimnasia): letra condensada en cursiva, barrido diagonal con rebote, líneas de velocidad, franjas.
  - `editorial` (negocios): títulos con serifa, fundido suave, filetes de revista, textura de papel.
  - `tech` (robots): letra mono, glitch de entrada, corchetes de mira, líneas de escaneo, apagado tipo pantalla.
  - `clean`: el aspecto neutro de antes.
  Sonidos de entrada: `assets/sfx/grafico-<paquete>.mp3` (cámbialos por los tuyos con el mismo nombre;
  volumen `timeline.graphic_sfx_volume`).
- Tras `git pull` ejecuta `npm install` (fuentes nuevas: Barlow Condensed, DM Serif Display, Space Grotesk, JetBrains Mono).

## 7a3. Estilo Beyond Sky (aviación, y cualquier canal que lo active)

- **Mapa plano** (`brand.mapStyle: flat`, colores `ocean`/`land`/`mapHighlight`): visto desde arriba, la zona
  resaltada rellena con su nombre, rutas en curva con el avión, la **fecha dicha en el guion en grande** al empezar
  y el **logo** de la empresa nombrada en cada punto (Wikimedia Commons, guardado en `cache/logos/`).
- **Artículo de prensa** (gráfico `article`): medio y periodista solo si el guion los nombra, titular, un párrafo
  literal del guion y sus cifras rodeadas en rojo una a una.
- **Zoom de satélite** (gráfico `satellite`): cuando el guion nombra una fábrica, un aeropuerto o una sede. Imágenes
  libres: USGS (dominio público, muy nítido) en Estados Unidos y Sentinel-2 2016 de EOX (CC BY 4.0) en el resto,
  con su crédito en pantalla.
- **Declaraciones originales** (`quotes.count`, 2 en aviación): cuando el guion cita a alguien («dijo Tim Clark»), se
  busca el vídeo donde lo dice, se localiza la frase en sus subtítulos de YouTube (o con Whisper si no tiene) y se
  pone justo después de la frase del narrador, con su voz, subtítulos en español y su nombre y cargo. Si no se
  encuentra con seguridad, no sale nada. Truco: en el guion, introduce la cita («…, dijo Clark.») y el vídeo la
  enseña dicha por él.

**Toques Jet Crumbs** (activados en aviación; cualquier canal puede usarlos):
- **Anillos de alcance** en el mapa: cuando el guion dice un radio («1.500 km de autonomía», ETOPS), un círculo crece
  desde el punto con su cifra. Solo si el número se dice en el guion.
- **Artículo en papel** (`brand.articleStyle: paper`): página blanca de periódico, frases clave marcadas con
  fosforito amarillo y el resto del texto desenfocado. `dark` es el estilo anterior (escritorio azul, círculos rojos).
- **Escenas ilustradas** (`fallback.image_style: illustration`): las imágenes que se generan para cubrir planos sin
  metraje se dibujan a lápiz y acuarela, en vez de imitar una foto (nunca pasan por material real).
- **Gráficos de datos claros** (`brand.dataStyle: light`): barras, líneas y tartas sobre fondo papel con tinta
  oscura, como una infografía impresa; la barra destacada conserva el color del canal.

## 7a4. Planos sin imagen y metraje que no encaja

- **Plano sin nada que encaje:** antes de rendirse pone otro momento (no repetido) del metraje de la protagonista. Si
  aun así queda vacío, toma prestado el clip del vídeo usado más lejos en el tiempo, con otro encuadre, y encima salen
  1-3 palabras clave de lo que se dice («Gorrión de Minsk», «176.321 dólares») unos 2 s; luego, vídeo limpio. Si la
  frase no tiene nada llamativo, solo vídeo. `timeline.empty_shots: board` vuelve a la pantalla de texto antigua.
- **Fuera siempre:** dibujos animados (salvo que el guion hable de animación) y vídeo dañado (cuadros grises,
  píxeles rotos), mirando 4 fotogramas por segundo de cada clip; además de las fotos con marca de agua de agencias.

## 7b. Música y transiciones

- **Transiciones:** `assets/sfx/whoosh*.mp3`. Suena casi siempre la de `timeline.whoosh_main`
  (espada) y 1 de cada 4 otra, en capítulos, momentos, cold open, tarjetas y cifras.
- **Música de fondo:** `assets/music/<tono>-<nombre>.mp3`, con tono = `intriga`, `triunfo`,
  `caida`, `tension`, `remontada` o `infancia`. Cada capítulo recibe el tono que le pega (lo decide
  el LLM entre los tonos que tengan pistas) y la música cambia con un fundido de 4 s. Entre vídeos
  se alternan las pistas de cada tono (las menos usadas primero: `cache/music_usage.json`).
  Todas se nivelan solas; se repiten en bucle con fundido si el capítulo es más largo.
- Volumen: `timeline.music_volume` (en las pausas) y `timeline.duck_db` (cuánto baja bajo la voz).

**Pantalla final:** los últimos 20 s (`timeline.endscreen_seconds`) son el fondo del canal con un
recuadro «SIGUIENTE HISTORIA» y un círculo «SUSCRÍBETE»: en YouTube Studio → Pantalla final, pon
un vídeo sugerido encima del recuadro y el botón de suscribirse sobre el círculo. La música se
desvanece al final.

**Gráficos animados:** el sistema lee el guion y mete solo mapas (rutas, ciudades, zoom, globo),
comparativas A vs B, gráficas de barras/líneas/tarta, líneas de tiempo con años, fichas (EN CIFRAS
para personas, FICHA TÉCNICA para productos), tarjetas de ranking y texto cinético donde explican
mejor que un clip (~1 cada 100 s, sección `graphics:` de config.yaml). Todo dato que muestran
tiene que decirse en el guion; las ciudades se sitúan con OpenStreetMap. Muestra de todas las
plantillas: `out/plantillas-animadas.mp4`.

**Kit de marca:** los colores de todas las plantillas salen de `brand:` en config.yaml (dorado y
morado en gimnasia). Para otro canal basta con otro `brand:` (en su config.yaml).

**Efectos:** zoom o barrido con desenfoque en los cortes con transición, un «pop» por cada barra,
chincheta o dato que aparece y un golpe con temblor de cámara y destello cuando cae una cifra
grande (`assets/sfx/pop-*.mp3`, `impact-*.mp3`; cámbialos por los tuyos si quieres). Los mapas van
inclinados en perspectiva, con relieve suave y un avión que recorre la ruta.

## 8. Panel de investigación (tipo TubeLab)

Añade tus claves de la API de YouTube a `.env`, separadas por comas (si alguna tiene más cuota que
la normal de 10 000 unidades, ponla como `clave:50000`):

```
YOUTUBE_API_KEYS=clave1,clave2,clave3
```

Se usan una tras otra: cuando una se queda sin cuota (o sin sus 100 búsquedas del día) pasa a la siguiente.
Ojo: las condiciones de la API de YouTube no permiten varios proyectos para sumar cuota de la misma
herramienta; Google puede cerrarlos. La vía oficial es pedir más cuota en Google Cloud Console.

y abre el panel:

```bash
python main.py --panel
```

Se abre en el navegador (`http://127.0.0.1:8765`, solo en tu PC). Pestañas:

- **Outliers**: busca un tema en todo YouTube y te enseña los vídeos que han hecho muchas más
  visitas que la media de su propio canal (x2, x5, x10…). Filtros: fecha, duración, ratio mínimo,
  suscriptores máximos (para encontrar canales pequeños que lo están petando) e idioma. Los botones
  rápidos son las búsquedas de `lab.queries` en `config.yaml`.
- **Canal**: suscriptores, mediana de visitas, cada cuánto sube y sus vídeos ordenados por ratio.
- **Guardados**: lo que marcas con «Guardar». Las ideas diarias también se inspiran en ellos.
- **Ideas**: las del día y un botón para generar 3 nuevas.

Cuota: cada búsqueda cuesta ~100–160 unidades (100 la búsqueda + ~1–2 por canal nuevo; lo repetido sale
de la caché) y cuenta además en su propio límite diario de búsquedas (`lab.searches_per_day`, 100 por
defecto). Comprueba la cuota real del proyecto en Google Cloud Console. Arriba a la derecha ves lo que
queda hoy; se renueva a las 9:00 (hora de España).

Con claves configuradas, `--ideas` busca además outliers en todo el nicho (las 6 primeras
búsquedas de `lab.queries`, ~1 000 unidades al día), no solo en los canales de la competencia.

## 9. Verificar el guion antes de grabar

```bash
python main.py --check <nombre>
```

Solo necesita `materiales/<nombre>/guion.txt`. Saca las afirmaciones comprobables (fechas,
resultados, edades, récords, citas…) y las contrasta con Wikipedia y búsquedas web →
`out/<nombre>/verificacion.md`. Hazlo antes de grabar la voz: corregir un dato después obliga a
regrabar. En la cola también se hace solo, y nunca para el vídeo.

**Datos de los gráficos.** Antes de montar, cada gráfico con datos (podio, clasificación, marcador,
ficha, récords, comparativas, línea de tiempo, ticket de coste…) se contrasta con Wikipedia y una
búsqueda propia. Si la verificación del guion ya marcó mal esa frase, o una prueba da literalmente
otro valor para exactamente el mismo dato, el gráfico **no sale** en el vídeo; los que no se pueden
confirmar se quedan y se listan. Informe: `out/<nombre>/datos-graficos.md` (el QA avisa de los
quitados). Se desactiva con `graphics.verify: false`.


**El gancho (también en `--check`):** además de los datos, revisa si el arranque cumple lo que promete el título
→ `out/<vídeo>/gancho.md`: qué promete el título, en qué segundo se cumple por primera vez (tiene que ser antes del
20, `gancho.payoff_seconds`), si las primeras frases son genéricas («X es uno de los deportes más…»), cuál es el momento
más fuerte del guion y una **apertura de ~15 s** que empieza por él, hecha solo con lo que ya dice tu guion. En el
estudio: **Nuevo vídeo → «Revisar el gancho (antes de grabar)»**, con botón para poner esa apertura al principio.

**Apertura automática:** todo vídeo largo empieza con 7 s que se ven y se oyen (`apertura:` en config.yaml). Con
protagonista, sus mejores clips; sin protagonista (listas, «los fallos de…») o si ninguno pasa la comprobación, un
**avance** de los momentos más fuertes de todo el vídeo, con su sonido original, antes de la voz. Para quitarla en un
vídeo: `timeline: {cold_open_seconds: 0}` en su config.yaml; en un canal entero: `apertura: {enabled: false}`.

## 10. Shorts (solo cuando tú quieras)

```bash
python main.py --shorts <nombre>
```

Con el vídeo ya terminado, elige los 3 mejores momentos (25–58 s) y los saca en vertical con
subtítulos grandes y una frase gancho arriba → `out/<nombre>/shorts/` (+ `shorts.txt` con título y
descripción de cada uno). Si quieres que un vídeo concreto los haga solo en la cola, pon en su
`materiales/<nombre>/config.yaml`: `shorts: {enabled: true}`.

## 10b. Versiones dobladas (reutilizando el vídeo hecho)

1. Deja la narración traducida junto al original: `materiales/<nombre>/voz-en.mp3` (en, pt, fr, it, de).
   Opcional: `guion-en.txt` (el guion traducido) y `titulo-en.txt`. Sin guion, se usa la transcripción.
2. `python main.py --dub <nombre>:en` — o nada: la cola nocturna las detecta sola en cuanto el
   vídeo original está terminado.

Resultado en `out/<nombre>-en/`: mismos clips y mismo montaje, con los cortes reajustados a la
nueva voz, los textos en pantalla traducidos («CHAPTER», «Source»), y sus miniaturas y
títulos en ese idioma. No vuelve a buscar ni a juzgar metraje: ~15-25 min, casi todo render.
Si un plano queda más largo que su clip, va en cámara lenta suave.

## 10d. Editor antes del render (tipo CapCut)

Para revisar y retocar un vídeo antes de gastar el tiempo de render:

```powershell
python main.py --slug Video1 --review     # hace todo menos el render
python main.py --editor Video1            # abre http://127.0.0.1:8766 (Chrome o Edge)
```

La pantalla tiene cuatro zonas:
- **Arriba a la izquierda, la biblioteca:**
  - **Plantillas:** mapa, podio, marcador, prensa, carta de jugador, texto cinético… Arrástrala a la
    línea de tiempo o haz clic para ponerla en el cursor.
  - **Metraje:** buscar en YouTube o subir un clip o una foto tuya para el plano elegido.
  - **Audio:** cambiar la canción de un tramo y añadir efectos.
- **En el centro, la vista previa**, con los mismos gráficos, rótulos y música del render final.
  «Ver solo esta escena» reproduce solo la escena elegida.
- **A la derecha, las propiedades** de lo que hayas seleccionado: textos y cifras de un gráfico,
  otras opciones de metraje del análisis (al pasar el ratón ves el fragmento), mover el fragmento
  ±0,3 s o ±1 s, volumen de un efecto…
- **Abajo, la línea de tiempo** con las pistas Escenas, Vídeo, Gráficos, Rótulos, Voz (onda y palabras
  con zoom), Música y Efectos. Qué puedes hacer en ella:
  - **Recortar un plano:** arrastra su borde izquierdo. El corte se engancha a la palabra más cercana
    y la transición y su «whoosh» se mueven con él.
  - **Intercambiar dos planos:** arrastra uno encima del otro.
  - **Mover o estirar** gráficos, rótulos y efectos.
  - **Reordenar la historia:** arrastra una escena. La voz, la música y los subtítulos se mueven con
    ella. También puedes eliminar una escena entera.
  - **Zoom:** con la barra o con Ctrl + rueda.

Atajos: **Ctrl+Z / Ctrl+Y** deshacer y rehacer · **Supr** quitar lo seleccionado · **Espacio** reproducir.
«⚠ flojos → siguiente» salta al siguiente plano que el juez eligió con menos seguridad (o que es stock).

Casi todo se ve al momento. El metraje nuevo de YouTube (otra opción, fragmento movido o búsqueda) se
descarga al pulsar **«Aplicar cambios de planos»** (1-3 min). **«Renderizar vídeo»** hace el vídeo
final con todo. Los cambios se guardan en `work/<vídeo>/edits.json` y se respetan aunque vuelvas a lanzar
una etapa.

## 10c. Varios canales (perfiles) y vídeos de ranking

Cada canal tiene su perfil en `canales/<canal>.yaml`. Allí van los colores, la música/SFX, las
fuentes de confianza, la competencia, las búsquedas del panel y el formato. Se mezcla encima de
`config.yaml`, y la `config.yaml` de cada vídeo va encima del perfil.

- Por defecto se usa `canal: gimnasia` (en `config.yaml`).
- Para un vídeo de otro canal, crea `materiales/<vídeo>/config.yaml` con:
  ```yaml
  canal: robots
  ```
- Ideas y panel de otro canal: `python main.py --ideas --canal robots` (se guardan en
  `out/_ideas/robots/`) y `python main.py --panel --canal robots`.
- Música y efectos del canal: `assets/robots/music/` y `assets/robots/sfx/`, con los mismos nombres
  (`tension-*.mp3`, `whoosh-*.mp3`…). Si están vacías, se usan las de `assets/`.
- Un canal nuevo: copia `canales/robots.yaml` con otro nombre y cambia lo que quieras.

**Estilo del canal** (en `brand:` y `timeline:` del perfil; el de negocios imita a qash):
- `brand.chapterStyle: numbered`: rótulos «CAPÍTULO I:» en el color del canal, con el título en blanco
  y letra estrecha. Por defecto es `block` («CAPÍTULO 01» con barra).
- `brand.statStyle: bare`: la cifra gigante directamente sobre el vídeo, sin oscurecerlo ni poner panel.
- `brand.graphicsStyle: pizarra`: los gráficos van sobre una pizarra gris oscuro con textura.
- `timeline.narrow_layout: archive`: el archivo 4:3 se ve a pantalla completa con bandas negras y
  aspecto de película (grano, color cálido, viñeta), en vez de enmarcado.
- `timeline.pizarra` (activado en todos los canales salvo `false`): un plano que se queda sin imagen
  sale como rótulo con sus palabras clave, en vez de parar el vídeo. La QA lo avisa.
- `graphics.cover_weak: true`: los gráficos animados van primero a las frases con imagen floja.
- `planner.shots_note`: instrucciones extra del canal para el planificador de planos (qué metraje
  pedir, cuándo poner cifras).
- Sin stock en un canal: `fallback: {pexels: false, generate: false}` y
  `sourcing.images.{wikimedia,openverse,pixabay}.enabled: false`.

Tras `git pull` hay que ejecutar `npm install`: hay una fuente nueva (Oswald) para los capítulos.

**Formatos.** Cada formato (historia, ranking, lista, explicativo, cronología, investigación, qué fue
de, mitos, misterio…) es un fichero `formatos/<nombre>.yaml`. Se elige con `format: <nombre>` en la
`config.yaml` del vídeo. Con `python main.py --formatos` sale la lista con ejemplos. Para crear uno
nuevo se copia un fichero; consulta `formatos/LEEME.md`.

**Riesgo de reclamaciones** (`out/<vídeo>/derechos.md`, en cada revisión automática): el metraje de
terceros agrupado por propietario. Los canales del mismo dueño cuentan juntos: Olympics, Olympic Games,
Paralympic Games… son el COI. Para cada uno salen los segundos, el % del vídeo y el tramo seguido más
largo. Los propietarios que suelen reclamar (cadenas, ligas, federaciones, agencias; se añaden más en
`rights.strict_channels`) con mucho metraje (`rights.high_seconds`, 45 s) o tramos seguidos largos
(`rights.high_run`, 10 s) salen en riesgo **alto**, con la lista de planos y tiempos para cambiarlos en
el editor. No bloquea nada. Ojo: los canales de confianza del juez (Olympics…) dan buen metraje, pero
son justo los que más reclaman.

**¿Es el atleta que dice el guion?** Antes de montar, la etapa de relleno revisa los clips de **todos los
planos de la historia del protagonista** (aunque la frase no diga su nombre: «ganó su primer oro…») y de
los que nombran a otra persona (`fallback.identity_scope: named` para revisar solo los que nombran a alguien):
- **Rótulo en pantalla:** si en 2 de 5 fotogramas el marcador nombra a OTRO atleta junto a su código de
  país («JARMAN … 134 GBR») y el nombrado no aparece, el clip se cambia por otro. Si el rótulo SÍ dice su
  nombre, se guardan sus caras de ese clip como referencia extra.
- **Cara:** descarta si hay caras grandes y de frente en 2 de 5 fotogramas y ninguna se parece al retrato
  ni a las caras aprendidas (`face_reject` 0,22). Las caras de lado, pequeñas o en pleno salto no descartan.
  Para rehacer un vídeo ya hecho con estas reglas: `python main.py --slug <vídeo>` (se rehace desde el relleno).

En el vídeo de Carlos Yulo encontró los 2 clips de otros gimnastas entre 103 planos, sin descartar
ninguno bueno. La primera vez tarda unos 2 s por clip; luego queda guardado en
`work/<vídeo>/identity.json`. Lo que eliges tú en el editor nunca se toca. Se desactiva con
`fallback.caption_check: false` / `face_check: false`. Los modelos de caras (40 MB) se descargan solos
la primera vez.

**Sonido original en los momentos clave** (`timeline.sound_bites`, 8 por defecto; 0 en robots y
negocios): el programa baja solo el audio de unos 24 planos de competición y busca en cada uno el
instante claramente más fuerte que el resto del clip (el rugido del público, el grito del comentarista;
la música constante no cuenta). Coloca los mejores, separados al menos 20 s y preferiblemente en las
pausas del narrador, sonando 1,6 s por debajo de la voz y sincronizados con su imagen. Son distintos
de los `moments` (2 por vídeo), en los que la voz se calla 4,5 s.

**Formatos con algo especial** (lista completa: `python main.py --formatos`):
- `tier-list` e `iceberg`: el tablero de niveles y el iceberg salen solos, uno por elemento o nivel.
- `cuanto-cuesta`: tickets que se imprimen con cada desglose de coste (gráfico `receipt`).
- `que-pasaria-si`: lo real va con metraje real. Los tramos hipotéticos se ilustran con imágenes
  generadas (ilustración, nunca foto falsa ni personas reales reconocibles) y salen marcadas en
  pantalla. Todas las imágenes generadas llevan ahora la marca «Imagen generada (IA)»; se cambia con
  `timeline.generated_badge`.
- `datos`: pon tu tabla en `materiales/<vídeo>/datos.csv`. La primera fila es la cabecera («Año» y un
  nombre por barra) y luego va una fila por año o fecha. Sirven `,` o `;` y números como `1.234,5`.
  La carrera de barras entra cada vez que la voz dice un año de la tabla. El título y la unidad van
  en `datos: {titulo: …, unidad: …}` de la `config.yaml` del vídeo.
- `noticias`: el metraje se busca solo entre lo subido en los últimos 14 días. Se cambia con
  `sourcing: {youtube: {recent_days: 7}}` en la `config.yaml` del vídeo.
- `short`: un Short vertical nativo de 1080×1920 con un guion de 30-60 s. El metraje va a pantalla
  completa, con subtítulos grandes de 3 en 3 palabras y los gráficos en una ventana 16:9. Se renderiza
  entero con Remotion. Si reordenas escenas en el editor, los subtítulos no se mueven.
- Un formato puede traer ajustes propios (`ajustes:` en su ficha). El canal, la serie y el vídeo
  pueden cambiarlos.

**Series de un canal.** Un canal puede tener varias series (formatos que se repiten), como el de
negocios: `auge-caida`, `estafas`, `negocio-oculto`, `deporte-dinero` y `economia`. Cada serie cambia
el enfoque del guion por escenas, los gráficos, los títulos, las ideas y las búsquedas. Los colores
y el resto son los del canal.
- En el vídeo: `canal: negocios` y `serie: estafas` en `materiales/<vídeo>/config.yaml`.
- `python main.py --semana negocios`: una idea por serie, en `out/_ideas/negocios/semana-<fecha>.md`.
- `python main.py --ideas --canal negocios --serie estafas`: 3 ideas de una sola serie.
- `python main.py --series negocios`: qué serie funciona mejor en tu canal (`ideas.my_channel`), en
  `out/_series/negocios-<fecha>.md`. Si no encuentra un vídeo por el título, pon `youtube: <URL>` en
  su `config.yaml`. El CTR y la retención de YouTube Studio van en
  `estadisticas: {ctr: 5.4, retencion: 41}`.
- El plan de prueba semanal está en `docs/HOJA-DE-RUTA-NEGOCIOS.md`.

Con `format: ranking` (el perfil de robots ya lo trae), el vídeo es una cuenta atrás sin
protagonista:
- cada puesto que el guion presenta («en el número 7…», «puesto 3:») lleva una tarjeta **#7/10** con
  el nombre, hasta 3 cifras dichas en ese puesto y una imagen de su metraje;
- si el puesto es una ciudad o un país, justo después sale un mapa que vuela hasta él;
- el resto de gráficos (comparativas, fichas técnicas, gráficas) se reparten como siempre.

Con `format: prohibidos` (en la `config.yaml` del vídeo), el vídeo repasa cosas prohibidas de un
deporte (elementos, técnicas, trajes…). Cada elemento que presenta el guion lleva una tarjeta con su
clip, un sello rojo de **PROHIBIDO** que cae encima, quién lo hizo famoso, por qué se prohibió y
«DESDE 1977», siempre que el guion lo diga.

Animaciones que salen solas en cualquier formato, siempre sacadas del guion:
- **Congelado con foco:** la primera vez que se nombra a alguien sobre un clip suyo (el título del
  vídeo de YouTube lleva su nombre), la imagen se para con un flash, todo se oscurece salvo esa
  persona y aparece su nombre. Máximo 3 por vídeo (`timeline.spotlights`, 0 = ninguno).
- **Pantalla partida:** cuando el guion contrasta dos personas o dos momentos («Uchimura en Tokio,
  Yulo en París»), sus dos clips lado a lado.
- **Nota desglosada:** dificultad + ejecución − penalización = nota. Solo si el guion dice las
  cifras y estas cuadran.
- **Recortes de prensa:** titulares hechos con palabras del guion. El nombre del periódico solo
  sale si el guion lo nombra.
- **Reglamento:** la página del reglamento con la norma subrayada y, si prohíbe algo, un sello.

Más formatos (en la `config.yaml` del vídeo):
- `format: tecnica`: explica cómo se hace un movimiento. Busca el metraje con la cámara lo más quieta
  posible y usa mucha estroboscopia y repetición.
- `format: final`: narra una final participante a participante. Usa el marcador en directo, la nota
  desglosada y repeticiones en los momentos clave.

- `format: lista`: casos sin numerar («los fallos que sorprendieron al mundo»), con un protagonista
  distinto en cada caso. Conviene subir `people: {max: 9}` para que cada uno tenga su tarjeta.
- `format: rivalidad`: dos protagonistas (A vs B). Usa comparativas, pantalla partida, una carta de cada
  uno y los resultados de sus duelos.
- `format: records`: récords imposibles. Usa la comparación de escala, la carrera de barras, la carta de
  quien lo tiene y la cifra imposible en grande.

Gráficos de la tanda 3 (en cualquier formato, cuando el guion da los datos):
- **Podio:** los bloques de bronce, plata y oro suben por turnos y cada atleta cae sobre el suyo.
- **Carrera de barras:** una cifra de varios países o personas a lo largo de los años; las barras se
  adelantan unas a otras.
- **Carta de jugador:** estilo videojuego. Entra girando, lleva un brillo holográfico y sus cifras
  (todas dichas en el guion).
- **Escala:** una marca (altura o longitud) al lado de objetos cotidianos como una persona, una canasta
  o un autobús. Estas medidas de referencia son conocidas y el programa las pone solo.

Animaciones sacadas del propio clip (necesitan `rembg`, lo mismo que las tarjetas de atleta):
- **Estroboscopia:** todas las posiciones de un salto en una sola imagen, que aparecen una a una.
  Si la cámara se mueve, se alinean los fotogramas; si hay un corte o no se distingue al atleta, no sale.
- **Repetición con rampa:** el clip va a velocidad normal, se ralentiza en el punto más alto del salto
  y vuelve a la normal, con el rótulo «REPETICIÓN», un anillo que sigue al atleta y su trayectoria dibujada.
- **Marcador en directo:** las notas entran en el orden en que se dicen y la tabla se reordena sola.

Si cambias el formato de un vídeo que ya estaba a medias, vuelve a lanzarlo con
`--force planner --force timeline`.

## 10e. Tarjeta gráfica NVIDIA (más rápido)

Con una NVIDIA (p. ej. GTX 1650) el programa la usa sola, y si algo falla vuelve al procesador sin romper nada:

- **Codificar el vídeo** (render): con el chip de vídeo de la gráfica (NVENC). No hace falta instalar nada; en
  el log sale «codificados con la gráfica». `render.encoder: x264` lo desactiva.
- **CLIP** (sourcing, analysis, comprobar hombre/mujer) y **Whisper** (align) necesitan PyTorch con CUDA. Una vez,
  en PowerShell desde la carpeta del proyecto:
  ```
  pip uninstall -y torch torchvision
  pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
  python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
  ```
  La última línea debe decir `True NVIDIA GeForce …`. En el log verás «CLIP en la gráfica» y «Whisper en la
  gráfica». Si Whisper dice «Whisper en CPU: la gráfica no pudo (…cudnn…)», instala además
  `pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"`.

**Render más ligero:** Remotion (lento, dibuja en Chrome) ya solo dibuja los fotogramas que llevan algo encima
(rótulos, gráficos, transiciones); el resto del plano, las tarjetas enmarcadas y la pantalla final (hecha una vez por
canal y guardada en `cache/render/endscreen/`) los monta ffmpeg.

**YouTube más rápido:**
- Búsquedas por la API oficial (un proyecto; 100 búsquedas al día por defecto); si una respuesta falla, solo esa va por yt-dlp.
- Los vídeos que la API ya marca por debajo de 720p no se consultan con yt-dlp.
- Análisis: un vídeo con 3 o más ventanas a mirar se baja una vez entero a 360p y las ventanas se cortan de ahí
  (`analysis.whole_video_windows`).
- Con 3 o más cuentas de cookies se descargan 5 cosas a la vez en vez de 3
  (`sourcing.youtube.concurrency_with_accounts`); al primer «demasiadas peticiones» de YouTube vuelve a 3 solo
  («YouTube pide calma» en el log).
- Biblioteca por atleta: si un plano ya trae 3 vídeos del atleta guardados de vídeos anteriores, hace 1 búsqueda en
  YouTube en vez de 2. Por eso conviene hacer seguidos los vídeos del mismo atleta.

## 11. Tiempos y coste orientativos (vídeo de 10 min)

- 1,5–2 h en un PC de 4 núcleos (menos con más núcleos): lo más largo es buscar/analizar
  metraje y el render. El PC va al máximo durante el análisis y el render.
- APIs: ~0,4–0,6 $ por vídeo (juez de visión + planner; + ~0,1 $ si usas Serper).

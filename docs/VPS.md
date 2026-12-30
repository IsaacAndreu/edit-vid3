# Prueba en una VPS (un mes)

Objetivo: saber con datos si una VPS descarga de YouTube lo bastante bien para 2-5 vídeos al día. El resto del
programa (Whisper, CLIP, Remotion, ffmpeg) no depende de YouTube; la descarga está aislada en
`pipeline/sourcing/youtube.py`, así que si YouTube cambia solo hay que tocar esa pieza.

## 1. Máquina

- Ubuntu 24.04, mensual y sin permanencia, que permita **subir de tamaño sin reinstalar**.
- Empieza con **4 vCPU / 8 GB** si vas a hacer 2-3 vídeos al día sin prisa; sube a **8 vCPU / 16 GB** si un vídeo
  tarda demasiado (lo verás en `out/<vídeo>/diagnostico.md`, «Tiempo por etapa»). Sin gráfica: Whisper, CLIP y el
  render van por CPU.
- 100 GB de disco como mínimo (vídeos descargados y caché).

## 2. Instalar

```bash
git clone -b claude/pensive-bell-5pi66r https://github.com/IsaacAndreu/edit-vid3.git
cd edit-vid3
bash scripts/vps/setup-ubuntu.sh
```

Instala Python (en `.venv`), ffmpeg, Node, Deno, las librerías de Chrome para Remotion, Docker y el **PO Token
Provider** (`bgutil-ytdlp-pot-provider`: el plugin de yt-dlp + su servidor en Docker en `127.0.0.1:4416`), y crea
`config.local.yaml` (solo de esta máquina, fuera de git):

```yaml
sourcing:
  youtube:
    cookies: fallback      # sin cuenta; una de reserva SOLO si un vídeo la pide (edad, miembros, privado)
    po_token: on           # PO Token para los clientes configurados (mweb solo con pot_keep_clients: false); avisa si falta
```

Copia a mano, **nunca por git**: `.env` (tus claves) y, si quieres cuentas de reserva, sus cookies en
`~/.config/edit-vid3/cookies/*.txt`. `cookies: never` las ignora del todo.

## 3. Probar, de menos a más

```bash
. .venv/bin/activate
python main.py --probar-youtube          # 1 minuto: ¿descarga?
python main.py --slug <un vídeo>         # un vídeo completo
bash scripts/vps/install-service.sh      # y desde aquí, todo el rato
```

`install-service.sh` deja `python main.py --vigilar` como servicio del sistema: en cuanto hay un vídeo pendiente en
`materiales/` (de cualquier canal) lo hace; si no hay nada, vuelve a mirar cada 5 minutos. Arranca solo al encender
la VPS y se reinicia si algo lo tumba. Un vídeo que falla **no se repite en bucle** (gastaría API): espera a que
cambies sus archivos o a que pasen 6 horas (`watch.retry_hours`). Entre vídeo y vídeo hace `git pull` y, si hay código
nuevo, se reinicia con él. Ver lo que hace: `journalctl -u edit-vid3 -f`; parar: `sudo systemctl stop edit-vid3`.
(`install-cron.sh` sigue ahí si prefieres una hora fija.)

Al empezar cada fase que usa YouTube verás `YouTube: sin cuenta…` y `PO Token Provider activo · clientes default,
web_safari` (mweb solo aparece con `pot_keep_clients: false`). Si no sale lo segundo: `docker ps` (¿está `bgutil-provider`?) y `curl http://127.0.0.1:4416/ping`.

## 3b. Estudio web con contraseña (sin comandos)

```bash
echo 'WEB_PASSWORD=una-contraseña-larga-de-verdad' >> .env
bash scripts/vps/install-web.sh            # o: bash scripts/vps/install-web.sh mi-dominio.com
```

Queda en `https://<tu-ip-con-guiones>.sslip.io` (HTTPS gratis con Let's Encrypt, sin comprar dominio): subir guion y
voz, ver en qué etapa va cada vídeo, descargarlo, revisar errores, competencia y tu canal. El estudio escucha solo en
`127.0.0.1:8080` y Caddy pone el HTTPS delante; fuera de la VPS siempre pide la contraseña (sesión de 30 días; tras
10 intentos fallidos en 10 minutos se bloquea un rato). Registro: `journalctl -u edit-vid3-web -f`.

**Gasto**: en el estudio → Ajustes, «Límite de gasto de API al día» (o `budget.daily_usd`). Al llegar, el servidor no
empieza más vídeos hasta el día siguiente (no cuenta como error).

## 3b2. Bot de Telegram

Con Telegram conectado (estudio → Ajustes → Avisos al móvil), `install-service.sh` deja también el servicio
`edit-vid3-bot` (si lo conectas después: `sudo systemctl enable --now edit-vid3-bot`). Escríbele al bot:

- `/estado` — qué vídeo está haciendo y en qué etapa, la cola, el gasto de hoy y el disco libre.
- `/gasto` — gasto de hoy, de la última hora y de 7 días, por vídeo y por servicio.
- `/videos`, `/errores`, `/video <nombre>`, `/youtube` (cómo respondió YouTube en 24 h).
- `/pausa`, `/seguir`, `/limite <dólares>`, `/reintentar <nombre>`.

Cada hora manda un parte (qué hace, terminados y errores de esa hora, gasto, peticiones a YouTube); `bot.quiet_hours`
en config.local.yaml para silenciar la noche. Además avisa al momento si el vigilante deja de dar señales, si se llega
al límite de gasto o si el disco se llena; cada vídeo que falla manda su propio mensaje. Solo contesta a tu chat.
Registro: `journalctl -u edit-vid3-bot -f`.

**Miniaturas:** `miniaturas: {enabled: false}` (por defecto): no se generan; el aviso al móvil lleva un fotograma del
vídeo. `true` para volver a las 3 miniaturas automáticas.

## 3c. Seguridad del servidor

`setup-ubuntu.sh` ya deja: cortafuegos `ufw` (solo SSH, 80 y 443), `fail2ban` (bloquea IPs que prueban contraseñas
de SSH) y parches de seguridad automáticos. Además, recomendado:

1. Entra con **clave SSH** en vez de contraseña: en tu PC `ssh-keygen -t ed25519` y `ssh-copy-id usuario@ip`
   (en Windows: `type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh usuario@ip "cat >> ~/.ssh/authorized_keys"`).
2. Cuando entres sin contraseña, desactívalas: en `/etc/ssh/sshd_config` pon `PasswordAuthentication no` y
   `PermitRootLogin no`, y `sudo systemctl restart ssh` (deja otra sesión abierta mientras pruebas).
3. `.env` solo para tu usuario: `chmod 600 .env`.

## 3d. Si YouTube pide cuenta al servidor

`--probar-youtube` dice «YouTube pide cuenta a ESTA IP» cuando la IP del servidor (de centro de datos) recibe el
control «Sign in to confirm you're not a bot» con todos los clientes, con y sin PO Token. Desde aquí solo se puede
descargar con cookies de una **cuenta secundaria** (nunca la de tu canal: yt-dlp con cuenta puede acabar en bloqueo de
esa cuenta).

1. Crea 1-3 cuentas de Google nuevas solo para esto.
2. Por cada una, en tu PC: ventana **privada** → entra en YouTube con esa cuenta → abre
   `https://www.youtube.com/robots.txt` → exporta las cookies con la extensión «Get cookies.txt LOCALLY» →
   **cierra la ventana privada sin cerrar sesión** (cerrar sesión invalida las cookies).
3. Súbelas (PowerShell): `scp cuenta1.txt root@<ip>:/opt/video-app/edit-vid3/cookies/` (la carpeta `cookies/` del
   proyecto no va a git).
4. En `config.local.yaml`: `cookies: rotate` (todas las peticiones con cuenta, por turnos; en esta IP todas la
   necesitan) y repite `python main.py --probar-youtube`.

Con `cookies: fallback` (el de por defecto) también funciona: cada petición que recibe el control «no eres un bot» se
repite con una cuenta, pero gasta una petición sin cuenta antes de cada una.

## 3e. YouTube por la conexión de casa (sin cuentas)

Si YouTube bloquea la IP del servidor, la alternativa a las cookies: el servidor descarga de YouTube **a través de tu
PC de casa**, donde YouTube no pide cuenta. Todo lo demás (IA, Whisper, CLIP, render) sigue en el servidor. El PC
solo pasa bytes: casi no usa CPU y puedes seguir usándolo. Va por **Tailscale** (red privada gratuita entre tus
equipos): el proxy no queda abierto a internet y solo deja pasar direcciones de YouTube.

1. **Tailscale en los dos:** en el PC, instálalo desde tailscale.com/download e inicia sesión. En el servidor:
   `curl -fsSL https://tailscale.com/install.sh | sh && tailscale up` (abre el enlace que sale y entra con la misma
   cuenta).
2. **En el PC** (tras `git pull`): doble clic en `scripts\casa\proxy-youtube.bat`. Si Windows pregunta, permite el
   acceso en redes privadas. La ventana dice la línea para el servidor (`http://100.x.y.z:8899`). Déjala abierta.
3. **En el servidor**, en `config.local.yaml`, dentro de `sourcing: youtube:` añade `proxy: http://100.x.y.z:8899`
   y prueba: `python main.py --probar-youtube` (sale «por la conexión de casa (proxy)»).
4. Que arranque solo: `Win+R` → `shell:startup` → crea ahí un acceso directo a `proxy-youtube.bat`, y que el PC no
   se suspenda (LOCAL.md, «Que el PC no se duerma»).

**Varios proxies (más rápido):** cada equipo con **otra conexión a internet** propia y autorizada es otra IP: el
servidor reparte las peticiones entre todos, cada uno con su ritmo (`min_interval`) y sus `concurrency` descargas a la
vez, nunca más aunque otro esté parado. El que no responde (apagado, sin Tailscale) descansa unos minutos
(`proxy_rest_minutes: 10`). Al que YouTube pide «no eres un bot» entra en **cuarentena** (`bot_quarantine_minutes:
120`, guardada en disco para todos los procesos): no sale nada por él, y lo que se le negó **no** se pide por otro
proxy ni con una cuenta. Con todos en cuarentena se para todo YouTube (la cola se pausa y la prueba horaria no sale
hasta que acaba). Dos equipos en el mismo router son la misma IP: solo sirven de recambio, no van más rápido.

**Si ningún proxy responde** la etapa se para y el vídeo espera 15 minutos (ProxyDown): nunca se apunta como «este
plano no tiene nada». Un `candidates/<plano>.json` o `scores/<plano>.json` escrito durante una caída (sus notas dicen
«no responde») no cuenta como hecho y se rehace solo en la siguiente pasada (gym6.0, 7/11: 257 planos «difíciles»
con 0 vídeos válidos eran seis extracciones sin respuesta cada uno, guardados como definitivos).

**Regla:** una red que no es tuya (la del trabajo) solo con permiso explícito de quien la gestiona, y nunca para
saltarse un bloqueo de otra conexión. Si no lo tienes, quita ese proxy de `proxies` en `config.local.yaml`.

1. En el portátil: Python (python.org, «Add python.exe to PATH») y Tailscale con la misma cuenta; copia la carpeta
   `scripts\casa` (o el repo entero) y abre `instalar-proxy.bat` con botón derecho → *Ejecutar como administrador*:
   arranca solo al iniciar sesión (y se reinicia si se cae), enchufado no se suspende ni al cerrar la tapa, y el
   firewall deja entrar al 8899 solo desde Tailscale. Que Windows inicie sesión solo (o no lo apagues) para 24/7.
2. En el servidor, `config.local.yaml`:

       sourcing:
         youtube:
           proxies:
             - http://100.115.158.70:8899   # PC de casa
             - http://100.x.y.z:8899        # portátil

   (`proxy:` de antes también vale y se suma a la lista; `YOUTUBE_PROXY` en el entorno, separados por comas, manda
   sobre los dos). Comprueba cada uno: `curl -x http://100.x.y.z:8899 -sI https://www.youtube.com | head -1`.
   `python main.py --youtube-stats` añade la tabla «Por proxy».

Con proxy de casa no se usa PO Token (YouTube ve la IP de casa, que no lo necesita). Gasta de tu conexión ~1-2 GB por
vídeo (baja de YouTube y sube al servidor). Si el PC está apagado, la cola no arranca y te avisa por Telegram.

## 3f. Proxy residencial de pago (Rainproxy)

Un proxy residencial comercial se configura igual (`proxy:` o `YOUTUBE_PROXY`), con el usuario y la clave en la URL:
`http://USUARIO:CLAVE@resi-bridge-eu.rainproxy.io:1111`. Siempre en `config.local.yaml` o en el entorno, nunca en git;
en los registros sale enmascarado (`//****@`). El programa lo reconoce por el usuario y cambia estas reglas:

- **Sesión fija por vídeo.** El proveedor cambia de IP en cada conexión salvo que el usuario lleve
  `-time-30-session-<id>`; el programa añade ese sufijo con un id por vídeo (`cache/videos/<id>/.sesion.json`,
  compartido por etapas y procesos), así que metadatos, miniaturas, subtítulos y tramos de un vídeo salen por la
  misma IP durante 30 min (`proxy_session_minutes`). Sin esto, yt-dlp extraía por una IP y ffmpeg bajaba cada
  segmento HLS por otra: 403 tras 403 (91.000 conexiones con un 1 % de éxito en una semana).
- **Una sola extracción por vídeo y sesión.** Los metadatos salen ya por la sesión del vídeo y el info dict guardado
  (`ytdlp-info.json`) sirve a todos sus tramos mientras la sesión viva y las URLs no caduquen en menos de
  `info_expiry_margin_minutes` (15). `metadata_proxy` solo se usa con proxies de casa.
- **«No eres un bot» o 429** rotan la sesión del vídeo (`proxy_session_rotations`: 2) en vez de poner el proxy en
  cuarentena dos horas; agotadas, el vídeo se descarta como antes (con
  hasta 2 IPs más si ninguna había contestado a otro vídeo). La IP que contesta la usan hasta `proxy_session_videos` (5)
  vídeos; la que rechaza, ninguno más. La cuarentena queda para los proxies de casa.
- **PO Token activo** (el plugin bgutil pasa el proxy con su sesión al servidor local, sin proxy, y el token se hace
  para esa IP). Los clientes de yt-dlp son los de `player_client`; `player_client_residential` permite reducirlos,
  pero `web_safari` solo no sirve: el 05/11 todas las extracciones fallaron «Requested format is not available».
- **Nada local por el proxy:** ffmpeg/ffprobe sobre archivos del disco corren sin variables de proxy; las miniaturas
  del storyboard (i.ytimg.com) van directas y solo por el proxy si eso falla.
- **Tramos a 720p/30 fps** (`max_height`, `max_fps`) y biblioteca por (vídeo, rango, resolución): un tramo ya bajado
  por otro vídeo, o uno más rico que cubra esos segundos, no vuelve a pasar por el proxy.
- **Los tramos HLS los baja el programa**, no ffmpeg: Rainproxy responde al `CONNECT` con `407` y `proxy-authenticate:
  basic` en minúsculas, que ffmpeg no entiende (todos los «ffmpeg exited with code 8»). Se piden solo los segmentos del
  tramo por la sesión del vídeo y ffmpeg corta en local. Un vídeo sin HLS solo se baja entero si dura menos de
  `whole_max_minutes_residential` (10) y pesa menos de `whole_max_mb_residential` (80 MB): por encima, el plano pasa
  al siguiente candidato (en casa siguen `whole_max_minutes` 30 / `whole_max_mb` 600).
  Un candidato así se descarta ya en la búsqueda (su extracción lleva `hls` y `wholeMb`): no se analiza ni se baja
  entero para puntuarlo. Un vídeo «not available in your country» se descarta a la primera (motivo «geo»).
  Ese veredicto se recuerda (`cache/videos/.rechazados.json`, `refused_days`): ningún otro plano vuelve a pedir ese
  vídeo (la noche del 5/11 uno se rechazó 12 veces, con su extracción cada vez). Lo mismo con «Unavailable with a VPN
  or proxy»: se descarta a la primera. Un timeout por el proxy se reintenta una vez desde otra sesión, otra IP
  (`timeout_retries_residential`): la sesión pegajosa habría mantenido la IP lenta 28 minutos.
- **Medición:** cada fila de `youtube_downloads.jsonl` lleva sesión y `proxy_bytes`; `python main.py --youtube-stats`
  añade la tabla «Proxy» (éxito %, 403/bot/429/timeout, conexiones, GB, GB por vídeo terminado y coste a
  `proxy_usd_per_gb`, 0.62 $/GB por defecto). Metas: ≥ 90 % de éxito y GB por vídeo terminado a la mitad.
  También «Dónde van los GB del proxy» (por tipo de petición) y, con `--youtube-stats 1` o menos días, «Por horas»
  (peticiones, fallos, bot/429, tramos y MB de cada hora, con los vídeos en marcha). Un tramo HLS bajado por el
  programa se cuenta una vez (en su petición), no otra vez como tamaño del archivo.
- **Tope diario de GB** (`budget.proxy_gb_per_day`, también en Ajustes): sumados los `proxy_bytes` del día (UTC) de todos
  los vídeos, al llegar al tope los vídeos que necesitan YouTube esperan a mañana (como la cuota de la API) y los
  doblajes y simulaciones siguen. Un bloque de 250 GB a 3 GB/día son 83 días seguros. El Inicio muestra «proxy X GB
  de Y hoy» en «Gasto de hoy».
- **El JavaScript del reproductor se baja una vez por versión** (`cache/player_js/`): yt-dlp solo lo guarda dentro de
  un `YoutubeDL`, y aquí cada extracción es uno nuevo (287 MB del mismo fichero en una mañana, el 21 % del proxy).
  Una extracción son ~2,9 MB: la página del vídeo (~1,2 MB), el JS (~0,7 MB) y la API del reproductor.

El análisis, por el proxy residencial, ya no baja el vídeo entero a 360p cuando mira 3 o más tramos de él (`prefetch_whole_residential: false`): si el vídeo tiene HLS, cada tramo llega por HLS (la misma 360p). En gimnasia2 el vídeo entero era 1,7 de los 2,8 GB del proxy. Sin HLS sigue bajándose entero, como antes.

## 3g. Estudio compartido (otra persona con sus canales)

En el estudio → Ajustes → «Personas que comparten el estudio»: un nombre, una contraseña (8 o más, distinta de
la tuya) y sus canales. Entra con esa contraseña en la misma dirección del estudio y solo ve sus canales: sus
vídeos, crear vídeos en ellos, «Para subir», sus voces y «Mi gasto». Todo lo demás (Ajustes, servidor, radar,
biblioteca, tus canales) le responde 403 aunque escriba la URL. Un canal es de una sola persona; los que no son
de nadie son tuyos. Cambiar su contraseña cierra sus sesiones; «Quitar» le deja sin entrada (sus vídeos se quedan).
Solo se guarda un PBKDF2 con sal de cada contraseña, en `out/_usuarios.json`.

Lo que tiene la otra persona: Inicio, Nuevo vídeo y nuevo canal (queda suyo), Para subir, Todos los vídeos,
Guiones, Calendario y Tablero de ideas de sus canales, Radar (sus competidores y noticias), Mi canal, Estadísticas,
Mi gasto, Voces y «Mi cuenta» (Telegram, contraseña, cerrar sesión). Los avisos de sus vídeos van a su Telegram
cuando lo conecta (un enlace al bot); hasta entonces, al tuyo. Cada uno tiene sus topes al día (API y GB de proxy):
los tuyos en Ajustes, los suyos en Ajustes → Personas. La cola alterna un vídeo de cada persona, empezando por quien
menos servidor ha usado hoy.

Factura: Ajustes → «Coste del servidor al mes», y en «Gasto» la tabla «Factura por persona» de cada mes: API y voz
(por el día de cada llamada), proxy (los GB medidos de sus vídeos × `proxy_usd_per_gb`) y su parte del servidor,
a partes iguales entre tú y cada persona (42 y una persona: 21 cada uno), con un CSV por persona. La otra persona
ve la suya en «Mi gasto».

## 3h. Puerta antes del despliegue y opciones por probar (noviembre de 2026)

**Puerta.** El estudio, la cola y `--actualizar` ya no hacen `git pull` a ciegas: `pipeline/puerta.py` baja el commit
nuevo con `git fetch`, lo comprueba en una carpeta temporal (pyflakes + importar `main` y todo `pipeline/`) y solo
entonces hace `merge --ff-only`. Si falla, el servidor sigue con el código anterior, llega un Telegram y el commit
queda en `out/_puerta.json` (no se vuelve a comprobar hasta que llegue otro). A mano: `python -m pipeline.puerta`.

**Apagadas, a la espera de probarlas aquí** (en `config.local.yaml`, bajo `sourcing: youtube:` salvo que se diga):

| Opción | Qué hace | Cómo compararla |
|---|---|---|
| `byte_ranges: true` | sin HLS, solo los bytes del tramo (índice `sidx` del mp4) en vez del vídeo entero o el descarte | `--youtube-stats`: «download (rango)», GB por vídeo terminado; `diagnostico.md` → «Material descartado» (sin HLS) |
| `pace_per_session: true` | ritmo y concurrencia por sesión (IP) del proxy residencial, con `proxy_connections_max` | `--youtube-stats 2` antes/después: % fallidas, bot, 429 por hora, esperas |
| `player_skip: [configs]` | quita la portada que yt-dlp baja para `web_safari` (≈0,9 MB por extracción) | primero `python -m pipeline.sonda_ytcfg`: solo si dice «se puede encender» |
| `api_overflow: mixto` | sin cuota de la API, busca por yt-dlp con tope (`overflow_searches_per_hour`, 60) en vez de esperar | vídeos en «espera cuota» y «bot» en `--youtube-stats` |
| `analysis: hd_windows_top: 1` | la mejor ventana de cada plano se baja ya en HD | `--youtube-stats` (archivo a360 + archivo hd) y `--tiempos` (analysis + ingest) |
| `analysis: chapter_windows: true` | una ventana donde un capítulo del vídeo fuente nombra el momento | «De dónde salió cada plano» |
| `judge: frames_per_candidate / tile_width / model_hook` | hojas del juez más ricas, modelo fuerte en el gancho | `python -m pipeline.rejuzgar <vídeo> <modelo>` y gasto del juez |
| `fallback: judge_pexels / judge_filler: true` | el stock de Pexels y el relleno del protagonista pasan por el juez | «De dónde salió cada plano» (relleno sin juzgar) |
| `queue: release_red_turn: true` | el turno de red se presta a otro vídeo mientras la búsqueda solo calcula CLIP en local | `--youtube-stats 1` una noche con y otra sin: bot y 429 por hora, % fallidas |
| `hls_format_test: false` | yt-dlp no prueba por la red los formatos HLS de vídeos subidos hace ≤ 2 días antes de elegir | `diag_hls 1`: «Ningún formato HLS encaja», vídeos «por probar» |

Sin red, con lo que ya hay en el servidor: `python -m pipeline.diag_hls 7` dice por qué los tramos no van por HLS.

**Antes de cada ronda de la cola** (desde el 20-11-2026) se descarga lo que una etapa bajaría a mitad de la noche:
paquetes de Node que falten, el navegador de Remotion y los modelos de caras, cada uno con límite de tiempo. Si algo
no se puede bajar sale como «Aviso antes de la cola» en el registro del servicio.

**Servicio (desde el 19-11-2026):** `scripts/vps/install-service.sh` lleva `KillMode=mixed` y
`TimeoutStopSec=120`: al parar o reiniciar, el vigilante cierra bien cada proceso de vídeo. En un servidor instalado
antes hay que volver a ejecutarlo una vez (`bash scripts/vps/install-service.sh`). El perro guardián
(`queue.stage_minutes`, `queue.silent_minutes`) corta un vídeo colgado y lo deja para reintentar.

**El tope de un clip de terceros** era 5 s fijos (`MAX_THIRD_PARTY_SECONDS`), la protección frente a reclamaciones de
Content ID. Desde el 21-11 el dueño trabaja como la competencia y asume ese riesgo: el tope es
`content.max_third_party_seconds`, por canal y por vídeo (`pipeline/tope.py`): 12 s en general (`config.yaml`) y 60 s en
`leonida-echt`; los clips propios no tienen tope y los pasajes con sonido original siguen `quotes.max_seconds`. Cambiarlo
no rehace vídeos a medias (`SPEED_KEYS`): lo que ya está cortado con 5 s sigue así. Si un canal empieza a recibir
reclamaciones, bájalo solo en su perfil (`canales/<canal>.yaml` → `content: {max_third_party_seconds: 5}`). La pestaña
«Fuentes» de cada vídeo dice cuántos segundos seguidos se ven de cada fuente, para relacionar una reclamación con lo
que la causó. QA bloquea el render si un clip pasa del tope de su canal.

## 4. Métricas (lo que decide)

Cada petición a YouTube queda en `work/<vídeo>/youtube_downloads.jsonl` (qué se pidió, si fue bien, el error —403,
«no eres un bot», 429, necesita cuenta—, intentos, con o sin cuenta, clientes, PO Token, segundos, MB y MB/s). Cada
`diagnostico.md` trae el resumen («YouTube: cómo respondió») y un aviso si más del 5 % son 403 o bloqueos. Para la
semana entera:

```bash
python main.py --youtube-stats 7         # → out/_youtube_stats.md, total y por vídeo
```

Tras una o dos semanas: si los fallidos se quedan en un pequeño porcentaje y sin bloqueos, la VPS sirve. Si aparecen
muchos 403 / «no eres un bot», la IP o la configuración no aguantan este volumen: antes de pagar nada más, prueba
`cookies: fallback` frente a `never`, y comprueba el PO Token. No hace falta rotar cuentas ni proxies para empezar.

## 4b. Disco y recursos

- Cada `diagnostico.md` trae, por etapa, el tiempo, la **RAM máxima** y la **CPU máxima / media** de la máquina: así
  ves si Remotion (render), Whisper (align) o CLIP (analysis) se comen los 16 GB. Si la RAM roza el total, baja
  `render.concurrency` en `config.local.yaml`; si la CPU media es baja, súbelo.
- `cleanup: {after_video: true, cache_days: 14}` (ya en el `config.local.yaml` de la VPS): al terminar un vídeo se
  borran sus temporales pesados (~3 GB: render, clips, proxies del editor) y se quedan el vídeo, los planes, los logs y
  el diagnóstico; las descargas de `cache/` sin usar en 14 días también se borran antes de cada cola. Para rehacer un
  vídeo ya limpiado, vuelve a descargar lo que necesite.

**Vídeos ya subidos a YouTube** (`cleanup.published_days: 7`, `min_free_gb: 30`): un vídeo marcado como subido
pierde a los 7 días su vídeo final, las previas, los Shorts y sus clips de trabajo (~2-4 GB), y conserva títulos,
miniaturas, diagnóstico, registro y las imágenes de «Errores». Se marca solo si el título aparece en tu canal (tu canal
en el estudio → Ajustes; se mira cada pocas horas) o a mano en el estudio → el vídeo → «Ya está subido a YouTube». Si
quedan menos de 30 GB libres se borran antes (los subidos más antiguos primero) y, si aun así falta, te avisa por
Telegram. Un vídeo limpiado no se vuelve a hacer.

**Vídeos hechos que nadie sube** (`cleanup.unpublished_days: 14`, sin poner = nunca): un vídeo con su vídeo
final hecho hace más de 14 días y sin marcar como subido pierde los mismos archivos (el vídeo final incluido) y
conserva guion, planes, diagnóstico y registro. Un vídeo a medias (sin vídeo final) no se toca nunca.

## 5. Avisos

- Un PO Token **no garantiza** que YouTube no bloquee; solo hace las peticiones como YouTube espera de ese cliente.
- Usar una cuenta con yt-dlp puede acabar en bloqueo temporal o permanente de esa cuenta: por eso aquí es solo de
  reserva.
- Las condiciones de YouTube restringen descargar y reutilizar contenido sin permiso; el riesgo de reclamaciones de
  usar clips de terceros es el mismo en casa o en un servidor (ver el aviso por canal en el informe de QA).

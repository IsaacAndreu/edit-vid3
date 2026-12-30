# Progreso: fiabilidad, puntería y velocidad del pipeline

Plan: el prompt «fiabilidad, puntería y velocidad del pipeline de vídeos» (noviembre de 2026). Estados:
**hecho** (con su test), **descartado** (por qué), **apagado: probar en el servidor** (con el comando y qué mirar),
**pendiente**.

Suite antes de empezar (18-11-2026): 922 verdes, 1 fallo previo
(`tests/test_analysis.py::FineTests::test_best_span_inside_one_scene_in_source_seconds`: al doble de detectores le
faltaba `text_edges`; arreglado en el primer commit, era del test, no del código).

## Bloque 1 · Fase 0 (red de seguridad)

| Punto | Estado | Test |
|---|---|---|
| 0.1 pyflakes obligatorio | hecho: `pyflakes` en `requirements.txt` (lo usa la puerta), `pytest`+`pyflakes` en `requirements-dev.txt`, `pytest.ini`, el test ya no se salta | `tests/test_no_undefined_names.py` |
| 0.2 importación de todo | hecho: dentro de la comprobación rápida (`python -m pipeline.puerta`) | `tests/test_puerta.py::test_the_real_code_passes_the_quick_check` |
| 0.2 extremo a extremo con las `STAGES` reales | hecho: 5 escenarios (acepta, rechaza, descargas, sin material, mínimo) + 9 casos de `apertura.run_request`; ramas cubiertas: apertura 89 %, coldopen 81 %, fallback 74 %, shorts 85 %. Encontró el fallo de `protagonist-photo`. **Tarda ~5 min** (ffmpeg real a 1080p): la CI lo lleva; para ir rápido en local, `--deselect tests/test_e2e_stages.py` | `tests/test_e2e_stages.py` |
| 0.3 CI | hecho: `.github/workflows/tests.yml` (typecheck, comprobación rápida, pytest) | — |
| 0.3 puerta antes del despliegue | hecho: `pipeline/puerta.py`; el estudio, la cola (`_git_update`) y `--actualizar` hacen `git fetch`, comprueban el commit nuevo en una carpeta temporal (pyflakes + importar) y solo entonces `merge --ff-only`. Si falla: se quedan con el código anterior, Telegram, y el commit malo queda en `out/_puerta.json` | `tests/test_puerta.py` |
| 0.4 medir de verdad | hecho: el marcador guarda `waitSeconds`, `failedAttempts`, `failedSeconds`; cada intento fallido va a `.stages/<etapa>.fallos.jsonl`; `current.json` dice `waiting` mientras espera turno; `out/_cola/<slug>.log` en modo añadir; `--tiempos` separa trabajo, espera e intentos fallidos y muestra el trabajo perdido en vídeos sin terminar | `tests/test_tiempos_esperas.py` |

En el servidor: `python main.py --tiempos 7` tras unos días con el código nuevo (las columnas de espera e intentos
fallidos solo tienen datos de los marcadores escritos desde ahora).

## Bloque 2 · Fase 1, puntos 1-3

| Punto | Estado | Test |
|---|---|---|
| 1.1 tramos que no envenenan la caché | hecho: `pipeline/fileio.py`; todo se escribe a `.part<pid>-<hilo>-<nombre>`, se valida con ffprobe y se renombra; los tramos antiguos sin sidecar se validan una vez; descargas enteras con nombre por proceso y `flock` por vídeo; limpieza de huérfanos al arrancar | `tests/test_fileio.py` |
| 1.2 estado compartido entre procesos | hecho: rechazos, `.bots`, cuarentena, vuelta de cookies, `ytdlp-info.json`, player JS y sesiones del proxy con `flock` + escritura atómica; rechazos recargados por mtime; JSON roto apartado como `.corrupto-<fecha>` | `tests/test_fileio.py` |
| 1.3 plazos en todo | hecho: ffprobe/ffmpeg de ingest y archive, clientes de OpenAI, DuckDuckGo; descargas enteras con `throttledratelimit`, `fragment_retries` y plazo total proporcional al tamaño | `tests/test_fileio.py::test_whole_downloads_carry_a_deadline_and_crawl_detection` |

## Bloque 3 · «Lo que dicen estos datos» 1-10

| Punto | Estado | Test |
|---|---|---|
| 1 errores de programación tardíos | puerta + CI (bloque 1) + prueba de extremo a extremo | `tests/test_e2e_stages.py` |
| 1 planner con JSON inválido | hecho: `llm.parse_json_reply` repara bloque ```json, texto alrededor, saltos de línea crudos y coma final; el bucle del esquema toma un JSON inválido como un intento más | `tests/test_llm_json.py` |
| 1 «no hay transcriptor» con la clave puesta | hecho: causa encontrada, `atlas_guion.make_in_queue` (la vía de la cola) no pasaba transcriptor; solo `--atlas-guion` lo hacía | `tests/test_atlas_guion.py::test_the_queue_passes_a_transcriber_when_the_key_exists` |
| 1 «2 validation errors for Timeline» en doblajes | hecho, **causa probable** (sin el log del servidor): con una voz más corta, paneles y rótulos del final quedaban con duración negativa, y el último clip de terceros podía pasar de 5 s. Confirmar con el log del doblaje si vuelve a pasar | `tests/test_dub.py::test_retime_output_always_validates_as_a_timeline` |
| 2 «otros» con causa | hecho: toda fila fallida lleva `detail` y `cause` (`error_cause`); `--youtube-stats` muestra causas, también de filas antiguas; los vídeos ya descartados lanzan `Refused` y no escriben fila; túnel sin código = transitorio, otra sesión | `tests/test_error_causes.py` |
| 3 por qué no HLS | instrumentado: cada tramo lleva `route` y `notHls`. **Pendiente de un dato del servidor**: `python -m pipeline.diag_hls 7` (sin red; escribe `out/_diag_hls.md`) dice si las extracciones en caché traen m3u8 y si la selección de yt-dlp las encuentra; y tras unos días con el código nuevo, la línea «Por qué no fue HLS» | `tests/test_hls_route.py` |
| 3 tramos por rango de bytes | **apagado, probar en el servidor**: `sourcing.youtube.byte_ranges: true` en `config.local.yaml` y un vídeo; mirar en `--youtube-stats` «download (rango)», GB por vídeo terminado y «Material descartado»/notas «sin HLS» (deberían bajar) | `tests/test_byte_ranges.py` |
| 4 ritmo por sesión | **apagado, probar en el servidor**: `pace_per_session: true` (con `session_min_interval: 2.0`, `session_concurrency: 1`, `proxy_connections_max: 6`); comparar con `python main.py --youtube-stats 2` antes/después: % de fallidas, bot y 429 por hora, esperas. Ojo: `requests_per_hour` (presupuesto horario) sigue mandando | `tests/test_session_pace.py` |
| 5 429 de `get` | hecho: eran los subtítulos (timedtext): ritmo propio (`captions_min_interval` 3 s) y caché negativa (`captions.fallo.json`, 30 min tras 429) | `tests/test_captions_negative.py` |
| 6 metadatos | `youtube.com/` = la portada que yt-dlp baja para la configuración de `web_safari` en cada extracción. **Apagado, sonda**: `python -m pipeline.sonda_ytcfg` y, si dice «se puede encender», `player_skip: [configs]`. El filtrado con la API ya existía (`passes_search_filters`, `unplayable`). Bajar candidatos por plano: pendiente de los datos del bloque 4 | `tests/test_player_skip.py` |
| 7 análisis en HD | **apagado**: `analysis.hd_windows_top: 1`; comparar `--youtube-stats` (archivo a360 + archivo hd: MB y minutos) y la duración de analysis + ingest en `--tiempos` | `tests/test_analysis_adaptive.py::test_hd_windows_top_brings_the_best_windows_in_hd` |
| 8 vídeos «no disponibles» | hecho: `no-disponible` en `.rechazados.json`, ninguna etapa lo vuelve a pedir; una petición sin HLS de un vídeo no se reintenta en el mismo proceso | `tests/test_gone_videos.py` |
| 9 aviso de proxy de pago | hecho: `proxy_down_text`; las notas siguen sin contar como definitivas, ahora también «no pudo abrir el túnel» | `tests/test_proxy_down_text.py` |
| 10 render | pendiente (fase 4, después de los bloques 1-4) | — |

También entró aquí la fase 1.6 (esperas sin hueco cogido), porque tocaba el mismo bloque de `_call`.

## Bloque 4 · «Que el clip sea de lo que se está contando» 1-9 y «Contenido sin topes fijos»

| Punto | Estado | Test |
|---|---|---|
| 1 `protagonist-photo` | hecho (también lo encontró la prueba e2e) | `tests/test_fallback_methods.py` |
| 2 medir antes de tocar | hecho: `Selection.judgeRank/pickedBy/thumbnailsOnly/alternatives`, `FallbackItem.judged`; el manifiesto ya no deja `decidedBy` nulo (`heredado:<plano>` u `otro:<carpeta>`); tabla «De dónde salió cada plano» en `diagnostico.md` y por canal en `--informe-analisis` | `tests/test_origen.py` |
| 3 búsqueda | hecho: con API, suceso + la búsqueda más concreta (la del momento primero); 30 resultados por búsqueda de la API (mismo coste); orden por nombre completo, suceso y año en título/descripción. **Apagado**: `api_local_query` (+100 unidades/plano) | `tests/test_search_aim.py` |
| 4 momento dentro del vídeo | hecho: miniaturas una cada 6 s hasta 120 (solo CPU). **Apagado**: `analysis.chapter_windows` (una descarga más donde casa un capítulo). **Pendiente**: localizar por subtítulos en todos los planos con la narración traducida (necesita traducir la narración con el LLM y más peticiones de subtítulos: hay que decidir el coste) | `tests/test_analysis_adaptive.py` |
| 5 texto de CLIP | hecho: momento + intención visual, sin búsquedas ni nombres (`analysis.clip_queries: true` vuelve a lo de antes). **Probar en el servidor** otro modelo: `analysis.model`/`pretrained` en un canal y comparar «primera elección del juez» en `--informe-analisis` | `tests/test_judge.py` |
| 6 juez | hecho: miniaturas distintas; error de API → reintento y relleno (`judge.on_error`); continuación solo de segundos vistos (`continue_unseen`); hoja + contexto guardados; `python -m pipeline.rejuzgar <vídeo> <modelo>`. **Apagado**: `frames_per_candidate`, `tile_width`, `model_hook` | `tests/test_judge.py`, `tests/test_judge_sheets.py` |
| 7 relleno | hecho: primero las opciones que el juez ya aceptó (sin llamada). **Apagado**: `fallback.judge_pexels`, `fallback.judge_filler`. `rounds_rest` sigue en 1 hasta ver la tabla | `tests/test_fallback_methods.py` |
| 8 planner | hecho: instrucciones de búsqueda para cualquier tema, con ejemplos de seis tipos de canal; no rehace vídeos planificados | `tests/test_planner.py` |
| 9 cuota | hecho: `api_overflow: mixto` (apagado: el valor por defecto sigue «esperar»). La caché de búsquedas ya era global. **Pendiente**: `playlistItems` para canales de confianza; medir `scene_search` con `--comparar-escenas` | `tests/test_api_overflow.py` |
| Sin topes fijos | los topes de GB y los filtros ya se pueden poner por canal y por vídeo (capas de `RunContext.create`). Tabla «Material descartado» en `diagnostico.md`. **No hecho**: el límite de 5 s (`MAX_THIRD_PARTY_SECONDS`) sigue fijo: lo usan 29 sitios, incluidas las validaciones de `Timeline` y `Selection`, que no ven la configuración; hacerlo configurable exige pasar el límite por el esquema y es arriesgado para los vídeos a medias. Documentado en `docs/VPS.md` 3h | `tests/test_descartes.py` |

## Bloques 5-6 · resto de fase 1, fases 2-5

| Punto | Estado | Test |
|---|---|---|
| 1.4 segmentos HLS | hecho: 3 a la vez por la misma sesión (`hls_segment_workers`), 2 reintentos por segmento (`hls_segment_retries`), a disco en streaming, se conservan los ya bajados al renovar enlaces, y si la sesión cambió de IP se re-extrae antes de pedir | `tests/test_hls_local.py` |
| 1.6 esperas sin hueco cogido | hecho (bloque 3) | `tests/test_session_pace.py` |
| 2.1 vídeo a medias «terminado» | hecho: el render trabaja sobre `.video-final.render.mp4` y renombra tras el postflight; marca `out/<slug>/.haciendo` desde el render hasta la última etapa; `is_done` la exige ausente (los vídeos antiguos sin marca siguen hechos) | `tests/test_done_only_when_finished.py` |
| 2.2 cortacircuitos | hecho: en los dos modos de cola; bug = tipo + archivo:línea; `queue.breaker_same_stage` (3) fallos seguidos en una etapa; en paralelo «sin saldo / clave muerta» (salida 77) y «tope de gasto» (78) paran los arranques | `tests/test_cortacircuitos.py` |
| 1.5 reintentos pasajeros en casa/directo | hecho: 2 reintentos con espera aleatoria (`transient_retries`), nunca ante bot/429; `_calm_down` conectado al primer 429; `rate_retries` (muerto) fuera | `tests/test_transient_retries.py` |
| 1.7 except silenciosos | hecho: dejan una línea en el registro (youtube.py, análisis, citas); los subtítulos ya tenían caché negativa | — |
| 1.8 imágenes y APIs | hecho: un ritmo por host (`HostPacers`; Wikimedia 1 s, el resto 0,25 s, en paralelo), sin cerrojo global; `download_file` y `fetch_image` reintentan; Serper reintenta; la API de YouTube reintenta y devuelve la cuota | `tests/test_images_and_api_retries.py` |
| 1.9 yt-dlp con vuelta atrás | hecho: sonda tras cada versión nueva, vuelta a la anterior si la nueva falla y la vieja no, versión mala recordada (`out/_ytdlp.json`); `youtube_update_probe: false` la apaga | `tests/test_ytupdate.py` |
| 1.10 ruta antigua | hecho: `fetch_media.py` retirado (nadie lo importaba); `third_party_media`, `candidate_analyzer` y `clients/youtube_client` marcados obsoletos | — |
| 2.3 perro guardián | hecho: corta la etapa que pasa de `queue.stage_minutes` (360) + 20 min por minuto de vídeo, o el proceso que lleva `queue.silent_minutes` (180) sin escribir con una etapa en marcha; plazos en `render._run`, el bundle y el render de Remotion | `tests/test_guardian.py` |
| 2.4 estado y reinicio | hecho: `out/_vigilar.json` tras cada vídeo; la cola en paralelo mira el código nuevo cada 2 min; al parar se cierran los procesos de vídeo; `install-service.sh` con `KillMode=mixed` y `TimeoutStopSec=120` (**hay que volver a ejecutarlo en el servidor**) | `tests/test_guardian.py` |
| 2.5 preflight | hecho: `pipeline/preflight.py` (importación, config, herramientas, Remotion; avisos de perfiles rotos, voz, navegador, proxies) y comprobación por vídeo antes de la primera etapa de pago | `tests/test_preflight_checks.py` |
| 2.6 topes de gasto | hecho: `budget.guard` antes de cada hoja del juez y cada plano del relleno, con el gasto de este intento. **Propuesta de valores** (no cambiados): `budget.daily_usd: 15`, `budget.proxy_gb_per_day: 25` (≈3 vídeos de metraje con los 8,6 GB por vídeo terminado de la semana), `per_video_usd` sigue en 1,5 | `tests/test_budget_guard.py` |

## Fases 3-5 · el motor (19-11-2026)

| Punto | Estado | Test |
|---|---|---|
| 3.1 doble codificación | en parte: las ventanas a360 ya no van a crf 16 (crf 26, ultrafast). **No hecho**: unir los segmentos HD sin recodificar y dejar el corte a `normalise_video` (cambia los píxeles de los clips finales: hay que medir SSIM con material real) | `tests/test_hls_route.py` |
| 3.2 re-extracciones | hecho (parte segura): `info.json` ya no se borra cuando solo caducan los enlaces; se reescribe al volver a extraer (si la extracción falla, sigue ahí, y un vídeo rechazado una vez por «bot» no pasa a darse por perdido), y un plano que esperaba el turno de ese vídeo mientras otro lo re-extraía usa esos enlaces nuevos en vez de extraer otra vez. **No hecho**: bajar el HD de los finalistas mientras vive la sesión del análisis (cambia los bytes pedidos: iría apagado) | `tests/test_single_extraction.py` |
| 3.3 rasgos por ventana en el análisis | pendiente (CPU; el análisis espera sobre todo a las descargas) | — |
| 3.4 detalles y búsquedas en paralelo | descartado: no se puede garantizar el mismo número de peticiones (el bucle para al tener 3 vídeos válidos) | — |
| 3.5 ingest `-ss` antes de `-i` | pendiente (los tramos HD ya empiezan casi en el segundo pedido: poco que ganar) | — |
| 3.6 sonda de recursos directos | hecho: `python -m pipeline.sonda_directo [vídeo]` → `out/_sonda_directo.md`. **Lánzala en el servidor** | `tests/test_sonda_directo.py` |
| 3.7 soltar el turno `red` | hecho, apagado: `queue.release_red_turn` presta el turno de red durante el precálculo CLIP del final de la búsqueda y lo recupera antes de seguir. **No hecho** en ingest: allí las descargas y los cortes locales van mezclados en los mismos hilos. Comparar: `--youtube-stats 1` una noche con y otra sin (bot/429 por hora) | `tests/test_locks.py` |
| 4.1 empaquetar Remotion una vez | hecho: paquete por firma del código en `cache/render/bundles/`, carpeta propia por trabajo (pueden solaparse), `_remotion_sig` memorizado. Comprobado: PNG idéntico byte a byte, 2,1 s frente a 4,7 s por llamada | `tests/test_render_bundle.py` |
| 4.2 ffmpeg sin esperar a Remotion | hecho: la pasada condensada en segundo plano; mismas órdenes, otro orden | `tests/test_e2e_stages.py`, `tests/test_render.py` |
| 4.3 pasada condensada por tramos | pendiente | — |
| 4.4 claves de caché más estrechas | en parte: las huellas de etapa solo releen los bytes cuando cambia el nombre, tamaño, fecha o inodo de una entrada (`.stages/huellas.cache`); el valor es el mismo, los marcadores siguen valiendo. **No hecho**: limitar la huella de render a los archivos de `remotion/` que usa cada composición (riesgo de no rehacer lo que sí cambió) | `tests/test_runner.py` |
| 4.5 subtítulos con el codificador del render | hecho (paso seguro): NVENC si el render lo usa; sin gráfica, los mismos argumentos. **No hecho**: meterlos en el grafo de cada segmento | — |
| 4.6 comprobaciones en una pasada | en parte: la mezcla de audio se hace una vez (la pasada de medida la guarda en float 32 y la segunda solo aplica la ganancia; idéntica byte a byte). **No hecho**: juntar doctor/ritmo/simulación en una decodificación | `tests/test_render.py` |
| 4.7 Shorts | hecho: `shorts.parallel` (2) a la vez, carpeta temporal por Short, paquete compartido. **No hecho**: intermedio ultrafast/crf 12 (cambia píxeles) | `tests/test_shorts_native.py` |
| 4.8 doblajes con caché global | pendiente | — |
| 4.9 Atlas/MapStory `useMemo` | pendiente (necesita el bucle visual de `CLAUDE.md` contra `referencias/atlas/frames/`) | — |
| 4.10 nada de red en el render | hecho: `preflight.prepare_assets` baja antes de cada ronda los paquetes de Node que falten, el navegador de Remotion y los modelos de caras, con límite de tiempo; `npm install` en el render (último recurso) ya no puede colgarse | `tests/test_preflight_checks.py` |
| 5.1 people en paralelo | **descartado**: su plan B usa los clips HD que baja ingest; adelantarlo cambiaría el resultado | — |
| 5.2 factcheck en paralelo | hecho: al lado de align y planner, esperado antes de la primera etapa de pago (`speed.parallel_stages`) | `tests/test_parallel_stages.py` |
| 5.3 package a la vez que el render | hecho (la parte que no necesita el vídeo): package usa el vídeo terminado (fotogramas de las miniaturas de los vídeos dibujados, vista previa, el aviso con los Shorts), así que sigue tras render y shorts; lo que pide fuera, la llamada al LLM de títulos y las imágenes conceptuales, se lanza al empezar el render con las mismas palabras y package lo encuentra en caché. Mismo resultado | `tests/test_parallel_stages.py` |
| 5.4 voces en paralelo | hecho: hasta `parallel` trozos a la vez (voices.json por voz, 3 por defecto), unidos en el orden del guion; los trozos se conservan en `.voz-trozos/` tras el éxito (un guion corregido en un párrafo paga solo ese párrafo; para otra toma del mismo texto, borrar también `.voz-trozos/`) | `tests/test_tts.py` |
| 5.5 align con su propio hueco | hecho: turno «align» propio (`queue.slots.align`, 1) y `align.cpu_threads` (mitad de los núcleos por defecto; clave de velocidad). **No hecho**: el filtro VAD (hay que comprobar con voces reales que la alineación da lo mismo) | `tests/test_locks.py` |

**Cómo medirlo en el servidor**: `python main.py --tiempos 7` antes y después (columna «render» y «Shorts»), y en el
registro de un render: «Remotion: N fotogramas en X s» y «ffmpeg: N segmentos en Y s» ahora se solapan.

## HLS con pistas separadas (19-11)

| Qué | Estado | Test |
|---|---|---|
| Clips con sonido por HLS | hecho: YouTube ya casi no da HLS con audio dentro (389 de 398 extracciones del servidor solo tenían vídeo 230/232/… y audio 233/234 aparte), así que todo clip con sonido se bajaba entero. Ahora, si no hay HLS mezclado, se bajan los segmentos de la pista de vídeo y los de la de audio (los mismos segundos) y un ffmpeg local los junta, cada uno desde su propio primer segmento. Audio solo: `wa[protocol^=m3u8]` si no hay mezclado | `tests/test_hls_local.py`, `tests/test_hls_ranges.py` (selección real de yt-dlp) |
| «Ningún formato HLS encaja» (594 en 360p, 255 en HD) | diagnóstico: `python -m pipeline.diag_hls 2` agrupa esas filas por vídeo y dice cuántos tienen HLS «por probar» (la prueba de formatos de yt-dlp) y si la selección sin red sí encuentra HLS | `tests/test_hls_route.py` |

**Cómo medirlo**: `python -m pipeline.diag_hls 1` al día siguiente: «Vía de cada tramo» con más `hls-local` y menos
`entero`; `python main.py --youtube-stats 1`: menos GB por descargas enteras.

## Estadísticas de fallos (19-11)

| Qué | Estado | Test |
|---|---|---|
| Fallos poco claros | `python main.py --youtube-stats 1` añade «De dónde salen los fallos poco claros»: para other, sin-texto, 429, bot y proxy-túnel, qué petición falló, en qué vídeo, a qué horas y los textos más repetidos | `tests/test_error_causes.py` |
| Filas «descartado» antiguas | ya no cuentan como peticiones ni errores del proxy | `tests/test_error_causes.py` |

## Motor: revisor automático (20-11)

| Qué | Estado | Test |
|---|---|---|
| Revisor, modo informe | hecho: `python -m pipeline.revisor <vídeo> [--telegram] [--modelo M] [--max-usd 1]`. Solo fallos objetivos: roto y repetido medidos (sin modelo); no tiene que ver, otra persona, dibujos/videojuego y marca de agua por un modelo de visión que ve dos fotogramas del momento exacto, la frase, su contexto y la foto del protagonista. Cada marca lleva su prueba y su seguridad. Escribe `out/<vídeo>/revisor/` (informe.md, revisor.json, hojas). No cambia nada | `tests/test_revisor.py` |
| Revisor: arreglos tras newgym3 | hecho: fotogramas del vídeo final si no puede leer el clip (los 5 «roto» de newgym3 eran eso), un plano ilegible ya no se da por roto (sale como «no revisado»), la foto del protagonista desde work/<vídeo>/people/, progreso en pantalla, y los huecos tapados con el clip de otro plano dicen cuál | `tests/test_revisor.py` |
| Revisor en la cola (cambia planos antes del render) | pendiente: newgym3 acertó en casi todo lo marcado; falta decidir el umbral de seguridad |  — |

## Motor: puntería (20-11, tras newgym3)

| Qué | Estado | Test |
|---|---|---|
| Mismos segundos de una fuente en varios planos | hecho: `fallback.same_stretch` en todas las vías del relleno y otra vez al reservar (varios hilos elegían el mismo tramo a la vez): newgym3 tenía 58-60 s de un entrenamiento en siete planos | `tests/test_fallback_methods.py` |
| Huecos tapados con clips de otra parte del vídeo | hecho: `fill_empty_shots` presta el clip más cercano dentro de `timeline.borrow_window_seconds` (40 s), no el más lejano; sin ninguno cerca, pizarra de palabras clave (newgym3: la boda en 0:58 con «seis títulos mundiales») | `tests/test_qash_style.py` |
| Informe para una segunda opinión | `prompts/motor-informe-para-fable.md` | — |

## Puntería · bloque 0: medir bien (plan `prompts/motor-punteria-prompt.md`, rama claude/quirky-johnson-6m1428)

| Punto | Estado | Test |
|---|---|---|
| 0.1 a quién culpa en los repetidos | hecho: el dueño de un clip es el plano que lo eligió (aunque salga después); los planos tapados en el montaje son «hueco tapado» (motivo propio); cada pareja de repetidos cuenta una vez y se culpa al lado más débil (préstamo < relleno < protagonista < juez < a mano) | `tests/test_revisor.py` |
| 0.2 «no tiene que ver» en planos de ambiente | hecho por instrucción al modelo: frase sin imagen posible + metraje de la persona del vídeo = válido, salvo que lo contradiga (la boda en una frase de competición). Con la etiqueta del bloque 1 se hará por plano | — (instrucción; se mide en la línea base) |
| 0.3 línea base | hecho: `.venv/bin/python -m pipeline.revisor newgym3 tedbundy guiadelmapa elcrimendepazos --base --max-usd 0.3` → `out/_revisor_base.md` (marcados por 100, por motivo, repetidos por parejas, no revisados) | `tests/test_revisor.py` |
| 0.4 el juez barato | herramienta lista: `.venv/bin/python -m pipeline.rejuzgar newgym3 gpt-5-mini s065,s074,s097,s127` → `out/newgym3/rejuzgar-gpt-5-mini.md`. Mirar si el modelo fuerte rechaza esas hojas (columna «Ahora» vacía) y su motivo. s074 vino del relleno: probablemente sin hoja del juez (lo dice el informe). **Lo lanza el usuario** | `tests/test_judge_sheets.py` |

## Puntería · bloque 1: planificar por ideas (`planner.ideas`, apagado)

| Punto | Estado | Test |
|---|---|---|
| 1.1 ideas con etiqueta | hecho: `pipeline/agrupar.py`, una pasada más del modelo tras el planner; literal / ambiente / rótulo, quién debe y quién no puede salir, época, línea de pantalla, datos rotulables (`Shot.idea`). La respuesta se comprueba (planos seguidos, sin cruzar capítulos, ≤ 14 s) y lo que falte se etiqueta por reglas | `tests/test_agrupar.py` |
| 1.2 una búsqueda por idea | hecho: la búsqueda por escenas usa las ideas como escenas y da a todos sus planos las mismas fuentes. **No hecho**: un solo análisis y una sola llamada al juez por idea (sigue siendo por plano: misma calidad, sin el ahorro de llamadas) | `tests/test_agrupar.py`, e2e «ideas» |
| 1.3 cortes de una idea de la misma fuente | hecho en parte: el vídeo maestro y la continuación del juez se agrupan por idea. **Choque con el tope de 5 s**: dos cortes CONTIGUOS de un vídeo son, a efectos de Content ID, un solo fragmento; la continuación ya limita la tanda seguida a 5 s y lo mantengo. Pasados 5 s, el siguiente plano de la idea toma otro tramo aceptado del mismo maestro (no contiguo) u otra fuente. Pedir el tramo con margen: pendiente | e2e «ideas» |
| 1.4 quién / época / línea / datos | hecho en el esquema y el prompt; el juez ya los lee (3.2); la línea de pantalla y los rótulos se usarán en el bloque 2 | `tests/test_agrupar.py` |
| 1.5 los demás leen la etiqueta | hecho: un rótulo no se busca ni se tapa con un clip; una idea literal nunca recibe relleno del protagonista ni un clip prestado; el revisor pasa la etiqueta al modelo y la línea base separa «no tiene que ver» en literales | `tests/test_revisor.py`, e2e «ideas» |
| 3.1 modelo fuerte en lo literal | hecho, apagado: `judge.model_literal` (+ `usd_per_mtok_literal`). Dato: `rejuzgar` con gpt-5-mini rechazó 3 de los 4 fallos sueltos de newgym3 que el barato aceptó | `tests/test_agrupar.py` |
| 3.2 el juez recibe la etiqueta | hecho: literal / ambiente, quién debe y quién no puede salir, época | `tests/test_agrupar.py` |

**Cómo probarlo**: en `canales/gimnasia.yaml` (o el perfil del canal) → `planner: {ideas: true}` y `judge: {model_literal: gpt-5-mini}`;
copiar el guion y la voz de newgym3 a una carpeta nueva (p. ej. `newgym3-ideas`), dejar que la cola lo haga y pasar
`.venv/bin/python -m pipeline.revisor newgym3 newgym3-ideas --base --max-usd 0.3`. Comparar «marcados por 100» y
«huecos tapados». **No comprobado aquí**: la calidad real de las ideas que escribe el modelo (en las pruebas responde
uno simulado).

## Puntería · bloque 2: una salida digna cuando no hay vídeo (con `planner.ideas`)

| Punto | Estado | Test |
|---|---|---|
| 2.1 línea de pantalla por idea | hecho: `timeline.idea_lines` (ambiente por defecto · siempre · no), palabra clave entre asteriscos (la resalta el componente kinetic), nunca sobre otro gráfico, una cada 12 s como mucho (`idea_line_gap_seconds`) | `tests/test_agrupar.py` |
| 2.2 rótulo de dato | hecho: el primer dato de cada idea como rótulo abajo a la izquierda (año → fecha, cifra → nota, palabra → lugar); `timeline.idea_facts` | `tests/test_agrupar.py` |
| 2.3 orden del relleno en ambiente | hecho: primero el clip del plano de al lado en la misma idea (sus segundos siguientes, tras un salto de 1,5 s: nunca un fragmento contiguo de más de 5 s), luego lo de siempre (otro clip del protagonista, el mismo suceso, fotos); sin segunda búsqueda en YouTube (nada que buscar). El clip prestado del montaje sigue siendo de la misma ventana de 40 s | `tests/test_fallback_methods.py`, e2e «ideas» |
| 2.4 stock de concepto sin caras | hecho, apagado: `fallback.concept_stock`; el planner escribe la búsqueda (`concept`) solo en ideas de ambiente; siempre pasa por el juez | `tests/test_agrupar.py` |
| 2.5 orden en una idea literal | hecho (bloque 1.5): nunca relleno del protagonista ni clip prestado; foto o pizarra | e2e «ideas» |
| 2.6 citas en tarjeta | ya existía: el gráfico `cita` (graphics.py) cuando el guion reproduce lo que alguien dijo. `quotes.count` sigue en 2: subirlo son más búsquedas y extracciones en YouTube (por canal, midiendo) | — |
| 2.7 el gancho solo con juez | hecho: en los primeros `judge.hook_seconds` de un vídeo con ideas, todo lo del relleno pasa por el juez (fotos incluidas), el stock sin juez no entra y el montaje no presta clips | e2e «ideas» |

## Puntería · bloque 3.3: el revisor en la cola (`revisor.enabled`, apagado)

| Qué | Estado | Test |
|---|---|---|
| Etapa `revisor` entre el montaje y la QA | hecho: revisa el montaje antes del render; lo que `revisor.to_fix` elige vuelve UNA vez al relleno en `work/<vídeo>/revision.auto.json` (archivo propio: tus etiquetas reescriben `revision.json` entero), se rehacen relleno, apertura y montaje (con sus marcadores al día: `runner.mark_done`) y se revisa otra vez; lo que siga marcado queda en `out/<vídeo>/revisor/` | `tests/test_revisor.py`, e2e «ideas» |
| Qué se devuelve | repetidos y rotos siempre; literales con seguridad ≥ `min_confidence` (0.85); ambiente solo otra persona / dibujos / marca de agua; sin ideas, eso con ≥ `min_confidence_sin_ideas` (0.95); los huecos tapados pasan a texto (el montaje no les presta clip) | `tests/test_revisor.py` |
| El relleno no repite lo marcado | hecho: ningún tramo marcado (tuyo o del revisor) vuelve a elegirse para ningún plano del vídeo | — |
| Encenderlo no rehace nada | la sección `revisor` no está en la huella de la etapa: solo los vídeos que lleguen a ella desde entonces | — |
| Pendiente | el aviso al móvil con las hojas de lo que siga marcado (hoy: `--telegram` a mano) | — |

**Cómo probarlo**: `revisor: {enabled: true}` en el config.yaml de un vídeo (como `newgym3-ideas`) o del canal; en el registro
sale «Revisor: N planos vuelven al relleno…» y «N marcados antes, M después».

## Prueba newgym3-ideas (21-11): peor, y por qué

| | newgym3 | newgym3-ideas |
|---|---|---|
| planos sin imagen en el montaje | 10 de 231 | 92 de 231 |
| pantallas de texto (kinetic) | 4 | 47 |
| sin resolver en el relleno | 51 | 86 |
| ideas | — | 97 (120 planos literales, 88 ambiente, 21 rótulo) |

Causas: el modelo marcó literal la mitad del vídeo (y una idea literal sin su clip va a texto); compartir fuentes por
idea agotaba el tope por fuente. Arreglado: literal solo donde el planner oyó una acción que tiene que verse
(`broll.moment`), el prompt lo pide como excepción; dentro de una idea sus propios usos de una fuente no cuentan para
el tope y el juez no fuerza variedad entre sus cortes. Ojo: newgym3 tenía solo 10 vacíos porque tapaba 40 huecos con
clips de otras partes (antes del arreglo de los préstamos); un vídeo nuevo sin ideas también mostrará ahora más texto
donde antes había un clip sin sentido.

## Puntería · bloque 4 (primera tanda): material de partida

| Qué | Estado | Test |
|---|---|---|
| Guardar el material | hecho: `materiales/<vídeo>/material.json` (vídeos, canales, etiquetas de tus clips) y clips en `materiales/<vídeo>/material/`; para todo el canal, `materiales/<canal>/material.json` | `tests/test_material.py` |
| La búsqueda empieza por él | hecho: tus clips (por etiquetas), los vídeos pegados y los de los canales con título parecido (API, sin proxy) delante de cada plano; el filtro de títulos no los quita; `material.youtube_search: false` quita la búsqueda a ciegas; añadir material vuelve a buscar ese vídeo (huella) | `tests/test_material.py` |
| El juez los ve primero | hecho: hasta `judge.material_first` (2) opciones del material en la primera hoja, con la mejor de fuera al lado; esos planos siempre pasan por el juez; si acepta tu material, gana al vídeo maestro | e2e «ideas» (un clip propio llega a pantalla) |
| Clips propios | hecho: fuente `propio`; sin «Fuente:» en pantalla ni en los créditos; la QA y el montaje no lo exigen. Los planos siguen siendo de ≤ 4 s, así que el tope de 5 s no se notaba | `tests/test_material.py`, e2e |
| Estudio | hecho: apartado «Material de partida» al crear un vídeo (enlaces, canales con «guardar para todo el canal», clips con «qué se ve»), el vídeo espera en la cola mientras suben los clips (`hold`), subida por trozos hasta 4 GB; zonas de arrastrar y soltar para guion, voz, vídeo de apertura y clips | capturas en escritorio y móvil |
| Índice por escenas (2ª tanda) | hecho: `pipeline/indice.py` corta cada fuente del material en escenas (CLIP sobre las miniaturas del storyboard, sin proxy), un modelo de visión barato describe cada escena (inglés + palabras clave en español) y se guarda una vez por fuente; cada plano añade la ventana de la escena que más palabras comparte con él (`hint: indice`), que no se descarta por CLIP bajo y que el juez ve primero entre el material | `tests/test_indice.py`, e2e «ideas» |
| Material desde la ficha del vídeo | hecho: pestaña «Material de partida» (enlaces, canales, clips con «qué se ve», quitar clips) y «Guardar y rehacer desde la búsqueda» | `tests/test_material.py` |
| Pendiente | transcripción por escena (los gráficos de GTA, en «Ideas 1-11») | — |

## Puntería · bloque 5.1: aviso antes de grabar la voz

| Qué | Estado | Test |
|---|---|---|
| ¿Qué se puede enseñar? | hecho: «Nuevo vídeo» → «Revisar qué se puede enseñar» (`pipeline/imagen_guion.py`, `/api/imagen`): el modelo barato del planner etiqueta cada frase (imagen propia / ambiente / sin imagen), barra con los porcentajes y las frases sin imagen con una idea para reescribirlas. Aviso, no bloqueo; solo cuando se pulsa | `tests/test_imagen_guion.py` |
| 5.2 material en los borradores | hecho en «Ideas 1-11» (punto 7) | `tests/test_organizar.py` |

## Ideas 1-11 (21-11)

Todo lo que cambia peticiones, gasto o lo que sale en pantalla va **apagado**; se enciende en `config.local.yaml` o en
el perfil del canal y se mide con `python -m pipeline.revisor <antes> <después> --base` (o `--youtube-stats` en el 11).

| # | Qué | Estado | Cómo se enciende | Test |
|---|---|---|---|---|
| 1 | Nota de puntería y panel por canal | hecho: página «Puntería» del estudio (marcados por 100 planos por vídeo y canal, media de los 5 últimos, «en texto») y la nota en la ficha de cada vídeo; lee también las revisiones hechas a mano | `revisor: {nota: true}` (1-2 céntimos por vídeo) | `tests/test_revisor.py` |
| 2 | Aviso al móvil con lo que sigue mal | hecho: tras «vídeo listo», lo que el revisor sigue marcando y sus hojas al Telegram del canal | encendido cuando el revisor corre (`revisor.aviso: false` lo quita) | `tests/test_revisor.py` |
| 3 | Una decisión del juez por idea | hecho: el primer plano de cada idea se juzga y los demás toman su momento de la misma fuente; aparte solo si no la tienen | `judge: {per_idea: true}` | `tests/test_judge.py` |
| 4 | Aprender del revisor | hecho: canales con dibujos o marcas de agua (3+ veces, 2+ vídeos, confianza ≥ 0,8) salen en «Para ir mejorando» | `revisor: {aprender: true}` los bloquea | `tests/test_revisor.py` |
| 5 | Índice de escenas para la biblioteca | hecho: las fuentes de la biblioteca se describen por escenas como el material | `indice: {library: true}` (máx. `library_sources` 12 por vídeo) | `tests/test_indice.py` |
| 6 | Momento por lo que dice la fuente, en más planos | hecho: ideas literales y planos sobre alguien con nombre (donde la fuente lo nombra), con los subtítulos ya leídos | `analysis: {said_more: true}` (más ventanas que bajar) | `tests/test_analysis.py` |
| 7 | Borradores apoyados en el material | hecho: las mejores fuentes de la biblioteca de lo que nombra la idea y las etiquetas de tus clips van al borrador; sin búsquedas | siempre | `tests/test_organizar.py` |
| 8 | Estructuras de guion por canal | hecho: `guion.estructura` (juego_errores, juego, atleta o texto propio); un canal de juegos sin formato usa «juego» | perfil del canal | `tests/test_organizar.py` |
| 9 | Gráficos de GTA | hecho: `wanted` (estrellas), `phone` (mensaje o llamada), `gps` (minimapa con ruta), colores del canal, solo en canales de juegos; fotogramas en `out/stills/juego/gta-graficos.jpg` | automático en canales de juegos | `tests/test_graphics.py` |
| 10 | Más rótulos y citas en tarjeta | hecho: varios datos por idea, uno por plano; la cita literal «…» de una idea como tarjeta «cita» | `timeline: {idea_facts_max: 2, idea_quotes: true}` | `tests/test_agrupar.py` |
| 11 | HLS «por probar» | hecho: repetir la selección sin la prueba de formatos (sin peticiones nuevas) y sección «Ningún formato HLS encaja» en `--youtube-stats` | `sourcing: {youtube: {hls_retry_untested: true}}` | `tests/test_hls_route.py` |

Sin hacer de lo pensado: en el 7, la búsqueda por la API al pulsar un botón (cada búsqueda gasta cuota; se dejó solo lo
que ya hay en disco).


## Repetidos de newgym3-ideas2 (21-11)

Línea base del revisor: newgym3 29, newgym3-ideas 22, newgym3-ideas2 18 planos marcados por 100. De los 23 de
newgym3-ideas2, 18 eran «Repetido».

| Commit | Qué | Medida |
|---|---|---|
| 612b6a9 | El relleno apunta como ya en pantalla lo que conserva de la pasada anterior (5 parejas con los mismos segundos de una fuente) | `revisor <antes> <después> --base`, columna «Repetidos» |
| eb45203 | El revisor sabe de quién es un clip por el nombre del archivo: un plano juzgado sin clip, tapado con el de otro, cuenta como hueco tapado y no culpa al otro | misma tabla |
| 81d7cae | `fallback.repeat_frames` (apagado): el relleno compara dos fotogramas por clip (30 % y 70 %) con la medida del revisor | misma tabla, más `--youtube-stats 1` (lo que manda atrás se busca otra vez) |
| 3946c9c | Revisor en cola: un plano devuelto que no encuentra sustituto sale como texto, no con el clip del vecino (`revisor.no_borrow_sent_back`, encendido) | columnas «Huecos tapados» y «En texto» |
| 423e41c | `guion.model` y `revisor.model`: con un modelo `claude-…`, los borradores de guion y el revisor van con Claude (pipeline/claude.py); `ANTHROPIC_API_KEY` en .env | revisor: comparar `--base` de un mismo vídeo con OpenAI y con Claude; gasto en la página de costes (proveedor «anthropic») |
| (juez Claude) | `judge.model: claude-haiku-5-5`: el juez con Claude, con la misma hoja y el mismo esquema | vídeo gemelo de newgym3-ideas2 con el juez en Haiku, revisado con los dos revisores (gpt-6-luna y Haiku) |
| (guion antes) | `guion.revisar_antes: aviso | parar`: el guion se lee antes de buscar y se para si `max_sin_imagen` % (35) no tiene imagen | % de planos sin imagen en los vídeos que lo pasan, frente a los de antes (elasesinodelkickboxing: 70 %) |
| (nuevo vídeo) | «Nuevo vídeo» con dos tarjetas: tu guion o desde un título e información (enlaces de referencia, biblioteca, arreglar frases sin imagen) | vídeos hechos desde un título: % sin imagen antes y después del arreglo |
| (parar) | `judge.parar_si_rechaza: 60`: se para antes de las descargas HD si el juez rechazó ese % | GB de proxy en vídeos que acaban sin imagen |
| (retención) | `guion.retencion: true`: reglas de retención al escribir y arreglar guiones (minutos 3 y 6, escalada, final en seco) | duración media y % visto en «Estadísticas» de los vídeos escritos con ellas frente a la mediana del canal |

## Rangos de bytes (descargas-rango-fallo.md, 22-11)

| Qué | Estado |
|---|---|
| El NoIndex ya no se convierte en RuntimeError dentro de `_call`: el plano pasa a la siguiente vía en vez de perder el clip | hecho (era la causa de que los 884 fallos dejaran planos vacíos) |
| Diagnóstico en el error (formato, HTTP, Content-Type, 16 bytes) + reconocimiento de WebM | hecho |
| Sin repetir el rango de un vídeo que ya falló (por proceso) | hecho |
| Causas `rango-sin-indice` y `sin-hls-tope`, una fila por vídeo | hecho |
| `python -m pipeline.sonda_rango <vídeo>` | hecho: **falta que el dueño la lance** con un vídeo de rompergtavitrucos |
| Arreglar la selección o leer `Cues` de Matroska | pendiente de lo que diga la sonda |
| 502 del túnel | ya se reintenta con otra sesión (`tunnel_failure` reconoce «Tunnel connection failed: 502»); las 328 filas son intentos antes de rotar |
| 429 de `timedtext` de 1 a 3 UTC | sin datos del servidor: los subtítulos salen por la misma vía que el vídeo; mirar en `--youtube-stats` la columna de proxy de esas filas |

## Tope de clip de terceros (segunda tanda), 1.ª parte

`content.max_third_party_seconds` (5 por defecto): esquemas con techo de 180 s, etapas con el tope del vídeo, sin rehacer
etapas (SPEED_KEYS). Falta: salto entre cortes, relleno de huecos, Shorts, valores por canal, segundos por fuente en la
página del vídeo, prueba de extremo a extremo y documentación.

## Tope de clip, 2.ª parte (22-11)

| Qué | Estado |
|---|---|
| Salto entre cortes, relleno de huecos, continuación del juez, QA, Shorts con `tope.seconds(ctx)` | hecho |
| Valores propuestos: 12 s en general (`config.yaml`), 60 s en `leonida-echt` | hecho: **el dueño los confirma o cambia** |
| Pestaña «Fuentes» en la página del vídeo (tramo seguido más largo de cada fuente) | hecho |
| `docs/VPS.md` y `README.md` | hecho |

## Pantallas de texto (ideas-pantallas-de-texto.md, 22-11)

| Qué | Estado |
|---|---|
| `timeline.max_text_share` (0,10 con `planner.ideas`): por encima, la pizarra toma un clip prestado (misma idea primero) | hecho |
| Sin pizarra en el gancho (va el mejor clip juzgado), nunca dos seguidas, ninguna de más de 3 s | hecho |
| Idea literal sin su clip: foto de la persona → clip suyo que el juez acepte → pizarra (`fallback.literal_ambient`) | hecho |
| El revisor no convierte planos en texto; el plano marcado conserva su clip si no hay recambio | hecho |
| QA: hueco vacío de más de `qa.max_empty_seconds` (1 s) bloquea el render | hecho |
| % texto o vacío y segundos hasta la 1.ª imagen en `revisor --base` y Puntería | hecho; **falta la línea base nueva** en el servidor |

## Segunda tanda de puntería (motor-punteria-2-prompt.md, 22-11)

Todo apagado por canal salvo las medidas.

| Punto | Clave | Estado |
|---|---|---|
| 0. Medir: % pizarra, fuentes/min, fuentes y funciones por suceso | — (siempre) | hecho |
| 1. Cobertura de un suceso por funciones (acción, ángulo, reacción, comentario, testimonio, después, prueba) | `planner.cobertura` | hecho, sin probar con vídeo real |
| 2. Pasajes con sonido original (la voz se aparta, subtítulos de la fuente) | `quotes.sound_passages` (requiere 1) | hecho, sin probar con vídeo real |
| 3. Duración según la función (reacción/testimonio/prueba de una idea = un plano) | `planner.cobertura_hold_seconds` | hecho |
| 4. Tarjetas de argumento: ficha, prueba ✓/✗, afirmación con sello, lista; círculo sobre texto OCR | `graphics.argument`, `graphics.max_card_share`, `timeline.proof_circles` | hecho; fotogramas en `out/stills/argumento/tarjetas.png`. Comparación de dos fichas y cifra grande: ya existían (`split`, `stat`) |
| 5. Metraje como prueba: lo que se dice en cada escena del índice cuenta al buscarla (doble si el plano es prueba) | `indice.transcripcion` | hecho para fuentes de YouTube (subtítulos); **clips propios sin transcripción** (haría falta Whisper por clip) |
| Tope por canal | `content.max_third_party_seconds` | hecho (ver arriba) |

Sin verificar en el servidor: nada de esta tanda se ha probado con un vídeo real; las cifras para comparar son las de
`revisor --base` con las columnas nuevas.

## Revisión 22-11 y objetivo de las referencias (revision-22-11.md, objetivo-videos-referencia.md)

| Qué | Estado |
|---|---|
| Gancho: cada clip una vez, nunca el mismo dos planos seguidos (era s015 ×6) | hecho, con la prueba del caso |
| Préstamo solo de quien toca: su idea, o idea de ambiente de la misma persona (o del capítulo si no nombra a nadie); nunca de una literal ajena, de quien no debe salir, ni de otra época | hecho |
| El montaje tapa cada tramo vacío con su pizarra; QA solo bloquea si aun así queda, y dice cómo desbloquear | hecho |
| Foto antes que otro clip también en ideas de ambiente | `fallback.ambient_photo_first` (apagado; lo enciende la receta) |
| Subtítulo que repite la pizarra o el título de capítulo: fuera | hecho (siempre) |
| Texto ajeno quemado en clips y fotos del relleno: mismo filtro que el análisis | `fallback.text_check` (encendido: es el filtro que ya existía) |
| Fotos de la época de la idea: «persona + época» primero, la biblioteca después | hecho |
| Recetas por canal `montaje.receta: persona / suceso / teoria` (clips a pantalla completa, tarjeta solo para fotos, …) | hecho; **ningún canal la tiene puesta** hasta ver un vídeo de prueba |
| `python -m pipeline.medir_video` (cualquier mp4 o vídeo nuestro) y la referencia del canal en Puntería | hecho; sin probar con una referencia real (`referencias/canales/<canal>/`) |
| Bustos parlantes mudos: fuera también del relleno | `fallback.talking_head_check` (encendido: la regla que ya tenía el análisis) |
| Franja blanca de un mal recorte: también se detectan los bordes claros, no solo los negros | hecho |
| Material antiguo o de baja resolución prestado: sin el zoom de 1,18 que agranda el desenfoque | hecho; si un clip de 720p reescalado sigue viéndose mal, falta medir su nitidez (no hay datos de newideas aquí) |
| Pantalla vacía del final | la cubre el montaje (pizarra en cada tramo vacío) y, si quedara, QA la para; la pantalla final con recuadros es la de YouTube |
| Verificación del guion sin búsqueda web: lo dice arriba del informe, en el registro y en el resumen | hecho |
| Ahorro de metadatos | ya existía: `player_skip: [configs]` tras `python -m pipeline.sonda_ytcfg` (la portada, ~2,2 GB/día); la página del vídeo no se puede quitar (sin ella, 95 % «bot») |

## Cortes HLS vacíos o cortados (22-11)

`tramo-vacío` 492 en un día (escapadapolicial 242, newgym3-ideas4 133): por la vía hls-local el clip salía sin
imagen o con 1,3 s de 3,7. Los trozos llegaban bien (diagnóstico en el servidor); el fallo era el salto de ffmpeg: un
`-ss` de entrada en MPEG-TS (sin índice) cae a mitad de un GOP y, con un fotograma clave por trozo de ~6 s, no se
descodifica nada hasta el siguiente. Ahora los trozos se unen en un archivo y el salto es de salida (exacto).
Test: `tests/test_hls_local_cut.py` (los dos tramos que fallaban en el servidor). Medir: «tramo-vacío» en
`--youtube-stats 1` debería caer casi a 0.

## Qué canales empezar, cuáles doblar, y canal desde referencias (22-11)

| Parte | Qué | Estado |
|---|---|---|
| 1 | Huecos en cualquier idioma (`pipeline/idiomas.py`): búsqueda traducida por el modelo, cada resultado comprobado por su idioma (audio/idioma del vídeo, si no las palabras del título), tabla tema × idioma, lecturas «empezar» y «doblar»; origen y español primero, el resto si pasa `radar.idiomas_min_demand`; tope `radar.gaps_units_per_day` y siempre `radar.keep_for_queue` para la cola | hecho · `python main.py --huecos-idiomas "tema"` |
| 2 | Qué doblar (`pipeline/doblar.py`): canal propio × idioma no doblado, con su búsqueda (`lab.queries`) traducida, vídeos listos, coste de voz + API, dependencia del idioma del material, y comprobación con los canales ya doblados | hecho · `python main.py --doblar` |
| 3 | De 5-8 referencias a canal (`pipeline/formula.py`): visitas frente a lo normal, títulos, guion por subtítulos + modelo, montaje con `medir_video` solo tras confirmar los MB, fuentes acreditadas; «Crear canal» con receta, estructura, material de partida y 5 ideas; el piloto automático no lo coge hasta ver el piloto | hecho · las miniaturas no las mira ningún modelo todavía (se listan) |
| 4 | Página «Qué hacer ahora» (`#/que-hacer`, `pipeline/recomendar.py`): Empezar / Doblar / Dejar o cambiar, con números, lo que no se sabe, cuota de hoy, `radar.rpm` (vacía: no se inventan ingresos), esfuerzo | hecho |
| 5 | Que aprendan (`pipeline/aprender.py`): cada recomendación guardada con su fecha; a los 30 días y 10 vídeos, previsto frente a real | hecho |

Sin comprobar sin el servidor: ninguna medida real (todo con la API y el modelo simulados); que los subtítulos de las
referencias lleguen; cuántos temas caben de verdad con la cuota que hay; y el coste real de doblar (voz estimada por
caracteres del guion, sin el render).

## Modo «material primero» (22-11): etapas 1 y 2

| Etapa | Qué | Estado |
|---|---|---|
| 1 | Investigación y expediente (`pipeline/expediente.py`): puestos con búsquedas en el idioma del material, 3-6 fuentes por puesto (quien grabó antes que quien resume), subtítulos con tiempos, tramos útiles (declaración, secuencia, dato) con la frase literal releída de los subtítulos y quién habla con nota de seguridad; un nombre solo si está escrito o dicho en la fuente. Página «Material primero» (`#/material`) | hecho · `python main.py --expediente <vídeo>` |
| 2 | Guion por bloques (`pipeline/bloques.py`): narrador con referencias (frase con dato sin fuente: fuera), declaración (frase y quién habla siempre del expediente), secuencia (dentro del tramo y del tope del canal), tarjeta; orden del top justificado con un dato; quitar y cambiar declaraciones; MB de las descargas antes de gastar | hecho · `python main.py --bloques <vídeo>` |
| — | Tres caminos en «Nuevo vídeo» (con mi guion, desde un título, material primero, que avisa de que tarda y gasta más); cada vídeo guarda su `modo` (ficha y «Experimentos» lo comparan); desde «Desde un título», si medio guion no tiene imagen, un botón lleva título y enlaces a «Material primero» | hecho · el trozo común del formulario (voz, música, idioma) se comparte cuando llegue el montaje (etapa 3) |
| 3 | Montaje (`pipeline/montaje_mf.py`, `--montar`): tope de MB antes de bajar; tramos exactos con sonido; texto ajeno que cubre la imagen → otra toma; cada declaración transcrita y comparada con la frase (`quotes.min_match`); voz solo del narrador; planos largos (la voz sobre el metraje de su puesto, la declaración tal cual con subtítulo y quién habla); fuente siempre arriba a la derecha (también bajo el subtítulo de una declaración); tarjeta «PUESTO 03» | hecho · prueba de extremo a extremo de un top de 3 y fotogramas renderizados con Remotion |
| 4 | Gancho: paso propio, un «director» elige y ordena cortes de los momentos (nunca del número 1), ≤ 60 s, sonido original subtitulado y alguna palabra grande; luego la tarjeta del título | hecho |
| 5 | Noticia y documental: su propia estructura de bloques (sin orden de top) y la estructura del canal encima | hecho |
| 6 | Doblaje de declaraciones (`material_first.dub_testimonies`): subtítulo (por defecto), una voz para todos, o una por persona (hombre/mujer por quien habla), el original debajo y «voz doblada» en el rótulo; voces del catálogo, nunca una imitación | hecho |
| — | Medidas del formato en `medir_video`: segundos de gancho, plano medio fuera del gancho, % de voz ajena, fuentes | hecho |

Pendiente o sin comprobar: el revisor adaptado (quien habla = rótulo; secuencia del suceso del puesto); el recorte del
texto ajeno cuando ocupa solo la franja de abajo (hoy se descarta si cubre la imagen, y una franja pequeña pasa sin
recortar); la mezcla real (volúmenes) y la voz real; ningún vídeo real todavía. **El vídeo de prueba que pedía el
plan antes del gancho no se ha visto**: el dueño pidió hacerlo todo seguido.

Sin comprobar sin el servidor: búsquedas, subtítulos y respuestas del modelo reales; el OCR del rótulo (para quién
habla) va con el clip bajado, en la etapa 3.

## El guion sin imagen se arregla solo (23-11)

Antes, el aviso «X % del guion no tiene imagen posible» dejaba el vídeo parado hasta que el dueño reescribiera
(newgym9: 38 %). Ahora (`guion.arreglar_solo`, encendido): con la voz sintética del canal reescribe solo esas frases
sobre algo grabado (`imagen_guion.fix`, con sus enlaces de referencia), guarda el original en guion.original.txt,
rehace la voz (lo que no cambia no se paga) y el vídeo vuelve a empezar; una vez por vídeo. Con la voz grabada del
dueño, o si ya se intentó, o si nada se puede reescribir sin inventar: sigue igualmente y avisa por Telegram.
Test: `tests/test_arreglo_guion.py`.

## Silencio al final de la voz (newgym11)

- `align.trimmed_duration`: el silencio o la música después de la última palabra se recorta a 1 s (la última palabra
  cuenta como mucho 1,2 s, porque Whisper la estira sobre el silencio). Antes el último plano duraba lo que el silencio
  (13,67 s) y el planificador fallaba en cada reintento.
- `align.validate` rehace un words.json antiguo con la cola larga (la transcripción está en caché: gratis).
- Prueba: `tests/test_align.py::TailTests`.

## Pausas largas en mitad de la voz (newgym11, de verdad)

- La causa real de newgym11 no era el final: entre «nada.» (429 s) y «Y» (456 s) la voz pasa 27 s sin decir nada del
  guion. Solo dos planos pueden repartirse una pausa (≤ 5 s cada uno), así que el corte era imposible en cada reintento.
- `align.long_pauses` / `cut_voice` / `without_pauses`: una pausa de más de `align.max_pause_seconds` (4 s) entre dos
  palabras se quita de la voz y queda en 1 s; la voz de antes se guarda como `voz.original.mp3`; las palabras y los
  capítulos se mueven con ella. `align.validate` rehace un words.json que aún tenga una pausa así. 0 = no quitar nunca.
- Prueba: `tests/test_align.py::PauseTests` (la pausa de 27 s, los planos caben; pausas normales se quedan; ffmpeg
  corta de verdad el audio).

## Apertura sin subtítulos (newgym5)

- La apertura de newgym5 (Simone Biles hablando en inglés) salió sin subtítulos: al elegirla no llegó la transcripción
  del vídeo y se guardó sin líneas, y un clip sin líneas se pinta limpio (sin subtítulos ni nombre).
- `apertura.pick`: si la apertura no tiene subtítulos y no se apagaron a propósito, el propio clip recortado pasa por
  Whisper y se traduce (`subtitles_of_clip`); se guardan en apertura.json para no repetirlo. `apertura.choice` marca
  `subtitlesOff` cuando apagas los subtítulos en la página. `apertura.subtitle_clip: false` lo desactiva.
- Prueba: `tests/test_apertura.py::test_an_opening_saved_without_lines_gets_them_from_its_own_clip`.

## Sin rótulos de capítulo (planner.chapter_titles: false)

- Pedido del dueño: los capítulos «dan muchos problemas y cortan el rollo». `planner.chapter_titles: false` (puesto en
  config.yaml): ningún capítulo se enseña en pantalla (sin tarjeta de título ni su pausa), un vídeo largo ya no falla si
  el modelo no da capítulos válidos (sigue con la intro sola), y `capitulos.ensure` no escribe «## » en guiones nuevos.
  Los «## » que ya tenga un guion siguen siendo partes del vídeo, solo que sin rótulo. `true` en un canal los devuelve.
- Prueba: `tests/test_planner.py::test_without_chapter_titles_nothing_on_screen_and_no_failure`.

## Miniaturas con la IA de imágenes desde referencias (pipeline/miniatura_ia.py)

- Pedido del dueño: «pasarle referencias y que genere una miniatura parecida pero adaptada a nuestro vídeo», en calidad
  media de OpenAI. Una edición de imagen por miniatura: primero las referencias (hasta 3: `--ref` enlaces o imágenes,
  `materiales/<vídeo>/referencias-miniatura/`, `miniatura-ref.txt`, `referencias/miniaturas/<canal>/`), luego lo
  nuestro (los 2 mejores fotogramas de `out/<vídeo>/fotogramas/` y el recorte del protagonista). El texto, uno de los
  de la miniatura de youtube.txt (o `--texto`). Copia la fórmula (composición, letra, color), nunca sus personas ni
  sus palabras.
- A mano: `python main.py --miniatura-ia <vídeo> --ref <enlace> [--texto «…»] [--cuantas N]`. Solo:
  `miniaturas.ia: true` (apagado; ≈ 0,05-0,10 $ cada una, en Gasto de API). Salen en out/<vídeo>/miniaturas-ia/ y en el
  estudio; nunca hacen fallar el vídeo.
- Prueba: `tests/test_miniatura_ia.py` (orden de imágenes, prompt, coste, una rechazada no pierde las otras, apagado).
- Sin probar contra la API real desde aquí (no hay clave en esta máquina).
- En el estudio: ficha del vídeo → «Miniaturas» → «Miniatura con IA» (enlaces de referencia, texto, cuántas,
  «Generar»). Lanza `--miniatura-ia` en segundo plano (`web.ai_thumbnail`, `POST/GET /api/video/<vídeo>/miniatura-ia`)
  y enseña lo que va haciendo; al acabar recarga la ficha con las nuevas. Prueba: `test_the_studio_button_…`.

## Radar semanal · paso 1: canales vigilados en inglés y nichos-fórmula (pipeline/radar_semanal.py)

- Prompt «radar semanal de nichos virales en inglés y huecos por idioma». Solo el paso 1 y su página: el dueño tiene
  que ver una semana real de la lista antes de medir idiomas (pasos 0 y 2-5 sin empezar).
- Lista de vigilancia `out/_radar/vigilados.json`. Crece con: búsquedas sembradas en inglés (`semanal_busquedas`, 6 a
  la semana, rotando `semanal_semillas`, por visitas, 90 días), «más populares» de `semanal_paises` (`ytapi.popular`,
  1 unidad), los canales del radar diario, y lo que pegues o importes (`--importar-canales`, cualquier CSV: ids UC…,
  @handles, enlaces).
- Cada semana, por canal: `channels` (1/50) y sus 50 últimas subidas (2). Cuenta si es nuevo (≤ 18 meses de canal o de
  primer vídeo), ≥ 5 vídeos largos (≥ 7 min), mediana ≥ 50 000 y < 300 000 subs. «exito_suelto»: un vídeo que explotó
  (se vigila, no es nicho). Viejos, grandes y de otro idioma: cada 4 semanas.
- El modelo agrupa y nombra (tema, patrón de título, «sin cara»); los números salen de la API: canales, vídeos, mediana
  de medianas, minutos, vídeos por semana. Fuerte: 3+ canales, o uno con 8+ largos y el doble de la mediana mínima.
  Tendencia frente a la semana anterior (canales que entran, mediana ±15 %). Orden: fuertes, suben, mediana.
- Cuota: libro de ytapi, `semanal_units` (20 000) a la semana y nunca por debajo de `keep_for_queue`; reanudable (lo
  que no cabe sigue la noche siguiente; la lista se agrupa en cada pasada con lo medido). Vigilante: `radar.semanal`
  (apagado), `semanal_dia`, `semanal_hora`. A mano: `python main.py --radar-semanal`.
- Pruebas: `tests/test_radar_semanal.py` (embudo entero con API y modelo de mentira: el nicho del océano con 3 canales,
  el éxito suelto, la cuota que corta y la noche siguiente sigue, la tendencia de la semana siguiente, cuándo corre,
  leer canales de cualquier lista) y `tests/test_lab.py::test_the_country_chart_costs_one_unit`.
- Sin comprobar sin el servidor: cuántos canales caben de verdad con la cuota del dueño; si las semillas por defecto
  dan canales del tipo que él ve en YouTube; «sin cara» solo lo dice el modelo por los títulos.
- Página «Radar semanal» (Crecer → Radar semanal, `#/radar-semanal`, solo el dueño): estado de la semana (terminada o
  cuántos canales faltan, unidades gastadas de las de la semana), la lista de vigilancia por estado, «Pasada ahora»,
  los nichos-fórmula (★ fuerte, tendencia, cifras de la API; tema, fórmula y «sin cara» marcados «según el modelo»),
  al abrir uno sus canales con sus tres vídeos más vistos, los «un vídeo que explotó», y pegar o importar canales.
  API: `GET /api/radar-semanal`, `POST …/ahora`, `POST …/importar`. Capturas con el mock (escritorio y móvil, claro y
  oscuro): sin errores de consola ni desbordes.
- Siguiente, cuando el dueño haya visto una semana real: paso 0 (techos por idioma).

## Claude en vez de DeepSeek («que use claude», 26-11)

- DeepSeek se quedó sin saldo (402 «Insufficient Balance») y todos los vídeos se paraban en el planner. config.yaml:
  `planner.model`, `factcheck.model` y `guion.model` → `claude-sonnet-5-5` con `effort: medium` (ya estaba soportado
  por pipeline/claude.py; casi todos los textos van por la sección planner). Se vuelve con `model: deepseek-flash`.
- `preflight.video_problems` pide ANTHROPIC_API_KEY cuando el planner es Claude (no LLM_API_KEY);
  `main.out_of_credit` reconoce «credit balance is too low» de Anthropic: la cola espera, no falla.
- Prueba: `tests/test_claude_por_defecto.py`.

## El recorte de pausas no recortaba con algunos ffmpeg (CI, 26-11)

- `aselect='between(t,…)+…'` dejó la voz de 30 s entera en el ffmpeg de GitHub, mientras las palabras se movían: voz e
  imagen desfasadas. `align.cut_voice` usa ahora atrim por trozo + concat y devuelve la duración; `_finish` solo
  mueve las palabras si la voz salió con la duración esperada (±0,5 s); si no, la etapa falla y no toca nada.
- `align.validate`: si `voz.mp3` dura lo mismo que `voz.original.mp3` (el recorte viejo no se hizo), se rehace.
- Pruebas: `tests/test_align.py::PauseVoiceTests`.

## Cortes de conexión con Claude (27-11)

- «peer closed connection without sending complete message body» en la respuesta de Claude hizo fallar 3 vídeos
  seguidos en el planner y el cortacircuitos pausó la cola toda la noche (out/_pausa).
- `claude.ask` reintenta hasta `network_retries` (3) veces, esperando `network_wait_seconds` (10) × intento, cuando
  el fallo es de conexión o de Claude saturado (`claude.transient`); un error de la petición no se reintenta.
- `cortacircuitos.Breaker.failed`: los fallos de red nunca cuentan para pausar la cola.
- Prueba: `tests/test_claude_red.py`.

## Haiku para el planner y la verificación (27-11)

- `planner.model` y `factcheck.model` → `claude-haiku-5-5` (~20× más barato que Sonnet, más que DeepSeek);
  `guion.model` sigue en Sonnet (borradores de guion, pocos). `effort: none` → `claude.ask` no manda output_config
  (por si Haiku no lo acepta). Cambiar de modelo no rehace nada (huella sin proveedor, runner.TEXT_SECTIONS).
- La caché de prompts ya estaba: el system va con cache_control; la caché de llm.py evita pagar dos veces lo mismo.
- Pruebas: `tests/test_claude_red.py::test_haiku_gets_no_effort`, `::test_the_planner_is_on_haiku_and_switching_redoes_nothing`.

## Revisión 27-11 (prompts/revision-27-11-plan.md, rama claude/quirky-johnson-6m1428) · seguridad 1

- Nombres que llegan por URL o formulario: `context.safe_name` (una sola parte de ruta, sin partes ocultas ni de
  carpeta superior, sin caracteres de control) dentro de `find_video`; `web.unsafe_path` en todas las rutas
  /api, /files y /editor antes de leer ningún nombre; `/files` solo sirve lo que queda bajo `out/<nombre>/`;
  `set_channel` solo en la carpeta de un vídeo (nunca la de materiales ni la de un canal); `_channel_of` no hereda
  de la carpeta raíz de materiales.
- Prueba: `tests/test_seguridad_rutas.py` (peticiones reales con un socio).

## Revisión 27-11 · seguridad 2

- `web.create_video` escribe el config.yaml del vídeo con `yaml.safe_dump` de un diccionario: `format` tiene que
  existir en formatos/, `serie` en el catálogo del canal, sin caracteres de control; idioma y modo de una lista.
  Un vídeo hecho por un socio lleva `creado_por`.
- `context.without_protected`: de un config.yaml con `creado_por` nunca se aplican `budget.*`, ni claves de
  destino, ejecutables, proxies, cookies o credenciales (`PROTECTED_KEY`); avisa de lo que ignora. Tus vídeos no
  cambian.
- Prueba: `tests/test_seguridad_config.py`.

## Revisión 27-11 · A1 reintentos

- El final de la ronda ya no reescribe `out/_vigilar.json` desde la copia leída antes (perdía `tries` y el vídeo se
  reintentaba cada ronda): solo apunta un fallo que `on_result` no haya apuntado para esos materiales.
- `reintentos.record`: fallos seguidos con los mismos materiales (`tries`, la espera) y fallos del día (`dayFails`);
  con `watch.max_failures_per_day` (5) el vídeo espera a mañana, con un solo aviso. «Reintentar» lo suelta.
- `main._materials_signature` ignora lo que escribe el programa (voz sintética, tiempos, arreglo del guion, voz
  recortada, archivos ocultos): un intento fallido ya no cuenta como material nuevo.
- Prueba: `tests/test_reintentos_tope.py`.

## Revisión 27-11 · A2 el guion que se arregla solo

- La revisión del guion corre antes de pagar el planner (`runner.script_check`), y otra vez antes de las etapas de
  proxy (sin coste si el guion no cambió).
- Como mucho una reescritura por vídeo, contada en `materiales/<vídeo>/imagen_guion.intentos.json` (no se pierde
  con work/); tras ella la revisión es solo `aviso` y el vídeo sigue. `gate` ya no borra los datos del arreglo al
  reescribir su archivo.
- Prueba: `tests/test_arreglo_guion.py::test_a_rewrite_that_still_fails_never_loops`.

## Revisión 27-11 · A3 tope por vídeo y día

- `budget.check_video`: lo gastado HOY por el vídeo (todos sus intentos), o el intento si es más, contra
  `budget.per_video_usd`.
- `budget.before_paid_call` antes de cada llamada de pago de un vídeo: `llm.complete_json` (DeepSeek y Claude),
  `claude.ask`, la voz (`tts._make`), las imágenes (`package.concept_image`, `miniatura_ia.generate`), el revisor,
  el índice de escenas, la revisión y los momentos de la apertura. El trabajo del estudio y del vigilante (slugs
  «_…») no se para aquí (A12).
- Prueba: `tests/test_tope_dia.py`.

## Revisión 27-11 · A4 Atlas y claves

- `llm.text_section`: una sección de texto sin modelo propio (`atlas_guion`) usa el del planner (modelo, esfuerzo…)
  en vez de DeepSeek. `llm.keys_needed`: el doctor y la comprobación de antes de la cola piden ANTHROPIC_API_KEY si
  algo usa Claude y LLM_API_KEY solo si algo usa DeepSeek.
- Prueba: `tests/test_modelo_por_defecto.py`.

## Revisión 27-11 · seguridad 3

- `referencias.public_url` / `fetch_text`: los enlaces pegados solo se leen si son http(s) a puertos web normales y
  todas las direcciones del nombre son públicas; cada redirección se comprueba igual; como mucho 2 MB por página.
- El editor solo sirve imágenes y vídeo de `cache/`.
- Prueba: `tests/test_seguridad_enlaces.py`.

## Revisión 27-11 · seguridad 4

- Páginas del estudio: todo valor que va como argumento de un `on…=""` pasa por `jsq()` (JSON escapado para el
  atributo; `esc()` solo no basta ahí); todo enlace que viene de datos por `safeUrl()` (solo http/https); `md()` solo
  genera enlaces http(s) o del propio estudio.
- Servidor: el id de una idea guardada y la URL de «publicado» se validan al guardar.
- Prueba: `tests/test_seguridad_pagina.py` (las funciones de la página ejecutadas en Node); `tests/ui` behave,
  dialogs y shoot sin errores.

## Revisión 27-11 · seguridad 5

- Estudio: el cuerpo de cada petición tiene tope (4 KB el inicio de sesión, 8 MB el resto; las subidas, su propio
  tope); una longitud inválida o negativa es un 400, no una espera.
- Los fallos de contraseña cuentan por dirección (la del proxy local si la hay), así que nadie bloquea al dueño
  desde fuera; la contraseña buena nunca queda bloqueada para quien no ha fallado.
- Una conexión que no manda nada se corta a los 120 s.
- Prueba: `tests/test_seguridad_peticiones.py`.
- Sin comprobar en el servidor: que el proxy del servidor ponga X-Forwarded-For (si no, todos comparten dirección y
  el bloqueo vuelve a ser global, como antes).

## Revisión 27-11 · seguridad 7

- `notify.set_env`: solo nombres en MAYÚSCULAS_CON_GUIONES y valores sin saltos de línea; lo demás se rechaza antes
  de tocar `.env`.
- Prueba: `tests/test_seguridad_env.py`.

## Revisión 27-11 · seguridad 8

- Estudio: un cambio (POST) solo se acepta si el navegador dice que viene del propio estudio (Sec-Fetch-Site
  same-origin) o lleva la cabecera `X-Estudio: 1`, que las páginas del estudio mandan siempre (también en las
  subidas). Otra web no puede mandarla sin que el navegador pregunte antes.
- Prueba: `tests/test_seguridad_origen.py`; las pruebas de la web y de socios mandan la cabecera.
- Sin comprobar en el servidor: que el proxy delante del estudio no quite esas cabeceras (si un cambio da
  «Origen no permitido», es eso).

## Revisión 27-11 · seguridad 6

- `pipeline/limites.py`: cada socio, una tarea de cada tipo a la vez (apertura, miniatura IA, reintento, CapCut…) y
  como mucho `socios.trabajos_dia` (30) tareas y vídeos nuevos al día; lo que pasa de ahí es un 429 con el motivo.
  Tú no tienes estos límites. La cuenta del día vive en `out/_tareas/socios.json` (si se rompe, se empieza de cero).
- Todo valor que va a la línea de órdenes de `main.py` va pegado a su opción (`--opción=valor`): `background`
  rechaza cualquier valor suelto, así nada que escriba alguien se lee como opción. Las referencias de la miniatura con
  IA solo pueden ser enlaces o ids de YouTube (antes también rutas de archivo). Ningún nombre de vídeo puede empezar
  por «-».
- Cuota de disco por socio (`socios.disco_gb`, 30): sus vídeos en `materiales/` más sus subidas de apertura; una
  subida que la pasaría es un 413 antes de leerla.
- Prueba: `tests/test_seguridad_trabajos.py` (seis aperturas seguidas → una; tope del día con la cuenta rota;
  opciones coladas en las referencias y el texto; cuota).
- Queda fuera: las llamadas de pago que no son tareas (probar voz, gancho, escenas) siguen sin tope propio por socio;
  las frena el tope de gasto del día.
- Sin comprobar en el servidor: cuánto tarda medir el disco de un socio con muchos vídeos (se mide solo al subir).

## Revisión 27-11 · seguridad 9 (solo nota)

- El estudio baja `main` y se reinicia solo: quien pueda subir a `main` ejecuta código en el servidor. La única
  barrera es la protección de la rama en GitHub (revisión obligatoria, sin push directo). No hay cambio de código.

## Revisión 27-11 · A5 cortes y negativas de Claude

- `ClaudeError` es ahora un `LLMError`: una negativa o una respuesta cortada entra en el reintento propio del
  planner (antes lo mataba).
- Una respuesta que muere a medias se apunta como gasto estimado (su entrada + el texto que llegó, ~4 caracteres por
  token), operación «… (cortada)»; nada si murió antes de empezar a responder.
- Plazo total por llamada, contando todos sus reintentos: `deadline_seconds` de la sección (1800 s). Al pasarlo,
  «no respondió a tiempo» (el planner ya no reintenta ese caso).
- Prueba: `tests/test_claude_cortes.py`.
- Sin comprobar en el servidor: que el SDK instalado allí deje leer `current_message_snapshot` al cortarse (si no,
  no se apunta nada, como antes).

## Revisión 27-11 · A6 perro guardián en la cola en serie

- La cola en serie hace el vídeo en su propio proceso: ahora el guardián también lo vigila (`Guardian.watch_here`).
  Una etapa que pasa su límite (`queue.stage_minutes` + por minuto de vídeo) se corta con una señal al hilo
  principal: el vídeo falla con «cortado por el perro guardián: la etapa … llevaba … h», aviso ✂, y la cola sigue
  con el siguiente. En el mismo proceso no hay salida que oír, así que solo cuenta el tiempo de la etapa. No
  funciona en Windows (sin SIGUSR2): allí sigue como antes.
- Prueba: `tests/test_guardian_serie.py`.

## Revisión 27-11 · A7 cortacircuitos

- Guarda lo que pasa en `out/_cortacircuitos.json` (últimas 3 h), así que una ronda nueva del vigilante se acuerda.
- Salta con: el mismo fallo del programa en 2 vídeos o 3 veces en uno; cualquier otra excepción con el mismo tipo y
  línea 3 veces en 2+ vídeos, en la etapa que sea (antes solo errores de código); 3 seguidos en la misma etapa (como
  antes); o el 80 % de al menos 6 intentos fallados aunque alguno salga bien. Al saltar empieza de cero.
- Los cortes de red no cuentan, como antes. Ajustes nuevos en `config.yaml` → `queue.breaker_*` (0 apaga).
- Prueba: `tests/test_cortacircuitos_tasa.py`.
- Sin comprobar en el servidor: si el 80 % pausa la cola en noches que hoy salen bien a medias. Para medirlo:
  `out/_cortacircuitos.json` dice cuántos intentos y fallos lleva; si molesta, `queue.breaker_rate: 0`.

## Revisión 27-11 · A8 cerrojos con PID reutilizado

- `.turno-*`, `work/.cola.lock` y `work/<vídeo>/.proceso` guardan «pid:arranque» (la hora de arranque del proceso,
  de /proc). Si el PID vive pero ya es otro proceso (un reinicio reutiliza PIDs), el cerrojo se da por muerto. Los
  cerrojos viejos (solo PID) siguen valiendo.
- Un turno de más de 24 h caduca, diga lo que diga (ninguna etapa dura eso con el guardián). La cola no caduca por
  edad: el vigilante la tiene días seguidos con razón.
- Una espera de turno de más de `queue.turn_wait_warn_minutes` (120) se avisa una vez, con quién tiene el turno.
- Prueba: `tests/test_cerrojos_pid.py`.

## Revisión 27-11 · A9 el recorte de pausas no corta voz

- Solo se quita de una pausa larga lo que está en silencio de verdad (ffmpeg `silencedetect`, por debajo de
  `align.silence_db`, -35 dB) y donde Whisper no oyó ninguna palabra, del guion o no. Una frase dicha que no está en
  `guion.txt` se queda entera. Si no se puede saber dónde está el silencio, no se quita nada (aviso en el log).
- Las pausas largas que se quedan se apuntan en `work/<vídeo>/pausas.json`, para que la alineación no se repita en
  cada vuelta por ellas.
- Lo que queda de una pausa larga es una opción: `align.pause_keep_seconds` (1 s, como hasta ahora; 4 para
  respetar las pausas hechas a propósito). No lo he cambiado porque cambia lo que sale en pantalla.
- Cada voz nueva deja su propia copia: al subirla desde el estudio, `voz.original.mp3` pasa a ser esa voz; la
  anterior se guarda en `voces-anteriores/` (las 3 últimas) y se borra lo que salió de ella (`voz.sin-pausas.mp3`,
  `voz.palabras.json`, `voz.error.json`, `voz.genaipro.json`). Una voz sintética nueva también borra las copias de
  la anterior.
- Prueba: `tests/test_pausas_reales.py`; las de `tests/test_align.py` usan ahora una voz con silencio de verdad.
- Sin comprobar en el servidor: el umbral de -35 dB con las grabaciones reales (una con mucho ruido de fondo no
  tendría «silencio» y no se le quitaría ninguna pausa: el log lo dice; `align.silence_db: -30`).


## Revisión 27-11 · A10 una grabación tuya nunca se toma por voz sintética

- Confirmado en el código: «sintética» se deducía de que existiera `voz.genaipro.json`, aunque la voz fuera una
  grabación subida después. Ahora la voz es sintética solo si ese registro es al menos tan nuevo como la voz (la
  original, si el recorte de pausas hizo copia); lo recordado de una vuelta anterior vale solo para esa misma voz.
- Al reescribir el guion se borran también las copias de la voz anterior.
- Prueba: `tests/test_voz_grabada.py`.

## Revisión 27-11 · A11 el aviso de fallo dice lo que pasó

- `pipeline/aviso_fallo.py`: el aviso «❌ Falló» lleva el tipo de error, la etapa de ESTE intento (la de
  `current.json` solo si es de este proceso; si no, «antes de la primera etapa»), el número de intento (seguidos y de
  hoy), lo que costó y duró el intento, y cuándo es el siguiente (en 1 min, en 6 h, mañana por el tope del día, o
  «Reintentar» si no hay vigilante).
- No sale para esperas (tope de gasto, cuota, una API sin saldo) ni para reinicios: `main.is_failure`.
- El mismo fallo del mismo vídeo (tipo, etapa y texto sin números) en 12 h se manda una vez
  (`out/_avisos_fallo.json`).
- Prueba: `tests/test_aviso_fallo.py`.

## Revisión 27-11 · A12 gasto que no se contaba

- Voz de AI84 sin precio (`tts.ai84_usd_per_1k_credits` sin poner): se apunta con sus créditos y «unpriced», con
  aviso en el log, en vez de como gratis.
- Búsquedas de Serper (fotos en la búsqueda y en el relleno, verificación): se cuentan y se apuntan a
  `budget.serper_usd_per_search`; sin precio, con su número y «unpriced».
- El trabajo propio del estudio y del vigilante (radar, ideas, borradores: vídeos «_…») ahora respeta el tope del
  día antes de cada llamada de pago.
- Los cortes de Claude se apuntan desde A5.
- Prueba: `tests/test_gasto_sin_contar.py`.
- **Falta un dato tuyo**: el precio de AI84 (por 1000 créditos) y el de una búsqueda de Serper según tu plan. No los
  he puesto porque no los sé; hasta entonces el gasto sale con su cantidad y sin dólares.

## Revisión 27-11 · A13 libros de costes y de cuota con varios procesos

- `costs.json` (gasto de cada vídeo) y `cache/ytapi/quota.json` (cuota de la API de YouTube) se leen y reescriben
  bajo un cerrojo de archivo (entre procesos, no solo entre hilos), y se escriben con un temporal propio de cada
  proceso. Antes, con varios vídeos y el estudio a la vez, se perdían apuntes (1 600 unidades gastadas, 604-714
  apuntadas).
- Prueba: `tests/test_libros_varios_procesos.py` (cuatro procesos escribiendo a la vez: no se pierde ninguno).
- En Windows el cerrojo solo es entre hilos (no hay flock), como antes.

## Revisión 27-11 · A14 la puerta del despliegue

- Un nombre mal importado de nuestro propio código dentro de una función (`from .x import nombre_que_no_existe`)
  ya no pasa la puerta: se mira al importar todo, no cuando esa línea se ejecuta.
- Si el commit nuevo cambia `requirements.txt` y le falta una dependencia, la puerta la instala antes de bajar el
  código. Si no se puede, sigue con el código de antes, avisa y lo reintenta a los 30 min (no lo marca como malo).
- `deploy.require_ci` (apagado): solo se despliega un commit con la CI de GitHub en verde. Si está en rojo, no
  entra; si aún corre, espera. Apagado, la CI de cada commit se apunta en `out/_puerta.json` («ci»), así puedes ver
  cuántas veces habría esperado antes de encenderlo.
- La CI instala `anthropic` y ejecuta el camino de Claude con la librería de verdad (`tests/test_claude_sdk.py`).
  La prueba de extremo a extremo sigue con deepseek-flash.
- Pruebas: `tests/test_puerta_ci.py`, `tests/test_claude_sdk.py`.
- Sin comprobar en el servidor: que el servidor llegue a api.github.com (si no, la CI sale «desconocido» y con
  `require_ci` encendido no se desplegaría nada: no lo enciendas sin mirar antes `out/_puerta.json`).

## Revisión 27-11 · A15 ficha de intentos por vídeo

- `pipeline/intentos.py`: cada intento de un vídeo se apunta al terminar (bien, con error, en espera o
  interrumpido) en `work/<vídeo>/intentos.json` (los 50 últimos): hora, estado, etapa, error, segundos, dólares (lo
  apuntado en el libro de costes desde que empezó) y GB de proxy (lo que el registro de descargas dice que pasó por
  el proxy desde entonces).
- En la página del vídeo, debajo de las etapas: «Intentos: N · M sin terminar bien: X min y Y $ perdidos», y cada
  intento desplegable, el más nuevo arriba. Revisado en escritorio y móvil, sin errores de la página.
- Prueba: `tests/test_ficha_intentos.py`.
- Sin comprobar en el servidor: con vídeos reales (los intentos de antes de este cambio no salen: la ficha empieza
  vacía).

## GTA 6: catálogo de misiones (28-11)

- `pipeline/catalogo_juego.py` + `python main.py --catalogo-juego gta6`: baja de la GTA Wiki (gta.wiki, página
  «Missions in GTA VI») cada misión con su capítulo, quién la da y qué pasa en ella → `datos/juegos/gta6.json`.
  Hoy: 92 misiones de historia (todas con descripción) y 71 secundarias (la wiki no las describe: solo nombre y
  quién las da).
- Licencia de la wiki: CC BY-NC-SA 3.0 (no comercial). Por eso el catálogo vive solo en el servidor (`datos/` está
  en .gitignore: nunca en este repositorio público) y solo lo lee el planner para reconocer la misión; nunca sale en
  pantalla, en títulos ni en descripciones. Decisión del dueño (28-11): guardarlo todo, descripciones incluidas.
- Con `juego.catalogo: gta6` en el canal, el planner recibe todas las misiones: si una frase cuenta lo que pasa en
  una misión (la nombre o no), su primera búsqueda es «GTA 6 <misión> mission walkthrough no commentary». Hay vídeos
  de sobra: unos 20 por misión (p. ej. «Gone Fishing»: walkthroughs de 10-37 min) y walkthroughs del juego entero.
- Encendido en `leonida-echt` (pedido por el dueño). Un canal creado desde el estudio cuyo tema nombra GTA 6 / GTA VI /
  Leonida lo enciende solo (`pipeline/canal_juego.py`): así el canal del compañero lo tiene sin tocar nada.
- Si falta el catálogo, se baja la primera vez que hace falta; si no se puede, el vídeo sigue sin él (aviso en el log).
- Medirlo: el mismo guion con y sin (`juego: {catalogo: ""}` en el config.yaml del vídeo lo apaga) y comparar en
  Puntería los planos con gameplay de la misión correcta.
- Coste: unos 11 000 tokens más por tanda del planner de planos; con Haiku y la caché del prompt, céntimos por vídeo.
- Prueba: `tests/test_catalogo_juego.py` (con una página inventada: el texto real no entra en el repositorio).
- Sin comprobar en el servidor: que llegue a gta.wiki (aquí sí); con vídeos reales de leonida-echt.

## Revisión 27-11 · C1 un 502 o un corte no pierde el clip

- La lista de HLS y su segmento de arranque se piden otra vez ante un fallo pasajero (502/503/504 del túnel, conexión
  cortada, tiempo agotado), como ya se hacía con los segmentos: `hls_segment_retries` (2).
- `_range_get` (rangos de bytes) reintenta en la misma sesión `sourcing.youtube.range_retries` (2) veces y pide solo
  los bytes que faltan. Un rechazo (403/404/410) nunca se reintenta ahí: refresca los enlaces quien llama, como antes.
- Prueba: `tests/test_descargas_reintentos.py`.
- No cambiado: si el tramo HD falla de verdad tras sus reintentos, el plano sigue contando como fallido en ingest.

## Revisión 27-11 · C2 las ventanas de 360p ya no estropean los rangos de bytes del vídeo

- Los rangos de bytes solo leen formatos DASH de solo vídeo (`bv`, `[acodec=none]`): `bv*` prefería el 18 (360p con
  audio, sin índice), salía «sin índice» y se cerraban los rangos del vídeo entero.
- El «sin índice» se apunta por (vídeo, tipo de formato: a360/hd/hdav/au): un 360p sin índice ya no apaga los rangos
  del HD del mismo vídeo.
- Prueba: `tests/test_rangos_formato.py`. Para probar la ventana de 360p con la sonda:
  `python -m pipeline.sonda_rango <vídeo> --formato "bv*[height<=360][vcodec^=avc1]/bv*[height<=360]"`.
- Solo afecta a quien tiene `sourcing.youtube.byte_ranges: true` (apagado por defecto).

## Revisión 27-11 · C3 un fallo de HLS que no es un rechazo ya no pierde el clip

- Si el tramo por HLS falla por algo que no sea un rechazo (403, bot, inicio de sesión, 429) ni un vídeo que ya no
  existe —el corte local de ffmpeg, una lista vacía, un 502 tras sus reintentos, un tiempo agotado—, el tramo sigue
  por rango de bytes y luego entero, como cuando no hay HLS. Los rechazos suben como antes: los lleva la rotación de
  sesión.
- El registro de la descarga dice «HLS falló (…): pruebo por rango o entero».
- Prueba: `tests/test_hls_caida.py`.

## Revisión 27-11 · C4 un clip con el audio o el vídeo cortados ya no se publica como bueno

- `fileio.media_problem` mira la duración de cada pista pedida, no solo la del archivo (que es la de la más larga):
  2,55 s de audio en un clip de 4,5 s pasaban y se reutilizaban de la caché. Si se pidió sonido, exige pista de audio.
  Los tramos con sonido (HLS, rango, corte) lo piden.
- Un segmento HLS o un rango de bytes que llega más corto que lo que anunció el servidor (Content-Length /
  Content-Range) se pide otra vez (en el rango, solo lo que falta).
- `urllib3>=2` en requirements.txt (la 1.x no avisaba de una respuesta más corta que su Content-Length).
- Prueba: `tests/test_clips_cortados.py` (clips de verdad hechos con ffmpeg).
- Sin comprobar en el servidor: qué urllib3 tiene instalado (`pip show urllib3`; la puerta del despliegue instala
  requirements.txt cuando cambia, desde A14).

## Revisión 27-11 · C5 tras rotar de sesión, los enlaces de la sesión nueva

- Antes del rango de bytes y de la descarga entera se piden los enlaces de la sesión viva (solo se vuelve a extraer si
  la sesión cambió, p. ej. por un «bot» durante el intento por HLS). Antes se usaban los viejos: un 403 pagado seguro.
- Un 403 sobre enlaces de una sesión que ya no es la del vídeo no cuenta para apagar las descargas enteras
  (`_whole_403 >= 2`) el resto del proceso. Solo con proxy residencial (sin él no hay sesiones).
- Prueba: `tests/test_enlaces_tras_rotar.py`.

## Revisión 27-11 · C6 el sonido de un tramo es la pista original, no la doblada

- Cuando el vídeo marca una pista de audio original (yt-dlp: «original» en format_note, language_preference 10), las
  dobladas y autodobladas no entran en la elección de formato (`selectable` → `original_sound`). «wa» (el peor audio)
  elegía la autodoblada también por idioma: todas las declaraciones de `quotes.py` y `expediente.py`.
- Sin pista original marcada (la mayoría de vídeos, de un solo idioma) no cambia nada.
- La descarga por ffmpeg (sin proxy residencial) pide «ba», que yt-dlp ya ordena por idioma: no tenía el fallo.
- Prueba: `tests/test_pista_original.py` (con la elección real de yt-dlp).

## Revisión 27-11 · C7 resolución antes que fps y códec (opción, apagada)

- Confirmado: `cap_fps` pone `[fps<=30]` delante de todas las resoluciones (una fuente a 60 fps baja a 480p30) y el
  avc1 delante de la resolución (`hd` se queda con el 360p si es el único avc1 aunque haya 720p en otro códec).
- `sourcing.youtube.resolution_first` (apagado): ordena por franjas de altura (720, luego 480…) y dentro de cada una
  avc1 y 30 fps primero. Apagado porque sube los GB de proxy (720p60 es el doble que 480p30) y cambia lo que sale en
  pantalla. Medirlo: una noche con y otra sin, `python main.py --youtube-stats 1` (GB y alturas de los tramos).
- Prueba: `tests/test_formato_60fps.py` (elección real de yt-dlp).

## Revisión 27-11 · C8 un vídeo rechazado por «bot» no se paga en cada plano

- «bot» entra en `_blocking_refusals`: por el proxy residencial, durante las horas de su rechazo
  (`refused_hours_residential`, 3), los planos que lo eligieron pasan a su siguiente candidato sin pedir nada a
  YouTube. Antes cada plano pagaba otra extracción y otra descarga.
- Prueba: `tests/test_rechazo_bot.py`.

## Revisión 27-11 · C9 el techo por hora y los tramos que reutilizan extracción (opción, apagada)

- Confirmado: con 3 unidades por tramo, las 1 500 peticiones/hora son 500 tramos/hora para toda la máquina.
- `sourcing.youtube.reused_download_units` (apagado: 3, como cualquier descarga): lo que cuesta un tramo que reutiliza
  la extracción ya hecha (solo bytes del servidor de vídeo). Apagado porque cambia el ritmo de peticiones a YouTube.
  Medirlo antes de bajarlo a 1: bots y 429 por hora con `python main.py --youtube-stats 1`.
- Prueba: `tests/test_presupuesto_tramos.py`.

## Revisión 27-11 · C10 un 502 del túnel: otra vez en la misma sesión, y sin gastar rotaciones si el proxy está caído

- Un 502/503 al abrir el túnel del proxy residencial se reintenta una vez en la misma sesión antes de rotar (la mayoría
  pasan). Si fallan así `tunnel_down_sessions` (3) sesiones distintas en 5 minutos, el proxy entero no responde: el
  vídeo espera unos minutos (ProxyDown, como con el proxy de casa) y no se gastan más rotaciones.
- Prueba: `tests/test_tunel_502.py`; `tests/test_residential_bot.py` actualizado a este orden.

## Revisión 27-11 · C11 vídeo entero una sola vez, tramos al final del vídeo y causas de los fallos

- Un tramo sin sonido («hd») se corta del vídeo entero ya bajado con sonido («hdav») en vez de bajar el mismo vídeo
  entero otra vez. Al revés no se puede (al «hd» le falta el audio): si «hd» llega primero, «hdav» sigue bajándolo.
- Un tramo que pasa del final del vídeo se pide hasta el final (los 2,5 s que hay), en vez de rechazarse por corto.
- Los resúmenes del propio programa («no eres un bot», «descartado», el túnel del proxy, segmentos incompletos,
  formatos sin índice…) tienen causa en el registro de descargas en vez de «other». Solo cambia la causa del
  registro: lo que decide reintentos y rotaciones no cambia.
- Pruebas: `tests/test_entero_y_final.py`, `tests/test_causas_propias.py`.
- No comprobado: los 80 mensajes reales del servidor; he clasificado los que escribe el programa. Para ver los que
  sigan en «other»: `out/<vídeo>/…/youtube_downloads.jsonl`, campo «cause».

## Revisión 27-11 · D1 un plano sin imagen ya no repite el clip de al lado desde el segundo 0

- El préstamo de metraje (`fill_empty_shots`, el camino por defecto) cuenta los usos de cada archivo en todo el
  montaje, no por pasada (las tres pasadas, de 2, 5 y 6 usos, empezaban de cero: un clip llenó diez huecos seguidos),
  y nunca presta el archivo del plano que tiene pegado delante o detrás.
- Un donante más largo que el hueco presta sus últimos segundos (`media.start`, nuevo en el esquema y en Remotion:
  BRoll, ArchiveFootage, FramedCard), no los mismos del principio.
- QA suma los planos seguidos del mismo archivo: si pasan del tope de un clip de terceros, bloquea («el mismo clip
  N s seguidos»); y bloquea un préstamo que pediría más segundos de los que tiene su clip.
- Cambia lo que sale en pantalla, pero es arreglar un fallo del camino por defecto (el plan lo marca así): un hueco
  que solo tenía al lado el clip del vecino ahora se queda para la pizarra o el siguiente relleno.
- Prueba: `tests/test_prestamos_vecinos.py`; `tests/test_qash_style.py` y `tests/test_agrupar.py` dan a cada plano
  su propio archivo (en un vídeo real cada plano tiene el suyo).

## Revisión 27-11 · D2 el préstamo de metraje mira de quién es el clip

- `fill_empty_shots` (el préstamo por defecto) aplica la misma regla que el tope de texto (`lendable`, antes
  `may_lend` solo dentro de `limit_text`): con ideas, un hueco solo toma un clip de su idea o de una idea de ambiente
  de la misma persona (o del mismo capítulo si no hay persona); nunca el clip de una idea literal de otra cosa («boda
  2023» en un plano de ambiente), nunca a quien el plano no debe enseñar, nunca de otra época. Sin ideas, como antes.
- Los nombres se comparan por palabras y sin acentos (`same_people`): «Simone» es «Simone Biles». Admite otros
  nombres de cada persona (`aliases`) para cuando estén en people.json.
- Prueba: `tests/test_prestamo_de_quien.py`.

## Revisión 27-11 · D3 el gancho no se queda en texto mientras haya algo de su protagonista

- En el gancho, cuando no queda ningún clip que se pueda prestar: primero uno ya usado en el gancho (nunca pegado a
  sí mismo); luego cualquier clip juzgado donde salga su protagonista, aunque sea de una idea literal o de otra época;
  luego una foto suya. Solo si no hay nada de eso se queda en texto.
- Los nombres se comparan por palabras (D2): «Simone» y «Simone Biles» son la misma persona. people.json no guarda
  hoy otros nombres; `same_people` los acepta cuando los tenga.
- Prueba: `tests/test_gancho_sin_texto.py`; `tests/test_text_limit.py` actualizado (antes el resto del gancho se
  quedaba en texto a propósito).

## Revisión 27-11 · D4 el tope de texto y las pizarras

- Ninguna pizarra dura más de `timeline.board_max_seconds` (3 s): `chalkboards` juntaba planos en pizarras de hasta
  6 s sin mirar el ajuste. Un tramo largo sale en varias pizarras, cada una con lo que se dice entonces.
- El texto de una pizarra (línea de la idea, dato, rótulo) se corta entre palabras, nunca a media palabra.
- Sin línea de la idea, un plano que es solo un trozo de frase («Y», «en Spring») enseña las palabras de la frase
  entera a la que pertenece.
- Con el tope gastado y nadie que pueda prestar por la regla de siempre, el hueco toma un clip neutro del vídeo (de
  una idea de ambiente, nunca de una literal ni de quien no debe salir) antes de quedarse en texto. Lo que aún pase
  del tope se cuenta y se dice en el log («N por encima del tope»). Los rótulos leídos se quedan en texto, como antes.
- Prueba: `tests/test_tope_texto_real.py`.

## Revisión 27-11 · D5 ningún clip normal en tarjeta pequeña de serie

- `timeline.card_share` pasa de 0.25 a 0 de serie (en config.yaml y en el código): metía 1 de cada 4 clips en tarjeta
  enmarcada, con 72 saltos entre tarjeta y pantalla completa en un vídeo. En el servidor ya estaba a 0 (lo pusiste
  tú): allí no cambia nada. Los canales que fijan el suyo (aviación, instrumentos y megaproyectos a 0.1) lo conservan;
  las fotos y los clips verticales siguen enmarcados.
- Prueba: `tests/test_tarjetas_de_serie.py`.

## Revisión 27-11 · D6 las recetas encienden lo que necesitan

- `persona` y `suceso` encienden `planner.ideas`: `literal_ambient`, `ambient_photo_first`, el tope de texto por
  persona y `cobertura` solo funcionan con ideas, y sin ellas no hacían nada.
- Si el canal, la serie o el vídeo apagan `planner.ideas` bajo una de esas recetas, falla diciéndolo
  (`recetas.check`), en vez de aplicar media receta en silencio.
- `agrupar.SYSTEM` ya no le dice al modelo que una idea literal sin su clip «se queda en texto».
- Ningún canal tiene receta todavía (eso lo decides tú tras ver un vídeo de prueba), así que esto no cambia nada
  hasta que pongas una.
- Prueba: `tests/test_recetas_completas.py`.

## Revisión 27-11 · D7 el orden del relleno (opción, apagada)

- Confirmado en el código: en canales que no son de persona, el stock de Pexels sin juez va antes que el clip y la
  foto del protagonista; la foto del protagonista entra sin juez; el clip del protagonista que rellena solo pasa por
  el juez si es un «momento» o con `judge_filler` (que en el servidor tienes encendido); y la época de las fotos se
  busca pero no se comprueba.
- `fallback.protagonist_first` (apagado): el orden del objetivo — el clip del protagonista y luego su foto, los dos
  con el juez (que ve la idea y su época), antes que el stock. Apagado porque cambia lo que sale y añade llamadas al
  juez. Medirlo: el mismo vídeo con y sin, en Puntería.
- Prueba: `tests/test_orden_relleno.py` (comprueba el orden en el código; montar la etapa entera con dobles probaría
  los dobles).

## Revisión 27-11 · D8 las medidas de pantalla dicen la verdad, y Puntería sale para todos los vídeos

- `revisor.screen_measures`: la pantalla final ya no cuenta en el total; las tarjetas y paneles sobre un clip
  (datacard, split, stat, pregunta, pizarras, tarjetas de argumento y de cita) cuentan como texto (56 s de tarjetas
  daban 0 %); los gráficos a pantalla completa (mapas, gráficas) salen aparte («Gráficos»); las palabras clave sobre
  metraje prestado siguen contando como imagen.
- «1.ª imagen» es la del primer clip o foto que se ve tras la apertura (una apertura de 15 s ponía 0 s aunque luego
  hubiera 30 s de pizarra), y «Texto 1.er min» es la parte del primer minuto tras ella sin clip ni foto.
- Puntería lista todos los vídeos montados (`work/<vídeo>/timeline.json`) con sus medidas; la nota del revisor solo
  sale donde la hay («—» si no). Antes estaba vacía de serie. Revisado en escritorio y móvil, sin errores.
- Prueba: `tests/test_medidas_reales.py`.

## Revisión 27-11 · D9 antes del juez (en parte; opción, apagada)

- Confirmado: fuera del gancho `judge.rounds_rest: 1` deja que el juez vea tres opciones una sola vez, también en
  las ideas literales.
- `judge.rounds_literal` (apagado: lo mismo que rounds_rest): una segunda hoja de opciones para una idea literal antes
  del relleno. Apagado porque son más llamadas al juez. Medirlo: Puntería del mismo vídeo con 1 y con 2.
- Prueba: `tests/test_rondas_literales.py`.
- No hecho: más vídeos o ventanas por plano (más peticiones a YouTube: es el bloque de descargas y su presupuesto) y
  volver a puntuar con CLIP el `protagonist_pool` para cada plano (hoy ordena con las notas de otros planos: hace falta
  guardar los vectores de cada fragmento, que hoy no se guardan). Lo dejo dicho para decidirlo contigo.

## Revisión 27-11 · D10 una prueba con las ideas, el gancho, el tope de texto y el revisor juntos

- El escenario «ideas» de la prueba de extremo a extremo (planner.ideas + revisor en la cola) comprueba además, sobre
  el montaje real: que las pizarras de planos que debían tener imagen (no los rótulos leídos ni los paneles de cifras,
  que son texto a propósito) no pasan del tope; que el gancho no tiene ninguna; que nunca sale el mismo archivo dos
  planos seguidos; y que las medidas de pantalla salen.
- Prueba: `tests/test_e2e_stages.py::test_every_stage_runs_its_real_code[ideas]`.

## 29-11 · Vídeos hechos que nadie sube (`cleanup.unpublished_days`)

- Antes, la limpieza solo tocaba vídeos marcados como subidos: un vídeo terminado y sin subir conservaba su vídeo
  final, Shorts, clips y render para siempre.
- `cleanup.unpublished_days` (sin poner = nunca): pasado ese número de días desde que se hizo el vídeo final, un vídeo
  sin marcar como subido pierde los mismos archivos pesados que uno subido (`borrado.json` con «hecho hace N+ días y
  sin subir») y cuenta como hecho, así que no se vuelve a hacer. Un vídeo sin vídeo final no se toca.
- Se activa en el `config.local.yaml` del servidor con `cleanup: {unpublished_days: 14}`. Prueba:
  `tests/test_housekeeping.py::test_finished_videos_never_uploaded_go_after_cleanup_unpublished_days`.
- Sin comprobar sin el servidor: cuánto libera de verdad.

## 29-11 · Lo que no se limpiaba en el servidor

Medido en el servidor: 454 GB ocupados; `out` 199 GB (`video-final` 115, `video-limpio` 77), `work` 144 GB
(`render` 93, `audio` 17, `media` 10, `media_fallback` 8, `media_dub` 8), `cache` 57 GB, con `cleanup.after_video: true`.

- Los doblajes nunca pasaban por `after_video` (iban por `dub.run`): ni su render ni, en el original, los clips y el audio
  que se guardan para doblar. Ahora pasan.
- `media_dub` (los clips ajustados de un doblaje) entra en `HEAVY`.
- `--limpiar` pasa además la limpieza de fin de vídeo por todos los vídeos terminados (`housekeeping.finished_leftovers`)
  para lo que quedó de antes. Se salta los que están a medias o renderizándose (`.haciendo`) y no borra ningún vídeo final.
- Sin tocar: `work/*/audio` de vídeos sin doblaje y `video-limpio.mp4` (de él salen los Shorts) se quedan hasta que el
  vídeo se limpia por subido o por `cleanup.unpublished_days`.
- Sin comprobar sin el servidor: cuánto libera `--limpiar` de verdad.

## 29-11 · Una espera del proxy pausaba la cola entera

- En el servidor, tres vídeos esperaban al proxy residencial (ProxyDown, salida 75) y la cola se pausó sola, como si el
  programa tuviera un fallo: «el mismo error del programa en 3 vídeos». Al cerrarse, cada proceso imprimía «terminate
  called without an active exception»: un hilo nativo abortaba el cierre del intérprete y la cola veía un aborto, no el 75.
- Los procesos que esperan (cuota, proxy, YouTube, gasto, saldo) salen con `os._exit` tras vaciar la salida (`main.wait_exit`).
- `main.exit_status`: un proceso que en este intento dejó escrita su espera (`.espera-cuota`) y luego murió de otra forma
  cuenta como espera, no como fallo, y no cuenta para el cortacircuitos.
- Prueba: `tests/test_espera_no_es_fallo.py`. Sin comprobar sin el servidor: qué hilo nativo aborta al cerrar.

## Revisión 27-11 · Bloque E («material primero»): puntos 1, 2, 4, 6 y la cola

- **E1 · Idioma.** Cada fuente del expediente guarda su código de idioma (`language`) aparte de cómo se sacaron las
  palabras (`subtitles`: «subtítulos», «transcrito (…)» o el código). Los subtítulos del análisis, sin idioma propio,
  lo deducen de las palabras (`doblaje.language_of`). A Whisper solo le llega un código de dos letras o nada
  (`expediente.language_code`). Los expedientes viejos se leen igual. Una declaración con idioma desconocido usa su
  traducción al doblar. Prueba: `test_expediente.py::test_the_language_code_travels_apart…`.
- **E2 · Frases más largas que el tope.** `bloques.check` recorta la frase y su traducción en la misma proporción que el
  clip (`leading_words`, la entera en `saidFull`). `best_match` ya no lee más allá de las palabras del clip, y la
  comprobación del montaje acepta frases de 2-3 palabras (`min_words=2`; el gancho clásico sigue en 4).
  Prueba: `test_bloques.py::test_a_statement_longer_than_the_cap…`.
- **E4 · Fallar antes de gastar.** `montaje_mf.run` comprueba, antes de bajar nada: la voz del narrador, las voces de
  doblaje, el tope de clip (≥ 6 s, `material_first.min_cap_seconds`; también antes de pagar los bloques) y que cada
  puesto narrado tenga secuencias. Tras bajar, que cada puesto tenga alguna antes de pagar la voz.
  Prueba: `test_montaje_mf.py::test_what_would_fail_late…`.
- **E6 · Cortes viejos.** Los cortes se nombran por clip, desplazamiento y duración (`cut_name`), y los tramos bajados por
  fuente, inicio y duración. Prueba: `test_montaje_mf.py::test_a_second_montage_never_reuses…`.
- **E5 · En la cola, con estado en disco** (`pipeline/material_cola.py`, `work/<vídeo>/material_primero.json`).
  - El estudio solo pide el paso.
  - El vigilante lo hace en un hilo propio, de uno en uno: con el turno de descargas para expediente y montaje, con un
    plazo por paso (`material_first.limit_minutes`: 90/30/240 min) y con aviso si falla o se pasa del plazo.
  - El dueño del estado es el proceso del paso, que apunta él mismo cómo acabó, aunque el vigilante se reinicie.
    Un paso cortado por un reinicio vuelve a la cola, hasta 3 veces.
  - Sin vigilante, el estudio lanza `main.py --material-cola`.
  - La cola clásica nunca toma un vídeo de «material primero».
  - La página distingue en cola, haciéndose, interrumpido y fallo (con su motivo), en cualquier paso.
  - Prueba: `tests/test_material_cola.py`.
- **Sin hacer** (orden del plan): 3, 7-13 y 14, y el top de 3 real que el dueño tiene que ver entero, con la
  comprobación de servidor del plan.
- **Sin comprobar sin el servidor:**
  - que Whisper acepta el código en un clip real;
  - cuánto tarda cada paso frente a su plazo;
  - que el turno de descargas no frena la cola clásica más de lo razonable (el montaje lo tiene durante todo el paso,
    también durante el render).

## 8-12 · Tema «recortes» (adelantado a petición del dueño)

Referencia: un vídeo de mapa sobre la compra de Alaska (1867) que pasó el compañero de los vídeos de asesinatos.
Hecho como tema nuevo del Atlas escrito por la IA (`--atlas-guion` / cola con `visual.engine: storyboard`):

- `theme: recortes` (remotion/atlas/theme.ts, `RECORTES`): papel gris claro, tinta casi negra, mostaza `#D8B345`;
  papel arrugado por encima de todo (remotion/data/papel-recortes.jpg, `scripts/atlas/papel_recortes.py`).
- Escena `atlas-engraved-map`: Mercator en vectores (Natural Earth 50m) con mar rayado, anillos de costa, tierra
  rayada, costa de plumilla, rejilla discontinua, regiones en mostaza con rayado cruzado, puntos con cinta mostaza,
  cintas sueltas, nombres de país y mar, rutas y círculos a rotulador; cámara por keyframes y `continuous`.
- Superposiciones: `fig-card` (FIG. NN, a máquina), `ransom` (letras recortadas), `scribble` (texto, círculo,
  subrayado, flecha), `sticker` (reloj, documento con pluma, chincheta, foto en b/n), `clipping` (periódico).
- `npm run atlas:data -- state <país> <región>`: silueta de un estado o provincia (Natural Earth admin-1 10m).
- El canal lo elige con `visual: {engine: storyboard, theme: recortes}`: la IA recibe las reglas del tema y todas
  las escenas salen en «recortes» aunque devuelva otro tema (`atlas_guion.apply_theme`).
- Prueba: `storyboards/recortes-alaska.json` (42 s, muda) → out/recortes/recortes-alaska.mp4.

Entre clips (vídeos con metraje): `graphics: {map_style: recortes}` (apagado por defecto) convierte cada gráfico
«map» que el grafista ya elige del guion en un mapa grabado (`pipeline/recortes.py` → `remotion/components/graphics/
Recortes.tsx`, que monta la escena del Atlas con `EmbeddedAtlasScene`). Se mide mirando el gráfico en el vídeo o con
la composición Showcase (out/recortes/clip-ruta.png).
`graphics: {style: recortes}` (apagado por defecto) mete el tema entero: además de los mapas, «news», «press» y
«article» salen como recortes de periódico (la foto de la persona en pegatina) y dos tipos nuevos que la IA sólo ve con
este tema: «hora» (reloj; la hora tiene que estar dicha) y «documento» (papel con pluma). Vista previa:
out/recortes/piezas.json en la composición Showcase (pieza-150/330/510/690.png). Fuentes nuevas sólo para este tema: Special Elite, Permanent Marker, Oswald y
DM Serif Display (la regla de tres familias sigue para papel y noche).

## 10-12 · Piezas al estilo de los explicadores de mapas (todas apagadas por defecto)

Del paquete de mapas que pasó el dueño se pasa a código sólo lo que mejora lo nuestro, cada cosa como opción apagada.

1. **Relieve sombreado bajo los mapas de papel.** `npm run atlas:data -- hillshade <id> <bbox> [zoom]`
   (scripts/atlas-data/build-hillshade.ts): teselas de elevación Terrarium (las que ya usamos para el 3D), sombra de
   Lambert con luz del noroeste, llano en blanco, bordes fundidos → `public/atlas-data/hillshade/<id>.png/.json`.
   `atlas-engraved-map` lo pone bajo la tierra (recortado por la costa, multiplicado) con `hillshade.source` o en
   línea `src + bounds`. Opciones: `visual.hillshade` (la IA del Atlas lo pide; `atlas_guion.option_rules`) y
   `graphics.map_hillshade` (el mapa entre clips; `recortes.hillshade`, en caché por recuadro, si falla sale sin él).
   Se mide en Showcase: out/recortes/hs-180.png (Madrid → Valencia: Pirineos, Cantábrica y Béticas visibles).
2. **Foto de archivo + frase palabra a palabra** (`atlas-archive-photo`, remotion/atlas/scenes/vox.tsx): foto a
   pantalla completa que se acerca, frase que entra palabra a palabra y la cifra marcada con el acento.
   Atlas: `visual.archive_photos` ofrece a la IA sólo las fotos de `fotos/` con crédito en `fotos/creditos.yaml`.
   Entre clips: `graphics.photo_phrase` añade el tipo «frase» (pipeline/frase_foto.py): frase literal, cifra escrita
   en ella, foto de Wikipedia de lo que nombra; sin foto no sale. Vistas: out/recortes/vox-120.png, frase-150.png, vox-200.png.
3. **Cifra final** (`atlas-climax`): número gigante con el golpe del sello sobre la escena anterior atenuada (60 %) y
   un círculo que late tres veces donde importa. `visual.climax` da la regla a la IA. El golpe grave va con el
   sonido ligado a eventos (punto 6). Escenas 2 y 3 van en el mismo commit (mismo archivo y registro de escenas).
4. **Efecto maqueta** (`atlas-terrain-3d` → `tiltShift`): desenfoque arriba y abajo (backdrop-filter con máscara)
   que entra según se inclina la cámara; las etiquetas siguen nítidas. `visual.tilt_shift` da la regla a la IA.
   Comparación: out/recortes/maqueta-cmp.png (mitad izquierda sin, derecha con).
5. **Comparar tamaños a la misma latitud** (`atlas-engraved-map` → `regions[].beside` o `moveTo`): la silueta viaja
   por la esfera (tamaño real; en Mercator encoge hacia el ecuador) hasta el lado de la otra región, a su latitud,
   con el punto sacado de la geografía, no escrito a mano. `moveOnSphere` pasa a remotion/atlas/geo/sphere.ts (lo
   usan el mapa de relieve y el grabado). `visual.true_size` da la regla a la IA. Vista: out/recortes/tamano-real.png
   (Groenlandia junto a Argelia).
6. **Sonido ligado a los eventos** (`audio.sfx`, remotion/atlas/sfx.ts): tic en cada punto o cinta que aparece, papel
   en cada corte con fundido y golpe grave (impact) en la cifra final, con los sonidos de pipeline/sfx_synth.py
   copiados a public/atlas-work/<vídeo>/sfx. `visual.sfx: true` (o un volumen) lo enciende en `atlas_guion`.
   Medido con silencedetect: tic 1,0 s (el de 1,05 s se funde), tic 2,0 s, papel 3,0 y 4,5 s, golpe 5,0 s
   (out/recortes/sonidos-eventos.mp3).
7. **Ritmo** (`visual.pacing`): regla para la IA del Atlas (algo nuevo cada 2,5-5,5 s, nunca más de 8 s quieto) y
   el límite de pantalla quieta que se le devuelve baja de 12 a 8 s. El ritmo se mide siempre en el log del
   borrador (`atlas_guion.pacing`: mediana entre cambios, % en 2,5-5,5 s y el tramo más largo).


## 13-12 · gpt-5-mini retirado: el juez y el planner con Claude Haiku

OpenAI retiró `gpt-5-mini` el 11-12-2026: cada llamada da 404 `model_not_found`.

| Punto | Estado | Prueba |
|---|---|---|
| Un modelo retirado no se reintenta | hecho. Ni el juez ni la cola lo repiten. El vídeo queda «modelo retirado» y el aviso dice qué clave cambiar. Antes, el juez mandaba cada plano al orden de CLIP en silencio | `tests/test_modelo_retirado.py` |
| Ruta de Claude del juez y el planner | hecho. Usa `claude.ask_json`: `beta.messages.parse` con el modelo Pydantic (`judge.Verdict`); si el esquema no se acepta, JSON en texto validado aquí. Thinking apagado, esfuerzo bajo, 8000/4000 tokens (el doble si se corta), 2 intentos, timeout 600 s y `max_retries=1`. Opciones `claude_thinking` y `claude_effort`, comentadas para no cambiar claves de caché | `tests/test_claude_vision.py` |
| Precios de Claude | hecho. Salen de `config.yaml` → `anthropic.prices`, con el tramo de más de 100 000 tokens de Haiku. Sin precio: 0 $ y «sin precio» | `tests/test_claude_vision.py` |
| `judge.model: claude-haiku-5-5` | hecho. El planner ya lo usaba desde el 27-11; ahora va con thinking apagado y esfuerzo bajo | — |
| Comparación con vídeos hechos | `python -m pipeline.comparar_modelos claude-haiku-5-5 <vídeo>… [--si]` → `out/_comparar/<modelo>/`. **No se ha ejecutado**: la lanza el usuario | `tests/test_comparar_modelos.py` |

**Cómo medirlo**:
- `comparar_modelos` da la coincidencia y el coste por hoja, por fotograma y por petición, y `desacuerdos.html` para marcar quién acierta;
- en el servidor, `costs.json` de los vídeos nuevos (etapa `judge`, operación `claude-haiku-5-5`).

**Todo lo que mira fotogramas, con Claude (13-12, a petición del dueño)**:
- el índice de escenas (`indice.py`) ya no fuerza gpt-5-mini: usa el modelo del juez;
- la comprobación del cold open (`coldopen.is_competition`) y la revisión de QA (`revision.py`, `qa.review_model`) mandaban el modelo del juez a OpenAI: ahora, con un modelo `claude-…`, van por `claude.vision_json` (el esquema JSON de cada una, comprobado aquí si el API no lo acepta);
- la clave que se exige al juez (`llm.vision_key`) sigue a su modelo: `ANTHROPIC_API_KEY` con Claude;
- `config.local.yaml` que cambia un modelo del repo → aviso al empezar cada vídeo y fila «modelos» en la comprobación. En el servidor tenía `judge.model: gpt-6-luna` y `model_literal: gpt-5-mini`.
- Siguen en OpenAI porque Claude no lo hace: imágenes generadas (`gpt-image-2`) y Whisper de pago (`align.provider: openai`; por defecto es local).
- Pruebas: `tests/test_todo_claude.py`.

El revisor sigue al modelo del juez, así que ahora va con Claude. El modelo del guion y el del director no se tocan.

## 20-12 · Diagnóstico de la VPS (pocos o ningún vídeo): herramientas de solo lectura

- `scripts/vps/estado.py` → `/tmp/estado.txt`: terminados por día (`.stages/render.json`, que sobrevive al borrado
  del mp4), subidos (`publicado.json` → `at`, no la fecha del archivo), calendario, último intento de cada vídeo con
  motivos agrupados (ids y ASIN normalizados; también `out/_cola.md`), reintentos programados frente a aparcados,
  pausas y cuarentenas con su hora, piloto automático (errores de hoy frente a antiguos) y gasto por proveedor y día.
  Prueba: `tests/test_estado_vps.py`.
- `scripts/vps/yt_diag.sh` → `/tmp/yt.txt`: yt-dlp frente a PyPI, deno/node, pausas y cuarentenas, informe de proxy
  de 7 días, causas de fallo de 24 h y errores del log deduplicados.
- Sospechas del código (sin cambiar nada todavía), a confirmar con esos dos informes:
  1. con una sola ruta de proxy, un «no eres un bot» pone toda la cola en pausa 2-3 h (cuarentena de 120 min +
     prueba cada 60 min) y durante 72 h las búsquedas solo van por la API;
  2. `YouTubeBlocked` cuenta como ERROR en la cola (`main.py` run_queue): suma reintentos y el tope diario, y el
     cortacircuitos puede dejar `out/_pausa`, que no se quita sola;
  3. un «no eres un bot» por vídeo antes del corte apunta el vídeo fuente en `.rechazados.json` (7 días sin proxy
     residencial, 3 h con él) y las notas de esos fallos no cuentan como pasajeras (`STALE_NOTES`): planos a fallback.

## 20-12 · La cola parada 8 días: causa y arreglos

- Causa (informes de la VPS, `/tmp/juez.txt`): `out/_pausa` desde el 12-12 12:53. Los vídeos de gimnasia y patinaje
  y `le-vendieron…` se pararon con el freno del juez (`judge.parar_si_rechaza: 60`) porque el juez rechazó de verdad
  el 62-65 % de sus planos; el cortacircuitos lo contó como «5 de 6 intentos fallaron» y pausó la cola sin fin ni
  aviso. El modelo retirado (`model_literal: gpt-5-mini`) solo dejó 4-29 planos por vídeo sin veredicto.
- Arreglos (un commit y un test cada uno):
  1. el cortacircuitos no cuenta «No sigo descargando: el juez rechazó…» (`cortacircuitos.NOT_OURS`) —
     `tests/test_cortacircuitos_contenido.py`;
  2. el freno separa rechazos reales de planos sin veredicto; mismo límite y misma parada, otro motivo, y el
     cortacircuitos sí cuenta el «sin veredicto» — `tests/test_parar_si_rechaza_veredicto.py`;
  3. un Telegram cada `watch.pause_reminder_hours` (24) mientras exista `out/_pausa` (`pipeline/pausa.py`) —
     `tests/test_pausa_aviso.py`;
  4. `YouTubeBlocked` es «espera YouTube» en las dos colas, no ERROR — `tests/test_bloqueo_youtube_espera.py`;
  5. `out/_cola.md` toma la última palabra del proceso («✗ …», «⏸ …») — `tests/test_cola_detalle.py`;
  6. `yt_diag.sh` lee `ok_share` («None bien») — `tests/test_estado_vps.py`.
- Ninguno cambia gasto, peticiones a YouTube, lo que sale en pantalla ni umbrales.
- Pendiente en la VPS (config del dueño): `materiales/gimnasia/config.yaml:12` tiene `model_literal: gpt-5-mini`
  (cambio local, no está en git); `watch.youtube_probe_minutes: 360` → 60; `sourcing.youtube.cookies: fallback` →
  false. Las historias de gimnasia/patinaje necesitan material propio o un guion sobre lo que sí se grabó.
- Pendiente: el fallo de render de Remotion de gym29.

## 21-12 · «Canales» lenta con la cola en marcha

- `/api/canales` tardaba 9-36 s y se guardaba 30 s; un socio vio la pantalla vacía (el esqueleto gris del router).
- Servidor: `web.channels_live` (60 s fresca, 30 min sirviendo la última mientras se rehace; tras un POST tampoco
  espera, `live(wait_on_change=False)`); `warm_channels` la prepara al arrancar el estudio —
  `tests/test_canales_rapido.py`.
- Página: «Cargando los canales…» con la cabecera y las opciones visibles (desactivadas) desde el primer momento; los
  filtros y el orden repintan la última respuesta sin pedirla otra vez; un refresco que falla deja lo que había; el
  router no tapa con el esqueleto una página que ya pintó su propio «Cargando» — `tests/test_canales_cargando.py`.
  Comprobado en Chromium con `/api/canales` retrasado 4 s (`tests/ui`, mock) y `behave.js` sin cambios.

## 21-12 · Canales, Calendario, Inicio y fechas de «Para subir»: lentas por su cálculo

- Datos del servidor: `/api/canales` 14-58 s, `/api/agenda` 41 s, `/api/overview` hasta 30 s y `/api/upload/dates`
  hasta 7,6 s, también con la web priorizada (CPUWeight 800 frente a 60).
- Medición: `scripts/vps/medir_paginas.py` (solo lee; YouTube solo desde la copia).
  - Raíz sintética de 450 vídeos sin carga: `channels_health` 1,7 s.
  - `estadisticas.production` × 325 vídeos se llevaba 1,2 s: leía las etiquetas de «Errores» una vez por vídeo.
  - Le seguían `agenda.videos` (con el `config.yaml` copiado entero para cada vídeo) y el registro de la API leído
    entero.
- Cada archivo se lee una vez y otra solo si cambia:
  - `production`, las etiquetas, cada día de `cache/ytapi/registro-*.jsonl`, el `canal:` de cada config.yaml y los
    segundos de cada etapa (Inicio);
  - resultado: `channels_health` 0,3 s — `tests/test_estadisticas_guardadas.py`, `tests/test_inicio_rapido.py`.
- La lista de vídeos (`web.studio_videos`) se guarda hasta que cambia la firma de sus archivos:
  - la firma es tamaño y hora de los archivos de cada vídeo, más qué ejecuciones siguen vivas;
  - se vuelve a tomar cada 20 s en segundo plano y tras un POST; se rehace si cambió o cada 10 min;
  - una petición solo espera la primera vez, y tras un POST como mucho 3 s;
  - la usan el calendario, «Canales» y las fechas de «Para subir» (propietario y socio);
  - el plan y la reserva se calculan en cada petición, porque dependen de la hora y de `_calendario.json` (un vídeo
    fijado a un día se ve al momento) — `tests/test_lista_guardada.py`.
- Inicio: tras un POST espera como mucho 8 s (`OVERVIEW_WAIT`); si la reconstrucción tarda más, sale la respuesta
  anterior. Se prepara al arrancar el estudio.
- Pantalla:
  - el router dice «Cargando…» con palabras sobre el esqueleto, y a los 8 s «Sigue cargando… no hace falta
    recargar»;
  - el Calendario pinta al volver el último que tenía y lo mantiene si un refresco falla —
    `tests/test_cargando_paginas.py`;
  - Chromium: respuesta de 10 s en `#/calendario` y `#/`; `behave.js` igual que antes.
- Pendiente de medir en la VPS: `cd /opt/video-app/edit-vid3 && .venv/bin/python scripts/vps/medir_paginas.py >
  /tmp/medir.txt 2>&1`.

## 21-12 · Topes en análisis y render, copias ligeras fuera del estudio

- **pati1_4** pasó 8 h en `analysis`: 350 de 635 ventanas con «0 planos guardados», después de que el vídeo entero a
  360p fallara por «no eres un bot».
  - `analysis.give_up_windows` (100): tras tantas ventanas sin bajar ninguna, la etapa se rinde. Si es YouTube quien
    bloquea, lanza YouTubeBlocked y la cola espera.
  - `analysis.fine_max_minutes` (120): pasado ese tiempo no pide más ventanas y monta cada plano con lo que hay.
  - La línea de progreso dice cuántas ventanas se bajaron y cuántas fallaron — `tests/test_analisis_tope.py`.
  - El perro guardián no la cortó porque su límite era 6 h + 20 min por cada minuto del vídeo.
- **gym1.2**: 6 h de render sin escribir nada en el registro, porque `--log=error` no imprime progreso.
  - Ahora Remotion corre con `--log=info` y `render.run_remotion` lee sus líneas «Rendered/Encoded N/M».
  - Cada `render.remotion_progress_minutes` (5) escribe una línea de progreso.
  - `render.remotion_stall_minutes` (20): si pasa tanto sin un fotograma más, corta todo el grupo de procesos.
  - `remotion_timeout_minutes` (360) sigue igual — `tests/test_render_progreso.py`.
  - Comprobado con Remotion 4.0.525 de verdad: sin terminal imprime una línea por fotograma.
- **Copias de 720p**: el estudio (CPUWeight 800) le ganaba a la cola (60), y el `nice` solo cuenta dentro de su
  servicio.
  - `pipeline/previa.py`: las hace el vigilante una a una, con nice e ionice, para los vídeos terminados en los
    últimos 3 días y para las que se pidieron.
  - El estudio solo las pide; si no hay vigilante, las hace él una a una — `tests/test_previa_cola.py`.

## 21-12 · Extracciones de YouTube: vídeo descartado, recuento y banco de «no eres un bot»

- **Punto 5**: si la extracción de un vídeo fuente no pasa, el vídeo se descarta y no se va por tramos.
  - `prefetch_sections` lanza `Refused`; si fue «no eres un bot», además lo apunta en `.rechazados.json`.
  - El análisis da por fallidas todas sus ventanas sin pedir ninguna.
  - Si la extracción fue bien y solo falló el archivo entero, sigue por tramos, como antes.
  - `ProxyDown` y el presupuesto paran la etapa, como antes — `tests/test_extraccion_descarta.py`.
- **Puntos 1, 2 y 4**: `scripts/vps/extracciones.py` (solo lee) dice:
  - cuántas veces se extrae cada vídeo fuente por vídeo hecho;
  - por qué se volvió a extraer uno que ya tenía una buena: otra sesión, otra vía, otra etapa;
  - qué pesa una extracción por destino (página, portada, API, reproductor);
  - si existen archivos de cookies, solo por su nombre — `tests/test_extracciones_vps.py`.
- **Cookies `fallback`, por código**: la reserva solo salta con «necesita cuenta» (`auth`).
  - Con «no eres un bot» hace falta `cookies_on_bot`, apagado.
  - Por el proxy residencial, el «bot» rota la sesión y descarta el vídeo antes de llegar a la reserva.
  - Por eso 0 de 1.029: no es un fallo, es el diseño. No se recomienda usar cuentas de Google.
- **Punto 3**: `python -m pipeline.sonda_bots` (banco, solo metadata) compara el % de «no eres un bot» por cliente:
  - sesión nueva frente a usada;
  - usada tras un bot frente a usada tras un ok;
  - usada sin la página del vídeo, con el `visitor_data` de la propia sesión.
  - Usa sesiones propias, sin rechazos ni sesiones de la cola — `tests/test_sonda_bots.py`.
  - Cuesta unos 0,15 GB de proxy: pendiente de aprobación.
- Datos de la VPS (2 días):
  - 567 vídeos fuente, 2.232 extracciones; 97 % de los MB son la página del vídeo (1,3 MB), también en las fallidas
    (1,49 de 2,47 GB).
  - 209 re-extracciones de un vídeo con una buena, todas en otra sesión, a una mediana de 113 min: la sesión fija dura
    30 min y los enlaces van ligados a su IP, así que reutilizar no las evita.
  - Cookies: hay dos archivos en ~/.config/edit-vid3/cookies; 0 rechazos «auth», así que la reserva nunca tuvo motivo.
  - El banco no corrió: no cargaba `.env` y no veía el proxy (arreglado, `tests/test_sonda_bots.py`).

## 21-12 · Opus 5.6 donde se decide el clic (`creativo`) y en los guiones

- Sección nueva `creativo` en `config.yaml` (`claude-opus-5-6`, `effort: medium`). La usan las ideas (diarias, de
  nicho, del piloto, de simulación y «otro como ese»), los títulos y textos de miniatura, y la revisión del gancho.
  Antes iban con el planner (Haiku, sin razonar). Sin `creativo.model`, vuelven a ir con el planner.
- `guion.model`: de `claude-sonnet-5-5` a `claude-opus-5-6`, y `guion.retencion: true` en todos los canales.
- Siguen con Haiku: planner, juez, verificación de datos, gráficos, descripción y todo lo que mira fotogramas.
- `pipeline/claude.py`:
  - los modelos que no dejan apagar el razonamiento (Opus y Sonnet 5.5/5.6, Fable) ya no reciben `disabled`, que daba
    un 400 al ponerlos en el planner o el juez, y tienen al menos 16 000 tokens de respuesta;
  - `schema_enforcement_failed` cuenta como respuesta no válida: se repite, nunca se usa.
- Precio de `claude-opus-5-6` en `anthropic.prices`. Ninguna etapa se rehace por el cambio de modelo.
- Pruebas: `tests/test_opus_creativo.py`. Sin probar con la API real (el contenedor no tiene `ANTHROPIC_API_KEY`).
- Volver atrás: `creativo: {model: claude-haiku-5-5, effort: none}` y `guion: {model: claude-sonnet-5-5,
  retencion: false}` en `config.local.yaml`. Ojo: si ese archivo ya fija `guion.model`, manda sobre este cambio.

## 21-12 · Movimiento «fluido», gráfico «puntos» y oportunidad en el radar semanal

- `brand.motion: fluido` (apagado; por canal): los gráficos entran por un círculo que se abre con los dos colores de la
  marca y salen con dos bandas diagonales; la cámara no se para; fondo liso, sin cuadrícula. Las frases cinéticas salen
  letra a letra de un desenfoque, con un subrayado a mano bajo la palabra clave (`*así*`). Referencia: un vídeo de
  producto del dueño (se copian las técnicas, no la marca).
- Gráfico `puntos` (apagado: añadir a `graphics.types`): N de M o un porcentaje, un punto por cosa y un contador. Hasta
  24, en línea; más, un graderío; por encima de 500, cada punto vale por varios. Las cifras tienen que decirse en el guion.
- `radar.semanal_huecos: N` (apagado): los N mejores nichos de la semana se miden también en español (`huecos.py`, ~400
  unidades cada uno) y salen ordenados por «oportunidad» (60 % hueco en español, 40 % probado en inglés; saturado o sin
  demanda nunca pasa de 4). Si no llega la cuota, sigue la noche siguiente. Cinco semillas nuevas.
- Pruebas: `tests/test_graficos_puntos.py`. Sin probar con la API real de YouTube (el contenedor no tiene clave) ni en
  un vídeo completo.
- Activado por el dueño (21-12): `fluido` y `puntos` en `canales/gimnasia.yaml`; `radar.semanal: true` y
  `semanal_huecos: 6` en `config.yaml`.

## 21-12 · Transiciones, sonido y música; estudio de canales sin cara con metraje ajeno

- Estudio: 8 guiones enteros con sus tiempos (The Tri Files, Jumpman, Fight Films, IceFlix, CinemaStix, The Iron Historian
  y otros dos) y el montaje y el sonido de 2 (primeros 3 min de `prwDzSGfdm8` y `Fi54FOWFHgI`). El resto del montaje no se
  vio: NexLev llegó a su tope diario de «ver vídeo» y de fotogramas.
- Lo que hacen: casi todo corte seco (~3 s por plano el primer minuto, 3-6 después); la voz se calla ante la narración
  original; una sola cosa concreta a medias desde el segundo 15 hasta el final; cada cifra traducida a algo que se siente;
  la voz deja la frase a punto y la termina el protagonista; golpe grave y silencio en la cifra clave.
- Transiciones (`timeline.key_cuts`, `CutMotion.tsx`): cada corte por lo que cambia ahí (zoom, pull, black, flash, punch,
  whip en tres direcciones con desenfoque solo en la dirección del movimiento). En el arranque, corte seco con un golpecito.
- Sonido: `timeline.reveals` (4 por vídeo, 60 s entre dos): subida, 1,4 s de silencio de la música, golpe grave y la música
  vuelve más alta. El silencio sale del propio golpe (`golpe-revelacion`): moverlo o borrarlo en el editor lo mueve o borra.
  Pops que suben de tono en una fila, golpes y transiciones a distintos tonos, obturador en las fotos.
- Música: un capítulo más largo que su canción sigue con otra del mismo tono (`music_relay`); 5 dB menos donde se entiende
  la voz (`render.music_voice_room`).
- Guion: 4 reglas más en `organizar.RETENTION` y el formato `dimension` («No entiendes lo rápido que es de verdad…»).
- Pruebas: `tests/test_montaje_revelaciones.py`; fotogramas de las 7 transiciones y niveles de la mezcla mirados. Sin
  probar: un vídeo completo del canal ni una escucha (el contenedor no puede oír).

## 21-12 · Declaraciones reales: 4 en gimnasia, también en mitad del vídeo, subtítulos solo si hacen falta

- `canales/gimnasia.yaml`: `quotes.count: 4` (los demás canales, igual que antes).
- `quotes.testimonies` (de serie): si faltan citas literales, quien vivió lo que cuenta el guion contándolo en una
  entrevista. Se busca primero una para el tercio central; 30 s mínimos entre dos (`min_gap`).
- Subtítulos solo cuando habla en otro idioma que el del vídeo (`quotes.subtitles: auto`; idioma según YouTube, si lo da),
  cada línea a su tiempo. Cada doblaje lo decide para el suyo. Si no se sabe el idioma, con subtítulos.
- Fallo arreglado (`timeline.with_moments`): con un momento de sonido original más adelante, la declaración salía varios
  segundos tarde y `voiceGaps` quedaba desordenado (voz descolocada). Con un panel en pantalla, espera a la frase siguiente
  (hasta 12 s) en vez de perderse.
- Sin probar con YouTube ni con el modelo de verdad. Un testimonio se elige por la transcripción, que no dice quién habla:
  conviene mirar los primeros.

## 21-12 · Imágenes repetidas muy seguidas, planos que no son lo que se dice, y escenas dibujadas con IA

Causas encontradas en el código:

1. Un plano sin clip recibía prestado el más cercano (≤ 40 s): solo se evitaban el de antes y el de después, así que
   salía A, B, A. Ahora, primero uno que no se vea a menos de 12 s (`timeline.borrow_apart_seconds`).
2. Un plano devuelto por parecerse a otro, sin sustituto, acababa en ese mismo préstamo. Ahora conserva su clip (`keepOwn`).
3. El detector comparaba el fotograma entero. Con 114 imágenes de prueba (metraje de scikit-video/scikit-image y
   referencias/atlas), casos reconocidos hoy → nuevo: recorte al 85 % 1 → 107, espejo 0 → 109, rótulos encima 9 → 108;
   copia en 360p muy comprimida 114 → 54. Por eso se usan los dos (`pipeline/parecido.py`, ORB + RANSAC).
4. El revisor estaba apagado, y sin `planner.ideas` nunca corregía «no tiene que ver con la frase».

| Qué | Dónde |
|---|---|
| Misma toma a menos de 45 s: se busca otra, y solo entra si el juez la acepta; si no, conserva su clip | `repetidos` en config.yaml |
| Revisor encendido en todos los canales, con otro modelo que el juez; «no tiene que ver» vuelve con ≥ 90 % de seguridad | `revisor` |
| El juez ve hasta 6 opciones (antes 3) fuera del gancho | `judge.rounds_rest: 2` |
| Escenas dibujadas en vídeos de personas reales: sin caras ni nombres, con rótulo, máx. 12 y a ≥ 20 s; nunca para un momento concreto (`broll.moment`) | `imagen_ia`, `pipeline/imagen_ia.py` |
| Al subir, `containsSyntheticMedia` si hay imágenes generadas | `pipeline/youtube_upload.py` |
| «La misma toma muy seguida» en el informe del revisor (solo se cuenta) | `pipeline/revisor.py` |

- `repetidos`, `imagen_ia` y `revisor` no están en la huella de ninguna etapa: no rehacen vídeos a medias.
- Sin medir en un vídeo real: comparar `python -m pipeline.revisor <antes> <después> --base`.

## 22-12 · Copia de prueba: el mismo vídeo con el motor de hoy, al lado del original

`pipeline/prueba.py`. En la ficha de un vídeo hecho, «Copia de prueba» crea `<vídeo>-prueba` con el mismo guion, voz y
ajustes; la cola lo hace. En la ficha de la copia, «Comparar con el original» pasa el mismo revisor por los dos
(repetidos, planos que no encajan, huecos tapados, gasto) → `out/<vídeo>-prueba/prueba.md`. Por consola: `--prueba` y
`--informe-prueba`.

- No sale del servidor: ni subida, ni doblajes, ni Shorts, ni miniaturas, ni calendario, ni compilaciones; tampoco se
  confunde con el original al buscar por título lo ya subido.
- Puede usar los clips del original (`judge.avoid_other_videos` se los prohibía) y los suyos no cuentan como usados.
- Vale solo para vídeos largos con metraje, terminados y con sus archivos en disco.

## 21-12 · Estudio: más rápido y más limpio

- Medido con un estudio de mentira (400 vídeos, 38 canales) en una máquina sin carga; en la VPS está sin medir
  (`scripts/vps/medir_paginas.py`).
- **«Para subir»**: hacía la lista de vídeos y las estadísticas una vez por canal; ahora una vez (`compilacion.status`).
- **`video_folders`**: recorre `materiales/` con `os.scandir`; era casi todo «Ajustes» y «Qué hacer ahora».
- **Respuestas viejas al momento** (`live`, hasta 6 h): salen con la cabecera `X-Estudio-Anterior`, la página enseña
  «Actualizando…» y vuelve a preguntar hasta que llega la nueva.
  - Tras un POST solo se rehacen ya las páginas vistas en los últimos 90 s; el resto, al abrirlas.
- **Miniaturas**: `?w=320|640` (copias en `cache/web_miniaturas`), ETag y 304: antes se bajaban enteras en cada visita.
- **Copia en el navegador** de las páginas principales (24 h, por persona; se borra al salir y tras cada cambio).
- **Aspecto**: menú por secciones que se pliegan, Inicio con el estado en una línea, tarjetas compactas, tipografía y
  colores revisados en claro y oscuro.
- Tests: `tests/test_estudio_rapido.py`, `tests/ui/fresh.js`.

## 22-12 · Los topes del análisis obligaban a repetirlo

- `give_up_windows` y `fine_max_minutes`, añadidos a `config.yaml` el 21-12, entraban en la huella de `analysis`: todo
  análisis anterior pasaba a «anticuado». gym29 y gym1.2 volvieron del render al análisis.
  - Como ya tenían `ingest.json`, la pausa de YouTube tampoco los frenaba (`needs_youtube`).
- Ahora no cuentan (`analysis.without_limits`), ni en la etapa ni plano a plano. Siguen valiendo los análisis hechos
  antes y los del 21/22-12 — `tests/test_analisis_tope.py`.
- **Prueba de YouTube en pausa**: solo se hacía entre rondas de la cola; con un vídeo largo en marcha pasaron 6 h sin
  probar. Ahora va en su propio hilo del vigilante (`ytpause.probe_if_due`), cada `watch.youtube_probe_minutes` (60),
  y al pasar quita la pausa sin esperar a que acabe la ronda — `tests/test_ytpause.py`.

## 27-12 · Radar semanal en recuadros, con las miniaturas de los vídeos virales

- **Formatos**: un recuadro por nicho-fórmula con las miniaturas de sus cuatro mejores vídeos (primero uno por canal),
  sus visitas, cuántas veces superan la mediana de su canal, la fórmula del título y sus cifras. Lo demás, plegado.
- **Vídeos**: todos en un muro, por visitas, por veces sobre su canal o por fecha. Filtros: todos, nuevos, suben, fuertes.
- **«Ideas como este»** en cada vídeo; «Ideas con este formato» solo si el nicho está medido en español.
- Las miniaturas salen de `i.ytimg.com` con el id que ya guardaba el radar: no gasta cuota.
- `niche_ideas`: sin múltiplo conocido, el modelo ya no lee «Nonex su canal» — `tests/test_niche_ideas_sin_multiplo.py`.
- **Más datos**: por qué funciona y títulos en español con la fórmula (del modelo), los tres mejores canales con edad,
  suscriptores, mediana y cómo se mueve; pestaña **Canales** con todo lo medido de cada uno.
- **«Buscar a fondo»** (`--radar-semanal --a-fondo`, `radar.semanal_a_fondo`): busca otros canales que hacen lo mismo que
  los formatos ya encontrados (patrón del título y palabras de un espectador) y las semillas que no tocaban esa semana.
  Vale también con la semana terminada; no pasa de `semanal_units` ni de `keep_for_queue`. Apagado cada semana salvo que
  se active. Falta probarlo con la API de verdad.
- 27-12, más tarde: la búsqueda a fondo queda activada cada semana (`radar.semanal_a_fondo: true`), pedido por el dueño.

## 27-12 · Radar semanal: qué hacer con cada formato (`pipeline/radar_formatos.py`)

- **Acaban de explotar**: canales de menos de 90 días con un vídeo de 100 mil visitas o más; 10 búsquedas de los últimos 30 días.
- **Telegram**: formatos nuevos y canales que explotan, cada uno una sola vez, 5 por pasada como mucho.
- **Copiar formato**: borrador con tema nuevo (título, gancho, estructura, prompt de miniatura) para uno de tus canales.
- **Cómo está hecho y patrón de miniaturas**: una llamada de visión por formato y semana (8), sobre miniaturas y
  fotogramas de `i.ytimg.com`. Los colores se miden; si la herramienta puede hacerlo lo decide `ABILITY`, no el modelo.
- **Cambios** de título y miniatura entre pasadas. **Saturación**: canales que lo hacen este mes en inglés.
- **Idiomas**: español, portugués, alemán y francés para los 3 mejores formatos.
- **Favoritos y descartados**: ordenan, orientan las búsquedas y los lee el modelo que agrupa.
- **Ingresos**: solo con el RPM que escribe el dueño en la página (`out/_radar/rpm.json`, nunca en el repositorio).
- `radar.semanal_units` sube de 20.000 a 30.000 por semana. Todo tiene su tope en `radar:`; con 0 se apaga.
- Tests: `tests/test_radar_formatos.py`. Falta probarlo con la API, el modelo y las imágenes de verdad.

## 27-12 · Tus propias cifras (YouTube Analytics)

| Punto | Estado | Test |
|---|---|---|
| RPM automático | hecho: `pipeline/analitica.py`, una vez al día por canal conectado, 28 días, solo vídeos largos (> 3 min); pide `yt-analytics-monetary.readonly` (solo al dueño: hay que volver a conectar). Lo escrito a mano para un canal manda. Sin permiso o sin ingresos lo dice y no pone cifra | `tests/test_analitica.py` |
| Dónde se va la gente | hecho: la curva llega sola a los 4 y a los 28 días y pasa por `retencion.py`, que ahora señala el segundo de más caída, su frase y su plano; aviso por Telegram y curva en la pestaña «Retención». La API da ~100 puntos por vídeo: en uno de 10 min, la precisión es de ~6 s. No se analiza si el vídeo publicado no dura lo mismo que el montaje | `tests/test_analitica.py` |
| Cambio de miniatura a las 48 h | hecho: `pipeline/rescate.py`; ≤ 0,7x lo normal del canal y al menos 3 vídeos con los que comparar → diagnóstico, 3 títulos y 2 prompts de miniatura. No cambia nada en YouTube | `tests/test_analitica.py` |
| Seguimiento de formatos copiados | hecho: `formato.json` en la carpeta del vídeo; pestaña «Copiados» del radar semanal; lo que te funciona pesa al agrupar. Los borradores copiados antes de este cambio no llevan el formato guardado y no se siguen | `tests/test_analitica.py` |

Sin probar con la API de verdad (aquí no hay claves). En el servidor: `python main.py --analitica`.

## 27-12 · Radar diario: temas que viajan, recién nacidos y más idiomas de origen (`pipeline/radar_diario.py`)

- **Temas viajeros**: vídeos de canales pequeños con 100.000+ visitas en ≤ 45 días en un idioma de `radar.semanal_origen`, buscados en
  los idiomas de los canales propios (`align.language`). Por idioma: cuántos vídeos del mismo tema hay, el mejor y el primero →
  `libre` (0) · `a tiempo` (≤ 3 y ninguno llega a 100.000) · `llenándose` · `tarde` (≥ 8). Solo cuentan los vídeos que de verdad
  están en ese idioma (el que declara quien lo sube): los títulos traducidos por YouTube no son copias. El modelo nombra el tema,
  traduce la búsqueda y elige qué resultados cuentan lo mismo; si no contesta por un idioma, queda «sin medir», nunca «libre».
  Lo abierto se vuelve a mirar cada 4 días. «Hacerlo» escribe un borrador de un vídeo propio (no una traducción) para un canal
  de ese idioma, y luego sale en «Copiados».
- **Recién nacidos**: canales de menos de 90 días, cada día, por visitas por hora. Medidas entre dos lecturas (≥ 12 h); con una
  sola es la media desde que salió el vídeo y la página lo dice. Los nuevos entran en la lista de vigilancia semanal.
- **Más allá del inglés**: `radar.semanal_origen: [en, es, pt, ru]`. Semillas propias por idioma, listas de populares de sus países,
  cada formato con su idioma (sus búsquedas a fondo y su saturación van en él). Los canales apartados por el idioma se vuelven a
  mirar una vez al añadir idiomas: la primera semana gasta más, dentro de `semanal_units`.
- **Cuota**: `radar.diario_units` 3.000 al día como mucho; nunca por debajo de `keep_for_queue`, ni de esas mismas búsquedas.
- Telegram: 3 avisos al día como mucho; cada tema y cada canal, una sola vez (compartido con el semanal).
- A mano: `python main.py --radar-diario`. Pruebas: `tests/test_radar_diario.py`. Sin probar con la API ni el modelo reales.

## 28-12 · Pistas de nichos y prueba de 3 vídeos (`pipeline/radar_pistas.py`, `pipeline/prueba_nicho.py`)

Página nueva «Pistas» (Crecer → Pistas, solo el dueño). Corre cada día desde las 11:00, con 2.000 unidades como mucho
(`radar.pistas_units`) y sin tocar `keep_for_queue`. A mano: `python main.py --pistas`.

| Pista | Cómo se mide |
| --- | --- |
| Cambios de rumbo | canales antiguos de la lista de vigilancia: la mediana de los vídeos nuevos (3+) es 4 veces o más la de los de antes (5+), desde hace ≤ 120 días. El modelo dice si cambió de tema o de fórmula; si no contesta, no se enseña |
| Abandonados | 60 días sin subir y 1.000 visitas al día o más: contador del canal entero, dos lecturas separadas 5 días |
| Pioneros | el primero (visto por el radar) en 2 formatos o temas que luego se llenaron; se enseña lo que sube, tenga las visitas que tenga |
| Wikipedia | artículos con 3 veces o más sus visitas normales de 4 semanas, en los idiomas de los canales propios. No gasta cuota de YouTube |
| De Shorts a largo | Shorts con 500.000 visitas o más; se mide si hay vídeos largos |
| Lo que pide la gente | comentarios que piden algo en vídeos virales (1 unidad por vídeo). Se guardan sin autor |
| Cruces | una vez por semana, una fórmula del radar semanal aplicada a otro tema |

- Las cuatro últimas se miden en YouTube como los temas viajeros (vídeos largos del último año en ese idioma).
- **Prueba de 3 vídeos**: la meta se fija al crearla y no se cambia. A los 14 días: `seguir` (el del medio llega, o uno la triplica),
  `dejarlo` (ninguno llega a la cuarta parte), `cambiar` (entre medias). Usa las curvas de `porque.py`: no gasta cuota.
- Pruebas: `tests/test_radar_pistas.py`. Sin probar con la API de YouTube ni el modelo reales.
- Wikimedia real (28-12, español): los datos se leen bien, pero corta con 429 a quien pregunta deprisa: un segundo entre peticiones,
  reintentos y 6 minutos como mucho (`wikipedia_minutos`). Lo que más sube son casi siempre famosos: el modelo los quita por el título
  antes de medir. Italiano y portugués no se han llegado a leer desde aquí (la IP compartida estaba cortada).

## 28-12 · «Pide 4.00 s de un clip de 2.17 s»: la QA paraba el render en cada reintento y la cola se pausaba

- Causa: al tapar un plano vacío, el montaje presta los ÚLTIMOS segundos del clip de otro plano, y los calculaba con lo que
  dura ese plano, no con lo que dura su archivo. Con un archivo más corto que su plano, pedía segundos que no existen.
- Arreglo (`pipeline/timeline.py`): `clip_lengths` mide los archivos y `footage` nunca cuenta más de lo que tienen, en
  `fill_empty_shots` y `limit_text`. Si ningún clip alcanza, el plano sigue el camino de siempre (otro clip o pizarra).
- Los vídeos ya montados con el fallo no se quedan atascados: `timeline.validate` lo detecta y el montaje se rehace (sin
  buscar ni descargar otra vez). La QA usa la misma cuenta (`past_the_end`).
- Pruebas: `tests/test_prestamos_vecinos.py`. Sin comprobar: por qué aquel archivo era más corto que su plano.

## 28-12 · Un vídeo de dos personas también es un vídeo de personas: nada de stock sin mirar

- Diagnóstico de un vídeo de rivalidad: 59 planos de vídeo de Pexels y 10 de foto, y el 30 % de los planos con relleno sin
  juzgar. El formato deja `subject` vacío (son dos) y, sin una foto recortable, el relleno lo trataba como un vídeo sin
  personas. Confirmado en el servidor: ni protagonista ni personas
  detectadas. Falta ver allí cuántos planos nombra `roles`, de donde salen ahora las personas.
- `fallback.main_people`: además del protagonista único, cuentan las personas del guion nombradas en 1 de cada 4 planos con
  imagen. Quien sale mencionado una vez no cambia nada: los canales de aviones, lugares o motos conservan su stock.
- `fallback.person_for`: con varios protagonistas, cada plano es de quien nombra su texto; si no, su imagen; si no, del último
  nombrado antes. De ahí salen sus clips y fotos.
- En un vídeo de personas, sus clips y fotos van ANTES del stock, y el stock (si el canal lo permite) lo mira siempre el juez,
  también en el gancho. `pexels_for_person: false` sigue siendo «nunca».
- El relleno de una pasada anterior que hoy no entraría (stock sin juzgar, imagen con aspecto de foto) se busca otra vez al
  rehacer el relleno; un vídeo terminado no se rehace solo.
- Puede haber más planos con foto, dibujo o rótulo. Sin medir todavía en un vídeo real.
- Pruebas: `tests/test_dos_protagonistas.py`, `tests/test_orden_relleno.py`.

## 29-12 · «Proxy caído» con el proxy funcionando, y el consejo del «PC de casa»

- Un vídeo se paró en la búsqueda («caído o sin saldo») con 26 de 47 peticiones respondidas. La regla es «3 sesiones
  seguidas sin abrir el túnel», pero contaba todas las de 5 minutos: nada la ponía a cero cuando una petición pasaba.
- Ahora cualquier respuesta de YouTube, también un «no eres un bot», un 429 o un 403, pone la cuenta a cero. Con el proxy
  caído de verdad no responde ninguna y el vídeo espera como antes. El tope por petición sigue: 3 sesiones, 2 veces cada una.
- `--probar-youtube` decía «El proxy de casa no responde» con un proxy de pago: ahora dice si YouTube rechaza sus IPs o
  si no abre la conexión.
- Pruebas: `tests/test_tunel_502.py`, `tests/test_ytcheck.py`.

## 29-12 · Reaprovechar las IPs buenas del proxy residencial

- Lo que dijo la sonda (`pipeline/sonda_bots.py`, 27 sesiones): 12 contestaron, 11 pidieron «no eres un bot», 3 no
  abrieron el túnel y 1 no contestó a tiempo (4 minutos por vídeo), y cada una hace casi lo mismo con sus 5 vídeos y con cualquier cliente. Manda la IP. El motor
  pedía una nueva por vídeo: tiraba las buenas y perdía vídeos por tres IPs malas seguidas.
- Una IP que da los datos de un vídeo se guarda (`cache/videos/.sesiones-buenas.json`, todos los procesos) y la usan hasta
  `proxy_session_videos` (5, lo medido) vídeos, si le quedan 10 minutos. Una búsqueda no la hace buena.
- La que rechaza, no abre el túnel o no contesta a tiempo a los datos de un vídeo se retira para todos.
- Si ninguna IP conocida como buena ha rechazado el vídeo, se prueban hasta 2 IPs más (5 en total) antes de descartarlo.
  Si lo rechaza una buena, el tope sigue en 3.
- No cambia el ritmo ni la concurrencia. `proxy_session_videos: 1` vuelve a lo de antes.
- Sin medir con el proxy real: comparar los «no eres un bot» por vídeo en `--youtube-stats` antes y después.
- Pruebas: `tests/test_ips_buenas.py`.

## 29-12 · El render que fallaba con «Generic error in an external library» (gym29)

- Reproducido con el compositor de Remotion: el mismo error y el mismo `ScalableFrame::ensure_data` salen con 181 de 924
  combinaciones de etiquetas de color (BT.2020 o luz lineal con la matriz sin declarar, sobre todo). El archivo está bien y
  ffmpeg lo abre: por eso ningún escaneo lo encontraba.
- `pipeline/etiquetas_color.py`: al preparar los archivos de cada trabajo de Remotion (vídeo, shorts, vistas), el clip con
  una combinación rara va como copia con las etiquetas corregidas y los mismos píxeles, sin recodificar; el original no se
  toca. Las 838 combinaciones que corrige se leen después. El HDR completo se queda como está.
- Falta confirmar en el servidor que las etiquetas de `s144.mp4` son de esas.
- Pruebas: `tests/test_etiquetas_color.py`.

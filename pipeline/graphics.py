"""Animated graphics chosen from the script: maps, A vs B, charts, year timelines, spec sheets,
ranking cards and kinetic text (Remotion components in remotion/components/graphics/).

The LLM reads the narration in numbered sentences and proposes where a graphic explains the story
better than footage — "de Manila se fue a Tokio" (map with a route), "Yulo frente a Uchimura" with
their figures (A vs B), three dated milestones in a row (timeline), a list of figures of the same
measure (chart), the specs of a robot (spec sheet). Everything shown must come from the script:
every number is checked against the narration around it (as the planner does for on-screen
labels), place names are geocoded with OpenStreetMap (Nominatim, cached in cache/geo.json) and
countries matched against the map data. A graphic covers the shots of the sentences it spans.
"""

from __future__ import annotations

import json
import re
import unicodedata
import time
from pathlib import Path
from typing import Any

import requests

from .context import RunContext
from .llm import complete_json
from .planner import _numbers, _spelled_numbers
from .sourcing.common import tokens

STAGE = "timeline"
GEO_CACHE = "geo.json"
TYPES = ("map", "satellite", "compare", "chart", "timeline", "specs", "rank", "kinetic", "score", "press", "article", "rule", "split",
         "strobe", "replay", "standings", "podium", "race", "card", "plazo", "puntos", "cambio", "scale", "receipt", "tier", "iceberg", "cita",
         "calendar",
         "search", "marker", "lens", "scroll", "news", "poster", "board", "post", "wanted", "phone", "gps",
         "ficha", "prueba", "afirmacion", "lista", "hora", "documento", "frase")
# The video-game graphics (the wanted stars, the in-game phone, the minimap marker): only for a channel about a video
# game (pipeline/canal_juego.py) or one that lists them in graphics.types / its format's «tipos».
GAME = ("wanted", "phone", "gps")
# The argument cards (segunda tanda, point 4): a character card, evidence rows with ✓/✗, a numbered claim with its
# verdict, a short list. For theory, explainer and game channels: `graphics.argument: true` in the channel, a game
# channel, or listed in graphics.types. graphics.max_card_share (0.35) caps the part of the video they may take.
ARGUMENT = ("ficha", "prueba", "afirmacion", "lista")
# The paper graphics (a search engine, a highlighted phrase over a newspaper, a magnifying glass, a parchment, a
# news item with the person, a red-sun poster, an evidence board with red string, a social media post): every channel
# may use them on top of its own list of types, unless it sets graphics.extra_types itself ([] = none).
PAPER = ("search", "marker", "lens", "scroll", "news", "poster", "board", "post")
# What the script must say for a "post": that someone wrote or published those words on social media.
POSTED = re.compile(r"\b(?:tuite[óa]|twitte[óa]|public[óa]|poste[óa]|escribi[óo]|compart[ií][óo]?|en (?:twitter|x|instagram|"
                    r"tiktok|facebook|threads|sus redes|redes sociales)|tweeted|posted|wrote)\b", re.IGNORECASE)

# Everyday references for "scale" graphics (general knowledge, so the script does not have to say them).
REFERENCES = {
    "persona": ("Persona media", 1.75), "canasta": ("Canasta de baloncesto", 3.05), "porteria": ("Portería de fútbol", 2.44),
    "autobus": ("Autobús de dos pisos", 4.4), "jirafa": ("Jirafa", 5.5), "casa": ("Casa de dos plantas", 6.0),
    "barra": ("Barra fija", 2.8), "potro": ("Mesa de salto", 1.35), "red_voley": ("Red de voleibol", 2.43),
    "campo_futbol": ("Campo de fútbol", 105.0), "ballena_azul": ("Ballena azul", 30.0),
    "boeing_737": ("Boeing 737-800", 39.5), "edificio_10": ("Edificio de 10 plantas", 30.0),
}

# Fixed words drawn on the graphics, in the narration's language (a dub translates them again).
WORDS = {
    "es": {"stamp": "PROHIBIDO", "rulebook": "REGLAMENTO", "d": "DIFICULTAD", "e": "EJECUCIÓN", "pen": "PENALIZACIÓN",
           "total": "NOTA", "since": "DESDE", "replay": "REPETICIÓN", "limit": "LÍMITE"},
    "en": {"stamp": "BANNED", "rulebook": "RULEBOOK", "d": "DIFFICULTY", "e": "EXECUTION", "pen": "PENALTY",
           "total": "SCORE", "since": "SINCE", "replay": "REPLAY", "limit": "LIMIT"},
    "pt": {"stamp": "PROIBIDO", "rulebook": "REGULAMENTO", "d": "DIFICULDADE", "e": "EXECUÇÃO", "pen": "PENALIDADE",
           "total": "NOTA", "since": "DESDE", "replay": "REPLAY", "limit": "LIMITE"},
    "fr": {"stamp": "INTERDIT", "rulebook": "RÈGLEMENT", "d": "DIFFICULTÉ", "e": "EXÉCUTION", "pen": "PÉNALITÉ",
           "total": "NOTE", "since": "DEPUIS", "replay": "RALENTI", "limit": "LIMITE"},
    "it": {"stamp": "VIETATO", "rulebook": "REGOLAMENTO", "d": "DIFFICOLTÀ", "e": "ESECUZIONE", "pen": "PENALITÀ",
           "total": "PUNTEGGIO", "since": "DAL", "replay": "REPLAY", "limit": "LIMITE"},
    "de": {"stamp": "VERBOTEN", "rulebook": "REGELWERK", "d": "SCHWIERIGKEIT", "e": "AUSFÜHRUNG", "pen": "ABZUG",
           "total": "WERTUNG", "since": "SEIT", "replay": "WIEDERHOLUNG", "limit": "FRIST"},
}


def fixed_words(ctx: RunContext | None) -> dict[str, str]:
    code = str(ctx.section("align").get("language", "es")) if ctx else "es"
    return WORDS.get(code, WORDS["en"])

SYSTEM = """
Eres el grafista de un canal de documentales de YouTube. Te paso la narración en frases numeradas
con sus tiempos. Propón como máximo {count} gráficos animados donde expliquen MEJOR que un plano de
vídeo, repartidos por el vídeo (nunca en los primeros 20 s, separados al menos 25 s). Tipos:
- "map": la historia cambia de lugar o nombra ciudades/países relevantes. data: {{"title": "…",
  "countries": ["nombres de países EN INGLÉS como en Natural Earth, p. ej. 'United States of America'"],
  "points": [{{"name": "nombre de la ciudad en el idioma del guion", "query": "ciudad, país en inglés para geolocalizarla",
  "note": "dato corto dicho en el guion o null", "logo": "empresa/aerolínea de ese lugar SOLO si el guion la nombra
  ahí (p. ej. 'Emirates' en Dubái), si no null"}}], "route": true si es un viaje/carrera de un lugar a otro,
  "zoom": índice del punto al que acercarse o null, "globe": true para presentar un país lejano,
  "date": "fecha o año DICHO en esas frases, como se dice ('17 de noviembre de 2013', '2019'), si no null",
  "region_label": "nombre corto (máx. 3 palabras) para la zona resaltada, p. ej. 'SALÓN DE DUBÁI', o null",
  "rings": [{{"point": índice del punto, "km": radio en km DICHO en el guion (alcance, autonomía, ETOPS: '120 minutos
  ≈ 1.500 km' solo si se dice la distancia), "label": "texto corto, p. ej. '1.500 km'"}}] o [],
  "pins": true si es la VIDA de una persona que va de ciudad en ciudad (dónde nació, a qué club o país se fue): un mapa
  antiguo de papel con una polaroid de cada ciudad clavada con una chincheta (2-5 ciudades, en el orden del guion)}}
- "satellite": el guion nombra un LUGAR CONCRETO que se puede ver desde el cielo (una fábrica, un aeropuerto, una
  sede, un astillero): zoom de satélite hasta él. data: {{"place": "nombre en el idioma del guion",
  "query": "lugar EN INGLÉS para geolocalizarlo con precisión, p. ej. 'Boeing Everett Factory, Everett, Washington'",
  "labels": [{{"name": "otro sitio cercano que el guion nombre (p. ej. 'Paine Field')", "query": "…en inglés"}}]}}
- "compare": DOS personas, equipos, países o productos distintos (nunca dos pruebas o momentos de la misma
  persona) con al menos 2 cifras de cada uno DICHAS en el guion. data: {{"title": "…",
  "left": {{"name": "…"}}, "right": {{"name": "…"}}, "rows": [{{"label": "…", "a": número, "b": número,
  "unit": "…" o null, "better": "high"|"low"}}]}}
- "chart": al menos 3 valores de una misma medida dichos en el guion. data: {{"chart": "bar"|"line"|"pie",
  "title": "…", "unit": "…" o null, "data": [{{"label": "…", "value": número}}]}}
- "timeline": al menos 3 hitos con año dichos seguidos. data: {{"title": "…", "events": [{{"year": "2019", "text": "máx. 5 palabras"}}]}}
- "specs": ficha técnica de un producto/robot/persona con al menos 3 datos dichos. data: {{"name": "…",
  "subtitle": "…" o null, "specs": [{{"label": "…", "value": "número como se dice", "unit": "…" o null}}]}}
- "rank": solo en vídeos de ranking/cuenta atrás, al presentar cada puesto. data: {{"rank": 3, "total": 10 o null,
  "name": "…", "subtitle": "…" o null, "stats": [{{"label": "…", "value": "…"}}]}}
- "score": una nota de gimnasia con sus partes dichas en el guion (dificultad + ejecución − penalización = nota).
  data: {{"name": "gimnasta o null", "title": "aparato/competición como se dice, o null", "d": 6.6, "e": 8.7,
  "penalty": 0.3 o null, "total": 15.0}}
- "press": la prensa o la gente reaccionó a algo (escándalo, polémica, hazaña). data: {{"items": [{{"outlet": "medio
  SOLO si el guion lo nombra, si no null", "headline": "titular hecho con palabras del guion, máx. 12 palabras",
  "date": "fecha dicha o null", "highlight": "2-4 palabras del titular a subrayar"}}]}} (1-3 titulares)
- "article": el guion cuenta lo que publicó un periódico o una noticia concreta con cifras (un pedido, una quiebra, un
  anuncio): una página de periódico con su titular y un párrafo, con las cifras clave rodeadas en rojo. data:
  {{"outlet": "medio SOLO si el guion lo nombra, si no null", "author": "periodista SOLO si el guion lo nombra, si no null",
  "headline": "titular con palabras del guion, máx. 14", "body": "1-2 frases LITERALES del guion, 20-45 palabras",
  "circles": ["1-3 cifras o palabras de body a rodear, copiadas tal cual"]}}
- "rule": el guion cita o explica una norma/regla del reglamento (algo prohibido, una penalización, un cambio de
  regla). data: {{"source": "nombre del reglamento SOLO si se dice (p. ej. 'Código de Puntuación'), si no null",
  "article": "artículo si se dice, si no null", "text": "la norma con palabras del guion, máx. 30 palabras",
  "highlight": "3-6 palabras de text a resaltar", "stamp": true si la norma prohíbe/elimina algo}}
- "split": se contrastan DOS personas, momentos o ejecuciones que se ven en el metraje ("antes/ahora",
  "ella… mientras que él…"). data: {{"title": "…" o null, "left": {{"name": "…"}}, "right": {{"name": "…"}}}}
- "strobe": el guion describe UN movimiento concreto que se ve en el metraje (un salto, un mortal, un
  lanzamiento) y conviene ver todas sus posiciones a la vez. data: {{"name": "nombre del movimiento como se
  dice", "note": "dato corto dicho (p. ej. 'tres giros y medio') o null"}}
- "replay": el momento decisivo de una acción (el aterrizaje, la caída, el salto ganador) merece repetición
  a cámara lenta. data: {{"name": "etiqueta de máx. 4 palabras del guion (p. ej. 'el doble mortal') o null"}}
- "standings": se dicen las notas/marcas de al menos 3 participantes de una misma prueba (una final).
  data: {{"title": "…" o null, "rows": [{{"name": "…", "score": "nota como se dice"}}]}} en el orden en que se dicen
- "calendar": una FECHA CLAVE concreta del caso (el día del crimen, de la detención, de la sentencia) con el día y el
  mes dichos («la madrugada del 2 de abril de 2015»). Una hoja de calendario con ese día marcado en rojo. Úsalo en
  el momento en que el guion da la fecha, no para fechas de pasada. data: {{"day": 2, "month": 4, "year": 2015 o
  null si no se dice, "label": "qué pasó ese día, máx. 6 palabras del guion" o null}}
- "plazo": un plazo o un tiempo límite que decide algo y se dicen al menos dos momentos en segundos (el límite y cuándo
  pasó algo: «un minuto para reclamar… a los 47 segundos… un minuto y cuatro segundos»; «12 milésimas»). Un cronómetro
  que corre, con la línea del límite y cada momento marcado. data: {{"title": "qué se mide, máx. 6 palabras del guion",
  "limit": segundos del límite (60), "marks": [{{"seconds": 47, "label": "máx. 5 palabras del guion"}}] (1-3)}}
- "puntos": una PARTE de un total contada una a una («412 de las 500 plazas», «9 de cada 10», «el 83 %»): un punto por
  cada cosa, que se van encendiendo con un contador. Solo si se dicen las dos cifras (o un porcentaje). data:
  {{"title": "de qué va, máx. 6 palabras del guion, o null", "value": 412, "total": 500 (100 si es un porcentaje),
  "percent": true | false, "label": "qué se cuenta, máx. 5 palabras del guion, o null"}}
- "cambio": una nota o un puesto que CAMBIA (una reclamación, una revisión, una descalificación: «13,666… quinta…
  nueva nota 13,766… tercera»). data: {{"name": "persona o equipo", "before": "nota o puesto de antes como se dice",
  "after": "nota o puesto de después", "from_place": "puesto antes (quinta) o null", "to_place": "puesto después o null",
  "reason": "por qué cambió, máx. 6 palabras del guion, o null"}}
- "podium": se dice quién quedó 1.º, 2.º y 3.º (o al menos 1.º y 2.º) de una prueba. data: {{"title": "prueba como se
  dice" o null, "places": [{{"place": 1, "name": "…", "note": "nota/marca dicha o null"}}]}}
- "race": la evolución de una cifra de varios países/personas a lo largo de al menos 3 años/fechas dichos (medallas por
  país por Juegos…). data: {{"title": "…", "unit": "…" o null, "steps": [{{"label": "2012", "values": {{"China": 8, "Japón": 5}}}}]}}
- "card": presentar a un atleta con al menos 3 cifras suyas dichas (títulos, medallas, récords, edad…), como una carta
  de videojuego. data: {{"name": "…", "position": "especialidad/aparato como se dice o null", "headline": {{"label": "…",
  "value": "la cifra más impresionante"}}, "stats": [{{"label": "máx. 10 letras", "value": "…"}}]}} (3-6 stats)
- "scale": una medida física impresionante (altura de un salto, longitud, velocidad convertida a altura no). data:
  {{"title": "…", "axis": "height"|"length", "unit": "m", "items": [{{"name": "…", "value": 2.45}}],
  "references": [claves de {refs}, las que den escala, máx. 2]}}
- "cita": el guion reproduce lo que DIJO una persona con nombre, entre comillas o con «dijo», «gritó», «confesó» (una
  frase que marca la historia: «Odio este deporte»). Fondo negro, la persona a un lado y sus palabras en grande.
  data: {{"speaker": "nombre como lo dice el guion", "text": "la cita LITERAL del guion, máx. 25 palabras",
  "highlight": ["1-3 palabras clave de text, las que más pesan (p. ej. 'nunca más')"]}}
- "search": el guion plantea la PREGUNTA que todo el mundo se hace o busca («¿es Messi el mejor de la historia?»,
  «¿por qué se prohibió…?»): se teclea en un buscador. data: {{"question": "la pregunta con palabras del guion, máx. 10
  palabras, con sus signos ¿?"}} (como máximo 1 por vídeo, mejor al principio)
- "marker": una expresión que el guion repite o subraya («el mejor de todos los tiempos», «la niña prodigio»): se escribe
  a máquina sobre un periódico antiguo y se subraya en amarillo. data: {{"text": "la expresión LITERAL, 3-8 palabras"}}
- "lens": una cifra o un logro en pocas palabras que merece mirarse con lupa («8 Balones de Oro», «diez títulos
  mundiales»). data: {{"text": "LITERAL del guion, máx. 5 palabras, con su cifra"}}
- "scroll": empieza una etapa de la vida de alguien con LUGAR y AÑO dichos («nació en Rosario en 1987», «en 1902, en
  Londres…»): un pergamino que se desenrolla. data: {{"title": "título corto de la etapa, máx. 6 palabras, con palabras
  del guion (p. ej. 'La leyenda del 10')", "subtitle": "lugar y año como se dicen, p. ej. 'Rosario, 1987'"}}
- "news": un hecho concreto con FECHA que fue noticia (una final ganada, una retirada, una sanción): la noticia con la
  persona recortada al lado. data: {{"date": "fecha dicha, p. ej. '18 dic 2022', o null", "headline": "titular con
  palabras del guion, máx. 12", "body": "1 frase LITERAL del guion que lo explica, máx. 25 palabras, o null",
  "outlet": "medio SOLO si el guion lo nombra, si no null", "person": "la persona de la noticia como se nombra, o null"}}
- "poster": un momento para definir a una persona en 2-4 palabras que el guion DICE («talento», «sacrificio», «gloria»)
  o con una sola palabra enorme dicha («GOAT», «LEYENDA»): la persona en blanco y negro sobre un sol rojo. data:
  {{"person": "nombre como se dice", "words": ["2-4 palabras sueltas del guion"] o [], "big": "una palabra dicha" o null}}
  (como máximo 1 por vídeo)
- "board": el guion CONECTA a 3-5 personas, empresas o lugares con uno central («detrás de todo estaba X: su socio Y,
  el banco Z y la fábrica W»): un tablón de corcho con fotos clavadas y un hilo rojo de cada una al centro. data:
  {{"center": "nombre central como se dice", "items": [{{"name": "nombre dicho", "note": "su relación en 2-5 palabras
  del guion"}}]}} (3-5 items; como máximo 1 por vídeo)
- "post": el guion CITA lo que alguien publicó en redes («Musk tuiteó: …», «escribió en Instagram: …»): la publicación
  recreada. data: {{"author": "quién lo publicó, como se dice", "text": "lo publicado, LITERAL del guion, máx. 35
  palabras", "platform": "x" | "instagram" | "facebook" | "tiktok" | null (solo si se dice), "date": "fecha dicha" o
  null}}. Nunca si el guion no dice que se publicó.
- "wanted": (videojuegos) el guion cuenta un delito o algo que hace que te busque la policía en el juego: las estrellas
  de búsqueda. data: {{"title": "qué lo provoca, máx. 6 palabras del guion", "stars": número de estrellas SOLO si el
  guion lo dice (1-5), si no null}}
- "phone": (videojuegos) el guion cuenta un mensaje, una llamada o un aviso que llega al móvil del personaje. data:
  {{"from": "quién lo manda, como se dice", "text": "el mensaje LITERAL del guion, máx. 25 palabras", "kind": "sms" |
  "llamada"}}
- "gps": (videojuegos) el guion lleva a un LUGAR CONCRETO del mapa del juego (una ciudad, un barrio, una misión): el
  minimapa con la ruta y el marcador. data: {{"place": "nombre del lugar como se dice", "note": "dato corto dicho
  (la misión, la zona) o null", "distance": "distancia dicha, como se dice, o null"}}
- "ficha": (teoría, juegos) el guion PRESENTA a un personaje o una cosa con su origen («Jimmy, el hijo de Michael en GTA
  5»): retrato, origen, nombre y una línea. data: {{"name": "nombre como se dice", "origin": "de dónde viene, máx. 5
  palabras del guion, o null", "line": "una línea del guion sobre él, máx. 12 palabras, o null"}}
- "prueba": (teoría, juegos) el guion contrasta 1-4 PRUEBAS con una afirmación: dónde se ve, qué dice y a qué
  corresponde, cada una sí o no. data: {{"title": "qué se comprueba, máx. 5 palabras, o null", "rows": [{{"source":
  "dónde (los créditos, el tráiler 2), como se dice", "fact": "qué dice, como se dice", "match": "a qué o a quién
  corresponde, como se dice", "ok": true | false}}]}}
- "afirmacion": (teoría) el guion enuncia una AFIRMACIÓN numerada y su veredicto («mentira 1: que Trevor habla en la
  radio. Falso»). data: {{"label": "MENTIRA 1 / TEORÍA 3, como se dice", "claim": "la afirmación del guion, máx. 14
  palabras", "verdict": "el veredicto dicho (FALSO, CONFIRMADO…)", "ok": true si se confirma, false si no}}
- "lista": el guion ENUMERA 3-6 cosas cortas de un mismo sitio o grupo («dentro de la taquilla: una pistola, la foto…»):
  la lista se completa una a una. data: {{"title": "de qué es la lista, máx. 5 palabras", "items": ["…", "…"]}}
  (cada item máx. 5 palabras del guion)
- "kinetic": una frase MUY corta y potente (máx. 8 palabras, literal del guion), como máximo 2; la palabra clave entre *asteriscos* (una sola). data: {{"lines": ["…", "… *clave*"]}}
- "receipt": el guion desglosa un coste o un precio en al menos 3 partidas con su cifra (lo que cuesta montar algo, de
  qué se compone un precio, en qué se va el dinero): un ticket que se imprime línea a línea. data: {{"title": "qué se
  paga, máx. 5 palabras", "items": [{{"label": "partida, máx. 4 palabras", "value": "cifra como se dice"}}],
  "total": {{"label": "TOTAL o como se diga", "value": "cifra dicha"}} o null}} (3-8 partidas)
Reglas: TODOS los datos (cifras, años, nombres) deben estar en esas frases del guion; nada inventado.
Textos en el idioma del guion, cortos. Devuelve SOLO JSON:
{{"graphics": [{{"type": "map", "from": 12, "to": 13, "data": {{...}}}}]}}
""".strip()


RANK_SYSTEM = """
Este vídeo es un ranking / cuenta atrás. Te paso la narración en frases numeradas. Encuentra la frase
donde se PRESENTA cada puesto ("en el número 7…", "puesto 3:", "dato número 7,", "number one is…") y devuelve SOLO JSON:
{"total": 10 o null, "items": [{"rank": 7, "sentence": 12, "name": "nombre corto del elemento",
 "subtitle": "país, marca o categoría dicho en el guion, o null",
 "place": "si el elemento es un lugar: 'ciudad, país' EN INGLÉS para geolocalizarlo; si no, null",
 "country": "si es un lugar: su país EN INGLÉS como en Natural Earth (p. ej. 'United States of America', 'China'); si no, null",
 "stats": [{"label": "…", "value": "cifra tal como se dice"}]}]}
Reglas: el número del puesto debe decirse en esa frase o la siguiente; "stats" (máx. 3) solo con cifras
dichas al hablar de ese puesto; textos en el idioma del guion; nada inventado.
""".strip()


BANNED_SYSTEM = """
Este vídeo repasa cosas PROHIBIDAS/ELIMINADAS de un deporte (elementos, técnicas, trajes, reglas…). Te paso
la narración en frases numeradas. Encuentra la frase donde se PRESENTA cada elemento prohibido y devuelve SOLO JSON:
{"items": [{"sentence": 12, "name": "nombre corto del elemento como se dice",
 "who": "persona asociada (quien lo hizo famoso) si se dice, si no null",
 "year": "año en que se prohibió si se dice, si no null",
 "reason": "por qué se prohibió, máx. 8 palabras con palabras del guion, o null",
 "number": número si el guion los numera ("el número 5"), si no null}]}
Reglas: nada inventado; textos en el idioma del guion.
""".strip()


TIER_SYSTEM = """
Este vídeo es una TIER LIST: coloca elementos en niveles (S, A, B, C, D… o los niveles que use el guion). Te paso la
narración en frases numeradas. Encuentra la frase donde se COLOCA cada elemento en su nivel y devuelve SOLO JSON:
{"tiers": ["S", "A", "B", "C", "D"], "items": [{"sentence": 12, "name": "nombre corto del elemento", "tier": "A"}]}
"tiers": los niveles en orden, del mejor al peor, tal como los nombra el guion (máx. 7, cada uno máx. 12 letras).
Reglas: cada elemento, en la frase donde se dice en qué nivel va (o justo antes); nada inventado; textos en el
idioma del guion.
""".strip()

ICEBERG_SYSTEM = """
Este vídeo es un ICEBERG: niveles que van de lo más conocido (arriba, sobre el agua) a lo más oscuro (abajo del
todo). Te paso la narración en frases numeradas. Devuelve SOLO JSON:
{"levels": [{"sentence": 3, "title": "nombre del nivel como lo dice el guion, o 'NIVEL 1'"}],
 "items": [{"sentence": 5, "name": "nombre corto del elemento, máx. 5 palabras", "level": 1}]}
"levels": la frase donde EMPIEZA cada nivel, en orden (nivel 1 = el de arriba). "items": cada caso o secreto que se
presenta, con el número de su nivel. Reglas: nada inventado; textos en el idioma del guion.
""".strip()


# --- geography ----------------------------------------------------------------------------------

def country_names(root: Path) -> set[str]:
    path = root / "node_modules" / "world-atlas" / "countries-50m.json"
    if not path.is_file():
        return set()
    data = json.loads(path.read_text("utf-8"))
    return {g["properties"]["name"] for g in data["objects"]["countries"]["geometries"] if g.get("properties")}


def geocode(ctx: RunContext, query: str) -> tuple[float, float] | None:
    """(lon, lat) of a place from OpenStreetMap's Nominatim, cached; None if not found."""

    path = ctx.cache_dir / GEO_CACHE
    cache: dict[str, Any] = json.loads(path.read_text("utf-8")) if path.is_file() else {}
    key = query.strip().lower()
    if key in cache:
        return tuple(cache[key]) if cache[key] else None
    try:
        time.sleep(1.1)                                   # Nominatim's usage policy: 1 request per second
        found = requests.get("https://nominatim.openstreetmap.org/search", timeout=30,
                             params={"q": query, "format": "json", "limit": 1},
                             headers={"User-Agent": "edit-vid3/1.0 (documentary maps)"}).json()
    except (requests.RequestException, ValueError):
        return None                                       # not cached: retried next time
    value = [round(float(found[0]["lon"]), 4), round(float(found[0]["lat"]), 4)] if found else None
    cache[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return tuple(value) if value else None


# --- checks -------------------------------------------------------------------------------------

def said(value: Any, text: str) -> bool:
    """Every number in `value` is said in `text` (digits or words)."""

    numbers = _numbers(str(value))
    return numbers <= (_numbers(text) | _spelled_numbers(text))


def said_words(value: Any, text: str, share: float = 1.0) -> bool:
    """At least `share` of the meaningful words of `value` (4+ letters, and every number) are in `text`."""

    spoken = set(re.findall(r"\w+", text.lower()))
    wanted = [w for w in re.findall(r"\w+", str(value).lower()) if len(w) >= 4 or w.isdigit()]
    if not said(value, text):
        return False
    return not wanted or sum(w in spoken for w in wanted) / len(wanted) >= share - 1e-9


def _num(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


MONTHS = {
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    "en": "january february march april may june july august september october november december",
    "pt": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
    "de": "januar februar märz april mai juni juli august september oktober november dezember",
}
WEEKDAYS = {"es": "lun mar mié jue vie sáb dom", "en": "mon tue wed thu fri sat sun", "pt": "seg ter qua qui sex sáb dom",
            "fr": "lun mar mer jeu ven sam dim", "it": "lun mar mer gio ven sab dom", "de": "mo di mi do fr sa so"}
_TENS_ES = {2: "veinte", 3: "treinta", 4: "cuarenta", 5: "cincuenta", 6: "sesenta", 7: "setenta", 8: "ochenta", 9: "noventa"}
_HUNDREDS_ES = {1: "ciento", 2: "doscientos", 3: "trescientos", 4: "cuatrocientos", 5: "quinientos", 6: "seiscientos",
                7: "setecientos", 8: "ochocientos", 9: "novecientos"}


def spoken_es(n: int) -> str:
    """0-9999 as said in Spanish, without accents («dos mil quince», «mil novecientos noventa y cinco»): narrations
    written for the voice spell the years out, and said() only reads small numbers in words."""

    from .planner import _UNITS

    if n < 30:
        return _UNITS[n]
    if n < 100:
        tens, unit = divmod(n, 10)
        return _TENS_ES[tens] + (f" y {_UNITS[unit]}" if unit else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        if n == 100:
            return "cien"
        return _HUNDREDS_ES[hundreds] + (f" {spoken_es(rest)}" if rest else "")
    thousands, rest = divmod(n, 1000)
    return ("mil" if thousands == 1 else f"{spoken_es(thousands)} mil") + (f" {spoken_es(rest)}" if rest else "")


def said_number(value: int, text: str) -> bool:
    """`value` in `text`, in digits or (Spanish) in words."""

    if said(value, text):
        return True
    plain = " ".join(re.findall(r"[a-z]+", unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()))
    return f" {spoken_es(value)} " in f" {plain} "


def calendar_graphic(data: dict[str, Any], text: str, ctx: RunContext) -> dict[str, Any] | None:
    """A key date as a calendar page: only when the script says the day and the month (and the year, if shown)."""

    import datetime

    code = str(ctx.section("align").get("language", "es")) if ctx else "es"
    months = MONTHS.get(code, MONTHS["es"]).split()
    day, month, year = (int(_num(data.get(k)) or 0) for k in ("day", "month", "year"))
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return None
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    name = unicodedata.normalize("NFKD", months[month - 1]).encode("ascii", "ignore").decode()
    if not re.search(rf"\b{name}\b", plain) or not said_number(day, text):
        return None
    if year and not (1800 <= year <= 2100 and said_number(year, text)):
        year = 0
    try:
        datetime.date(year or 2000, month, day)          # 31 of April: no such day (2000: the 29th of February is)
        weekday = datetime.date(year, month, day).weekday() if year else datetime.date(2001, month, 1).weekday()
    except ValueError:
        return None
    label = data.get("label") if data.get("label") and len(str(data["label"]).split()) <= 6 \
        and said_words(data["label"], text, 0.6) else None
    return {"type": "calendar", "day": day, "month": month, "year": year or None, "monthName": months[month - 1],
            # without the year the day of the week is not known: none shown rather than a made-up one
            "weekdays": WEEKDAYS.get(code, WEEKDAYS["es"]).split() if year else [], "weekday": weekday if year else 0,
            "label": label}


def clean(kind: str, data: dict[str, Any], text: str, ctx: RunContext, countries: set[str]) -> dict[str, Any] | None:
    """The graphic with only what the narration supports, or None when too little is left."""

    if kind == "map":
        valid = {c.lower(): c for c in countries}
        names = [valid[c.lower()] for c in (data.get("countries") or []) if isinstance(c, str) and c.lower() in valid]
        points = []
        moved: dict[int, int] = {}                     # the LLM's point index → index among the points kept
        for i, p in enumerate((data.get("points") or [])[:8]):
            if not isinstance(p, dict) or not p.get("name"):
                continue
            where = geocode(ctx, str(p.get("query") or p["name"]))
            if where:
                moved[i] = len(points)
                note = p.get("note") if p.get("note") and said(p.get("note"), text) else None
                brand = str(p.get("logo") or "").strip()
                brand = brand if brand and tokens(brand) <= tokens(text) else None   # only a company the script names
                points.append({"name": str(p["name"]), "lon": where[0], "lat": where[1], "note": note, "logo": brand,
                               "query": str(p.get("query") or p["name"])})
        if not points and not names:
            return None
        zoom = data.get("zoom")
        zoom = zoom if isinstance(zoom, int) and 0 <= zoom < len(points) else None
        date = str(data.get("date") or "").strip()
        date = date if date and all(n in _numbers(text) for n in _numbers(date)) and _numbers(date) else None
        label = str(data.get("region_label") or "").strip()[:28] or None
        rings = []
        for r in (data.get("rings") or [])[:6]:
            if not isinstance(r, dict) or r.get("point") not in moved:
                continue
            km = _num(r.get("km"))
            if km and 50 <= km <= 20000 and said(r["km"], text):
                rings.append({"point": moved[r["point"]], "km": km, "label": str(r.get("label") or f"{km:,.0f} km".replace(",", "."))[:20]})
        return {"type": "map", "title": data.get("title"), "countries": names, "points": points,
                "route": bool(data.get("route")) and len(points) > 1, "zoom": zoom,
                # a route across oceans reads best on the (photoreal) globe than on a flat map
                "globe": bool(data.get("globe")) or (bool(data.get("route")) and len(points) > 1
                                                    and max(p["lon"] for p in points) - min(p["lon"] for p in points) > 60),
                "date": date, "regionLabel": label if names else None, "rings": rings,
                "style": "pins" if data.get("pins") and 2 <= len(points) <= 5 else None}
    if kind == "satellite":
        place = str(data.get("place") or "").strip()
        if not place or not said_words(place, text, 0.5):
            return None
        where = geocode(ctx, str(data.get("query") or place))
        if not where:
            return None
        labels = []
        for extra in (data.get("labels") or [])[:3]:
            if isinstance(extra, dict) and extra.get("name") and said_words(extra["name"], text, 0.5):
                spot = geocode(ctx, str(extra.get("query") or extra["name"]))
                if spot:
                    labels.append({"name": str(extra["name"]), "lon": spot[0], "lat": spot[1]})
        return {"type": "satellite", "place": place, "lon": where[0], "lat": where[1], "labels": labels}
    if kind == "compare":
        rows = [r for r in (data.get("rows") or []) if isinstance(r, dict) and _num(r.get("a")) is not None
                and _num(r.get("b")) is not None and said(r["a"], text) and said(r["b"], text)]
        if len(rows) < 2 or not (data.get("left") or {}).get("name") or not (data.get("right") or {}).get("name"):
            return None
        return {"type": "compare", "title": data.get("title"), "left": {"name": data["left"]["name"]},
                "right": {"name": data["right"]["name"]},
                "rows": [{"label": str(r.get("label", "")), "a": _num(r["a"]), "b": _num(r["b"]), "unit": r.get("unit"),
                          "better": r.get("better") if r.get("better") in ("high", "low") else "high"} for r in rows[:5]]}
    if kind == "chart":
        points = [d for d in (data.get("data") or []) if isinstance(d, dict) and _num(d.get("value")) is not None
                  and said(d["value"], text) and said(d.get("label", ""), text)]
        if len(points) < 3 or data.get("chart") not in ("bar", "line", "pie"):
            return None
        return {"type": "chart", "chart": data["chart"], "title": str(data.get("title") or ""), "unit": data.get("unit"),
                "data": [{"label": str(d.get("label", "")), "value": _num(d["value"])} for d in points[:12]]}
    if kind == "timeline":
        events = [e for e in (data.get("events") or []) if isinstance(e, dict) and e.get("year") and said(e["year"], text)
                  and said(e.get("text", ""), text)]
        if len(events) < 3:
            return None
        return {"type": "timeline", "title": data.get("title"),
                "events": [{"year": str(e["year"]), "text": str(e.get("text", ""))} for e in events[:8]]}
    if kind == "specs":
        specs = [s for s in (data.get("specs") or []) if isinstance(s, dict) and s.get("value") and said(s["value"], text)]
        if len(specs) < 3 or not data.get("name"):
            return None
        return {"type": "specs", "name": str(data["name"]), "subtitle": data.get("subtitle"),
                "specs": [{"label": str(s.get("label", "")), "value": str(s["value"]), "unit": s.get("unit")} for s in specs[:6]]}
    if kind == "rank":
        if not data.get("name") or not isinstance(data.get("rank"), int) or not said(data["rank"], text):
            return None
        stats = [s for s in (data.get("stats") or []) if isinstance(s, dict) and s.get("value") and said(s["value"], text)]
        return {"type": "rank", "rank": data["rank"], "total": data.get("total") if isinstance(data.get("total"), int) else None,
                "name": str(data["name"]), "subtitle": data.get("subtitle"),
                "stats": [{"label": str(s.get("label", "")), "value": str(s["value"])} for s in stats[:4]]}
    if kind == "score":
        d, e, total = _num(data.get("d")), _num(data.get("e")), _num(data.get("total"))
        penalty = _num(data.get("penalty")) if data.get("penalty") not in (None, "", 0, "0") else None
        if None in (d, e, total) or not all(said(v, text) for v in (data["d"], data["e"], data["total"])):
            return None
        if penalty is not None and not said(data["penalty"], text):
            penalty = None
        if abs(d + e - (penalty or 0) - total) > 0.051:
            return None                                   # the parts must add up to the score that was said
        w = fixed_words(ctx)
        return {"type": "score", "name": data.get("name") if data.get("name") and said_words(data["name"], text) else None,
                "title": data.get("title") if data.get("title") and said_words(data["title"], text) else None,
                "d": d, "e": e, "penalty": penalty, "total": total,
                "labels": {"d": w["d"], "e": w["e"], "penalty": w["pen"], "total": w["total"]}}
    if kind == "press":
        items = []
        for item in (data.get("items") or [])[:3]:
            if not isinstance(item, dict) or not item.get("headline"):
                continue
            headline = " ".join(str(item["headline"]).split())
            if len(headline.split()) > 14 or not said_words(headline, text, 0.7):
                continue
            highlight = item.get("highlight") if isinstance(item.get("highlight"), str) and item["highlight"].lower() in headline.lower() else None
            items.append({"outlet": item.get("outlet") if item.get("outlet") and said_words(item["outlet"], text) else None,
                          "headline": headline, "date": item.get("date") if item.get("date") and said(item["date"], text)
                          and said_words(item["date"], text) else None, "highlight": highlight})
        return {"type": "press", "items": items} if items else None
    if kind == "article":
        headline = " ".join(str(data.get("headline") or "").split())
        body = " ".join(str(data.get("body") or "").split())
        if not headline or len(headline.split()) > 14 or not said_words(headline, text, 0.7):
            return None
        if not 8 <= len(body.split()) <= 60 or not said_words(body, text, 0.85):
            return None
        circles = [c for c in (data.get("circles") or []) if isinstance(c, str) and c.strip() and c.lower() in body.lower()][:3]
        return {"type": "article", "headline": headline, "body": body, "circles": circles,
                "outlet": data.get("outlet") if data.get("outlet") and said_words(data["outlet"], text) else None,
                "author": data.get("author") if data.get("author") and said_words(data["author"], text) else None}
    if kind == "cita":
        body = " ".join(str(data.get("text") or "").split()).strip("«»\"“” ")
        speaker = str(data.get("speaker") or "").strip()
        if not body or len(body.split()) > 28 or not said_words(body, text, 0.8) or (speaker and not said_words(speaker, text)):
            return None
        highlight = [h for h in (data.get("highlight") or []) if isinstance(h, str) and h.strip() and h.lower() in body.lower()][:3]
        return {"type": "cita", "speaker": speaker or None, "text": body, "highlight": highlight}
    if kind == "rule":
        body = " ".join(str(data.get("text") or "").split())
        if not body or len(body.split()) > 34 or not said_words(body, text, 0.7):
            return None
        highlight = data.get("highlight") if isinstance(data.get("highlight"), str) and data["highlight"].lower() in body.lower() else None
        source = data.get("source") if data.get("source") and said_words(data["source"], text) else None
        article = data.get("article") if data.get("article") and said(data["article"], text) and _numbers(str(data["article"])) else None
        return {"type": "rule", "source": source or fixed_words(ctx)["rulebook"], "article": article, "text": body,
                "highlight": highlight, "stamp": fixed_words(ctx)["stamp"] if data.get("stamp") else None}
    if kind == "split":
        left, right = (data.get("left") or {}).get("name"), (data.get("right") or {}).get("name")
        if not left or not right or left == right or not said_words(left, text) or not said_words(right, text):
            return None
        return {"type": "split", "title": data.get("title") if data.get("title") and said_words(data["title"], text, 0.6) else None,
                "left": {"name": str(left)}, "right": {"name": str(right)}}
    if kind == "strobe":
        if not data.get("name") or not said_words(data["name"], text, 0.6):
            return None
        note = data.get("note") if data.get("note") and said_words(data["note"], text, 0.7) else None
        return {"type": "strobe", "name": str(data["name"]), "note": note}
    if kind == "replay":
        name = data.get("name") if data.get("name") and len(str(data["name"]).split()) <= 5 \
            and said_words(data["name"], text, 0.7) else None
        return {"type": "replay", "name": name, "badge": fixed_words(ctx)["replay"]}
    if kind == "standings":
        rows = [r for r in (data.get("rows") or []) if isinstance(r, dict) and r.get("name") and r.get("score")
                and _num(r["score"]) is not None and said(r["score"], text) and said_words(r["name"], text, 0.5)]
        if len(rows) < 3:
            return None
        return {"type": "standings", "title": data.get("title") if data.get("title") and said_words(data["title"], text, 0.6) else None,
                "rows": [{"name": str(r["name"]), "score": str(r["score"])} for r in rows[:8]]}
    if kind == "calendar":
        return calendar_graphic(data, text, ctx)
    if kind == "plazo":
        def spoken_seconds(sec: float) -> bool:      # «47 segundos», or «un minuto y cuatro segundos» for 64
            whole = int(round(sec))
            minutes, rest = divmod(whole, 60)
            return said(whole, text) or (minutes >= 1 and (rest == 0 or said(rest, text)) and "minuto" in text.lower())
        limit = _num(data.get("limit"))
        marks = [m for m in (data.get("marks") or []) if isinstance(m, dict) and _num(m.get("seconds")) is not None
                 and 0 < _num(m["seconds"]) < 3600 and spoken_seconds(_num(m["seconds"]))][:3]
        if limit is None or not 0 < limit < 3600 or not spoken_seconds(limit) or not marks:
            return None
        return {"type": "plazo", "limitWord": fixed_words(ctx).get("limit", "LIMIT"), "title": data.get("title") if data.get("title") and said_words(data["title"], text, 0.6) else None,
                "limit": limit, "marks": [{"seconds": _num(m["seconds"]),
                                           "label": str(m["label"]) if m.get("label") and len(str(m["label"]).split()) <= 6
                                           and said_words(m["label"], text, 0.6) else None} for m in sorted(marks, key=lambda m: _num(m["seconds"]))]}
    if kind == "puntos":
        value, total, percent = _num(data.get("value")), _num(data.get("total")), data.get("percent") is True
        if percent:
            total = 100.0
        if value is None or total is None or value != int(value) or total != int(total) or not 0 < value <= total or total < 3:
            return None
        if not said_number(int(value), text) or (not percent and not said_number(int(total), text)) \
                or (percent and not re.search(r"%|\b(?:por ?ciento|per ?cent|por cento|pour cent|per cento|prozent)\b", text, re.I)):
            return None
        phrase = lambda key, most: (str(data[key]) if data.get(key) and len(str(data[key]).split()) <= most    # noqa: E731
                                    and said(data[key], text) and said_words(data[key], text, 0.6) else None)
        return {"type": "puntos", "title": phrase("title", 7), "value": int(value), "total": int(total), "percent": percent,
                "label": phrase("label", 6), "locale": str(ctx.section("align").get("language", "es")) if ctx else "es"}
    if kind == "cambio":
        name, before, after = str(data.get("name") or ""), str(data.get("before") or ""), str(data.get("after") or "")
        if not name or not before or not after or before == after or not said_words(name, text, 0.5) \
                or not said(before, text) or not said(after, text) or not said_words(before, text, 0.8) or not said_words(after, text, 0.8):
            return None
        place = lambda key: (str(data[key]) if data.get(key) and said_words(data[key], text) else None)   # noqa: E731
        return {"type": "cambio", "name": name, "before": before, "after": after, "fromPlace": place("from_place"),
                "toPlace": place("to_place"),
                "reason": data.get("reason") if data.get("reason") and len(str(data["reason"]).split()) <= 7
                and said_words(data["reason"], text, 0.6) else None}
    if kind == "podium":
        places = {}
        for item in (data.get("places") or []):
            if isinstance(item, dict) and item.get("place") in (1, 2, 3) and item.get("name") \
                    and item["place"] not in places and said_words(item["name"], text, 0.5):
                note = item.get("note") if item.get("note") and said(item["note"], text) and _numbers(str(item["note"])) else None
                places[item["place"]] = {"place": item["place"], "name": str(item["name"]), "note": note}
        if 1 not in places or len(places) < 2:
            return None
        return {"type": "podium", "title": data.get("title") if data.get("title") and said_words(data["title"], text, 0.6) else None,
                "places": [places[k] for k in sorted(places)]}
    if kind == "race":
        steps = []
        for step in (data.get("steps") or [])[:12]:
            if not isinstance(step, dict) or not step.get("label") or not said(step["label"], text) \
                    or not isinstance(step.get("values"), dict):
                continue
            values = {str(k): _num(v) for k, v in step["values"].items()
                      if _num(v) is not None and said(v, text) and said_words(k, text, 0.5)}
            if len(values) >= 2:
                steps.append({"label": str(step["label"]), "values": values})
        if len(steps) < 3:
            return None
        return {"type": "race", "title": str(data.get("title") or ""), "unit": data.get("unit"), "steps": steps}
    if kind == "card":
        stats = [x for x in (data.get("stats") or []) if isinstance(x, dict) and x.get("value") and x.get("label")
                 and said(x["value"], text) and _numbers(str(x["value"]))]
        head = data.get("headline") if isinstance(data.get("headline"), dict) else {}
        if not data.get("name") or len(stats) < 3 or not said_words(data["name"], text, 0.5):
            return None
        if not (head.get("value") and said(head["value"], text) and _numbers(str(head["value"]))):
            head = stats[0]
        return {"type": "card", "name": str(data["name"]),
                "position": data.get("position") if data.get("position") and said_words(data["position"], text, 0.6) else None,
                "headline": {"label": str(head.get("label", ""))[:14], "value": str(head["value"])},
                "stats": [{"label": str(x["label"])[:12], "value": str(x["value"])} for x in stats[:6]]}
    if kind == "scale":
        items = [{"name": str(i["name"]), "value": _num(i["value"])} for i in (data.get("items") or [])
                 if isinstance(i, dict) and i.get("name") and _num(i.get("value")) is not None and said(i["value"], text)]
        if not items or data.get("axis") not in ("height", "length"):
            return None
        refs = [{"name": REFERENCES[r][0], "value": REFERENCES[r][1], "reference": True}
                for r in (data.get("references") or [])[:2] if r in REFERENCES]
        return {"type": "scale", "title": data.get("title"), "axis": data["axis"], "unit": str(data.get("unit") or "m"),
                "items": items[:3] + refs}
    if kind == "receipt":
        items = [{"label": str(x["label"])[:40], "value": str(x["value"])} for x in (data.get("items") or [])
                 if isinstance(x, dict) and x.get("label") and x.get("value") and _numbers(str(x["value"]))
                 and said(x["value"], text)]
        total = data.get("total") if isinstance(data.get("total"), dict) else None
        if total and not (total.get("value") and _numbers(str(total["value"])) and said(total["value"], text)):
            total = None
        if len(items) < 3:
            return None
        return {"type": "receipt", "title": str(data.get("title") or "")[:60] or None, "items": items[:8],
                "total": {"label": str(total.get("label") or "TOTAL"), "value": str(total["value"])} if total else None}
    if kind == "search":
        question = " ".join(str(data.get("question") or "").split())
        if not 3 <= len(question.split()) <= 12 or not said_words(question, text, 0.75):
            return None
        return {"type": "search", "question": question}
    if kind == "marker":
        phrase = " ".join(str(data.get("text") or "").split()).strip("«»\"“” ")
        if not 2 <= len(phrase.split()) <= 9 or not said_words(phrase, text, 0.9):
            return None
        return {"type": "marker", "text": phrase}
    if kind == "lens":
        line = " ".join(str(data.get("text") or "").split())
        if not 2 <= len(line.split()) <= 6 or not said_words(line, text, 0.8) or not _numbers_or_figure(line, text):
            return None
        return {"type": "lens", "text": line}
    if kind == "scroll":
        title = " ".join(str(data.get("title") or "").split())
        subtitle = " ".join(str(data.get("subtitle") or "").split()) or None
        if not 2 <= len(title.split()) <= 7 or not said_words(title, text, 0.5):
            return None
        if subtitle and not (said_words(subtitle, text, 0.8) and said(subtitle, text)):
            subtitle = None
        return {"type": "scroll", "title": title, "subtitle": subtitle}
    if kind == "news":
        headline = " ".join(str(data.get("headline") or "").split())
        body = " ".join(str(data.get("body") or "").split()) or None
        if not headline or len(headline.split()) > 14 or not said_words(headline, text, 0.7):
            return None
        if body and (len(body.split()) > 30 or not said_words(body, text, 0.85)):
            body = None
        date = str(data.get("date") or "").strip() or None
        if date and not (_numbers(date) and said(date, text)):
            date = None
        person = str(data.get("person") or "").strip()
        return {"type": "news", "date": date, "headline": headline, "body": body,
                "outlet": data.get("outlet") if data.get("outlet") and said_words(data["outlet"], text) else None,
                "person": person if person and said_words(person, text, 0.5) else None}
    if kind == "poster":
        person = str(data.get("person") or "").strip()
        if not person or not said_words(person, text, 0.5):
            return None
        spoken = set(re.findall(r"\w+", text.lower()))
        words = [str(w).strip() for w in data.get("words") or [] if str(w).strip()
                 and set(re.findall(r"\w+", str(w).lower())) <= spoken and len(str(w).split()) <= 2][:4]
        big = str(data.get("big") or "").strip()
        big = big if big and len(big.split()) == 1 and len(big) <= 10 and big.lower() in spoken else None
        if len(words) < 2 and not big:
            return None
        return {"type": "poster", "person": person, "words": words if len(words) >= 2 else [], "big": big}
    if kind == "board":
        center = " ".join(str(data.get("center") or "").split())
        items = [{"name": " ".join(str(i["name"]).split()), "note": " ".join(str(i.get("note") or "").split()) or None}
                 for i in data.get("items") or [] if isinstance(i, dict) and i.get("name")
                 and said_words(str(i["name"]), text, 0.5)][:5]
        for item in items:
            if item["note"] and (len(item["note"].split()) > 6 or not said_words(item["note"], text, 0.6)):
                item["note"] = None
        if not center or not said_words(center, text, 0.5) or len(items) < 3:
            return None
        return {"type": "board", "center": center, "items": items}
    if kind == "post":
        author = " ".join(str(data.get("author") or "").split())
        line = " ".join(str(data.get("text") or "").split()).strip("«»\"“” ")
        if not author or not said_words(author, text, 0.5) or not 3 <= len(line.split()) <= 40 \
                or not said_words(line, text, 0.85) or not POSTED.search(text):
            return None
        platform = str(data.get("platform") or "").lower() or None
        if platform not in ("x", "instagram", "facebook", "tiktok") or not re.search(
                {"x": r"\b(?:twitter|x|tuite|tweet)", "instagram": r"instagram", "facebook": r"facebook",
                 "tiktok": r"tiktok"}[platform], text, re.IGNORECASE):
            platform = None
        date = str(data.get("date") or "").strip() or None
        if date and not (_numbers(date) and said(date, text)):
            date = None
        return {"type": "post", "author": author, "text": line, "platform": platform, "date": date}
    if kind in GAME:
        return game_graphic(kind, data, text)
    if kind in ("hora", "documento"):                      # sólo el tema «recortes» (pipeline/recortes.py)
        from .recortes import piece

        return piece(kind, data, text)
    if kind == "frase":                                    # sólo con graphics.photo_phrase (pipeline/frase_foto.py)
        from .frase_foto import clean as phrase_clean

        return phrase_clean(data, text)
    if kind in ARGUMENT:
        return argument_graphic(kind, data, text)
    if kind == "kinetic":
        spoken = set(re.findall(r"\w+", text.lower()))
        lines = [str(line) for line in (data.get("lines") or []) if str(line).strip()][:3]
        words = [w for line in lines for w in re.findall(r"\w+", line.lower())]
        if not lines or len(words) > 10 or not set(words) <= spoken:
            return None
        return {"type": "kinetic", "lines": lines}
    return None


# --- planning -----------------------------------------------------------------------------------

COUNTDOWN = re.compile(r"^\W*(?:y\s+)?(?:(?:en\s+)?el\s+)?(?:n[úu]mero|puesto|posici[óo]n)\s+(\d+|[a-záéíóúü]+)\b(.*)$",
                       re.IGNORECASE)


def countdown_marks(sents: list[dict[str, Any]]) -> list[tuple[int, int, str]]:
    """(sentence, rank, name) where the script itself opens each position: a sentence that STARTS with «Número
    diez.», «Puesto 3:», «En el número siete,» («Antes del número uno, hablemos…» is not one). The name is the rest
    of that sentence or the short sentence after it («Número diez. El relevo de Seúl.»)."""

    out: list[tuple[int, int, str]] = []
    for i, s in enumerate(sents):
        match = COUNTDOWN.match(s["text"].strip())
        if not match:
            continue
        word, rest = match.group(1), match.group(2).strip(" .,:;-—")
        values = {float(word)} if word.isdigit() else _spelled_numbers(word)
        if len(values) != 1 or not 1 <= (rank := int(next(iter(values)))) <= 100 or any(r == rank for _, r, _ in out):
            continue
        following = sents[i + 1]["text"].strip() if i + 1 < len(sents) else ""
        name = rest or (following.rstrip(".") if len(following.split()) <= 8 else "")
        name = " ".join(name.split()[:8])
        out.append((i, rank, name[:1].upper() + name[1:]))        # «Número diez: el puente…» → «El puente…»
    return out


def ranking(ctx: RunContext, sents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ranking videos: a "#N/total" card where each position is introduced and, when it is a place, a map that
    flies to it right after. Every position gets its card (no spacing rule between them). When the script opens
    its positions with «Número diez.» those sentences decide (every one gets its card, even if the LLM missed it);
    the LLM only adds names, subtitles, stats and places."""

    cfg = ctx.section("graphics")
    listing = "\n".join(f"[{s['n']}] ({s['start']:.0f}s) {s['text']}" for s in sents)
    try:
        result = complete_json(ctx, stage=STAGE, section="planner", max_tokens=6000, user=listing[:80000],
                               system=RANK_SYSTEM)
    except Exception as error:  # the marks of the script are enough for the cards
        print(f"   Datos del ranking no disponibles: {str(error)[:120]}")
        result = {}
    items = [i for i in (result.get("items") or []) if isinstance(i, dict) and isinstance(i.get("rank"), int)]
    marks = countdown_marks(sents)
    total = result.get("total") if isinstance(result.get("total"), int) else None
    if len(marks) >= 3:
        by_rank = {i["rank"]: i for i in items}
        total = total or max(r for _, r, _ in marks)
        items = [{**by_rank.get(rank, {}), "rank": rank, "sentence": n,
                  "name": by_rank.get(rank, {}).get("name") or name or f"Número {rank}"} for n, rank, name in marks]
    seconds, map_seconds = float(cfg.get("rank_seconds", 5)), float(cfg.get("rank_map_seconds", 4.5))
    countries = country_names(ctx.root) if cfg.get("rank_map", True) else set()
    starts = sorted(sents[_as_int(i.get("sentence"))]["start"] for i in items if 0 <= _as_int(i.get("sentence")) < len(sents))
    out: list[dict[str, Any]] = []
    for item in sorted(items, key=lambda i: _as_int(i.get("sentence"))):
        n, rank = _as_int(item.get("sentence")), item.get("rank")
        if not 0 <= n < len(sents) or not item.get("name") or any(o["graphic"].get("rank") == rank for o in out):
            continue
        intro = " ".join(s["text"] for s in sents[n: n + 2])
        if not said(rank, intro):
            continue
        passage = " ".join(s["text"] for s in sents[n: n + 6])
        stats = [x for x in (item.get("stats") or []) if isinstance(x, dict) and x.get("value") and said(x["value"], passage)]
        subtitle = item.get("subtitle") if isinstance(item.get("subtitle"), str) and item["subtitle"].strip() else None
        start = sents[n]["start"]
        if out and start < out[-1]["end"] + 1:
            continue
        card = {"type": "rank", "rank": rank, "total": total, "name": str(item["name"]), "subtitle": subtitle,
                "stats": [{"label": str(x.get("label", "")), "value": str(x["value"])} for x in stats[:3]]}
        out.append({"start": start, "end": start + seconds, "graphic": card, "ranked": True})
        following = next((t for t in starts if t > start), float("inf"))
        where = geocode(ctx, str(item["place"])) if countries and item.get("place") else None
        if where and start + seconds + map_seconds + 1 <= following:      # never pushes the next position's card out
            country = {c.lower(): c for c in countries}.get(str(item.get("country") or "").lower())
            out.append({"start": start + seconds, "end": start + seconds + map_seconds, "ranked": True,
                        "graphic": {"type": "map", "title": None, "countries": [country] if country else [],
                                    "points": [{"name": str(item["name"]), "lon": where[0], "lat": where[1], "note": None}],
                                    "route": False, "zoom": 0, "globe": False}})
    if marks:
        print(f"   Ranking: {len([o for o in out if o['graphic']['type'] == 'rank'])} tarjetas para "
              f"{len(marks)} puestos del guion")
    return out


def banned(ctx: RunContext, sents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """"Banned" videos: a card with a stamp where each banned element is introduced."""

    listing = "\n".join(f"[{s['n']}] ({s['start']:.0f}s) {s['text']}" for s in sents)
    try:
        result = complete_json(ctx, stage=STAGE, section="planner", max_tokens=5000, user=listing[:80000],
                               system=BANNED_SYSTEM)
    except Exception as error:  # the video is complete without them
        print(f"   Tarjetas de prohibidos no disponibles: {str(error)[:120]}")
        return []
    seconds = float(ctx.section("graphics").get("banned_seconds", 5.5))
    w = fixed_words(ctx)
    out: list[dict[str, Any]] = []
    for item in sorted((i for i in (result.get("items") or []) if isinstance(i, dict)), key=lambda i: _as_int(i.get("sentence"))):
        n = _as_int(item.get("sentence"))
        if not 0 <= n < len(sents) or not item.get("name"):
            continue
        intro, passage = " ".join(s["text"] for s in sents[n: n + 2]), " ".join(s["text"] for s in sents[max(0, n - 1): n + 8])
        if not said_words(item["name"], passage, 0.5):
            continue
        start = sents[n]["start"]
        if out and start < out[-1]["end"] + 8:
            continue
        year = str(item["year"]) if item.get("year") and said(item["year"], passage) and _numbers(str(item["year"])) else None
        number = item.get("number") if isinstance(item.get("number"), int) and said(item["number"], intro) else None
        out.append({"start": start, "end": start + seconds, "ranked": True, "graphic": {
            "type": "banned", "name": str(item["name"]), "number": number,
            "who": item.get("who") if item.get("who") and said_words(item["who"], passage) else None,
            "reason": item.get("reason") if item.get("reason") and said_words(item["reason"], passage, 0.7) else None,
            "stamp": w["stamp"], "since": f"{w['since']} {year}" if year else None}})
    return out


def tier(ctx: RunContext, sents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tier lists: the board with every element placed so far, each new one flying into its row."""

    listing = "\n".join(f"[{s['n']}] ({s['start']:.0f}s) {s['text']}" for s in sents)
    try:
        result = complete_json(ctx, stage=STAGE, section="planner", max_tokens=5000, user=listing[:80000],
                               system=TIER_SYSTEM)
    except Exception as error:  # the video is complete without them
        print(f"   Tier list no disponible: {str(error)[:120]}")
        return []
    tiers = [str(t).strip()[:12] for t in (result.get("tiers") or []) if str(t).strip()][:7]
    if len(tiers) < 2:
        return []
    seconds = float(ctx.section("graphics").get("tier_seconds", 4.5))
    placed: list[dict[str, str]] = []
    out: list[dict[str, Any]] = []
    for item in sorted((i for i in (result.get("items") or []) if isinstance(i, dict)), key=lambda i: _as_int(i.get("sentence"))):
        n, name, level = _as_int(item.get("sentence")), str(item.get("name") or "").strip(), str(item.get("tier") or "").strip()
        if not 0 <= n < len(sents) or not name or level not in tiers or any(p["name"] == name for p in placed):
            continue
        if not said_words(name, " ".join(s["text"] for s in sents[max(0, n - 2): n + 2]), 0.5):
            continue
        start = sents[n]["start"]
        if out and start < out[-1]["end"] + 0.5:
            continue
        placed.append({"name": name[:40], "tier": level})
        out.append({"start": start, "end": start + seconds, "ranked": True, "graphic": {
            "type": "tier", "tiers": tiers, "items": [dict(p) for p in placed], "current": len(placed) - 1}})
    return out


def iceberg(ctx: RunContext, sents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Iceberg videos: at each new level the camera sinks to it; the cases of the levels above stay written."""

    listing = "\n".join(f"[{s['n']}] ({s['start']:.0f}s) {s['text']}" for s in sents)
    try:
        result = complete_json(ctx, stage=STAGE, section="planner", max_tokens=5000, user=listing[:80000],
                               system=ICEBERG_SYSTEM)
    except Exception as error:  # the video is complete without them
        print(f"   Iceberg no disponible: {str(error)[:120]}")
        return []
    levels = [lv for lv in sorted((x for x in (result.get("levels") or []) if isinstance(x, dict)), key=lambda x: _as_int(x.get("sentence")))
              if 0 <= _as_int(lv.get("sentence")) < len(sents) and str(lv.get("title") or "").strip()][:12]
    if len(levels) < 2:
        return []
    titles = [str(lv["title"]).strip()[:40] for lv in levels]
    items = [{"name": str(i["name"]).strip()[:40], "level": _as_int(i.get("level")) - 1, "sentence": _as_int(i.get("sentence"))}
             for i in (result.get("items") or []) if isinstance(i, dict) and str(i.get("name") or "").strip()
             and 1 <= _as_int(i.get("level")) <= len(levels) and 0 <= _as_int(i.get("sentence")) < len(sents)
             and said_words(i["name"], " ".join(s["text"] for s in sents[max(0, _as_int(i["sentence"]) - 1): _as_int(i["sentence"]) + 2]), 0.5)]
    seconds = float(ctx.section("graphics").get("iceberg_seconds", 5))
    out: list[dict[str, Any]] = []
    for k, level in enumerate(levels):
        start = sents[_as_int(level["sentence"])]["start"]
        if out and start < out[-1]["end"] + 1:
            continue
        before = [{"name": i["name"], "level": i["level"]} for i in items if i["level"] < k and sents[i["sentence"]]["start"] < start]
        out.append({"start": start, "end": start + seconds, "ranked": True, "graphic": {
            "type": "iceberg", "levels": titles, "current": k, "items": before[-40:]}})
    return out


def _numbers_or_figure(line: str, text: str) -> bool:
    """A line worth the magnifying glass carries a figure, said in the script as a number or in words."""

    if _numbers(line):
        return said(line, text)
    return bool(re.search(r"\b(un|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|veinte|cien|mil|"
                          r"millón|millones|primer|primera|único|única)\b", line.lower()))


DATA_FILE = "datos.csv"


def _data_number(text: str) -> float | None:
    """'1.234,5' / '1,234.5' / '1234.5' / '12 %' → float (None if it is not a number)."""

    value = re.sub(r"[^\d,.\-]", "", str(text))
    if not re.search(r"\d", value):
        return None
    if "," in value and "." in value:
        value = value.replace(".", "").replace(",", ".") if value.rfind(",") > value.rfind(".") else value.replace(",", "")
    elif "," in value:
        value = value.replace(",", ".") if len(value.split(",")[-1]) != 3 else value.replace(",", "")
    elif value.count(".") > 1 or (value.count(".") == 1 and len(value.split(".")[-1]) == 3
                                  and value.split(".")[0].lstrip("-") not in ("", "0")):
        value = value.replace(".", "")
    try:
        return float(value)
    except ValueError:
        return None


def read_data(path: Path) -> tuple[str, list[dict[str, Any]]]:
    """materiales/<slug>/datos.csv: first row = header (label column, then one column per bar), then one row
    per step (year, date…). Returns (the label column's name, steps)."""

    import csv

    text = path.read_text("utf-8-sig")
    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(text.splitlines(), dialect) if any(c.strip() for c in r)]
    if len(rows) < 3 or len(rows[0]) < 2:
        raise ValueError(f"{path.name}: hacen falta una cabecera y al menos 2 filas con 2 columnas o más")
    names = [c.strip() for c in rows[0][1:]]
    steps = []
    for row in rows[1:]:
        values = {n: v for n, cell in zip(names, row[1:]) if n and (v := _data_number(cell)) is not None}
        if row and row[0].strip() and values:
            steps.append({"label": row[0].strip(), "values": values})
    return rows[0][0].strip(), steps


def data_race(ctx: RunContext, sents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Data videos (format "datos"): the bar chart race of materiales/<slug>/datos.csv comes in each time the
    narration says one of its steps ("en 1990…"), animating from the last step shown to that one; footage
    plays in between. The last step shown stays a little longer."""

    path = ctx.materials_dir / DATA_FILE
    if not path.is_file():
        print(f"   Formato de datos sin {path.relative_to(ctx.root)}: no hay carrera de barras")
        return []
    column, steps = read_data(path)
    cfg = ctx.section("datos")
    title = str(cfg.get("titulo") or cfg.get("title") or column or "")
    unit = cfg.get("unidad") or cfg.get("unit")
    seconds, gap = float(cfg.get("segundos", 7)), float(cfg.get("separacion", 3))
    out: list[dict[str, Any]] = []
    shown, cursor = -1, 0
    for i, step in enumerate(steps):
        wanted = set(re.findall(r"\w+", step["label"].lower()))
        found = next((s for s in sents[cursor:] if wanted <= set(re.findall(r"\w+", s["text"].lower()))), None)
        if found is None:
            continue
        cursor = found["n"] + 1
        start = found["start"]
        if out and start < out[-1]["end"] + gap:
            continue
        span = steps[max(0, shown if shown >= 0 else i - 2): i + 1]
        if len(span) < 2:
            span = [step, step]
        out.append({"start": start, "end": start + min(seconds, 2.5 + 1.5 * len(span)), "ranked": True,
                    "graphic": {"type": "race", "title": title, "unit": unit, "steps": span}})
        shown = i
    if out:
        out[-1]["end"] += float(cfg.get("final_extra", 3))
    return out


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


WEAK_HINT = ("Las frases marcadas con ⚠ no tienen buen metraje (imagen floja o de relleno): pon los gráficos PRIMERO "
             "ahí, con el tipo que mejor explique esa frase (kinetic para una idea abstracta, chart/scale/compare para "
             "cifras). Solo después reparte el resto.")
STRONG_HINT = ("Las frases marcadas con ★ tienen el MEJOR metraje del vídeo (el momento que el espectador quiere ver): "
               "no pongas gráficos encima, salvo strobe, replay o split, que usan ese mismo metraje.")
CANDIDATES_HINT = ("Propón hasta {ask} candidatos ordenados de mejor a peor: después se eligen {count} con variedad "
                   "de tipos y bien repartidos, así que propón tipos distintos.")
FOOTAGE_TYPES = {"strobe", "replay", "split", "spotlight"}      # these show the shot's own footage: welcome over the best clips


def argument_graphic(kind: str, data: dict[str, Any], text: str) -> dict[str, Any] | None:
    """The argument cards, with only what the script says (nothing invented: every line must be in the passage)."""

    def words(value: Any, most: int, share: float = 0.7) -> str | None:
        line = " ".join(str(value or "").split()).strip("«»\"“” ")
        return line if line and len(line.split()) <= most and said_words(line, text, share) else None

    if kind == "ficha":
        name = words(data.get("name"), 5, 0.75)
        if not name:
            return None
        return {"type": "ficha", "name": name, "origin": words(data.get("origin"), 5), "line": words(data.get("line"), 12)}
    if kind == "prueba":
        rows = []
        for row in (data.get("rows") or [])[:4]:
            if not isinstance(row, dict):
                continue
            source, fact, match = words(row.get("source"), 5), words(row.get("fact"), 6), words(row.get("match"), 5)
            if source and fact and match and isinstance(row.get("ok"), bool):
                rows.append({"source": source, "fact": fact, "match": match, "ok": row["ok"]})
        return {"type": "prueba", "title": words(data.get("title"), 5), "rows": rows} if rows else None
    if kind == "afirmacion":
        label, claim, verdict = words(data.get("label"), 4, 0.6), words(data.get("claim"), 14, 0.75), \
            words(data.get("verdict"), 3, 0.6)
        if not (label and claim and verdict and isinstance(data.get("ok"), bool)):
            return None
        return {"type": "afirmacion", "label": label, "claim": claim, "verdict": verdict, "ok": data["ok"]}
    if kind == "lista":
        title = words(data.get("title"), 5)
        items = [w for w in (words(i, 5) for i in (data.get("items") or [])[:6]) if w]
        return {"type": "lista", "title": title, "items": items} if title and 3 <= len(items) <= 6 else None
    return None


def game_graphic(kind: str, data: dict[str, Any], text: str) -> dict[str, Any] | None:
    """The video-game graphics, with only what the script says."""

    if kind == "wanted":
        title = " ".join(str(data.get("title") or "").split())
        if not title or len(title.split()) > 7 or not said_words(title, text, 0.6):
            return None
        stars = _num(data.get("stars"))
        stars = int(stars) if stars is not None and float(stars).is_integer() and 1 <= stars <= 5 \
            and said(int(stars), text) and re.search(r"estrella|star|stern|étoile|stell|estrela", text, re.IGNORECASE) else None
        return {"type": "wanted", "title": title, "stars": stars}
    if kind == "phone":
        sender = " ".join(str(data.get("from") or "").split())
        line = " ".join(str(data.get("text") or "").split()).strip("«»\"“” ")
        if not sender or not said_words(sender, text, 0.5) or not 2 <= len(line.split()) <= 30 \
                or not said_words(line, text, 0.85):
            return None
        call = str(data.get("kind") or "") == "llamada" and re.search(r"llam|call|anruf|appel|chiam|lig", text, re.IGNORECASE)
        return {"type": "phone", "from": sender, "text": line, "kind": "llamada" if call else "sms"}
    if kind == "gps":
        place = " ".join(str(data.get("place") or "").split())
        if not place or len(place.split()) > 5 or not said_words(place, text, 0.75):
            return None
        note = " ".join(str(data.get("note") or "").split()) or None
        if note and (len(note.split()) > 6 or not said_words(note, text, 0.6)):
            note = None
        distance = str(data.get("distance") or "").strip() or None
        if distance and not (_numbers(distance) and said(distance, text)):
            distance = None
        return {"type": "gps", "place": place, "note": note, "distance": distance}
    return None


def reading_seconds(graphic: dict[str, Any]) -> float:
    """Time to take a graphic in: a couple of seconds to land plus ~0.3 s per word on screen."""

    words = 0

    def walk(value: Any) -> None:
        nonlocal words
        if isinstance(value, dict):
            for k, v in value.items():
                if k not in ("type", "media", "focus", "query", "board", "flip", "chart", "axis", "better", "sign"):
                    walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str):
            words += len(value.split())
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            words += 1

    walk(graphic)
    return 2.0 + 0.3 * words


def choose(candidates: list[dict[str, Any]], count: int, duration: float, cfg: dict[str, Any],
           taken: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The best `count` graphics among the candidates: the LLM's order, over weak footage first, never over
    the best footage (unless the graphic shows it), at most `max_per_type` of a kind, never the same kind
    twice in a row, ≥ 25 s apart, and spread: a stretch of the video without graphics is preferred."""

    most = int(cfg.get("max_per_type", 2))
    bins = max(1, count)
    where = lambda c: min(bins - 1, int(c["start"] / max(duration, 1.0) * bins))  # noqa: E731

    def value(rank: int, c: dict[str, Any]) -> float:
        v = 1.0 - 0.6 * rank / max(1, len(candidates)) + 0.6 * min(1.0, c["weak"] / 2)
        if c["strong"]:
            v += 0.3 if c["graphic"]["type"] in FOOTAGE_TYPES else -1.5
        return v

    def fits(c: dict[str, Any], chosen: list[dict[str, Any]]) -> bool:
        kind = c["graphic"]["type"]
        if sum(o["graphic"]["type"] == kind for o in chosen) >= (2 if kind == "kinetic" else most):
            return False
        if any(c["start"] < o["end"] + 25 and o["start"] < c["end"] + 25 for o in chosen) \
                or any(c["start"] < o["end"] + 3 and o["start"] < c["end"] + 3 for o in taken):
            return False
        before = max((o for o in chosen if o["start"] < c["start"]), key=lambda o: o["start"], default=None)
        after = min((o for o in chosen if o["start"] > c["start"]), key=lambda o: o["start"], default=None)
        return not ((before and before["graphic"]["type"] == kind) or (after and after["graphic"]["type"] == kind))

    base = [(value(rank, c), rank, c) for rank, c in enumerate(candidates)]
    chosen: list[dict[str, Any]] = []
    while len(chosen) < count:
        filled = {where(o) for o in chosen}
        options = [(v + (0.4 if where(c) not in filled else 0.0), rank, c) for v, rank, c in base
                   if c not in chosen and fits(c, chosen)]
        if not options:
            break
        best = max(options, key=lambda x: (x[0], -x[1]))
        if best[0] < -0.2:
            break
        chosen.append(best[2])
    return [{"start": c["start"], "end": c["end"], "graphic": c["graphic"]} for c in chosen]


def plan(ctx: RunContext, sents: list[dict[str, Any]], duration: float, weak: set[int] | None = None,
         strong: set[int] | None = None) -> list[dict[str, Any]]:
    """[{"start": voice s, "end": voice s, "graphic": {...}}] validated against the narration.

    `weak`: sentences with poor footage (graphics.cover_weak), offered to the LLM first; `strong`: the best
    footage, kept clear. The LLM proposes about twice as many as needed and `choose` keeps the best mix."""

    cfg = ctx.section("graphics")
    if not cfg.get("enabled", True) or not sents:
        return []
    passes = {"ranking": ranking, "precios-pais": ranking, "prohibidos": banned, "tier-list": tier, "iceberg": iceberg,
              "datos": data_race}
    fmt_pass = passes.get(ctx.config.get("format"))
    if fmt_pass is None and len(countdown_marks(sents)) >= 3:   # «Número diez.»: a countdown whatever the format
        fmt_pass = ranking
    ranked = fmt_pass(ctx, sents) if fmt_pass else []
    fmt = str(ctx.config.get("format") or "")
    every = float((cfg.get("seconds_per_format") or {}).get(fmt)
                  or ctx.format.get("segundos_por_grafico") or cfg.get("seconds_per_graphic", 100))
    count = max(1, round(duration / every))
    count = min(count, int(cfg.get("max", 8)))
    own = [str(t) for t in ctx.format.get("tipos") or []]             # graphics the format needs, whatever the channel
    extra = cfg.get("extra_types", PAPER)
    from .canal_juego import is_game_channel

    game = is_game_channel(ctx.config)
    listed = set(cfg.get("types") or []) | set(own)
    argument = game or bool(cfg.get("argument", False))
    from .recortes import PIECES, PIECES_HINT, pieces_active

    pieces = pieces_active(ctx)                     # graphics.style: recortes → el reloj y el documento
    from . import frase_foto

    phrase = frase_foto.active(ctx)                 # graphics.photo_phrase → la foto de archivo con la frase
    allowed = [t for t in dict.fromkeys([*cfg.get("types", TYPES), *own, *(extra or []), *(GAME if game else ()),
                                         *(ARGUMENT if argument else ()), *(PIECES if pieces else ()),
                                         *(frase_foto.KINDS if phrase else ())])
               if t in TYPES and not (ranked and t == "rank") and (t not in GAME or game or t in listed)
               and (t not in ARGUMENT or argument or t in listed) and (t not in PIECES or pieces)
               and (t not in frase_foto.KINDS or phrase)]
    weak, strong = weak or set(), (strong or set()) - (weak or set())
    if weak:   # one more graphic per 3 weak sentences, within the channel's maximum
        count = min(int(cfg.get("max", 8)), count + len(weak) // 3)
    ask = min(2 * count, count + 8)
    mark = lambda n: "⚠ " if n in weak else "★ " if n in strong else ""  # noqa: E731
    listing = "\n".join(f"[{s['n']}] ({s['start']:.0f}s) {mark(s['n'])}{s['text']}" for s in sents)
    try:
        proposed = complete_json(ctx, stage=STAGE, section="planner", max_tokens=8000, user=listing[:80000],
                                 system=SYSTEM.format(count=ask, refs=", ".join(REFERENCES))
                                 + f"\nTipos permitidos en este canal: {', '.join(allowed)}."
                                 + (f"\n{str(ctx.format['graficos']).strip()}" if ctx.format.get("graficos") else "")
                                 + (f"\n{cfg['hint']}" if cfg.get("hint") else "")
                                 + (f"\n{PIECES_HINT}" if pieces else "")
                                 + (f"\n{frase_foto.HINT}" if phrase else "")
                                 + "\n" + CANDIDATES_HINT.format(ask=ask, count=count)
                                 + (f"\n{WEAK_HINT}" if weak else "")
                                 + (f"\n{STRONG_HINT}" if strong else "")).get("graphics", [])
    except Exception as error:  # graphics are a bonus: the video is complete without them
        print(f"   Gráficos no disponibles: {str(error)[:120]}")
        return []
    countries = country_names(ctx.root)
    min_s, max_s = float(cfg.get("min_seconds", 4)), float(cfg.get("max_seconds", 12))
    candidates: list[dict[str, Any]] = []
    for item in proposed:
        if not isinstance(item, dict):
            continue
        try:
            kind, first, last = str(item["type"]), int(item["from"]), int(item["to"])
        except (KeyError, TypeError, ValueError):
            continue
        if kind not in allowed or not (0 <= first <= last < len(sents)):
            continue
        # the data must be said in the passage the LLM pointed at (even if the graphic is then shortened)
        nearby = " ".join(s["text"] for s in sents[max(0, first - 3): last + 2])
        graphic = clean(kind, item.get("data") or {}, nearby, ctx, countries)
        if not graphic:
            continue
        need = min(max_s, max(min_s, reading_seconds(graphic)))      # long enough to be read, no longer
        while last > first and sents[last]["end"] - sents[first]["start"] > max_s:
            last -= 1
        while last + 1 < len(sents) and sents[last]["end"] - sents[first]["start"] < need:
            last += 1
        start, end = sents[first]["start"], min(sents[last]["end"], sents[first]["start"] + max_s)   # long sentences: first 12 s
        if start < 20 or end - start < min_s * 0.8:
            continue
        span = range(first, last + 1)
        candidates.append({"start": start, "end": end, "graphic": graphic,
                           "weak": sum(n in weak for n in span), "strong": any(n in strong for n in span)})
    out = choose(candidates, count, duration, cfg, ranked)
    # graphics.max_card_share: the argument cards never take more than this part of the video (the reference had
    # 35-40 %, but its other footage was real proof: a video of cards with little footage is not the same)
    budget, used = float(cfg.get("max_card_share", 0.35)) * duration, 0.0
    kept = []
    for o in sorted(out, key=lambda o: o["start"]):
        if o["graphic"]["type"] in ARGUMENT:
            if used + (o["end"] - o["start"]) > budget:
                continue
            used += o["end"] - o["start"]
        kept.append(o)
    out = kept
    if candidates:
        kinds = ", ".join(o["graphic"]["type"] for o in sorted(out, key=lambda o: o["start"]))
        print(f"   Gráficos: {len(out)} elegidos de {len(candidates)} candidatos ({kinds})")
    return sorted([*ranked, *out], key=lambda g: g["start"])


def portrait(ctx: RunContext, name: str, people: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The athlete-card cutout of the person called `name` (full name, or a surname only one
    person has — "Yulo" must not pick his brother), with the centre of the face for avatars."""

    wanted = set(re.findall(r"\w+", name.lower()))
    names = [set(re.findall(r"\w+", p["name"].lower())) for p in people]
    exact = [p for p, n in zip(people, names) if wanted and wanted >= n]
    partial = [p for p, n in zip(people, names) if wanted and wanted & n]
    person = exact[0] if exact else partial[0] if len(partial) == 1 else None
    if person is None:
        return None
    media = {"src": person["image"], "kind": "image", "source": "web", "credit": person.get("credit", ""), "layout": "person"}
    focus = face_focus(ctx, ctx.work_dir / person["image"])
    if focus:
        media["focus"] = list(focus)
    return media


def face_focus(ctx: RunContext, path: Path) -> tuple[float, float] | None:
    import cv2
    import numpy as np

    from .analysis.detectors import Detectors

    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    if image.ndim == 3 and image.shape[2] == 4:                # transparent cutout over grey
        alpha = image[:, :, 3:4] / 255.0
        image = (image[:, :, :3] * alpha + 128 * (1 - alpha)).astype(np.uint8)
    try:
        return Detectors(cache_dir=ctx.cache_dir).face_centre(image)
    except Exception:
        return None

"""Sonda de señales (paso 0 de prompts/olas-y-nichos-por-idioma-prompt.md): ¿responden desde este servidor las
fuentes gratuitas de las olas, sin proxy y por el proxy residencial, y cuánto tardan?

`python main.py --sonda-senales`. Solo lee. Lo único que escribe es out/_senales/sonda.txt (y, en el punto 7, el
libro de cuota y la caché de la API de YouTube, por donde pasa siempre toda la cuota: 11 unidades).

Fuentes (cada una `attempts` veces, 20 por defecto, por cada vía):
1. Wikipedia, visitas diarias de un artículo (API REST de Wikimedia)
2. Wikipedia, los más vistos de un día
3. Wikipedia, el mismo artículo en otros idiomas (`prop=langlinks`)
4. Google Trends, RSS de «tendencias de ahora» por país
5. Google Trends, interés en el tiempo con la propiedad de YouTube (las mismas llamadas que hacen las librerías
   no oficiales: la página para la cookie, `api/explore` y `api/widgetdata/multiline`; ninguna librería)
6. Autocompletado de YouTube con `hl` y `gl` de cada idioma
7. `videos.list` con `chart=mostPopular`, una vez por país (1 unidad cada uno; por la API, sin proxy)

Wikimedia pide un User-Agent con un contacto: `senales.contacto` en config.local.yaml (nunca en config.yaml, que va
al repositorio público); si está vacío, la página pública del repositorio. Va solo a Wikimedia y no sale en el informe.
Las credenciales del proxy no salen nunca: solo su host.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

REPORT = Path("out/_senales/sonda.txt")
# Wikimedia acepta una web como contacto: la del repositorio, que ya es pública. Un correo, solo en config.local.yaml
DEFAULT_CONTACT = "https://github.com/IsaacAndreu/edit-vid3"
ATTEMPTS = 20
TIMEOUT = 10.0
# Un navegador corriente para los hosts de Google (lo que mandan las librerías de Trends); a Wikimedia, el nuestro
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")
# Segundos mínimos entre dos peticiones al mismo host. Wikimedia: 5 por segundo como mucho (lo pide el plan).
PACE = {"wikimedia.org": 0.2, "wikipedia.org": 0.2, "trends.google.com": 2.0, "suggestqueries.google.com": 0.25}

# Entradas de prueba, no datos: el artículo de la Luna en cada Wikipedia, una búsqueda por país para Trends y el
# autocompletado. Lo que se mide es si la fuente responde, no lo que dice.
MOON = {"en": "Moon", "es": "Luna", "pt": "Lua", "de": "Mond", "fr": "Lune", "it": "Luna", "cs": "Měsíc",
        "id": "Bulan", "pl": "Księżyc", "nl": "Maan", "tr": "Ay"}
COUNTRY = {"en": "US", "es": "ES", "pt": "BR", "de": "DE", "fr": "FR", "it": "IT", "cs": "CZ", "id": "ID",
           "pl": "PL", "nl": "NL", "tr": "TR"}
TERMS = {"en": "deep sea", "es": "fondo del mar", "pt": "fundo do mar", "de": "Tiefsee", "fr": "abysses",
         "it": "abissi", "cs": "hlubiny oceánu", "id": "laut dalam", "pl": "głębiny oceanu", "nl": "diepzee",
         "tr": "derin deniz"}
POPULAR_REGIONS = ("DE", "FR", "IT", "ES", "MX", "BR", "CZ", "ID", "PL", "NL", "TR")
LANGS = ("en", "es", "pt", "de", "fr", "it", "cs", "id", "pl", "nl", "tr")

SOURCES = (
    ("wiki_articulo", "1. Wikipedia, visitas de un artículo"),
    ("wiki_top", "2. Wikipedia, los más vistos del día"),
    ("wiki_langlinks", "3. Wikipedia, el mismo artículo en otros idiomas"),
    ("trends_rss", "4. Google Trends, RSS de tendencias"),
    ("trends_interes", "5. Google Trends, interés en el tiempo (propiedad YouTube)"),
    ("autocompletado", "6. Autocompletado de YouTube"),
)


class Fallo(Exception):
    """Una respuesta que no sirve: el motivo corto que sale en el recuento."""


class Vacio(Fallo):
    """La fuente respondió bien, pero sin datos para esa entrada (en Trends: un término con poco volumen). No es que
    la fuente esté caída: cuenta como respuesta."""


def _n(value: Any) -> str:
    return f"{int(value or 0):,}".replace(",", ".")


@dataclass
class Tally:
    ok: int = 0
    times: list[float] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)
    empty: list[str] = field(default_factory=list)
    sample: str = ""

    @property
    def tries(self) -> int:
        return self.ok + len(self.empty) + sum(self.reasons.values())

    @property
    def answered(self) -> int:
        return self.ok + len(self.empty)


def clean(text: Any, limit: int = 60) -> str:
    """Texto de fuera (títulos de Wikipedia, de Trends): una línea, sin controles y corto. Es dato, nada más."""

    value = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


class Pace:
    def __init__(self, sleep: Callable[[float], None], clock: Callable[[], float]) -> None:
        self.sleep, self.clock, self.last = sleep, clock, {}

    def wait(self, url: str) -> float:
        """Espera lo que toque y devuelve cuánto (para no contarlo como lo que tarda la fuente)."""

        host = (urlsplit(url).hostname or "").lower()
        gap = next((v for k, v in PACE.items() if host == k or host.endswith("." + k)), 0.25)
        delay = self.last.get(host, -1e9) + gap - self.clock()
        if delay > 0:
            self.sleep(delay)
        self.last[host] = self.clock()
        return max(0.0, delay)


def _json_after_guard(text: str) -> Any:
    """Las respuestas de Trends empiezan con «)]}'» para que no se lean como script."""

    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise Fallo("sin JSON")
    try:
        return json.loads(text[start:])
    except ValueError as error:
        raise Fallo("JSON roto") from error


class Probe:
    def __init__(self, *, contact: str, session_factory: Callable[[], Any], pace: Pace, clock: Callable[[], float],
                 today: date, proxy: str = "", suffix: str = "") -> None:
        self.contact, self.session_factory, self.pace, self.clock = contact, session_factory, pace, clock
        self.today, self.proxy, self.suffix = today, proxy, suffix
        self.waited = 0.0

    # ---- red --------------------------------------------------------------------------------------
    def _proxies(self) -> dict[str, str] | None:
        if not self.proxy:
            return None
        from .sourcing.proxy_sessions import SESSION_SUFFIX, is_residential, new_session_id, with_sticky_session

        url = self.proxy
        if is_residential(url):      # una sesión (una IP) por intento, como hace el programa con cada vídeo
            url = with_sticky_session(url, new_session_id(), suffix=self.suffix or SESSION_SUFFIX)
        return {"http": url, "https": url}

    def _get(self, session: Any, url: str, params: dict[str, Any] | None = None, *, wiki: bool = False,
             proxies: dict[str, str] | None = None) -> Any:
        self.waited += self.pace.wait(url)
        ua = f"edit-vid3/0.1 (sonda de señales; {self.contact})" if wiki else BROWSER_UA
        try:
            response = session.get(url, params=params, headers={"User-Agent": ua}, proxies=proxies, timeout=TIMEOUT)
        except Exception as error:   # requests.* y lo que lance un proxy caído
            name = type(error).__name__
            if "Proxy" in name:
                raise Fallo("el proxy no conecta") from error
            if "Timeout" in name:
                raise Fallo("tiempo agotado") from error
            raise Fallo(f"red: {name}") from error
        if response.status_code != 200:
            raise Fallo(f"HTTP {response.status_code}")
        return response

    # ---- fuentes: cada una devuelve una muestra corta o lanza Fallo -------------------------------
    def wiki_articulo(self, session: Any, i: int, proxies: Any) -> str:
        lang = LANGS[i % len(LANGS)]
        end, start = self.today - timedelta(days=2), self.today - timedelta(days=31)
        url = (f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{lang}.wikipedia/all-access/user/"
               f"{quote(MOON[lang].replace(' ', '_'), safe='')}/daily/{start:%Y%m%d}00/{end:%Y%m%d}00")
        items = (self._get(session, url, wiki=True, proxies=proxies).json() or {}).get("items") or []
        if not items:
            raise Vacio(lang)
        return f"{lang}.wikipedia «{clean(MOON[lang])}»: {len(items)} días, {_n(items[-1].get('views'))} visitas el {end:%d-%m}"

    def wiki_top(self, session: Any, i: int, proxies: Any, *, day: date | None = None) -> str:
        lang = LANGS[i % len(LANGS)]
        day = day or self.today - timedelta(days=2)
        url = (f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{lang}.wikipedia/all-access/"
               f"{day:%Y}/{day:%m}/{day:%d}")
        items = (self._get(session, url, wiki=True, proxies=proxies).json() or {}).get("items") or []
        articles = (items[0].get("articles") if items else None) or []
        if not articles:
            raise Vacio(lang)
        return f"{lang}.wikipedia, {day:%d-%m}: {len(articles)} artículos en la lista"

    def wiki_langlinks(self, session: Any, i: int, proxies: Any) -> str:
        lang = LANGS[i % len(LANGS)]
        params = {"action": "query", "prop": "langlinks", "titles": MOON[lang], "lllimit": "500", "format": "json",
                  "formatversion": "2"}
        data = self._get(session, f"https://{lang}.wikipedia.org/w/api.php", params, wiki=True, proxies=proxies).json()
        pages = ((data or {}).get("query") or {}).get("pages") or []
        links = (pages[0].get("langlinks") if pages else None) or []
        if not links:
            raise Vacio(lang)
        found = {link.get("lang") for link in links}
        return (f"{lang}.wikipedia «{clean(MOON[lang])}»: en {len(links)} idiomas más; de los nuestros, "
                f"{', '.join(sorted(found & set(LANGS))) or 'ninguno'}")

    def trends_rss(self, session: Any, i: int, proxies: Any) -> str:
        geo = COUNTRY[LANGS[i % len(LANGS)]]
        text = self._get(session, "https://trends.google.com/trending/rss", {"geo": geo}, proxies=proxies).text
        titles = re.findall(r"<item>\s*<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", text, re.S)
        if "<item>" not in text:
            raise Vacio(geo)
        return f"{geo}: {text.count('<item>')} tendencias, p. ej. «{clean(titles[0]) if titles else '?'}»"

    def trends_interes(self, session: Any, i: int, proxies: Any) -> str:
        lang = LANGS[i % len(LANGS)]
        geo, term = COUNTRY[lang], TERMS[lang]
        self._get(session, "https://trends.google.com/", {"geo": geo}, proxies=proxies)       # la cookie NID
        req = {"comparisonItem": [{"keyword": term, "geo": geo, "time": "today 12-m"}], "category": 0,
               "property": "youtube"}
        try:
            explore = _json_after_guard(self._get(session, "https://trends.google.com/trends/api/explore",
                                                  {"hl": "en-US", "tz": "0", "req": json.dumps(req, separators=(",", ":"))},
                                                  proxies=proxies).text)
        except Fallo as error:
            raise Fallo(f"explore: {error}") from error
        widget = next((w for w in explore.get("widgets") or [] if w.get("id") == "TIMESERIES"), None)
        if not widget or not widget.get("token"):
            raise Fallo("explore: sin serie")
        try:
            data = _json_after_guard(self._get(session, "https://trends.google.com/trends/api/widgetdata/multiline",
                                               {"hl": "en-US", "tz": "0", "token": widget["token"],
                                                "req": json.dumps(widget.get("request") or {}, separators=(",", ":"))},
                                               proxies=proxies).text)
        except Fallo as error:
            raise Fallo(f"serie: {error}") from error
        points = ((data or {}).get("default") or {}).get("timelineData") or []
        if not points:
            raise Vacio(f"«{term}» {geo}")
        values = [int((p.get("value") or [0])[0]) for p in points]
        return f"«{term}» en {geo}, YouTube, 12 meses: {len(points)} puntos, interés relativo máximo {max(values)}"

    def autocompletado(self, session: Any, i: int, proxies: Any) -> str:
        lang = LANGS[i % len(LANGS)]
        params = {"client": "firefox", "ds": "yt", "hl": lang, "gl": COUNTRY[lang], "q": TERMS[lang]}
        response = self._get(session, "https://suggestqueries.google.com/complete/search", params, proxies=proxies)
        try:
            data = json.loads(response.content.decode(response.encoding or "utf-8", "replace"))
        except ValueError as error:
            raise Fallo("JSON roto") from error
        if not (isinstance(data, list) and len(data) > 1 and isinstance(data[1], list)):
            raise Fallo("forma rara")
        return f"{lang}/{COUNTRY[lang]} «{TERMS[lang]}»: {len(data[1])} sugerencias" + (
            f", p. ej. «{clean(data[1][0])}»" if data[1] else "")

    # ---- recuento ---------------------------------------------------------------------------------
    def run(self, name: str, attempts: int) -> Tally:
        tally, check = Tally(), getattr(self, name)
        session = self.session_factory()
        for i in range(attempts):
            if name == "trends_interes" or self.proxy:   # sesión nueva: su cookie y, por el proxy, otra IP
                session = self.session_factory()
            started, self.waited = self.clock(), 0.0
            try:
                sample = check(session, i, self._proxies())
            except Vacio as error:
                tally.empty.append(str(error))
                continue
            except Fallo as error:
                tally.reasons[str(error)] = tally.reasons.get(str(error), 0) + 1
                continue
            except Exception as error:   # una respuesta con otra forma: se cuenta, no para la sonda
                key = f"respuesta rara: {type(error).__name__}"
                tally.reasons[key] = tally.reasons.get(key, 0) + 1
                continue
            tally.ok += 1
            tally.times.append(max(0.0, self.clock() - started - self.waited))   # sin la pausa entre peticiones
            tally.sample = tally.sample or sample
        return tally


def _line(way: str, tally: Tally) -> str:
    if not tally.tries:
        return f"   {way}: no probado"
    text = f"   {way}: {tally.answered}/{tally.tries} responden ({round(100 * tally.answered / tally.tries)} %)"
    if tally.empty:
        text += f", {tally.ok} con datos y {len(tally.empty)} vacías"
    if tally.times:
        times = sorted(tally.times)
        p90 = times[min(len(times) - 1, int(round(0.9 * (len(times) - 1))))]
        text += f" · mediana {statistics.median(times) * 1000:.0f} ms · p90 {p90 * 1000:.0f} ms"
    if tally.empty:
        text += " · vacías: " + ", ".join(dict.fromkeys(tally.empty))
    if tally.reasons:
        text += " · fallos: " + ", ".join(f"{n}× {why}" for why, n in sorted(tally.reasons.items(), key=lambda kv: -kv[1]))
    return text


def pick_proxy(config: dict[str, Any], env: str | None) -> tuple[str, str]:
    import os

    """(proxy, etiqueta): el primer proxy residencial configurado; si no hay, el primero de casa; si no, ninguno."""

    from .sourcing.proxy_sessions import is_residential, proxy_host
    from .sourcing.youtube import proxy_list

    cfg = ((config.get("sourcing") or {}).get("youtube") or {})
    ways = proxy_list(env, cfg.get("proxies"), cfg.get("proxy"))
    extra = str(os.environ.get("YOUTUBE_METADATA_PROXY") or cfg.get("metadata_proxy") or "").strip()
    ways += [extra] if extra and extra not in ways else []
    for proxy in ways:
        if is_residential(proxy):
            return proxy, f"proxy residencial ({proxy_host(proxy)})"
    if ways:
        return ways[0], f"proxy de casa ({proxy_host(ways[0])}), no hay residencial configurado"
    return "", ""


def contact_from(config: dict[str, Any]) -> tuple[str, str]:
    """(contacto, de dónde salió): `senales.contacto`, o la página pública del repositorio si está vacío."""

    value = str((config.get("senales") or {}).get("contacto") or "").strip()
    if value:
        return value, "senales.contacto"
    return DEFAULT_CONTACT, "la página del repositorio (por defecto; cámbialo en senales.contacto)"


def popular(api: Any) -> list[str]:
    """Punto 7: la lista de «más populares» de cada país, 1 unidad por país, por el libro de cuota de ytapi."""

    lines, got = [], 0
    for region in POPULAR_REGIONS:
        try:
            rows = api.popular(region, count=50)
        except Exception as error:
            name = type(error).__name__
            lines.append(f"   {region}: fallo ({'sin cuota o sin clave' if name == 'NoKeysLeft' else clean(error, 120)})")
            if name == "NoKeysLeft":
                break
            continue
        got += bool(rows)
        top = rows[0] if rows else {}
        lines.append(f"   {region}: {len(rows)} vídeos" + (f", el primero con {_n(top.get('views'))} visitas"
                                                       if rows else " (lista vacía)"))
    lines.insert(0, f"   {got} de {len(POPULAR_REGIONS)} países devuelven lista (por la API, sin proxy: el proxy no "
                    "cambia nada aquí)")
    return lines


def run(root: Path, *, attempts: int = ATTEMPTS, config: dict[str, Any] | None = None,
        session_factory: Callable[[], Any] | None = None, api: Any = None,
        sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
        today: date | None = None, env_proxy: str | None = None, progress: Callable[[str], None] = print) -> Path:
    import os

    if config is None:
        from .context import RunContext

        config = RunContext.create("_senales", root=root).config
    if env_proxy is None:      # YOUTUBE_PROXY suele estar en .env, que nadie ha cargado aún (python -c, o --sonda-senales)
        from dotenv import load_dotenv

        load_dotenv(root / ".env", override=False)
    contact, contact_origin = contact_from(config)
    if session_factory is None:
        import requests

        session_factory = requests.Session
    today = today or datetime.now(timezone.utc).date()
    proxy, label = pick_proxy(config, os.environ.get("YOUTUBE_PROXY") if env_proxy is None else env_proxy)
    suffix = str(((config.get("sourcing") or {}).get("youtube") or {}).get("proxy_session_suffix") or "")
    pace = Pace(sleep, clock)
    ways = [("directo", Probe(contact=contact, session_factory=session_factory, pace=pace, clock=clock, today=today))]
    if proxy:
        ways.append((label, Probe(contact=contact, session_factory=session_factory, pace=pace, clock=clock,
                                  today=today, proxy=proxy, suffix=suffix)))
    out = [f"Sonda de señales · {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · {attempts} intentos por fuente y vía",
           f"Contacto de Wikimedia: {contact_origin}",
           f"Proxy: {label}" if proxy else "Proxy: ninguno configurado (sourcing.youtube.proxy/proxies, metadata_proxy, YOUTUBE_PROXY o "
                                           "YOUTUBE_METADATA_PROXY, en el entorno o en .env): "
                                           "solo la vía directa", ""]
    results: dict[str, dict[str, Tally]] = {}
    for name, title in SOURCES:
        progress(f"{title}…")
        out.append(title)
        results[name] = {}
        for way, probe in ways:
            tally = probe.run(name, attempts)
            results[name][way] = tally
            out.append(_line(way, tally))
        sample = next((t.sample for t in results[name].values() if t.sample), "")
        out.append(f"   muestra: {sample}" if sample else "   muestra: ninguna respuesta buena")
        if name == "wiki_top":                     # ¿está ya el día de ayer? (el retraso real de Wikipedia)
            try:
                ways[0][1].wiki_top(session_factory(), 0, None, day=today - timedelta(days=1))
                out.append(f"   el día de ayer ({today - timedelta(days=1):%d-%m}) ya está publicado")
            except Fallo as error:
                out.append(f"   el día de ayer ({today - timedelta(days=1):%d-%m}) aún no: {error}")
        out.append("")
    progress("7. YouTube, «más populares» por país…")
    out.append("7. YouTube, videos.list chart=mostPopular (1 unidad por país)")
    if api is None:
        try:
            from .context import RunContext
            from .ytapi import YouTubeAPI

            api = YouTubeAPI(RunContext.create("_senales", root=root))
        except Exception as error:
            out.append(f"   no probado: {clean(error, 120)}")
    if api is not None:
        out += popular(api)
    out += ["", "Qué decide esto"] + verdict(results, [line for line in out if line.startswith("   ") and "países devuelven" in line])
    path = root / REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def verdict(results: dict[str, dict[str, Tally]], popular_lines: list[str]) -> list[str]:
    """Las dos decisiones del plan, con los números de arriba."""

    lines = []
    interest = results.get("trends_interes") or {}
    best = max(interest.items(), key=lambda kv: kv[1].answered / kv[1].tries if kv[1].tries else 0, default=None)
    if best and best[1].tries:
        rate = round(100 * best[1].answered / best[1].tries)
        if rate >= 80:
            lines.append(f"- Punto 5: el interés en el tiempo responde el {rate} % ({best[0]}): entra como señal, "
                         "con todo funcionando igual el día que no responda."
                         + (f" {len(best[1].empty)} respuestas vacías: términos con poco volumen en YouTube, no "
                            "bloqueos." if best[1].empty else ""))
        else:
            lines.append(f"- Punto 5: como mucho el {rate} % ({best[0]}), menos del 80 %: el interés en el tiempo "
                         "queda como señal opcional. Alternativas: la API oficial de Google Trends (en pruebas; hay "
                         "que pedir acceso) o un proveedor de pago, con su precio delante.")
    rss = results.get("trends_rss") or {}
    if rss:
        good = any(t.tries and t.answered / t.tries >= 0.8 for t in rss.values())
        lines.append("- Punto 4: el RSS de tendencias " + ("responde: puede marcar «empieza hoy»." if good else
                     "no responde bien: los candidatos salen solo de Wikipedia, un día tarde."))
    wiki = [t for key in ("wiki_articulo", "wiki_top", "wiki_langlinks") for t in (results.get(key) or {}).values()]
    if wiki and not all(t.tries and t.answered / t.tries >= 0.8 for t in wiki if t.tries):
        lines.append("- Wikipedia no responde siempre en alguna vía: es la base del plan; mira los fallos de 1 a 3 "
                     "antes de seguir.")
    count = re.search(r"(\d+) de (\d+) países", popular_lines[0]) if popular_lines else None
    if count and int(count.group(1)) == 0:
        lines.append("- Punto 7: ningún país devuelve lista: el techo de cada idioma sale solo de Wikipedia.")
    elif count:
        lines.append(f"- Punto 7: {count.group(1)} de {count.group(2)} países devuelven lista: sirve para el techo "
                     "de cada idioma.")
    else:
        lines.append("- Punto 7: sin probar (sin clave o sin cuota): vuelve a pasar la sonda con cuota.")
    return lines

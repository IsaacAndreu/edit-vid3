"""Señales gratuitas de fuera de YouTube (paso 2 de prompts/olas-y-nichos-por-idioma-prompt.md).

Una función por fuente y todas con la misma respuesta, `Signal`: el dato, la fecha del dato y el estado
(«bien», «sin datos», o «fallo» con el motivo). Una fuente caída no para nada: quien la usa mira el estado.
Cero unidades de la API de YouTube.

- Wikipedia (API oficial de Wikimedia, con `User-Agent` y contacto: `senales.contacto`, o la página del
  repositorio): visitas diarias de un artículo, los más vistos de un día, el mismo artículo en otros idiomas, el
  resumen de un artículo y comprobar que unos títulos existen. Como mucho 5 peticiones por segundo.
- Autocompletado de YouTube: los textos que sugiere, con idioma y país.

Caché en disco, cache/senales/: las visitas de un día pasado no cambian nunca y se guardan para siempre; los más
vistos de un día, igual; el resto, unos días. La sonda del 20-12 dio todas al 100 % sin proxy: van directas.
Google Trends llega en el paso 4, según lo que dijo la sonda.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

CACHE = Path("cache") / "senales"
DEFAULT_CONTACT = "https://github.com/IsaacAndreu/edit-vid3"
WIKIMEDIA = "https://wikimedia.org/api/rest_v1/metrics/pageviews"
TIMEOUT = 15.0
SUMMARY_DAYS = 7


@dataclass
class Signal:
    """Lo que devuelve cada fuente: `data`, la fecha del dato (`when`, ISO) y `status` («bien», «sin datos»,
    «fallo»), con `why` cuando no es «bien»."""

    status: str
    data: Any = None
    when: str | None = None
    why: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "bien"


def good(data: Any, when: str | None = None, **meta: Any) -> Signal:
    return Signal("bien", data, when, None, meta)


def empty(why: str, when: str | None = None) -> Signal:
    return Signal("sin datos", None, when, why)


def failed(why: str) -> Signal:
    return Signal("fallo", None, None, why)


def contact(config: dict[str, Any]) -> str:
    return str((config.get("senales") or {}).get("contacto") or "").strip() or DEFAULT_CONTACT


def project(lang: str) -> str:
    return f"{lang}.wikipedia"


def _key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:24]


class Wikipedia:
    """Las fuentes de Wikipedia, con su ritmo y su caché. `session` y `pace` se pueden cambiar en las pruebas."""

    def __init__(self, root: Path, *, contact_text: str = DEFAULT_CONTACT, session: Any = None,
                 pace: Callable[[str], None] | None = None, today: date | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.root, self.today, self.sleep = root, today or date.today(), sleep
        self.ua = f"edit-vid3/0.1 (olas y nichos; {contact_text})"
        if session is None:
            import requests

            session = requests.Session()
        self.session = session
        if pace is None:
            from .sourcing.common import HostPacers

            pacers = HostPacers(default=0.25, slow=0.2)        # Wikimedia: 5 por segundo como mucho
            pace = pacers.wait
        self.pace = pace
        self.dir = root / CACHE / "wiki"

    # ---- red y caché ----------------------------------------------------------------------------------------------
    def _get(self, url: str, params: dict[str, Any] | None = None) -> tuple[int, Any]:
        """(estado HTTP, JSON o None). Un 429 o un 5xx se reintenta dos veces con espera; la red caída es (0, motivo)."""

        last: tuple[int, Any] = (0, "sin respuesta")
        for attempt in range(3):
            self.pace(url)
            try:
                response = self.session.get(url, params=params, headers={"User-Agent": self.ua}, timeout=TIMEOUT)
            except Exception as error:
                last = (0, f"red: {type(error).__name__}")
                self.sleep(1.5 * (attempt + 1))
                continue
            if response.status_code == 200:
                try:
                    return 200, response.json()
                except ValueError:
                    return 0, "JSON roto"
            last = (response.status_code, f"HTTP {response.status_code}")
            if response.status_code not in (429, 500, 502, 503, 504):
                break
            self.sleep(1.5 * (attempt + 1))
        return last

    def _read(self, path: Path) -> Any:
        try:
            return json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return None

    def _write(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    # ---- visitas diarias ------------------------------------------------------------------------------------------
    def daily(self, lang: str, article: str, days: int = 70) -> Signal:
        """Visitas por día de un artículo, los `days` días que acaban ayer: {fecha ISO: visitas}. Un día pasado ya
        guardado no se vuelve a pedir; un día sin fila dentro de lo que Wikimedia ya publicó vale 0."""

        article = article.replace(" ", "_")
        path = self.dir / "visitas" / lang / f"{_key(article)}.json"
        stored = self._read(path) or {"article": article, "days": {}}
        known: dict[str, int] = stored.get("days") or {}
        end = self.today - timedelta(days=1)
        start = end - timedelta(days=days - 1)
        wanted = [(start + timedelta(days=i)).isoformat() for i in range(days)]
        missing = [d for d in wanted if d not in known]
        if missing:
            first = date.fromisoformat(missing[0])
            url = (f"{WIKIMEDIA}/per-article/{project(lang)}/all-access/user/{quote(article, safe='')}/daily/"
                   f"{first:%Y%m%d}00/{end:%Y%m%d}00")
            code, data = self._get(url)
            if code == 404:
                # an article with no views at all in the range, or that does not exist: Wikimedia answers 404
                return empty("sin visitas en esos días o el artículo no existe", end.isoformat())
            if code != 200:
                return failed(str(data)) if not known else good(
                    {d: known[d] for d in wanted if d in known}, max(known), stale=str(data))
            rows = {f"{r['timestamp'][:4]}-{r['timestamp'][4:6]}-{r['timestamp'][6:8]}": int(r.get("views") or 0)
                    for r in (data or {}).get("items") or [] if r.get("timestamp")}
            published = max(rows) if rows else None
            for day in missing:
                if day in rows:
                    known[day] = rows[day]
                elif published and day < published:      # inside what is published: no row means no views
                    known[day] = 0
            stored["days"] = dict(sorted(known.items())[-400:])
            self._write(path, stored)
        series = {d: known[d] for d in wanted if d in known}
        if not series:
            return empty("Wikimedia aún no ha publicado esos días", end.isoformat())
        return good(series, max(series))

    # ---- los más vistos de un día ---------------------------------------------------------------------------------
    def top(self, lang: str, day: date) -> Signal:
        """Los más vistos de un día (hasta 1.000): [{article, views, rank}]. Un día publicado se guarda para siempre."""

        path = self.dir / "top" / lang / f"{day.isoformat()}.json"
        stored = self._read(path)
        if stored is not None:
            return good(stored, day.isoformat())
        url = f"{WIKIMEDIA}/top/{project(lang)}/all-access/{day:%Y}/{day:%m}/{day:%d}"
        code, data = self._get(url)
        if code == 404:
            return empty("ese día aún no está publicado", day.isoformat())
        if code != 200:
            return failed(str(data))
        items = (data or {}).get("items") or []
        articles = [{"article": str(a.get("article") or ""), "views": int(a.get("views") or 0), "rank": int(a.get("rank") or 0)}
                    for a in ((items[0].get("articles") if items else None) or []) if a.get("article")]
        if not articles:
            return empty("lista vacía", day.isoformat())
        self._write(path, articles)
        return good(articles, day.isoformat())

    # ---- el total de una Wikipedia en un mes ---------------------------------------------------------------------
    def month_total(self, lang: str, month: date) -> Signal:
        """Visitas de personas a toda la Wikipedia de ese idioma en el mes de `month` (un mes cerrado no cambia:
        caché para siempre). Da el tamaño de cada idioma en internet, en números reales."""

        first = month.replace(day=1)
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        if last >= self.today:
            return empty("el mes aún no ha terminado", first.isoformat())
        path = self.dir / "total" / lang / f"{first:%Y-%m}.json"
        stored = self._read(path)
        if isinstance(stored, int):
            return good(stored, first.isoformat())
        code, data = self._get(f"{WIKIMEDIA}/aggregate/{project(lang)}/all-access/user/monthly/{first:%Y%m%d}00/{last:%Y%m%d}00")
        if code == 404:
            return empty("ese mes aún no está publicado", first.isoformat())
        if code != 200:
            return failed(str(data))
        items = (data or {}).get("items") or []
        if not items:
            return empty("sin datos", first.isoformat())
        total = int(items[0].get("views") or 0)
        self._write(path, total)
        return good(total, first.isoformat())

    def views(self, lang: str, article: str, days: int = 90) -> Signal:
        """La suma de visitas de los `days` días que acaban ayer (de `daily`)."""

        got = self.daily(lang, article, days=days)
        if not got.ok:
            return got
        return good(sum(got.data.values()), got.when, days=len(got.data))

    # ---- el mismo artículo en otros idiomas -----------------------------------------------------------------------
    def langlinks(self, lang: str, title: str) -> Signal:
        """{idioma: título} del mismo artículo en las otras Wikipedias (caché unos días)."""

        path = self.dir / "langlinks" / lang / f"{_key(title)}.json"
        stored = self._read(path)
        if stored and time.time() - stored.get("at", 0) < SUMMARY_DAYS * 86400:
            return good(stored["links"], stored.get("date"))
        code, data = self._get(f"https://{lang}.wikipedia.org/w/api.php", {
            "action": "query", "prop": "langlinks", "titles": title.replace("_", " "), "lllimit": "500",
            "redirects": "1", "format": "json", "formatversion": "2"})
        if code != 200:
            return failed(str(data))
        pages = ((data or {}).get("query") or {}).get("pages") or []
        if not pages or pages[0].get("missing"):
            return empty("el artículo no existe")
        links = {str(l.get("lang")): str(l.get("title")) for l in pages[0].get("langlinks") or [] if l.get("lang")}
        self._write(path, {"at": time.time(), "date": self.today.isoformat(), "links": links})
        return good(links, self.today.isoformat())

    # ---- resumen --------------------------------------------------------------------------------------------------
    def summary(self, lang: str, title: str) -> Signal:
        """{title, description, extract}: los hechos que el modelo puede usar salen de aquí, no de él."""

        path = self.dir / "resumen" / lang / f"{_key(title)}.json"
        stored = self._read(path)
        if stored and time.time() - stored.get("at", 0) < SUMMARY_DAYS * 86400:
            return good(stored["data"], stored.get("date"))
        code, data = self._get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/"
                               f"{quote(title.replace(' ', '_'), safe='')}")
        if code == 404:
            return empty("el artículo no existe")
        if code != 200:
            return failed(str(data))
        found = {"title": str((data or {}).get("title") or title), "description": str((data or {}).get("description") or "")[:300],
                 "extract": str((data or {}).get("extract") or "")[:1200]}
        self._write(path, {"at": time.time(), "date": self.today.isoformat(), "data": found})
        return good(found, self.today.isoformat())

    # ---- comprobar títulos ----------------------------------------------------------------------------------------
    def resolve(self, lang: str, titles: list[str]) -> Signal:
        """Los títulos que existen de verdad, ya con su redirección: {pedido: título real}. Los que no existen no
        salen: un título que propone el modelo y no existe se cae aquí."""

        out: dict[str, str] = {}
        clean = [t.strip().replace("_", " ") for t in titles if t and t.strip()]
        for start in range(0, len(clean), 50):
            chunk = clean[start:start + 50]
            code, data = self._get(f"https://{lang}.wikipedia.org/w/api.php", {
                "action": "query", "titles": "|".join(chunk), "redirects": "1", "format": "json", "formatversion": "2"})
            if code != 200:
                return failed(str(data)) if not out else good(out, self.today.isoformat(), partial=True)
            query = (data or {}).get("query") or {}
            rename = {n.get("from"): n.get("to") for n in query.get("normalized") or []}
            rename.update({r.get("from"): r.get("to") for r in query.get("redirects") or []})
            exists = {p.get("title") for p in query.get("pages") or [] if not p.get("missing") and not p.get("invalid")}
            for asked in chunk:
                final = asked
                for _ in range(3):                      # normalized, then redirected
                    final = rename.get(final, final)
                if final in exists:
                    out[asked] = final
        return good(out, self.today.isoformat()) if out else empty("ninguno existe")


# ---- autocompletado ---------------------------------------------------------------------------------------------

def suggest(query: str, lang: str = "es", country: str = "", session: Any = None) -> Signal:
    """Lo que sugiere el buscador de YouTube al escribir `query`, en ese idioma y país: los textos (0-10)."""

    params = {"client": "firefox", "ds": "yt", "hl": lang, "q": query}
    if country:
        params["gl"] = country.upper()
    try:
        if session is None:
            import requests

            session = requests
        response = session.get("https://suggestqueries.google.com/complete/search", params=params, timeout=6)
        if response.status_code != 200:
            return failed(f"HTTP {response.status_code}")
        data = json.loads(response.content.decode(response.encoding or "utf-8", "replace"))
    except Exception as error:
        return failed(f"{type(error).__name__}")
    if not (isinstance(data, list) and len(data) > 1 and isinstance(data[1], list)):
        return failed("forma rara")
    texts = [str(t)[:120] for t in data[1] if str(t).strip()]
    return good(texts, date.today().isoformat()) if texts else empty("ninguna sugerencia", date.today().isoformat())

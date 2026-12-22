from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from .config import PROJECT_ROOT, ConfigError


_PARSED: dict[str, tuple[int, int, dict[str, Any]]] = {}     # path → (mtime_ns, size, data)


def load_config(path: Path | None = None) -> dict[str, Any]:
    """A YAML map, parsed once per change of the file (the studio read config.yaml once per video and per refresh:
    seconds of parsing for each page). Each caller gets its own copy."""

    import copy

    config_path = path or PROJECT_ROOT / "config.yaml"
    try:
        stat = config_path.stat()
    except OSError:
        raise ConfigError(f"No existe {config_path}.") from None
    if not config_path.is_file():
        raise ConfigError(f"No existe {config_path}.")
    hit = _PARSED.get(str(config_path))
    if hit and hit[0] == stat.st_mtime_ns and hit[1] == stat.st_size:
        return copy.deepcopy(hit[2])
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{config_path} debe contener un mapa YAML.")
    _PARSED[str(config_path)] = (stat.st_mtime_ns, stat.st_size, data)
    return copy.deepcopy(data)


_WARNED: set[str] = set()


def local_model_overrides(base: dict[str, Any], local: dict[str, Any]) -> list[str]:
    """«judge.model = gpt-6-luna (config.yaml: claude-haiku-5-5)» for every *model* key config.local.yaml changes.
    13-12-2026: the server's config.local.yaml kept the judge on gpt-6-luna (and model_literal on the retired
    gpt-5-mini) while config.yaml had moved to claude-haiku-5-5, and nothing said so."""

    out = []
    for section, values in (local or {}).items():
        if not isinstance(values, dict):
            continue
        repo = base.get(section) if isinstance(base.get(section), dict) else {}
        for key, value in values.items():
            if "model" in str(key) and isinstance(value, (str, int, float)) and str(value) != str(repo.get(key, "")):
                was = repo.get(key)
                out.append(f"{section}.{key} = {value} (config.yaml: {was if was is not None else 'sin fijar'})")
    return out


def warn_local_models(base: dict[str, Any], local: dict[str, Any], log: Any = print) -> list[str]:
    """Each override said once per process (a context is made many times per video)."""

    fresh = [line for line in local_model_overrides(base, local) if line not in _WARNED]
    for line in fresh:
        _WARNED.add(line)
        log(f"Aviso: config.local.yaml cambia el modelo: {line}")
    return fresh


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        merged[key] = deep_merge(merged[key], value) if isinstance(value, dict) and isinstance(merged.get(key), dict) else value
    return merged


CHANNELS_DIR = "canales"


def channel_profile(root: Path, name: str) -> dict[str, Any]:
    """canales/<name>.yaml: what makes a channel look and search like itself (brand, music, sources, ideas…)."""

    path = root / CHANNELS_DIR / f"{name}.yaml"
    if not path.is_file():
        known = sorted(p.stem for p in (root / CHANNELS_DIR).glob("*.yaml")) if (root / CHANNELS_DIR).is_dir() else []
        raise ConfigError(f"No existe el perfil de canal {path.relative_to(root)} (hay: {', '.join(known) or 'ninguno'}).")
    profile = load_config(path)
    # `base: gimnasia`: a channel that works like another one (atletismo makes athlete stories exactly like
    # gimnasia) and only changes what is its own; the studio shows it as a channel of its own
    parent = profile.pop("base", None)
    if parent and str(parent) != name:
        profile = deep_merge(channel_profile(root, str(parent)), profile)
    return profile


def base_channel(root: Path, name: str) -> str | None:
    """The channel this one is built on (`base:` in canales/<name>.yaml), if any."""

    path = root / CHANNELS_DIR / f"{name}.yaml"
    try:
        parent = load_config(path).get("base") if path.is_file() else None
    except ConfigError:
        return None
    return str(parent) if parent and str(parent) != name else None


VIDEO_FILES = ("guion.txt", "voz.mp3", "titulo.txt")


def video_folders(root: Path, materials: str = "materiales") -> list[Path]:
    """Every video folder: materiales/<video>/ and, inside a channel folder, materiales/<canal>/<video>/.
    A folder with a script, voice or title is a video; one without them that holds folders (or is named
    after a channel) groups videos, with a config.yaml for all of them (e.g. `canal: aviacion`)."""

    # one directory listing per folder and nothing else: with Path.iterdir/is_dir/is_file this walk was most of
    # «Ajustes» and «Qué hacer ahora» (400 videos, walked three times per channel: 2 s without any load)
    base = root / materials
    out: list[Path] = []
    for folder in _subfolders(base) if base.is_dir() else []:
        try:
            with os.scandir(folder) as entries:
                inside = list(entries)
        except NotADirectoryError:
            continue
        if any(e.name in VIDEO_FILES and e.is_file() for e in inside):
            out.append(folder)
            continue
        subs = [folder / name for name in sorted((e.name for e in inside if not e.name.startswith(".") and e.is_dir()),
                                                 key=os.path.normcase)]
        out += subs if _groups_videos(root, folder, subs) else [folder]
    return out


def _subfolders(base: Path) -> list[Path]:
    """The folders of `base`, by name, without the hidden ones."""

    with os.scandir(base) as entries:
        names = [e.name for e in entries if not e.name.startswith(".") and e.is_dir()]
    return [base / name for name in sorted(names, key=os.path.normcase)]


def _groups_videos(root: Path, folder: Path, subs: list[Path] | None = None) -> bool:
    """A folder of materiales/ without a script, voice or title that holds folders (or is named after a channel):
    it groups videos instead of being one."""

    if any((folder / name).is_file() for name in VIDEO_FILES):
        return False
    if subs is None:
        subs = [sub for sub in folder.iterdir() if sub.is_dir() and not sub.name.startswith(".")]
    return bool(subs) or (root / CHANNELS_DIR / f"{folder.name}.yaml").is_file()


def safe_name(name: str, what: str = "vídeo") -> str:
    """A video, channel or file name that stays inside its folder: one path part, no hidden or parent part, no
    control characters. Raises ValueError otherwise (every name that comes from a URL or a form goes through it)."""

    text = str(name or "")
    if (not text or len(text) > 200 or text.startswith((".", "-")) or any(c in text for c in "/\\")
            or any(ord(c) < 32 or ord(c) == 127 for c in text)):
        raise ValueError(f"Nombre de {what} no válido")
    return text


# Settings a video's config.yaml made by a partner (`creado_por`) can never set: where requests and keys go, what
# program runs, and the spending caps. They come only from config.yaml, config.local.yaml and canales/*.yaml.
PROTECTED_TOP = frozenset({"budget"})
PROTECTED_KEY = re.compile(r"base_url|executable|proxy|proxies|cookies|po_token|pot_provider|api_key|apikey|token|"
                           r"secret|password|keys?$|binary|command|_path$|^path$|_dir$|webhook|host$|port$", re.I)


def without_protected(data: Any, top: bool = True) -> tuple[Any, list[str]]:
    """`data` without the protected settings, and their names (to say what was left out)."""

    if not isinstance(data, dict):
        return data, []
    kept, dropped = {}, []
    for key, value in data.items():
        if (top and str(key) in PROTECTED_TOP) or PROTECTED_KEY.search(str(key)):
            dropped.append(str(key))
            continue
        inner, gone = without_protected(value, False)
        kept[key] = inner
        dropped += [f"{key}.{g}" for g in gone]
    return kept, dropped


def find_video(root: Path, slug: str, materials: str = "materiales") -> Path:
    """materiales/<slug>/, or materiales/<canal>/<slug>/ when the video sits in a channel folder."""

    safe_name(slug)

    flat = root / materials / slug
    if flat.is_dir() and not _groups_videos(root, flat):
        return flat
    # the same folder the queue takes (video_folders): a materiales/<slug>/ that only groups other folders is not
    # this video — «Quitar de la cola» wrote its mark there and the queue skipped the real one for ever
    # a copy put away (materiales/_hechos/…, folders starting with _ or .) only when there is no other: the queue
    # never looks there, so «Quitar de la cola» on it left the real video skipped («quitado de la cola, se salta»)
    found = [f for f in video_folders(root, materials) if f.name == slug]
    put_away = lambda f: any(p.startswith(("_", ".")) for p in f.relative_to(root / materials).parts[:-1])   # noqa: E731
    return next((f for f in found if not put_away(f)), found[0] if found else flat)


@dataclass
class RunContext:
    """Everything a stage needs to locate its inputs and outputs. No stage state lives here."""

    slug: str
    root: Path
    config: dict[str, Any]
    _env_loaded: bool = field(default=False, repr=False)

    @classmethod
    def create(cls, slug: str, *, root: Path = PROJECT_ROOT, config: dict[str, Any] | None = None,
               channel: str | None = None, series: str | None = None) -> "RunContext":
        """config.yaml ⊕ formatos/<format>.yaml → ajustes ⊕ canales/<canal>.yaml ⊕ its series.<serie> ⊕
        materiales/<canal>/config.yaml (a channel folder) ⊕ materiales/<slug>/config.yaml (later wins).

        The channel is `channel`, else `canal:` in the video's config.yaml, else `canal:` in config.yaml;
        the series (a recurring format of the channel: estafas, auge y caída…) is `series`, else `serie:`.
        The format (chosen anywhere in those layers) can bring settings of its own (`ajustes:`, e.g. the
        news format's recent-footage search), which the channel, the series and the video can still change."""

        if config is not None:
            return cls(slug=slug, root=root, config=config)
        base = load_config(root / "config.yaml")
        local = root / "config.local.yaml"          # this machine only (a VPS: cookies, PO Token…), never in git
        if local.is_file():
            mine = load_config(local)
            warn_local_models(base, mine)
            base = deep_merge(base, mine)
        ctx = cls(slug=slug, root=root, config=base)
        # Per-video overrides: materiales/<slug>/config.yaml (e.g. timeline: {moments: 0}).
        folder = ctx.materials_dir                  # found once: it walks materiales/
        path = folder / "config.yaml"
        override = load_config(path) if path.is_file() else {}
        if override.get("creado_por"):              # made by a partner from the studio: never the protected settings
            override, dropped = without_protected(override)
            if dropped:
                print(f"Aviso: {path.parent.name}/config.yaml no puede cambiar {', '.join(sorted(dropped))} (se ignora)")
        group = folder.parent / "config.yaml"       # materiales/<canal>/config.yaml, for all its videos
        if folder.parent != ctx._dir("materials", "materiales") and group.is_file():
            override = deep_merge(load_config(group), override)
        name = channel or override.get("canal") or base.get("canal")
        profile = channel_profile(root, str(name)) if name else {}
        catalog = profile.pop("series", None) or base.get("series") or {}
        serie = series or override.get("serie")
        chosen: dict[str, Any] = {}
        if serie:
            if str(serie) not in catalog:
                raise ConfigError(f"El canal {name or '(ninguno)'} no tiene la serie «{serie}» "
                                  f"(hay: {', '.join(catalog) or 'ninguna'}).")
            chosen = catalog[str(serie)]
        video = {k: v for k, v in override.items() if k not in ("canal", "serie")}

        def layered(extra: dict[str, Any]) -> dict[str, Any]:
            merged = deep_merge(deep_merge(deep_merge(deep_merge(base, extra), profile), chosen), video)
            merged.pop("series", None)
            if name:
                merged["canal"] = str(name)
            if serie:
                merged["serie"] = str(serie)
            if name:
                # a channel about a video game: its own topic unblocks the game's footage (pipeline/canal_juego.py)
                from .canal_juego import adjust

                merged = adjust(merged, deep_merge(deep_merge(profile, chosen), video))
            return merged

        ctx.config = layered({})
        adjustments = ctx.format.get("ajustes")      # an unknown format fails here, not halfway through the night
        from .recetas import preset

        recipe = preset(ctx.config)                  # montaje.receta: below the channel, the series and the video
        extra = deep_merge(recipe, adjustments) if isinstance(adjustments, dict) and adjustments else recipe
        if extra:
            ctx.config = layered(extra)
        if recipe:
            from .recetas import check

            check(ctx.config)
        return ctx

    @property
    def channel(self) -> str:
        return str(self.config.get("canal") or "")

    @property
    def series(self) -> str:
        return str(self.config.get("serie") or "")

    @property
    def format(self) -> dict[str, Any]:
        """formatos/<format>.yaml of this video ({} without a format)."""

        from .formats import spec

        return spec(self.root, str(self.config.get("format") or ""))

    def _dir(self, key: str, default: str) -> Path:
        return self.root / str(self.config.get("paths", {}).get(key, default))

    @property
    def materials_dir(self) -> Path:
        base = self._dir("materials", "materiales")
        return find_video(self.root, self.slug, str(base.relative_to(self.root)))

    @property
    def work_dir(self) -> Path:
        return self._dir("work", "work") / self.slug

    @property
    def out_dir(self) -> Path:
        return self._dir("out", "out") / self.slug

    @property
    def cache_dir(self) -> Path:
        return self._dir("cache", "cache")

    @property
    def fps(self) -> int:
        return int(self.config.get("video", {}).get("fps", 30))

    @property
    def language(self) -> str:
        """Name of the narration language for LLM prompts (align.language: es, en, pt…)."""

        code = str(self.section("align").get("language", "es"))
        return {"es": "español", "en": "English", "pt": "português", "fr": "français", "it": "italiano",
                "de": "Deutsch"}.get(code, code)

    def section(self, name: str) -> dict[str, Any]:
        value = self.config.get(name, {})
        return value if isinstance(value, dict) else {}

    def env(self, name: str, *, required: bool = True) -> str:
        """Read an API key lazily so a stage only demands the keys it really uses."""

        if not self._env_loaded:
            load_dotenv(self.root / ".env", override=False)
            self._env_loaded = True
        value = os.getenv(name, "").strip()
        if required and not value:
            raise ConfigError(f"Falta {name} en .env (o en las variables de entorno).")
        return value

    def write_json(self, relative: str, payload: Any) -> Path:
        path = self.work_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        return path

    def read_json(self, relative: str) -> Any:
        return json.loads((self.work_dir / relative).read_text(encoding="utf-8"))

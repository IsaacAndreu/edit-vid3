"""Pydantic schemas for the JSON files exchanged between stages."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_serializer, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Fields added later that stay out of a dump while empty: the stages hash these dumps to know whether to redo
    # their work, and a new key with an empty value must not make a video half way search and analyse everything again.
    _late: frozenset[str] = frozenset()

    @model_serializer(mode="wrap")
    def _drop_empty_late(self, handler: Any) -> Any:
        data = handler(self)
        if self._late and isinstance(data, dict):
            for name in self._late:
                field = type(self).model_fields.get(name)
                for k in (name, field.alias if field else None):
                    if k in data and (data[k] is None or data[k] is False or data[k] in ({}, [])):
                        del data[k]
        return data


# --- Stage 1: words.json -------------------------------------------------------------


class Word(_Strict):
    index: int = Field(ge=0)
    text: str = Field(min_length=1)          # exactly as written in guion.txt
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    matched: bool                            # False → timing interpolated, not heard by Whisper
    sentenceEnd: bool = False                # text ends with . ! ? … or closes a line

    @model_validator(mode="after")
    def _ordered(self) -> "Word":
        if self.end < self.start:
            raise ValueError(f"Palabra {self.index}: end < start")
        return self


class Chapter(_Strict):
    title: str = Field(min_length=1)
    wordIndex: int = Field(ge=0)             # first word of the chapter
    start: float = Field(ge=0)
    spoken: bool                             # whether the heading itself is narrated


class AlignmentStats(_Strict):
    provider: str
    model: str
    scriptWords: int
    whisperWords: int
    matchedWords: int
    matchRatio: float = Field(ge=0, le=1)


class WordsFile(_Strict):
    slug: str
    title: str
    language: str
    durationSeconds: float = Field(gt=0)
    words: list[Word] = Field(min_length=1)
    chapters: list[Chapter]
    alignment: AlignmentStats

    @model_validator(mode="after")
    def _consistent(self) -> "WordsFile":
        previous_start = 0.0
        for position, word in enumerate(self.words):
            if word.index != position:
                raise ValueError(f"Índice de palabra no correlativo en la posición {position}")
            if word.start + 1e-6 < previous_start:
                raise ValueError(f"Tiempos no monótonos en la palabra {position}")
            if word.end > self.durationSeconds + 0.05:
                raise ValueError(f"La palabra {position} termina después del audio")
            previous_start = word.start
        for chapter in self.chapters:
            if chapter.wordIndex >= len(self.words):
                raise ValueError(f"Capítulo {chapter.title!r} apunta fuera de las palabras")
        return self


# --- Stage 2: shots.json ------------------------------------------------------------

ShotType = Literal["broll", "datacard", "stat", "chapter", "split"]
SIGN_WORDS = {"positive": ("positiv", "+", "up", "good", "bueno", "buena", "buono", "bom", "gut", "sube", "subida"),
              "negative": ("negativ", "négatif", "-", "down", "bad", "malo", "mala", "cattivo", "ruim", "schlecht", "baja",
                           "bajada")}


def _sign(value: Any) -> Any:
    """The sign in English whatever language the model wrote it in: gta2-it failed its whole edit on «positivo» and
    «negativo» in a data panel. Anything not understood is neutral, never an error."""

    if not isinstance(value, str):
        return "neutral" if value is None else value
    word = value.strip().lower()
    if word in ("positive", "negative", "neutral"):
        return word
    for sign, starts in SIGN_WORDS.items():
        if word in starts or any(word.startswith(s) for s in starts if len(s) > 2):
            return sign
    return "neutral"


Sign = Annotated[Literal["positive", "negative", "neutral"], BeforeValidator(_sign)]
PreferredShot = Literal["wide", "medium", "close-up", "aerial", "detail", "action", "archive"]
MIN_SHOT_SECONDS = 1.5
MAX_SHOT_SECONDS = 5.0           # emotional passages hold longer (pacing.slow); third-party clips stay ≤ 5 s


class BrollSpec(_Strict):
    """What footage to look for. Queries: 3-5 in English + 1-2 in the script language."""
    _late = frozenset({'placeQuery'})

    visualIntent: str = Field(min_length=3, max_length=300)
    queries: list[str] = Field(min_length=3, max_length=5)          # English
    queriesLocal: list[str] = Field(min_length=1, max_length=2)     # script language
    entities: list[str] = Field(default_factory=list, max_length=5)
    mustContain: list[str] = Field(default_factory=list, max_length=4)
    avoid: list[str] = Field(default_factory=list, max_length=5)
    preferredShot: PreferredShot = "medium"
    event: str | None = Field(default=None, max_length=160)   # story event this shot belongs to (search phrase)
    moment: str | None = Field(default=None, max_length=160)  # the exact action narrated (EN): «falls on the quad lutz»
    placeQuery: str | None = Field(default=None, max_length=160)  # its event searched in the local language (news from there)

    @model_validator(mode="before")
    @classmethod
    def _split_languages(cls, data):
        # The LLM returns {"queriesEn": [...], "queriesEs": [...]}; store English in `queries`.
        if isinstance(data, dict) and "queriesEn" in data:
            data = dict(data)
            data["queries"] = data.pop("queriesEn")
            data["queriesLocal"] = data.pop("queriesEs", (data.get("queriesLocal") or []))
        return data

    @model_validator(mode="after")
    def _no_blank_queries(self) -> "BrollSpec":
        if any(not q.strip() for q in [*self.queries, *self.queriesLocal]):
            raise ValueError("broll tiene queries vacías")
        return self


class DataRow(_Strict):
    label: str = Field(min_length=1, max_length=60)
    value: str = Field(min_length=1, max_length=24)
    sign: Sign = "neutral"


class DataPanel(_Strict):
    title: str = Field(min_length=1, max_length=60)
    rows: list[DataRow] = Field(min_length=1, max_length=6)
    note: str | None = Field(default=None, max_length=90)


class StatData(_Strict):
    value: str = Field(min_length=1, max_length=16)       # "2,7%", "305.800 M$", "700"
    label: str = Field(min_length=1, max_length=70)
    sign: Sign = "neutral"


LabelKind = Literal["name", "place", "date", "score"]


class OnScreenLabel(_Strict):
    """Small lower-left tag: a person's name, a place, a date or a score, as said in the narration."""

    kind: LabelKind
    text: str = Field(min_length=1, max_length=40)


class ShotIdea(_Strict):
    """The idea a shot belongs to (planner.ideas): consecutive shots that say the same thing, searched, judged and cut
    together. `kind` says how exact the picture must be: literal (that very thing must be seen), ambiente (no image
    of its own: footage of who or what it is about, of that time, is fine), rotulo (a chapter title or the goodbye
    read aloud: nothing is searched)."""

    id: str = Field(pattern=r"^i\d{3,4}$")
    kind: Literal["literal", "ambiente", "rotulo"]
    summary: str = Field(default="", max_length=240)
    mustShow: list[str] = Field(default_factory=list, max_length=4)       # who must be on screen
    mustNotShow: list[str] = Field(default_factory=list, max_length=4)    # who must not (the rival, another athlete)
    era: str | None = Field(default=None, max_length=160)                  # the time or event: not Paris 2024 for 2013
    screenLine: str | None = Field(default=None, max_length=120)           # one short line of text for the screen
    facts: list[str] = Field(default_factory=list, max_length=4)          # what can be labelled: place, year, age, score
    concept: str | None = Field(default=None, max_length=120)              # ambient: faceless stock search (EN)


Role = Literal["accion", "angulo", "reaccion", "comentario", "testimonio", "despues", "prueba"]


class Coverage(_Strict):
    """planner.cobertura (pipeline/cobertura.py): the function a shot fills in the telling of a key event — the action,
    another angle, the reaction, the original commentary, a testimony, the aftermath, or (theory channels) the proof —
    with the search that finds that function's footage, in the language the footage exists in."""

    event: str = Field(pattern=r"^k\d{1,2}$")
    name: str = Field(default="", max_length=160)          # the event: «gol de Messi al Betis, Villamarín 2023»
    role: Role
    query: str | None = Field(default=None, max_length=120)
    sound: bool = False                                   # the original sound may speak here (planner.sonido_original)


class Shot(_Strict):
    _late = frozenset({'idea', 'coverage'})
    id: str = Field(pattern=r"^s\d{3,4}$")
    type: ShotType
    startWord: int = Field(ge=0)
    endWord: int = Field(ge=0)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    text: str = Field(min_length=1)                        # script words covered by this shot
    chapter: int = Field(ge=0)                              # index into ShotsFile.chapters
    broll: BrollSpec | None = None                          # footage (background for chapter/split/stat)
    panel: DataPanel | None = None                          # datacard / split
    panelId: str | None = None                              # consecutive shots sharing a panel render as one
    stat: StatData | None = None
    chapterTitle: str | None = Field(default=None, max_length=48)
    label: OnScreenLabel | None = None                      # lower-left tag (first mention of a person/score)
    pace: Literal["slow", "fast"] | None = None             # emotional (long shot, slow zoom) / action (quick cuts)
    mood: Literal["low"] | None = None                      # the story's lowest moments (pacing.low_moments): black and white
    idea: ShotIdea | None = None                            # planner.ideas: the idea it belongs to (agrupar.py)
    coverage: Coverage | None = None                        # planner.cobertura: its function in a key event

    @property
    def duration(self) -> float:
        return self.end - self.start

    @model_validator(mode="after")
    def _fields_for_type(self) -> "Shot":
        if self.endWord < self.startWord:
            raise ValueError(f"{self.id}: endWord < startWord")
        needs = {
            "broll": ("broll",),
            "chapter": ("broll", "chapterTitle"),
            "split": ("broll", "panel"),
            "datacard": ("panel",),
            "stat": ("stat",),
        }[self.type]
        missing = [name for name in needs if getattr(self, name) in (None, "")]
        if missing:
            raise ValueError(f"{self.id}: un plano {self.type} necesita {', '.join(missing)}")
        return self


class PlanChapter(_Strict):
    title: str = Field(min_length=1, max_length=48)
    startWord: int = Field(ge=0)
    fromScript: bool                                        # True when it came from a "## " line
    showTitle: bool = True                                  # False for the untitled intro before chapter 1


class StoryEvent(_Strict):
    """A stretch of the story about one concrete event: every shot in it searches for that event."""
    _late = frozenset({'place'})

    label: str = Field(min_length=3, max_length=160)        # English search phrase: who + what + year + where
    startWord: int = Field(ge=0)
    tag: str | None = Field(default=None, max_length=40)    # on-screen place/date in the script language
    place: str | None = Field(default=None, max_length=160)  # the same search in the language of where it happened


class ShotsFile(_Strict):
    _late = frozenset({'roles'})
    slug: str
    title: str
    durationSeconds: float = Field(gt=0)
    context: str = ""                                        # global visual context from the outline pass
    subject: str = ""                                        # who/what the video is about ("Carlos Yulo · artistic gymnastics")
    events: list[StoryEvent] = Field(default_factory=list)
    roles: dict[str, str] = Field(default_factory=dict)      # who each named person is, as the script says it
    chapters: list[PlanChapter]
    shots: list[Shot] = Field(min_length=1)

    @model_validator(mode="after")
    def _contiguous(self) -> "ShotsFile":
        previous_end = 0.0
        previous_word = -1
        for shot in self.shots:
            if abs(shot.start - previous_end) > 1e-3:
                raise ValueError(f"{shot.id}: hueco o solape en el tiempo ({previous_end:.3f} → {shot.start:.3f})")
            if shot.startWord != previous_word + 1:
                raise ValueError(f"{shot.id}: las palabras no son contiguas")
            if not MIN_SHOT_SECONDS - 1e-3 <= shot.duration <= MAX_SHOT_SECONDS + 1e-3:
                raise ValueError(f"{shot.id}: dura {shot.duration:.2f} s (permitido 1,5-4 s)")
            if shot.chapter >= max(1, len(self.chapters)):
                raise ValueError(f"{shot.id}: capítulo fuera de rango")
            previous_end = shot.end
            previous_word = shot.endWord
        if abs(previous_end - self.durationSeconds) > 1e-3:
            raise ValueError("Los planos no cubren todo el audio")
        return self


# --- Stage 3: candidates/<shot_id>.json ---------------------------------------------

Source = Literal["youtube", "wikimedia", "openverse", "pixabay", "web", "archive", "propio", "pexels"]   # propio: your own clips; pexels: the fallback's stock shown to the judge


class AnalysisRange(_Strict):
    """A low-res local file covering [start, end] seconds of the source video."""

    path: str                                                # relative to the project root
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    reason: str = ""                                         # full | subtitle hit "..." | sampled


class Storyboard(_Strict):
    """YouTube's seek-bar thumbnails: a cheap visual index of the whole video."""

    sheets: list[str] = Field(min_length=1)                  # local JPGs, relative to the project root, in order
    columns: int = Field(ge=1)
    rows: int = Field(ge=1)
    tileWidth: int = Field(ge=1)
    tileHeight: int = Field(ge=1)
    interval: float = Field(gt=0)                            # seconds between consecutive thumbnails
    frames: int = Field(ge=1)

    def locate(self, index: int) -> tuple[int, int, int]:
        """Frame index → (sheet, x, y) of its tile."""

        per_sheet = self.columns * self.rows
        sheet, cell = divmod(index, per_sheet)
        return sheet, (cell % self.columns) * self.tileWidth, (cell // self.columns) * self.tileHeight


class Candidate(_Strict):
    id: str                                                  # "yt:<videoId>", "wm:<pageId>", "ov:<uuid>"...
    source: Source
    kind: Literal["video", "image"]
    url: str                                                 # human page (YouTube watch URL, Commons file page...)
    title: str
    channel: str                                             # YouTube channel / image author — goes into the credit
    uploader: str | None = None
    license: str                                             # "youtube-standard", "creative-commons", "CC BY-SA 4.0"...
    credit: str                                              # exact on-screen text: "Fuente: <...>"
    attribution: str                                         # long form for creditos.txt
    durationSeconds: float | None = None
    width: int | None = None
    height: int | None = None
    query: str                                               # first query that surfaced it
    rankScore: float = Field(ge=0)                           # search-rank fusion, before any visual analysis
    storyboard: Storyboard | None = None                     # videos: thumbnails of the whole video
    imagePath: str | None = None                             # images: analysis-size local copy
    mediaUrl: str | None = None                              # images and archive videos: full-quality original (ingest)
    previewPath: str | None = None                           # archive videos: small local copy (windows are cut from it)

    @model_validator(mode="after")
    def _media_present(self) -> "Candidate":
        if self.kind == "video" and not self.storyboard:
            raise ValueError(f"{self.id}: vídeo sin storyboard para analizar")
        if self.kind == "image" and not self.imagePath:
            raise ValueError(f"{self.id}: imagen sin fichero local")
        if not self.credit.startswith("Fuente: ") or len(self.credit) <= len("Fuente: "):
            raise ValueError(f"{self.id}: crédito inválido {self.credit!r}")
        return self


class ShotCandidates(_Strict):
    shotId: str
    specHash: str                                            # hash of the shot's broll spec + sourcing config
    queries: dict[str, list[str]]                            # source → queries actually run
    candidates: list[Candidate]
    notes: list[str] = Field(default_factory=list)           # e.g. "youtube bloqueado: ..."


# --- Stage 4: scores/<shot_id>.json ---------------------------------------------------

MAX_THIRD_PARTY_SECONDS = 5.0       # the default cap of a third-party clip; each video's own: pipeline/tope.py
HARD_LIMIT_SECONDS = 180.0          # what the schemas accept whatever a channel sets (content.max_third_party_seconds)


class OptionScores(_Strict):
    clip: float                                              # CLIP similarity shot text ↔ frames (raw cosine)
    entity: float = 0.0                                      # 1 = source transcript names an entity of the shot
    moment: float = 0.0                                      # 1 = the commentary around the fragment says the action
    sharpness: float = 0.0                                   # 0-1
    motion: float = 0.0                                      # 0-1
    textArea: float = 0.0                                    # fraction of the frame covered by text
    faceArea: float = 0.0                                    # largest face / frame


class Option(_Strict):
    """One usable fragment (video) or picture (image) for a shot, with its local-analysis score."""
    _late = frozenset({'hint'})

    candidateId: str
    source: Source
    kind: Literal["video", "image"]
    pass_: Literal["coarse", "fine"] = Field(alias="pass")   # fine = checked on a 360p download
    start: float | None = None                               # source-video seconds
    end: float | None = None
    analysisPath: str | None = None                          # 360p window file or image, relative to root
    scores: OptionScores
    total: float
    discarded: str | None = None                             # reason, when the option must not be used
    phash: str | None = None                                 # 64-bit perceptual hash, for de-duplication
    hint: str | None = None                                  # «indice»: the material's scene whose description fits

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _video_span(self) -> "Option":
        if self.kind == "video":
            if self.start is None or self.end is None or self.end <= self.start:
                raise ValueError(f"{self.candidateId}: fragmento sin tramo válido")
            if self.end - self.start > HARD_LIMIT_SECONDS + 1e-6:
                raise ValueError(f"{self.candidateId}: fragmento de {self.end - self.start:.2f} s (> {HARD_LIMIT_SECONDS:.0f} s)")
        return self


class ShotScores(_Strict):
    shotId: str
    inputsHash: str
    needed: float = Field(gt=0, le=HARD_LIMIT_SECONDS)  # seconds of footage the shot needs (≤ the video's cap)
    prompts: list[str]
    options: list[Option]                                    # best first; discarded ones last
    notes: list[str] = Field(default_factory=list)


# --- Stage 5: selection.json --------------------------------------------------------


class JudgeVerdict(_Strict):
    choice: str                                              # "A" | "B" | "C" | "none"
    selectedStart: float | None = None
    selectedEnd: float | None = None
    score: float = Field(ge=0, le=1)
    reason: str
    confidence: float = Field(ge=0, le=1)
    model: str
    round: int = 1                                           # contact sheet: judge/<shot>.jpg (1) or judge/<shot>-2.jpg


class Selection(_Strict):
    _late = frozenset({'master', 'judgeRank', 'pickedBy', 'thumbnailsOnly', 'alternatives'})
    shotId: str
    status: Literal["selected", "fallback"]                 # fallback → stage 7 (Pexels / GPT Image)
    decidedBy: Literal["score", "judge", "fallback", "editor"]    # editor: swapped by hand before the render
    candidateId: str | None = None
    source: str | None = None                                # youtube | wikimedia | openverse | pixabay | pexels | generated
    kind: Literal["video", "image"] | None = None
    start: float | None = None                               # source seconds (videos)
    end: float | None = None
    analysisPath: str | None = None                          # low-res local copy (360p window / image thumbnail)
    mediaUrl: str | None = None                              # full-resolution image (images)
    url: str | None = None                                   # page of the source
    title: str | None = None
    channel: str | None = None
    license: str | None = None
    credit: str | None = None                                # exact on-screen text, copied from the candidate
    attribution: str | None = None
    score: float | None = None                               # stage-4 total of the chosen option
    judge: JudgeVerdict | None = None
    phash: str | None = None
    master: bool = False                                     # from its event's master video (judge.event_masters)
    # who decided in the end, to measure the aim (pipeline/origen.py): the judge's place for the option used (1 = its
    # first choice; None: not judged), and the rule that picked it — juez | continuación | maestro | variedad |
    # puntuación | puntuación-por-error-del-juez
    judgeRank: int | None = None
    pickedBy: str | None = None
    thumbnailsOnly: bool = False                             # the judge saw only storyboard thumbnails (no 360p window)
    # the other options the judge ACCEPTED, in its order [candidateId, start, end]: what the fallback tries first
    # when this clip cannot be downloaded, before reordering anything by CLIP
    alternatives: list[tuple[str, float | None, float | None]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _complete(self) -> "Selection":
        if self.status == "selected":
            missing = [n for n in ("candidateId", "source", "kind", "credit", "url") if not getattr(self, n)]
            if missing:
                raise ValueError(f"{self.shotId}: selección incompleta ({', '.join(missing)})")
            if self.kind == "video":
                if self.start is None or self.end is None or not 0 < self.end - self.start <= HARD_LIMIT_SECONDS + 1e-6:
                    raise ValueError(f"{self.shotId}: tramo de vídeo inválido o > {HARD_LIMIT_SECONDS:.0f} s")
            if not self.credit.startswith("Fuente: "):
                raise ValueError(f"{self.shotId}: crédito inválido")
        return self


class SelectionFile(_Strict):
    slug: str
    selections: list[Selection]
    stats: dict[str, int | float] = Field(default_factory=dict)


# --- Stage 6: media/_ingest.json ------------------------------------------------------


class IngestedMedia(_Strict):
    shotId: str
    kind: Literal["video", "image"]
    path: str                                                # relative to the project root
    source: str
    candidateId: str
    start: float | None = None                               # source seconds actually used
    end: float | None = None
    durationSeconds: float | None = None                     # of the rendered clip (videos)
    width: int
    height: int
    fps: float | None = None
    hasAudio: bool = False
    lut: str | None = None
    credit: str
    specHash: str                                            # selection + ingest settings → skip when unchanged
    sourceHeight: int | None = None                          # of the downloaded source (low-res → archive look)
    year: int | None = None                                  # the year its title names (old footage → archive look)

    @model_validator(mode="after")
    def _checks(self) -> "IngestedMedia":
        if self.kind == "video":
            if self.durationSeconds is None or self.durationSeconds > HARD_LIMIT_SECONDS + 1 / 30 + 1e-6:
                raise ValueError(f"{self.shotId}: clip de {self.durationSeconds} s (máximo {HARD_LIMIT_SECONDS:.0f} s)")
            if self.hasAudio:
                raise ValueError(f"{self.shotId}: el clip conserva audio")
            # widescreen sources are cover-cropped to 1920x1080; narrower ones (4:3, vertical) are fitted
            # uncropped inside it and shown as a framed card
            fitted = (self.height == 1080 and self.width <= 1920) or (self.width == 1920 and self.height <= 1080)
            if not fitted:
                raise ValueError(f"{self.shotId}: clip de {self.width}x{self.height}, no cabe en 1920x1080")
        if not self.credit.startswith("Fuente: "):
            raise ValueError(f"{self.shotId}: crédito inválido")
        return self


class IngestFile(_Strict):
    slug: str
    media: list[IngestedMedia]
    skipped: list[str] = Field(default_factory=list)         # fallback shots → stage 7
    failed: dict[str, str] = Field(default_factory=dict)     # shot → error (stage 7 covers them too)


# --- Stage 7: fallback.json -----------------------------------------------------------


class FallbackItem(_Strict):
    _late = frozenset({'judged'})
    shotId: str
    reason: str                                              # why the shot needed a fallback
    method: Literal["next-option", "neighbour", "protagonist", "protagonist-filler", "protagonist-photo", "event-footage", "re-search",
                    "web-photo", "library-photo", "pexels-video", "pexels-photo", "generated"]
    kind: Literal["video", "image"]
    path: str                                                # normalised media, relative to the project root
    source: str                                              # youtube | wikimedia | openverse | pexels | generated
    candidateId: str
    url: str | None = None
    start: float | None = None
    end: float | None = None
    durationSeconds: float | None = None
    credit: str | None = None                                # None only for generated images
    attribution: str | None = None
    clip: float | None = None                                # CLIP similarity, when measured here
    costUsd: float = 0.0
    specHash: str
    sourceHeight: int | None = None                          # as in IngestedMedia (archive look)
    year: int | None = None
    judged: bool | None = None                               # the vision judge accepted it (False: taken unseen)

    @model_validator(mode="after")
    def _checks(self) -> "FallbackItem":
        if self.source == "generated":
            return self
        if not self.credit or not self.credit.startswith("Fuente: "):
            raise ValueError(f"{self.shotId}: el material de terceros necesita crédito")
        if self.kind == "video" and (self.durationSeconds is None or self.durationSeconds > HARD_LIMIT_SECONDS + 1 / 30 + 1e-6):
            raise ValueError(f"{self.shotId}: clip de más de {HARD_LIMIT_SECONDS:.0f} s")
        return self


class FallbackFile(_Strict):
    _late = frozenset({'keepOwn'})
    slug: str
    items: list[FallbackItem]
    unresolved: dict[str, str] = Field(default_factory=dict)  # shot → why nothing worked
    keepOwn: list[str] = Field(default_factory=list)          # …of those, looked repeated and nothing better: its own clip stays


# --- Stage 8: timeline.json (Remotion props) ------------------------------------------


class TimelineMedia(_Strict):
    _late = frozenset({'role'})
    src: str                                                 # relative to work/<slug>/ (Remotion public dir)
    kind: Literal["video", "image"]
    source: str
    credit: str | None = None                                # on-screen "Fuente: …"; None for generated images
    layout: Literal["full", "card", "person", "parallax", "archive"] = "full"   # card: framed over the grid; person: cutout card;
    # parallax: photo with depth; archive: 4:3 footage with black side bars and a film look
    caption: str | None = None                               # person cards: the name
    role: str | None = None                                  # person cards: who they are in the story
    width: int | None = None                                 # of the media file (cards keep the source frame)
    height: int | None = None
    zoom: list[float] | None = None                          # [start frame in the shot, frames, final scale] (pipeline/camera.py)
    rate: float | None = None                                # playback speed: < 1 when the shot outlasts its clip, or the editor's speed
    start: float | None = None                               # s into the file where the shot starts (a lent clip shows other seconds)
    mono: bool | None = None                                 # black and white (a low moment of the story)
    cutout: str | None = None                                # parallax photos with depth: the subject alone, same size (pipeline/depth.py)


class ColdOpenClip(_Strict):
    """A few seconds of the protagonist's peak with its ORIGINAL sound, before the narration starts."""

    path: str                                                # relative to the project root
    candidateId: str
    url: str
    title: str | None = None
    channel: str | None = None
    start: float
    end: float
    durationSeconds: float = Field(gt=0, le=HARD_LIMIT_SECONDS + 1 / 30 + 1e-6)
    width: int
    height: int
    credit: str
    attribution: str | None = None
    afterSeconds: float | None = None                        # moments: where the narration pauses (voice seconds)


class SoundBite(_Strict):
    """1-2 s of a shot's own sound (crowd, commentator) played under the narration at its loudest instant."""

    path: str                                                # audio file, relative to the project root
    shotId: str
    candidateId: str
    voiceAt: float = Field(ge=0)                             # narration second where it starts (in sync with the picture)
    durationSeconds: float = Field(gt=0, le=HARD_LIMIT_SECONDS)
    loudness: float                                          # dBFS of the window
    contrast: float                                          # dB above the clip's usual level


class QuoteSubtitle(_Strict):
    text: str
    from_: float = Field(alias="from", ge=0)                 # seconds from the start of the clip
    to: float = Field(gt=0)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class QuoteClip(_Strict):
    """A real person saying what the script quotes (interview, press conference), with Spanish subtitles."""

    path: str
    candidateId: str
    url: str
    title: str | None = None
    channel: str | None = None
    start: float
    end: float
    durationSeconds: float = Field(gt=0, le=15.0 + 1e-6)
    width: int
    height: int
    credit: str
    attribution: str | None = None
    afterSeconds: float                                      # the narration pauses after this voice second
    speaker: str
    role: str | None = None
    language: str | None = None                              # what they speak ("en"); None: not known
    match: float | None = None                               # how closely the transcript matched the quote (0-1)
    subtitles: list[QuoteSubtitle] = Field(default_factory=list)


class OpeningClip(QuoteClip):
    """The chosen opening (pipeline/apertura.py): a real moment with its sound and subtitles before the narration."""

    durationSeconds: float = Field(gt=0, le=30.0 + 1e-6)


class ColdOpenFile(_Strict):
    slug: str
    seconds: float = 0
    clips: list[ColdOpenClip] = Field(default_factory=list)
    moments: list[ColdOpenClip] = Field(default_factory=list)   # mid-video pauses with the original sound
    bites: list[SoundBite] = Field(default_factory=list)        # timeline.sound_bites: short original sound under the voice
    quotes: list[QuoteClip] = Field(default_factory=list)       # quotes.count: real statements with subtitles
    opening: OpeningClip | None = None                          # apertura.json: before the narration starts


class TimelineTransition(_Strict):
    """A key cut, centred on the cut (from = cut - half): see timeline.key_cuts and remotion/components/CutMotion.tsx."""

    kind: Literal["zoom", "pull", "whip", "punch", "black", "flash", "blur"]
    dir: Literal["left", "right", "up", "down"] | None = None      # whip only
    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(default=12, ge=2)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineShake(_Strict):
    """A small camera shake when a big figure lands (with the impact sound)."""

    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(default=10, ge=2)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineLabel(_Strict):
    kind: LabelKind
    text: str
    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(ge=1)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ShotFx(_Strict):
    """Effects of a shot chosen in the editor (remotion/components/ShotFx.tsx); its speed is media.rate."""

    look: Literal["none", "bn", "sepia", "frio", "calido", "vintage", "dramatico"] | None = None
    brightness: float | None = Field(default=None, ge=0.2, le=2)
    contrast: float | None = Field(default=None, ge=0.2, le=2)
    saturation: float | None = Field(default=None, ge=0, le=3)
    temperature: float | None = Field(default=None, ge=-1, le=1)
    blur: float | None = Field(default=None, ge=0, le=40)
    vignette: float | None = Field(default=None, ge=0, le=1)
    grain: float | None = Field(default=None, ge=0, le=1)
    move: Literal["none", "in", "out", "left", "right"] | None = None


class TimelineShot(_Strict):
    id: str
    type: ShotType | Literal["endscreen"]                     # endscreen: the last 20 s for YouTube's end screen
    from_: int = Field(alias="from", ge=0)                   # frame
    durationInFrames: int = Field(ge=1)
    text: str
    media: TimelineMedia | None = None
    chapterTitle: str | None = None
    chapterNumber: int | None = None                         # 1, 2, … for "CAPÍTULO 01"
    chapterFrames: int | None = None                         # the card shows only this long: the voice's pause
    groupId: str | None = None                               # panel / stat group this shot belongs to
    coldOpen: bool = False                                   # plays with its original sound, before the narration
    # the editor: a shot split in pieces (each starts `offset` frames into the whole one) and its effects
    offset: int = Field(default=0, ge=0)
    fullDuration: int | None = Field(default=None, ge=1)
    fx: ShotFx | None = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class PanelStep(_Strict):
    from_: int = Field(alias="from", ge=0)                   # frame, relative to the group
    rows: list[DataRow]

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineSubtitle(_Strict):
    """A line of the narration's subtitles (timeline.subtitles, pipeline/subtitulos.py), burned in by the render."""

    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(ge=1)
    text: str = Field(min_length=1)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineCaption(_Strict):
    """A few words of big on-screen captions (native vertical shorts), each lit up as the voice says it."""

    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(ge=1)
    words: list["QuestionWord"] = Field(min_length=1)       # "from" relative to the caption

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class QuestionWord(_Strict):
    text: str
    from_: int = Field(alias="from", ge=0)                   # relative to the group: when the voice says it

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineGroup(_Strict):
    id: str
    kind: Literal["datacard", "split", "stat", "question", "graphic"]
    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(ge=1)
    title: str | None = None
    note: str | None = None
    graphic: dict[str, Any] | None = None                    # kind "graphic": map, compare, chart… (remotion/graphics.ts)
    steps: list[PanelStep] = Field(default_factory=list)     # datacard / split: rows revealed step by step
    stat: StatData | None = None
    words: list[QuestionWord] = Field(default_factory=list)  # question: script words revealed as spoken

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineSfx(_Strict):
    src: str
    from_: int = Field(alias="from", ge=0)
    volume: float = Field(gt=0, le=1)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineClipAudio(_Strict):
    """Original sound of a cold-open clip (the only clip audio ever used)."""

    src: str
    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(ge=1)
    volume: float = Field(default=1.0, gt=0, le=1.5)
    fade: bool = False                                       # sound bites: short fade in/out, no clicks

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class MusicPart(_Strict):
    """One chapter's background track (the render cross-fades from one part into the next)."""

    src: str
    from_: int = Field(alias="from", ge=0)
    durationInFrames: int = Field(ge=1)
    mood: str = ""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TimelineAudio(_Strict):
    voice: str
    voiceFrom: int = Field(default=0, ge=0)                  # the narration starts after the cold open
    clips: list[TimelineClipAudio] = Field(default_factory=list)
    music: str | None = None
    musicParts: list[MusicPart] = Field(default_factory=list)   # music by chapter mood; empty = `music` looped
    musicVolume: float = 0.25
    duckedVolume: float = 0.03                               # ≈ −18 dB below musicVolume while the voice speaks
    speech: list[tuple[int, int]] = Field(default_factory=list)   # [from, to) frames with narration
    sfx: list[TimelineSfx] = Field(default_factory=list)
    # Moments: the narration pauses at voice frame `at` for `frames` while a clip plays with its sound.
    voiceGaps: list[tuple[int, int]] = Field(default_factory=list)


class Timeline(_Strict):
    _late = frozenset({'subtitles'})
    slug: str
    title: str
    fps: int
    width: int
    height: int
    durationInFrames: int = Field(ge=1)
    shots: list[TimelineShot]
    groups: list[TimelineGroup]
    labels: list[TimelineLabel] = Field(default_factory=list)
    captions: list[TimelineCaption] = Field(default_factory=list)   # timeline.captions (native shorts)
    subtitles: list[TimelineSubtitle] = Field(default_factory=list)   # timeline.subtitles (burned in by the render)
    transitions: list[TimelineTransition] = Field(default_factory=list)
    shakes: list[TimelineShake] = Field(default_factory=list)
    edited: dict[str, Any] | None = None                     # scenes reordered/deleted in the editor (time map for subtitles)
    audio: TimelineAudio
    locale: dict[str, str] = Field(default_factory=dict)     # dubbed versions: {"chapter": "CHAPTER", "source": "Source"}
    endscreenFrames: int = Field(default=0, ge=0)            # the end screen after the narration
    brand: dict[str, str] = Field(default_factory=dict)      # channel colours (config.yaml brand:), see remotion/theme.ts
    short: dict[str, str] = Field(default_factory=dict)      # a Short: {"hook": top text 5 s, "cta": «full video…» last 5 s}

    @model_validator(mode="after")
    def _consistent(self) -> "Timeline":
        cursor = 0
        # timeline.pizarra: a shot without footage shows the chalkboard canvas under a graphic or its key-word board
        def under_graphic(shot: TimelineShot) -> bool:
            return any(g.from_ < shot.from_ + shot.durationInFrames and shot.from_ < g.from_ + g.durationInFrames
                       for g in self.groups)
        for shot in self.shots:
            if shot.from_ != cursor:
                raise ValueError(f"{shot.id}: empieza en el fotograma {shot.from_}, se esperaba {cursor}")
            cursor += shot.durationInFrames
            # a chapter card with nothing found behind it shows its title on the channel background
            if shot.type not in ("datacard", "endscreen", "chapter") and shot.media is None and not under_graphic(shot):
                raise ValueError(f"{shot.id}: plano {shot.type} sin medio")
            if shot.media and shot.media.source not in ("generated", "propio") \
                    and not (shot.media.credit or "").startswith("Fuente: "):         # propio: your own clips
                raise ValueError(f"{shot.id}: medio de terceros sin crédito")
            # seconds of the source actually used (a slowed-down shot shows fewer); real statements with their own
            # sound (shots marked coldOpen) may run up to 15 s
            used = shot.durationInFrames * (shot.media.rate or 1.0) if shot.media else 0
            # the video's own cap (content.max_third_party_seconds) is checked by QA, which knows the video
            limit = HARD_LIMIT_SECONDS
            if shot.media and shot.media.kind == "video" and shot.media.source == "youtube" and used > limit * self.fps + 1:
                raise ValueError(f"{shot.id}: clip de terceros de más de {limit:.0f} s")
        if cursor != self.durationInFrames:
            raise ValueError(f"Los planos suman {cursor} fotogramas y el vídeo dura {self.durationInFrames}")
        return self

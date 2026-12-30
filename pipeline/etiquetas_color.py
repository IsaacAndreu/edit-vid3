"""The colour tags of a clip, as Remotion can read them.

Remotion converts every frame with zscale, which refuses some combinations of tags (primaries, transfer, matrix): a
matrix nobody declared next to a BT.2020 transfer, linear light, BT.2020 «constant»… The picture is fine and ffmpeg
opens it, but the whole render stops with «Compositor error: Generic error in an external library ·
ScalableFrame::ensure_data» (29-12: reproduced with 181 of 924 combinations; gym29 failed that way). The clip Remotion
gets then is a copy with the tags corrected and the same pixels (nothing is encoded again)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

VIDEO = {".mp4", ".mov", ".m4v", ".mkv"}
UNKNOWN = "unknown"
HDR = {"smpte2084": 16, "arib-std-b67": 18}
MATRIX = {"bt709": 1, "bt470bg": 5, "smpte170m": 6, "bt2020nc": 9}
PRIMARIES_SDR = {UNKNOWN, "bt709", "bt470bg", "smpte170m"}
TRANSFER_SDR = {UNKNOWN, "bt709", "smpte170m", "iec61966-2-1"}
FILTER = {"h264": "h264_metadata", "hevc": "hevc_metadata"}


def readable(primaries: str, transfer: str, matrix: str) -> bool:
    """A combination Remotion was seen to convert; the rare ones are corrected rather than tried."""

    if primaries == "bt2020" and matrix == "bt2020nc":
        return transfer in {UNKNOWN, "bt709", "bt2020-10", "bt2020-12", *HDR}
    return primaries in PRIMARIES_SDR and transfer in TRANSFER_SDR and (matrix == UNKNOWN or matrix in MATRIX)


def corrected(transfer: str, matrix: str) -> tuple[int, int, int]:
    """(primaries, transfer, matrix) to write. HDR stays HDR; the rest is BT.709 with the matrix it had, when known."""

    return (9, HDR[transfer], 9) if transfer in HDR else (1, 1, MATRIX.get(matrix, 1))


def tags(path: Path) -> tuple[str, str, str, str] | None:
    """(codec, primaries, transfer, matrix) of its first video stream."""

    try:
        done = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=codec_name,color_primaries,color_transfer,color_space", "-of", "json", str(path)],
                              capture_output=True, text=True, timeout=60)
        stream = json.loads(done.stdout)["streams"][0]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError):
        return None
    return (str(stream.get("codec_name") or ""),
            *(str(stream.get(k) or UNKNOWN) for k in ("color_primaries", "color_transfer", "color_space")))


def for_remotion(source: Path, target: Path) -> bool:
    """Writes `target`, `source` with readable tags. False when it needs nothing (or it cannot be done): use `source`."""

    if source.suffix.lower() not in VIDEO:
        return False
    found = tags(source)
    if found is None or found[0] not in FILTER or readable(*found[1:]):
        return False
    codec, primaries, transfer, matrix = found
    p, t, m = corrected(transfer, matrix)
    try:
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0", "-c", "copy", "-bsf:v",
                               f"{FILTER[codec]}=colour_primaries={p}:transfer_characteristics={t}:matrix_coefficients={m}",
                               str(target)], capture_output=True, text=True, timeout=300)
        ok = done.returncode == 0 and target.is_file() and target.stat().st_size > 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        target.unlink(missing_ok=True)
        return False
    print(f"   Remotion: {source.name} con etiquetas de color que no sabe leer ({primaries}/{transfer}/{matrix}); corregidas")
    return True

"""«The same picture again»: is this frame the same take as that one, even cropped, zoomed, mirrored or with another logo?

The hashes of analysis/detectors.py say «nearly identical» of the whole frame: a different upload of the same broadcast,
cropped or pushed in, passes them, and so does another second of a fixed camera. Here local features (ORB) of both
frames are matched and must agree on ONE geometric transform (scale + rotation + shift, RANSAC): what is common to both
pictures is then really the same place seen from the same spot. No model, no network: ~5 ms a pair on one core."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

SIDE = 480                      # px of the longer side the features are read at
FEATURES = 600
MIN_POINTS = 28                 # matched points that agree on one transform
MIN_SHARE = 0.10                # …and this share of the points of the poorer frame
MIN_AREA = 0.12                 # …spread over this share of the frame: a logo or a caption in a corner is not the take
SHARES = (0.2, 0.5, 0.8)        # where in the clip its frames are read

Signature = tuple[np.ndarray, np.ndarray, tuple[int, int]]          # points, descriptors, (width, height)


def _signature(image: np.ndarray) -> Signature | None:
    scale = SIDE / max(image.shape[:2])
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image
    grey = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    height, width = grey.shape[:2]
    # the lower strip is where captions, scoreboards and banners live: the same graphic over another picture
    mask = np.zeros_like(grey)
    mask[int(height * 0.06): int(height * 0.80), int(width * 0.03): int(width * 0.97)] = 255
    points, descriptors = cv2.ORB_create(nfeatures=FEATURES, fastThreshold=10).detectAndCompute(grey, mask)
    if descriptors is None or len(points) < MIN_POINTS:
        return None
    return np.float32([p.pt for p in points]), descriptors, (width, height)


def signatures(images: list[np.ndarray]) -> list[tuple[Signature | None, Signature | None]]:
    """Each picture as it is and mirrored (compare one side's plain with the other's both)."""

    return [(_signature(i), _signature(cv2.flip(i, 1))) for i in images if i is not None]


def _agree(a: Signature | None, b: Signature | None) -> bool:
    if a is None or b is None:
        return False
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a[1], b[1], k=2)
    good = [m[0] for m in pairs if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
    if len(good) < MIN_POINTS:
        return False
    source, target = np.float32([a[0][m.queryIdx] for m in good]), np.float32([b[0][m.trainIdx] for m in good])
    matrix, inliers = cv2.estimateAffinePartial2D(source, target, method=cv2.RANSAC, ransacReprojThreshold=5.0)
    if matrix is None or inliers is None:
        return False
    scale = float(np.hypot(matrix[0, 0], matrix[1, 0]))
    keep = inliers.ravel().astype(bool)
    if not 0.4 <= scale <= 2.5 or keep.sum() < max(MIN_POINTS, MIN_SHARE * min(len(a[0]), len(b[0]))):
        return False
    spread = [cv2.contourArea(cv2.convexHull(points[keep])) / (size[0] * size[1])
              for points, size in ((source, a[2]), (target, b[2]))]
    return max(spread) >= MIN_AREA


def same_take(a: list[tuple[Signature | None, Signature | None]], b: list[tuple[Signature | None, Signature | None]]) -> bool:
    """Any frame of one is the same take as any frame of the other (also mirrored)."""

    return any(_agree(x[0], y[0]) or _agree(x[0], y[1]) for x in a for y in b)


def frames(path: Path | str, kind: str = "video", shares: tuple[float, ...] = SHARES) -> list[np.ndarray]:
    if kind == "image":
        image = cv2.imread(str(path))
        return [image] if image is not None else []
    out: list[Any] = []
    capture = cv2.VideoCapture(str(path))
    count = capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    for share in shares:
        capture.set(cv2.CAP_PROP_POS_FRAMES, int(count * share))
        ok, frame = capture.read()
        if ok and frame is not None:
            out.append(frame)
    capture.release()
    return out


def of_clip(path: Path | str, kind: str = "video") -> list[tuple[Signature | None, Signature | None]]:
    """The signatures of a clip or a photo on disk ([] when it cannot be read)."""

    return signatures(frames(path, kind))

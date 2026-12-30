"""Pure-Pillow + Tesseract OCR extractor for Ration/CMCHIS cards (no OpenCV needed)."""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from typing import List, Tuple

import pytesseract
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

logger = logging.getLogger(__name__)

# Common OCR confusions inside digit sequences
_DIGIT_TRANSLATION = str.maketrans({
    "O": "0",
    "o": "0",
    "Q": "0",
    "I": "1",
    "l": "1",
    "|": "1",
    "S": "5",
    "s": "5",
    "B": "8",
    "Z": "2",
})


def mask_number(num: str) -> str:
    clean = re.sub(r"\s+", "", num or "")
    if len(clean) <= 6:
        return "*" * len(clean)
    return f"{clean[:4]}{'*' * max(2, len(clean) - 8)}{clean[-4:]}"


@dataclass
class OCRResult:
    ration_cards: List[str] = field(default_factory=list)
    urns: List[str] = field(default_factory=list)
    best_angle: int = 0
    raw_text_sample: str = ""

    @property
    def found(self) -> bool:
        return bool(self.ration_cards or self.urns)


def _otsu_threshold(gray: Image.Image) -> int:
    """Compute Otsu binarization threshold in pure Python from PIL histogram."""
    hist = gray.histogram()
    total = sum(hist)
    if total == 0:
        return 128

    sum_total = sum(i * hist[i] for i in range(256))
    sum_bg = 0.0
    weight_bg = 0
    max_var = -1.0
    threshold = 128

    for t in range(256):
        weight_bg += hist[t]
        if weight_bg == 0:
            continue
        weight_fg = total - weight_bg
        if weight_fg == 0:
            break
        sum_bg += t * hist[t]
        mean_bg = sum_bg / weight_bg
        mean_fg = (sum_total - sum_bg) / weight_fg
        var_between = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
        if var_between > max_var:
            max_var = var_between
            threshold = t
    return threshold


def _prepare_variants(img: Image.Image) -> List[Image.Image]:
    """Generate lightweight Pillow-only enhanced images for OCR."""
    # Scale moderately so Tesseract sees crisp glyphs without blowing up RAM on phones
    w, h = img.size
    max_dim = max(w, h)
    if max_dim < 1000 and max_dim > 0:
        scale = min(2.0, 1400.0 / max_dim)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    elif max_dim > 2200:
        scale = 1800.0 / max_dim
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

    gray = ImageOps.grayscale(img)
    auto = ImageOps.autocontrast(gray, cutoff=1)
    sharp = auto.filter(ImageFilter.UnsharpMask(radius=1.5, percent=150, threshold=3))
    enhanced = ImageEnhance.Contrast(sharp).enhance(1.3)

    # Variant 1: sharpened grayscale (often best on clean/colorful smart cards)
    # Variant 2: Otsu binarized image (helps under uneven phone lighting)
    thresh = _otsu_threshold(enhanced)
    binary = enhanced.point(lambda p: 255 if p > thresh else 0, mode="1").convert("L")
    return [enhanced, binary]


def extract_numbers_from_text(text: str) -> Tuple[List[str], List[str]]:
    """Extract likely 12-digit TN Smart Ration Card numbers and 22-digit URN numbers."""
    urns: List[str] = []
    ration_cards: List[str] = []
    seen_urns = set()
    seen_cards = set()

    for line in (text or "").splitlines():
        normalized = line.translate(_DIGIT_TRANSLATION)

        # Look for 22-digit URN (with optional spaces/dashes between groups)
        for m in re.finditer(r"(?<!\d)(?:\d[\s\-]?){21}\d(?!\d)", normalized):
            digits = re.sub(r"\D", "", m.group(0))
            if len(digits) == 22 and digits not in seen_urns:
                seen_urns.add(digits)
                urns.append(digits)

        # Look for 12-digit Smart Ration Card (with optional spaces/dashes, e.g. 3335 1234 5678)
        for m in re.finditer(r"(?<!\d)(?:\d[\s\-]?){11}\d(?!\d)", normalized):
            digits = re.sub(r"\D", "", m.group(0))
            if len(digits) != 12:
                continue
            # Avoid matching substrings of already-found 22-digit URNs
            if any(digits in u for u in urns):
                continue
            if digits not in seen_cards:
                seen_cards.add(digits)
                ration_cards.append(digits)

    # Prefer numbers starting with "33" (Tamil Nadu Smart Card prefix) first
    ration_cards.sort(key=lambda d: (0 if d.startswith("33") else 1, d))
    return ration_cards, urns


def extract_card_numbers(
    image_bytes: bytes,
    angles: Tuple[int, ...] = (0, -90, 90, 180),
) -> OCRResult:
    """Run pure-Pillow + Tesseract OCR on card photo bytes, handling rotated photos."""
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img).convert("RGB")

    # Prioritize upright first, then common sideways/upside-down phone rotations
    config = "--oem 3 --psm 6"
    fallback_sample = ""

    for angle in angles:
        rotated = img if angle == 0 else img.rotate(angle, expand=True)
        for variant in _prepare_variants(rotated):
            text = pytesseract.image_to_string(variant, config=config)
            if not fallback_sample and text.strip():
                fallback_sample = text.strip()[:200]

            cards, urns = extract_numbers_from_text(text)
            if cards or urns:
                # Filter out 12-digit strings clearly embedded inside a 22-digit URN
                cards = [c for c in cards if not any(c in u for u in urns)]
                # Prefer TN ration card prefix 33 immediately; otherwise return found result
                if urns or any(c.startswith("33") for c in cards) or len(cards) > 0:
                    logger.info(
                        "OCR matched at angle=%d cards=%s urns=%s",
                        angle,
                        [mask_number(c) for c in cards],
                        [mask_number(u) for u in urns],
                    )
                    return OCRResult(
                        ration_cards=cards,
                        urns=urns,
                        best_angle=angle,
                        raw_text_sample=text.strip()[:200],
                    )

    logger.info("OCR found no card/URN numbers.")
    return OCRResult(raw_text_sample=fallback_sample)

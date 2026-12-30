"""All-in-one CMCHIS Telegram Bot (Termux, strict 333 box_adaptive OCR)."""
import asyncio, gc, getpass, html, io, logging, os, re, sys, time
from pathlib import Path
from urllib.parse import urljoin
import pytesseract, requests
from bs4 import BeautifulSoup
from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps
from telegram import Update
from telegram.constants import ParseMode
from telegram.error import Conflict
from telegram.ext import Application, CommandHandler, MessageHandler, filters

URL = "https://claim.cmchistn.com/Payer/PayerMembersearch.aspx"
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) Mobile"}
TR = str.maketrans("OoQIDqgiIl|![]{}SsBZbGT", "00010991111111115582667")
ENV = Path.home() / "cb.env"
LAST_OCR = {}
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("cb")


def _load_env():
    cfg = {}
    if ENV.exists():
        for ln in ENV.read_text(errors="ignore").splitlines():
            ln = ln.strip()
            if "=" in ln and not ln.startswith("#"):
                k, v = ln.split("=", 1)
                cfg[k.strip().upper()] = v.strip()
    return cfg


def _clean_tok(t):
    t = re.sub(r"\x1b\[[0-9;?]*[A-Za-z~]", "", t or "")
    return re.sub(r"[^0-9A-Za-z:_-]", "", t)


CFG = _load_env()
_ALW_RAW = os.getenv("ALLOWED_USER_IDS", CFG.get("ALLOWED_USER_IDS", ""))
ALLOWED_IDS = {
    int(x.strip()) for x in _ALW_RAW.split(",") if x.strip().isdigit()
} or None
_SHOW_RAW = os.getenv(
    "SHOW_MEMBER_DETAILS", CFG.get("SHOW_MEMBER_DETAILS", "true")
).lower()
SHOW_DETAILS = _SHOW_RAW not in ("0", "false", "no", "off")


def get_token():
    t = _clean_tok(
        os.getenv(
            "TELEGRAM_BOT_TOKEN",
            CFG.get("TOKEN", CFG.get("TELEGRAM_BOT_TOKEN", "")),
        )
    )
    if not t:
        t = _clean_tok(getpass.getpass("BotFather Token (hidden): "))
        if not t:
            sys.exit("Token empty.")
        ENV.write_text("TOKEN=" + t + "\n")
        os.chmod(ENV, 0o600)
    return t


def allowed(u: Update):
    if not ALLOWED_IDS:
        return True
    return bool(u.effective_user and u.effective_user.id in ALLOWED_IDS)


def norm(s):
    return re.sub(r"[\s\-_/]+", "", (s or "").strip()).upper()


def classify(raw):
    v = norm(raw)
    if re.fullmatch(r"\d{22}", v):
        return "urn", v
    if re.fullmatch(r"\d{10}", v):
        return "mobile", v
    if re.fullmatch(r"[A-Z0-9]{8,20}", v) and any(c.isdigit() for c in v):
        return "ration_card", v
    return None, None


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def mask(s):
    return s if len(s) <= 6 else s[:4] + "****" + s[-4:]


def _has_captcha(body):
    low = (body or "").lower()
    return any(
        kw in low
        for kw in ("g-recaptcha", "h-captcha", "cf-turnstile", "captcha")
    )


def parse_html(body):
    if _has_captcha(body):
        return [], "", "CAPTCHA detected on CMCHIS portal. Check manually."
    sp = BeautifulSoup(body, "html.parser")
    me = sp.find(id=re.compile(r"^(Lblmsg|lblMessage|lblMsg)$", re.I))
    msg = clean(me.get_text(" ", strip=True)) if me else ""
    tb = sp.find("table", id=re.compile(r"GVPolicyMember", re.I))
    if not tb:
        for c in sp.find_all("table"):
            t = clean(c.get_text(" ", strip=True)).lower()
            if "urn" in t and ("ration" in t or "member" in t):
                if len(c.find_all("tr")) >= 2 and not c.find(
                    "input", {"id": "txtURN"}
                ):
                    tb = c
                    break
    if not tb:
        return [], msg, ""
    rows = tb.find_all("tr")
    if len(rows) < 2:
        return [], msg, ""
    hc = rows[0].find_all(["th", "td"], recursive=False)
    hdr = [
        clean(x.get_text(" ", strip=True)) or f"Col{i}"
        for i, x in enumerate(hc)
    ]
    out = []
    for tr in rows[1:]:
        if tr.find("table"):
            continue
        cs = tr.find_all(["td", "th"], recursive=False)
        if len(cs) < 2:
            continue
        d = {}
        for i, td in enumerate(cs):
            k = hdr[i] if i < len(hdr) else f"Col{i}"
            v = clean(td.get_text(" ", strip=True))
            if v:
                d[k] = v
            a = td.find("a", href=True)
            if a and "_u" not in d:
                h = a["href"].strip()
                if h and not h.lower().startswith("javascript:"):
                    d["_u"] = urljoin(URL, h)
        if d:
            out.append(d)
    return out, msg, ""


def cmchis_lookup(kind, val):
    s = requests.Session()
    s.headers.update(UA)
    try:
        r = s.get(URL, timeout=25)
        r.raise_for_status()
        if _has_captcha(r.text):
            return [], "", "CAPTCHA detected on CMCHIS portal. Check manually."
        sp = BeautifulSoup(r.text, "html.parser")
        hf = {
            x["name"]: x.get("value", "")
            for x in sp.find_all("input", {"type": "hidden"})
            if x.get("name")
        }
        if "__VIEWSTATE" not in hf:
            return [], "", "Portal layout error."
        data = {
            "__EVENTTARGET": "",
            "__EVENTARGUMENT": "",
            "__LASTFOCUS": "",
            "__VIEWSTATE": hf.get("__VIEWSTATE", ""),
            "__VIEWSTATEGENERATOR": hf.get("__VIEWSTATEGENERATOR", ""),
            "__VIEWSTATEENCRYPTED": hf.get("__VIEWSTATEENCRYPTED", ""),
            "hidPayer": hf.get("hidPayer", "T_18193"),
            "txtURN": val if kind == "urn" else "",
            "txtRationCard": val if kind == "ration_card" else "",
            "txtName": "",
            "ddlGender": "0",
            "txtMobile": val if kind == "mobile" else "",
            "ddlDistrict": "0",
            "ddlTaluk": "0",
            "ddlVillage": "0",
            "txtPincode": "",
            "btnAdvSearch": "Search",
        }
        if "__EVENTVALIDATION" in hf:
            data["__EVENTVALIDATION"] = hf["__EVENTVALIDATION"]
        p = s.post(URL, data=data, headers={"Referer": URL}, timeout=25)
        p.raise_for_status()
        return parse_html(p.text)
    except requests.Timeout:
        return [], "", "CMCHIS portal timed out. Try again."
    except Exception as e:
        return [], "", f"Network error: {e}"
    finally:
        s.close()


def extract_333_and_urn(text):
    """Strictly extract ONLY 12-digit 333... TN Smart Ration Card or 22-digit URN.

    Prevents hallucinated / Aadhaar / phone / barcode numbers from causing
    false 'CARD NOT AVAILABLE' replies.
    """
    cards_exact = []
    cards_border = []
    urns = []

    def _add(lst, val):
        if val not in lst:
            lst.append(val)

    for raw_ln in (text or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        # Normalize separators (keep digits & OCR-confused chars)
        ln_sep = re.sub(r"[/._,:\-]+", " ", ln)
        ln_tr = ln_sep.translate(TR)

        # 1. Exact 22-digit CMCHIS URN (must have real digits, not pure noise)
        if sum(c.isdigit() for c in ln_sep) >= 18:
            for m in re.finditer(r"(?<!\d)(?:\d[\s]*){21}\d(?!\d)", ln_tr):
                d = re.sub(r"\D", "", m.group(0))
                if len(d) == 22:
                    _add(urns, d)

        # 2. Exact 12-digit TN Smart Ration Card starting with 333
        #    Allows single/multiple spaces or punctuation between digit groups
        for src in (ln_sep, ln_tr):
            for m in re.finditer(r"(?<!\d)3[\s]*3[\s]*3(?:[\s]*\d){9}(?!\d)", src):
                d = re.sub(r"\D", "", m.group(0))
                if len(d) == 12 and d.startswith("333"):
                    _add(cards_exact, d)

        # 3. Border-artifact tolerance: e.g. '|3335 1234 3442|' or '1 3335 1234 3442 1'
        #    Works even when other tokens/dates appear on the same line.
        for m in re.finditer(
            r"(?:^|[\s|I\[\]1l!:;,./\-])(3[\s]*3[\s]*3(?:[\s]*\d){9})(?:$|[\s|I\[\]1l!:;,./\-])",
            ln_tr,
        ):
            d = re.sub(r"\D", "", m.group(1))
            if len(d) == 12 and d.startswith("333"):
                _add(cards_border, d)

        digits_only = re.sub(r"\D", "", ln_tr)
        if 12 <= len(digits_only) <= 16 and "333" in digits_only:
            for m in re.finditer(r"333\d{9}", digits_only):
                d = m.group(0)
                if len(digits_only) == 12:
                    _add(cards_exact, d)
                else:
                    stripped = re.sub(r"^[\s|I\[\]1l!]+|[\s|I\[\]1l!]+$", "", ln_sep)
                    sd = re.sub(r"\D", "", stripped.translate(TR))
                    if sd == d or m.start() <= 2:
                        _add(cards_border, d)

    # Also check across joined consecutive short lines (rare line-split box)
    flat = re.sub(r"[^0-9A-Za-z\s]", " ", (text or ""))
    flat_digits = re.sub(r"\s+", "", flat.translate(TR))
    for m in re.finditer(r"333\d{9}", flat_digits):
        _add(cards_border, m.group(0))

    cards = cards_exact + [c for c in cards_border if c not in cards_exact]
    return cards_exact, cards, urns


def _otsu(gray):
    hist = gray.histogram()
    total = sum(hist)
    if not total:
        return 128
    st = sum(i * hist[i] for i in range(256))
    sb, wb, mv, best = 0.0, 0, -1.0, 128
    for t in range(256):
        wb += hist[t]
        if not wb:
            continue
        wf = total - wb
        if not wf:
            break
        sb += t * hist[t]
        v = wb * wf * ((sb / wb) - ((st - sb) / wf)) ** 2
        if v > mv:
            mv, best = v, t
    return best


def _adaptive_bin(gray, radius=21, offset=10):
    bg = gray.filter(ImageFilter.BoxBlur(radius))
    return ImageChops.subtract(bg, gray).point(
        lambda p: 0 if p > offset else 255, "L"
    )


def _pad_white(im, border=24):
    return ImageOps.expand(im, border=border, fill=255)


def _scale(im, target_max=1400, min_max=1000):
    w, h = im.size
    mx = max(w, h)
    if mx == 0:
        return im
    if mx < min_max:
        sc = min(2.5, target_max / float(mx))
        return im.resize((int(w * sc), int(h * sc)), Image.Resampling.LANCZOS)
    if mx > 1800:
        sc = target_max / float(mx)
        return im.resize((int(w * sc), int(h * sc)), Image.Resampling.LANCZOS)
    return im


def _find_bordered_boxes(im):
    """Pure-Pillow detector for the 333... number box anywhere in the photo.

    Works regardless of card position (top, center, bottom, left, right, or
    inside a phone screen) by checking dark horizontal borders, light interior
    brightness, readable text-ink ratio, and box aspect ratio.
    """
    w, h = im.size
    tw = 420
    sc = tw / float(w)
    th = max(40, int(h * sc))
    small = ImageOps.autocontrast(
        ImageOps.grayscale(im.resize((tw, th))), cutoff=1
    )
    bw = _adaptive_bin(small, radius=9, offset=12)
    px = bw.load()
    spx = small.load()

    hlines = []
    min_run = int(tw * 0.08)
    for y in range(2, th - 2):
        run, start = 0, 0
        for x in range(tw):
            if px[x, y] == 0:
                if run == 0:
                    start = x
                run += 1
            else:
                if run >= min_run:
                    hlines.append((y, start, x - 1))
                run = 0
        if run >= min_run:
            hlines.append((y, start, tw - 1))

    merged = []
    for y, x1, x2 in hlines:
        if merged and abs(y - merged[-1][0]) <= 3 and abs(x1 - merged[-1][1]) < 18:
            if (x2 - x1) > (merged[-1][2] - merged[-1][1]):
                merged[-1] = (y, x1, x2)
        else:
            merged.append((y, x1, x2))

    boxes = []
    for i, (y1, ax1, ax2) in enumerate(merged):
        aw = ax2 - ax1
        for y2, bx1, bx2 in merged[i + 1 :]:
            bh = y2 - y1
            if bh < max(7, th // 38):
                continue
            if bh > int(th * 0.28):
                break
            ox1, ox2 = max(ax1, bx1), min(ax2, bx2)
            blen = ox2 - ox1
            if blen < aw * 0.65:
                continue
            aspect = blen / float(bh)
            if 2.2 <= aspect <= 12.0:
                # Sample interior brightness & dark-ink density to reject dark photos / empty banners
                ix1, ix2 = ox1 + 2, max(ox1 + 3, ox2 - 2)
                iy1, iy2 = y1 + 2, max(y1 + 3, y2 - 2)
                step_x = max(1, (ix2 - ix1) // 20)
                step_y = max(1, (iy2 - iy1) // 8)
                lum_sum, dark_cnt, total_cnt = 0, 0, 0
                for sy in range(iy1, iy2, step_y):
                    for sx in range(ix1, ix2, step_x):
                        v = spx[sx, sy]
                        lum_sum += v
                        if px[sx, sy] == 0:
                            dark_cnt += 1
                        total_cnt += 1
                if total_cnt == 0:
                    continue
                mean_lum = lum_sum / float(total_cnt)
                ink_ratio = dark_cnt / float(total_cnt)
                # Good text boxes have light background & moderate ink (digits)
                is_text_box = 0 if (mean_lum >= 115 and 0.02 <= ink_ratio <= 0.50) else 1
                in_x = max(1, int(blen * 0.03))
                in_y = max(1, int(bh * 0.06))
                bx_inner = (
                    max(0, int((ox1 + in_x) / sc)),
                    max(0, int((y1 + in_y) / sc)),
                    min(w, int((ox2 - in_x) / sc)),
                    min(h, int((y2 - in_y) / sc)),
                )
                if bx_inner[2] > bx_inner[0] + 18 and bx_inner[3] > bx_inner[1] + 8:
                    # Prefer light-interior text boxes close to TN 333... aspect ratio (4.2-6.2)
                    boxes.append((is_text_box, abs(aspect - 4.8), -mean_lum, bx_inner))

    boxes.sort(key=lambda t: (t[0], t[1], t[2]))
    uniq = []
    for _, _, _, bi in boxes:
        if all(
            abs(bi[0] - u[0]) > w * 0.04 or abs(bi[1] - u[1]) > h * 0.015
            for u in uniq
        ):
            uniq.append(bi)
        if len(uniq) >= 8:
            break
    return [(bi, bi) for bi in uniq]


def _prep_crop(crop):
    cw, ch = crop.size
    if cw > 0 and ch > 0 and cw < 900:
        sc = min(3.5, 950.0 / float(cw))
        crop = crop.resize((int(cw * sc), int(ch * sc)), Image.Resampling.LANCZOS)
    g = ImageOps.autocontrast(ImageOps.grayscale(crop), cutoff=1)
    sharp = g.filter(ImageFilter.UnsharpMask(radius=2.0, percent=200, threshold=2))
    adp = _adaptive_bin(sharp, radius=max(11, min(crop.size) // 10), offset=10)
    th = _otsu(sharp)
    otsu = sharp.point(lambda p: 255 if p > th else 0, "L")
    return [_pad_white(sharp), _pad_white(adp), _pad_white(otsu)]


def _variants(rot, heavy=False):
    g = ImageOps.grayscale(rot)
    auto = ImageOps.autocontrast(g, cutoff=1)
    sharp = auto.filter(ImageFilter.UnsharpMask(radius=2.0, percent=220, threshold=2))
    enh = ImageEnhance.Contrast(sharp).enhance(1.5)
    adp = _adaptive_bin(auto, radius=max(15, min(rot.size) // 25), offset=10)
    out = [enh, adp]
    if heavy:
        th = _otsu(enh)
        otsu_img = enh.point(lambda p: 255 if p > th else 0, "L")
        inv = ImageOps.invert(enh)
        r_ch = ImageOps.autocontrast(rot.split()[0], cutoff=1)
        out.extend([otsu_img, inv, r_ch])
    return out


def _scan_image(img, cfgs):
    """Return (exact_333_list, border_333_list, urn_list)."""
    exact_all, all_333, urn_all = [], [], []
    for cfg in cfgs:
        txt = pytesseract.image_to_string(img, config=cfg, timeout=15)
        ex, cards, urns = extract_333_and_urn(txt)
        for x in ex:
            if x not in exact_all:
                exact_all.append(x)
        for x in cards:
            if x not in all_333:
                all_333.append(x)
        for x in urns:
            if x not in urn_all:
                urn_all.append(x)
        if exact_all:
            return exact_all, all_333, urn_all
    return exact_all, all_333, urn_all


def _pick_best(votes):
    if not votes:
        return None
    counts = {}
    for val, ang, mode, weight in votes:
        counts[val] = counts.get(val, 0) + weight
    best_val = max(counts, key=counts.get)
    for val, ang, mode, _ in votes:
        if val == best_val:
            return val, ang, mode
    return None


def ocr_read(raw_bytes, max_seconds=50.0):
    deadline = time.monotonic() + max_seconds
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw_bytes))).convert("RGB")
    box_cfgs = (
        "--oem 3 --psm 7 -c tessedit_char_whitelist=0123456789- ",
        "--oem 3 --psm 7",
    )
    full_cfgs = ("--oem 3 --psm 11", "--oem 3 --psm 6")

    votes_333 = []
    urn_found = None

    def _time_up():
        return time.monotonic() >= deadline

    def _scan_quadrant(rot_img, ang):
        nonlocal urn_found
        rw, rh = rot_img.size
        # TN Smart Ration Card puts AAY/PHH + tiny 333... box in the bottom-left area
        for x0, y0, x1, y1 in ((0.0, 0.50, 0.50, 0.98), (0.05, 0.58, 0.45, 0.92)):
            if _time_up():
                return None
            q = rot_img.crop((int(rw * x0), int(rh * y0), int(rw * x1), int(rh * y1)))
            for v in _prep_crop(q)[:2]:
                if _time_up():
                    return None
                ex, cards, urns = _scan_image(v, ("--oem 3 --psm 11", "--oem 3 --psm 6"))
                for c in ex:
                    votes_333.append((c, ang, "box_corner", 3))
                for c in cards:
                    if c not in ex:
                        votes_333.append((c, ang, "box_corner", 1))
                if urns and not urn_found:
                    urn_found = ("urn", urns[0], ang, "box_corner")
                if ex:
                    best = _pick_best(votes_333)
                    return "ration_card", best[0], best[1], best[2]
        return None

    # Pass 1: Upright (0 deg) box_adaptive -> bottom-left corner ROI -> full image
    rot0 = _scale(im)
    for bx_inner, _ in _find_bordered_boxes(rot0):
        if _time_up():
            break
        for v in _prep_crop(rot0.crop(bx_inner))[:2]:
            if _time_up():
                break
            ex, cards, urns = _scan_image(v, box_cfgs)
            for c in ex:
                votes_333.append((c, 0, "box_adaptive", 3))
            for c in cards:
                if c not in ex:
                    votes_333.append((c, 0, "box_adaptive", 1))
            if urns and not urn_found:
                urn_found = ("urn", urns[0], 0, "box_adaptive")
            if ex:
                best = _pick_best(votes_333)
                return "ration_card", best[0], best[1], best[2]

    hit = _scan_quadrant(rot0, 0)
    if hit:
        return hit

    if not _time_up():
        for v in _variants(rot0, heavy=False):
            if _time_up():
                break
            ex, cards, urns = _scan_image(v, full_cfgs)
            for c in ex:
                votes_333.append((c, 0, "adaptive", 3))
            for c in cards:
                if c not in ex:
                    votes_333.append((c, 0, "adaptive", 1))
            if urns and not urn_found:
                urn_found = ("urn", urns[0], 0, "adaptive")
            if ex:
                return "ration_card", ex[0], 0, "adaptive"

    # Pass 2: Rotations (-90, 90, 180) with box_adaptive + corner ROI + fast full scan
    for ang in (-90, 90, 180):
        if _time_up():
            break
        rot = _scale(im.rotate(ang, expand=True))
        for bx_inner, _ in _find_bordered_boxes(rot):
            if _time_up():
                break
            for v in _prep_crop(rot.crop(bx_inner))[:2]:
                if _time_up():
                    break
                ex, cards, urns = _scan_image(v, box_cfgs)
                for c in ex:
                    votes_333.append((c, ang, "box_adaptive", 3))
                for c in cards:
                    if c not in ex:
                        votes_333.append((c, ang, "box_adaptive", 1))
                if urns and not urn_found:
                    urn_found = ("urn", urns[0], ang, "box_adaptive")
                if ex:
                    best = _pick_best(votes_333)
                    return "ration_card", best[0], best[1], best[2]
        hit = _scan_quadrant(rot, ang)
        if hit:
            return hit
        if _time_up():
            break
        for v in _variants(rot, heavy=False)[:1]:
            ex, cards, urns = _scan_image(v, ("--oem 3 --psm 11",))
            for c in ex:
                votes_333.append((c, ang, "adaptive", 3))
            for c in cards:
                if c not in ex:
                    votes_333.append((c, ang, "adaptive", 1))
            if urns and not urn_found:
                urn_found = ("urn", urns[0], ang, "adaptive")
            if ex:
                return "ration_card", ex[0], ang, "adaptive"

    # Pass 3: Upright heavy variants (Otsu, inverted, red channel) + strips
    if not _time_up():
        for v in _variants(rot0, heavy=True)[2:]:
            if _time_up():
                break
            ex, cards, urns = _scan_image(v, ("--oem 3 --psm 11",))
            for c in ex:
                votes_333.append((c, 0, "heavy", 2))
            for c in cards:
                if c not in ex:
                    votes_333.append((c, 0, "heavy", 1))
            if urns and not urn_found:
                urn_found = ("urn", urns[0], 0, "heavy")
            if ex:
                best = _pick_best(votes_333)
                return "ration_card", best[0], best[1], best[2]

    if not _time_up():
        w, h = rot0.size
        for y0, y1 in ((0.55, 1.0), (0.35, 0.80)):
            if _time_up():
                break
            crop = rot0.crop((0, int(h * y0), w, int(h * y1)))
            for v in _prep_crop(crop)[:2]:
                if _time_up():
                    break
                ex, cards, urns = _scan_image(v, ("--oem 3 --psm 11", "--oem 3 --psm 6"))
                for c in ex:
                    votes_333.append((c, 0, "strip", 2))
                for c in cards:
                    if c not in ex:
                        votes_333.append((c, 0, "strip", 1))
                if urns and not urn_found:
                    urn_found = ("urn", urns[0], 0, "strip")
                if ex:
                    best = _pick_best(votes_333)
                    return "ration_card", best[0], best[1], best[2]

    if votes_333:
        best = _pick_best(votes_333)
        return "ration_card", best[0], best[1], best[2]
    if urn_found:
        return urn_found
    return None, None, 0, "timeout" if _time_up() else ""


def fmt(kind, val, rows, msg, err, note=""):
    lbl = {"urn": "URN", "mobile": "Mobile"}.get(kind, "Ration Card")
    if err:
        out = ["⚠️ <b>CHECK FAILED (Retry pannunga)</b>"]
        if note:
            out.append(html.escape(note))
        out.append(f"<b>{lbl}:</b> <code>{html.escape(val)}</code>")
        out.append("\n" + html.escape(err))
        return "\n".join(out)
    if not rows:
        out = ["❌ <b>CMCHIS CARD NOT AVAILABLE</b>"]
        if note:
            out.append(html.escape(note))
        out.append(f"<b>{lbl}:</b> <code>{html.escape(val)}</code>")
        out.append("\n" + html.escape(msg or "There is no Item to Show."))
        return "\n".join(out)
    out = ["✅ <b>CMCHIS CARD AVAILABLE!</b>"]
    if note:
        out.append(html.escape(note))
    out.append(f"<b>{lbl}:</b> <code>{html.escape(val)}</code>")
    out.append(f"👥 <b>Records / Members:</b> {len(rows)}")
    if SHOW_DETAILS:
        for i, r in enumerate(rows, 1):
            out.append(f"\n<b>#{i}</b>")
            for k, v in r.items():
                if not k.startswith("_"):
                    out.append(f"• <b>{html.escape(k)}:</b> {html.escape(v)}")
            if r.get("_u"):
                u = html.escape(r["_u"], quote=True)
                out.append(f'• <a href="{u}">View Details</a>')
    txt = "\n".join(out)
    return txt[:3960] + "\n..." if len(txt) > 4000 else txt


async def cmd_start(u: Update, _):
    if not allowed(u):
        await u.message.reply_text("Access restricted. Use /id to get your ID.")
        return
    await u.message.reply_text(
        "CMCHIS TN Bot ready!\n"
        "Send:\n"
        "• Ration Card front-page photo (reads ONLY 333... 12-digit number!)\n"
        "• 12-digit Smart Ration Card (333...)\n"
        "• 22-digit URN or 10-digit Mobile\n\n"
        "Commands: /start, /help, /id"
    )


async def cmd_id(u: Update, _):
    uid = u.effective_user.id if u.effective_user else "unknown"
    await u.message.reply_text(f"Your Telegram User ID: {uid}")


async def on_text(u: Update, _):
    if not allowed(u):
        await u.message.reply_text("Access restricted.")
        return
    k, v = classify(u.message.text)
    if not k:
        await u.message.reply_text(
            "Send 12-digit Ration Card, 22-digit URN, 10-digit Mobile, or card photo."
        )
        return
    m = await u.message.reply_text("Checking CMCHIS...")
    rows, msg, err = await asyncio.to_thread(cmchis_lookup, k, v)
    await m.edit_text(
        fmt(k, v, rows, msg, err),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def on_img(u: Update, _):
    global LAST_OCR
    if not allowed(u):
        await u.message.reply_text("Access restricted.")
        return
    m = await u.message.reply_text("Reading 333... card number (OCR)...")
    t0 = time.monotonic()
    data = b""
    try:
        f = await (u.message.photo[-1] if u.message.photo
                   else u.message.document).get_file()
        data = bytes(await f.download_as_bytearray())
        k, v, ang, mode = await asyncio.to_thread(ocr_read, data)
    except Exception as e:
        LAST_OCR.clear()
        LAST_OCR.update({
            "status": f"error:{type(e).__name__}",
            "ms": int((time.monotonic() - t0) * 1000),
            "bytes": len(data),
        })
        log.exception("OCR fail")
        await m.edit_text("OCR error: " + str(e))
        return
    finally:
        gc.collect()
    ms = int((time.monotonic() - t0) * 1000)
    if not k:
        LAST_OCR.clear()
        LAST_OCR.update({
            "status": "timeout" if mode == "timeout" else "no_333",
            "mode": mode,
            "ms": ms,
            "bytes": len(data),
        })
        log.info("OCR miss (%d bytes, %dms, %s)", len(data), ms, mode)
        await m.edit_text(
            "❌ <b>333-nu start aagura 12-digit Ration Card number read panna mudiyala.</b>\n\n"
            "• <code>333...</code> box clear-ah theriyura close-up photo anuppunga\n"
            "• Illana 12-digit number-a direct-ah type panni anuppunga",
            parse_mode=ParseMode.HTML,
        )
        return
    LAST_OCR.clear()
    LAST_OCR.update({
        "status": "found",
        "mode": mode,
        "angle": ang,
        "ms": ms,
        "bytes": len(data),
    })
    log.info("OCR %s %s (%d deg, %s, %dms)", k, mask(v), ang, mode, ms)
    await m.edit_text(f"📷 Detected: <code>{v}</code> ({mode}, {ang}°)\nChecking CMCHIS...", parse_mode=ParseMode.HTML)
    rows, msg, err = await asyncio.to_thread(cmchis_lookup, k, v)
    await m.edit_text(
        fmt(k, v, rows, msg, err, f"OCR: {mode}, {ang}°"),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def on_err(_, ctx):
    if isinstance(ctx.error, Conflict):
        log.error("409 Conflict: duplicate token running elsewhere!")
    else:
        log.exception("Err: %s", ctx.error)


def main():
    app = Application.builder().token(get_token()).build()
    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(MessageHandler(filters.PHOTO, on_img))
    app.add_handler(MessageHandler(filters.Document.IMAGE, on_img))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_err)
    log.info("CMCHIS bot started!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

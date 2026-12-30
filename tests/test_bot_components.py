"""Unit and integration tests for Termux-mode CMCHIS bot components."""

import io
import os
import sys
import time
import unittest

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cmchis_client import (
    classify_query,
    extract_hidden_fields,
    mask_identifier,
    parse_search_response,
)
from ocr_extractor import extract_card_numbers, extract_numbers_from_text, mask_number


def _make_card_image_bytes(text: str, rotate: int = 0) -> bytes:
    img = Image.new("RGB", (900, 320), color=(245, 245, 240))
    draw = ImageDraw.Draw(img)
    font = None
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if os.path.exists(path):
            font = ImageFont.truetype(path, 52)
            break
    if font is None:
        font = ImageFont.load_default(size=48)

    draw.rectangle([20, 20, 880, 300], outline=(30, 90, 60), width=6)
    draw.text((60, 60), "TN SMART CARD", fill=(20, 80, 50), font=font)
    draw.text((60, 175), text, fill=(0, 0, 0), font=font)

    if rotate:
        img = img.rotate(rotate, expand=True)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestCMCHISBotComponents(unittest.TestCase):
    def test_classify_query(self):
        self.assertEqual(classify_query("3335 1234 3442"), {"type": "ration_card", "value": "333512343442"})
        self.assertEqual(classify_query("0123456789012345678901"), {"type": "urn", "value": "0123456789012345678901"})
        self.assertEqual(classify_query("9876543210"), {"type": "mobile", "value": "9876543210"})
        self.assertIsNone(classify_query("hi"))

    def test_masking(self):
        self.assertEqual(mask_identifier("333512343442"), "3335****3442")
        self.assertEqual(mask_number("333512343442"), "3335****3442")

    def test_extract_hidden_fields(self):
        html = """
        <form>
          <input type="hidden" name="__VIEWSTATE" value="abc123" />
          <input type="hidden" name="__VIEWSTATEGENERATOR" value="GEN1" />
          <input type="hidden" name="hidPayer" value="T_18193" />
        </form>
        """
        hidden = extract_hidden_fields(html)
        self.assertEqual(hidden["__VIEWSTATE"], "abc123")
        self.assertEqual(hidden["hidPayer"], "T_18193")

    def test_parse_search_response_with_members(self):
        html = """
        <html><body>
          <span id="Lblmsg"></span>
          <table id="GVPolicyMember">
            <tr><th>URN</th><th>Ration Card</th><th>Member Name</th><th>Relation</th></tr>
            <tr>
              <td><a href="payermemberpolicyinfodetails.aspx?urn=0123">0123456789012345678901</a></td>
              <td>333512343442</td><td>TEST USER ONE</td><td>SELF</td>
            </tr>
            <tr>
              <td>0123456789012345678901</td>
              <td>333512343442</td><td>TEST USER TWO</td><td>SPOUSE</td>
            </tr>
            <tr>
              <td>0123456789012345678901</td>
              <td>333512343442</td><td>TEST USER THREE</td><td>CHILD</td>
            </tr>
          </table>
        </body></html>
        """
        members, msg = parse_search_response(html)
        self.assertEqual(len(members), 3)
        self.assertEqual(members[0]["Member Name"], "TEST USER ONE")
        self.assertIn("payermemberpolicyinfodetails.aspx", members[0]["_detail_url"])
        self.assertEqual(msg, "")

    def test_parse_search_response_empty(self):
        html = '<span id="Lblmsg">There is no Item to Show.</span>'
        members, msg = parse_search_response(html)
        self.assertEqual(members, [])
        self.assertEqual(msg, "There is no Item to Show.")

    def test_extract_numbers_from_text(self):
        cards, urns = extract_numbers_from_text("Card: 3335 1234 3442\nURN: 0123456789012345678901")
        self.assertIn("333512343442", cards)
        self.assertIn("0123456789012345678901", urns)

    def test_ocr_upright_and_rotated(self):
        t0 = time.time()
        upright = _make_card_image_bytes("3335 1234 3442", rotate=0)
        res0 = extract_card_numbers(upright)
        elapsed0 = time.time() - t0
        self.assertIn("333512343442", res0.ration_cards, f"Upright OCR failed: {res0}")
        self.assertEqual(res0.best_angle, 0)
        print(f"OCR upright: {elapsed0:.2f}s -> {mask_number(res0.ration_cards[0])}")

        rotated = _make_card_image_bytes("3335 1234 3442", rotate=-90)
        res90 = extract_card_numbers(rotated)
        self.assertIn("333512343442", res90.ration_cards, f"Rotated OCR failed: {res90}")
        print(f"OCR rotated (-90): angle={res90.best_angle} -> {mask_number(res90.ration_cards[0])}")


if __name__ == "__main__":
    unittest.main(verbosity=2)

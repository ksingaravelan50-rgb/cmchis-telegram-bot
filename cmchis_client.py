"""CMCHIS Tamil Nadu member lookup client (built-in html.parser, Termux-safe)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

CMCHIS_SEARCH_URL = "https://claim.cmchistn.com/Payer/PayerMembersearch.aspx"
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Mobile) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def mask_identifier(value: str) -> str:
    """Mask middle characters of sensitive card/URN/mobile numbers for logging."""
    clean = re.sub(r"\s+", "", value or "")
    if len(clean) <= 6:
        return "*" * len(clean)
    return f"{clean[:4]}{'*' * (len(clean) - 8 if len(clean) > 8 else 2)}{clean[-4:]}"


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def normalize_query(raw: str) -> str:
    """Trim spaces and common separators while keeping alphanumeric card IDs."""
    return re.sub(r"[\s\-_/]+", "", (raw or "").strip()).upper()


def classify_query(raw: str) -> Optional[Dict[str, str]]:
    """Classify input into urn, ration_card, or mobile search."""
    val = normalize_query(raw)
    if not val:
        return None
    if re.fullmatch(r"\d{22}", val):
        return {"type": "urn", "value": val}
    if re.fullmatch(r"\d{10}", val):
        return {"type": "mobile", "value": val}
    # TN Smart Ration Card is 12 digits (typically starts with 33); legacy may be alphanumeric
    if re.fullmatch(r"[A-Z0-9]{8,20}", val) and any(ch.isdigit() for ch in val):
        return {"type": "ration_card", "value": val}
    return None


@dataclass
class LookupResult:
    """Structured result returned from CMCHIS lookup."""

    query_type: str
    query_value: str
    found: bool
    members: List[Dict[str, str]] = field(default_factory=list)
    message: str = ""
    error: Optional[str] = None


def extract_hidden_fields(html: str) -> Dict[str, str]:
    """Extract ASP.NET WebForms hidden input values using built-in html.parser."""
    soup = BeautifulSoup(html, "html.parser")
    fields: Dict[str, str] = {}
    for inp in soup.find_all("input", {"type": "hidden"}):
        name = inp.get("name")
        if name:
            fields[name] = inp.get("value", "")
    return fields


def parse_search_response(html: str, base_url: str = CMCHIS_SEARCH_URL) -> tuple[List[Dict[str, str]], str]:
    """Parse CMCHIS PayerMembersearch.aspx HTML into member dicts and status message."""
    soup = BeautifulSoup(html, "html.parser")

    msg_el = soup.find(id=re.compile(r"^(Lblmsg|lblMessage|lblMsg)$", re.I))
    message = _clean_text(msg_el.get_text(" ", strip=True)) if msg_el else ""

    table = soup.find("table", id=re.compile(r"GVPolicyMember", re.I))
    if table is None:
        # Fallback: find a data table containing typical member headers
        for candidate in soup.find_all("table"):
            header_text = _clean_text(candidate.get_text(" ", strip=True)).lower()
            if "urn" in header_text and ("ration" in header_text or "member" in header_text or "beneficiary" in header_text):
                if len(candidate.find_all("tr")) >= 2 and not candidate.find("input", {"id": "txtURN"}):
                    table = candidate
                    break

    if table is None:
        return [], message

    rows = table.find_all("tr")
    if len(rows) < 2:
        return [], message

    headers: List[str] = []
    data_start = 1
    first_cells = rows[0].find_all(["th", "td"], recursive=False)
    if not first_cells:
        first_cells = rows[0].find_all(["th", "td"])
    headers = [_clean_text(c.get_text(" ", strip=True)) or f"Col {i + 1}" for i, c in enumerate(first_cells)]

    # Skip pagination / empty rows
    members: List[Dict[str, str]] = []
    for tr in rows[data_start:]:
        if tr.find("table"):
            continue
        cells = tr.find_all(["td", "th"], recursive=False)
        if not cells:
            cells = tr.find_all(["td", "th"])
        if len(cells) < 2:
            continue

        row_dict: Dict[str, str] = {}
        detail_url = ""
        for idx, cell in enumerate(cells):
            key = headers[idx] if idx < len(headers) else f"Col {idx + 1}"
            val = _clean_text(cell.get_text(" ", strip=True))
            if val:
                row_dict[key] = val
            link = cell.find("a", href=True)
            if link and not detail_url:
                href = link["href"].strip()
                if href and not href.lower().startswith("javascript:"):
                    detail_url = urljoin(base_url, href)

        if detail_url:
            row_dict["_detail_url"] = detail_url
        if row_dict:
            members.append(row_dict)

    return members, message


class CMCHISClient:
    """HTTP client for querying the official CMCHIS member search page."""

    def __init__(self, timeout: int = 25, search_url: str = CMCHIS_SEARCH_URL):
        self.timeout = timeout
        self.search_url = search_url

    def lookup(
        self,
        *,
        urn: str = "",
        ration_card: str = "",
        mobile: str = "",
    ) -> LookupResult:
        urn = normalize_query(urn)
        ration_card = normalize_query(ration_card)
        mobile = normalize_query(mobile)

        if urn:
            query_type, query_value = "urn", urn
            if not re.fullmatch(r"\d{22}", urn):
                return LookupResult(query_type, query_value, False, error="URN must be exactly 22 digits.")
        elif ration_card:
            query_type, query_value = "ration_card", ration_card
            if not re.fullmatch(r"[A-Z0-9]{8,20}", ration_card):
                return LookupResult(query_type, query_value, False, error="Invalid Ration Card number format.")
        elif mobile:
            query_type, query_value = "mobile", mobile
            if not re.fullmatch(r"\d{10}", mobile):
                return LookupResult(query_type, query_value, False, error="Mobile number must be exactly 10 digits.")
        else:
            return LookupResult("unknown", "", False, error="Provide a Ration Card, 22-digit URN, or 10-digit mobile number.")

        logger.info("CMCHIS lookup type=%s id=%s", query_type, mask_identifier(query_value))
        session = requests.Session()
        session.headers.update(DEFAULT_HEADERS)

        try:
            get_resp = session.get(self.search_url, timeout=self.timeout)
            get_resp.raise_for_status()

            hidden = extract_hidden_fields(get_resp.text)
            if "__VIEWSTATE" not in hidden:
                return LookupResult(
                    query_type,
                    query_value,
                    False,
                    error="CMCHIS portal layout changed or returned an unexpected page.",
                )

            payload = {
                "__EVENTTARGET": "",
                "__EVENTARGUMENT": "",
                "__LASTFOCUS": "",
                "__VIEWSTATE": hidden.get("__VIEWSTATE", ""),
                "__VIEWSTATEGENERATOR": hidden.get("__VIEWSTATEGENERATOR", ""),
                "__VIEWSTATEENCRYPTED": hidden.get("__VIEWSTATEENCRYPTED", ""),
                "hidPayer": hidden.get("hidPayer", "T_18193"),
                "txtURN": urn,
                "txtRationCard": ration_card,
                "txtName": "",
                "ddlGender": "0",
                "txtMobile": mobile,
                "ddlDistrict": "0",
                "ddlTaluk": "0",
                "ddlVillage": "0",
                "txtPincode": "",
                "btnAdvSearch": "Search",
            }
            if "__EVENTVALIDATION" in hidden:
                payload["__EVENTVALIDATION"] = hidden["__EVENTVALIDATION"]

            post_resp = session.post(
                self.search_url,
                data=payload,
                headers={"Referer": self.search_url},
                timeout=self.timeout,
            )
            post_resp.raise_for_status()

            members, message = parse_search_response(post_resp.text, base_url=self.search_url)
            if members:
                return LookupResult(
                    query_type=query_type,
                    query_value=query_value,
                    found=True,
                    members=members,
                    message=message or f"Found {len(members)} record(s).",
                )
            return LookupResult(
                query_type=query_type,
                query_value=query_value,
                found=False,
                members=[],
                message=message or "No matching record found.",
            )
        except requests.Timeout:
            return LookupResult(query_type, query_value, False, error="CMCHIS portal timed out. Please try again.")
        except requests.RequestException as exc:
            logger.warning("CMCHIS request error: %s", exc)
            return LookupResult(query_type, query_value, False, error=f"Network error contacting CMCHIS portal: {exc}")
        finally:
            session.close()

"""
Parser for Pars Shoa Toos price-list PDFs (table layout, RTL-reversed text).

Columns are read from the RIGHT edge of each table row, because one page has an
extra leading column. Layout from the right:
    row no. | name | color | code | qty | unit | list price
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pdfplumber

_FA_FIX = str.maketrans({"ي": "ی", "ك": "ک", "\u200c": ""})
_CODE_RE = re.compile(r"(?<!\d)\d{3,6}(?!\d)")
_COMING_SOON_MARKERS = ("به‌زودی", "بەزودی", "بزودی")


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").replace("\n", " ")).strip()


def _visual_to_logical(text: str) -> str:
    """Reverse the visual-order cell, then restore embedded LTR runs (digits/Latin)."""
    s = unicodedata.normalize("NFKC", _clean(text)[::-1]).translate(_FA_FIX)
    s = re.sub(r"[A-Za-z0-9]+(?:\.[0-9]+)?", lambda m: m.group(0)[::-1], s)
    return re.sub(r"\s+", " ", s).strip()


def _lines(text: Any) -> list[str]:
    return [x.strip() for x in str(text or "").split("\n") if x.strip()]


def _split_colors(text: Any) -> list[str]:
    out = []
    for part in re.split(r"[/\n+،]+", str(text or "")):
        value = re.sub(r"\s+", "", _visual_to_logical(part))
        if value:
            out.append(value)
    return out


def _split_codes(text: Any) -> list[str]:
    return _CODE_RE.findall(unicodedata.normalize("NFKC", str(text or "")))


def _parse_price(text: Any) -> tuple[int | None, str]:
    raw = _clean(text)
    if re.fullmatch(r"[\d,]+", raw):
        return int(raw.replace(",", "")), "available"
    logical = _visual_to_logical(raw)
    if any(marker in logical for marker in ("زود", "زودی")):
        return None, "coming_soon"
    return None, "unknown"


@dataclass
class ParsedVariant:
    page: int
    row_no: str
    title: str
    color: str
    code: str
    price: int | None
    status: str
    qty: str
    unit: str


@dataclass
class ParseReport:
    variants: list[ParsedVariant] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    pages: int = 0


def _pair_group(group: dict[str, Any], codes: list[str], colors: list[str], report: ParseReport) -> None:
    """Split a (possibly merged) table row into product lines and pair each color with its code."""
    metas = group["meta"]
    n = len(metas)
    chunks: list[list[str]] = []
    if n == 1:
        chunks = [colors]
    else:
        chunk: list[str] = []
        for color in colors:
            if chunk and color in chunk:
                chunks.append(chunk)
                chunk = []
            chunk.append(color)
        if chunk:
            chunks.append(chunk)
        if len(chunks) != n:
            report.warnings.append(
                f"صفحه {group['page']} ردیف {metas[0]['row_no']}: تفکیک {n} محصول ادغام‌شده ناموفق بود"
            )
            if len(colors) % n == 0:
                chunks = [colors[j::n] for j in range(n)]
            else:
                chunks = [colors] + [[] for _ in range(n - 1)]

    cursor = 0
    for j, meta in enumerate(metas):
        cols = chunks[j] if j < len(chunks) else []
        group_codes = codes[cursor : cursor + len(cols)]
        cursor += len(cols)
        if len(group_codes) != len(cols):
            report.warnings.append(
                f"صفحه {meta['page']} «{meta['title']}»: {len(group_codes)} کد برای {len(cols)} رنگ"
            )
        for k, color in enumerate(cols):
            code = group_codes[k] if k < len(group_codes) else ""
            if not code:
                report.warnings.append(f"صفحه {meta['page']} «{meta['title']}» رنگ «{color}»: بدون کد")
            report.variants.append(
                ParsedVariant(
                    page=meta["page"],
                    row_no=meta["row_no"],
                    title=meta["title"],
                    color=color,
                    code=code,
                    price=meta["price"],
                    status=meta["status"],
                    qty=meta["qty"],
                    unit=meta["unit"],
                )
            )


def parse_pricelist(pdf_path: str | Path) -> ParseReport:
    """Parse every table page in the PDF into product variants (one per code/color)."""
    report = ParseReport()
    with pdfplumber.open(str(pdf_path)) as pdf:
        report.pages = len(pdf.pages)
        for page_no, page in enumerate(pdf.pages, start=1):
            tables = page.extract_tables() or []
            if not tables or len(tables[0]) <= 2:
                continue
            table = tables[0]
            width = max(len(r) for r in table if r)
            # Right-edge offsets (see module doc). Price sits 7 columns from the right.
            idx = {
                "row": width - 1,
                "name": width - 2,
                "color": width - 3,
                "code": width - 4,
                "qty": width - 5,
                "unit": width - 6,
                "price": width - 7,
            }
            group: dict[str, Any] | None = None
            pending_codes: list[str] = []
            pending_colors: list[str] = []

            def flush() -> None:
                nonlocal group, pending_codes, pending_colors
                if group is not None:
                    _pair_group(group, pending_codes, pending_colors, report)
                group = None
                pending_codes = []
                pending_colors = []

            for row in table[2:]:
                if not row or len(row) < width:
                    continue
                row_cell = _clean(row[idx["row"]])
                if row_cell:
                    flush()
                    row_nums = _lines(row[idx["row"]]) or [row_cell]
                    name_lines = _lines(row[idx["name"]])
                    if len(name_lines) == len(row_nums):
                        names = [_visual_to_logical(x) for x in name_lines]
                    else:
                        names = [_visual_to_logical(row[idx["name"]])] * len(row_nums)
                    prices = _lines(row[idx["price"]])
                    qtys = _lines(row[idx["qty"]])
                    units = _lines(row[idx["unit"]])
                    metas = []
                    for j, row_no in enumerate(row_nums):
                        price_text = prices[j] if j < len(prices) else (prices[0] if prices else "")
                        price, status = _parse_price(price_text)
                        metas.append(
                            {
                                "page": page_no,
                                "row_no": row_no,
                                "title": names[j],
                                "price": price,
                                "status": status,
                                "qty": _clean(qtys[j] if j < len(qtys) else (qtys[0] if qtys else "")),
                                "unit": _clean(units[j] if j < len(units) else (units[0] if units else "")),
                            }
                        )
                    group = {"meta": metas, "page": page_no}
                if group is None:
                    continue
                pending_codes.extend(_split_codes(row[idx["code"]]))
                pending_colors.extend(_split_colors(row[idx["color"]]))
            flush()
    return report


def group_by_status(report: ParseReport) -> dict[str, int]:
    counts: dict[str, int] = {}
    for v in report.variants:
        counts[v.status] = counts.get(v.status, 0) + 1
    return counts

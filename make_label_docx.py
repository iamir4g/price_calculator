# -*- coding: utf-8 -*-
"""
ساخت قالب لیبل پرینتر با سایز 50x30 میلی‌متر (5x3 سانتی‌متر)
خروجی: label_50x30mm.docx  (یک صفحه = یک لیبل، با کادر خالی)

اجرا:
    python make_label_docx.py
"""

from docx import Document
from docx.shared import Cm, Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

# ---------------- تنظیمات (اینجا رو عوض کن) ----------------
LABEL_W = 5.0          # عرض لیبل به سانتی‌متر  (50 میلی‌متر)
LABEL_H = 3.0          # ارتفاع لیبل به سانتی‌متر (30 میلی‌متر)
MARGIN = 0.15          # فاصله کادر از لبه لیبل (سانتی‌متر)
BORDER_SIZE = 8        # ضخامت خط کادر (8 = 1 پوینت)
FONT_SIZE = 9          # سایز فونت متن‌های لیبل
OUT_FILE = "label_50x30mm.docx"
# ---------------------------------------------------------


def add_paragraph_border(paragraph):
    """کادر (بوردر) دور پاراگراف - همان کادر خالی لیبل"""
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    for edge in ("top", "left", "bottom", "right"):
        el = OxmlElement("w:%s" % edge)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(BORDER_SIZE))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "000000")
        pBdr.append(el)
    pPr.append(pBdr)


def main():
    doc = Document()

    # --- استایل پیش‌فرض: بدون فاصله اضافی، فونت کوچک مناسب لیبل ---
    normal = doc.styles["Normal"]
    normal.font.name = "Tahoma"
    normal.font.size = Pt(FONT_SIZE)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = 1.0
    # فونت برای متن فارسی
    rpr = normal.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:cs"), "Tahoma")

    # --- سایز صفحه = سایز لیبل ---
    sec = doc.sections[0]
    sec.page_width = Cm(LABEL_W)
    sec.page_height = Cm(LABEL_H)
    sec.left_margin = Cm(MARGIN)
    sec.right_margin = Cm(MARGIN)
    sec.top_margin = Cm(MARGIN)
    sec.bottom_margin = Cm(MARGIN)
    sec.header_distance = Cm(0)
    sec.footer_distance = Cm(0)
    sec.gutter = Cm(0)

    # --- کادر خالی که کل لیبل را پر می‌کند ---
    inner_h = LABEL_H - 2 * MARGIN
    p = doc.add_paragraph()
    add_paragraph_border(p)
    pf = p.paragraph_format
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing = Cm(inner_h)   # ارتفاع دقیق پاراگراف = ارتفاع داخلی لیبل
    pf.alignment = 1                # وسط‌چین (برای وقتی که متن اضافه می‌کنی)

    doc.save(OUT_FILE)
    print("OK ->", OUT_FILE)
    print("Page size: %.0f x %.0f mm" % (LABEL_W * 10, LABEL_H * 10))


if __name__ == "__main__":
    main()

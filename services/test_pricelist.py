"""Tests for the Pars Shoa Toos PDF text-order fix."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.pricelist import _visual_to_logical


def test_wattage_digits_8012():
    raw = "يا هرياد راكور تاو 12 اسيوآ"
    assert _visual_to_logical(raw) == "آویسا 12 وات روکار دایره ای"


def test_wattage_digits_8015():
    raw = "يا هرياد راكور تاو 20 اسيوآ"
    assert _visual_to_logical(raw) == "آویسا 20 وات روکار دایره ای"


def test_multi_line_title_with_latin_and_number():
    raw = "E LED\n27 تاو 1 يطولب ﭗمﻻ"
    assert _visual_to_logical(raw) == "لامپ بلوطی 1 وات 27 LED E"


def test_decimal_numbers_keep_their_order():
    raw = "رتم 1.78 راكوت تاو 60 ناهام"
    assert _visual_to_logical(raw) == "ماهان 60 وات توکار 1.78 متر"


def test_latin_color_is_not_reversed():
    assert _visual_to_logical("RGB") == "RGB"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)

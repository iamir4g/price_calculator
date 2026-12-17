"""Tests for catalog joins: category rates, channel readiness, site price."""

import tempfile
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.catalog import (
    best_site_price,
    load_category_names,
    load_category_rates,
    save_category_rates,
    site_quotes,
    snappshop_quote,
)
from services.calculator import default_pro_fee_tiers
from services.products import Product

SNAPP_CHANNEL = {
    "id": "snappshop",
    "name": "اسنپ شاپ",
    "ready": True,
    "vat_pct": 10.0,
    "vat_on_infra": True,
    "profit_pct": 11.0,
    "shipping_pct": 7.0,
    "shipping_floor_toman": 30_000,
    "shipping_ceiling_toman": 190_000,
    "rounding_toman": 1_000,
    "commission_pct": 0.0,
    "infra_fee_pct": 0.0,
    "floor_profit_pct": 3.0,
}

DIGI_CHANNEL = {
    "id": "digikala",
    "name": "دیجی کالا",
    "ready": False,
    "profit_pct": 10.0,
    "commission_pct": 0.0,
    "infra_fee_pct": 0.0,
}

SITE_CHANNEL = {
    "id": "site",
    "name": "سایت",
    "ready": True,
    "profit_pct": 13.0,
    "profit_basis": "markup",
    "rounding_toman": 1_000,
    "shipping_cost_toman": 600_000,
    "reference_method_id": "site_snappay",
    "payment_methods": [
        {"id": "site_snappay", "name": "اسنپ‌پی", "platform_fee_pct": 13.0,
         "vat_pct": 10.0, "fixed_fee_toman": 0.0, "enabled": True},
        {"id": "site_trebi", "name": "ترب‌پی", "platform_fee_pct": 6.0,
         "vat_pct": 10.0, "fixed_fee_toman": 0.0, "enabled": True},
        {"id": "site_direct", "name": "درگاه مستقیم", "platform_fee_pct": 0.0,
         "vat_pct": 0.0, "fixed_fee_toman": 0.0, "enabled": True},
    ],
}

RATES = {
    "lamp-string-lights": {
        "snappshop": {"commission_pct": 9.0, "infra_pct": 0.6}
    }
}


def _product(**overrides) -> Product:
    data = dict(
        id="PST-00001",
        code="7180",
        title="لامپ تست",
        color="سفید",
        category="lamp-string-lights",
        list_price=1_000_000.0,
        buy_price_pct_off=7.0,
    )
    data.update(overrides)
    return Product(**data)


def test_buy_price_is_list_minus_seven_percent():
    product = _product()
    assert product.buy_price == 930_000.0


def test_snappshop_uses_category_commission_and_infra():
    quote = snappshop_quote(_product(), SNAPP_CHANNEL, RATES)
    assert quote.status == "ready"
    assert quote.breakdown is not None
    assert quote.breakdown.platform_fee_pct == 9.0
    assert quote.breakdown.infra_fee_pct == 0.6
    assert quote.price is not None and quote.price > 0
    assert quote.breakdown.actual_profit_pct >= 10.9


def test_missing_category_rate_blocks_price():
    quote = snappshop_quote(_product(category="unknown"), SNAPP_CHANNEL, RATES)
    assert quote.status == "no_rate"
    assert quote.price is None


def test_snappshop_pro_fee_changes_catalog_price():
    plain = snappshop_quote(_product(), SNAPP_CHANNEL, RATES)
    pro_channel = {
        **SNAPP_CHANNEL,
        "pro_fee_enabled": True,
        "pro_order_share_pct": 30.0,
        "pro_fee_tiers": default_pro_fee_tiers(),
    }
    pro = snappshop_quote(_product(), pro_channel, RATES)
    assert pro.status == "ready" and pro.breakdown is not None
    assert pro.price > plain.price
    assert pro.breakdown.pro_fee_full > 0
    assert pro.breakdown.pro_fee < pro.breakdown.pro_fee_full


def test_digikala_stays_not_configured():
    quote = snappshop_quote(_product(), DIGI_CHANNEL, RATES)
    assert quote.status == "not_configured"
    assert quote.price is None
    assert quote.note == "تنظیم نشده"


def test_site_price_uses_snappay_as_reference():
    product = _product()
    paid, free, status = site_quotes(product, SITE_CHANNEL)
    assert status == "ready" and paid is not None and free is not None
    assert free.sell_price > paid.sell_price
    snappay = next(m for m in paid.methods if m.method_id == "site_snappay")
    assert abs(snappay.profit_pct_of_buy - 13.0) < 0.3
    trebi = next(m for m in paid.methods if m.method_id == "site_trebi")
    assert trebi.profit_pct_of_buy > snappay.profit_pct_of_buy
    assert best_site_price(product, SITE_CHANNEL).price == paid.sell_price


def test_category_rates_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "rates.json"
        names = {"lamp-string-lights": "لامپ و ریسه‌های روشنایی"}
        save_category_rates(path, RATES, names)
        loaded = load_category_rates(path)
        assert loaded["lamp-string-lights"]["snappshop"]["commission_pct"] == 9.0
        assert load_category_names(path)["lamp-string-lights"] == names["lamp-string-lights"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK", name)

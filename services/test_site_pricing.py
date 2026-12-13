"""
Test suite for site pricing (multi-method, shipping variants).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.site_pricing import quote_site_price


def test_site_snappay_customer_pays_shipping():
    """Customer pays shipping, profit target 13% markup on buy price."""
    buy = 930_000
    methods = [
        {
            "id": "site_snappay",
            "name": "اسنپ‌پی",
            "platform_fee_pct": 13.0,
            "vat_pct": 10.0,
            "fixed_fee_toman": 0.0,
            "enabled": True,
        },
    ]
    quote = quote_site_price(
        buy,
        methods,
        reference_method_id="site_snappay",
        shipping_cost=600_000,
        free_shipping=False,
        profit_pct=13.0,
        basis="markup",
        rounding=1000.0,
    )
    # P = (930k * 1.13 + 1.43*600k) / (1 - 1.43/100)
    # 1.43 = 13% * 1.1
    f = 0.13 * 1.1
    expected_raw = (buy * 1.13 + f * 600_000) / (1 - f)
    # Round up to nearest 1000
    expected_rounded = int((expected_raw + 999) / 1000) * 1000
    assert quote.sell_price == expected_rounded, f"Expected {expected_rounded}, got {quote.sell_price}"
    assert quote.free_shipping is False
    assert quote.customer_shipping == 600_000
    assert len(quote.methods) == 1
    m = quote.methods[0]
    assert m.method_id == "site_snappay"
    assert m.profit_pct_of_buy >= 12.9  # roughly 13%
    print(f"✓ test_site_snappay_customer_pays_shipping: price={quote.sell_price}, profit%={m.profit_pct_of_buy:.1f}")


def test_site_snappay_free_shipping():
    """Order >= 5M, free shipping, shop pays 600k."""
    buy = 930_000
    methods = [
        {
            "id": "site_snappay",
            "name": "اسنپ‌پی",
            "platform_fee_pct": 13.0,
            "vat_pct": 10.0,
            "fixed_fee_toman": 0.0,
            "enabled": True,
        },
    ]
    quote = quote_site_price(
        buy,
        methods,
        reference_method_id="site_snappay",
        shipping_cost=600_000,
        free_shipping=True,
        profit_pct=13.0,
        basis="markup",
        rounding=1000.0,
    )
    # Free shipping: the shop pays the full carrier cost S.
    # P = (930k * 1.13 + 600k) / (1 - 1.43)
    f = 0.13 * 1.1
    expected_raw = (buy * 1.13 + 600_000) / (1 - f)
    expected_rounded = int((expected_raw + 999) / 1000) * 1000
    assert quote.sell_price == expected_rounded
    assert quote.free_shipping is True
    assert quote.customer_shipping == 0.0
    m = quote.methods[0]
    # Net is lower (we pay the shipping), but profit % is similar
    print(f"✓ test_site_snappay_free_shipping: price={quote.sell_price}, profit%={m.profit_pct_of_buy:.1f}")


def test_site_multi_method_different_profits():
    """Same price, different profit % for Snappay vs Trebi."""
    buy = 930_000
    methods = [
        {
            "id": "site_snappay",
            "name": "اسنپ‌پی",
            "platform_fee_pct": 13.0,
            "vat_pct": 10.0,
            "fixed_fee_toman": 0.0,
            "enabled": True,
        },
        {
            "id": "site_trebi",
            "name": "ترب‌پی",
            "platform_fee_pct": 6.0,
            "vat_pct": 10.0,
            "fixed_fee_toman": 0.0,
            "enabled": True,
        },
    ]
    quote = quote_site_price(
        buy,
        methods,
        reference_method_id="site_snappay",
        shipping_cost=600_000,
        free_shipping=False,
        profit_pct=13.0,
        basis="markup",
        rounding=1000.0,
    )
    # Find snappay and trebi results
    snappay = next(m for m in quote.methods if m.method_id == "site_snappay")
    trebi = next(m for m in quote.methods if m.method_id == "site_trebi")
    
    assert snappay.profit_pct_of_buy >= 12.9  # ~13%
    assert trebi.profit_pct_of_buy > snappay.profit_pct_of_buy  # Trebi commission is lower
    print(f"✓ test_site_multi_method_different_profits:")
    print(f"  Price: {quote.sell_price}")
    print(f"  Snappay profit: {snappay.profit_pct_of_buy:.1f}% (target: 13%)")
    print(f"  Trebi profit: {trebi.profit_pct_of_buy:.1f}%")


def test_site_margin_basis():
    """Profit as % of selling price (margin)."""
    buy = 930_000
    methods = [
        {
            "id": "site_snappay",
            "name": "اسنپ‌پی",
            "platform_fee_pct": 13.0,
            "vat_pct": 10.0,
            "fixed_fee_toman": 0.0,
            "enabled": True,
        },
    ]
    quote = quote_site_price(
        buy,
        methods,
        reference_method_id="site_snappay",
        shipping_cost=600_000,
        free_shipping=False,
        profit_pct=13.0,
        basis="margin",
        rounding=1000.0,
    )
    m = quote.methods[0]
    # Margin = profit / sell_price
    margin = m.profit / quote.sell_price * 100
    assert abs(margin - 13.0) < 0.5, f"Expected ~13% margin, got {margin:.1f}%"
    print(f"✓ test_site_margin_basis: price={quote.sell_price}, margin={margin:.1f}%")


if __name__ == "__main__":
    test_site_snappay_customer_pays_shipping()
    test_site_snappay_free_shipping()
    test_site_multi_method_different_profits()
    test_site_margin_basis()
    print("\n✅ All site pricing tests passed.")

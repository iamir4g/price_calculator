"""
Catalog pricing: join shop products with channel settings and per-category rates.

The catalog stores *list* prices (manufacturer price). Buy price is derived with
the per-product partner discount. Channel prices are computed on demand:

* Snappshop / Digikala: ``calculate_price`` with the category commission rate.
* Site: one listed price, solved from the reference payment method (Snappay).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from services.calculator import PriceBreakdown, calculate_price
from services.products import Product
from services.site_pricing import SitePriceQuote, quote_site_price


DEFAULT_CATEGORY_NAMES: dict[str, str] = {
    "digital-battery": "دیجیتال و باتری",
    "charger": "شارژر",
    "audio-video-cable": "کابل صوتی و تصویری",
    "night-lamp": "چراغ شب",
    "lighting-accessories": "لوازم روشنایی",
    "lamp-string-lights": "لامپ و ریسه‌های روشنایی",
    "power-strip": "پریز و فیش",
    "fan": "فن",
    "screwdriver-tester": "پیچ‌گوشتی و آزمایشگر",
    "tool-box-bag": "جعبه ابزار و کیف",
    "flashlight": "چراغ قوی",
    "wall-ceiling-light": "چراغ دیواری و سقفی",
}

DEFAULT_CATEGORY_RATES: dict[str, dict[str, dict[str, float]]] = {
    "digital-battery": {"snappshop": {"commission_pct": 5.5, "infra_pct": 2.2}},
    "charger": {"snappshop": {"commission_pct": 5.0, "infra_pct": 2.0}},
    "audio-video-cable": {"snappshop": {"commission_pct": 5.5, "infra_pct": 2.0}},
    "night-lamp": {"snappshop": {"commission_pct": 11.0, "infra_pct": 0.6}},
    "lighting-accessories": {"snappshop": {"commission_pct": 9.0, "infra_pct": 0.6}},
    "lamp-string-lights": {"snappshop": {"commission_pct": 9.0, "infra_pct": 0.6}},
    "power-strip": {"snappshop": {"commission_pct": 9.0, "infra_pct": 0.7}},
    "fan": {"snappshop": {"commission_pct": 5.5, "infra_pct": 0.6}},
    "screwdriver-tester": {"snappshop": {"commission_pct": 6.0, "infra_pct": 1.0}},
    "tool-box-bag": {"snappshop": {"commission_pct": 6.0, "infra_pct": 0.8}},
    "flashlight": {"snappshop": {"commission_pct": 9.5, "infra_pct": 1.3}},
    "wall-ceiling-light": {"snappshop": {"commission_pct": 10.0, "infra_pct": 1.0}},
}


@dataclass(frozen=True)
class ChannelQuote:
    """Result of pricing one product for one channel."""

    channel_id: str
    price: float | None
    status: str  # ready | not_configured | no_rate | no_price
    note: str = ""
    breakdown: PriceBreakdown | None = None


def load_category_rates(path: str | Path) -> dict[str, dict[str, dict[str, float]]]:
    """Return ``{category_id: {channel_id: {commission_pct, infra_pct}}}``."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    rates: dict[str, dict[str, dict[str, float]]] = {}
    for cat in raw.get("categories", []):
        cid = str(cat.get("id", "")).strip()
        if not cid:
            continue
        rates[cid] = {
            key: value
            for key, value in cat.items()
            if key not in ("id", "name") and isinstance(value, dict)
        }
    return rates


def save_category_rates(
    path: str | Path,
    rates: dict[str, dict[str, dict[str, float]]],
    names: dict[str, str] | None = None,
) -> None:
    """Write the rates back, keeping the human-readable category names."""
    names = names or {}
    categories = []
    for cid, channel_rates in rates.items():
        entry: dict[str, Any] = {"id": cid, "name": names.get(cid, cid)}
        for channel_id, rate in channel_rates.items():
            entry[channel_id] = {
                "commission_pct": float(rate.get("commission_pct", 0.0)),
                "infra_pct": float(rate.get("infra_pct", 0.0)),
            }
        categories.append(entry)
    payload = {"categories": categories}
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def seed_category_rates(path: str | Path) -> None:
    """Create a category-rates file with the standard defaults."""
    save_category_rates(
        path,
        {cid: {ch: dict(rate) for ch, rate in channels.items()} for cid, channels in DEFAULT_CATEGORY_RATES.items()},
        DEFAULT_CATEGORY_NAMES,
    )


def channel_settings(
    channel: dict[str, Any],
    category_rates: dict[str, dict[str, dict[str, float]]],
    category: str,
    partner_discount_pct: float,
) -> dict[str, Any] | None:
    """Build a ``calculate_price`` settings dict for a commission-based channel."""
    rate = category_rates.get(category, {}).get(str(channel["id"]))
    if rate is None:
        fallback = float(channel.get("commission_pct", 0.0))
        if fallback <= 0:
            return None
        rate = {
            "commission_pct": fallback,
            "infra_pct": channel.get("infra_fee_pct", 0.0),
        }
    return {
        "platform_fee_pct": float(rate.get("commission_pct", 0.0)),
        "infra_fee_pct": float(rate.get("infra_pct", 0.0)),
        "vat_pct": float(channel.get("vat_pct", 10.0)),
        "vat_on_infra": bool(channel.get("vat_on_infra", True)),
        "profit_pct": float(channel.get("profit_pct", 10.0)),
        "partner_discount_pct": float(partner_discount_pct),
        "shipping_pct": float(channel.get("shipping_pct", 0.0)),
        "shipping_floor_toman": float(channel.get("shipping_floor_toman", 0.0)),
        "shipping_ceiling_toman": float(channel.get("shipping_ceiling_toman", 0.0)),
        "rounding_toman": float(channel.get("rounding_toman", 1000.0)),
        "pro_fee_enabled": bool(channel.get("pro_fee_enabled", False)),
        "pro_order_share_pct": float(channel.get("pro_order_share_pct", 30.0)),
        "pro_fee_tiers": channel.get("pro_fee_tiers"),
        "default_currency": "toman",
    }


def snappshop_quote(
    product: Product,
    channel: dict[str, Any],
    category_rates: dict[str, dict[str, dict[str, float]]],
    *,
    basis: str = "markup",
) -> ChannelQuote:
    """Snappshop (or any commission channel) price for one product."""
    if not channel.get("ready", False):
        return ChannelQuote(str(channel["id"]), None, "not_configured", "تنظیم نشده")

    settings = channel_settings(
        channel, category_rates, product.category, product.buy_price_pct_off
    )
    if settings is None:
        return ChannelQuote(
            str(channel["id"]), None, "no_rate", "نرخ این دسته ثبت نشده است"
        )
    if product.list_price <= 0:
        return ChannelQuote(str(channel["id"]), None, "no_price", "قیمت لیست ندارد")

    breakdown = calculate_price(
        product.list_price, settings, currency="toman", basis=basis  # type: ignore[arg-type]
    )
    return ChannelQuote(str(channel["id"]), breakdown.sell_price, "ready", "", breakdown)


def site_quotes(
    product: Product,
    channel: dict[str, Any],
    *,
    reference_method_id: str | None = None,
) -> tuple[SitePriceQuote | None, SitePriceQuote | None, str]:
    """Return ``(customer_pays_shipping, free_shipping, status)`` quotes for the site."""
    if not channel.get("ready", False):
        return None, None, "not_configured"
    if product.list_price <= 0:
        return None, None, "no_price"

    methods = [
        dict(method)
        for method in channel.get("payment_methods", [])
        if method.get("enabled", True)
    ]
    if not methods:
        return None, None, "no_methods"

    reference = reference_method_id or channel.get("reference_method_id") or methods[0]["id"]
    if not any(m["id"] == reference for m in methods):
        return None, None, "no_reference"

    shipping_cost = float(channel.get("shipping_cost_toman", 0.0))
    common = dict(
        methods=methods,
        reference_method_id=str(reference),
        shipping_cost=shipping_cost,
        profit_pct=float(channel.get("profit_pct", 13.0)),
        basis=str(channel.get("profit_basis", "markup")),
        rounding=float(channel.get("rounding_toman", 1000.0)),
    )
    paid = quote_site_price(product.buy_price, free_shipping=False, **common)
    free = quote_site_price(product.buy_price, free_shipping=True, **common)
    return paid, free, "ready"


def best_site_price(
    product: Product,
    channel: dict[str, Any],
) -> ChannelQuote:
    """Single site price used in the product table (customer pays shipping)."""
    if not channel.get("ready", False):
        return ChannelQuote("site", None, "not_configured", "تنظیم نشده")
    if product.list_price <= 0:
        return ChannelQuote("site", None, "no_price", "قیمت لیست ندارد")

    methods = [
        dict(method)
        for method in channel.get("payment_methods", [])
        if method.get("enabled", True)
    ]
    if not methods:
        return ChannelQuote("site", None, "no_methods", "روش پرداخت فعال ندارد")

    reference = channel.get("reference_method_id") or methods[0]["id"]
    if not any(m["id"] == reference for m in methods):
        return ChannelQuote("site", None, "no_reference", "روش مرجع تعیین نشده")

    quote = quote_site_price(
        product.buy_price,
        methods,
        reference_method_id=str(reference),
        shipping_cost=float(channel.get("shipping_cost_toman", 0.0)),
        free_shipping=False,
        profit_pct=float(channel.get("profit_pct", 13.0)),
        basis=str(channel.get("profit_basis", "markup")),
        rounding=float(channel.get("rounding_toman", 1000.0)),
    )
    return ChannelQuote("site", quote.sell_price, "ready")


def load_category_names(path: str | Path) -> dict[str, str]:
    """Return ``{category_id: display_name}``."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        str(cat.get("id")): str(cat.get("name", cat.get("id")))
        for cat in raw.get("categories", [])
        if cat.get("id")
    }

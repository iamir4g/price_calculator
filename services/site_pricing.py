"""
Site (own website) pricing with per-payment-method profit reports.

The selling price is ONE number (it must match what snapp-pay / Trebi customers pay).
It is solved from the payment method that the shop wants as the worst case
(default: Snappay). Every other method is then reported with its own profit.

Notation
--------
buy      : buy price (list price after partner discount)
f        : commission factor = commission% * (1 + VAT%)   (commission is taxed)
F        : fixed fee per order, in toman
S        : shipping cost the shop pays to the carrier (free-shipping orders)
profit   : target profit, % of buy (markup) or % of selling price (margin)

Customer pays shipping (basket below threshold):
    the carrier cost S is covered by the customer's S, but commission is taken on S too.
    net = P*(1-f) - f*S - F           -> the customer's shipping is cost-neutral except commission.
Free shipping (basket at/above threshold):
    the shop pays S itself.
    net = P*(1-f) - S - F

Markup : net - buy = profit*buy       -> P = (buy*(1+profit) + F + extra) / (1-f)
Margin : net - buy = profit*P         -> P = (buy + F + extra) / (1-f-profit)
where extra = f*S (customer pays) or S (free shipping).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class MethodResult:
    method_id: str
    method_name: str
    commission_pct: float
    vat_pct: float
    fixed_fee: float
    net_received: float
    profit: float
    profit_pct_of_buy: float
    profit_pct_of_sell: float


@dataclass(frozen=True)
class SitePriceQuote:
    buy_price: float
    sell_price: float  # the single listed price (solved for the reference method)
    reference_method_id: str
    free_shipping: bool
    shipping_cost: float
    customer_shipping: float
    methods: list[MethodResult]


def _round_up(value: float, step: float) -> float:
    if step <= 0:
        return value
    return math.ceil(round(value / step, 9)) * step


def solve_site_price(
    buy: float,
    *,
    commission_pct: float,
    vat_pct: float,
    fixed_fee: float,
    shipping_cost: float,
    free_shipping: bool,
    profit_pct: float,
    basis: str = "markup",
) -> float:
    """Smallest selling price that reaches the profit target for one payment method (unrounded)."""
    f = commission_pct / 100.0 * (1.0 + vat_pct / 100.0)
    m = profit_pct / 100.0
    extra = shipping_cost if free_shipping else f * shipping_cost
    if basis == "margin":
        denom = 1.0 - f - m
        if denom <= 0:
            raise ValueError("مجموع کارمزد، مالیات و سود باید کمتر از ۱۰۰٪ باشد.")
        return (buy + fixed_fee + extra) / denom
    denom = 1.0 - f
    if denom <= 0:
        raise ValueError("کارمزد و مالیات باید کمتر از ۱۰۰٪ باشد.")
    return (buy * (1.0 + m) + fixed_fee + extra) / denom


def evaluate_method(
    sell: float,
    buy: float,
    *,
    method_id: str,
    method_name: str,
    commission_pct: float,
    vat_pct: float,
    fixed_fee: float,
    shipping_cost: float,
    free_shipping: bool,
) -> MethodResult:
    """Net and profit for a fixed selling price under one payment method."""
    f = commission_pct / 100.0 * (1.0 + vat_pct / 100.0)
    invoice = sell if free_shipping else sell + shipping_cost
    net = invoice - invoice * f - fixed_fee - shipping_cost
    profit = net - buy
    return MethodResult(
        method_id=method_id,
        method_name=method_name,
        commission_pct=commission_pct,
        vat_pct=vat_pct,
        fixed_fee=fixed_fee,
        net_received=net,
        profit=profit,
        profit_pct_of_buy=(profit / buy * 100.0) if buy > 0 else 0.0,
        profit_pct_of_sell=(profit / sell * 100.0) if sell > 0 else 0.0,
    )


def quote_site_price(
    buy: float,
    methods: list[Mapping[str, Any]],
    *,
    reference_method_id: str,
    shipping_cost: float,
    free_shipping: bool,
    profit_pct: float,
    basis: str = "markup",
    rounding: float = 1000.0,
) -> SitePriceQuote:
    """Solve the single site price from the reference method and report every enabled method."""
    ref = next((m for m in methods if m["id"] == reference_method_id), None)
    if ref is None:
        raise ValueError(f"روش مرجع یافت نشد: {reference_method_id}")

    raw = solve_site_price(
        buy,
        commission_pct=float(ref["platform_fee_pct"]),
        vat_pct=float(ref["vat_pct"]),
        fixed_fee=float(ref.get("fixed_fee_toman", 0.0)),
        shipping_cost=shipping_cost,
        free_shipping=free_shipping,
        profit_pct=profit_pct,
        basis=basis,
    )
    sell = _round_up(raw, rounding)
    results = [
        evaluate_method(
            sell,
            buy,
            method_id=str(m["id"]),
            method_name=str(m["name"]),
            commission_pct=float(m["platform_fee_pct"]),
            vat_pct=float(m["vat_pct"]),
            fixed_fee=float(m.get("fixed_fee_toman", 0.0)),
            shipping_cost=shipping_cost,
            free_shipping=free_shipping,
        )
        for m in methods
        if m.get("enabled", True)
    ]
    return SitePriceQuote(
        buy_price=buy,
        sell_price=sell,
        reference_method_id=reference_method_id,
        free_shipping=free_shipping,
        shipping_cost=shipping_cost,
        customer_shipping=0.0 if free_shipping else shipping_cost,
        methods=results,
    )

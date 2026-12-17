"""
Core pricing calculation engine.

The model mirrors the Snappshop Excel sheet (``snappshop_pricing.xlsx``):

* ``buy_price   = list_price * (1 - partner_discount%)``
* ``target_net  = buy_price * (1 + profit%)``           (profit is on the BUY price)
* The platform deducts, **from the selling price p**:
      commission%  * (1 + VAT)
    + infra_fee%   * (1 + VAT)   (VAT on infra is optional)
    + shipping     = clamp(shipping% * p, floor, ceiling)
* We solve for the smallest ``p`` such that ``p - deductions >= target_net``
  and round it UP to ``rounding_toman``.

Because shipping is a percentage of ``p`` (with a floor and a ceiling) the
equation is piece-wise linear, so it is solved exactly (not approximated):

    k = 1 - fee%*(1+VAT) - infra%*(1+VAT*flag)

    1. shipping = floor    ->  p = (target + floor) / k          if shipping% * p <= floor
    2. shipping = shipping%->  p = target / (k - shipping%)      if shipping% * p <= ceiling
    3. shipping = ceiling  ->  p = (target + ceiling) / k

All monetary math is done in the caller's input currency (rial or toman).
Shipping floor/ceiling and the rounding step are stored in toman in platform
settings and converted when the input currency is rial (1 toman = 10 rials).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Literal, Mapping, Sequence

Currency = Literal["rial", "toman"]

RIAL_PER_TOMAN = 10

# Snapp Pro order fee table (toman): order value below max_toman is charged
# fee_toman for each delivered Pro order (the last row is open-ended).
DEFAULT_PRO_FEE_TIERS: tuple[dict[str, float | None], ...] = (
    {"max_toman": 250_000.0, "fee_toman": 8_000.0},
    {"max_toman": 450_000.0, "fee_toman": 19_500.0},
    {"max_toman": 1_200_000.0, "fee_toman": 23_500.0},
    {"max_toman": None, "fee_toman": 27_000.0},
)

DEFAULT_PRO_ORDER_SHARE_PCT = 30.0


def default_pro_fee_tiers() -> list[dict[str, float | None]]:
    """Fresh copy of the default Snapp Pro fee table."""
    return [dict(tier) for tier in DEFAULT_PRO_FEE_TIERS]


def normalize_pro_fee_tiers(tiers: Any) -> list[dict[str, float | None]]:
    """Validate and sort the Pro fee table (finite limits first, open-ended last)."""
    if not tiers:
        return default_pro_fee_tiers()
    normalized: list[dict[str, float | None]] = []
    for tier in tiers:
        if not isinstance(tier, Mapping):
            continue
        try:
            fee = float(tier.get("fee_toman", 0.0))
        except (TypeError, ValueError) as exc:
            raise ValueError("مبلغ هزینه اسنپ پرو نامعتبر است.") from exc
        if fee < 0:
            raise ValueError("مبلغ هزینه اسنپ پرو نمی‌تواند منفی باشد.")
        raw_max = tier.get("max_toman")
        max_t: float | None
        if raw_max is None or raw_max == "":
            max_t = None
        else:
            try:
                max_t = float(raw_max)
            except (TypeError, ValueError) as exc:
                raise ValueError("سقف مبلغ سفارش اسنپ پرو نامعتبر است.") from exc
            if max_t <= 0:
                raise ValueError("سقف مبلغ سفارش اسنپ پرو باید بیشتر از صفر باشد.")
        normalized.append({"max_toman": max_t, "fee_toman": fee})
    if not normalized:
        return default_pro_fee_tiers()
    finite = sorted(
        (tier for tier in normalized if tier["max_toman"] is not None),
        key=lambda tier: float(tier["max_toman"]),  # type: ignore[arg-type]
    )
    open_ended = [tier for tier in normalized if tier["max_toman"] is None]
    if open_ended:
        last = open_ended[0]
    else:
        last = {
            "max_toman": None,
            "fee_toman": float(finite[-1]["fee_toman"]) if finite else 0.0,
        }
    return finite + [last]


def pro_fee_config(
    settings: Mapping[str, Any],
) -> tuple[bool, float, list[dict[str, float | None]]]:
    """Return ``(enabled, share_pct, tiers)`` for the Pro order fee."""
    enabled = bool(settings.get("pro_fee_enabled", False))
    try:
        share = float(settings.get("pro_order_share_pct", DEFAULT_PRO_ORDER_SHARE_PCT))
    except (TypeError, ValueError):
        share = DEFAULT_PRO_ORDER_SHARE_PCT
    share = min(max(share, 0.0), 100.0)
    tiers = normalize_pro_fee_tiers(settings.get("pro_fee_tiers"))
    return enabled, share, tiers


def pro_order_fee(
    order_value_toman: float,
    tiers: Sequence[Mapping[str, Any]] | None = None,
) -> float:
    """Full Snapp Pro fee (toman) for an order whose value is ``order_value_toman``."""
    normalized = normalize_pro_fee_tiers(tiers)
    value = max(0.0, float(order_value_toman))
    for tier in normalized:
        max_t = tier["max_toman"]
        if max_t is None or value < float(max_t):
            return float(tier["fee_toman"])
    return float(normalized[-1]["fee_toman"])


def pro_fee_for_order(
    order_value: float,
    settings: Mapping[str, Any],
    currency: Currency | None = None,
    *,
    share_pct: float | None = None,
) -> tuple[float, float]:
    """Return ``(expected_fee, full_fee)`` in the calculation currency.

    ``expected_fee`` applies the configured share of Pro orders; ``full_fee`` is
    the worst case where every order is a Pro order (share = 100%).
    """
    enabled, configured_share, tiers = pro_fee_config(settings)
    if not enabled:
        return 0.0, 0.0
    cur: Currency = currency or settings.get("default_currency", "toman")  # type: ignore[assignment]
    share = configured_share if share_pct is None else min(max(float(share_pct), 0.0), 100.0)
    full_toman = pro_order_fee(to_toman(order_value, cur), tiers)
    full_fee = _from_toman(full_toman, cur)
    return _from_toman(full_toman * share / 100.0, cur), full_fee


@dataclass(frozen=True)
class PriceBreakdown:
    """Full breakdown of a single product price calculation."""

    currency: Currency
    # --- purchase side -----------------------------------------------------
    base_price: float  # manufacturer list price
    partner_discount_pct: float
    partner_discount_amount: float
    effective_base: float  # your buy price (list price after discount)
    profit_pct: float  # target profit, relative to buy price
    target_net: float  # buy price + target profit
    # --- platform side (all computed on the selling price) -----------------
    sell_price: float  # price to list on the platform
    platform_fee_pct: float
    platform_fee: float  # commission amount
    infra_fee_pct: float
    infra_fee: float
    vat_pct: float
    vat_amount: float  # VAT on commission (+ infra if enabled)
    shipping_pct: float
    shipping: float
    shipping_badge: str  # "حداقل" | "حداکثر" | e.g. "۷٪"
    # --- result ------------------------------------------------------------
    net_received: float  # what the platform pays out after all deductions
    profit: float  # actual profit = net_received - effective_base
    actual_profit_pct: float  # actual profit relative to buy price
    # --- own website -------------------------------------------------------
    site_markup_pct: float
    site_price: float
    margin_pct: float = 0.0  # actual profit relative to selling price
    # --- Snapp Pro order fee (Snappshop only) ------------------------------
    pro_fee: float = 0.0  # expected fee (tier fee × Pro order share %)
    pro_fee_full: float = 0.0  # worst case (tier fee at 100% Pro orders)
    pro_order_share_pct: float = 0.0  # configured share of Pro orders

    @property
    def total_cost(self) -> float:
        """Backward-compatible alias: the price to list on the platform."""
        return self.sell_price

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def to_toman(amount: float, currency: Currency) -> float:
    """Convert an amount to toman."""
    if currency == "toman":
        return amount
    return amount / RIAL_PER_TOMAN


def to_rial(amount: float, currency: Currency) -> float:
    """Convert an amount to rial."""
    if currency == "rial":
        return amount
    return amount * RIAL_PER_TOMAN


def convert_amount(amount: float, from_currency: Currency, to_currency: Currency) -> float:
    """Convert between rial and toman."""
    if from_currency == to_currency:
        return amount
    if from_currency == "toman" and to_currency == "rial":
        return amount * RIAL_PER_TOMAN
    return amount / RIAL_PER_TOMAN


def format_amount(amount: float, currency: Currency, *, decimals: int = 0) -> str:
    """
    Format an amount with thousand separators and Persian currency label.

    Example: ``5,829,300 ریال`` / ``582,930 تومان``
    """
    rounded = round(amount, decimals)
    if decimals == 0:
        formatted = f"{int(rounded):,}"
    else:
        formatted = f"{rounded:,.{decimals}f}"
    label = "ریال" if currency == "rial" else "تومان"
    return f"{formatted} {label}"


def format_dual(amount: float, currency: Currency, *, decimals: int = 0) -> str:
    """Show the same amount in both rials and tomans."""
    rial_value = to_rial(amount, currency)
    toman_value = to_toman(amount, currency)
    return (
        f"{format_amount(rial_value, 'rial', decimals=decimals)} / "
        f"{format_amount(toman_value, 'toman', decimals=decimals)}"
    )


def _from_toman(amount_toman: float, currency: Currency) -> float:
    return amount_toman if currency == "toman" else amount_toman * RIAL_PER_TOMAN


def _shipping_bounds(settings: Mapping[str, Any], currency: Currency) -> tuple[float, float]:
    """Return (floor, ceiling) in the calculation currency."""
    floor_toman = float(settings.get("shipping_floor_toman", 30000))
    ceiling_toman = float(settings.get("shipping_ceiling_toman", 190000))
    return _from_toman(floor_toman, currency), _from_toman(ceiling_toman, currency)


def _pct_label(pct: float) -> str:
    """Human-readable percent label, preferring Persian digits for whole numbers."""
    if abs(pct - round(pct)) < 1e-9:
        western = str(int(round(pct)))
    else:
        western = f"{pct:g}"
    persian_digits = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
    return western.translate(persian_digits) + "٪"


def solve_sell_price(
    target_net: float,
    k: float,
    shipping_rate: float,
    floor: float,
    ceiling: float,
) -> float:
    """
    Smallest selling price whose net (after fees and shipping) equals ``target_net``.

    ``k`` is the net factor after commission, infra fee and VAT (see module doc).
    """
    if k <= 0:
        raise ValueError("مجموع کسورات پلتفرم نباید ۱۰۰٪ یا بیشتر باشد.")

    if shipping_rate <= 0:
        # Shipping never grows with price: it is always the floor.
        return (target_net + floor) / k

    # Case 1: shipping sits on the floor.
    p_floor = (target_net + floor) / k
    if p_floor <= floor / shipping_rate:
        return p_floor

    # Case 2: shipping is the plain percentage.
    if k - shipping_rate > 0:
        p_pct = target_net / (k - shipping_rate)
        if p_pct <= ceiling / shipping_rate:
            return p_pct

    # Case 3: shipping sits on the ceiling.
    return (target_net + ceiling) / k


def _round_up(value: float, step: float) -> float:
    if step <= 0:
        return value
    # round() guards against float noise such as 611000.0000000001
    return math.ceil(round(value / step, 9)) * step


def calculate_price(
    base_price: float,
    settings: Mapping[str, Any],
    currency: Currency | None = None,
    *,
    fixed_sell_price: float | None = None,
    basis: Literal["markup", "margin"] = "markup",
) -> PriceBreakdown:
    """
    Calculate the selling price and full breakdown for a product.

    If ``fixed_sell_price`` is given, nothing is solved: the breakdown (fees,
    shipping, net, actual profit) is computed AT that selling price.
    ``basis="markup"`` targets profit as % of buy price; ``basis="margin"`` targets
    profit as % of selling price.

    Parameters
    ----------
    base_price:
        Manufacturer list price in ``currency`` units.
    settings:
        Platform profile dict (percentages, shipping floor/ceiling and rounding
        step in toman).
    currency:
        Input/output currency. Defaults to ``settings['default_currency']``.
    """
    if base_price < 0:
        raise ValueError("قیمت پایه نمی‌تواند منفی باشد.")

    cur: Currency = currency or settings.get("default_currency", "toman")  # type: ignore[assignment]
    if cur not in ("rial", "toman"):
        raise ValueError(f"واحد پول نامعتبر: {cur}")

    partner_discount_pct = float(settings.get("partner_discount_pct", 0))
    platform_fee_pct = float(settings.get("platform_fee_pct", 9))
    infra_fee_pct = float(settings.get("infra_fee_pct", 0.6))
    vat_pct = float(settings.get("vat_pct", 10))
    vat_on_infra = bool(settings.get("vat_on_infra", True))
    profit_pct = float(settings.get("profit_pct", 10))
    shipping_pct = float(settings.get("shipping_pct", 7))
    site_markup_pct = float(settings.get("site_markup_pct", 10))
    rounding_toman = float(settings.get("rounding_toman", 1000))

    fee_rate = platform_fee_pct / 100.0
    infra_rate = infra_fee_pct / 100.0
    vat_rate = vat_pct / 100.0
    ship_rate = shipping_pct / 100.0

    partner_discount_amount = base_price * (partner_discount_pct / 100.0)
    effective_base = base_price - partner_discount_amount
    target_net = effective_base * (1.0 + profit_pct / 100.0)

    floor, ceiling = _shipping_bounds(settings, cur)
    k = 1.0 - fee_rate * (1.0 + vat_rate) - infra_rate * (1.0 + (vat_rate if vat_on_infra else 0.0))
    grid_cur = _from_toman(rounding_toman, cur)
    pro_enabled, pro_share_pct, pro_tiers = pro_fee_config(settings)

    def _solve_with_fee(fee_cur: float) -> float:
        if basis == "margin":
            # net = p*k - shipping(p) - fee and profit = m*p
            # => p*(k - m) - shipping(p) = buy + fee
            raw = solve_sell_price(
                effective_base + fee_cur, k - profit_pct / 100.0, ship_rate, floor, ceiling
            )
        else:
            raw = solve_sell_price(target_net + fee_cur, k, ship_rate, floor, ceiling)
        return _round_up(raw, grid_cur)

    if fixed_sell_price is None:
        if pro_enabled and pro_share_pct > 0:
            # The Pro fee is a step function of the final order value, so try
            # each tier fee and keep prices whose tier matches that fee.
            candidates: list[float] = []
            for full_fee_toman in sorted({float(tier["fee_toman"]) for tier in pro_tiers}):
                fee_cur = _from_toman(full_fee_toman * pro_share_pct / 100.0, cur)
                candidate = _solve_with_fee(fee_cur)
                actual_full_toman = pro_order_fee(to_toman(candidate, cur), pro_tiers)
                actual_fee = _from_toman(
                    actual_full_toman * pro_share_pct / 100.0, cur
                )
                if abs(actual_fee - fee_cur) <= max(1e-6, grid_cur * 1e-9):
                    candidates.append(candidate)
            if candidates:
                sell_price = min(candidates)
            else:
                sell_price = _solve_with_fee(0.0)
                for _ in range(len(pro_tiers) + 2):
                    actual_full_toman = pro_order_fee(to_toman(sell_price, cur), pro_tiers)
                    fee_cur = _from_toman(
                        actual_full_toman * pro_share_pct / 100.0, cur
                    )
                    next_price = _solve_with_fee(fee_cur)
                    if abs(next_price - sell_price) < 1e-9:
                        sell_price = next_price
                        break
                    sell_price = next_price
        else:
            sell_price = _solve_with_fee(0.0)
    else:
        sell_price = float(fixed_sell_price)

    if pro_enabled:
        pro_full_toman = pro_order_fee(to_toman(sell_price, cur), pro_tiers)
        pro_fee_full = _from_toman(pro_full_toman, cur)
        pro_fee = _from_toman(pro_full_toman * pro_share_pct / 100.0, cur)
        pro_share_recorded = pro_share_pct
    else:
        pro_fee = 0.0
        pro_fee_full = 0.0
        pro_share_recorded = 0.0

    # Re-derive every deduction from the (rounded) selling price.
    platform_fee = sell_price * fee_rate
    infra_fee = sell_price * infra_rate
    vat_amount = vat_rate * (platform_fee + (infra_fee if vat_on_infra else 0.0))

    raw_shipping = sell_price * ship_rate
    shipping = min(max(raw_shipping, floor), ceiling)
    if raw_shipping < floor:
        shipping_badge = "حداقل"
    elif raw_shipping > ceiling:
        shipping_badge = "حداکثر"
    else:
        shipping_badge = _pct_label(shipping_pct)

    net_received = sell_price - platform_fee - infra_fee - vat_amount - shipping - pro_fee
    profit = net_received - effective_base
    actual_profit_pct = (profit / effective_base * 100.0) if effective_base > 0 else 0.0
    margin_pct = (profit / sell_price * 100.0) if sell_price > 0 else 0.0
    if basis == "margin":
        target_net = effective_base + sell_price * profit_pct / 100.0

    site_price = effective_base * (1.0 + site_markup_pct / 100.0)

    return PriceBreakdown(
        currency=cur,
        base_price=base_price,
        partner_discount_pct=partner_discount_pct,
        partner_discount_amount=partner_discount_amount,
        effective_base=effective_base,
        profit_pct=profit_pct,
        target_net=target_net,
        sell_price=sell_price,
        platform_fee_pct=platform_fee_pct,
        platform_fee=platform_fee,
        infra_fee_pct=infra_fee_pct,
        infra_fee=infra_fee,
        vat_pct=vat_pct,
        vat_amount=vat_amount,
        shipping_pct=shipping_pct,
        shipping=shipping,
        shipping_badge=shipping_badge,
        net_received=net_received,
        profit=profit,
        actual_profit_pct=actual_profit_pct,
        site_markup_pct=site_markup_pct,
        site_price=site_price,
        margin_pct=margin_pct,
        pro_fee=pro_fee,
        pro_fee_full=pro_fee_full,
        pro_order_share_pct=pro_share_recorded,
    )


@dataclass(frozen=True)
class BundleBreakdown:
    """Selling ``quantity`` units together in ONE order (shipping is paid once)."""

    quantity: int
    single: PriceBreakdown  # one unit sold alone
    bundle: PriceBreakdown  # the whole bundle priced as a single order
    unit_price_in_bundle: float  # bundle price / quantity
    saving_pct: float  # price drop per unit vs selling alone (can be ~0 or negative)
    min_qty_for_max_shipping: int  # units needed in one order to hit the shipping ceiling
    basis: Literal["markup", "margin"] = "markup"

    @property
    def bundle_price(self) -> float:
        return self.bundle.sell_price

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def calculate_bundle(
    base_price: float,
    settings: Mapping[str, Any],
    quantity: int | None = None,
    currency: Currency | None = None,
    *,
    basis: Literal["markup", "margin"] = "markup",
) -> BundleBreakdown:
    """
    Price a bundle of ``quantity`` identical units sold as one order.

    Everything is linear in the list price, so the bundle is priced exactly like
    one product whose list price is ``base_price * quantity``: the target profit
    scales with quantity, but shipping (floor/percent/ceiling) applies once to
    the whole order. This mirrors columns M-Q of the Excel sheet.

    ``basis`` selects the profit target: ``"markup"`` (profit % of buy price) or
    ``"margin"`` (profit % of selling price). Both the single and bundle prices
    use the same basis so ``saving_pct`` compares like with like.
    """
    if basis not in ("markup", "margin"):
        raise ValueError("مبنای سود باید markup یا margin باشد.")
    qty = int(quantity if quantity is not None else settings.get("bundle_quantity", 3))
    if qty < 1:
        raise ValueError("تعداد در باندل باید حداقل ۱ باشد.")

    cur: Currency = currency or settings.get("default_currency", "toman")  # type: ignore[assignment]
    single = calculate_price(base_price, settings, currency=cur, basis=basis)
    bundle = calculate_price(base_price * qty, settings, currency=cur, basis=basis)

    unit_price = bundle.sell_price / qty
    saving_pct = (1.0 - unit_price / single.sell_price) * 100.0 if single.sell_price > 0 else 0.0

    ship_rate = float(settings.get("shipping_pct", 7)) / 100.0
    _, ceiling = _shipping_bounds(settings, cur)
    if ship_rate > 0 and single.sell_price > 0:
        min_qty = math.ceil(round(ceiling / ship_rate / single.sell_price, 9))
    else:
        min_qty = 0

    return BundleBreakdown(
        quantity=qty,
        single=single,
        bundle=bundle,
        unit_price_in_bundle=unit_price,
        saving_pct=saving_pct,
        min_qty_for_max_shipping=min_qty,
        basis=basis,
    )


def _round_down(value: float, step: float) -> float:
    if step <= 0:
        return value
    return math.floor(round(value / step, 9)) * step


@dataclass(frozen=True)
class CompetitiveQuote:
    """Recommended selling price given the lowest competitor price and a profit floor."""

    status: Literal["follow", "floor", "no_competitor"]
    # follow         -> price just below the competitor (>= floor)
    # floor          -> competitor is below your floor: stay at floor, don't chase
    # no_competitor  -> no competitor price given: use the target-profit price
    competitor_price: float | None
    step: float
    floor_profit_pct: float
    floor: PriceBreakdown  # price at the minimum acceptable profit
    target: PriceBreakdown  # price at the target profit (settings.profit_pct)
    recommended: PriceBreakdown
    basis: Literal["markup", "margin"] = "markup"

    @property
    def recommended_price(self) -> float:
        return self.recommended.sell_price

    @property
    def gap_to_competitor(self) -> float | None:
        """Recommended minus competitor (negative = cheaper than the competitor)."""
        if self.competitor_price is None:
            return None
        return self.recommended.sell_price - self.competitor_price


def calculate_competitive_price(
    base_price: float,
    settings: Mapping[str, Any],
    competitor_price: float | None = None,
    *,
    floor_profit_pct: float | None = None,
    step: float | None = None,
    currency: Currency | None = None,
    basis: Literal["markup", "margin"] = "markup",
) -> CompetitiveQuote:
    """
    Price just below the competitor, but never below the profit floor.

    ``floor_profit_pct`` (default ``settings['floor_profit_pct']``) is the lowest
    profit you accept. Its meaning follows ``basis``: ``"markup"`` = % of the buy
    price, ``"margin"`` = % of the selling price. The floor and target prices are
    both computed with the same basis, so the comparison is apples-to-apples.
    ``step`` (default ``settings['floor_profit_pct']``) is how far below the
    competitor to sit. The competitor target is rounded DOWN to the platform's
    price grid (``rounding_toman``).
    """
    if basis not in ("markup", "margin"):
        raise ValueError("مبنای سود باید markup یا margin باشد.")
    cur: Currency = currency or settings.get("default_currency", "toman")  # type: ignore[assignment]
    floor_pct = float(floor_profit_pct if floor_profit_pct is not None else settings.get("floor_profit_pct", 3))
    if floor_pct < 0:
        raise ValueError("کف سود نمی‌تواند منفی باشد.")
    step_cur = float(step) if step is not None else _from_toman(float(settings.get("competitor_step_toman", 1000)), cur)
    grid = _from_toman(float(settings.get("rounding_toman", 1000)), cur)

    target = calculate_price(base_price, settings, currency=cur, basis=basis)
    floor_bd = calculate_price(base_price, {**settings, "profit_pct": floor_pct}, currency=cur, basis=basis)

    if competitor_price is None or competitor_price <= 0:
        return CompetitiveQuote("no_competitor", None, step_cur, floor_pct, floor_bd, target, target, basis)

    competitor_target = _round_down(competitor_price - step_cur, grid)
    if competitor_target >= floor_bd.sell_price:
        rec = calculate_price(base_price, settings, currency=cur, fixed_sell_price=competitor_target, basis=basis)
        status = "follow"
    else:
        rec = floor_bd
        status = "floor"
    return CompetitiveQuote(status, float(competitor_price), step_cur, floor_pct, floor_bd, target, rec, basis)


def list_price_for_discount(
    final_price: float,
    discount_pct: float,
    settings: Mapping[str, Any],
    currency: Currency | None = None,
) -> tuple[float, float]:
    """
    Price to type in the panel when a seller discount is applied.

    Snappshop computes commission and shipping on the price AFTER the seller
    discount. Given the wanted customer price ``final_price`` and a discount
    percent, return ``(list_price, final_after_discount)`` where ``list_price`` is
    the smallest multiple of the rounding grid whose discounted price is at least
    ``final_price``.
    """
    if not 0 <= discount_pct < 100:
        raise ValueError("درصد تخفیف باید بین ۰ و ۱۰۰ باشد.")
    cur: Currency = currency or settings.get("default_currency", "toman")  # type: ignore[assignment]
    grid = _from_toman(float(settings.get("rounding_toman", 1000)), cur)
    keep = 1.0 - discount_pct / 100.0
    list_price = _round_up(final_price / keep, grid)
    return list_price, list_price * keep


ProfitStatus = Literal["loss", "breakeven", "below_floor", "ok"]


def profit_pct_for_basis(result: PriceBreakdown, basis: str = "markup") -> float:
    """The profit percent to compare with the floor for the chosen basis."""
    return result.margin_pct if basis == "margin" else result.actual_profit_pct


def profit_status(
    profit: float,
    profit_pct: float,
    *,
    breakeven_band_pct: float = 1.0,
    floor_pct: float | None = None,
) -> ProfitStatus:
    """
    Classify a result:

    * ``loss``        - profit below zero
    * ``breakeven``   - profit is >= 0 but below ``breakeven_band_pct`` of the buy price
    * ``below_floor`` - above break-even but below your profit floor (``floor_pct``)
    * ``ok``          - otherwise
    """
    if profit < 0:
        return "loss"
    if profit_pct < breakeven_band_pct:
        return "breakeven"
    if floor_pct is not None and profit_pct < floor_pct:
        return "below_floor"
    return "ok"


def min_profitable_quantity(
    base_price: float,
    settings: Mapping[str, Any],
    unit_price: float,
    currency: Currency | None = None,
    *,
    max_qty: int = 200,
) -> int | None:
    """Smallest order quantity (1..max_qty) that makes a profit at ``unit_price`` per unit."""
    for q in range(1, max_qty + 1):
        r = calculate_price(base_price * q, settings, currency=currency, fixed_sell_price=unit_price * q)
        if r.profit >= 0:
            return q
    return None

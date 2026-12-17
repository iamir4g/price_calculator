"""
Price Calculator — Streamlit UI (RTL / Persian).

Run locally:
    streamlit run app.py
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from services.batch import (
    parse_number,
    parse_quantities,
    detect_base_price_column,
    process_dataframe,
    read_upload,
    to_xlsx_bytes,
)
from services.catalog import (
    best_site_price,
    channel_settings,
    load_category_names,
    load_category_rates,
    save_category_rates,
    site_quotes,
    snappshop_quote,
)
from services.channels import ChannelConfig, ChannelsStore, PaymentMethodConfig
from services.calculator import (
    PriceBreakdown,
    Currency,
    calculate_bundle,
    calculate_competitive_price,
    calculate_price,
    convert_amount,
    format_amount,
    list_price_for_discount,
    min_profitable_quantity,
    profit_pct_for_basis,
    profit_status,
)
from services.monthly import (
    METRIC_LABELS,
    PRODUCT_LABELS,
    MonthReport,
    build_month_report,
    compare_daily,
    compare_metrics,
    compare_products,
    monthly_to_xlsx,
    parse_order_file,
    order_history,
)
from services.pricelist import parse_pricelist
from services.products import Product, ProductsStore
from services.report import (
    BuyPriceStore,
    PRODUCT_COLUMNS,
    ORDER_COLUMNS,
    add_profit,
    analysis_to_xlsx,
    compare_with_settings,
    parse_settlement_report,
)
from services.settings import SettingsStore
from services.shops import ShopsStore
from services.site_pricing import evaluate_method

st.set_page_config(
    page_title="ماشین‌حساب قیمت محصول",
    page_icon="💰",
    layout="wide",
    initial_sidebar_state="expanded",
)

RTL_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;500;600;700&display=swap');

html, body, [class*="css"], .stApp, .stMarkdown, .stText, .stButton,
.stSelectbox, .stNumberInput, .stTextInput, .stRadio, .stTabs, label,
div[data-testid="stMetricValue"], div[data-testid="stMetricLabel"] {
    font-family: "Vazirmatn", Tahoma, sans-serif !important;
}

.stApp {
    direction: rtl;
    text-align: right;
}

[data-testid="stSidebar"] {
    direction: rtl;
    text-align: right;
}

h1, h2, h3, h4 {
    text-align: right !important;
}

div[data-testid="stMetric"] {
    background: linear-gradient(145deg, #f8fafc 0%, #eef2ff 100%);
    border: 1px solid #e2e8f0;
    border-radius: 14px;
    padding: 1rem 1.1rem;
}

.breakdown-card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 16px;
    padding: 1.1rem 1.25rem;
    margin-bottom: 0.75rem;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}

.breakdown-card .label {
    color: #64748b;
    font-size: 0.9rem;
    margin-bottom: 0.25rem;
}

.breakdown-card .value {
    color: #0f172a;
    font-size: 1.15rem;
    font-weight: 600;
}

.breakdown-card .value.money {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: flex-start;
    gap: 0.15rem 1rem;
}

.money-main { unicode-bidi: isolate; }

.money-sub {
    unicode-bidi: isolate;
    font-size: 0.85rem;
    font-weight: 500;
    color: #64748b;
    padding-right: 1rem;
    border-right: 1px solid #cbd5e1;
}

.breakdown-card.highlight .money-sub {
    color: #99f6e4;
    border-right-color: rgba(255, 255, 255, 0.35);
}

.breakdown-card.highlight {
    background: linear-gradient(135deg, #0f766e 0%, #115e59 100%);
    border: none;
    color: #fff;
}

.breakdown-card.highlight .label { color: #ccfbf1; }
.breakdown-card.highlight .value { color: #ffffff; }

.badge {
    display: inline-block;
    background: #fef3c7;
    color: #92400e;
    font-size: 0.78rem;
    font-weight: 600;
    padding: 0.15rem 0.55rem;
    border-radius: 999px;
    margin-inline-start: 0.4rem;
}

.badge.floor { background: #dbeafe; color: #1e40af; }
.badge.ceiling { background: #fee2e2; color: #991b1b; }
.badge.pct { background: #d1fae5; color: #065f46; }

.hero-sub {
    color: #64748b;
    margin-top: -0.5rem;
    margin-bottom: 1.5rem;
}

.muted-note {
    color: #94a3b8;
    font-size: 0.78rem;
    margin: -0.4rem 0 0.8rem 0.2rem;
}
</style>
"""


def inject_rtl() -> None:
    st.markdown(RTL_CSS, unsafe_allow_html=True)
    st.markdown(
        """
        <script>
        const doc = window.parent.document;
        doc.documentElement.setAttribute('dir', 'rtl');
        doc.documentElement.setAttribute('lang', 'fa');
        doc.body.setAttribute('dir', 'rtl');
        </script>
        """,
        unsafe_allow_html=True,
    )


def get_store(shops_store: ShopsStore) -> SettingsStore:
    """Load platform settings for the active shop (each shop has its own file)."""
    shop = shops_store.get_active_shop()
    if shop is None:
        raise ValueError("هیچ فروشگاهی تعریف نشده است.")
    data_dir = shops_store.ensure_shop_files(shop.id)
    cache_key = f"settings_store::{shop.id}"
    if cache_key not in st.session_state:
        st.session_state[cache_key] = SettingsStore(data_dir / "platforms.json")
    return st.session_state[cache_key]


def get_shops_store() -> ShopsStore:
    if "shops_store" not in st.session_state:
        st.session_state.shops_store = ShopsStore()
    return st.session_state.shops_store


def platform_options(store: SettingsStore) -> dict[str, str]:
    """Map display name -> id (unique names assumed; fall back to id in label)."""
    options: dict[str, str] = {}
    for p in store.list_platforms():
        label = p["name"]
        if label in options:
            label = f"{p['name']} ({p['id']})"
        options[label] = p["id"]
    return options


def _format_money_input(key: str) -> None:
    """on_change callback: rewrite the text field with thousand separators."""
    try:
        value = parse_number(st.session_state.get(key, ""))
    except ValueError:
        return  # leave invalid text as typed; the tab shows an error
    st.session_state[key] = f"{value:,.0f}" if float(value).is_integer() else f"{value:,}"


def render_amount_card(
    label: str,
    amount: float,
    currency: Currency,
    *,
    badge: str | None = None,
    highlight: bool = False,
) -> None:
    badge_html = ""
    if badge:
        css = "pct"
        if badge == "حداقل":
            css = "floor"
        elif badge == "حداکثر":
            css = "ceiling"
        badge_html = f'<span class="badge {css}">{badge}</span>'

    cls = "breakdown-card highlight" if highlight else "breakdown-card"
    other: Currency = "rial" if currency == "toman" else "toman"
    main_txt = format_amount(amount, currency)
    sub_txt = format_amount(convert_amount(amount, currency, other), other)
    st.markdown(
        f"""
        <div class="{cls}">
            <div class="label">{label}{badge_html}</div>
            <div class="value money">
                <span class="money-main" dir="rtl">{main_txt}</span>
                <span class="money-sub" dir="rtl">{sub_txt}</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_text_card(label: str, text: str, *, highlight: bool = False) -> None:
    cls = "breakdown-card highlight" if highlight else "breakdown-card"
    st.markdown(
        f"""
        <div class="{cls}">
            <div class="label">{label}</div>
            <div class="value">{text}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _basis_note(markup: PriceBreakdown, margin: PriceBreakdown, currency: Currency) -> str:
    cost = format_amount(markup.effective_base, currency)
    return (
        f"خرج در رفته: {cost} · "
        f"مارک‌آپ: سود {format_amount(markup.profit, currency)} · {markup.actual_profit_pct:.1f}٪ · "
        f"مارجین: سود {format_amount(margin.profit, currency)} · {margin.margin_pct:.1f}٪"
    )


def render_muted_note(text: str) -> None:
    """Render a small, muted note below cards."""
    st.markdown(
        f'<div class="muted-note">{text}</div>',
        unsafe_allow_html=True,
    )


def _basis_share_label(basis: str) -> str:
    return "از قیمت فروش" if basis == "margin" else "از قیمت خرید"


def _basis_option_label(basis: str) -> str:
    return "مارجین (٪ فروش)" if basis == "margin" else "مارک‌آپ (٪ خرید)"


_PRO_TIER_MAX_COL = "سقف مبلغ سفارش (تومان)"
_PRO_TIER_FEE_COL = "هزینه هر سفارش پرو (تومان)"


def _pro_tiers_editor_frame(tiers: Any) -> pd.DataFrame:
    rows = []
    for tier in tiers or []:
        max_t = tier.get("max_toman")
        rows.append(
            {
                _PRO_TIER_MAX_COL: None if max_t is None else float(max_t),
                _PRO_TIER_FEE_COL: float(tier.get("fee_toman", 0.0)),
            }
        )
    return pd.DataFrame(rows, columns=[_PRO_TIER_MAX_COL, _PRO_TIER_FEE_COL])


def _parse_pro_tiers_editor(frame: pd.DataFrame) -> list[dict[str, float | None]]:
    tiers: list[dict[str, float | None]] = []
    for _, row in frame.iterrows():
        fee_value = row.get(_PRO_TIER_FEE_COL)
        if pd.isna(fee_value):
            continue
        max_value = row.get(_PRO_TIER_MAX_COL)
        tiers.append(
            {
                "max_toman": None if pd.isna(max_value) else float(max_value),
                "fee_toman": float(fee_value),
            }
        )
    return tiers


def _pro_tiers_editor(prefix: str, tiers: Any) -> pd.DataFrame:
    st.caption(
        "ردیف آخر را بدون سقف (خالی) بگذارید تا سفارش‌های بزرگ‌تر از آخرین مرز هم پوشش داده شوند."
    )
    return st.data_editor(
        _pro_tiers_editor_frame(tiers),
        hide_index=True,
        use_container_width=True,
        num_rows="fixed",
        column_config={
            _PRO_TIER_MAX_COL: st.column_config.NumberColumn(
                "سقف مبلغ سفارش (تومان)",
                min_value=0.0,
                step=10_000.0,
                format="%.0f",
                help="خالی = بدون سقف (ردیف آخر)",
            ),
            _PRO_TIER_FEE_COL: st.column_config.NumberColumn(
                "هزینه هر سفارش پرو (تومان)",
                min_value=0.0,
                step=500.0,
                format="%.0f",
            ),
        },
        key=f"pro_tiers_editor_{prefix}",
    )


def _pro_fee_summary(settings: dict[str, Any]) -> str:
    """Short Persian summary of the Snapp Pro fee settings for detail expanders."""
    if not settings.get("pro_fee_enabled"):
        return "غیرفعال"
    tiers = settings.get("pro_fee_tiers") or []
    parts = []
    for tier in tiers:
        max_t = tier.get("max_toman")
        fee = float(tier.get("fee_toman", 0.0))
        label = "به بالا" if max_t is None else f"تا {float(max_t):,.0f}"
        parts.append(f"{label}: {fee:,.0f}")
    share = float(settings.get("pro_order_share_pct", 0.0))
    return f"فعال · سهم سفارش‌های پرو {share:g}٪ · " + " | ".join(parts)


def tab_calculator(store: SettingsStore) -> None:
    platforms = platform_options(store)
    if not platforms:
        st.warning("هیچ پلتفرمی تعریف نشده است. از تب تنظیمات یک پلتفرم بسازید.")
        return

    active = store.get_active_platform()
    default_label = next(
        (name for name, pid in platforms.items() if active and pid == active["id"]),
        next(iter(platforms)),
    )

    col_a, col_b = st.columns([2, 1])
    with col_a:
        selected_label = st.selectbox(
            "پلتفرم فعال",
            options=list(platforms.keys()),
            index=list(platforms.keys()).index(default_label),
            key="calc_platform",
        )
    platform_id = platforms[selected_label]
    if active is None or platform_id != active["id"]:
        store.set_active_platform(platform_id)
        active = store.get_platform(platform_id)

    assert active is not None

    with col_b:
        currency_label = st.radio(
            "واحد پول ورودی",
            options=["تومان", "ریال"],
            horizontal=True,
            index=0 if active.get("default_currency", "toman") == "toman" else 1,
            key="calc_currency",
        )
    currency: Currency = "toman" if currency_label == "تومان" else "rial"

    input_mode = st.radio(
        "ورودی قیمت",
        options=["قیمت لیست تولیدکننده", "قیمت خرید واقعی"],
        horizontal=True,
        key="calc_input_mode",
        help="اگر قیمت خرید واقعی‌ات را می‌دانی، همان را وارد کن؛ در این حالت تخفیف خرید اعمال نمی‌شود.",
    )
    buy_mode = input_mode == "قیمت خرید واقعی"
    # In buy-price mode no partner discount is applied on top of the entered price.
    calc_settings = {**active, "partner_discount_pct": 0.0} if buy_mode else active

    raw_price = st.text_input(
        f"{input_mode} ({currency_label})",
        key="calc_base_price_text",
        placeholder="مثلاً 1,020,000",
        on_change=_format_money_input,
        args=("calc_base_price_text",),
    )

    if not raw_price.strip():
        st.info("قیمت را وارد کنید تا محاسبه به‌صورت لحظه‌ای نمایش داده شود.")
        return
    try:
        base_price = parse_number(raw_price)
    except ValueError:
        st.error("قیمت نامعتبر است. فقط عدد وارد کنید (جداکننده هزارگان مجاز است).")
        return
    if base_price <= 0:
        st.info("قیمت باید بیشتر از صفر باشد.")
        return

    try:
        result = calculate_price(base_price, calc_settings, currency=currency)
        margin_result = calculate_price(base_price, calc_settings, currency=currency, basis="margin")
    except ValueError as exc:
        st.error(str(exc))
        return

    st.subheader("تفکیک هزینه")
    left, right = st.columns(2)

    with left:
        if not buy_mode:
            render_amount_card("قیمت لیست", result.base_price, currency)
        if not buy_mode and result.partner_discount_pct > 0:
            render_amount_card(
                f"تخفیف خرید ({result.partner_discount_pct:g}٪)",
                result.partner_discount_amount,
                currency,
            )
        render_amount_card("قیمت خرید شما", result.effective_base, currency)
        render_amount_card(
            f"سود هدف ({result.profit_pct:g}٪ از قیمت خرید)",
            result.target_net - result.effective_base,
            currency,
        )
        render_amount_card(
            f"سود خالص واقعی ({result.actual_profit_pct:.1f}٪ از قیمت خرید)",
            result.profit,
            currency,
        )
        render_amount_card(
            "قیمت فروش سایت (بدون کارمزد پلتفرم)",
            result.site_price,
            currency,
        )

    with right:
        render_amount_card(
            "قیمت فروش در پلتفرم (مبنای مارک‌آپ)",
            result.sell_price,
            currency,
            highlight=True,
        )
        render_amount_card(
            "قیمت فروش در پلتفرم (مبنای مارجین)",
            margin_result.sell_price,
            currency,
            highlight=True,
        )
        render_muted_note(_basis_note(result, margin_result, currency))
        render_amount_card(
            f"کمیسیون پلتفرم ({result.platform_fee_pct:g}٪ از قیمت فروش)",
            result.platform_fee,
            currency,
        )
        render_amount_card(
            f"هزینه توسعه زیرساخت ({result.infra_fee_pct:g}٪ از قیمت فروش)",
            result.infra_fee,
            currency,
        )
        render_amount_card(
            f"مالیات ارزش افزوده ({result.vat_pct:g}٪)",
            result.vat_amount,
            currency,
        )
        render_amount_card(
            "هزینه ارسال اکسپرس تهران/کرج",
            result.shipping,
            currency,
            badge=result.shipping_badge,
        )
        if result.pro_fee_full > 0 or result.pro_order_share_pct > 0:
            render_amount_card(
                f"هزینه اسنپ پرو ({result.pro_order_share_pct:g}٪ سفارش‌ها)",
                result.pro_fee,
                currency,
            )
            render_muted_note(
                "بدترین حالت (۱۰۰٪ سفارش‌های پرو): "
                + format_amount(result.pro_fee_full, currency)
            )
        render_amount_card(
            "مبلغ خالص دریافتی از پلتفرم",
            result.net_received,
            currency,
        )

    st.subheader("قیمت‌گذاری رقابتی")
    st.caption(
        "کف سود و قیمت هدف یک‌بار با مبنای مارک‌آپ و یک‌بار با مبنای مارجین حساب می‌شود؛ هر دو کنار هم آمده‌اند."
    )
    cc1, cc2 = st.columns(2)
    with cc1:
        raw_comp = st.text_input(
            f"کمترین قیمت رقیب ({currency_label})",
            key="calc_competitor_text",
            placeholder="اختیاری، مثلاً 580,000",
            on_change=_format_money_input,
            args=("calc_competitor_text",),
        )
    with cc2:
        floor_pct = st.number_input(
            "کف سود (٪ بر اساس مبنای سود)",
            min_value=0.0,
            value=float(active.get("floor_profit_pct", 3.0)),
            step=0.5,
            key=f"calc_floor_pct_{platform_id}",
        )

    competitor = None
    if raw_comp.strip():
        try:
            competitor = parse_number(raw_comp)
        except ValueError:
            st.error("قیمت رقیب نامعتبر است. فقط عدد وارد کنید.")

    quotes: dict[str, Any] = {}
    try:
        for basis in ("markup", "margin"):
            quotes[basis] = calculate_competitive_price(
                base_price,
                calc_settings,
                competitor,
                floor_profit_pct=floor_pct,
                currency=currency,
                basis=basis,  # type: ignore[arg-type]
            )
    except ValueError as exc:
        st.error(str(exc))
        return

    q_cols = st.columns(2)
    for q_col, basis in zip(q_cols, ("markup", "margin")):
        quote = quotes[basis]
        share = _basis_share_label(basis)
        with q_col:
            st.markdown(f"**مبنای {_basis_option_label(basis)}**")
            render_amount_card(
                f"قیمت کف (سود {quote.floor_profit_pct:g}٪ {share})",
                quote.floor.sell_price,
                currency,
            )
            if competitor:
                render_amount_card("قیمت رقیب", competitor, currency)
            render_amount_card(
                "قیمت پیشنهادی",
                quote.recommended_price,
                currency,
                highlight=True,
            )
            render_amount_card(
                f"سود خالص در قیمت پیشنهادی "
                f"({profit_pct_for_basis(quote.recommended, basis):.1f}٪ {share})",
                quote.recommended.profit,
                currency,
            )
            if quote.status == "follow":
                gap = abs(quote.gap_to_competitor or 0)
                st.success(
                    f"قیمت پیشنهادی {format_amount(gap, currency)} زیر رقیب است و از کف سود بالاتر می‌ماند."
                )
                if quote.recommended_price > quote.target.sell_price:
                    st.info("رقیب گران‌تر از قیمت هدف شماست؛ می‌توانید بالاتر از سود هدف هم بفروشید.")
            elif quote.status == "floor":
                gap = quote.gap_to_competitor or 0
                st.warning(
                    f"رقیب زیر کف سود شماست. قیمت کف پیشنهاد می‌شود که {format_amount(gap, currency)} "
                    "گران‌تر از رقیب است؛ دنبال قیمت رقیب نروید (یا کف را آگاهانه پایین بیاورید)."
                )
            else:
                st.caption(
                    "قیمت رقیب را وارد کنید تا قیمت پیشنهادی نسبت به آن محاسبه شود؛ "
                    "بدون آن، قیمت هدف نمایش داده می‌شود."
                )

    st.subheader("سود در تعداد مختلف سفارش")
    st.caption(
        "هزینه ارسال به ازای هر سفارش (کل مبلغ سفارش) گرفته می‌شود، نه هر عدد؛ پس سود یک قیمت ثابت "
        "با تعداد سفارش فرق می‌کند."
    )
    t1, t2 = st.columns(2)
    with t1:
        raw_check = st.text_input(
            f"قیمت فروش هر عدد برای بررسی ({currency_label})",
            key="calc_check_price_text",
            placeholder="خالی = قیمت پیشنهادی",
            on_change=_format_money_input,
            args=("calc_check_price_text",),
        )
    with t2:
        seller_discount_pct = st.number_input(
            "تخفیف فروشنده در پنل (٪)",
            min_value=0.0,
            max_value=99.0,
            value=0.0,
            step=0.5,
            key=f"calc_seller_discount_{platform_id}",
        )

    check_price = quote.recommended_price
    if raw_check.strip():
        try:
            check_price = parse_number(raw_check)
        except ValueError:
            st.error("قیمت بررسی نامعتبر است.")
    if check_price > 0:
        if seller_discount_pct > 0:
            try:
                list_p, final_p = list_price_for_discount(
                    check_price, seller_discount_pct, calc_settings, currency
                )
                d1, d2 = st.columns(2)
                with d1:
                    render_amount_card("قیمت قبل از تخفیف (در پنل بزنید)", list_p, currency)
                with d2:
                    render_amount_card(
                        f"قیمت نهایی مشتری بعد از {seller_discount_pct:g}٪ تخفیف",
                        final_p,
                        currency,
                    )
                st.caption("کمیسیون، مالیات و ارسال روی قیمت نهایی (بعد از تخفیف) حساب می‌شوند؛ جدول زیر هم با همان.")
                check_price = final_p
            except ValueError as exc:
                st.error(str(exc))

        typical = int(calc_settings.get("bundle_quantity", 3))
        quantities = sorted({1, 2, 3, 5, 10, typical})
        rows = []
        for q in quantities:
            r_q = calculate_price(
                base_price * q, calc_settings, currency=currency, fixed_sell_price=check_price * q
            )
            share = r_q.shipping / r_q.sell_price * 100 if r_q.sell_price else 0.0
            rows.append(
                {
                    "تعداد در سفارش": q,
                    "مبلغ سفارش": f"{r_q.sell_price:,.0f}",
                    "هزینه ارسال": f"{r_q.shipping:,.0f}",
                    "سهم ارسال از فروش ٪": f"{share:.1f}",
                    "سود خالص سفارش": f"{r_q.profit:,.0f}",
                    "سود هر عدد": f"{r_q.profit / q:,.0f}",
                    "سود از قیمت خرید ٪": f"{r_q.actual_profit_pct:.1f}",
                    "مارجین از قیمت فروش ٪": f"{r_q.margin_pct:.1f}",
                }
            )
        st.dataframe(rows, use_container_width=True, hide_index=True)
        loss_qty = [r["تعداد در سفارش"] for r in rows if float(r["سود خالص سفارش"].replace(",", "")) < 0]
        if loss_qty:
            st.warning(
                "در این قیمت، سفارش‌های " + "، ".join(str(q) for q in loss_qty) + " عددی زیان‌ده‌اند."
            )

    st.subheader("فروش باندل (چند عدد در یک سفارش)")
    qty = st.number_input(
        "تعداد در باندل",
        min_value=1,
        value=int(active.get("bundle_quantity", 3)),
        step=1,
        key=f"calc_bundle_qty_{platform_id}",
    )
    try:
        buns = {
            basis: calculate_bundle(
                base_price,
                calc_settings,
                int(qty),
                currency=currency,
                basis=basis,  # type: ignore[arg-type]
            )
            for basis in ("markup", "margin")
        }
    except ValueError as exc:
        st.error(str(exc))
        return

    b_cols = st.columns(2)
    for b_col, basis in zip(b_cols, ("markup", "margin")):
        bun = buns[basis]
        share = _basis_share_label(basis)
        with b_col:
            st.markdown(f"**مبنای {_basis_option_label(basis)}**")
            render_amount_card(
                f"مبلغ کل باندل ({bun.quantity} عددی)",
                bun.bundle.sell_price,
                currency,
                highlight=True,
            )
            render_amount_card(
                "قیمت هر عدد در باندل",
                bun.unit_price_in_bundle,
                currency,
            )
            render_text_card(
                "کاهش قیمت هر عدد نسبت به فروش تکی",
                f"{bun.saving_pct:.2f}٪",
            )
            render_amount_card(
                "هزینه ارسال کل باندل (یک‌بار)",
                bun.bundle.shipping,
                currency,
                badge=bun.bundle.shipping_badge,
            )
            render_amount_card(
                f"سود خالص باندل ({profit_pct_for_basis(bun.bundle, basis):.1f}٪ {share})",
                bun.bundle.profit,
                currency,
            )
            if bun.min_qty_for_max_shipping > 0:
                render_text_card(
                    "حداقل تعداد در یک سفارش برای رسیدن به سقف ارسال",
                    f"{bun.min_qty_for_max_shipping} عدد",
                )

    with st.expander("جزئیات تنظیمات پلتفرم فعال"):
        active_basis = str(active.get("profit_basis", "markup"))
        active_share = _basis_share_label(active_basis)
        st.write(
            {
                "پلتفرم": active["name"],
                "کمیسیون": f"{active['platform_fee_pct']}%",
                "هزینه زیرساخت": f"{active.get('infra_fee_pct', 0)}%",
                "مالیات ارزش افزوده": f"{active.get('vat_pct', 0)}%"
                + ("" if active.get("vat_on_infra", True) else " (فقط روی کمیسیون)"),
                "مبنای سود پیش‌فرض": _basis_option_label(active_basis),
                f"سود هدف ({active_share})": f"{active['profit_pct']}%",
                "تخفیف خرید": f"{active['partner_discount_pct']}%",
                "مارک‌آپ سایت": f"{active['site_markup_pct']}%",
                "درصد ارسال": f"{active['shipping_pct']}%",
                "کف ارسال (تومان)": f"{active['shipping_floor_toman']:,.0f}",
                "سقف ارسال (تومان)": f"{active['shipping_ceiling_toman']:,.0f}",
                "گرد کردن قیمت (تومان)": f"{active.get('rounding_toman', 1000):,.0f}",
                "تعداد پیش‌فرض باندل": f"{active.get('bundle_quantity', 3)}",
                f"کف سود ({active_share})": f"{active.get('floor_profit_pct', 3)}%",
                "گام زیر رقیب (تومان)": f"{active.get('competitor_step_toman', 1000):,.0f}",
                "هزینه اسنپ پرو": _pro_fee_summary(active),
            }
        )


def tab_batch(store: SettingsStore) -> None:
    platforms = platform_options(store)
    if not platforms:
        st.warning("هیچ پلتفرمی تعریف نشده است.")
        return

    active = store.get_active_platform()
    default_label = next(
        (name for name, pid in platforms.items() if active and pid == active["id"]),
        next(iter(platforms)),
    )

    c1, c2 = st.columns([2, 1])
    with c1:
        selected_label = st.selectbox(
            "پلتفرم برای پردازش",
            options=list(platforms.keys()),
            index=list(platforms.keys()).index(default_label),
            key="batch_platform",
        )
    platform = store.get_platform(platforms[selected_label])
    assert platform is not None

    with c2:
        currency_label = st.radio(
            "واحد قیمت فایل",
            options=["تومان", "ریال"],
            horizontal=True,
            index=0 if platform.get("default_currency", "toman") == "toman" else 1,
            key="batch_currency",
        )
    currency: Currency = "toman" if currency_label == "تومان" else "rial"

    bq1, bq2 = st.columns(2)
    with bq1:
        bundle_qty = st.number_input(
            "تعداد در باندل",
            min_value=1,
            value=int(platform.get("bundle_quantity", 3)),
            step=1,
            key=f"batch_bundle_qty_{platform['id']}",
        )
    with bq2:
        batch_basis = st.selectbox(
            "مبنای سود محاسبات",
            ["markup", "margin"],
            index=0 if platform.get("profit_basis", "markup") == "markup" else 1,
            format_func=_basis_option_label,
            key=f"batch_basis_{platform['id']}",
            help="روی قیمت تکی، باندل و قیمت‌گذاری رقابتی همین فایل اعمال می‌شود.",
        )

    uploaded = st.file_uploader(
        "آپلود فایل CSV یا Excel",
        type=["csv", "xlsx", "xls"],
        key="batch_upload",
    )

    if not uploaded:
        st.caption("می‌توانید از فایل نمونه `sample_products.csv` در ریشه پروژه استفاده کنید.")
        st.caption(
            "اختیاری: اگر فایل ستونی با نام شامل «کمیسیون» یا «زیرساخت» (به‌صورت درصد، مثلاً 9 یا 0.6) "
            "داشته باشد، برای هر ردیف به‌جای مقدار پیش‌فرض پلتفرم استفاده می‌شود."
        )
        st.caption(
            "اختیاری: ستونی با نام شامل «رقیب» (کمترین قیمت رقیب) ستون‌های قیمت پیشنهادی و وضعیت رقابت را اضافه می‌کند. "
            "ستونی با نام «کف حاشیه» (درصد) کف سود را برای همان ردیف عوض می‌کند."
        )
        return

    try:
        df = read_upload(uploaded.getvalue(), uploaded.name)
    except Exception as exc:  # noqa: BLE001
        st.error(f"خواندن فایل ناموفق بود: {exc}")
        return

    st.write("پیش‌نمایش داده ورودی:")
    st.dataframe(df.head(20), use_container_width=True)

    detected = detect_base_price_column(list(df.columns.astype(str)))
    col_options = list(df.columns.astype(str))
    default_idx = col_options.index(detected) if detected in col_options else 0

    base_col = st.selectbox(
        "ستون قیمت لیست (پایه)",
        options=col_options,
        index=default_idx,
        key="batch_base_col",
    )

    if st.button("محاسبه و آماده‌سازی خروجی", type="primary", key="batch_run"):
        try:
            out = process_dataframe(
                df,
                platform,
                base_price_column=base_col,
                currency=currency,
                bundle_quantity=int(bundle_qty),
                basis=batch_basis,
            )
            st.session_state.batch_result = out
            st.success("محاسبه با موفقیت انجام شد.")
        except Exception as exc:  # noqa: BLE001
            st.error(str(exc))
            return

    if "batch_result" in st.session_state:
        out_df = st.session_state.batch_result
        st.write("نتیجه:")
        st.dataframe(out_df, use_container_width=True)
        xlsx = to_xlsx_bytes(out_df)
        st.download_button(
            label="دانلود فایل Excel",
            data=xlsx,
            file_name="priced_products.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="batch_download",
        )


def tab_settings(store: SettingsStore, shop_name: str = "") -> None:
    platforms = store.list_platforms()
    names = {p["id"]: p["name"] for p in platforms}

    st.subheader("مدیریت پلتفرم‌ها")
    if shop_name:
        st.caption(
            f"این تنظیمات مخصوص کسب‌وکار «{shop_name}» است و با تغییر کسب‌وکار فعال عوض می‌شود."
        )
    left, right = st.columns([1, 2])

    with left:
        selected_id = st.radio(
            "انتخاب پلتفرم",
            options=list(names.keys()),
            format_func=lambda pid: names[pid],
            key="settings_platform_radio",
        )
        if st.button("کپی پلتفرم", key="dup_platform"):
            try:
                copied = store.duplicate_platform(selected_id)
                st.success(f"کپی ساخته شد: {copied['name']}")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

        if st.button("حذف پلتفرم", key="del_platform"):
            try:
                store.delete_platform(selected_id)
                st.success("پلتفرم حذف شد.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

        st.divider()
        st.markdown("**افزودن پلتفرم جدید**")
        new_name = st.text_input("نام پلتفرم جدید", key="new_platform_name")
        if st.button("افزودن", key="add_platform"):
            if not new_name.strip():
                st.error("نام را وارد کنید.")
            else:
                store.upsert_platform({"name": new_name.strip()})
                st.success("پلتفرم اضافه شد.")
                st.rerun()

    platform = store.get_platform(selected_id)
    if not platform:
        st.warning("پلتفرم یافت نشد.")
        return

    with right:
        st.markdown(f"### ویرایش: {platform['name']}")
        with st.form(f"edit_form_{selected_id}"):
            name = st.text_input("نام", value=platform["name"])
            profit_basis = st.selectbox(
                "مبنای سود پیش‌فرض",
                options=["markup", "margin"],
                index=0 if platform.get("profit_basis", "markup") == "markup" else 1,
                format_func=_basis_option_label,
            )
            c1, c2 = st.columns(2)
            with c1:
                platform_fee_pct = st.number_input(
                    "کمیسیون پلتفرم (٪ از قیمت فروش)",
                    min_value=0.0,
                    value=float(platform["platform_fee_pct"]),
                    step=0.5,
                )
                infra_fee_pct = st.number_input(
                    "هزینه توسعه زیرساخت (٪ از قیمت فروش)",
                    min_value=0.0,
                    value=float(platform.get("infra_fee_pct", 0.0)),
                    step=0.1,
                    format="%.2f",
                )
                vat_pct = st.number_input(
                    "مالیات بر ارزش افزوده (٪ روی کمیسیون)",
                    min_value=0.0,
                    value=float(platform.get("vat_pct", 9.0)),
                    step=0.5,
                )
                vat_on_infra = st.checkbox(
                    "مالیات روی هزینه زیرساخت هم اعمال شود",
                    value=bool(platform.get("vat_on_infra", True)),
                )
                profit_pct = st.number_input(
                    "سود هدف (٪ بر اساس مبنای سود)",
                    min_value=0.0,
                    value=float(platform["profit_pct"]),
                    step=0.5,
                )
                partner_discount_pct = st.number_input(
                    "تخفیف خرید از قیمت لیست (٪)",
                    min_value=0.0,
                    max_value=99.9,
                    value=float(platform["partner_discount_pct"]),
                    step=0.5,
                )
            with c2:
                shipping_pct = st.number_input(
                    "درصد هزینه ارسال (٪ از قیمت فروش)",
                    min_value=0.0,
                    value=float(platform["shipping_pct"]),
                    step=0.5,
                )
                shipping_floor = st.number_input(
                    "کف ارسال (تومان)",
                    min_value=0.0,
                    value=float(platform["shipping_floor_toman"]),
                    step=1000.0,
                    format="%.0f",
                )
                shipping_ceiling = st.number_input(
                    "سقف ارسال (تومان)",
                    min_value=0.0,
                    value=float(platform["shipping_ceiling_toman"]),
                    step=1000.0,
                    format="%.0f",
                )
                rounding_toman = st.number_input(
                    "گرد کردن قیمت فروش رو به بالا (تومان)",
                    min_value=0.0,
                    value=float(platform.get("rounding_toman", 1000)),
                    step=100.0,
                    format="%.0f",
                )
                bundle_quantity = st.number_input(
                    "تعداد پیش‌فرض در باندل",
                    min_value=1,
                    value=int(platform.get("bundle_quantity", 3)),
                    step=1,
                )
                floor_profit_pct = st.number_input(
                    "کف سود در قیمت‌گذاری رقابتی (٪ بر اساس مبنای سود)",
                    min_value=0.0,
                    value=float(platform.get("floor_profit_pct", 3.0)),
                    step=0.5,
                )
                competitor_step = st.number_input(
                    "گام زیر قیمت رقیب (تومان)",
                    min_value=0.0,
                    value=float(platform.get("competitor_step_toman", 1000)),
                    step=100.0,
                    format="%.0f",
                )
                with st.expander(
                    "هزینه سفارش‌های اسنپ پرو (Snapp Pro)",
                    expanded=bool(platform.get("pro_fee_enabled", False)),
                ):
                    st.caption(
                        "این هزینه فقط برای اسنپ‌شاپ است و برای هر سفارش پروی تحویل‌شده یک‌بار، "
                        "بر اساس مبلغ کل همان سفارش، حساب می‌شود."
                    )
                    pro_fee_enabled = st.checkbox(
                        "هزینه سفارش‌های پرو در محاسبه اعمال شود",
                        value=bool(platform.get("pro_fee_enabled", False)),
                    )
                    pro_order_share_pct = st.number_input(
                        "سهم سفارش‌های پرو از کل سفارش‌ها (٪)",
                        min_value=0.0,
                        max_value=100.0,
                        value=float(platform.get("pro_order_share_pct", 30.0)),
                        step=1.0,
                        help="پیش‌فرض ۳۰٪ (میانه بازه ۲۰ تا ۴۰ درصد). بدترین حالت ۱۰۰٪ در کنار نتیجه نمایش داده می‌شود.",
                    )
                    edited_pro_tiers = _pro_tiers_editor(
                        f"platform_{selected_id}",
                        platform.get("pro_fee_tiers") or [],
                    )
                site_markup_pct = st.number_input(
                    "مارک‌آپ قیمت فروش سایت (٪)",
                    min_value=0.0,
                    value=float(platform["site_markup_pct"]),
                    step=0.5,
                )
                default_currency = st.selectbox(
                    "واحد پول پیش‌فرض",
                    options=["toman", "rial"],
                    index=0 if platform.get("default_currency") == "toman" else 1,
                    format_func=lambda x: "تومان" if x == "toman" else "ریال",
                )

            submitted = st.form_submit_button("ذخیره تنظیمات", type="primary")
            if submitted:
                try:
                    store.upsert_platform(
                        {
                            "id": selected_id,
                            "name": name.strip() or platform["name"],
                            "platform_fee_pct": platform_fee_pct,
                            "infra_fee_pct": infra_fee_pct,
                            "vat_pct": vat_pct,
                            "vat_on_infra": vat_on_infra,
                            "profit_pct": profit_pct,
                            "profit_basis": profit_basis,
                            "partner_discount_pct": partner_discount_pct,
                            "site_markup_pct": site_markup_pct,
                            "shipping_pct": shipping_pct,
                            "shipping_floor_toman": shipping_floor,
                            "shipping_ceiling_toman": shipping_ceiling,
                            "rounding_toman": rounding_toman,
                            "bundle_quantity": int(bundle_quantity),
                            "floor_profit_pct": floor_profit_pct,
                            "competitor_step_toman": competitor_step,
                            "pro_fee_enabled": bool(pro_fee_enabled),
                            "pro_order_share_pct": float(pro_order_share_pct),
                            "pro_fee_tiers": _parse_pro_tiers_editor(edited_pro_tiers),
                            "default_currency": default_currency,
                        }
                    )
                    st.success("تنظیمات ذخیره شد.")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))


_PCT_COLS = {"commission_pct", "infra_pct", "deduction_pct", "profit_pct", "shipping_pct"}
_TEXT_COLS = {"title", "category", "order", "order_date", "basis_date"}


def _display_table(df: pd.DataFrame, names: dict[str, str]) -> pd.DataFrame:
    """Format a report table for display: thousand separators, Persian headers."""
    out = pd.DataFrame()
    for key, label in names.items():
        if key not in df.columns:
            continue
        col = df[key]
        if key in _TEXT_COLS:
            out[label] = col.astype(str)
        elif key in _PCT_COLS:
            out[label] = col.map(lambda v: "" if pd.isna(v) else f"{v:.1f}")
        else:
            out[label] = col.map(lambda v: "" if pd.isna(v) else f"{v:,.0f}")
    return out


def tab_report(store: SettingsStore) -> None:
    st.subheader("تحلیل گزارش تسویه اسنپ‌شاپ")
    st.caption(
        "گزارش تسویه (فایل reports-summary...xlsx از پنل فروشنده) را آپلود کنید تا کسورات واقعی هر کالا و "
        "هر سفارش، و با وارد کردن قیمت خرید، سود واقعی را ببینید."
    )
    uploaded = st.file_uploader("آپلود گزارش تسویه (xlsx)", type=["xlsx"], key="report_upload")
    if uploaded is None:
        st.info("هنوز فایلی آپلود نشده است.")
        return

    try:
        report = parse_settlement_report(uploaded.getvalue())
    except Exception as exc:  # noqa: BLE001 - show any parsing problem to the user
        st.error(f"خواندن گزارش ممکن نشد: {exc}")
        return

    tot = report.totals
    deductions = tot["commission"] + tot["infra"] + tot["shipping"]
    st.markdown(f"**دوره:** {report.period}")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("جمع فروش (تومان)", f"{tot['sales']:,.0f}")
    m2.metric(
        "جمع کسورات (تومان)",
        f"{deductions:,.0f}",
        f"{deductions / tot['sales'] * 100:.1f}٪ از فروش" if tot["sales"] else None,
        delta_color="off",
    )
    m3.metric("خالص دریافتی (تومان)", f"{tot['net']:,.0f}")
    m4.metric("سفارش / عدد", f"{tot['orders']:,.0f} / {tot['units']:,.0f}")

    if report.payout_reported is not None:
        diff = report.payout_reported - tot["net"]
        if abs(diff) < 5:
            st.success("محاسبه این تب با «مانده طی دوره» گزارش یکی است.")
        else:
            st.warning(
                f"مانده طی دوره در گزارش {report.payout_reported:,.0f} تومان است و با محاسبه این تب "
                f"{diff:,.0f} تومان اختلاف دارد (احتمالاً موارد دیگری مثل برگشتی یا جریمه)."
            )

    if report.adjustments:
        st.warning(
            "این موارد در گزارش ثبت شده‌اند و در جدول‌های پایین لحاظ نشده‌اند: "
            + "؛ ".join(f"{name} ({rows} ردیف، {amount:,.0f} تومان)" for name, rows, amount in report.adjustments)
        )

    active = store.get_active_platform()
    if active:
        warnings = compare_with_settings(report, active)
        with st.expander(f"مغایرت با تنظیمات «{active['name']}» ({len(warnings)} مورد)", expanded=bool(warnings)):
            if warnings:
                for w in warnings:
                    st.warning(w)
            else:
                st.success("نرخ‌های گزارش با تنظیمات پلتفرم فعال می‌خواند.")

    # ---- buy prices -> real profit ----------------------------------------
    st.subheader("سود واقعی")
    st.caption("قیمت خرید هر عدد را وارد کنید (به‌صورت خودکار برای دفعه بعد قابل ذخیره است).")
    buy_store = BuyPriceStore()
    saved = buy_store.all()
    buy_label = "قیمت خرید هر عدد (تومان)"
    editor_df = pd.DataFrame(
        {
            "کالا": report.products["title"],
            buy_label: report.products["title"].map(saved).astype("float64"),
        }
    )
    edited = st.data_editor(
        editor_df,
        hide_index=True,
        use_container_width=True,
        disabled=["کالا"],
        num_rows="fixed",
        key=f"report_buy_editor_{uploaded.name}_{uploaded.size}",
        column_config={buy_label: st.column_config.NumberColumn(min_value=0, step=1000, format="%d")},
    )
    prices = {
        title: float(value)
        for title, value in zip(edited["کالا"], edited[buy_label])
        if pd.notna(value) and float(value) > 0
    }
    if st.button("ذخیره قیمت‌های خرید", key="report_save_buy"):
        buy_store.update(dict(zip(edited["کالا"], edited[buy_label])))
        st.success("قیمت‌های خرید ذخیره شد.")

    products = add_profit(report.products, prices)
    known = products[products["buy_price"].notna()]
    if not known.empty:
        p1, p2, p3 = st.columns(3)
        profit_total = known["profit"].sum()
        cost_total = known["cost"].sum()
        p1.metric("سود خالص (کالاهای دارای قیمت خرید)", f"{profit_total:,.0f}")
        p2.metric("سود از هزینه خرید", f"{profit_total / cost_total * 100:.1f}٪" if cost_total else "-")
        p3.metric("پوشش فروش", f"{known['sales'].sum() / tot['sales'] * 100:.0f}٪" if tot["sales"] else "-")
        losers = known[known["profit"] < 0]
        if not losers.empty:
            st.error("کالاهای زیان‌ده: " + "؛ ".join(f"{r.title} ({r.profit:,.0f})" for r in losers.itertuples()))

    # ---- tables ---------------------------------------------------------------
    st.subheader("به تفکیک کالا")
    names = dict(PRODUCT_COLUMNS)
    if known.empty:
        for k in ("buy_price", "cost", "profit", "profit_pct"):
            names.pop(k, None)
    st.dataframe(_display_table(products, names), use_container_width=True, hide_index=True)

    with st.expander("به تفکیک سفارش"):
        st.dataframe(_display_table(report.orders, ORDER_COLUMNS), use_container_width=True, hide_index=True)

    st.download_button(
        "دانلود تحلیل (xlsx)",
        data=analysis_to_xlsx(products, report.orders),
        file_name="settlement_analysis.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


_STATUS_LABEL = {
    "loss": "ضرر",
    "breakeven": "سر‌به‌سر",
    "below_floor": "زیر کف سود",
    "ok": "سودده",
}


def _show_status(
    prefix: str,
    status: str,
    profit: float,
    profit_pct: float,
    currency: Currency,
    *,
    share: str = "از قیمت خرید",
) -> None:
    text = f"{prefix}: {_STATUS_LABEL[status]} — سود خالص {format_amount(profit, currency)} ({profit_pct:.1f}٪ {share})"
    if status == "loss":
        st.error("⛔ " + text)
    elif status == "breakeven":
        st.warning("⚠️ " + text)
    elif status == "below_floor":
        st.warning("🔸 " + text)
    else:
        st.success("✅ " + text)


def tab_blackfriday(store: SettingsStore) -> None:
    active = store.get_active_platform()
    if not active:
        st.warning("ابتدا یک پلتفرم در تب تنظیمات بسازید.")
        return
    platform_id = active["id"]
    currency: Currency = active.get("default_currency", "toman")  # type: ignore[assignment]
    currency_label = "تومان" if currency == "toman" else "ریال"

    st.subheader("ستاپ بلک‌فرایدی")
    st.caption(
        "همان درصدها و هزینه‌های پلتفرم فعال؛ فقط سود هدف را پایین بیاورید تا به قیمت مناسب کمپین برسید. "
        "اگر سود به سر‌به‌سر یا ضرر برسد، هشدار می‌دهد."
    )

    mode = st.radio(
        "ورودی قیمت",
        options=["قیمت لیست تولیدکننده", "قیمت خرید واقعی"],
        horizontal=True,
        key="bf_input_mode",
    )
    buy_mode = mode == "قیمت خرید واقعی"
    cfg = {**active, "partner_discount_pct": 0.0} if buy_mode else dict(active)
    basis = st.selectbox(
        "مبنای سود",
        options=["markup", "margin"],
        index=0 if active.get("profit_basis", "markup") == "markup" else 1,
        format_func=_basis_option_label,
        key=f"bf_basis_{platform_id}",
    )
    share = _basis_share_label(basis)

    raw = st.text_input(
        f"{mode} ({currency_label})",
        key="bf_price_text",
        placeholder="مثلاً 1,340,000",
        on_change=_format_money_input,
        args=("bf_price_text",),
    )
    if not raw.strip():
        st.info("قیمت را وارد کنید.")
        return
    try:
        base_price = parse_number(raw)
    except ValueError:
        st.error("قیمت نامعتبر است.")
        return
    if base_price <= 0:
        st.info("قیمت باید بیشتر از صفر باشد.")
        return

    default_profit = min(max(float(active.get("profit_pct", 10.0)), -10.0), 25.0)
    c1, c2 = st.columns(2)
    with c1:
        profit_target = st.slider(
            f"سود هدف بلک‌فرایدی (٪ {share})",
            min_value=-10.0,
            max_value=25.0,
            value=default_profit,
            step=0.1,
            key=f"bf_profit_{platform_id}_basis_{basis}",
        )
    with c2:
        band = st.number_input(
            "آستانه هشدار سر‌به‌سر (٪)",
            min_value=0.0,
            max_value=10.0,
            value=1.0,
            step=0.5,
            key="bf_band",
            help=f"سودی بین صفر و این درصد {share} «سر‌به‌سر» حساب می‌شود.",
        )
    floor_pct = float(active.get("floor_profit_pct", 3.0))

    manual_raw = st.text_input(
        f"قیمت هدف کمپین، دستی ({currency_label}) — اختیاری",
        key="bf_manual_price_text",
        placeholder="اگر پر شود به‌جای قیمت حاصل از اسلایدر استفاده می‌شود",
        on_change=_format_money_input,
        args=("bf_manual_price_text",),
    )
    current_raw = st.text_input(
        f"قیمت فعلی در پلتفرم ({currency_label}) — اختیاری، برای محاسبه درصد تخفیف",
        key="bf_current_price_text",
        on_change=_format_money_input,
        args=("bf_current_price_text",),
    )

    try:
        slider_quote = calculate_price(
            base_price,
            {**cfg, "profit_pct": profit_target},
            currency=currency,
            basis=basis,  # type: ignore[arg-type]
        )
    except ValueError as exc:
        st.error(str(exc))
        return
    price = slider_quote.sell_price
    source = "اسلایدر سود"
    if manual_raw.strip():
        try:
            manual = parse_number(manual_raw)
            if manual > 0:
                price = manual
                source = "قیمت دستی"
        except ValueError:
            st.error("قیمت دستی نامعتبر است.")

    result = calculate_price(
        base_price, cfg, currency=currency, fixed_sell_price=price, basis=basis  # type: ignore[arg-type]
    )
    be = calculate_price(
        base_price, {**cfg, "profit_pct": 0.0}, currency=currency, basis=basis  # type: ignore[arg-type]
    )

    st.subheader("نتیجه")
    r1, r2 = st.columns(2)
    with r1:
        render_amount_card(f"قیمت فروش در کمپین ({source})", result.sell_price, currency, highlight=True)
        render_amount_card("قیمت خرید شما", result.effective_base, currency)
        render_amount_card("قیمت سر‌به‌سر (سود صفر، سفارش تک‌عددی)", be.sell_price, currency)
    with r2:
        render_amount_card(
            f"سود خالص هر عدد ({profit_pct_for_basis(result, basis):.1f}٪ {share})",
            result.profit,
            currency,
        )
        render_amount_card(
            "هزینه ارسال سفارش تک‌عددی",
            result.shipping,
            currency,
            badge=result.shipping_badge,
        )
        if result.pro_fee_full > 0 or result.pro_order_share_pct > 0:
            render_amount_card(
                f"هزینه اسنپ پرو ({result.pro_order_share_pct:g}٪ سفارش‌ها)",
                result.pro_fee,
                currency,
            )
            render_muted_note(
                "بدترین حالت (۱۰۰٪ سفارش‌های پرو): "
                + format_amount(result.pro_fee_full, currency)
            )
        render_amount_card("مبلغ خالص دریافتی از پلتفرم", result.net_received, currency)

    if current_raw.strip():
        try:
            current = parse_number(current_raw)
            if current > 0:
                disc = (1 - result.sell_price / current) * 100
                st.info(f"این قیمت {disc:.1f}٪ نسبت به قیمت فعلی ({format_amount(current, currency)}) تخفیف است.")
        except ValueError:
            st.error("قیمت فعلی نامعتبر است.")

    # ---- warnings (single-unit order = worst case, typical order = realistic) ----
    typical = max(int(active.get("bundle_quantity", 3)), 1)
    s1 = profit_status(
        result.profit,
        profit_pct_for_basis(result, basis),
        breakeven_band_pct=band,
        floor_pct=floor_pct,
    )
    _show_status(
        "سفارش ۱ عددی", s1, result.profit, profit_pct_for_basis(result, basis), currency, share=share
    )
    if typical > 1:
        rt = calculate_price(
            base_price * typical,
            cfg,
            currency=currency,
            fixed_sell_price=result.sell_price * typical,
            basis=basis,  # type: ignore[arg-type]
        )
        st_pct = profit_pct_for_basis(rt, basis)
        st_t = profit_status(rt.profit / typical, st_pct, breakeven_band_pct=band, floor_pct=floor_pct)
        _show_status(
            f"سفارش {typical} عددی", st_t, rt.profit / typical, st_pct, currency, share=share
        )
    min_q = min_profitable_quantity(base_price, cfg, result.sell_price, currency)
    if s1 == "loss":
        if min_q is None:
            st.error("در این قیمت در هیچ تعداد سفارشی سودی نمی‌ماند. قیمت را بالاتر ببرید.")
        else:
            st.warning(f"در این قیمت فقط سفارش‌های {min_q} عدد به بالا سودده‌اند؛ سفارش‌های کوچک‌تر ضرر می‌دهند.")

    # ---- bundle price at the slider's profit target ------------------------------
    st.subheader("قیمت باندل")
    qty_raw = st.text_input(
        "تعداد در باندل (چند عدد را با ویرگول بدهید، مثلاً 2, 8, 10)",
        value=str(typical),
        key="bf_bundle_qtys",
    )
    try:
        bundle_qtys = parse_quantities(qty_raw)
    except ValueError:
        bundle_qtys = []
        st.error("تعداد نامعتبر است. فقط عدد صحیح بین ۱ تا ۱۰۰۰ وارد کنید.")
    if bundle_qtys:
        bf_cfg = {**cfg, "profit_pct": profit_target}
        brows = []
        first = None
        for q in bundle_qtys:
            bq = calculate_bundle(
                base_price, bf_cfg, q, currency=currency, basis=basis  # type: ignore[arg-type]
            )
            if first is None:
                first = bq
            sb = profit_status(
                bq.bundle.profit,
                profit_pct_for_basis(bq.bundle, basis),
                breakeven_band_pct=band,
                floor_pct=floor_pct,
            )
            brows.append(
                {
                    "تعداد": q,
                    "قیمت کل باندل": f"{bq.bundle.sell_price:,.0f}",
                    "قیمت هر عدد": f"{bq.unit_price_in_bundle:,.0f}",
                    "تخفیف نسبت به قیمت تکی ٪": f"{bq.saving_pct:.1f}",
                    "هزینه ارسال": f"{bq.bundle.shipping:,.0f}",
                    "سود خالص باندل": f"{bq.bundle.profit:,.0f}",
                    f"سود ٪ {share}": f"{profit_pct_for_basis(bq.bundle, basis):.1f}",
                    "وضعیت": _STATUS_LABEL[sb],
                }
            )
        assert first is not None
        k1, k2 = st.columns(2)
        with k1:
            render_amount_card(
                f"مبلغ کل باندل {first.quantity} عددی",
                first.bundle.sell_price,
                currency,
                highlight=True,
            )
        with k2:
            render_amount_card("قیمت هر عدد در باندل", first.unit_price_in_bundle, currency)
        st.dataframe(brows, use_container_width=True, hide_index=True)
        st.caption(
            f"قیمت باندل با سود هدف اسلایدر ({profit_target:g}٪ {share}) حساب می‌شود. "
            "ارسال فقط یک‌بار برای کل سفارش گرفته می‌شود."
        )
        for row, q in zip(brows, bundle_qtys):
            if row["وضعیت"] == "ضرر":
                st.error(f"⛔ باندل {q} عددی در این سود ضرر می‌دهد.")
            elif row["وضعیت"] == "سر‌به‌سر":
                st.warning(f"⚠️ باندل {q} عددی سر‌به‌سر است.")

    # ---- scenario table: how the price moves with the profit target --------------
    st.subheader("سناریوهای سود")
    rows = []
    for pct in (15, 12, 10, 8, 6, 5, 4, 3, 2, 1, 0, -1, -2, -3, -5):
        sc = calculate_price(
            base_price,
            {**cfg, "profit_pct": float(pct)},
            currency=currency,
            basis=basis,  # type: ignore[arg-type]
        )
        status = profit_status(
            sc.profit, profit_pct_for_basis(sc, basis), breakeven_band_pct=band, floor_pct=floor_pct
        )
        rows.append(
            {
                "سود هدف ٪": pct,
                "قیمت فروش": f"{sc.sell_price:,.0f}",
                "سود هر عدد": f"{sc.profit:,.0f}",
                f"سود واقعی ٪ {share}": f"{profit_pct_for_basis(sc, basis):.1f}",
                "وضعیت": _STATUS_LABEL[status],
            }
        )
    st.dataframe(rows, use_container_width=True, hide_index=True)
    st.caption("قیمت‌ها به مضرب شبکه قیمت (پیش‌فرض ۱٬۰۰۰ تومان) رو به بالا گرد می‌شوند، پس سود واقعی کمی بیشتر از هدف است. "
               "سود هدف منفی یعنی عمداً زیر قیمت خرید (ضرر).")

    # ---- profit by order quantity at the chosen price ----------------------------
    st.subheader("سود در تعداد مختلف سفارش (در همین قیمت)")
    quantities = sorted({1, 2, 3, 5, 10, typical})
    qrows = []
    for q in quantities:
        rq = calculate_price(
            base_price * q,
            cfg,
            currency=currency,
            fixed_sell_price=result.sell_price * q,
            basis=basis,  # type: ignore[arg-type]
        )
        sq = profit_status(
            rq.profit, profit_pct_for_basis(rq, basis), breakeven_band_pct=band, floor_pct=floor_pct
        )
        qrows.append(
            {
                "تعداد در سفارش": q,
                "هزینه ارسال": f"{rq.shipping:,.0f}",
                "سود خالص سفارش": f"{rq.profit:,.0f}",
                "سود هر عدد": f"{rq.profit / q:,.0f}",
                f"سود {share} ٪": f"{profit_pct_for_basis(rq, basis):.1f}",
                "وضعیت": _STATUS_LABEL[sq],
            }
        )
    st.dataframe(qrows, use_container_width=True, hide_index=True)


_MONTH_KEYS = [
    "orders",
    "units",
    "sales",
    "avg_order",
    "cancelled_orders",
    "cancel_rate",
    "cost",
    "gross_profit",
    "marketing",
    "commission",
    "infra",
    "shipping",
    "penalty",
    "other",
    "payout",
    "net_profit",
]


def _fmt_metric(label: str, value: float | None) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{value:,.1f}٪" if "٪" in label else f"{value:,.0f}"


def _fmt_table(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        if pd.api.types.is_numeric_dtype(out[col]):
            out[col] = out[col].map(lambda v: "" if pd.isna(v) else f"{v:,.0f}")
        if "٪" in str(col):
            out[col] = df[col].map(lambda v: "" if pd.isna(v) else f"{v:,.1f}")
    return out


def _fmt_metric_compare(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        if col == "شاخص" or col == "تغییر ٪":
            continue
        out[col] = [_fmt_metric(label, v) for label, v in zip(df["شاخص"], df[col])]
    out["تغییر ٪"] = df["تغییر ٪"].map(lambda v: "" if pd.isna(v) else f"{v:+,.1f}٪")
    return out


def _month_inputs(prefix: str, title: str):
    st.markdown(f"**{title}**")
    orders_file = st.file_uploader("تاریخچه سفارشات (xlsx)", type=["xlsx"], key=f"{prefix}_orders")
    if orders_file is None:
        return None, None, None, None, 0.0
    try:
        order_file = parse_order_file(orders_file.getvalue())
    except Exception as exc:  # noqa: BLE001
        st.error(f"خواندن تاریخچه سفارشات {title} ممکن نشد: {exc}")
        return None, None, None, None, 0.0
    month = st.selectbox(
        "ماه تسویه (بر اساس تاریخ تعهد تحویل)",
        options=list(order_file.months),
        index=list(order_file.months).index(order_file.default_month),
        key=f"{prefix}_month",
    )
    settle_file = st.file_uploader(
        "گزارش تسویه همان ماه (اختیاری)", type=["xlsx"], key=f"{prefix}_settle"
    )
    marketing = st.number_input(
        "هزینه مارکتینگ این ماه (تومان)",
        min_value=0,
        value=0,
        step=100_000,
        key=f"{prefix}_marketing",
    )
    settle_bytes = settle_file.getvalue() if settle_file is not None else None
    return order_file, month, orders_file.name, settle_bytes, float(marketing)


def _show_month_summary(rep: MonthReport) -> None:
    keys = [k for k in _MONTH_KEYS if k in rep.metrics]
    for row_start in range(0, len(keys), 4):
        cols = st.columns(4)
        for col, key in zip(cols, keys[row_start : row_start + 4]):
            label = METRIC_LABELS[key]
            col.metric(label, _fmt_metric(label, rep.metrics[key]))


def _sales_bar_chart(df: pd.DataFrame, x: str, values: list[str]) -> alt.Chart:
    long = df[[x, *values]].melt(id_vars=x, var_name="سری", value_name="مقدار")
    return (
        alt.Chart(long)
        .mark_bar()
        .encode(
            x=alt.X(f"{x}:N", title=None, sort=None),
            y=alt.Y("مقدار:Q", title="فروش (تومان)", axis=alt.Axis(format=",.0f")),
            color=alt.Color("سری:N", title=None) if len(values) > 1 else alt.value("#4C78A8"),
            xOffset="سری:N",
            tooltip=[alt.Tooltip(f"{x}:N"), alt.Tooltip("سری:N"), alt.Tooltip("مقدار:Q", format=",.0f")],
        )
        .properties(height=300)
    )


def _show_month_details(rep: MonthReport) -> None:
    h = rep.history
    st.markdown("#### محصولات پرفروش (بر اساس تعداد)")
    top_units = rep.products.sort_values("units", ascending=False).head(10)
    st.dataframe(
        _fmt_table(top_units[["title", "units", "sales", "orders"]].rename(columns={"title": "کالا", "units": "تعداد فروش", "sales": "جمع فروش", "orders": "تعداد سفارش"})),
        use_container_width=True,
        hide_index=True,
    )
    st.markdown("#### محصولات پرفروش (بر اساس مبلغ)")
    top_sales = rep.products.sort_values("sales", ascending=False).head(10)
    st.dataframe(
        _fmt_table(top_sales[["title", "units", "sales", "orders"]].rename(columns={"title": "کالا", "units": "تعداد فروش", "sales": "جمع فروش", "orders": "تعداد سفارش"})),
        use_container_width=True,
        hide_index=True,
    )

    st.markdown("#### فروش روزانه")
    daily = h.daily.rename(columns={"date": "تاریخ", "orders": "سفارش", "units": "تعداد", "sales": "فروش"})
    st.altair_chart(_sales_bar_chart(daily, "تاریخ", ["فروش"]), use_container_width=True)
    with st.expander("جدول فروش روزانه"):
        st.dataframe(_fmt_table(daily), use_container_width=True, hide_index=True)

    st.markdown("#### نوع ارسال")
    ship = h.shipping.rename(columns={"shipping_type": "نوع ارسال", "orders": "سفارش", "units": "تعداد", "sales": "فروش"})
    st.dataframe(_fmt_table(ship), use_container_width=True, hide_index=True)

    st.markdown("#### تفکیک مالی کالاها")
    cols = {
        "title": "کالا",
        "units": "تعداد",
        "sales": "جمع فروش",
        "buy_price": "قیمت خرید هر عدد",
        "cost": "خرج در رفته",
        "gross_profit": "سود ناخالص",
        "commission": "کمیسیون",
        "infra": "زیرساخت",
        "shipping": "ارسال",
        "net": "خالص واریزی",
        "marketing": "مارکتینگ",
        "net_profit": "سود خالص واقعی",
    }
    table = rep.products[[c for c in cols if c in rep.products.columns]].rename(columns=cols)
    st.dataframe(_fmt_table(table), use_container_width=True, hide_index=True)

    missing = rep.products[rep.products["buy_price"].isna()]["title"].tolist()
    if missing:
        st.warning(
            f"برای {len(missing)} کالا قیمت خرید ثبت نشده و در سود ناخالص و خالص لحاظ نمی‌شود: "
            + "؛ ".join(missing[:10])
            + (" ..." if len(missing) > 10 else "")
        )


def _show_comparison(a: MonthReport, b: MonthReport) -> None:
    st.markdown("### مقایسه")
    cm = compare_metrics(a, b)
    st.dataframe(_fmt_metric_compare(cm), use_container_width=True, hide_index=True)

    st.markdown("#### مقایسه روزانه فروش")
    daily = compare_daily(a, b)
    st.altair_chart(
        _sales_bar_chart(daily, "روز", [f"فروش {a.name}", f"فروش {b.name}"]), use_container_width=True
    )
    st.dataframe(_fmt_table(daily), use_container_width=True, hide_index=True)

    st.markdown("#### مقایسه کالاها")
    prod = compare_products(a, b)
    st.dataframe(_fmt_table(prod), use_container_width=True, hide_index=True)


def tab_monthly(store: SettingsStore) -> None:
    st.subheader("گزارش ماهانه فروش")
    st.caption(
        "فایل تاریخچه سفارشات ماه را آپلود کنید. قیمت خرید کالاها را دستی وارد کنید و در صورت داشتن، "
        "گزارش تسویه همان ماه را هم بدهید تا کمیسیون، ارسال و واریزی واقعی هم محاسبه شود. "
        "برای مقایسه، ماه دوم را هم آپلود کنید."
    )

    col_main, col_cmp = st.columns(2)
    with col_main:
        main_file, main_month, main_name, main_settle_bytes, main_marketing = _month_inputs("monthly_main", "ماه اصلی")
    with col_cmp:
        cmp_file, cmp_month, cmp_name, cmp_settle_bytes, cmp_marketing = _month_inputs("monthly_cmp", "ماه مقایسه (اختیاری)")

    if main_file is None:
        st.info("هنوز فایل تاریخچه سفارشات ماه اصلی آپلود نشده است.")
        return

    def _settlement(data: bytes | None, label: str):
        if data is None:
            return None
        try:
            return parse_settlement_report(data)
        except Exception as exc:  # noqa: BLE001
            st.error(f"خواندن گزارش تسویه {label} ممکن نشد: {exc}")
            return False

    main_settle = _settlement(main_settle_bytes, "ماه اصلی")
    cmp_settle = _settlement(cmp_settle_bytes, "ماه مقایسه")
    if main_settle is False or cmp_settle is False:
        return
    main_hist = order_history(main_file, main_month, set(main_settle.lines["order"]) if main_settle else None)

    cmp_hist = None
    if cmp_file is not None:
        cmp_hist = order_history(cmp_file, cmp_month, set(cmp_settle.lines["order"]) if cmp_settle else None)
    else:
        cmp_settle = None


    # ---- buy prices -----------------------------------------------------------
    st.subheader("قیمت خرید کالاها")
    st.caption("قیمت خرید هر عدد را وارد کنید (با دکمه ذخیره، برای ماه‌های بعد هم نگه داشته می‌شود).")
    buy_store = BuyPriceStore()
    saved = buy_store.all()
    titles = list(main_hist.products["title"])
    if cmp_hist is not None:
        titles += [t for t in cmp_hist.products["title"] if t not in titles]
    buy_label = "قیمت خرید هر عدد (تومان)"
    editor_df = pd.DataFrame(
        {
            "کالا": titles,
            buy_label: [saved.get(t) for t in titles],
        }
    ).astype({buy_label: "float64"})
    edited = st.data_editor(
        editor_df,
        hide_index=True,
        use_container_width=True,
        disabled=["کالا"],
        num_rows="fixed",
        key=f"monthly_buy_editor_{main_name}_{cmp_name}_{len(titles)}",
        column_config={buy_label: st.column_config.NumberColumn(min_value=0, step=1000, format="%d")},
    )
    if st.button("ذخیره قیمت‌های خرید", key="monthly_save_buy"):
        buy_store.update(dict(zip(edited["کالا"], edited[buy_label])))
        st.success("قیمت‌های خرید ذخیره شد.")
    prices = {
        title: float(value)
        for title, value in zip(edited["کالا"], edited[buy_label])
        if pd.notna(value) and float(value) > 0
    }

    # ---- reports --------------------------------------------------------------
    main_rep = build_month_report(main_hist, prices, main_marketing, main_settle, name=main_hist.period or main_name)
    st.header(f"گزارش {main_rep.name}")
    _show_month_summary(main_rep)
    _show_month_details(main_rep)

    sheets = {
        "خلاصه": pd.DataFrame(
            [{"شاخص": METRIC_LABELS[k], "مقدار": main_rep.metrics[k]} for k in _MONTH_KEYS if k in main_rep.metrics]
        ),
        "محصولات": main_rep.products,
        "روزانه": main_rep.history.daily,
        "نوع ارسال": main_rep.history.shipping,
    }

    if cmp_hist is not None:
        cmp_name_final = cmp_hist.period or cmp_name
        if cmp_name_final == main_rep.name:
            cmp_name_final = f"{cmp_name_final} (مقایسه)"
        cmp_rep = build_month_report(cmp_hist, prices, cmp_marketing, cmp_settle, name=cmp_name_final)
        st.divider()
        st.header(f"گزارش {cmp_rep.name}")
        _show_month_summary(cmp_rep)
        _show_month_details(cmp_rep)
        _show_comparison(main_rep, cmp_rep)
        sheets.update(
            {
                "مقایسه شاخص‌ها": compare_metrics(main_rep, cmp_rep),
                "مقایسه کالاها": compare_products(main_rep, cmp_rep),
                "مقایسه روزانه": compare_daily(main_rep, cmp_rep),
            }
        )

    st.download_button(
        "دانلود گزارش (xlsx)",
        data=monthly_to_xlsx(sheets),
        file_name="monthly_sales_report.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


PRODUCT_STATUS_LABELS = {
    "available": "آماده",
    "coming_soon": "به‌زودی",
    "unknown": "بدون قیمت",
    "inactive": "غیرفعال",
}

CATALOG_COLUMNS = [
    "کد",
    "نام",
    "رنگ",
    "دسته",
    "قیمت لیست",
    "قیمت خرید",
    "اسنپ‌شاپ",
    "دیجی‌کالا",
    "سایت",
    "وضعیت",
]


def _norm_query(text: str) -> str:
    """Normalize Persian text for forgiving search (ی/ک, ZWNJ, spaces)."""
    return (
        str(text or "")
        .lower()
        .replace("ي", "ی")
        .replace("ك", "ک")
        .replace("\u200c", "")
        .replace(" ", "")
        .replace("\u00a0", "")
    )


def _money(value: float | None) -> str:
    if value is None or value <= 0:
        return "—"
    return f"{value:,.0f}"


def _channel_price_text(price: float | None, status: str) -> str:
    if price and price > 0:
        return _money(price)
    if status == "not_configured":
        return "تنظیم نشده"
    if status == "no_rate":
        return "نرخ ندارد"
    if status == "no_methods":
        return "روش پرداخت ندارد"
    return "—"


def _shop_context(shops_store: ShopsStore):
    shop = shops_store.get_active_shop()
    if shop is None:
        raise ValueError("هیچ فروشگاهی تعریف نشده است.")
    data_dir = shops_store.ensure_shop_files(shop.id)
    products_store = ProductsStore(data_dir / "products.csv")
    channels_store = ChannelsStore(data_dir)
    rates_path = data_dir / "category_rates.json"
    rates = load_category_rates(rates_path) if rates_path.exists() else {}
    names = load_category_names(rates_path) if rates_path.exists() else {}
    channels = {c.id: c.to_dict() for c in channels_store.list_channels()}
    return shop, products_store, channels_store, rates_path, rates, names, channels


def _catalog_table(
    products: list[Product],
    channels: dict[str, dict],
    rates: dict[str, dict[str, dict[str, float]]],
    names: dict[str, str],
) -> pd.DataFrame:
    rows = []
    for product in products:
        snap = snappshop_quote(
            product,
            channels["snappshop"],
            rates,
            basis=str(channels["snappshop"].get("profit_basis", "markup")),
        )
        digi = snappshop_quote(
            product,
            channels["digikala"],
            rates,
            basis=str(channels["digikala"].get("profit_basis", "markup")),
        )
        site = best_site_price(product, channels["site"])
        rows.append(
            {
                "کد": product.code or "—",
                "نام": product.title,
                "رنگ": product.color or "—",
                "دسته": names.get(product.category, product.category),
                "قیمت لیست": _money(product.list_price),
                "قیمت خرید": _money(product.buy_price) if product.list_price else "—",
                "اسنپ‌شاپ": _money(product.final_price_snappshop)
                if product.final_price_snappshop
                else _channel_price_text(snap.price, snap.status),
                "دیجی‌کالا": _money(product.final_price_digikala)
                if product.final_price_digikala
                else _channel_price_text(digi.price, digi.status),
                "سایت": _money(product.final_price_site)
                if product.final_price_site
                else _channel_price_text(site.price, site.status),
                "وضعیت": PRODUCT_STATUS_LABELS.get(product.status, product.status),
            }
        )
    return pd.DataFrame(rows, columns=CATALOG_COLUMNS)


def _method_frame(quote) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "روش پرداخت": method.method_name,
                "کارمزد مؤثر": f"{method.commission_pct * (1 + method.vat_pct / 100):.1f}٪",
                "سود": _money(method.profit),
                "سود از خرید": f"{method.profit_pct_of_buy:.1f}٪",
            }
            for method in quote.methods
        ]
    )


def _snap_frame(breakdown: PriceBreakdown, margin: PriceBreakdown | None) -> pd.DataFrame:
    rows = [
        ("قیمت لیست", breakdown.base_price),
        (f"تخفیف خرید ({breakdown.partner_discount_pct:g}٪)", -breakdown.partner_discount_amount),
        ("قیمت خرید", breakdown.effective_base),
        (f"کمیسیون ({breakdown.platform_fee_pct:g}٪)", -breakdown.platform_fee),
        (f"زیرساخت ({breakdown.infra_fee_pct:g}٪)", -breakdown.infra_fee),
        (f"مالیات ({breakdown.vat_pct:g}٪)", -breakdown.vat_amount),
        (f"ارسال ({breakdown.shipping_badge})", -breakdown.shipping),
    ]
    if breakdown.pro_fee_full > 0 or breakdown.pro_fee > 0:
        rows.append(
            (
                f"هزینه اسنپ پرو ({breakdown.pro_order_share_pct:g}٪ سفارش‌ها)",
                -breakdown.pro_fee,
            )
        )
    rows.extend(
        [
            ("خالص دریافتی", breakdown.net_received),
            ("سود خالص", breakdown.profit),
            ("قیمت فروش (مارک‌آپ)", breakdown.sell_price),
        ]
    )
    if margin is not None:
        rows.append(("قیمت فروش (مارجین)", margin.sell_price))
    return pd.DataFrame(rows, columns=["شرح", "مبلغ (تومان)"])


def _manual_price_warnings(
    product: Product,
    channels: dict[str, dict],
    rates: dict[str, dict[str, dict[str, float]]],
) -> list[str]:
    warnings: list[str] = []

    snap_channel = channels["snappshop"]
    if product.final_price_snappshop > 0:
        settings = channel_settings(
            snap_channel, rates, product.category, product.buy_price_pct_off
        )
        if settings is not None:
            snap_basis = str(snap_channel.get("profit_basis", "markup"))
            breakdown = calculate_price(
                product.list_price,
                settings,
                currency="toman",
                fixed_sell_price=product.final_price_snappshop,
                basis=snap_basis,  # type: ignore[arg-type]
            )
            floor_pct = float(snap_channel.get("floor_profit_pct", 3.0))
            snap_profit_pct = profit_pct_for_basis(breakdown, snap_basis)
            if snap_profit_pct < floor_pct:
                warnings.append(
                    f"اسنپ‌شاپ: سود این قیمت {snap_profit_pct:.1f}٪ "
                    f"{_basis_share_label(snap_basis)} است و از کف {floor_pct:g}٪ کمتر است."
                )

    site_channel = channels["site"]
    if product.final_price_site > 0:
        method_id = site_channel.get("reference_method_id")
        method = next(
            (
                m
                for m in site_channel.get("payment_methods", [])
                if m.get("id") == method_id and m.get("enabled", True)
            ),
            None,
        )
        if method is not None:
            result = evaluate_method(
                product.final_price_site,
                product.buy_price,
                method_id=str(method["id"]),
                method_name=str(method["name"]),
                commission_pct=float(method.get("platform_fee_pct", 0.0)),
                vat_pct=float(method.get("vat_pct", 0.0)),
                fixed_fee=float(method.get("fixed_fee_toman", 0.0)),
                shipping_cost=float(site_channel.get("shipping_cost_toman", 0.0)),
                free_shipping=False,
            )
            floor_pct = float(site_channel.get("floor_profit_pct", 3.0))
            site_basis = str(site_channel.get("profit_basis", "markup"))
            site_profit_pct = (
                result.profit_pct_of_sell if site_basis == "margin" else result.profit_pct_of_buy
            )
            if site_profit_pct < floor_pct:
                warnings.append(
                    f"سایت: سود {site_profit_pct:.1f}٪ {_basis_share_label(site_basis)} "
                    f"زیر کف {floor_pct:g}٪ است."
                )

    return warnings


def _render_product_detail(
    product: Product,
    products_store: ProductsStore,
    channels: dict[str, dict],
    rates: dict[str, dict[str, dict[str, float]]],
    names: dict[str, str],
) -> None:
    st.subheader(f"{product.title} — {product.color or 'بدون رنگ'}")
    st.caption(
        f"کد: {product.code or '—'} · دسته: {names.get(product.category, product.category)}"
        f" · صفحه {product.source_page} · شناسه {product.id}"
    )

    snap = snappshop_quote(
        product,
        channels["snappshop"],
        rates,
        basis=str(channels["snappshop"].get("profit_basis", "markup")),
    )
    digi = snappshop_quote(
        product,
        channels["digikala"],
        rates,
        basis=str(channels["digikala"].get("profit_basis", "markup")),
    )
    site = best_site_price(product, channels["site"])
    paid, free, site_status = site_quotes(product, channels["site"])

    metrics = st.columns(5)
    metrics[0].metric("قیمت لیست", _money(product.list_price))
    metrics[1].metric("قیمت خرید", _money(product.buy_price))
    metrics[2].metric("اسنپ‌شاپ", _money(snap.price))
    metrics[3].metric("دیجی‌کالا", _channel_price_text(digi.price, digi.status))
    metrics[4].metric("سایت (پایه)", _money(site.price))

    for warning in _manual_price_warnings(product, channels, rates):
        st.warning(warning)

    left, right = st.columns(2)

    with left:
        st.markdown("**اسنپ‌شاپ**")
        if snap.status == "ready" and snap.breakdown is not None:
            settings = channel_settings(
                channels["snappshop"], rates, product.category, product.buy_price_pct_off
            )
            margin = (
                calculate_price(
                    product.list_price, settings, currency="toman", basis="margin"
                )
                if settings is not None
                else None
            )
            st.dataframe(
                _snap_frame(snap.breakdown, margin),
                hide_index=True,
                use_container_width=True,
            )
            if snap.breakdown.pro_fee_full > 0:
                st.caption(
                    "هزینه اسنپ پرو در بدترین حالت (۱۰۰٪ سفارش‌های پرو): "
                    f"{_money(snap.breakdown.pro_fee_full)} تومان"
                )
            st.caption(
                f"سود {snap.breakdown.actual_profit_pct:.1f}٪ · "
                f"مارجین {snap.breakdown.margin_pct:.1f}٪"
            )
        else:
            st.info(snap.note or "قیمت اسنپ‌شاپ قابل محاسبه نیست.")

        st.markdown("**دیجی‌کالا**")
        if digi.status == "ready":
            st.metric("قیمت دیجی‌کالا", _money(digi.price))
        else:
            st.info("دیجی‌کالا تنظیم نشده است. نرخ‌های آن را از «تنظیمات کانال‌ها» وارد کنید.")

    with right:
        st.markdown("**سایت**")
        if paid is not None and free is not None:
            c1, c2 = st.columns(2)
            c1.metric("ارسال با مشتری", _money(paid.sell_price))
            c2.metric("ارسال رایگان", _money(free.sell_price))
            st.caption(
                "قیمت پایه وقتی است که سبد زیر آستانه ارسال رایگان باشد و مشتری هزینه ارسال را می‌دهد."
            )
            st.markdown("سود روش‌های پرداخت — ارسال با مشتری")
            st.dataframe(_method_frame(paid), hide_index=True, use_container_width=True)
            st.markdown("سود روش‌های پرداخت — ارسال رایگان")
            st.dataframe(_method_frame(free), hide_index=True, use_container_width=True)
        else:
            st.info("قیمت سایت قابل محاسبه نیست؛ نرخ‌ها و روش‌های پرداخت را بررسی کنید.")

    st.divider()
    st.markdown("**ثبت قیمت نهایی هر کانال**")
    st.caption("صفر یعنی محاسبه خودکار. عدد بزرگ‌تر از صفر جای قیمت محاسبه‌شده را در جدول می‌گیرد.")

    with st.form(f"final_prices_{product.id}"):
        c1, c2, c3 = st.columns(3)
        snap_manual = c1.number_input(
            "قیمت نهایی اسنپ‌شاپ",
            min_value=0.0,
            step=1000.0,
            value=float(product.final_price_snappshop),
            format="%.0f",
            help=f"محاسبه خودکار: {_money(snap.price)}",
        )
        digi_manual = c2.number_input(
            "قیمت نهایی دیجی‌کالا",
            min_value=0.0,
            step=1000.0,
            value=float(product.final_price_digikala),
            format="%.0f",
            help="دیجی‌کالا هنوز تنظیم نشده است.",
        )
        site_manual = c3.number_input(
            "قیمت نهایی سایت",
            min_value=0.0,
            step=1000.0,
            value=float(product.final_price_site),
            format="%.0f",
            help=f"محاسبه خودکار: {_money(site.price)}",
        )
        submitted = st.form_submit_button("ذخیره قیمت‌های نهایی")

    if submitted:
        product.final_price_snappshop = float(snap_manual)
        product.final_price_digikala = float(digi_manual)
        product.final_price_site = float(site_manual)
        products_store.upsert(product)
        st.success("قیمت‌های نهایی ذخیره شد.")
        st.rerun()


def tab_catalog_search(
    products_store: ProductsStore,
    channels: dict[str, dict],
    rates: dict[str, dict[str, dict[str, float]]],
    names: dict[str, str],
) -> None:
    products = products_store.list_products()
    if not products:
        st.info("کاتالوگ خالی است. از بخش «ورود از PDF» محصولات را اضافه کنید.")
        return

    query = st.text_input(
        "جستجو در نام، رنگ یا کد",
        key="catalog_query",
        placeholder="مثلاً لامپ، آفتابی، 7180",
    )

    category_ids = sorted({p.category for p in products})
    category_labels = ["همه دسته‌ها"] + [names.get(cid, cid) for cid in category_ids]
    status_labels = ["همه وضعیت‌ها"] + list(PRODUCT_STATUS_LABELS.values())

    c1, c2 = st.columns(2)
    category_choice = c1.selectbox("دسته", category_labels, key="catalog_category")
    status_choice = c2.selectbox("وضعیت", status_labels, key="catalog_status")

    query_key = _norm_query(query)
    selected_category = (
        None
        if category_choice == "همه دسته‌ها"
        else category_ids[category_labels.index(category_choice) - 1]
    )
    selected_status = next(
        (
            key
            for key, label in PRODUCT_STATUS_LABELS.items()
            if label == status_choice
        ),
        None,
    )

    filtered: list[Product] = []
    for product in products:
        if selected_category and product.category != selected_category:
            continue
        if selected_status and product.status != selected_status:
            continue
        if query_key and query_key not in _norm_query(
            f"{product.title} {product.color} {product.code}"
        ):
            continue
        filtered.append(product)

    st.caption(f"{len(filtered):,} محصول از {len(products):,} محصول")
    if not filtered:
        st.warning("محصولی با این فیلترها پیدا نشد.")
        return

    frame = _catalog_table(filtered, channels, rates, names)
    event = st.dataframe(
        frame,
        hide_index=True,
        use_container_width=True,
        height=430,
        on_select="rerun",
        selection_mode="single-row",
        key="catalog_table",
    )

    selected_rows = getattr(getattr(event, "selection", None), "rows", []) or []
    if not selected_rows:
        st.info("برای دیدن جزئیات و ثبت قیمت نهایی، یک ردیف را انتخاب کنید.")
        return

    index = int(selected_rows[0])
    if not 0 <= index < len(filtered):
        return

    st.divider()
    _render_product_detail(filtered[index], products_store, channels, rates, names)


def tab_catalog_edit(
    products_store: ProductsStore,
    channels: dict[str, dict],
    rates: dict[str, dict[str, dict[str, float]]],
    names: dict[str, str],
) -> None:
    products = products_store.list_products()
    mode = st.radio(
        "عملیات",
        ["افزودن محصول جدید", "ویرایش محصول موجود"],
        horizontal=True,
        key="catalog_edit_mode",
    )

    product: Product | None = None
    if mode == "ویرایش محصول موجود":
        if not products:
            st.info("محصولی برای ویرایش وجود ندارد.")
            return
        options = {
            f"{p.title} · {p.color or 'بدون رنگ'} · {p.code or '—'} ({p.id})": p.id
            for p in products
        }
        label = st.selectbox("محصول", list(options), key="catalog_edit_pick")
        product = products_store.get_product(options[label])
    if product is None:
        product = Product(id=products_store.next_id(), code="", title="", color="")

    category_ids = list(names) or sorted({p.category for p in products}) or ["lamp-string-lights"]
    if product.category not in category_ids:
        category_ids.append(product.category)
    status_ids = list(PRODUCT_STATUS_LABELS)

    with st.form(f"catalog_product_form_{product.id}"):
        c1, c2 = st.columns(2)
        title = c1.text_input("نام محصول", value=product.title)
        code = c2.text_input("کد محصول", value=product.code)
        c3, c4 = st.columns(2)
        color = c3.text_input("رنگ", value=product.color)
        category = c4.selectbox(
            "دسته",
            category_ids,
            index=category_ids.index(product.category),
            format_func=lambda cid: names.get(cid, cid),
        )
        c5, c6 = st.columns(2)
        list_price = c5.number_input(
            "قیمت لیست (تومان)",
            min_value=0.0,
            step=1000.0,
            value=float(product.list_price),
            format="%.0f",
        )
        discount = c6.number_input(
            "تخفیف خرید ٪",
            min_value=0.0,
            max_value=100.0,
            step=0.5,
            value=float(product.buy_price_pct_off),
        )
        c7, c8 = st.columns(2)
        status = c7.selectbox(
            "وضعیت",
            status_ids,
            index=status_ids.index(product.status) if product.status in status_ids else 0,
            format_func=lambda s: PRODUCT_STATUS_LABELS[s],
        )
        unit = c8.text_input("واحد", value=product.unit)
        c9, c10 = st.columns(2)
        pack_qty = c9.number_input(
            "تعداد در بسته", min_value=1, step=1, value=int(product.pack_qty)
        )
        source_page = c10.number_input(
            "صفحه منبع", min_value=0, step=1, value=int(product.source_page)
        )
        notes = st.text_area("یادداشت", value=product.notes)

        submitted = st.form_submit_button("ذخیره محصول")

    if submitted:
        if not title.strip():
            st.error("نام محصول نمی‌تواند خالی باشد.")
            return
        data = product.to_dict()
        data.update(
            {
                "title": title.strip(),
                "code": code.strip(),
                "color": color.strip(),
                "category": category,
                "list_price": float(list_price),
                "buy_price_pct_off": float(discount),
                "status": status,
                "unit": unit.strip() or "عدد",
                "pack_qty": int(pack_qty),
                "source_page": int(source_page),
                "notes": notes.strip(),
            }
        )
        products_store.upsert(Product.from_dict(data))
        st.success("محصول ذخیره شد.")
        st.rerun()

    if mode == "ویرایش محصول موجود":
        st.divider()
        st.markdown("**حذف محصول**")
        confirm = st.checkbox("از حذف این محصول مطمئن هستم.", key=f"delete_confirm_{product.id}")
        if st.button("حذف محصول", disabled=not confirm):
            products_store.delete(product.id)
            st.success("محصول حذف شد.")
            st.rerun()


def tab_catalog_import(products_store: ProductsStore) -> None:
    st.markdown(
        "فایل PDF لیست قیمت را بارگذاری کنید. ابتدا فایل تحلیل می‌شود و گزارش "
        "تعداد محصولات، قیمت‌های ناموجود و هشدارها نمایش داده می‌شود؛ سپس ثبت نهایی را تأیید می‌کنید."
    )
    st.caption("تحلیل فایل‌های بزرگ ممکن است یک تا سه دقیقه طول بکشد.")

    uploaded = st.file_uploader("فایل PDF لیست قیمت", type=["pdf"], key="catalog_pdf")
    if uploaded is None:
        return

    if st.button("تحلیل فایل", type="primary"):
        with st.spinner("در حال خواندن جدول‌های PDF..."):
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as handle:
                handle.write(uploaded.getvalue())
                temp_path = handle.name
            try:
                report = parse_pricelist(temp_path)
            finally:
                Path(temp_path).unlink(missing_ok=True)
        st.session_state["catalog_parse_report"] = report
        st.session_state["catalog_parse_name"] = uploaded.name

    report = st.session_state.get("catalog_parse_report")
    if report is None:
        return

    st.markdown(f"**گزارش تحلیل: {st.session_state.get('catalog_parse_name', '')}**")
    counts: dict[str, int] = {}
    for variant in report.variants:
        counts[variant.status] = counts.get(variant.status, 0) + 1
    available = counts.get("available", 0)
    coming_soon = counts.get("coming_soon", 0)
    unknown = counts.get("unknown", 0)
    no_code = sum(1 for variant in report.variants if not variant.code)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("کل تنوع", len(report.variants))
    m2.metric("قیمت‌دار", available)
    m3.metric("به‌زودی", coming_soon)
    m4.metric("بدون کد", no_code)

    preview = pd.DataFrame(
        [
            {
                "صفحه": variant.page,
                "ردیف": variant.row_no,
                "نام": variant.title,
                "رنگ": variant.color,
                "کد": variant.code or "—",
                "قیمت": _money(variant.price),
                "وضعیت": variant.status,
            }
            for variant in report.variants[:200]
        ]
    )
    st.dataframe(preview, hide_index=True, use_container_width=True)
    st.caption("فقط ۲۰۰ ردیف اول نمایش داده می‌شود.")

    if report.warnings:
        with st.expander(f"هشدارها ({len(report.warnings)})"):
            for warning in report.warnings:
                st.write(f"- {warning}")

    if unknown:
        st.warning(f"{unknown} تنوع قیمت ندارد و با قیمت صفر ثبت می‌شود.")

    if st.button("ثبت در کاتالوگ", type="primary"):
        with st.spinner("در حال ثبت محصولات..."):
            imported = products_store.import_from_parse(report.variants)
        st.session_state.pop("catalog_parse_report", None)
        st.session_state.pop("catalog_parse_name", None)
        st.success(f"{imported:,} تنوع در کاتالوگ ثبت یا به‌روزرسانی شد.")
        st.rerun()


def tab_catalog_channels(
    channels_store: ChannelsStore,
    rates_path: Path,
    rates: dict[str, dict[str, dict[str, float]]],
    names: dict[str, str],
) -> None:
    channels = {c.id: c for c in channels_store.list_channels()}
    labels = {cid: channel.name for cid, channel in channels.items()}
    choice = st.radio(
        "کانال",
        list(channels),
        format_func=lambda cid: labels.get(cid, cid),
        horizontal=True,
        key="catalog_channel_choice",
    )
    channel = channels[choice]
    channel_dict = channel.to_dict()

    with st.form(f"channel_form_{choice}"):
        st.markdown(f"**تنظیمات {channel.name}**")
        ready = st.checkbox("آماده قیمت‌گذاری", value=bool(channel.ready))
        profit_pct = st.number_input(
            "سود هدف ٪",
            min_value=0.0,
            max_value=99.0,
            step=0.5,
            value=float(channel.profit_pct),
        )
        basis = st.selectbox(
            "مبنای سود",
            ["markup", "margin"],
            index=0 if channel.profit_basis == "markup" else 1,
            format_func=_basis_option_label,
        )
        floor_profit_pct = st.number_input(
            "کف سود ٪ (هشدار)",
            min_value=0.0,
            max_value=99.0,
            step=0.5,
            value=float(channel.floor_profit_pct),
        )
        rounding = st.number_input(
            "گرد کردن (تومان)",
            min_value=1.0,
            step=1000.0,
            value=float(channel.rounding_toman),
        )

        if choice in ("snappshop", "digikala"):
            c1, c2 = st.columns(2)
            commission = c1.number_input(
                "کمیسیون پایه ٪ (اگر نرخ دسته نباشد)",
                min_value=0.0,
                max_value=50.0,
                step=0.1,
                value=float(channel.commission_pct),
            )
            infra = c2.number_input(
                "زیرساخت پایه ٪",
                min_value=0.0,
                max_value=20.0,
                step=0.1,
                value=float(channel.infra_fee_pct),
            )
            c3, c4 = st.columns(2)
            vat = c3.number_input(
                "مالیات روی کارمزد ٪",
                min_value=0.0,
                max_value=50.0,
                step=0.5,
                value=float(channel.vat_pct),
            )
            vat_on_infra = c4.checkbox("مالیات روی زیرساخت", value=bool(channel.vat_on_infra))
            c5, c6, c7 = st.columns(3)
            shipping_pct = c5.number_input(
                "ارسال ٪ از قیمت فروش",
                min_value=0.0,
                max_value=50.0,
                step=0.1,
                value=float(channel.shipping_pct),
            )
            shipping_floor = c6.number_input(
                "کف ارسال (تومان)",
                min_value=0.0,
                step=1000.0,
                value=float(channel.shipping_floor_toman),
            )
            shipping_ceiling = c7.number_input(
                "سقف ارسال (تومان)",
                min_value=0.0,
                step=1000.0,
                value=float(channel.shipping_ceiling_toman),
            )
            if choice == "snappshop":
                st.markdown("**هزینه سفارش‌های اسنپ پرو**")
                st.caption(
                    "یک هزینه ثابت برای هر سفارش پروی تحویل‌شده، بر اساس مبلغ کل همان سفارش. "
                    "برای باندل، مبلغ کل باندل ملاک است و هزینه فقط یک‌بار گرفته می‌شود."
                )
                pro_fee_enabled = st.checkbox(
                    "هزینه سفارش‌های پرو در محاسبه اعمال شود",
                    value=bool(channel.pro_fee_enabled),
                )
                pro_order_share_pct = st.number_input(
                    "سهم سفارش‌های پرو از کل سفارش‌ها (٪)",
                    min_value=0.0,
                    max_value=100.0,
                    value=float(channel.pro_order_share_pct),
                    step=1.0,
                    help="پیش‌فرض ۳۰٪؛ بدترین حالت ۱۰۰٪ در کنار نتیجه نمایش داده می‌شود.",
                )
                edited_pro_tiers = _pro_tiers_editor(
                    f"channel_{choice}", channel.pro_fee_tiers
                )
            notes = st.text_area("یادداشت", value=channel.notes)
        else:
            threshold = st.number_input(
                "آستانه ارسال رایگان (تومان)",
                min_value=0.0,
                step=100_000.0,
                value=float(channel.free_shipping_threshold_toman),
            )
            c3, c4 = st.columns(2)
            shipping_cost = c3.number_input(
                "هزینه هر ارسال (تومان)",
                min_value=0.0,
                step=10_000.0,
                value=float(channel.shipping_cost_toman),
            )
            customer_shipping = c4.number_input(
                "هزینه ارسال دریافتی از مشتری (تومان)",
                min_value=0.0,
                step=10_000.0,
                value=float(channel.customer_shipping_cost_toman),
            )
            method_options = [m.id for m in channel.payment_methods if m.enabled]
            reference = st.selectbox(
                "روش مرجع قیمت سایت",
                method_options or [""],
                index=method_options.index(channel.reference_method_id)
                if channel.reference_method_id in method_options
                else 0,
                format_func=lambda mid: next(
                    (m.name for m in channel.payment_methods if m.id == mid), mid or "—"
                ),
            )
            notes = st.text_area("یادداشت", value=channel.notes)

        saved = st.form_submit_button("ذخیره تنظیمات کانال")

    if saved:
        data = channel.to_dict()
        data.update(
            {
                "ready": bool(ready),
                "profit_pct": float(profit_pct),
                "profit_basis": basis,
                "floor_profit_pct": float(floor_profit_pct),
                "rounding_toman": float(rounding),
                "notes": notes.strip(),
            }
        )
        if choice in ("snappshop", "digikala"):
            data.update(
                {
                    "commission_pct": float(commission),
                    "infra_fee_pct": float(infra),
                    "vat_pct": float(vat),
                    "vat_on_infra": bool(vat_on_infra),
                    "shipping_pct": float(shipping_pct),
                    "shipping_floor_toman": float(shipping_floor),
                    "shipping_ceiling_toman": float(shipping_ceiling),
                }
            )
            if choice == "snappshop":
                data.update(
                    {
                        "pro_fee_enabled": bool(pro_fee_enabled),
                        "pro_order_share_pct": float(pro_order_share_pct),
                        "pro_fee_tiers": _parse_pro_tiers_editor(edited_pro_tiers),
                    }
                )
        else:
            data.update(
                {
                    "free_shipping_threshold_toman": float(threshold),
                    "shipping_cost_toman": float(shipping_cost),
                    "customer_shipping_cost_toman": float(customer_shipping),
                    "reference_method_id": reference,
                }
            )
        try:
            channels_store.upsert_channel(ChannelConfig.from_dict(data))
        except ValueError as exc:
            st.error(str(exc))
            return
        st.success("تنظیمات کانال ذخیره شد.")
        st.rerun()

    if choice == "site":
        st.divider()
        st.markdown("**روش‌های پرداخت سایت**")
        methods_frame = pd.DataFrame(
            [
                {
                    "id": method.id,
                    "نام": method.name,
                    "کارمزد ٪": method.platform_fee_pct,
                    "مالیات ٪": method.vat_pct,
                    "کارمزد ثابت": method.fixed_fee_toman,
                    "فعال": method.enabled,
                }
                for method in channel.payment_methods
            ]
        )
        edited = st.data_editor(
            methods_frame,
            hide_index=True,
            use_container_width=True,
            disabled=["id"],
            column_config={
                "id": st.column_config.TextColumn("شناسه"),
                "نام": st.column_config.TextColumn("نام"),
                "کارمزد ٪": st.column_config.NumberColumn(min_value=0.0, max_value=50.0, step=0.1),
                "مالیات ٪": st.column_config.NumberColumn(min_value=0.0, max_value=50.0, step=0.5),
                "کارمزد ثابت": st.column_config.NumberColumn(min_value=0.0, step=1000.0),
                "فعال": st.column_config.CheckboxColumn(),
            },
            key="site_methods_editor",
        )
        if st.button("ذخیره روش‌های پرداخت"):
            new_methods = [
                PaymentMethodConfig(
                    id=str(row["id"]),
                    name=str(row["نام"]),
                    channel="site",
                    method=next(
                        (m.method for m in channel.payment_methods if m.id == row["id"]),
                        "direct",
                    ),
                    platform_fee_pct=float(row["کارمزد ٪"]),
                    vat_pct=float(row["مالیات ٪"]),
                    fixed_fee_toman=float(row["کارمزد ثابت"]),
                    shipping_fee_pct=next(
                        (
                            m.shipping_fee_pct
                            for m in channel.payment_methods
                            if m.id == row["id"]
                        ),
                        0.0,
                    ),
                    settlement_days=next(
                        (
                            m.settlement_days
                            for m in channel.payment_methods
                            if m.id == row["id"]
                        ),
                        0,
                    ),
                    installments=next(
                        (
                            m.installments
                            for m in channel.payment_methods
                            if m.id == row["id"]
                        ),
                        1,
                    ),
                    enabled=bool(row["فعال"]),
                )
                for _, row in edited.iterrows()
            ]
            data = channel.to_dict()
            data["payment_methods"] = [method.to_dict() for method in new_methods]
            channels_store.upsert_channel(ChannelConfig.from_dict(data))
            st.success("روش‌های پرداخت ذخیره شد.")
            st.rerun()

    st.divider()
    st.markdown("**نرخ دسته‌ها (اسنپ‌شاپ)**")
    st.caption("این نرخ‌ها بر قیمت همه محصولات همان دسته اعمال می‌شود.")
    rate_rows = []
    for category_id in rates:
        snapp_rate = rates[category_id].get("snappshop", {})
        rate_rows.append(
            {
                "id": category_id,
                "دسته": names.get(category_id, category_id),
                "کمیسیون ٪": float(snapp_rate.get("commission_pct", 0.0)),
                "زیرساخت ٪": float(snapp_rate.get("infra_pct", 0.0)),
            }
        )
    edited_rates = st.data_editor(
        pd.DataFrame(rate_rows),
        hide_index=True,
        use_container_width=True,
        disabled=["id", "دسته"],
        column_config={
            "id": st.column_config.TextColumn("شناسه"),
            "دسته": st.column_config.TextColumn("دسته"),
            "کمیسیون ٪": st.column_config.NumberColumn(min_value=0.0, max_value=50.0, step=0.1),
            "زیرساخت ٪": st.column_config.NumberColumn(min_value=0.0, max_value=20.0, step=0.1),
        },
        key="category_rates_editor",
    )
    if st.button("ذخیره نرخ دسته‌ها"):
        for _, row in edited_rates.iterrows():
            category_id = str(row["id"])
            rates.setdefault(category_id, {})["snappshop"] = {
                "commission_pct": float(row["کمیسیون ٪"]),
                "infra_pct": float(row["زیرساخت ٪"]),
            }
        save_category_rates(rates_path, rates, names)
        st.success("نرخ دسته‌ها ذخیره شد.")
        st.rerun()


def tab_catalog_help() -> None:
    guide = Path(__file__).resolve().parent / "docs" / "راهنمای-ماشین-حساب.md"
    if guide.exists():
        st.markdown(guide.read_text(encoding="utf-8"))
    else:
        st.info("فایل راهنما پیدا نشد: docs/راهنمای-ماشین-حساب.md")


def tab_catalog(shops_store: ShopsStore) -> None:
    shop, products_store, channels_store, rates_path, rates, names, channels = _shop_context(
        shops_store
    )

    st.markdown(f"### کاتالوگ {shop.name}")
    st.caption(
        "قیمت خرید = قیمت لیست × (۱ − تخفیف خرید). قیمت هر کانال از نرخ دسته و تنظیمات همان کانال محاسبه می‌شود."
    )

    search_tab, edit_tab, import_tab, channels_tab, help_tab = st.tabs(
        [
            "جستجو و قیمت‌گذاری",
            "افزودن / ویرایش",
            "ورود از PDF",
            "تنظیمات کانال‌ها",
            "راهنما",
        ]
    )
    with search_tab:
        tab_catalog_search(products_store, channels, rates, names)
    with edit_tab:
        tab_catalog_edit(products_store, channels, rates, names)
    with import_tab:
        tab_catalog_import(products_store)
    with channels_tab:
        tab_catalog_channels(channels_store, rates_path, rates, names)
    with help_tab:
        tab_catalog_help()


def _render_shop_management(shops_store: ShopsStore) -> None:
    """Sidebar controls to create, rename and delete businesses/shops."""
    shops = shops_store.list_shops()
    active_shop = shops_store.get_active_shop()
    if active_shop is None:
        return

    copy_mode = "کپی از کسب‌وکار فعلی"
    blank_mode = "شروع خالی (پیش‌فرض‌های استاندارد)"

    with st.expander("مدیریت کسب‌وکارها", expanded=False):
        st.markdown("**افزودن کسب‌وکار جدید**")
        st.caption(
            "هر کسب‌وکار کاتالوگ، کانال‌ها، نرخ دسته‌ها و تنظیمات پلتفرم‌های جداگانه دارد."
        )
        with st.form("create_shop_form"):
            new_name = st.text_input("نام کسب‌وکار", key="new_shop_name")
            new_brand = st.text_input("برند (اختیاری)", key="new_shop_brand")
            source_mode = st.radio(
                "ستاپ اولیه",
                [copy_mode, blank_mode],
                key="new_shop_mode",
            )
            copy_catalog = st.checkbox(
                "کاتالوگ محصولات هم کپی شود (فقط در حالت کپی)",
                value=True,
                key="new_shop_copy_catalog",
            )
            create_submitted = st.form_submit_button("ساخت کسب‌وکار")

        if create_submitted:
            try:
                created = shops_store.create_shop(
                    name=new_name,
                    brand=new_brand,
                    source_shop_id=active_shop.id if source_mode == copy_mode else None,
                    copy_catalog=copy_catalog,
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.pop("shop_selector", None)
                st.session_state["_shop_flash"] = f"کسب‌وکار «{created.name}» ساخته شد."
                st.rerun()

        st.divider()
        st.markdown(f"**ویرایش «{active_shop.name}»**")
        with st.form(f"edit_shop_form_{active_shop.id}"):
            edit_name = st.text_input(
                "نام کسب‌وکار",
                value=active_shop.name,
                key=f"edit_shop_name_{active_shop.id}",
            )
            edit_brand = st.text_input(
                "برند",
                value=active_shop.brand,
                key=f"edit_shop_brand_{active_shop.id}",
            )
            edit_submitted = st.form_submit_button("ذخیره اطلاعات کسب‌وکار")
        if edit_submitted:
            try:
                shops_store.update_shop_details(active_shop.id, edit_name, edit_brand)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.pop("shop_selector", None)
                st.session_state["_shop_flash"] = "اطلاعات کسب‌وکار ذخیره شد."
                st.rerun()

        st.divider()
        st.markdown("**حذف کسب‌وکار فعلی**")
        if len(shops) <= 1:
            st.caption("حداقل یک کسب‌وکار باید باقی بماند.")
        else:
            confirm_delete = st.checkbox(
                "از حذف این کسب‌وکار و همه داده‌هایش مطمئنم.",
                key=f"delete_shop_confirm_{active_shop.id}",
            )
            if st.button(
                "حذف کسب‌وکار فعلی",
                disabled=not confirm_delete,
                key=f"delete_shop_button_{active_shop.id}",
            ):
                try:
                    deleted_id = active_shop.id
                    shops_store.delete_shop(deleted_id)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state.pop("shop_selector", None)
                    st.session_state.pop(f"settings_store::{deleted_id}", None)
                    st.session_state["_shop_flash"] = "کسب‌وکار حذف شد."
                    st.rerun()


def main() -> None:
    inject_rtl()
    shops_store = get_shops_store()

    st.title("ماشین‌حساب قیمت محصول")
    st.markdown(
        '<p class="hero-sub">محاسبه قیمت فروش در پلتفرم با احتساب کمیسیون، مالیات، ارسال و سود هدف — اجرای لوکال</p>',
        unsafe_allow_html=True,
    )

    shops = shops_store.list_shops()
    if shops:
        labels: dict[str, str] = {}
        for shop in shops:
            label = shop["name"]
            if label in labels:
                label = f"{shop['name']} ({shop['id']})"
            labels[label] = shop["id"]
        active_id = shops_store.data.get("active_shop_id")
        default_label = next(
            (name for name, sid in labels.items() if sid == active_id),
            next(iter(labels)),
        )
        with st.sidebar:
            st.markdown("### فروشگاه فعال")
            selected_label = st.selectbox(
                "فروشگاه",
                list(labels),
                index=list(labels).index(default_label),
                key="shop_selector",
            )
            if labels[selected_label] != active_id:
                shops_store.set_active_shop(labels[selected_label])
            flash = st.session_state.pop("_shop_flash", None)
            if flash:
                st.success(flash)
            _render_shop_management(shops_store)

    store = get_store(shops_store)
    active_shop = shops_store.get_active_shop()
    shop_name = active_shop.name if active_shop else ""

    tab1, tab_catalog_tab, tab2, tab5, tab4, tab3, tab6 = st.tabs(
        [
            "ماشین‌حساب تکی",
            "پایگاه محصولات",
            "پردازش دسته‌ای (Excel/CSV)",
            "ستاپ بلک‌فرایدی",
            "تحلیل گزارش تسویه",
            "تنظیمات پلتفرم‌ها",
            "گزارش ماهانه",
        ]
    )
    with tab1:
        tab_calculator(store)
    with tab_catalog_tab:
        tab_catalog(shops_store)
    with tab2:
        tab_batch(store)
    with tab5:
        tab_blackfriday(store)
    with tab4:
        tab_report(store)
    with tab3:
        tab_settings(store, shop_name)
    with tab6:
        tab_monthly(store)


if __name__ == "__main__":
    main()

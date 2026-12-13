"""
Monthly sales report built from the Snappshop order history export (تاریخچه سفارشات).

A month is defined the same way Snappshop's settlement report does it, by the
calculation basis date (تاریخ مبنای محاسبه):
  * express shipping (اکسپرس) and seller shipping: delivery date (تاریخ تحویل)
  * normal / fast shipping to the warehouse: warehouse exit date (تاریخ خروج از انبار)
Cancelled and returned orders are excluded. Orders without a basis date yet, or
whose basis falls in another month, are not part of the month and are listed separately.

Sales and units per product come from the orders of the month. Costs come from the
buy prices you enter (خرج در رفته = قیمت خرید × تعداد فروش). If the settlement report
is given, only orders that appear in it are kept, so sales and payout cover the same
orders, and real commission, infra fee, shipping and payout are added.
Marketing cost is an input (0 by default) and is spread over products by sales share.

All amounts are in toman.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Any, Mapping

import pandas as pd

from services.report import SettlementReport, _num, _order_str

SHEET_ORDERS = "تاریخچه سفارشات"
STATUS_CANCELLED = "لغو شده"
STATUS_RETURNED = "مرجوع شده"
SHIPPING_BY_DELIVERY = ("اکسپرس", "ارسال توسط فروشنده")
NO_BASIS = "بدون تاریخ مبنا"
REQUIRED_ORDER_COLUMNS = (
    "نام محصول",
    "شماره سفارش",
    "تاریخ سفارش",
    "تاریخ تحویل",
    "تاریخ خروج از انبار",
    "وضعیت",
    "نوع ارسال",
    "تعداد باقیمانده (مبنای محاسبه)",
    "تعداد لغو شده",
    "تعداد مرجوع شده",
    "قیمت نهایی",
)

METRIC_LABELS = {
    "orders": "تعداد سفارش",
    "units": "تعداد فروش (عدد)",
    "sales": "جمع فروش",
    "avg_order": "میانگین مبلغ هر سفارش",
    "units_per_order": "میانگین عدد در هر سفارش",
    "cancelled_orders": "سفارش لغو یا مرجوع شده",
    "cancel_rate": "نرخ لغو و مرجوعی ٪",
    "cost": "خرج در رفته (قیمت خرید)",
    "cost_coverage": "پوشش قیمت خرید ٪ از فروش",
    "gross_profit": "سود ناخالص (فروش − خرید)",
    "marketing": "هزینه مارکتینگ",
    "commission": "کمیسیون",
    "infra": "زیرساخت",
    "shipping": "ارسال (انبار و اکسپرس)",
    "penalty": "جریمه سفارش",
    "other": "سایر (به نفع شما)",
    "payout": "خالص واریزی (تسویه)",
    "net_profit": "سود خالص واقعی",
}

PRODUCT_LABELS = {
    "title": "کالا",
    "category": "دسته",
    "orders": "تعداد سفارش",
    "units": "تعداد فروش",
    "sales": "جمع فروش",
    "avg_price": "میانگین قیمت هر عدد",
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


@dataclass(frozen=True)
class OrderFile:
    rows: pd.DataFrame  # every row of the export: order, month, is_excluded, cancelled_units
    lines: pd.DataFrame  # sold lines (cancelled and returned excluded) with basis_date and basis_month
    months: tuple[str, ...]  # basis months that have sold lines, sorted
    default_month: str
    summary: pd.DataFrame  # sold lines per basis month, including the ones outside the months


@dataclass(frozen=True)
class OrderHistory:
    period: str
    lines: pd.DataFrame  # one row per sold line of the month
    total_orders: int  # all orders of the month, including cancelled and returned
    cancelled_orders: int
    cancelled_units: float
    daily: pd.DataFrame
    products: pd.DataFrame
    shipping: pd.DataFrame


@dataclass(frozen=True)
class MonthReport:
    name: str
    history: OrderHistory
    products: pd.DataFrame
    metrics: dict[str, float]
    settlement: SettlementReport | None


def _read_orders(file_bytes: bytes) -> pd.DataFrame:
    sheets = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None, header=None)
    sheet = sheets.get(SHEET_ORDERS, next(iter(sheets.values()), pd.DataFrame()))
    header_row = None
    for i in range(min(len(sheet), 10)):
        if "شماره سفارش" in [str(c).strip() for c in sheet.iloc[i].tolist()]:
            header_row = i
            break
    if header_row is None:
        raise ValueError("این فایل شبیه تاریخچه سفارشات اسنپ‌شاپ نیست (ستون «شماره سفارش» پیدا نشد).")

    df = sheet.iloc[header_row + 1 :].copy()
    df.columns = [str(c).strip() for c in sheet.iloc[header_row].tolist()]
    missing = [c for c in REQUIRED_ORDER_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError("ستون‌های لازم پیدا نشد: " + "، ".join(missing))
    return df.dropna(how="all").reset_index(drop=True)


def _iso_dates(series: pd.Series) -> pd.Series:
    text = series.astype(str).str.strip().str.replace("/", "-", regex=False).str[:10]
    return text.where(text.str.match(r"^\d{4}-\d{2}-\d{2}$"), "")


def _basis_dates(df: pd.DataFrame) -> pd.Series:
    delivered = _iso_dates(df["تاریخ تحویل"])
    left_warehouse = _iso_dates(df["تاریخ خروج از انبار"])
    shipping = df["نوع ارسال"].astype(str).str.strip()
    return delivered.where(shipping.isin(SHIPPING_BY_DELIVERY), left_warehouse)


def parse_order_file(file_bytes: bytes) -> OrderFile:
    df = _read_orders(file_bytes)
    status = df["وضعیت"].astype(str).str.strip()
    returned = _num(df["تعداد مرجوع شده"]) > 0
    is_cancelled = status == STATUS_CANCELLED
    is_excluded = is_cancelled | returned | (status == STATUS_RETURNED)
    basis = _basis_dates(df)
    commit = _iso_dates(df["تاریخ سفارش"])

    sold = df[~is_excluded]
    rows = pd.DataFrame(
        {
            "order": df["شماره سفارش"].map(_order_str),
            "month": basis.str[:7].where(~is_excluded & (basis != ""), commit.str[:7]),
            "is_excluded": is_excluded.to_numpy(),
            "cancelled_units": _num(df["تعداد لغو شده"]),
        }
    ).reset_index(drop=True)

    lines = pd.DataFrame(
        {
            "order": sold["شماره سفارش"].map(_order_str),
            "basis_date": basis.loc[sold.index],
            "title": sold["نام محصول"].astype(str).str.strip(),
            "category": sold.get("دسته بندی", pd.Series("", index=sold.index)).astype(str).str.strip(),
            "shipping_type": sold["نوع ارسال"].astype(str).str.strip(),
            "units": _num(sold["تعداد باقیمانده (مبنای محاسبه)"]),
            "sales": _num(sold["قیمت نهایی"]),
        }
    ).reset_index(drop=True)
    if lines.empty:
        raise ValueError("در این فایل هیچ سفارش فروخته‌شده‌ای پیدا نشد.")
    lines["basis_month"] = lines["basis_date"].str[:7].where(lines["basis_date"] != "", NO_BASIS)

    summary = (
        lines.groupby("basis_month")
        .agg(orders=("order", "nunique"), units=("units", "sum"), sales=("sales", "sum"))
        .reset_index()
        .rename(columns={"basis_month": "ماه مبنای محاسبه"})
    )
    months_lines = lines[lines["basis_month"] != NO_BASIS]
    months = tuple(sorted(months_lines["basis_month"].unique()))
    counts = months_lines["basis_month"].value_counts()
    default_month = min(counts.index, key=lambda m: (-counts[m], m))
    return OrderFile(
        rows=rows,
        lines=lines,
        months=months,
        default_month=default_month,
        summary=summary,
    )


def order_history(file: OrderFile, month: str, keep_orders: set[str] | None = None) -> OrderHistory:
    lines = file.lines[file.lines["basis_month"] == month]
    rows = file.rows[file.rows["month"] == month]
    if keep_orders is not None:
        lines = lines[lines["order"].isin(keep_orders)]
    lines = lines.reset_index(drop=True)

    daily = (
        lines.groupby("basis_date")
        .agg(orders=("order", "nunique"), units=("units", "sum"), sales=("sales", "sum"))
        .reset_index()
        .rename(columns={"basis_date": "date"})
        .sort_values("date")
        .reset_index(drop=True)
    )
    products = (
        lines.groupby("title")
        .agg(
            category=("category", "first"),
            orders=("order", "nunique"),
            units=("units", "sum"),
            sales=("sales", "sum"),
        )
        .reset_index()
    )
    products["avg_price"] = products["sales"] / products["units"].where(products["units"] > 0)
    products = products.sort_values(["units", "sales"], ascending=False).reset_index(drop=True)
    shipping = (
        lines.groupby("shipping_type")
        .agg(orders=("order", "nunique"), units=("units", "sum"), sales=("sales", "sum"))
        .reset_index()
        .sort_values("sales", ascending=False)
        .reset_index(drop=True)
    )

    period = f"{lines['basis_date'].min()} تا {lines['basis_date'].max()}" if not lines.empty else month
    return OrderHistory(
        period=month,
        lines=lines,
        total_orders=int(rows["order"].nunique()),
        cancelled_orders=int(rows.loc[rows["is_excluded"], "order"].nunique()),
        cancelled_units=float(rows["cancelled_units"].sum()),
        daily=daily,
        products=products,
        shipping=shipping,
    )


def build_month_report(
    history: OrderHistory,
    buy_prices: Mapping[str, float],
    marketing_cost: float = 0.0,
    settlement: SettlementReport | None = None,
    name: str | None = None,
) -> MonthReport:
    products = history.products.copy()
    products["buy_price"] = products["title"].map(lambda t: buy_prices.get(t)).astype("float64")
    products["cost"] = products["buy_price"] * products["units"]
    products["gross_profit"] = products["sales"] - products["cost"]

    total_sales = products["sales"].sum()
    products["marketing"] = marketing_cost * products["sales"] / total_sales if total_sales else 0.0

    metrics: dict[str, float] = {}
    if settlement is not None:
        lines = history.lines.copy()
        order_sales = lines.groupby("order")["sales"].transform("sum")
        share = (lines["sales"] / order_sales.where(order_sales > 0, 1.0)).where(order_sales > 0, 0.0)
        so = settlement.orders.set_index("order")
        for col in ("commission", "infra", "shipping"):
            lines[col] = lines["order"].map(so[col]).fillna(0.0) * share
        lines["net"] = lines["sales"] - lines["commission"] - lines["infra"] - lines["shipping"]
        s = lines.groupby("title", as_index=False)[["commission", "infra", "shipping", "net"]].sum()
        products = products.drop(columns=["commission", "infra", "shipping", "net"], errors="ignore")
        products = products.merge(s, on="title", how="left")
    else:
        for col in ("commission", "infra", "shipping", "net"):
            products[col] = float("nan")
    products["net_profit"] = products["net"] - products["cost"] - products["marketing"]

    orders = int(history.lines["order"].nunique())
    units = float(products["units"].sum())
    priced = products["buy_price"].notna()
    metrics.update(
        {
            "orders": orders,
            "units": units,
            "sales": float(total_sales),
            "avg_order": float(total_sales / orders) if orders else 0.0,
            "units_per_order": units / orders if orders else 0.0,
            "cancelled_orders": history.cancelled_orders,
            "cancel_rate": history.cancelled_orders / history.total_orders * 100 if history.total_orders else 0.0,
            "cost": float(products["cost"].sum()),
            "cost_coverage": float(products.loc[priced, "sales"].sum() / total_sales * 100) if total_sales else 0.0,
            "gross_profit": float(products["gross_profit"].sum()),
            "marketing": float(marketing_cost),
        }
    )
    if settlement is not None:
        other = settlement.totals.get("other", 0.0)
        penalty = settlement.totals.get("penalty", 0.0)
        net_sum = float(products["net"].sum()) - penalty
        metrics.update(
            {
                "commission": float(products["commission"].sum()),
                "infra": float(products["infra"].sum()),
                "shipping": float(products["shipping"].sum()),
                "penalty": float(penalty),
                "other": float(other),
                "payout": net_sum + float(other),
                "net_profit": net_sum + float(other) - float(products["cost"].sum()) - float(marketing_cost),
            }
        )

    return MonthReport(
        name=name or history.period,
        history=history,
        products=products,
        metrics=metrics,
        settlement=settlement,
    )


def _pct_change(new: Any, old: Any) -> float | None:
    if pd.isna(new) or pd.isna(old) or not old:
        return None
    return (new - old) / abs(old) * 100


def compare_metrics(a: MonthReport, b: MonthReport) -> pd.DataFrame:
    rows = []
    for key, label in METRIC_LABELS.items():
        if key not in a.metrics or key not in b.metrics:
            continue
        va, vb = a.metrics[key], b.metrics[key]
        rows.append({"شاخص": label, a.name: va, b.name: vb, "تغییر ٪": _pct_change(vb, va)})
    return pd.DataFrame(rows)


def compare_products(a: MonthReport, b: MonthReport) -> pd.DataFrame:
    left = a.products[["title", "units", "sales"]].rename(columns={"units": "units_a", "sales": "sales_a"})
    right = b.products[["title", "units", "sales"]].rename(columns={"units": "units_b", "sales": "sales_b"})
    m = left.merge(right, on="title", how="outer").fillna(0.0)
    m["units_change"] = m.apply(lambda r: _pct_change(r["units_b"], r["units_a"]), axis=1)
    m["sales_change"] = m.apply(lambda r: _pct_change(r["sales_b"], r["sales_a"]), axis=1)
    m = m.rename(
        columns={
            "title": "کالا",
            "units_a": f"تعداد {a.name}",
            "units_b": f"تعداد {b.name}",
            "sales_a": f"فروش {a.name}",
            "sales_b": f"فروش {b.name}",
            "units_change": "تغییر تعداد ٪",
            "sales_change": "تغییر فروش ٪",
        }
    )
    return m.sort_values(f"فروش {b.name}", ascending=False).reset_index(drop=True)


def compare_daily(a: MonthReport, b: MonthReport) -> pd.DataFrame:
    da = a.history.daily.assign(روز=lambda d: d["date"].str[-2:]).drop(columns="date")
    db = b.history.daily.assign(روز=lambda d: d["date"].str[-2:]).drop(columns="date")
    m = da.merge(db, on="روز", how="outer", suffixes=("_a", "_b")).fillna(0.0)
    m = m.rename(
        columns={
            "sales_a": f"فروش {a.name}",
            "sales_b": f"فروش {b.name}",
            "orders_a": f"سفارش {a.name}",
            "orders_b": f"سفارش {b.name}",
            "units_a": f"تعداد {a.name}",
            "units_b": f"تعداد {b.name}",
        }
    )
    return m.sort_values("روز").reset_index(drop=True)


def monthly_to_xlsx(sheets: Mapping[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            safe = re.sub(r"[\[\]:*?/\\]", "-", name)[:31]
            df.round(2).to_excel(writer, index=False, sheet_name=safe)
    buf.seek(0)
    return buf.getvalue()

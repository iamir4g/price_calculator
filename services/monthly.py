"""
Monthly sales report built from the Snappshop order history export (تاریخچه سفارشات).

Sales and units per product come from the order file. Costs come from the buy
prices you enter (خرج در رفته = قیمت خرید × تعداد فروش). If the settlement report
of the same month is given, real commission, infra fee, shipping and payout are
added. Marketing cost is an input (0 by default) and is spread over products by
sales share.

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
REQUIRED_ORDER_COLUMNS = (
    "نام محصول",
    "شماره سفارش",
    "تاریخ سفارش",
    "وضعیت",
    "نوع ارسال",
    "تعداد باقیمانده (مبنای محاسبه)",
    "تعداد لغو شده",
    "قیمت نهایی",
)

METRIC_LABELS = {
    "orders": "تعداد سفارش",
    "units": "تعداد فروش (عدد)",
    "sales": "جمع فروش",
    "avg_order": "میانگین مبلغ هر سفارش",
    "units_per_order": "میانگین عدد در هر سفارش",
    "cancelled_orders": "سفارش لغو شده",
    "cancel_rate": "نرخ لغو ٪",
    "cost": "خرج در رفته (قیمت خرید)",
    "cost_coverage": "پوشش قیمت خرید ٪ از فروش",
    "gross_profit": "سود ناخالص (فروش − خرید)",
    "marketing": "هزینه مارکتینگ",
    "commission": "کمیسیون",
    "infra": "زیرساخت",
    "shipping": "ارسال",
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
class OrderHistory:
    period: str
    lines: pd.DataFrame  # one row per sold line, cancelled orders excluded
    total_orders: int  # all orders in the file, including cancelled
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


def parse_order_history(file_bytes: bytes) -> OrderHistory:
    df = _read_orders(file_bytes)
    status = df["وضعیت"].astype(str).str.strip()
    cancelled = df[status == STATUS_CANCELLED]
    sold = df[status != STATUS_CANCELLED]

    lines = pd.DataFrame(
        {
            "order": sold["شماره سفارش"].map(_order_str),
            "date": sold["تاریخ سفارش"].astype(str).str[:10],
            "title": sold["نام محصول"].astype(str).str.strip(),
            "category": sold.get("دسته بندی", pd.Series("", index=sold.index)).astype(str).str.strip(),
            "shipping_type": sold["نوع ارسال"].astype(str).str.strip(),
            "units": _num(sold["تعداد باقیمانده (مبنای محاسبه)"]),
            "sales": _num(sold["قیمت نهایی"]),
        }
    ).reset_index(drop=True)

    daily = (
        lines.groupby("date")
        .agg(orders=("order", "nunique"), units=("units", "sum"), sales=("sales", "sum"))
        .reset_index()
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

    period = f"{lines['date'].min()} تا {lines['date'].max()}" if not lines.empty else ""
    return OrderHistory(
        period=period,
        lines=lines,
        total_orders=int(df["شماره سفارش"].map(_order_str).nunique()),
        cancelled_orders=int(cancelled["شماره سفارش"].map(_order_str).nunique()),
        cancelled_units=float(_num(df["تعداد لغو شده"]).sum()),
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
        s = settlement.products[["title", "commission", "infra", "shipping", "net"]]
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
        metrics.update(
            {
                "commission": float(products["commission"].sum()),
                "infra": float(products["infra"].sum()),
                "shipping": float(products["shipping"].sum()),
                "payout": float(products["net"].sum()),
                "net_profit": float(products["net_profit"].sum()),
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

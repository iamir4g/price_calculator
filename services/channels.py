"""
Payment methods and channel management for multi-shop multi-method pricing.

Each shop has multiple channels (Snappshop, Digikala, Site).
Each channel on the Site can use multiple payment methods (Snappay, Trebi, Direct).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any, Literal

from services.calculator import (
    DEFAULT_PRO_ORDER_SHARE_PCT,
    default_pro_fee_tiers,
    normalize_pro_fee_tiers,
)

ChannelType = Literal["snappshop", "digikala", "site"]
PaymentMethod = Literal["snappay", "trebi", "direct"]


@dataclass
class PaymentMethodConfig:
    """Configuration for a payment method (e.g., Snappay gateway on Site)."""
    id: str  # unique: "site_snappay", "site_trebi", "site_direct"
    name: str  # e.g., "اسنپ‌پی", "ترب‌پی", "درگاه مستقیم"
    channel: ChannelType  # which channel this method belongs to
    method: PaymentMethod  # payment method type
    
    # Pricing (all percentages)
    platform_fee_pct: float  # commission % of invoice (before VAT)
    vat_pct: float = 10.0  # VAT % on the commission
    shipping_fee_pct: float = 0.0  # additional fee on shipping amount
    fixed_fee_toman: float = 0.0  # fixed fee per order
    
    # Timing
    settlement_days: int = 60  # days until payout
    installments: int = 1  # number of installments
    
    # Status
    enabled: bool = True
    
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
    
    @staticmethod
    def from_dict(d: dict) -> PaymentMethodConfig:
        return PaymentMethodConfig(**d)


@dataclass
class ChannelConfig:
    """Configuration for a sales channel (Snappshop, Digikala, Site)."""
    id: ChannelType
    name: str
    
    # Infra fee (for Snappshop/Digikala)
    commission_pct: float = 0.0  # fallback when no per-category rate exists
    infra_fee_pct: float = 0.0
    vat_pct: float = 10.0  # VAT charged on the commission
    vat_on_infra: bool = True
    
    # Shipping config
    shipping_pct: float = 0.0
    shipping_floor_toman: float = 0.0
    shipping_ceiling_toman: float = 0.0
    
    # Site-specific: shipping threshold and cost
    free_shipping_threshold_toman: float = 5_000_000  # deliver free if order >= this
    shipping_cost_toman: float = 600_000  # our cost per shipment
    customer_shipping_cost_toman: float = 0.0  # customer pays this if below threshold
    
    # Profit target
    profit_pct: float = 11.0
    profit_basis: Literal["markup", "margin"] = "markup"  # markup: profit % of buy price, margin: % of sell price
    floor_profit_pct: float = 3.0  # warn when a manual price drops below this
    
    # Rounding
    rounding_toman: float = 1000.0

    # Snapp Pro order fee (Snappshop only): fixed fee per Pro order by order value
    pro_fee_enabled: bool = False
    pro_order_share_pct: float = DEFAULT_PRO_ORDER_SHARE_PCT
    pro_fee_tiers: list[dict[str, Any]] = field(default_factory=default_pro_fee_tiers)

    # Payment methods (for Site only)
    payment_methods: list[PaymentMethodConfig] = field(default_factory=list)
    reference_method_id: str = ""  # site price is solved from this method (worst case)
    
    # Status
    enabled: bool = True
    ready: bool = False  # ready for pricing (all rates configured)
    
    # Notes
    notes: str = ""
    
    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["payment_methods"] = [m.to_dict() for m in self.payment_methods]
        return d
    
    @staticmethod
    def from_dict(d: dict) -> ChannelConfig:
        data = dict(d)
        payment_methods = [
            PaymentMethodConfig.from_dict(m)
            for m in data.pop("payment_methods", [])
        ]
        data["pro_fee_enabled"] = bool(data.get("pro_fee_enabled", False))
        try:
            share = float(data.get("pro_order_share_pct", DEFAULT_PRO_ORDER_SHARE_PCT))
        except (TypeError, ValueError):
            share = DEFAULT_PRO_ORDER_SHARE_PCT
        data["pro_order_share_pct"] = min(max(share, 0.0), 100.0)
        data["pro_fee_tiers"] = normalize_pro_fee_tiers(data.get("pro_fee_tiers"))
        config = ChannelConfig(**data)
        config.payment_methods = payment_methods
        return config


class ChannelsStore:
    """Load / save channel and payment method configurations per shop."""
    
    def __init__(self, shop_data_path: Path) -> None:
        self.path = shop_data_path / "channels.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        
        if not self.path.exists():
            self._write(self._seed())
        self._data = self._read()
    
    def _seed(self) -> dict[str, Any]:
        """Create default channels: Snappshop, Digikala, Site."""
        return {
            "channels": [
                {
                    "id": "snappshop",
                    "name": "اسنپ شاپ",
                    "infra_fee_pct": 0.6,
                    "vat_pct": 10.0,
                    "vat_on_infra": True,
                    "shipping_pct": 7.0,
                    "shipping_floor_toman": 30000.0,
                    "shipping_ceiling_toman": 190000.0,
                    "profit_pct": 11.0,
                    "profit_basis": "markup",
                    "rounding_toman": 1000.0,
                    "pro_fee_enabled": True,
                    "pro_order_share_pct": DEFAULT_PRO_ORDER_SHARE_PCT,
                    "pro_fee_tiers": default_pro_fee_tiers(),
                    "enabled": True,
                    "ready": True,
                    "payment_methods": [],
                },
                {
                    "id": "digikala",
                    "name": "دیجی کالا",
                    "infra_fee_pct": 0.0,
                    "vat_pct": 10.0,
                    "vat_on_infra": True,
                    "shipping_pct": 0.0,
                    "shipping_floor_toman": 0.0,
                    "shipping_ceiling_toman": 0.0,
                    "profit_pct": 10.0,
                    "profit_basis": "markup",
                    "rounding_toman": 1000.0,
                    "enabled": True,
                    "ready": False,
                    "payment_methods": [],
                    "notes": "تنظیم نشده",
                },
                {
                    "id": "site",
                    "name": "سایت",
                    "infra_fee_pct": 0.0,
                    "vat_on_infra": False,
                    "shipping_pct": 0.0,
                    "shipping_floor_toman": 0.0,
                    "shipping_ceiling_toman": 0.0,
                    "free_shipping_threshold_toman": 5_000_000,
                    "shipping_cost_toman": 600_000,
                    "customer_shipping_cost_toman": 0.0,
                    "profit_pct": 13.0,
                    "profit_basis": "markup",
                    "rounding_toman": 1000.0,
                    "enabled": True,
                    "ready": True,
                    "payment_methods": [
                        {
                            "id": "site_snappay",
                            "name": "اسنپ‌پی",
                            "channel": "site",
                            "method": "snappay",
                            "platform_fee_pct": 13.0,
                            "vat_pct": 10.0,
                            "shipping_fee_pct": 0.0,
                            "fixed_fee_toman": 0.0,
                            "settlement_days": 60,
                            "installments": 1,
                            "enabled": True,
                        },
                        {
                            "id": "site_trebi",
                            "name": "ترب‌پی",
                            "channel": "site",
                            "method": "trebi",
                            "platform_fee_pct": 6.0,
                            "vat_pct": 10.0,
                            "shipping_fee_pct": 0.0,
                            "fixed_fee_toman": 0.0,
                            "settlement_days": 30,
                            "installments": 4,
                            "enabled": True,
                        },
                        {
                            "id": "site_direct",
                            "name": "درگاه مستقیم",
                            "channel": "site",
                            "method": "direct",
                            "platform_fee_pct": 0.0,
                            "vat_pct": 0.0,
                            "shipping_fee_pct": 0.0,
                            "fixed_fee_toman": 0.0,
                            "settlement_days": 0,
                            "installments": 1,
                            "enabled": True,
                        },
                    ],
                    "reference_method_id": "site_snappay",
                },
            ]
        }
    
    def _read(self) -> dict[str, Any]:
        with self.path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        for channel in data.get("channels", []):
            # Existing Snappshop config created before the Pro fee rollout.
            if "pro_fee_enabled" not in channel and channel.get("id") == "snappshop":
                channel["pro_fee_enabled"] = True
            channel.setdefault("pro_order_share_pct", DEFAULT_PRO_ORDER_SHARE_PCT)
            if "pro_fee_tiers" not in channel:
                channel["pro_fee_tiers"] = default_pro_fee_tiers()
        return data
    
    def _write(self, data: dict[str, Any]) -> None:
        with self.path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    
    def save(self) -> None:
        self._write(self._data)
    
    def reload(self) -> None:
        self._data = self._read()
    
    def list_channels(self) -> list[ChannelConfig]:
        return [ChannelConfig.from_dict(c) for c in self._data.get("channels", [])]
    
    def get_channel(self, channel_id: ChannelType) -> ChannelConfig | None:
        for c in self._data.get("channels", []):
            if c["id"] == channel_id:
                return ChannelConfig.from_dict(c)
        return None
    
    def upsert_channel(self, channel: ChannelConfig) -> ChannelConfig:
        """Update or insert a channel."""
        replaced = False
        for idx, existing in enumerate(self._data.get("channels", [])):
            if existing["id"] == channel.id:
                self._data["channels"][idx] = channel.to_dict()
                replaced = True
                break
        
        if not replaced:
            if "channels" not in self._data:
                self._data["channels"] = []
            self._data["channels"].append(channel.to_dict())
        
        self.save()
        return channel
    
    def get_payment_method(self, method_id: str) -> PaymentMethodConfig | None:
        for c in self._data.get("channels", []):
            for m in c.get("payment_methods", []):
                if m["id"] == method_id:
                    return PaymentMethodConfig.from_dict(m)
        return None

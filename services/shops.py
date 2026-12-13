"""
Multi-shop management: each shop has its own catalog, channels, rates, and prices.
"""

from __future__ import annotations

import json
import uuid
from copy import deepcopy
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SHOPS_PATH = PROJECT_ROOT / "data" / "shops"
DEFAULT_SHOPS_INDEX = DEFAULT_SHOPS_PATH / "index.json"


@dataclass
class ShopProfile:
    """Single shop configuration."""
    id: str
    name: str
    brand: str
    partner_discount_pct: float = 7.0  # default: 7% off list price
    active_channel: str = "snappshop"  # active tab in product view
    
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
    
    @staticmethod
    def from_dict(d: dict) -> ShopProfile:
        return ShopProfile(**d)


class ShopsStore:
    """Load / save / CRUD shops on disk."""
    
    def __init__(self, path: Path | None = None) -> None:
        self.base_path = Path(path) if path else DEFAULT_SHOPS_PATH
        self.index_path = self.base_path / "index.json"
        self.base_path.mkdir(parents=True, exist_ok=True)
        
        if not self.index_path.exists():
            self._write_index(self._seed())
        self._data = self._read_index()
    
    def _seed(self) -> dict[str, Any]:
        """Create initial shop: طلوع لاله زار (Tolou Laleh Zar)."""
        shop_id = "tolou-laleh-zar"
        return {
            "active_shop_id": shop_id,
            "shops": [
                {
                    "id": shop_id,
                    "name": "طلوع لاله زار",
                    "brand": "Pars Shoa Toos",
                    "partner_discount_pct": 7.0,
                    "active_channel": "snappshop",
                }
            ]
        }
    
    def _read_index(self) -> dict[str, Any]:
        with self.index_path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    
    def _write_index(self, data: dict[str, Any]) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        with self.index_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    
    def reload(self) -> None:
        self._data = self._read_index()
    
    def save(self) -> None:
        self._write_index(self._data)
    
    @property
    def data(self) -> dict[str, Any]:
        return self._data
    
    def list_shops(self) -> list[dict[str, Any]]:
        return deepcopy(self._data.get("shops", []))
    
    def get_shop(self, shop_id: str) -> ShopProfile | None:
        for s in self._data.get("shops", []):
            if s["id"] == shop_id:
                return ShopProfile.from_dict(s)
        return None
    
    def get_active_shop(self) -> ShopProfile | None:
        shop_id = self._data.get("active_shop_id")
        if shop_id:
            return self.get_shop(shop_id)
        return None
    
    def set_active_shop(self, shop_id: str) -> None:
        if not self.get_shop(shop_id):
            raise ValueError(f"فروشگاه یافت نشد: {shop_id}")
        self._data["active_shop_id"] = shop_id
        self.save()
    
    def upsert_shop(self, shop: ShopProfile) -> ShopProfile:
        """Create or update a shop. Returns the saved copy."""
        if not shop.id:
            shop.id = f"shop-{uuid.uuid4().hex[:8]}"
        
        replaced = False
        for idx, existing in enumerate(self._data.get("shops", [])):
            if existing["id"] == shop.id:
                self._data["shops"][idx] = shop.to_dict()
                replaced = True
                break
        
        if not replaced:
            if "shops" not in self._data:
                self._data["shops"] = []
            self._data["shops"].append(shop.to_dict())
            if not self._data.get("active_shop_id"):
                self._data["active_shop_id"] = shop.id
        
        self.save()
        return deepcopy(shop)
    
    def delete_shop(self, shop_id: str) -> None:
        shops = self._data.get("shops", [])
        if len(shops) <= 1:
            raise ValueError("حداقل یک فروشگاه باید باقی بماند.")
        
        new_list = [s for s in shops if s["id"] != shop_id]
        if len(new_list) == len(shops):
            raise ValueError(f"فروشگاه یافت نشد: {shop_id}")
        
        self._data["shops"] = new_list
        if self._data.get("active_shop_id") == shop_id:
            self._data["active_shop_id"] = new_list[0]["id"]
        self.save()
    
    def duplicate_shop(self, shop_id: str, new_name: str | None = None) -> ShopProfile:
        """Clone a shop with a new ID and name."""
        source = self.get_shop(shop_id)
        if not source:
            raise ValueError(f"فروشگاه یافت نشد: {shop_id}")
        
        copy = deepcopy(source)
        copy.id = f"shop-{uuid.uuid4().hex[:8]}"
        copy.name = new_name or f"{source.name} (کپی)"
        
        return self.upsert_shop(copy)
    
    def shop_data_path(self, shop_id: str) -> Path:
        """Return the data directory for a shop."""
        return self.base_path / shop_id

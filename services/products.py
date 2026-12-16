"""
Product catalog: CSV-based persistent storage and querying.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
import hashlib

from services.pricelist import ParsedVariant


@dataclass
class Product:
    id: str  # unique: PST-0001, PST-0002, ...
    code: str  # manufacturer code (3-6 digits), may be empty or duplicate
    title: str
    color: str
    category: str = "lamp-string-lights"  # for now, all from the same PDF
    list_price: float = 0.0
    buy_price_pct_off: float = 7.0  # 7% off list by default
    final_price_snappshop: float = 0.0  # calculated / manual
    final_price_digikala: float = 0.0
    final_price_site: float = 0.0
    status: str = "available"  # available, coming_soon, unknown, inactive
    pack_qty: int = 100
    unit: str = "عدد"
    source_page: int = 0
    source_file: str = ""
    notes: str = ""
    
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
    
    @staticmethod
    def from_dict(d: dict) -> Product:
        return Product(**d)
    
    @property
    def buy_price(self) -> float:
        return round(self.list_price * (1.0 - self.buy_price_pct_off / 100.0), 2)


class ProductsStore:
    """Load, save, and query products (CSV-based)."""
    
    FIELDNAMES = [
        "id", "code", "title", "color", "category",
        "list_price", "buy_price_pct_off",
        "final_price_snappshop", "final_price_digikala", "final_price_site",
        "status", "pack_qty", "unit", "source_page", "source_file", "notes"
    ]
    
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else Path("data/products.csv")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        
        if self.path.exists():
            self._data = self._read()
        else:
            self._data = {}
    
    def _read(self) -> dict[str, Product]:
        data = {}
        with self.path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                # Convert numeric fields
                row["list_price"] = float(row.get("list_price", 0))
                row["buy_price_pct_off"] = float(row.get("buy_price_pct_off", 7))
                row["final_price_snappshop"] = float(row.get("final_price_snappshop", 0))
                row["final_price_digikala"] = float(row.get("final_price_digikala", 0))
                row["final_price_site"] = float(row.get("final_price_site", 0))
                row["pack_qty"] = int(row.get("pack_qty", 100))
                row["source_page"] = int(row.get("source_page", 0))
                p = Product.from_dict(row)
                data[p.id] = p
        return data
    
    def save(self) -> None:
        with self.path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=self.FIELDNAMES)
            writer.writeheader()
            for p in sorted(self._data.values(), key=lambda x: x.id):
                writer.writerow(p.to_dict())
    
    def list_products(self) -> list[Product]:
        return list(self._data.values())
    
    def next_id(self) -> str:
        """Return the next free ``PST-00001`` identifier."""
        numbers = []
        for product in self._data.values():
            parts = product.id.split("-")
            if len(parts) == 2 and parts[1].isdigit():
                numbers.append(int(parts[1]))
        return f"PST-{max(numbers, default=0) + 1:05d}"
    
    def get_product(self, product_id: str) -> Product | None:
        return self._data.get(product_id)
    
    def search(self, query: str, fields: list[str] | None = None) -> list[Product]:
        """Full-text search in given fields (or title, color, code by default)."""
        q = query.lower().strip()
        if not q:
            return []
        fields = fields or ["title", "color", "code"]
        results = []
        for p in self._data.values():
            for field in fields:
                if hasattr(p, field):
                    val = str(getattr(p, field, "")).lower()
                    if q in val:
                        results.append(p)
                        break
        return results
    
    def upsert(self, product: Product) -> Product:
        """Add or update a product."""
        self._data[product.id] = product
        self.save()
        return product
    
    def delete(self, product_id: str) -> None:
        if product_id in self._data:
            del self._data[product_id]
            self.save()
    
    def import_from_parse(self, variants: list[ParsedVariant]) -> int:
        """Import variants from parse report. Assign new IDs to new variants."""
        next_num = max(
            (int(p.id.split("-")[1]) for p in self._data.values() if "-" in p.id),
            default=0,
        ) + 1
        count = 0
        for v in variants:
            # Check if already exists (by code, title, color)
            existing = next(
                (p for p in self._data.values()
                 if p.code == v.code and p.title == v.title and p.color == v.color),
                None,
            )
            if existing:
                # Update price if available
                if v.price:
                    existing.list_price = v.price
                existing.status = v.status
                existing.source_page = v.page
                count += 1
            else:
                new_id = f"PST-{next_num:05d}"
                next_num += 1
                p = Product(
                    id=new_id,
                    code=v.code,
                    title=v.title,
                    color=v.color,
                    list_price=v.price or 0.0,
                    status=v.status,
                    pack_qty=int(v.qty) if v.qty.isdigit() else 100,
                    unit=v.unit or "عدد",
                    source_page=v.page,
                    source_file="pricelistgroup-toos-valla-14050911.pdf",
                )
                self._data[new_id] = p
                count += 1
        self.save()
        return count

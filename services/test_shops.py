"""Tests for per-shop business creation and isolated setup files."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.catalog import load_category_names, load_category_rates
from services.products import Product, ProductsStore
from services.settings import SettingsStore
from services.shops import ShopsStore


def _make_shop_with_data(tmp: str):
    store = ShopsStore(Path(tmp) / "shops")
    shop = store.create_shop(name="کسب‌وکار پایه", brand="برند پایه")
    data_dir = store.shop_data_path(shop.id)
    products = ProductsStore(data_dir / "products.csv")
    products.upsert(
        Product(
            id="PST-00001",
            code="100",
            title="محصول تست",
            color="سفید",
            list_price=100_000,
        )
    )
    settings = SettingsStore(data_dir / "platforms.json")
    settings.upsert_platform(
        {
            "id": "snappshop",
            "name": "اسنپ شاپ",
            "platform_fee_pct": 12.5,
            "pro_fee_enabled": True,
        }
    )
    return store, shop


def test_blank_shop_has_full_default_setup():
    with tempfile.TemporaryDirectory() as tmp:
        store = ShopsStore(Path(tmp) / "shops")
        shop = store.create_shop(name="کسب‌وکار جدید")
        data_dir = store.shop_data_path(shop.id)

        for name in ("products.csv", "channels.json", "category_rates.json", "platforms.json"):
            assert (data_dir / name).exists()

        assert ProductsStore(data_dir / "products.csv").list_products() == []
        rates = load_category_rates(data_dir / "category_rates.json")
        names = load_category_names(data_dir / "category_rates.json")
        assert rates["lamp-string-lights"]["snappshop"]["commission_pct"] == 9.0
        assert names["lamp-string-lights"]

        platforms = SettingsStore(data_dir / "platforms.json")
        snapp = platforms.get_platform("snappshop")
        assert snapp is not None
        assert snapp["pro_fee_enabled"] is True
        assert store.get_active_shop().id == shop.id


def test_copy_shop_copies_setup_and_optional_catalog_independently():
    with tempfile.TemporaryDirectory() as tmp:
        store, source = _make_shop_with_data(tmp)

        copied = store.create_shop(
            name="کپی کامل",
            source_shop_id=source.id,
            copy_catalog=True,
        )
        copied_dir = store.shop_data_path(copied.id)
        source_dir = store.shop_data_path(source.id)

        copied_products = ProductsStore(copied_dir / "products.csv")
        assert [p.title for p in copied_products.list_products()] == ["محصول تست"]

        copied_settings = SettingsStore(copied_dir / "platforms.json")
        assert copied_settings.get_platform("snappshop")["platform_fee_pct"] == 12.5

        # Changing the copied shop's platform settings must not touch the source.
        copied_settings.upsert_platform(
            {"id": "snappshop", "name": "اسنپ شاپ", "platform_fee_pct": 4.0}
        )
        source_settings = SettingsStore(source_dir / "platforms.json")
        assert source_settings.get_platform("snappshop")["platform_fee_pct"] == 12.5

        empty_copy = store.create_shop(
            name="کپی بدون کاتالوگ",
            source_shop_id=source.id,
            copy_catalog=False,
        )
        empty_dir = store.shop_data_path(empty_copy.id)
        assert ProductsStore(empty_dir / "products.csv").list_products() == []
        assert (empty_dir / "channels.json").exists()
        assert (empty_dir / "platforms.json").exists()
        assert copied.brand == "برند پایه"


def test_update_and_delete_shop_removes_its_data():
    with tempfile.TemporaryDirectory() as tmp:
        store, first = _make_shop_with_data(tmp)
        second_dir = store.shop_data_path(
            store.create_shop(name="دوم", source_shop_id=first.id).id
        )

        updated = store.update_shop_details(first.id, "نام تازه", "برند تازه")
        assert updated.name == "نام تازه"
        assert updated.brand == "برند تازه"

        store.delete_shop(first.id)
        assert store.get_shop(first.id) is None
        assert not store.shop_data_path(first.id).exists()
        assert second_dir.exists()
        assert store.get_active_shop() is not None

        with tempfile.TemporaryDirectory() as tmp2:
            only_store = ShopsStore(Path(tmp2) / "shops")
            only_id = only_store.get_active_shop().id
            try:
                only_store.delete_shop(only_id)
            except ValueError:
                pass
            else:
                raise AssertionError("last shop must not be deletable")

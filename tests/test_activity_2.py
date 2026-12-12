import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from activity_2 import main


SEED_ROWS = [
    {
        "product_id": "201",
        "product_name": "Keyboard",
        "category": "Accessories",
        "unit_price": "800",
        "quantity": "15",
        "reorder_level": "5",
    },
    {
        "product_id": "202",
        "product_name": "Mouse",
        "category": "Accessories",
        "unit_price": "450",
        "quantity": "4",
        "reorder_level": "5",
    },
    {
        "product_id": "203",
        "product_name": "Monitor",
        "category": "Displays",
        "unit_price": "9500",
        "quantity": "8",
        "reorder_level": "2",
    },
]


class InventoryApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.csv_path = Path(self.temp_dir.name) / "inventory.csv"

        self.csv_path_patch = patch.object(main, "CSV_PATH", self.csv_path)
        self.csv_path_patch.start()
        self.addCleanup(self.csv_path_patch.stop)

        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

        self.startup_header = self.csv_path.read_text(encoding="utf-8").splitlines()[0]
        main.write_rows(SEED_ROWS)

    def test_lists_all_products(self) -> None:
        response = self.client.get("/products")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["product_id"] for row in response.json()], [201, 202, 203])

    def test_filters_low_stock_products(self) -> None:
        response = self.client.get("/products", params={"low_stock": "true"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["product_id"] for row in response.json()], [202])

    def test_creates_valid_product(self) -> None:
        response = self.client.post(
            "/products",
            json={
                "product_name": "Webcam",
                "category": "Accessories",
                "unit_price": 2200,
                "quantity": 10,
                "reorder_level": 3,
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["product_id"], 204)
        self.assertEqual(response.json()["unit_price"], 2200)
        self.assertEqual(response.json()["quantity"], 10)

    def test_rejects_duplicate_product_name_case_insensitively(self) -> None:
        response = self.client.post(
            "/products",
            json={
                "product_name": "KEYBOARD",
                "category": "Accessories",
                "unit_price": 100,
                "quantity": 1,
                "reorder_level": 0,
            },
        )

        self.assertEqual(response.status_code, 409)

    def test_rejects_negative_quantity_without_writing(self) -> None:
        before = self.csv_path.read_text(encoding="utf-8")

        response = self.client.post(
            "/products",
            json={
                "product_name": "Invalid Product",
                "category": "Accessories",
                "unit_price": 20,
                "quantity": -1,
                "reorder_level": 0,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.csv_path.read_text(encoding="utf-8"), before)

    def test_sale_reduces_stock_and_returns_total(self) -> None:
        response = self.client.post("/products/201/sell", json={"quantity": 3})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "product_id": 201,
                "sold_quantity": 3,
                "remaining_quantity": 12,
                "total_amount": 2400,
            },
        )
        self.assertEqual(self.client.get("/products/201").json()["quantity"], 12)

    def test_rejects_oversale_without_changing_stock_or_csv(self) -> None:
        before = self.csv_path.read_text(encoding="utf-8")

        response = self.client.post("/products/202/sell", json={"quantity": 5})

        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.csv_path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.client.get("/products/202").json()["quantity"], 4)

    def test_restock_adds_to_existing_quantity(self) -> None:
        response = self.client.post("/products/202/restock", json={"quantity": 10})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"product_id": 202, "added_quantity": 10, "new_quantity": 14},
        )
        self.assertEqual(self.client.get("/products/202").json()["quantity"], 14)

    def test_put_replaces_and_patch_changes_only_price(self) -> None:
        replaced = self.client.put(
            "/products/201",
            json={
                "product_name": "Keyboard Pro",
                "category": "Input Devices",
                "unit_price": 1250,
                "quantity": 8,
                "reorder_level": 2,
            },
        )
        self.assertEqual(replaced.status_code, 200)
        self.assertEqual(replaced.json()["quantity"], 8)

        patched = self.client.patch("/products/201", json={"unit_price": 1300})

        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["unit_price"], 1300)
        for field, expected in {
            "product_id": 201,
            "product_name": "Keyboard Pro",
            "category": "Input Devices",
            "quantity": 8,
            "reorder_level": 2,
        }.items():
            self.assertEqual(patched.json()[field], expected)

    def test_delete_requires_zero_quantity(self) -> None:
        before = self.csv_path.read_text(encoding="utf-8")

        rejected = self.client.delete("/products/201")

        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(self.csv_path.read_text(encoding="utf-8"), before)

        zeroed = self.client.patch("/products/201", json={"quantity": 0})
        self.assertEqual(zeroed.status_code, 200)
        deleted = self.client.delete("/products/201")

        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get("/products/201").status_code, 404)

    def test_startup_creates_csv_with_exact_header(self) -> None:
        self.assertEqual(
            self.startup_header,
            "product_id,product_name,category,unit_price,quantity,reorder_level",
        )


if __name__ == "__main__":
    unittest.main()

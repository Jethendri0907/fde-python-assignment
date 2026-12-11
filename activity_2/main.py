from __future__ import annotations

import csv
import threading
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import AsyncIterator, Optional

from fastapi import FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field, StrictInt


CSV_PATH = Path(__file__).with_name("inventory.csv")
FIELDNAMES = [
    "product_id",
    "product_name",
    "category",
    "unit_price",
    "quantity",
    "reorder_level",
]
TWO_PLACES = Decimal("0.01")
lock = threading.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    with lock:
        ensure_csv()
    yield


app = FastAPI(
    title="Inventory and Stock API",
    description="A CSV-backed product and stock management API.",
    version="1.0.0",
    lifespan=lifespan,
)


class ProductFields(BaseModel):
    product_name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    unit_price: Decimal = Field(gt=0)
    quantity: StrictInt = Field(ge=0)
    reorder_level: StrictInt = Field(ge=0)

    class Config:
        extra = "forbid"


class ProductPatch(BaseModel):
    product_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    category: Optional[str] = Field(default=None, min_length=1, max_length=100)
    unit_price: Optional[Decimal] = Field(default=None, gt=0)
    quantity: Optional[StrictInt] = Field(default=None, ge=0)
    reorder_level: Optional[StrictInt] = Field(default=None, ge=0)

    class Config:
        extra = "forbid"


class StockChange(BaseModel):
    quantity: StrictInt = Field(gt=0)

    class Config:
        extra = "forbid"


def ensure_csv() -> None:
    if not CSV_PATH.exists():
        CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        with CSV_PATH.open("w", newline="", encoding="utf-8") as file:
            csv.DictWriter(file, fieldnames=FIELDNAMES).writeheader()


def read_rows() -> list[dict[str, str]]:
    ensure_csv()
    with CSV_PATH.open("r", newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != FIELDNAMES:
            raise RuntimeError(
                f"{CSV_PATH} must have CSV columns in this order: "
                f"{','.join(FIELDNAMES)}"
            )
        return list(reader)


def write_rows(rows: list[dict[str, str]]) -> None:
    ensure_csv()
    temporary = CSV_PATH.with_suffix(".csv.tmp")
    with temporary.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(CSV_PATH)


def counter_path() -> Path:
    return CSV_PATH.with_name("product_id.counter")


def persist_next_id(value: int) -> None:
    path = counter_path()
    temporary = path.with_suffix(".counter.tmp")
    temporary.write_text(f"{value}\n", encoding="utf-8")
    temporary.replace(path)


def next_id(rows: list[dict[str, str]]) -> int:
    highest = 0
    for row in rows:
        try:
            highest = max(highest, int(row["product_id"]))
        except (KeyError, TypeError, ValueError):
            continue

    path = counter_path()
    stored_next = highest + 1
    if path.exists():
        try:
            counter_value = int(path.read_text(encoding="utf-8").strip())
        except ValueError as exc:
            raise RuntimeError(f"Invalid product ID counter in {path}") from exc
        stored_next = max(stored_next, counter_value)

    persist_next_id(stored_next + 1)
    return stored_next


def product_from_row(row: dict[str, str]) -> dict[str, object]:
    try:
        product_id = int(row["product_id"])
        product_name = row["product_name"]
        category = row["category"]
        unit_price = Decimal(row["unit_price"])
        quantity = int(row["quantity"])
        reorder_level = int(row["reorder_level"])
    except (KeyError, ValueError, InvalidOperation) as exc:
        raise RuntimeError(f"Invalid product row in {CSV_PATH}: {row}") from exc

    try:
        has_valid_price_precision = (
            unit_price == unit_price.quantize(TWO_PLACES)
        )
    except InvalidOperation as exc:
        raise RuntimeError(f"Invalid product row in {CSV_PATH}: {row}") from exc
    if (
        not product_name.strip()
        or not category.strip()
        or not unit_price.is_finite()
        or unit_price <= 0
        or not has_valid_price_precision
        or quantity < 0
        or reorder_level < 0
    ):
        raise RuntimeError(f"Invalid product row in {CSV_PATH}: {row}")

    return {
        "product_id": product_id,
        "product_name": product_name,
        "category": category,
        "unit_price": decimal_as_json_number(unit_price),
        "quantity": quantity,
        "reorder_level": reorder_level,
    }


def decimal_as_json_number(value: Decimal) -> int | float:
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def normalized_product(values: ProductFields | dict[str, object]) -> dict[str, str]:
    if isinstance(values, ProductFields):
        fields = values.model_dump()
    else:
        fields = values

    product_name = str(fields["product_name"]).strip()
    category = str(fields["category"]).strip()
    if not product_name or not category:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="product_name and category cannot be empty",
        )

    try:
        unit_price = Decimal(str(fields["unit_price"]))
        rounded_price = unit_price.quantize(TWO_PLACES)
    except (InvalidOperation, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="unit_price must be greater than 0 with at most two decimal places",
        ) from exc
    if (
        not unit_price.is_finite()
        or unit_price <= 0
        or unit_price != rounded_price
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="unit_price must be greater than 0 with at most two decimal places",
        )

    return {
        "product_name": product_name,
        "category": category,
        "unit_price": format(rounded_price, ".2f"),
        "quantity": str(fields["quantity"]),
        "reorder_level": str(fields["reorder_level"]),
    }


def assert_unique_name(
    rows: list[dict[str, str]], name: str, *, exclude_id: Optional[str] = None
) -> None:
    name_key = name.casefold()
    if any(
        row["product_name"].strip().casefold() == name_key
        and row["product_id"] != exclude_id
        for row in rows
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="product_name is already used by another product",
        )


def product_is_low_stock(product: dict[str, object]) -> bool:
    return int(product["quantity"]) <= int(product["reorder_level"])


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": "Inventory and Stock API",
        "docs": "/docs",
        "health": "/health",
        "products": "/products",
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/products")
def list_products(
    category: Optional[str] = Query(default=None),
    low_stock: Optional[bool] = Query(default=None),
) -> list[dict[str, object]]:
    with lock:
        products = [product_from_row(row) for row in read_rows()]

    if category is not None:
        category_key = category.strip().casefold()
        products = [
            product
            for product in products
            if str(product["category"]).casefold() == category_key
        ]
    if low_stock is not None:
        products = [
            product
            for product in products
            if product_is_low_stock(product) is low_stock
        ]
    return products


@app.get("/products/{product_id}")
def get_product(product_id: int) -> dict[str, object]:
    with lock:
        rows = read_rows()
    for row in rows:
        if row["product_id"] == str(product_id):
            return product_from_row(row)
    raise HTTPException(status_code=404, detail="Product not found")


@app.post("/products", status_code=status.HTTP_201_CREATED)
def create_product(payload: ProductFields) -> dict[str, object]:
    values = normalized_product(payload)
    with lock:
        rows = read_rows()
        assert_unique_name(rows, values["product_name"])
        row = {"product_id": str(next_id(rows)), **values}
        rows.append(row)
        write_rows(rows)
    return product_from_row(row)


@app.put("/products/{product_id}")
def replace_product(product_id: int, payload: ProductFields) -> dict[str, object]:
    values = normalized_product(payload)
    with lock:
        rows = read_rows()
        for index, current in enumerate(rows):
            if current["product_id"] != str(product_id):
                continue
            assert_unique_name(
                rows, values["product_name"], exclude_id=current["product_id"]
            )
            row = {"product_id": current["product_id"], **values}
            rows[index] = row
            write_rows(rows)
            return product_from_row(row)
    raise HTTPException(status_code=404, detail="Product not found")


@app.patch("/products/{product_id}")
def update_product(
    product_id: int, payload: ProductPatch
) -> dict[str, object]:
    updates = payload.model_dump(exclude_unset=True)
    if any(value is None for value in updates.values()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="updated fields cannot be null",
        )

    with lock:
        rows = read_rows()
        for index, current in enumerate(rows):
            if current["product_id"] != str(product_id):
                continue
            existing = product_from_row(current)
            candidate = {
                "product_name": existing["product_name"],
                "category": existing["category"],
                "unit_price": existing["unit_price"],
                "quantity": existing["quantity"],
                "reorder_level": existing["reorder_level"],
            }
            candidate.update(updates)
            values = normalized_product(candidate)
            assert_unique_name(
                rows, values["product_name"], exclude_id=current["product_id"]
            )
            row = {"product_id": current["product_id"], **values}
            rows[index] = row
            write_rows(rows)
            return product_from_row(row)
    raise HTTPException(status_code=404, detail="Product not found")


@app.delete(
    "/products/{product_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_product(product_id: int) -> None:
    with lock:
        rows = read_rows()
        for index, row in enumerate(rows):
            if row["product_id"] != str(product_id):
                continue
            product = product_from_row(row)
            if product["quantity"] != 0:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Product can be deleted only when quantity is 0",
                )
            write_rows(rows[:index] + rows[index + 1 :])
            return
    raise HTTPException(status_code=404, detail="Product not found")


@app.post("/products/{product_id}/sell")
def sell_product(product_id: int, payload: StockChange) -> dict[str, object]:
    with lock:
        rows = read_rows()
        for index, row in enumerate(rows):
            if row["product_id"] != str(product_id):
                continue
            product = product_from_row(row)
            quantity_to_sell = payload.quantity
            if quantity_to_sell > int(product["quantity"]):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Insufficient stock for this sale",
                )
            remaining_quantity = int(product["quantity"]) - quantity_to_sell
            row["quantity"] = str(remaining_quantity)
            rows[index] = row
            write_rows(rows)
            return {
                "product_id": int(product["product_id"]),
                "sold_quantity": quantity_to_sell,
                "remaining_quantity": remaining_quantity,
                "total_amount": decimal_as_json_number(
                    Decimal(str(product["unit_price"])) * quantity_to_sell
                ),
            }
    raise HTTPException(status_code=404, detail="Product not found")


@app.post("/products/{product_id}/restock")
def restock_product(product_id: int, payload: StockChange) -> dict[str, int]:
    with lock:
        rows = read_rows()
        for index, row in enumerate(rows):
            if row["product_id"] != str(product_id):
                continue
            product = product_from_row(row)
            new_quantity = int(product["quantity"]) + payload.quantity
            row["quantity"] = str(new_quantity)
            rows[index] = row
            write_rows(rows)
            return {
                "product_id": int(product["product_id"]),
                "added_quantity": payload.quantity,
                "new_quantity": new_quantity,
            }
    raise HTTPException(status_code=404, detail="Product not found")

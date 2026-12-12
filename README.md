# FastAPI CSV Activities

Two standalone FastAPI services are included. Both use CSV files for storage, so
no database server or external setup is required.

## Requirements

- Python 3.10 or newer
- `pip`

## Environment setup

```bash
cd fde-python-assignment
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

On Windows PowerShell, activate the environment with:

```powershell
.venv\Scripts\Activate.ps1
```

## Run the services

Enrollment API:

```bash
uvicorn activity_1.main:app --reload --port 8001
```

Inventory API:

```bash
uvicorn activity_2.main:app --reload --port 8002
```

Open the interactive API documentation at `http://localhost:8001/docs` and
`http://localhost:8002/docs`. Health checks are available at `/health`.

## Activity 1: Enrollment API

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/enrollments` | List enrollments; optionally filter with `course`, `status`, and/or `search` |
| `GET` | `/enrollments/{enrollment_id}` | Get one enrollment |
| `POST` | `/enrollments` | Create an enrollment |
| `PUT` | `/enrollments/{enrollment_id}` | Replace an enrollment |
| `PATCH` | `/enrollments/{enrollment_id}` | Partially update an enrollment |
| `DELETE` | `/enrollments/{enrollment_id}` | Delete an enrollment |

`GET /enrollments` accepts `course`, `status`, and `search` query parameters.
All supplied filters are combined (AND); `search` is a case-insensitive partial
match on the learner name.

Create fields: `student_name`, `email`, `course`, and `fee_paid`. New records
always start as `Active`. Allowed courses and total fees are `Python` (12000),
`Playwright` (15000), and `FastAPI` (10000). Allowed statuses are `Active`,
`Completed`, and `Cancelled`. Emails must be valid and unique, ignoring case,
across every row. `fee_paid` must be a non-negative integer no greater than the
selected course fee. An enrollment can be marked `Completed` only after full
payment, and a `Cancelled` enrollment cannot be reactivated.

`PUT` requires all editable fields (`student_name`, `email`, `course`,
`fee_paid`, and `status`). `PATCH` accepts any subset of these and leaves the
other fields unchanged. Both operations apply the same email, course, fee, and
status rules.

Example:

```bash
curl -X POST http://localhost:8001/enrollments \
  -H "Content-Type: application/json" \
  -d '{"student_name":"Divya","email":"divya@example.com","course":"FastAPI","fee_paid":5000}'
```

## Activity 2: Inventory API

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/products` | List products; optionally filter with exact `category` and `low_stock=true\|false` |
| `GET` | `/products/{product_id}` | Get one product |
| `POST` | `/products` | Create a product |
| `PUT` | `/products/{product_id}` | Replace all editable product fields |
| `PATCH` | `/products/{product_id}` | Partially update product fields |
| `DELETE` | `/products/{product_id}` | Delete only when quantity is zero |
| `POST` | `/products/{product_id}/sell` | Sell units if sufficient stock is available |
| `POST` | `/products/{product_id}/restock` | Add units to existing stock |

Product fields: `product_name`, `category`, `unit_price`, `quantity`, and
`reorder_level`. Names must be unique ignoring case; prices must be positive
with at most two decimal places; quantities and reorder levels must be
non-negative integers. Low stock means `quantity <= reorder_level`.

Sales and restocks take `{"quantity": integer}` with a positive integer.
Insufficient stock returns `409` without changing the CSV. Deletion also returns
`409` while quantity remains. `PUT` requires all five product fields; `PATCH`
changes only supplied fields.

Example:

```bash
curl -X POST http://localhost:8002/inventory \
  -H "Content-Type: application/json" \
  -d '{"product_name":"Webcam","category":"Accessories","unit_price":2200,"quantity":10,"reorder_level":3}'
```

## Run tests

Install the test client dependency and run the scenario tests:

```bash
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

The tests use temporary CSV files and leave the sample data unchanged.

## CSV design decisions

- [Activity 1 CSV](activity_1/enrollments.csv) uses the required column order:
  `enrollment_id,student_name,email,course,fee_paid,status`.
- [Activity 1 CSV](activity_1/enrollments.csv) stores IDs and fees as text
  because CSV has no native numeric types; the API exposes them as integers.
- [Activity 2 CSV](activity_2/inventory.csv) uses the required column order:
  `product_id,product_name,category,unit_price,quantity,reorder_level`.
- Headers are explicitly declared, rows are read in file order, and CSV writes
  replace the file atomically through a temporary file.
- Activity 1 stores the next enrollment ID in `activity_1/enrollment_id.counter`.
  This preserves monotonic numeric IDs across deletions and restarts; if the
  counter is behind existing CSV IDs, it advances past the largest existing ID.
- Activity 2 stores the next product ID in `activity_2/product_id.counter` so IDs
  are not reused after a deletion or restart.
- The in-process lock serializes CSV reads and writes within one service process.
- CSV values are parsed into numeric API values for calculations and responses.
- CSV replacement reduces the risk of partially written files, but the
  in-process lock cannot coordinate concurrent writes from multiple API worker
  processes. In production, use a transactional database with a unique
  constraints on enrollment email and product name, plus database-managed ID
  sequences, so concurrent requests cannot create duplicate records or IDs.

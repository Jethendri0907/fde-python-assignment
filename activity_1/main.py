from __future__ import annotations

import csv
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Optional

from fastapi import FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field, StrictInt


CSV_PATH = Path(__file__).with_name("enrollments.csv")
FIELDNAMES = [
    "enrollment_id",
    "student_name",
    "email",
    "course",
    "fee_paid",
    "status",
]
COURSE_FEES = {"Python": 12000, "Playwright": 15000, "FastAPI": 10000}
VALID_STATUSES = {"Active", "Completed", "Cancelled"}
EMAIL_PATTERN = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
lock = threading.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    with lock:
        ensure_csv()
    yield


app = FastAPI(
    title="Course Enrollment API",
    description="A CSV-backed course enrollment management API.",
    version="1.0.0",
    lifespan=lifespan,
)


class EnrollmentCreate(BaseModel):
    student_name: str = Field(min_length=1)
    email: str
    course: str
    fee_paid: StrictInt = Field(ge=0)

    class Config:
        extra = "forbid"


class EnrollmentReplace(EnrollmentCreate):
    status: str


class EnrollmentPatch(BaseModel):
    student_name: Optional[str] = Field(default=None, min_length=1)
    email: Optional[str] = None
    course: Optional[str] = None
    fee_paid: Optional[StrictInt] = Field(default=None, ge=0)
    status: Optional[str] = None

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
    return CSV_PATH.with_name("enrollment_id.counter")


def persist_next_id(value: int) -> None:
    path = counter_path()
    temporary = path.with_suffix(".counter.tmp")
    temporary.write_text(f"{value}\n", encoding="utf-8")
    temporary.replace(path)


def normalize_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="student_name cannot be empty",
        )
    return normalized


def normalize_email(value: str) -> str:
    normalized = value.strip()
    if not EMAIL_PATTERN.fullmatch(normalized):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="email must have a valid email format",
        )
    return normalized


def normalize_course(value: str) -> str:
    normalized = value.strip().casefold()
    for course in COURSE_FEES:
        if course.casefold() == normalized:
            return course
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"course must be one of: {', '.join(COURSE_FEES)}",
    )


def normalize_status(value: str) -> str:
    normalized = value.strip().casefold()
    for enrollment_status in VALID_STATUSES:
        if enrollment_status.casefold() == normalized:
            return enrollment_status
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"status must be one of: {', '.join(VALID_STATUSES)}",
    )


def validate_fee(fee_paid: int, course: str) -> int:
    if fee_paid < 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="fee_paid must be a non-negative integer",
        )
    if fee_paid > COURSE_FEES[course]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"fee_paid cannot exceed the {course} course fee "
            f"of {COURSE_FEES[course]}",
        )
    return fee_paid


def validate_enrollment(
    student_name: str, email: str, course: str, fee_paid: int, enrollment_status: str
) -> dict[str, str]:
    name = normalize_name(student_name)
    normalized_email = normalize_email(email)
    normalized_course = normalize_course(course)
    normalized_fee = validate_fee(fee_paid, normalized_course)
    normalized_status = normalize_status(enrollment_status)
    if normalized_status == "Completed" and normalized_fee != COURSE_FEES[
        normalized_course
    ]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="an enrollment can be Completed only when fee_paid equals "
            "the full course fee",
        )
    return {
        "student_name": name,
        "email": normalized_email,
        "course": normalized_course,
        "fee_paid": str(normalized_fee),
        "status": normalized_status,
    }


def assert_unique_email(
    rows: list[dict[str, str]], email: str, *, exclude_id: Optional[str] = None
) -> None:
    email_key = email.casefold()
    if any(
        row["email"].strip().casefold() == email_key
        and row["enrollment_id"] != exclude_id
        for row in rows
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="email is already used by an enrollment",
        )


def next_id(rows: list[dict[str, str]]) -> int:
    highest = 0
    for row in rows:
        try:
            highest = max(highest, int(row["enrollment_id"]))
        except (KeyError, TypeError, ValueError):
            continue
    path = counter_path()
    stored_next = highest + 1
    if path.exists():
        try:
            counter_value = int(path.read_text(encoding="utf-8").strip())
        except ValueError as exc:
            raise RuntimeError(f"Invalid enrollment ID counter in {path}") from exc
        stored_next = max(stored_next, counter_value)
    persist_next_id(stored_next + 1)
    return stored_next


def response_record(row: dict[str, str]) -> dict[str, object]:
    return {
        "enrollment_id": int(row["enrollment_id"]),
        "student_name": row["student_name"],
        "email": row["email"],
        "course": row["course"],
        "fee_paid": int(row["fee_paid"]),
        "status": row["status"],
    }


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": "Course Enrollment API",
        "docs": "/docs",
        "health": "/health",
        "enrollments": "/enrollments",
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/enrollments")
def list_enrollments(
    course: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    search: Optional[str] = Query(default=None),
) -> list[dict[str, object]]:
    with lock:
        rows = read_rows()
    if course:
        course_key = course.strip().casefold()
        rows = [row for row in rows if row["course"].casefold() == course_key]
    if status_filter:
        status_key = status_filter.strip().casefold()
        rows = [row for row in rows if row["status"].casefold() == status_key]
    if search:
        search_key = search.strip().casefold()
        rows = [
            row for row in rows if search_key in row["student_name"].casefold()
        ]
    return [response_record(row) for row in rows]


@app.get("/enrollments/{enrollment_id}")
def get_enrollment(enrollment_id: int) -> dict[str, object]:
    with lock:
        rows = read_rows()
    for row in rows:
        if row["enrollment_id"] == str(enrollment_id):
            return response_record(row)
    raise HTTPException(status_code=404, detail="Enrollment not found")


@app.post("/enrollments", status_code=status.HTTP_201_CREATED)
def create_enrollment(payload: EnrollmentCreate) -> dict[str, object]:
    values = validate_enrollment(
        payload.student_name, payload.email, payload.course, payload.fee_paid, "Active"
    )
    with lock:
        rows = read_rows()
        assert_unique_email(rows, values["email"])
        row = {"enrollment_id": str(next_id(rows)), **values}
        rows.append(row)
        write_rows(rows)
    return response_record(row)


@app.put("/enrollments/{enrollment_id}")
def replace_enrollment(
    enrollment_id: int, payload: EnrollmentReplace
) -> dict[str, object]:
    with lock:
        rows = read_rows()
        for index, current in enumerate(rows):
            if current["enrollment_id"] != str(enrollment_id):
                continue
            values = validate_enrollment(
                payload.student_name,
                payload.email,
                payload.course,
                payload.fee_paid,
                payload.status,
            )
            if current["status"].casefold() == "cancelled" and values[
                "status"
            ] != "Cancelled":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="a Cancelled enrollment cannot be reactivated",
                )
            assert_unique_email(
                rows, values["email"], exclude_id=current["enrollment_id"]
            )
            row = {"enrollment_id": current["enrollment_id"], **values}
            rows[index] = row
            write_rows(rows)
            return response_record(row)
    raise HTTPException(status_code=404, detail="Enrollment not found")


@app.patch("/enrollments/{enrollment_id}")
def update_enrollment(
    enrollment_id: int, payload: EnrollmentPatch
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
            if current["enrollment_id"] != str(enrollment_id):
                continue
            candidate = {
                "student_name": current["student_name"],
                "email": current["email"],
                "course": current["course"],
                "fee_paid": int(current["fee_paid"]),
                "status": current["status"],
            }
            candidate.update(updates)
            values = validate_enrollment(
                candidate["student_name"],
                candidate["email"],
                candidate["course"],
                candidate["fee_paid"],
                candidate["status"],
            )
            if current["status"].casefold() == "cancelled" and values[
                "status"
            ] != "Cancelled":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="a Cancelled enrollment cannot be reactivated",
                )
            assert_unique_email(
                rows, values["email"], exclude_id=current["enrollment_id"]
            )
            row = {"enrollment_id": current["enrollment_id"], **values}
            rows[index] = row
            write_rows(rows)
            return response_record(row)
    raise HTTPException(status_code=404, detail="Enrollment not found")


@app.delete(
    "/enrollments/{enrollment_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_enrollment(enrollment_id: int) -> None:
    with lock:
        rows = read_rows()
        kept = [row for row in rows if row["enrollment_id"] != str(enrollment_id)]
        if len(kept) == len(rows):
            raise HTTPException(status_code=404, detail="Enrollment not found")
        write_rows(kept)

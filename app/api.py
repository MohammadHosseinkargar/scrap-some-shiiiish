"""FastAPI service exposing the collected listings to Gaarazh.ir.

Existing routes, parameters and response shapes are kept unchanged; new
filters and the ``X-Total-Count`` header are additive.
"""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Query, Response
from sqlalchemy import desc, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import SessionLocal, init_db
from app.models import Car

log = logging.getLogger("dubicars.api")

app = FastAPI(title="DubiCars Used Cars API", version="1.1.0")


@app.on_event("startup")
def startup() -> None:
    try:
        init_db()
    except SQLAlchemyError as exc:  # keep the API up so /health can report it
        log.error("database initialization failed: %s", exc)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _serialize(car: Car, *, full: bool = False) -> dict:
    data = {
        "id": car.id,
        "source_id": car.source_id,
        "title": car.title,
        "make": car.make,
        "model": car.model,
        "year": car.year,
        "price": float(car.price) if car.price is not None else None,
        "currency": car.currency,
        "mileage_km": car.mileage_km,
        "transmission": car.transmission,
        "fuel_type": car.fuel_type,
        "body_type": car.body_type,
        "exterior_color": car.exterior_color,
        "interior_color": car.interior_color,
        "engine_capacity": car.engine_capacity,
        "cylinders": car.cylinders,
        "horsepower": car.horsepower,
        "location": car.location,
        "dealer_name": car.dealer_name,
        "listing_status": car.listing_status,
        "published_at": car.published_at,
        "listing_url": car.listing_url,
        "image_urls": car.image_urls,
        "description": car.description,
        "first_seen_at": car.first_seen_at,
        "last_seen_at": car.last_seen_at,
        "last_checked_at": car.last_checked_at,
    }
    if full:
        data["specifications"] = car.specifications
        data["dealer_info"] = car.dealer_info
        data["raw_data"] = car.raw_data
    return data


@app.get("/health")
def health() -> dict:
    database_ok = True
    try:
        with SessionLocal() as db:
            db.execute(select(1))
    except SQLAlchemyError:
        database_ok = False
    return {"status": "ok" if database_ok else "degraded", "database": database_ok}


@app.get("/cars")
def list_cars(
    response: Response,
    q: str | None = None,
    make: str | None = None,
    model: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    price_from: float | None = None,
    price_to: float | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    filters = []
    if q:
        filters.append(Car.title.ilike(f"%{q}%"))
    if make:
        filters.append(Car.make.ilike(f"%{make}%"))
    if model:
        filters.append(Car.model.ilike(f"%{model}%"))
    if year_from:
        filters.append(Car.year >= year_from)
    if year_to:
        filters.append(Car.year <= year_to)
    if price_from is not None:
        filters.append(Car.price >= price_from)
    if price_to is not None:
        filters.append(Car.price <= price_to)

    stmt = select(Car)
    count_stmt = select(func.count()).select_from(Car)
    for condition in filters:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(desc(Car.last_seen_at), desc(Car.id)).offset(offset).limit(limit)
    ).all()
    response.headers["X-Total-Count"] = str(total)
    return [_serialize(car) for car in rows]


@app.get("/cars/{car_id}")
def get_car(car_id: int, db: Session = Depends(get_db)):
    car = db.get(Car, car_id)
    if not car:
        return {"error": "not_found"}
    return _serialize(car, full=True)

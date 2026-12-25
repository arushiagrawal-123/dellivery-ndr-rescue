"""Shared pytest fixtures using isolated in-memory SQLite databases."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import Base
from backend.models import Shipment


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture()
def sample_shipment(db_session):
    shipment = Shipment(
        awb="DLVTEST10001",
        ndr_id="NDRTEST0001",
        brand="boAt",
        reason_code="CUSTOMER_NOT_REACHABLE",
        courier_remark="Phone switched off, no answer at door",
        attempt_no=1,
        payment_mode="COD",
        cod_amount=999.0,
        customer_name="Priya Nair",
        customer_phone="9876543210",
        customer_email="priya.nair@example.com",
        preferred_language="en",
        address_line1="42, Indiranagar 2nd Stage",
        address_city="Bengaluru",
        address_pincode="560038",
        tms_status="open",
        source="test",
    )
    db_session.add(shipment)
    db_session.commit()
    db_session.refresh(shipment)
    return shipment

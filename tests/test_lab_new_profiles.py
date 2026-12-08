"""Offline unit tests for new lab version profiles, fault knobs, and neutral metadata."""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from lab.common.faults import FaultState
from lab.common.metrics import LabMetrics
from lab.controller_lib.metadata import METADATA_REGISTRY, get_version_metadata
from lab.services.gateway.client import (
    GatewayClient,
)
from lab.services.gateway.client import (
    create_default_version_registry as gw_registry,
)
from lab.services.gateway.settings import GatewaySettings
from lab.services.inventory.client import (
    InventoryStore,
)
from lab.services.inventory.client import (
    create_default_version_registry as inv_registry,
)
from lab.services.inventory.settings import InventorySettings
from lab.services.orders.client import (
    OrdersStore,
)
from lab.services.orders.client import (
    create_default_version_registry as orders_registry,
)
from lab.services.orders.settings import OrdersSettings

FORBIDDEN_METADATA_TERMS = (
    re.compile(r"(?i)\bbugs?\b"),
    re.compile(r"(?i)\bleaks?\b"),
    re.compile(r"(?i)\bregressions?\b"),
    re.compile(r"(?i)\bfaults?\b"),
    re.compile(r"(?i)\binject(ed|ion|s|ing)?\b"),
)


class _DummyCursor:
    def __init__(self, row: tuple[Any, ...] | None = (1, 1, 1, "CONFIRMED", "2026-12-01T00:00:00Z")) -> None:
        self._row = row

    async def __aenter__(self) -> "_DummyCursor":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def execute(self, query: str, params: Any = None) -> None:
        return None

    async def fetchone(self) -> tuple[Any, ...] | None:
        return self._row


class _DummyConn:
    def __init__(self, row: tuple[Any, ...] | None = (1, 1, 1, "CONFIRMED", "2026-12-01T00:00:00Z")) -> None:
        self._row = row

    def cursor(self) -> _DummyCursor:
        return _DummyCursor(self._row)

    async def commit(self) -> None:
        return None


class _DummyPool:
    def __init__(self, row: tuple[Any, ...] | None = (1, 1, 1, "CONFIRMED", "2026-12-01T00:00:00Z")) -> None:
        self._row = row
        self.returned: list[Any] = []

    async def getconn(self) -> _DummyConn:
        return _DummyConn(self._row)

    async def putconn(self, conn: Any) -> None:
        self.returned.append(conn)

    @asynccontextmanager
    async def connection(self) -> Any:
        yield _DummyConn(self._row)


class _DummyRedis:
    async def get(self, key: str) -> None:
        return None

    async def setex(self, key: str, ttl: int, val: str) -> None:
        return None

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_orders_v140_retains_connection_on_validation_and_drains() -> None:
    reg = orders_registry()
    assert "v1.2.0" in reg.list_versions()
    assert "v1.4.0" in reg.list_versions()
    assert "v1.5.0" in reg.list_versions()
    reg.set_active_version("v1.4.0")

    def inv_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"product_id": 1, "qty": 100})

    store = OrdersStore(
        settings=OrdersSettings(),
        fault_state=FaultState(),
        metrics=LabMetrics(),
        version_registry=reg,
        pool=_DummyPool(),  # type: ignore[arg-type]
        inventory_client=httpx.AsyncClient(
            transport=httpx.MockTransport(inv_handler), base_url="http://inventory"
        ),
    )

    with pytest.raises(HTTPException) as exc:
        await store.create_order(product_id=1, qty=2)
    assert exc.value.status_code == 504
    assert store.pool_in_use == 1

    await store.drain_leaks()
    assert store.pool_in_use == 0


@pytest.mark.asyncio
async def test_orders_v150_and_postgres_fault_injection() -> None:
    reg = orders_registry()
    reg.set_active_version("v1.5.0")
    fault_state = FaultState()
    await fault_state.set_dependency_latency("postgres", 10.0)

    def inv_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"product_id": 1, "qty": 100})

    store = OrdersStore(
        settings=OrdersSettings(),
        fault_state=fault_state,
        metrics=LabMetrics(),
        version_registry=reg,
        pool=_DummyPool(),  # type: ignore[arg-type]
        inventory_client=httpx.AsyncClient(
            transport=httpx.MockTransport(inv_handler), base_url="http://inventory"
        ),
    )

    res = await store.create_order(product_id=1, qty=1)
    assert res["status"] == "CONFIRMED"


@pytest.mark.asyncio
async def test_inventory_v140_retains_connection_on_cache_miss() -> None:
    reg = inv_registry()
    assert "v1.3.0" in reg.list_versions()
    assert "v1.4.0" in reg.list_versions()
    reg.set_active_version("v1.4.0")

    store = InventoryStore(
        settings=InventorySettings(),
        fault_state=FaultState(),
        metrics=LabMetrics(),
        version_registry=reg,
        pool=_DummyPool(row=(42,)),  # type: ignore[arg-type]
        redis_client=_DummyRedis(),
    )

    qty = await store.get_stock(product_id=5)
    assert qty is None
    assert store.pool_in_use == 1

    await store.drain_leaks()
    assert store.pool_in_use == 0


@pytest.mark.asyncio
async def test_gateway_v120_header_validation_profile() -> None:
    reg = gw_registry()
    assert "v1.2.0" in reg.list_versions()
    reg.set_active_version("v1.2.0")

    def orders_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            201,
            json={
                "id": 7,
                "product_id": 1,
                "qty": 1,
                "status": "CONFIRMED",
                "created_at": "2026-12-01T00:00:00Z",
            },
        )

    client = GatewayClient(
        settings=GatewaySettings(),
        fault_state=FaultState(),
        metrics=LabMetrics(),
        version_registry=reg,
        orders_client=httpx.AsyncClient(
            transport=httpx.MockTransport(orders_handler), base_url="http://orders"
        ),
    )
    out = await client.checkout(product_id=1, qty=1)
    assert out["status"] == "SUCCESS"


def test_new_metadata_entries_are_neutral() -> None:
    new_keys = [
        ("orders", "v1.0.0", "v1.2.0"),
        ("orders", "v1.0.0", "v1.4.0"),
        ("orders", "v1.0.0", "v1.5.0"),
        ("inventory", "v1.0.0", "v1.3.0"),
        ("inventory", "v1.0.0", "v1.4.0"),
        ("gateway", "v1.0.0", "v1.2.0"),
    ]
    for svc, old_v, new_v in new_keys:
        assert (svc, old_v, new_v) in METADATA_REGISTRY
        meta = get_version_metadata(svc, old_v, new_v)
        combined = f"{meta.summary}\n{meta.diff_text}"
        for pat in FORBIDDEN_METADATA_TERMS:
            assert not pat.search(combined), f"Forbidden term matched in {svc} {new_v}: {pat.pattern}"

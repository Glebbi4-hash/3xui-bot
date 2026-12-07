"""Administrator operations for the 3x-ui client directory (3.11)."""

import json
from contextlib import asynccontextmanager
from urllib.parse import quote

from .subscriptions import subscription_id, telegram_id
from .xui_client import XUIClient


@asynccontextmanager
async def panel_session(config):
    panel = XUIClient(config.PANEL_URL, config.PANEL_USERNAME,
                      config.PANEL_PASSWORD, config.API_TOKEN)
    try:
        if not await panel.login():
            raise RuntimeError("3x-ui login failed")
        yield panel
    finally:
        await panel.close()


async def _object(panel, method, path, **kwargs):
    response = await panel._request(method, path, **kwargs)
    if not isinstance(response, dict) or not response.get("success"):
        raise RuntimeError("3x-ui did not accept the request")
    return response.get("obj")


async def client_records(panel):
    records = await _object(panel, "GET", "/panel/api/clients/list")
    if not isinstance(records, list) or not all(
        isinstance(row, dict) and isinstance(row.get("id"), int) for row in records
    ):
        raise RuntimeError("Invalid 3x-ui client list")
    return records


def grouped_clients(records):
    groups = {}
    for record in sorted(records, key=lambda row: (row.get("email", "").casefold(), row["id"])):
        owner = telegram_id(record)
        key = ("telegram", owner) if owner > 0 else ("client", record["id"])
        groups.setdefault(key, []).append(record)
    return list(groups.values())


def grouped_subscriptions(records):
    groups = {}
    for record in records:
        sub_id = subscription_id(record)
        key = ("subscription", sub_id) if sub_id else ("access", record["id"])
        groups.setdefault(key, []).append(record)
    return list(groups.values())


def _client_path(record):
    return f'/panel/api/clients/{quote(record["email"], safe="")}'


async def client_detail(panel, record):
    detail = await _object(panel, "GET", _client_path(record).replace("/clients/", "/clients/get/", 1))
    latest = detail.get("client") if isinstance(detail, dict) else None
    if not isinstance(latest, dict) or latest.get("id") != record["id"]:
        raise RuntimeError("3x-ui returned a different client")
    return detail


async def update_client_fields(panel, record, **changes):
    detail = await client_detail(panel, record)
    payload = dict(detail["client"])
    if telegram_id(payload) != telegram_id(record) or subscription_id(payload) != subscription_id(record):
        raise RuntimeError("Client ownership or subscription has changed")
    if all(payload.get(key) == value for key, value in changes.items()):
        return
    # The update endpoint accepts the inbound Client model, while Get returns ClientRecord.
    payload["id"] = payload.pop("uuid", "") or ""
    if isinstance(payload.get("reverse"), str):
        reverse = payload.pop("reverse")
        if reverse:
            payload["reverse"] = json.loads(reverse)
    if isinstance(payload.get("allowedIPs"), str):
        allowed = payload.pop("allowedIPs")
        if allowed:
            payload["allowedIPs"] = [part.strip() for part in allowed.split(",") if part.strip()]
    if detail.get("tunnelAllowedIPs"):
        payload["allowedIPsByInbound"] = detail["tunnelAllowedIPs"]
    if payload.get("keepAlive") in (None, ""):
        payload.pop("keepAlive", None)
    payload.update(changes)
    path = _client_path(record).replace("/clients/", "/clients/update/", 1)
    await _object(panel, "POST", path, json=payload)


async def set_profile_attached(panel, record, inbound_id, attached):
    detail = await client_detail(panel, record)
    latest = detail["client"]
    if telegram_id(latest) != telegram_id(record) or subscription_id(latest) != subscription_id(record):
        raise RuntimeError("Client ownership or subscription has changed")
    current = inbound_id in (detail.get("inboundIds") or [])
    if current == attached:
        return
    action = "attach" if attached else "detach"
    await _object(panel, "POST", f"{_client_path(record)}/{action}", json={"inboundIds": [inbound_id]})


async def reset_traffic(panel, record):
    await _object(panel, "POST", _client_path(record).replace("/clients/", "/clients/resetTraffic/", 1))


async def delete_client_record(panel, record):
    await client_detail(panel, record)
    await _object(panel, "POST", _client_path(record).replace("/clients/", "/clients/del/", 1))

"""Subscription inventory as exposed by the configured 3x-ui panel."""

import json
from collections import defaultdict

from .xui_client import XUIClient


def inbound_clients(inbound):
    settings = inbound.get("settings") or {}
    if isinstance(settings, str):
        settings = json.loads(settings)
    clients = settings.get("clients") if isinstance(settings, dict) else None
    if not isinstance(settings, dict) or (
        clients is not None
        and (not isinstance(clients, list) or not all(isinstance(item, dict) for item in clients))
    ):
        raise ValueError("Invalid 3x-ui inbound settings")
    return clients or []


def telegram_id(client):
    try:
        return int(str(client.get("tgId") or "0"))
    except ValueError:
        return 0


def subscription_id(client):
    value = client.get("subId")
    return value.strip() if isinstance(value, str) else ""


def subscriptions_by_client(inbounds):
    subscriptions = defaultdict(lambda: defaultdict(list))
    for inbound in inbounds:
        for client in inbound_clients(inbound):
            owner = telegram_id(client)
            sub_id = subscription_id(client)
            if owner > 0 and sub_id:
                subscriptions[owner][sub_id].append((inbound, client))
    return subscriptions


async def load_inbounds(config):
    panel = XUIClient(config.PANEL_URL, config.PANEL_USERNAME,
                      config.PANEL_PASSWORD, config.API_TOKEN)
    try:
        if not await panel.login():
            raise RuntimeError("3x-ui login failed")
        return await panel.get_inbounds(raise_on_error=True)
    finally:
        await panel.close()

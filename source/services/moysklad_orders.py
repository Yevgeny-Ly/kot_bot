import hashlib
from decimal import Decimal

from services.moysklad_client import MoySkladError, get_all_rows, get_rows, request_json


API_BASE = "https://api.moysklad.ru/api/remap/1.2"


def _digits(value):
    return "".join(character for character in str(value or "") if character.isdigit())


def _meta(href, entity_type):
    return {
        "href": href,
        "type": entity_type,
        "mediaType": "application/json",
    }


def _entity_meta(entity, entity_type):
    meta = entity.get("meta") or {}
    href = meta.get("href")
    if not href and entity.get("id"):
        href = f"{API_BASE}/entity/{entity_type}/{entity['id']}"
    if not href:
        raise MoySkladError(f"МойСклад не вернул ссылку {entity_type}")
    return _meta(href, entity_type)


def _resolve_organization():
    organizations = [
        row
        for row in get_all_rows("entity/organization")
        if not row.get("archived", False)
    ]
    if len(organizations) != 1:
        raise MoySkladError(
            "Для заказа нужна ровно одна активная организация в МойСклад"
        )
    return _entity_meta(organizations[0], "organization")


def _get_or_create_counterparty(name, phone):
    normalized_phone = _digits(phone)
    phone_digest = hashlib.sha256(normalized_phone.encode("utf-8")).hexdigest()[:20]
    external_code = f"bot_kot_phone_{phone_digest}"
    rows = get_rows(
        "entity/counterparty",
        {"filter": f"phone={phone}", "limit": 100},
    )
    matches = [
        row
        for row in rows
        if not row.get("archived", False)
        and _digits(row.get("phone")) == normalized_phone
    ]
    if not matches:
        rows = get_rows(
            "entity/counterparty",
            {"filter": f"externalCode={external_code}", "limit": 100},
        )
        matches = [row for row in rows if not row.get("archived", False)]
    if len(matches) > 1:
        raise MoySkladError(
            "В МойСклад найдено несколько контрагентов с этим телефоном"
        )
    if matches:
        return _entity_meta(matches[0], "counterparty")

    created = request_json(
        "entity/counterparty",
        method="POST",
        body={
            "name": name.strip() or phone,
            "phone": phone,
            "externalCode": external_code,
        },
    )
    return _entity_meta(created, "counterparty")


def _find_order(external_code):
    rows = get_rows(
        "entity/customerorder",
        {"filter": f"externalCode={external_code}", "limit": 100},
    )
    matches = [row for row in rows if row.get("externalCode") == external_code]
    if len(matches) > 1:
        raise MoySkladError("В МойСклад обнаружены дубли заказа бота")
    return matches[0] if matches else None


def get_customer_order(order_id):
    return _find_order(f"bot_kot_{order_id}")


def release_customer_order_reservation(customer_order_id: str | None):
    """Release all remaining reserves from a bot-created customer order."""
    if not customer_order_id:
        return

    positions_path = f"entity/customerorder/{customer_order_id}/positions"
    positions = get_rows(positions_path, {"limit": 1000})
    for position in positions:
        position_id = position.get("id")
        reserve = Decimal(str(position.get("reserve") or 0))
        if position_id and reserve > 0:
            request_json(
                f"{positions_path}/{position_id}",
                method="PUT",
                body={"reserve": 0},
            )


def create_or_get_customer_order(order_id, buyer_name, buyer_phone, items):
    """Create a customer order and reserve only the MoySklad share of each line."""
    external_code = f"bot_kot_{order_id}"
    existing = _find_order(external_code)
    if existing is not None:
        return existing

    positions = []
    store_ids = set()
    for item in items:
        href = item.moysklad_meta_href
        entity_type = item.moysklad_meta_type
        if not href or not entity_type:
            continue
        store_id = getattr(item, "moysklad_store_id", None)
        if store_id:
            store_ids.add(store_id)
        unit_price = Decimal(item.unit_price)
        price_kopecks = int((unit_price * 100).to_integral_value())
        positions.append(
            {
                "assortment": {"meta": _meta(href, entity_type)},
                "quantity": item.quantity,
                "price": price_kopecks,
                "discount": 0,
                "vat": 0,
                "vatEnabled": False,
                "reserve": item.moysklad_quantity,
            }
        )

    if not positions:
        return None

    if len(store_ids) > 1:
        raise MoySkladError("Заказ содержит товары с разных складов")

    organization_meta = _resolve_organization()
    agent_meta = _get_or_create_counterparty(buyer_name, buyer_phone)
    payload = {
        "syncId": order_id,
        "externalCode": external_code,
        "organization": {"meta": organization_meta},
        "agent": {"meta": agent_meta},
        "description": f"Заказ из Telegram-бота bot_kot. Код заказа: {order_id}",
        "positions": positions,
    }
    if store_ids:
        store_id = next(iter(store_ids))
        payload["store"] = {
            "meta": _meta(f"{API_BASE}/entity/store/{store_id}", "store")
        }

    created = request_json(
        "entity/customerorder",
        method="POST",
        body=payload,
    )
    if created.get("id"):
        return created
    existing = _find_order(external_code)
    if existing is not None:
        return existing
    raise MoySkladError("МойСклад не вернул созданный заказ")

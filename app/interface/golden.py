"""Synthetic A catalog and B ranker for the gold-01 integration fixture."""

ROWS = [
    ("Desk One", 59.99, True, "Quiet in our shared office.", "positive"),
    ("Desk Two", 60.00, True, "Quiet keys.", "positive"),
    ("Desk Three", 45.00, None, "Easy to connect.", "neutral"),
    ("Desk Four", 52.00, True, "Not quiet in our shared office.", "negative"),
]
PRODUCTS, EVIDENCE = {}, {}
for n, (title, price, pad, quote, direction) in enumerate(ROWS, 1):
    key = f"G{n:09d}"
    PRODUCTS[key] = dict(item_id=key, title=title, category="keyboard", price_usd=price,
                         attributes={} if pad is None else {"number_pad":{"value":pad}},
                         image_url=f"https://example.invalid/k{n}.jpg",
                         product_url=f"https://www.amazon.com/dp/{key}")
    EVIDENCE[f"e{n}"] = dict(item_id=key, variant_asin=key, quote=quote, direction=direction)


def eligible(product, query):
    if product["category"] != query["category"]:
        return False
    price, budget = product["price_usd"], query["budget_usd"]
    if budget is not None and (price is None or price > budget or
                               (price == budget and query["budget_op"] == "lt")):
        return False
    return all(product["attributes"].get(c["field"], {}).get("value") == c["value"]
               for c in query["must"])


def rank(query, profile, config, *, limit=3):
    items = []
    for eid, evidence in EVIDENCE.items():
        key = evidence["item_id"]
        if eligible(PRODUCTS[key], query):
            items.append(dict(item_id=key, sources=["text","review"], evidence_ids=[eid],
                              evidence_direction={eid:evidence["direction"]}, evidence_status="supported"))
    return dict(release_id="gold-01", personalization_status="anonymous",
                eligible_count=len(items), items=items[:limit],
                fallback_reason=None if items else "no_eligible_item")

from typing import Literal, Protocol, TypedDict


class Product(TypedDict):
    parent_asin: str
    title: str
    price_usd: float | None
    category: str
    product_text: str


class Evidence(TypedDict):
    parent_asin: str
    asin: str
    evidence_id: str
    review_text: str
    quote: str
    start: int
    end: int  # Exclusive Python character offset within review_text.


class Catalog(TypedDict):
    products: list[Product]
    evidence: list[Evidence]


class Request(TypedDict):
    budget_usd: float | None
    scenario: str
    priority_aspects: list[str]


class RankedItem(TypedDict):
    parent_asin: str
    price_usd: float | None
    evidence_ids: list[str]
    evidence_status: Literal["supported", "conflicting", "insufficient"]


class Response(TypedDict):
    items: list[RankedItem]  # Best first, at most two.


class Ranker(Protocol):
    def __call__(self, catalog: Catalog, request: Request) -> Response: ...


def validate_handoff(catalog: Catalog, request: Request, response: Response) -> None:
    products = {p["parent_asin"]: p for p in catalog["products"]}
    evidence = {e["evidence_id"]: e for e in catalog["evidence"]}
    if len(products) != len(catalog["products"]) or len(evidence) != len(catalog["evidence"]):
        raise ValueError("duplicate catalog identifier")
    for e in evidence.values():
        if e["parent_asin"] not in products:
            raise ValueError("unknown evidence owner")
        text = e["review_text"]
        if not 0 <= e["start"] < e["end"] <= len(text) or text[e["start"]:e["end"]] != e["quote"]:
            raise ValueError("invalid quote offsets")

    items = response["items"]
    if len(items) > 2 or len({i["parent_asin"] for i in items}) != len(items):
        raise ValueError("expected at most two distinct products")
    for item in items:
        product = products.get(item["parent_asin"])
        if not product or product["category"] != "wireless_earbuds":
            raise ValueError("ineligible product")
        price, budget = product["price_usd"], request["budget_usd"]
        if budget is not None and (price is None or price > budget):
            raise ValueError("product outside budget")
        if item["price_usd"] != price:
            raise ValueError("catalog price mismatch")
        for key in item["evidence_ids"]:
            if key not in evidence or evidence[key]["parent_asin"] != item["parent_asin"]:
                raise ValueError("invalid evidence owner")
        status = item["evidence_status"]
        minimum = {"supported": 1, "conflicting": 2, "insufficient": 0}
        if status not in minimum or len(set(item["evidence_ids"])) < minimum[status]:
            raise ValueError("inconsistent evidence status")

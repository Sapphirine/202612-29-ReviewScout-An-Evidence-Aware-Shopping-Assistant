"""Offline English budget dialogue. The golden catalog and ranker are replaceable."""
import re
from requests import RequestException
from router import apply_patch, checked_reasons
from golden import PRODUCTS, EVIDENCE, eligible, rank

BUDGET = re.compile(r"(under|below|less than|up to|at most|maximum(?: of)?|including)\s*\$?\s*(\d+(?:\.\d{1,2})?)\b", re.I)


def respond(text, previous=None, *, ranker=rank, products=PRODUCTS, evidence=EVIDENCE, complete=None):
    text_lower = text.lower()
    match = BUDGET.search(text)
    keyboard = "keyboard" in text_lower
    if complete is None and ((not previous and not keyboard) or (not match and not keyboard)):
        return previous, {"explanation":"Try a keyboard request, or specify a budget such as “under $60”.", "cards":[]}
    query = dict(previous or {"category":"keyboard","must":[], "preferences":[],
                              "scenario":"", "budget_usd":None,"budget_op":None})
    model_errors = (RequestException, ValueError, KeyError, TypeError, IndexError)
    if complete:
        try:
            query = apply_patch(query, complete("parse", {"message":text,"previous":previous}))
        except model_errors:
            return previous, {"explanation":"I couldn't parse that request. Please retry or switch to offline mode.","cards":[]}
    if match:
        query.update(budget_usd=float(match[2]), budget_op="lt" if match[1].lower() in
                     {"under","below","less than"} else "lte")
    if not complete and "number pad" in text_lower:
        query["must"] = [{"field":"number_pad","op":"eq","value":True}]
    if not complete and "quiet" in text_lower:
        query["preferences"] = ["quiet"]
    if not complete and "office" in text_lower:
        query["scenario"] = "shared office"

    result = ranker(query, {"kind":"anonymous"}, "full", limit=3)
    cards = []
    reasons = []
    rows = []
    for item in result["items"][:3]:
        key = item["item_id"]
        p = products.get(key)
        if not p or not eligible(p, query):
            continue
        quote = ""
        direction = None
        for eid in item["evidence_ids"]:
            source = evidence.get(eid)
            if source and source["item_id"] == key and source["variant_asin"] == key and item["evidence_direction"].get(eid) == "positive":
                quote = source["quote"]
                direction = item["evidence_direction"].get(eid)
                rows.append(dict(item_id=key,title=p["title"],eid=eid,quote=quote,direction=direction))
                break
        cards.append({**p,"quote":quote,"direction":direction})
        reasons.append(f'{p["title"]}: a reviewer wrote “{quote}”' if quote else
                       f'{p["title"]}: review evidence is unverified.')
    count = result["eligible_count"]
    if count == 0:
        intro = "No keyboards in this catalog meet your current requirements and budget."
    elif count < 3:
        intro = f"Only {count} eligible keyboard{'s' if count != 1 else ''} in this catalog."
    else:
        intro = f"I found {len(cards)} matches for your current requirements."
    if cards and "quiet" in query["preferences"]:
        lead = cards[0]
        if lead["direction"] == "positive":
            intro += f' My first pick is {lead["title"]} based on the review evidence about quietness.'
    if complete and rows:
        try:
            reasons = checked_reasons(complete("explain", {"query":query,"evidence":rows}), rows)
        except model_errors:
            intro += " Showing verified review excerpts instead of a generated explanation."
    return query, {"explanation":"\n\n".join([intro, *reasons]), "cards":cards}

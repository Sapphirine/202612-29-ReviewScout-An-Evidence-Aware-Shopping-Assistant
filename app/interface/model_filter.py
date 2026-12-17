"""Match an explicit model token against verifiable catalog identity."""
import re
import unicodedata


def words(text):
    return re.findall(r'[a-z0-9]+', unicodedata.normalize('NFKC', text or '').casefold())


def matches_model(product, required):
    if not required:
        return True
    needle = words(required)
    if not needle:
        return False
    for field in ('title', 'detail_asin', 'item_id'):
        haystack = words(product.get(field) or '')
        if any(haystack[i:i + len(needle)] == needle for i in range(len(haystack))):
            return True
    return False


def model_request(message):
    """Route likely model requests through the catalog parser instead of the spec shortcut."""
    if re.search(r'\b(?:exact|same|specific)\b.{0,45}\b(?:model|sku|version)\b|\b(?:model|sku)\s+[\w-]+', message, re.I):
        return True
    return any(re.search(r'[a-z]', token) and re.search(r'\d', token) and len(token) >= 5
               for token in words(message))

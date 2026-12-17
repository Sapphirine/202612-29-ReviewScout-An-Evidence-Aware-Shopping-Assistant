import unittest

from shared.contracts import validate_handoff
from tests.samples import sample_catalog, sample_request, sample_response


class ContractTests(unittest.TestCase):
    def test_three_teams_share_one_example(self):
        validate_handoff(sample_catalog(), sample_request(), sample_response())

    def test_wrong_product_citation_fails(self):
        response = sample_response()
        response["items"][0]["evidence_ids"] = ["e-anc"]
        with self.assertRaisesRegex(ValueError, "owner"):
            validate_handoff(sample_catalog(), sample_request(), response)

    def test_unknown_price_cannot_meet_budget(self):
        catalog = sample_catalog()
        catalog["products"][0]["price_usd"] = None
        with self.assertRaisesRegex(ValueError, "budget"):
            validate_handoff(catalog, sample_request(), sample_response())

    def test_quote_offsets_round_trip(self):
        catalog = sample_catalog()
        catalog["evidence"][0]["start"] += 1
        with self.assertRaisesRegex(ValueError, "offset"):
            validate_handoff(catalog, sample_request(), sample_response())

import unittest
from ranking import rank
from tests.samples import sample_catalog, sample_request


class RankingStart(unittest.TestCase):
    def test_train_noise_cancellation(self):
        request = sample_request()
        request.update(scenario="train_listening", priority_aspects=["noise_cancellation"])
        items = rank(sample_catalog(), request)["items"]
        self.assertEqual("anc", items[0]["parent_asin"])
        self.assertIn("e-anc", items[0]["evidence_ids"])

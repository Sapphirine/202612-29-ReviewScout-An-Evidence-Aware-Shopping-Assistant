import unittest
from agent import recommend
from tests.samples import fixed_rank, sample_catalog, sample_request, sample_response


class AgentStart(unittest.TestCase):
    def test_agent_accepts_a_ranking_dependency(self):
        result = recommend(sample_catalog(), sample_request(), fixed_rank)
        self.assertEqual(sample_response(), result)

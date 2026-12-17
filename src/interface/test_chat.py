import unittest
from chat import respond

QUESTIONS = [
    "A quiet keyboard under $60 for a shared office. It must have a number pad.",
    "Make it up to $60, including $60.",
    "Make my maximum $40.",
]
EXPECTED = [["Desk One", "Desk Four"], ["Desk One", "Desk Two", "Desk Four"], []]


class GoldenChat(unittest.TestCase):
    def test_conversation(self):
        state = None
        for i, text in enumerate(QUESTIONS):
            state, turn = respond(text, state)
            self.assertEqual([c["title"] for c in turn["cards"]], EXPECTED[i])
            self.assertEqual(state["must"], [{"field":"number_pad","op":"eq","value":True}])
            self.assertEqual(state["budget_op"], ["lt","lte","lte"][i])
            self.assertEqual(state["preferences"], ["quiet"])
            self.assertEqual(state["scenario"], "shared office")
            if i < 2:
                self.assertNotIn("not quiet", turn["explanation"].lower())
                self.assertEqual(turn["cards"][-1]["quote"], "")
            else:
                self.assertIn("no", turn["explanation"].lower())

    def test_cross_item_quote_is_rejected(self):
        def bad_rank(query, profile, config, *, limit):
            return {"release_id":"gold-01","eligible_count":1,"items":[{
                "item_id":"G000000001","evidence_ids":["e4"],
                "evidence_direction":{"e4":"positive"}}]}
        _, reply = respond(QUESTIONS[0], ranker=bad_rank)
        self.assertEqual(reply["cards"][0]["quote"], "")
        self.assertIn("unverified", reply["explanation"].lower())

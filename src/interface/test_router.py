import unittest
from chat import respond
from test_chat import QUESTIONS, EXPECTED


class RouterFlow(unittest.TestCase):
    def test_model_turns(self):
        calls = []
        def complete(task, payload):
            calls.append(task)
            if task == "parse":
                i = QUESTIONS.index(payload["message"])
                patch = {"budget_usd":[60,60,40][i],"budget_op":["lt","lte","lte"][i]}
                if i == 0:
                    patch.update(category="keyboard", number_pad=True, quiet=True, scenario="shared office")
                return patch
            return {"claims":[{"item_id":c["item_id"],"evidence_id":c["eid"],
                               "direction":c["direction"],"reason":"Consider this review."}
                              for c in payload["evidence"]]}
        query = None
        for text, expected in zip(QUESTIONS, EXPECTED):
            query, reply = respond(text, query, complete=complete)
            self.assertEqual([c["title"] for c in reply["cards"]], expected)
            self.assertEqual(query["must"][0]["field"], "number_pad")
            if expected:
                self.assertNotIn("[e4]", reply["explanation"])
                self.assertIn("[e1]", reply["explanation"])
        self.assertEqual(calls, ["parse","explain","parse","explain","parse"])

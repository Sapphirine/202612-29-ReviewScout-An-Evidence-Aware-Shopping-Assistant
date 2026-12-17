import os
import unittest
from unittest.mock import patch
from pathlib import Path
from streamlit.testing.v1 import AppTest
from test_chat import QUESTIONS, EXPECTED


class GoldenPage(unittest.TestCase):
    def setUp(self):
        view = patch.dict(os.environ, {'APP_VIEW': 'tools'})
        view.start()
        self.addCleanup(view.stop)

    def test_offline_demo_changes_budget_without_model(self):
        with patch('router.complete', side_effect=AssertionError('Unexpected model call')):
            page = AppTest.from_file(str(Path(__file__).with_name('app.py')), default_timeout=30).run()
            page.toggle[0].set_value(False).run()

            def click(label):
                next(button for button in page.button if button.label == label).click().run()
                self.assertFalse(page.exception)

            click('Find a keyboard under $60')
            self.assertEqual(next(s for s in page.selectbox if s.label == 'Product category').value, 'keyboard')
            self.assertTrue(any(exp.label == 'Original reviews' for exp in page.expander))
            click('Switch to headphones')
            self.assertEqual(page.session_state['turns'][-1][1]['status'], 'clarification')
            click('Change budget')
            next(n for n in page.number_input if n.label == 'New budget in USD').set_value(30)
            click('Apply budget')
            query = page.session_state['query']
            self.assertEqual((query['category'], query['budget_usd']), ('headphones', 30))
            self.assertEqual(next(s for s in page.selectbox if s.label == 'Product category').value, 'headphones')
            self.assertNotIn('pending_budget', query)
            cards = page.session_state['turns'][-1][1]['cards']
            self.assertTrue(cards)
            self.assertTrue(all(c['price_usd'] < 30 for c in cards))

    def test_real_catalog_clarification_and_order(self):
        def complete(task, payload):
            if task != 'parse':
                return {'claims': [dict(item_id=r['item_id'], evidence_id=r['evidence_id'],
                                       scope=r['scope'],supports_user=True, reason='Budget $60, compared with $100. Review text only.')
                                   for r in payload['evidence']]}
            return {'first': {'category':'keyboard','budget_usd':60,'budget_op':'lt'},
                    'switch': {'category':'headphones'},
                    'confirm': {'budget_action':'keep'}}[payload['message']]
        with patch('router.complete', side_effect=complete):
            page = AppTest.from_file(str(Path(__file__).with_name('app.py')), default_timeout=30).run()
            next(c for c in page.checkbox if c.label == 'Enable decision study').check().run()
            for text, count in [('first',3),('switch',0),('confirm',3)]:
                if text == 'confirm':
                    next(b for b in page.button if b.label == 'Keep budget').click().run()
                else:
                    page.chat_input[0].set_value(text).run()
                self.assertFalse(page.exception)
                answer = [m for m in page.chat_message if m.name == 'assistant'][-1]
                self.assertEqual(answer.children[0].type,'text')
                self.assertEqual(len([m for m in answer.markdown if m.value.startswith('**')]),count)
                if count:
                    self.assertTrue(any('Historical parent-product price' in c.value for c in answer.caption))
                    self.assertTrue(any('Model identity:' in c.value for c in answer.caption))
                    self.assertTrue(any('$60, compared with $100' in t.value for t in answer.text))
                    for card in page.session_state['turns'][-1][1]['cards']:
                        self.assertNotIn(card['evidence_id'], answer.children[0].value)
                        self.assertIn(card['quote'].strip(), [t.value.strip() for t in answer.text])
            self.assertTrue(any('Headphones' in c.value for c in page.caption))
            self.assertEqual(len(page.dataframe),2)
            page.radio[-1].set_value(1)
            save_buttons=[b for b in page.button if b.label=='Save choice']
            save_buttons[-1].click().run()
            self.assertFalse(page.exception)
            records=page.session_state['choices']
            self.assertEqual(len(records),1)
            self.assertIsNotNone(next(iter(records.values()))['selected_item_id'])
            page.radio[-1].set_value(0)
            [b for b in page.button if b.label=='Save choice'][-1].click().run()
            self.assertEqual(len(page.session_state['choices']),1)
            self.assertIsNone(next(iter(page.session_state['choices'].values()))['selected_item_id'])
            [b for b in page.button if b.label=='Start new search'][0].click().run()
            self.assertEqual(page.session_state['turns'],[])
            self.assertEqual(page.session_state['choices'],{})

    def test_turn_order_and_history(self):
        page = AppTest.from_file(str(Path(__file__).with_name("app.py"))).run()
        page.selectbox[0].select('Synthetic keyboard golden example').run()
        page.toggle[0].set_value(False).run()
        for i, question in enumerate(QUESTIONS):
            page.chat_input[0].set_value(question).run()
            self.assertFalse(page.exception)
            answers = [m for m in page.chat_message if m.name == "assistant"]
            self.assertEqual(len(answers), i + 1)
            for turn, titles in zip(answers, EXPECTED):
                self.assertEqual(turn.children[0].type, "text")
                self.assertTrue(turn.children[0].value.strip())
                self.assertEqual([m.value.strip('*') for m in turn.markdown if m.value.startswith('**')], titles)

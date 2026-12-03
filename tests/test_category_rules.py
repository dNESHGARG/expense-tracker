import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from dataclasses import replace

from expense_tracker.core import Transaction
from expense_tracker.storage import (
    connect, set_category_rule, delete_category_rule, list_category_rules,
    import_transactions, list_transactions,
)


class CategoryRulesTests(unittest.TestCase):
    def test_rules_persist_and_match_most_specific(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.db'
            with connect(path) as db:
                set_category_rule(db, 'coffee', 'Food')
                set_category_rule(db, 'STAR Coffee', 'Cafe')
            with connect(path) as db:
                tx = Transaction(date(2026, 10, 1), 'Star COFFEE', Decimal('5'), 'Uncategorized')
                self.assertEqual(import_transactions(db, [tx]), 1)
                self.assertEqual(list_transactions(db)[0].category, 'Cafe')
                set_category_rule(db, 'star coffee', 'Drinks')
                self.assertEqual(import_transactions(db, [tx]), 0)
                self.assertEqual(list_transactions(db)[0].category, 'Cafe')
                self.assertTrue(delete_category_rule(db, 'STAR COFFEE'))
                self.assertFalse(delete_category_rule(db, 'STAR COFFEE'))
                self.assertEqual(list_category_rules(db), [('coffee', 'Food')])
                self.assertEqual(import_transactions(db, [replace(tx, date=date(2026, 10, 2))]), 1)
                self.assertEqual(list_transactions(db)[1].category, 'Food')

    def test_explicit_category_preserved(self):
        with connect(':memory:') as db:
            set_category_rule(db, 'coffee', 'Food')
            tx = Transaction(date(2026, 10, 1), 'Coffee', Decimal('5'), 'Business')
            import_transactions(db, [tx])
            self.assertEqual(list_transactions(db)[0].category, 'Business')

    def test_invalid_rules_rejected(self):
        with connect(':memory:') as db:
            for pattern, category in [('', 'Food'), ('coffee', ' ')]:
                with self.assertRaises(ValueError):
                    set_category_rule(db, pattern, category)

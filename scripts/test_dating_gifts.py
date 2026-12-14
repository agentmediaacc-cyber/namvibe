import unittest
from unittest.mock import Mock,patch
from services.dating_gifts import settle_gift
class GiftTests(unittest.TestCase):
    def test_free(self):
        c=Mock();c.execute.return_value.fetchone.return_value=(1,)
        with patch('services.wallet_service.debit_wallet') as debit:
            self.assertTrue(settle_gift(c,'token',1,2,'rose','Hi'))
            debit.assert_not_called()
    def test_paid_disabled(self):
        c=Mock()
        with self.assertRaises(ValueError):settle_gift(c,'token',1,2,'gold_rose','')
        c.execute.assert_not_called()
    def test_paid_price(self):
        c=Mock();c.execute.return_value.fetchone.return_value=(1,)
        with patch('services.wallet_service.debit_wallet') as debit:
            self.assertTrue(settle_gift(c,'token',1,2,'gold_rose','',paid_enabled=True))
            debit.assert_called_once_with(c,1,150,'Dating gift: Golden Rose','dating_gift','token')
    def test_duplicate(self):
        c=Mock();c.execute.return_value.fetchone.return_value=None
        with patch('services.wallet_service.debit_wallet') as debit:
            self.assertFalse(settle_gift(c,'token',1,2,'gold_rose','',paid_enabled=True))
            debit.assert_not_called()
    def test_self(self):
        with self.assertRaises(ValueError):settle_gift(Mock(),'token',1,1,'rose','')

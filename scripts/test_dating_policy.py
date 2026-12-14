import unittest
from datetime import date
from services.dating_policy import adult, eligible, photo_allowed, chat_allowed

class DatingPolicyTest(unittest.TestCase):
    def test_age(self):
        self.assertFalse(adult(date(2008,12,11),date(2026,12,10)))
        self.assertTrue(adult(date(2008,12,10),date(2026,12,10)))
    def test_visibility(self):
        self.assertTrue(photo_allowed('everyone'))
        self.assertFalse(photo_allowed('members'))
        self.assertTrue(photo_allowed('members',member=True))
        self.assertFalse(photo_allowed('coins',member=True,coins=0))
        self.assertTrue(photo_allowed('coins',member=True,coins=1))
        self.assertFalse(photo_allowed('followers',member=True))
        self.assertTrue(photo_allowed('followers',member=True,follows=True))
        self.assertFalse(photo_allowed('matches',member=True))
        self.assertTrue(photo_allowed('matches',member=True,matched=True))
        self.assertFalse(photo_allowed('everyone',blocked=True))
        self.assertFalse(photo_allowed('private',member=True))
        self.assertTrue(photo_allowed('private',owner=True))
    def test_chat(self):
        p=dict(active=True,birth_date=date(1995,1,1),display_name='A',gender='man',interested_in=['woman'],interests=['music'],location='Windhoek',relationship_goal='serious',bio='Hello',photo_key='photo')
        self.assertTrue(eligible(p))
        self.assertFalse(eligible({}))
        self.assertFalse(chat_allowed(p,p,False))
        self.assertTrue(chat_allowed(p,p,True))
        self.assertFalse(chat_allowed(p,p,True,True))
        self.assertFalse(chat_allowed(p,{},True))
if __name__=='__main__':
    unittest.main()

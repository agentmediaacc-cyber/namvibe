import unittest
from services.dating_settings import normalize
class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.form=dict(display_name='Test',birth_date='1995-01-01',gender='Woman',interested_in='Man, man',interests='Music',location='Windhoek',relationship_goal='serious',bio='Test bio',photo_visibility='private',photo_key='42',active='1')
    def test_valid(self):
        d=normalize(self.form,{'42'})
        self.assertEqual(d['interested_in'],['man'])
        self.assertTrue(d['active'])
    def test_invalid(self):
        for patch in ({'birth_date':'2020-01-01'},{'photo_key':'43'},{'photo_key':''},{'photo_visibility':'invalid'},{'children':'-1'},{'interests':''}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                normalize(dict(self.form,**patch),{'42'})
    def test_pause(self):
        self.assertFalse(normalize(dict(self.form,active='',photo_key=''),set())['active'])
if __name__=='__main__': unittest.main()

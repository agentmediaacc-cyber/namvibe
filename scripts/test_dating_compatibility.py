import unittest
from datetime import date
from services.dating_compatibility import score
class CompatibilityTest(unittest.TestCase):
    def test_mutual(self):
        a=dict(active=True,birth_date=date(1995,1,1),display_name='A',gender='man',interested_in=['woman'],interests=['Music'],location='Windhoek',relationship_goal='serious',bio='Hello',photo_key='photo',smoking='never',drinking='never',wants_children='yes')
        b=dict(a,gender='woman',interested_in=['man'])
        self.assertEqual(score(a,b),100)
        self.assertEqual(score(a,dict(b,location='Other')),85)
        self.assertIsNone(score(a,dict(b,interested_in=['woman'])))
        self.assertIsNone(score(a,dict(b,active=False)))

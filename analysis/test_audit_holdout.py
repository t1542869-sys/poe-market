import unittest

from analysis.audit_holdout import audit
from analysis.feedback import HOUR


class AuditHoldoutTests(unittest.TestCase):
    def test_late_maturity_and_future_labels_never_enter_split(self):
        start = 1_800_000_000
        rows = [dict(id=str(i), as_of=start+i*HOUR, matured_at=start+(i+2)*HOUR,
                     target=.1, features={'price':.2,'volume':.3}) for i in range(10)]
        rows[3]['matured_at'] = start+9*HOUR
        state = dict(labels={'["poe1","L","C","p",3]':rows}, active={})
        result = audit(state, start+9*HOUR, minimum=2)['scopes'][0]
        self.assertEqual((result['eligible'], result['train'], result['holdout']), (8, 2, 3))
        self.assertEqual(result['status'], 'audit_ready')
        self.assertNotIn('active_model', result)

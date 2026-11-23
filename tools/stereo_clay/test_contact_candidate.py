import math
import unittest
from contact_candidate import ContactMachine,capsule_sphere,swept_sphere


def sample(key='a',gap=.01,quality=True):
    return dict(id=key,gap_m=gap,quality=quality,position_m=(.08+gap,0,0))


def arm(machine,keys=('a',)):
    for t in [1,50001,100001]:machine.observe(t,t,[sample(k) for k in keys])


def begin(machine,keys=('a',)):
    machine.observe(150001,150001,[sample(k,-.002) for k in keys])
    return machine.observe(200001,200001,[sample(k,-.002) for k in keys])


class ContactControls(unittest.TestCase):
    def test_capsule_sphere_matches_analytic_offset_and_tangent(self):
        self.assertAlmostEqual(capsule_sphere((-.2,.1,0),(.2,.1,0),.02,(0,0,0),.08)['gap_m'],0)
        self.assertAlmostEqual(capsule_sphere((.12,0,0),(.12,0,0),.01,(0,0,0),.08)['gap_m'],.03)

    def test_sweep_catches_between_frame_contact_with_clear_endpoints(self):
        result=swept_sphere((-.2,0,0),(.2,0,0),.01,(0,0,0),.08)
        self.assertTrue(result['hit']);self.assertAlmostEqual(result['entry_fraction'],.275)
        self.assertGreater(capsule_sphere((.2,0,0),(.2,0,0),.01,(0,0,0),.08)['gap_m'],0)
        self.assertFalse(swept_sphere((-.2,.2,0),(.2,.2,0),.01,(0,0,0),.08)['hit'])

    def test_initial_contact_never_arms_without_withdrawal(self):
        m=ContactMachine()
        for t in range(1,500002,50000):
            self.assertEqual(m.observe(t,t,[sample(gap=-.01)]),[])
        self.assertIsNone(m.transaction)

    def test_two_hands_share_one_transaction_and_release_commits_once(self):
        m=ContactMachine();arm(m,('a','b'));events=begin(m,('a','b'))
        self.assertEqual([e['phase'] for e in events],['begin','start','start'])
        self.assertEqual(len({e['transaction'] for e in events}),1)
        events=m.observe(250001,250001,[sample('a'),sample('b',-.002)])
        self.assertNotIn('commit',[e['phase'] for e in events])
        events=m.observe(300001,300001,[sample('a'),sample('b')])
        self.assertEqual([e['phase'] for e in events],['end','commit'])

    def test_one_lost_active_finger_cancels_bilateral_stroke(self):
        m=ContactMachine();arm(m,('a','b'));begin(m,('a','b'))
        events=m.observe(250001,250001,[sample('a',-.002)])
        self.assertEqual([e['phase'] for e in events],['cancel'])
        self.assertEqual(events[0]['contacts'],['a','b'])
        for t in [300001,350001,400001]:
            self.assertEqual(m.observe(t,t,[sample('a',-.002),sample('b',-.002)]),[])
        self.assertFalse(m.active)

    def test_ui_mode_is_exclusive_and_reentry_needs_clear_rearm(self):
        m=ContactMachine();arm(m);begin(m)
        self.assertEqual(m.observe(250001,250001,[sample(gap=-.002)],'ui')[0]['phase'],'cancel')
        for t in [300001,350001,400001]:self.assertEqual(m.observe(t,t,[sample(gap=-.002)]),[])

    def test_watchdog_releases_without_any_new_source_frame(self):
        m=ContactMachine();arm(m);begin(m)
        self.assertEqual(m.tick(350001)[0]['reason'],'watchdog-source-stale')
        self.assertFalse(m.active);self.assertIsNone(m.transaction)

    def test_bad_or_duplicate_source_cannot_leave_an_active_stroke(self):
        for now,source in [(200002,200001),(199999,199999),(220000,230000),(400001,250001)]:
            m=ContactMachine();arm(m);begin(m)
            events=m.observe(now,source,[sample(gap=-.002)])
            self.assertIn('cancel',[e['phase'] for e in events]);self.assertFalse(m.active)

    def test_malformed_collider_cancels_instead_of_throwing_while_held(self):
        m=ContactMachine();arm(m);begin(m)
        self.assertEqual(m.observe(250001,250001,[dict(id='a',quality=True,gap_m=None,position_m=None)])[0]['phase'],'cancel')

    def test_bad_watchdog_clock_cancels_without_a_new_frame(self):
        m=ContactMachine();arm(m);begin(m)
        self.assertEqual(m.tick(float('nan'))[0]['phase'],'cancel');self.assertFalse(m.active)

    def test_fresh_but_discontinuous_path_cancels_material_transaction(self):
        m=ContactMachine();arm(m);begin(m)
        events=m.observe(310002,310002,[sample(gap=-.002)])
        self.assertEqual(events[0]['reason'],'material-source-gap');self.assertFalse(m.active)


if __name__=='__main__':unittest.main()

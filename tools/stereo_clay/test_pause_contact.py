import unittest
from contact_candidate import ContactMachine,PausableContactMachine
from test_contact_candidate import arm,begin,sample


def owned(key='a',gap=-.002,x=.078,owner=None,quality=True):
    return dict(id=key,gap_m=gap,position_m=(x,0,0),quality=quality,owner_token=owner or key+'-epoch1')


def active():
    m=PausableContactMachine()
    for t in [1,50001,100001]:m.observe(t,t,[owned(k,.01) for k in ['a','b']])
    for t in [150001,200001]:m.observe(t,t,[owned(k) for k in ['a','b']])
    assert m.active=={'a','b'}
    return m


class PauseControls(unittest.TestCase):
    def test_immediate_cancel_policy_also_rejects_direct_owner_change(self):
        m=ContactMachine()
        for t in [1,50001,100001]:m.observe(t,t,[owned(gap=.01)])
        for t in [150001,200001]:m.observe(t,t,[owned()])
        e=m.observe(250001,250001,[owned(owner='replacement-person')])
        self.assertEqual(e[0]['reason'],'active-contact-owner-changed');self.assertFalse(m.active)

    def test_one_missing_contact_freezes_whole_transaction_without_updates(self):
        m=active();e=m.observe(250001,250001,[owned()])
        self.assertEqual([x['phase'] for x in e],['pause']);self.assertEqual(e[0]['contacts'],['a','b'])
        self.assertEqual(m.observe(300001,300001,[owned()]),[])
        self.assertEqual(m.paused_since,250001)

    def test_verified_resume_rebases_without_missing_path_update(self):
        m=active();m.observe(250001,250001,[owned()]);e=m.observe(300001,300001,[owned(),owned('b',x=.08)])
        self.assertEqual([x['phase'] for x in e],['resume']);self.assertEqual(m.transaction,1)
        self.assertEqual([x['phase'] for x in m.observe(325001,325001,[owned(),owned('b',x=.08)])],['update','update'])

    def test_independent_watchdog_expires_original_nonrenewing_deadline(self):
        m=active();m.observe(250001,250001,[owned()]);m.observe(300001,300001,[owned()])
        self.assertEqual(m.tick(330001)[0]['reason'],'pause-deadline-expired');self.assertFalse(m.active)

    def test_owner_change_or_large_jump_cancels_instead_of_rebinding(self):
        for change in [dict(owner='other-epoch'),dict(x=.12)]:
            m=active();m.observe(250001,250001,[owned()])
            e=m.observe(300001,300001,[owned(),owned('b',**change)])
            self.assertEqual(e[0]['phase'],'cancel');self.assertFalse(m.active)

    def test_ui_and_stop_cancel_even_during_pause(self):
        m=active();m.observe(250001,250001,[])
        self.assertEqual(m.observe(300001,300001,[],'ui')[0]['reason'],'ui-mode-exclusive')
        m=active();m.observe(250001,250001,[])
        self.assertEqual(m.cancel('stop')[0]['reason'],'stop');self.assertIsNone(m.paused_since)

    def test_unknown_owner_never_begins_or_rearms_at_contact(self):
        m=PausableContactMachine()
        for t in range(1,500002,50000):self.assertEqual(m.observe(t,t,[sample(gap=-.002)]),[])
        self.assertFalse(m.active)

    def test_resume_at_deadline_cancels_and_needs_clear_rearm(self):
        m=active();m.observe(250001,250001,[])
        e=m.observe(330001,330001,[owned(),owned('b')])
        self.assertEqual([x['phase'] for x in e],['cancel']);self.assertFalse(m.active)
        self.assertEqual(m.observe(350001,350001,[owned(),owned('b')]),[])


if __name__=='__main__':unittest.main()

from tests.fixtures_local import CatalogCase
from civic_facilities.contracts import Rejected
from civic_facilities.signboard_renames.contracts import APPLIED, HELD
from civic_facilities.signboard_renames.resolution import (
    NameRegistry, NameClaim, detect_name_phrases, name_filter_for_query, normalize_name, title_name,
)

FRIDAY = 1796100000
WINDOW = 1800  # 30 minutes, keeps probes inside the fixture's calendar windows
DURING = FRIDAY + 60
AFTER = FRIDAY + WINDOW + 60
BEFORE = FRIDAY - 100

ORCHARD_OLD = '果园街服务站'
ORCHARD_NEW = '果园新舍'
DOCK_OLD = '十号码头步道'
LIGHTHOUSE_NEW = '灯塔新亭'


class SignboardCase(CatalogCase):
    def names(self, edition=None):
        edition = edition or self.portal.site_registry.site_snapshot()
        return NameRegistry(edition.name_claims)

    def lookup(self, name, at):
        result = self.perform(site_query_value=f'{name} borough:harbor', site_as_of=at)
        return [item['navigation_facility'] for item in result['items']]

    def record(self, key):
        return next(item for item in self.portal.site_registry.site_snapshot().facility_notice_records
                    if item['id'] == key)


class TestRenamePublication(SignboardCase):
    def rename(self, base, operation_id, rows):
        return self.portal.site_registry.publish(
            {'base': base, 'operation_id': operation_id, 'renames': rows})

    def rename_row(self, key, new_name, effective_at=FRIDAY, transition_seconds=WINDOW):
        return {'id': key, 'new_name': new_name,
                'effective_at': effective_at, 'transition_seconds': transition_seconds}

    def test_applied_rename_returns_effective_new_name_in_receipt(self):
        receipt = self.rename(1, 'orchard-rename', [self.rename_row('orchard-side', ORCHARD_NEW)])
        self.assertEqual(receipt['revision'], 2)
        applied = receipt['renames']['applied']
        self.assertEqual(len(applied), 1)
        self.assertEqual(applied[0]['id'], 'orchard-side')
        self.assertEqual(applied[0]['status'], APPLIED)
        self.assertEqual(applied[0]['new_name'], normalize_name(ORCHARD_NEW))
        self.assertEqual(applied[0]['expires_at'], FRIDAY + WINDOW)
        self.assertEqual(receipt['renamed'], 1)

    def test_new_name_search_points_to_the_renamed_toilet(self):
        self.rename(1, 'orchard-rename', [self.rename_row('orchard-side', ORCHARD_NEW)])
        self.assertEqual(self.lookup(ORCHARD_NEW, DURING), ['orchard-side'])
        self.assertEqual(self.record('orchard-side')['facility_title'],
                         'Accessible Restroom · 果园新舍')

    def test_failed_publication_keeps_the_previous_notice(self):
        # A rename targeting a missing id is a hard error: the whole transaction
        # rolls back and the prior revision and postings remain authoritative.
        before = self.portal.site_registry.current_site()
        with self.assertRaises(Rejected) as fault:
            self.rename(1, 'bad-rename', [self.rename_row('does-not-exist', '幻影公厕')])
        self.assertEqual(fault.exception.code, 'rename-target-missing')
        self.assertEqual(self.portal.site_registry.current_site(), before)
        # The original notice is unchanged and still resolvable.
        self.assertEqual(self.lookup(ORCHARD_OLD, DURING), ['orchard-side'])

    def test_retry_of_same_rename_list_creates_no_new_release(self):
        body = {'base': 1, 'operation_id': 'same-batch',
                'renames': [self.rename_row('orchard-side', ORCHARD_NEW)]}
        first = self.portal.site_registry.publish(body)
        retry = self.portal.site_registry.publish(dict(body))
        self.assertEqual(first, retry)
        self.assertEqual(self.portal.site_registry.current_site(), first['revision'])

    def test_same_operation_id_with_different_content_is_conflict(self):
        self.rename(1, 'shared-id', [self.rename_row('orchard-side', ORCHARD_NEW)])
        with self.assertRaises(Rejected) as fault:
            self.portal.site_registry.publish({'base': 2, 'operation_id': 'shared-id',
                                                'renames': [self.rename_row('lane-plaza', LIGHTHOUSE_NEW)]})
        self.assertEqual(fault.exception.code, 'operation-id-in-use')

    def test_rename_cannot_share_amendment_with_upsert_or_remove(self):
        row = self.rename_row('orchard-side', ORCHARD_NEW)
        with self.assertRaises(Rejected) as fault:
            self.portal.site_registry.publish({'base': 1, 'operation_id': 'overlap',
                                                'renames': [row], 'remove': ['orchard-side']})
        self.assertEqual(fault.exception.code, 'overlapping-publication')

    def test_duplicate_new_name_within_a_batch_is_rejected(self):
        with self.assertRaises(Rejected) as fault:
            self.rename(1, 'dup', [
                self.rename_row('orchard-side', '同名公厕'),
                self.rename_row('lane-plaza', '同名公厕'),
            ])
        self.assertEqual(fault.exception.code, 'duplicate-new-name')


class TestTransitionWindow(SignboardCase):
    def setUp(self):
        super().setUp()
        self.portal.site_registry.publish({'base': 1, 'operation_id': 'orchard-rename', 'renames': [
            {'id': 'orchard-side', 'new_name': ORCHARD_NEW,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})

    def test_full_old_name_only_reaches_original_toilet_during_window(self):
        self.assertEqual(self.lookup(ORCHARD_OLD, DURING), ['orchard-side'])

    def test_new_name_resolves_once_effective(self):
        self.assertEqual(self.lookup(ORCHARD_NEW, DURING), ['orchard-side'])

    def test_new_name_does_not_resolve_before_effective_at(self):
        self.assertEqual(self.lookup(ORCHARD_NEW, BEFORE), [])

    def test_old_name_resolves_before_the_rename_takes_effect(self):
        self.assertEqual(self.lookup(ORCHARD_OLD, BEFORE), ['orchard-side'])

    def test_old_name_stops_resolving_when_window_expires(self):
        self.assertEqual(self.lookup(ORCHARD_OLD, AFTER), [])
        # The renamed toilet keeps serving under its new name.
        self.assertEqual(self.lookup(ORCHARD_NEW, AFTER), ['orchard-side'])

    def test_claims_use_left_closed_right_open_window(self):
        registry = self.names()
        # Exactly at expiry the former name is no longer active.
        self.assertIsNone(registry.resolve(normalize_name(ORCHARD_OLD), FRIDAY + WINDOW))
        # One second before expiry it still binds the original toilet.
        self.assertEqual(registry.resolve(normalize_name(ORCHARD_OLD), FRIDAY + WINDOW - 1), 'orchard-side')

    def test_generic_keyword_query_is_unaffected_by_name_filtering(self):
        result = self.perform(site_query_value='loo borough:harbor', site_as_of=DURING)
        ids = {item['navigation_facility'] for item in result['items']}
        # The ordinary lexical recall still returns every open harbor toilet.
        self.assertIn('orchard-side', ids)
        self.assertIn('promenade-lift', ids)


class TestBatchAdjudication(SignboardCase):
    def test_dock_is_held_while_lighthouse_takes_effect_in_one_release(self):
        # Orchard has already renamed; its old name is inside a protected window.
        self.portal.site_registry.publish({'base': 1, 'operation_id': 'orchard-rename', 'renames': [
            {'id': 'orchard-side', 'new_name': ORCHARD_NEW,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})
        receipt = self.portal.site_registry.publish({'base': 2, 'operation_id': 'friday-batch', 'renames': [
            {'id': 'promenade-lift', 'new_name': ORCHARD_OLD,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
            {'id': 'lane-plaza', 'new_name': LIGHTHOUSE_NEW,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})
        # One release, not two, so the same-day street-sign acceptance stays whole.
        self.assertEqual(receipt['revision'], 3)
        self.assertEqual([row['id'] for row in receipt['renames']['applied']], ['lane-plaza'])
        held = receipt['renames']['held']
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]['id'], 'promenade-lift')
        self.assertEqual(held[0]['status'], HELD)
        self.assertEqual(held[0]['blocked_by'], 'orchard-side')
        self.assertEqual(held[0]['reason'], 'new-name-matches-protected-old-name')
        self.assertEqual(receipt['renamed'], 1)
        self.assertEqual(receipt['rename_held'], 1)

    def test_held_dock_keeps_its_old_notice_and_old_name_resolution(self):
        self.portal.site_registry.publish({'base': 1, 'operation_id': 'orchard-rename', 'renames': [
            {'id': 'orchard-side', 'new_name': ORCHARD_NEW,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})
        self.portal.site_registry.publish({'base': 2, 'operation_id': 'friday-batch', 'renames': [
            {'id': 'promenade-lift', 'new_name': ORCHARD_OLD,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
            {'id': 'lane-plaza', 'new_name': LIGHTHOUSE_NEW,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})
        # The held dock never changed title and remains on its original name.
        self.assertEqual(self.record('promenade-lift')['facility_title'],
                         'Accessible Restroom · 十号码头步道')
        self.assertEqual(self.lookup(DOCK_OLD, DURING), ['promenade-lift'])
        # The protected name still points exclusively at the orchard.
        self.assertEqual(self.lookup(ORCHARD_OLD, DURING), ['orchard-side'])
        # Meanwhile the lighthouse rename is live.
        self.assertEqual(self.lookup(LIGHTHOUSE_NEW, DURING), ['lane-plaza'])

    def test_blocked_rename_can_be_applied_after_protection_expires(self):
        self.portal.site_registry.publish({'base': 1, 'operation_id': 'orchard-rename', 'renames': [
            {'id': 'orchard-side', 'new_name': ORCHARD_NEW,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})
        first = self.portal.site_registry.publish({'base': 2, 'operation_id': 'friday-batch', 'renames': [
            {'id': 'promenade-lift', 'new_name': ORCHARD_OLD,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})
        self.assertEqual(first['renames']['held'][0]['id'], 'promenade-lift')
        # After the orchard's old-name window lapses, the dock claim is free.
        retry = self.portal.site_registry.publish({'base': 3, 'operation_id': 'dock-resubmit', 'renames': [
            {'id': 'promenade-lift', 'new_name': ORCHARD_OLD,
             'effective_at': AFTER, 'transition_seconds': WINDOW},
        ]})
        self.assertEqual([row['id'] for row in retry['renames']['applied']], ['promenade-lift'])

    def test_new_name_matching_a_live_title_is_held_as_live_collision(self):
        # The dock tries to take the lighthouse's currently-live title.
        lighthouse_name = title_name(self.record('lane-plaza'))
        receipt = self.portal.site_registry.publish({'base': 1, 'operation_id': 'collision', 'renames': [
            {'id': 'promenade-lift', 'new_name': lighthouse_name,
             'effective_at': FRIDAY, 'transition_seconds': WINDOW},
        ]})
        held = receipt['renames']['held']
        self.assertEqual(held[0]['id'], 'promenade-lift')
        self.assertEqual(held[0]['reason'], 'new-name-matches-live-title')
        self.assertEqual(held[0]['blocked_by'], 'lane-plaza')


class TestNameResolutionPrimitives(SignboardCase):
    def test_normalize_name_folds_case_spaces_and_width(self):
        self.assertEqual(normalize_name('  果园街　服务站 '), '果园街 服务站')
        self.assertEqual(normalize_name('Harbor Loo'), normalize_name('harbor   loo'))

    def test_detect_consumes_only_complete_registered_names(self):
        registry = NameRegistry((
            NameClaim('果园街服务站', 'orchard-side', 0, 4_102_444_800, 'current'),
        ))
        names, remaining = detect_name_phrases(('果园街服务站',), registry)
        self.assertEqual(names, ('果园街服务站',))
        self.assertEqual(remaining, ())
        # A partial token is not a registered name and stays lexical.
        names, remaining = detect_name_phrases(('果园', 'loo'), registry)
        self.assertEqual(names, ())
        self.assertEqual(remaining, ('果园', 'loo'))

    def test_filter_returns_empty_when_no_claim_is_active(self):
        registry = NameRegistry((
            NameClaim('旧名', 'x', 0, 10, 'former'),
        ))
        _, _, allowed = name_filter_for_query(('旧名',), registry, at=20)
        self.assertEqual(allowed, frozenset())

    def test_two_name_phrases_intersect_their_owners(self):
        registry = NameRegistry((
            NameClaim('甲', 'same', 0, 100, 'current'),
            NameClaim('乙', 'same', 0, 100, 'current'),
            NameClaim('丙', 'other', 0, 100, 'current'),
        ))
        _, _, allowed = name_filter_for_query(('甲', '乙'), registry, at=50)
        self.assertEqual(allowed, frozenset({'same'}))
        _, _, disjoint = name_filter_for_query(('甲', '丙'), registry, at=50)
        self.assertEqual(disjoint, frozenset())

    def test_invalid_rename_fields_are_rejected(self):
        for bad in ({'id': 'orchard-side'}, {'id': 'orchard-side', 'new_name': '   '},
                    {'id': 'orchard-side', 'new_name': 'x', 'effective_at': 'soon'},
                    {'id': 'orchard-side', 'new_name': 'x', 'effective_at': 1, 'transition_seconds': 0}):
            with self.assertRaises(Rejected):
                self.portal.site_registry.publish(
                    {'base': 1, 'operation_id': 'invalid-' + str(bad.get('effective_at')), 'renames': [bad]})

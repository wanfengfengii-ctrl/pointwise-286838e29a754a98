from tests.support import TourCase


class HandoffTests(TourCase):
    def prepare(self):
        self.old_table()
        self.put_proof('new')
        self.open_call('legacy')
        self.digit('l1', '2', call_id='legacy', tick=1)
        self.digit('l2', '3', call_id='legacy', tick=2)
        self.close_call('legacy')
        self.open_call('B')
        self.digit('b1', '2', call_id='B', tick=3)
        self.digit('b2', '3', call_id='B', tick=4)
        self.open_call('A')
        first = self.digit('a1', '2', tick=10)
        self.clock(11)
        self.activate('change', 'new')
        return first

    def handoff(self, handoff_id='H1', source='A', selection=1, target='B'):
        return self.request(
            'handoff_selection', handoff_id=handoff_id, from_call_id=source,
            selection_id=selection, to_call_id=target,
        )

    def test_target_completes_original_round(self):
        first = self.prepare()
        receipt = self.handoff()
        self.assertEqual(receipt, {
            'handoff_id': 'H1', 'from_call_id': 'A', 'selection_id': 1,
            'to_call_id': 'B', 'tick': 11, 'state': 'handed_off', 'result': None,
        })
        self.assertEqual(self.close_call('A')['playback_count'], 0)
        source = self.history('A')
        self.assertEqual(source['handoffs'], [{
            'handoff_id': 'H1', 'from_call_id': 'A', 'selection_id': 1,
            'to_call_id': 'B', 'tick': 11,
        }])
        self.assertEqual(source['playback'], [])

        played = self.digit('b3', '3', call_id='B')
        self.assertEqual((played['state'], played['selection']['call_id'],
                          played['selection']['selection_id'], played['selection']['digits']), (
            'played', 'A', 1, '23',
        ))
        playback = played['playback']
        self.assertEqual((playback['call_id'], playback['sequence'], playback['selection_id'],
                          playback['version'], playback['recording_version'],
                          playback['handoff_id'], playback['origin_call_id'],
                          playback['origin_selection_id'], playback['tick']), (
            'B', 2, 2, 'version:old', 'rec:B', 'H1', 'A', 1, 11,
        ))
        self.assertEqual(self.digit('b3', '3', call_id='B'), played)
        self.assertEqual(first['selection']['deadline'], 12)

        self.clock(12)
        self.close_call('B')
        target = self.history('B')
        self.assertEqual([(item['sequence'], item['selection_id'], item['recording_version'])
                          for item in target['playback']], [
            (1, 1, 'rec:B'), (2, 2, 'rec:B'),
        ])
        self.assertEqual(target['handoffs'], [{
            'handoff_id': 'H1', 'from_call_id': 'A', 'selection_id': 1,
            'to_call_id': 'B', 'tick': 11,
        }])
        self.assertEqual(self.history('A'), source)
        self.assertEqual(self.request('selection', call_id='A', selection_id=1)['playback'],
                         playback)
        self.assertEqual(self.request('playback', call_id='B', selection_id=2)['playback'],
                         [playback])
        self.assertEqual(self.playback('A'), [])

    def test_receipt_replays_after_reopen(self):
        self.prepare()
        receipt = self.handoff()
        with self.assertRaisesRegex(ValueError, 'already been handed off'):
            self.handoff('H2')
        self.restart()
        self.assertEqual(self.handoff(), receipt)
        self.digit('b3', '3', call_id='B')
        self.close_call('A')
        self.close_call('B')
        self.restart()
        self.assertEqual(self.handoff(), receipt)
        with self.assertRaisesRegex(ValueError, 'different parameters'):
            self.handoff(target='legacy')
        self.open_call('F')
        settled = self.handoff('H2', target='F')
        self.assertEqual((settled['state'], settled['result']['state'],
                          settled['result']['playback']['call_id']), ('settled', 'played', 'B'))
        self.assertNotIn('handoffs', self.history('F'))
        self.assertEqual(self.playback('F'), [])

    def test_settled_round_only_reports_result(self):
        self.prepare()
        self.open_call('F')
        self.clock(12)
        receipt = self.handoff('late', target='F')
        self.assertEqual(receipt['state'], 'settled')
        self.assertEqual(receipt['result']['state'], 'played')
        self.assertEqual(receipt['result']['playback']['call_id'], 'A')
        self.assertEqual(self.playback('F'), [])
        self.assertEqual(self.history('A'), {'state': 'not_ready', 'call_id': 'A'})

    def test_rejects_busy_and_wrong_calls(self):
        self.prepare()
        self.open_call('E')
        self.digit('e1', '2', call_id='E', tick=11)
        with self.assertRaisesRegex(ValueError, 'waiting selection'):
            self.handoff(target='E')
        with self.assertRaisesRegex(ValueError, 'different calls'):
            self.handoff(target='A')
        with self.assertRaisesRegex(ValueError, 'target call is closed'):
            self.handoff(target='legacy')
        with self.assertRaises(KeyError):
            self.handoff(target='A2')
        with self.assertRaises(KeyError):
            self.handoff(source='A9')
        self.assertEqual(self.request('selection', call_id='A', selection_id=1)['state'], 'waiting')
        self.assertEqual(self.history('B'), {'state': 'not_ready', 'call_id': 'B'})

    def test_rejects_other_line(self):
        self.prepare()
        with self.service.transaction(self.service.phone) as db:
            db.execute("INSERT INTO lines (line_id) VALUES ('branch')")
        self.request('open_call', call_id='Y', line_id='branch')
        with self.assertRaisesRegex(ValueError, 'same line'):
            self.handoff(target='Y')

    def test_source_replay_and_closed_source(self):
        self.prepare()
        self.handoff()
        self.assertEqual(self.digit('a1', '2')['state'], 'waiting')
        self.close_call('A')
        with self.assertRaisesRegex(ValueError, 'call is closed'):
            self.digit('a1', '2')
        self.assertEqual(self.request('selection', call_id='A', selection_id=1)['state'], 'waiting')
        played = self.digit('b3', '3', call_id='B')
        self.assertEqual(played['state'], 'played')
        self.assertEqual(self.request('selection', call_id='A', selection_id=1)['playback'],
                         played['playback'])
        self.assertEqual(self.digit('b3', '3', call_id='B'), played)

    def test_expiry_settles_on_target(self):
        self.old_table()
        self.open_call('D')
        self.open_call('E')
        self.digit('prime', '2', call_id='D', tick=20)
        self.digit('prime', '2', call_id='E')
        self.assertEqual(self.digit('finish', '3', call_id='E')['state'], 'played')
        self.handoff('H2', source='D', target='E')
        settled = self.clock(22)['settled']
        self.assertEqual([(item['selection']['call_id'], item['state'],
                           item['playback']['call_id'], item['playback']['recording_version'],
                           item['playback']['tick'], item['playback']['sequence'])
                          for item in settled], [('D', 'played', 'E', 'rec:A', 22, 2)])
        self.assertEqual(self.playback('D'), [])

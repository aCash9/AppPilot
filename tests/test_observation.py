from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/app-pilot/toolkit'))
from app_pilot.observation import observe, wait_for
from app_pilot.core import QAError


class ObservationTests(unittest.TestCase):
    def test_ios_identifier_and_text_matching(self):
        tree = {'elements': [{'ref': 'r', 'identifier': 'notes.title', 'label': 'Notes', 'hittable': True}]}
        result = observe(tree, {'identifier': 'notes.title', 'text': 'Note'})
        self.assertTrue(result['visible'])
        self.assertEqual(result['matches'][0]['ref'], 'r')

    def test_android_attributes_are_normalized(self):
        tree = {'elements': [{'ref': 'a', 'resource-id': 'app:id/title', 'text': 'Saved', 'visible-to-user': 'true'}]}
        self.assertTrue(observe(tree, {'identifier': 'app:id/title', 'text': 'Saved', 'exact': True})['visible'])

    def test_empty_or_truncated_tree_cannot_prove_absence(self):
        for tree in ({'elements': []}, {'elements': [{'label': 'Other'}], 'truncated': True}):
            self.assertFalse(observe(tree, {'text': 'Missing'})['absence_confirmed'])

    def test_viewport_miss_cannot_prove_absence(self):
        tree = {'scope': 'viewport', 'elements': [{'label': 'Visible control'}]}
        self.assertFalse(observe(tree, {'text': 'Offscreen row'})['absence_confirmed'])

    def test_non_hittable_does_not_mean_invisible(self):
        result = observe({'elements': [{'label': 'Notes', 'hittable': False}]}, {'text': 'Notes'})
        self.assertIsNone(result['visible'])
        self.assertFalse(result['absence_confirmed'])

    def test_wait_retries_transient_empty_tree(self):
        backend = Mock()
        backend.execute.side_effect = [{'elements': []}, {'elements': [{'label': 'Saved', 'hittable': True}]}]
        result = wait_for(backend, {'text': 'Saved'}, timeout=1, interval=0.001)
        self.assertEqual(result['attempts'], 2)
        self.assertTrue(result['visible'])

    def test_late_inspection_timeout_keeps_prior_observation(self):
        backend = Mock()
        backend.execute.side_effect = [{'elements': []}, QAError('inspection_timeout', 'timeout', {'phase': 'startup'})]
        with self.assertRaises(QAError) as caught:
            wait_for(backend, {'text': 'Saved'}, timeout=1, interval=0.001)
        self.assertEqual(caught.exception.details['attempts'], 2)
        self.assertEqual(caught.exception.details['phase'], 'startup')
        self.assertEqual(caught.exception.details['previous_observation']['matches'], [])

    def test_setup_error_is_not_retried_or_called_absent(self):
        backend = Mock(); backend.execute.side_effect = QAError('setup_required', 'helper missing')
        with self.assertRaises(QAError) as error:
            wait_for(backend, {'text': 'Notes'}, timeout=1)
        self.assertEqual(error.exception.code, 'setup_required')
        self.assertEqual(backend.execute.call_count, 1)

    def test_wait_has_bounded_timeout(self):
        backend = Mock(); backend.execute.return_value = {'elements': []}
        with self.assertRaises(QAError) as error:
            wait_for(backend, {'text': 'Notes'}, timeout=0.02, interval=0.005)
        self.assertEqual(error.exception.code, 'wait_timeout')
        self.assertEqual(error.exception.details['last_observation']['tree_status'], 'unavailable')

    def test_wait_forwards_selectors_to_viewport_inspection(self):
        backend = Mock()
        backend.execute.return_value = {'scope':'viewport', 'elements':[{'identifier':'qa.save', 'hittable':True}]}
        backend.execute.return_value['elements'][0]['label']='Save'
        wait_for(backend, {'identifier':'qa.save','text':'Save','exact':True}, app='org.qa', timeout=1)
        backend.execute.assert_called_once_with('ui.screen', {'identifier':'qa.save','text':'Save','exact':True,'app':'org.qa'})

    def test_presence_wait_rejects_offscreen_match(self):
        backend=Mock()
        backend.execute.return_value={'scope':'viewport','elements':[{'identifier':'qa.row','in_viewport':False,'visible':False}]}
        with self.assertRaises(QAError):
            wait_for(backend, {'identifier':'qa.row'}, mode='present', timeout=0.005, interval=0.001)

    def test_complete_viewport_query_can_verify_scoped_nonvisibility(self):
        result=observe({'scope':'viewport','inspection_complete':True,'inspected_count':3,'elements':[]}, {'text':'Saved'})
        self.assertTrue(result['absence_confirmed'])
        self.assertEqual(result['absence_scope'],'viewport accessibility')
        for tree in ({'scope':'viewport','elements':[]},
                     {'scope':'viewport','inspection_complete':True,'inspected_count':0,'elements':[]},
                     {'scope':'viewport','inspection_complete':True,'truncated':True,'elements':[]}):
            self.assertFalse(observe(tree, {'text':'Saved'})['absence_confirmed'])

    def test_unknown_visibility_never_passes_negative_wait(self):
        backend=Mock(); backend.execute.return_value={'scope':'viewport','inspection_complete':True,
            'elements':[{'label':'Saved','in_viewport':True,'hittable':False}]}
        with self.assertRaises(QAError):
            wait_for(backend, {'text':'Saved'}, mode='absent', timeout=0.005, interval=0.001)

    def test_presence_wait_accepts_only_in_viewport_geometry(self):
        backend=Mock(); backend.execute.return_value={'scope':'viewport','elements':[{'identifier':'qa.title','in_viewport':True}]}
        result=wait_for(backend,{'identifier':'qa.title'},mode='present',timeout=1)
        self.assertEqual(result['condition'],'present')
        self.assertIsNone(result['visible'])

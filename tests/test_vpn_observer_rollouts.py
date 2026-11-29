"""Reviewed batches preserve identity and privilege boundaries across the bridge."""
import copy
import json
from unittest import TestCase
from unittest.mock import call, patch
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from test_vpn_observer_hosts import HOST, JOB, TOKEN, batch as selection, host, job
from app import vpn_fleet as fleet, vpn_observer_hosts as hosts

BATCH = str(UUID(int=103))
PLAN_TOKEN = 'opaque-plan-token-' + 'a' * 128


def evidence():
    return {'tag': 'v2.036', 'commit': 'a' * 40, 'published_at': 1799999000,
            'checked_at': 1800000000, 'url': hosts.RELEASE_URL + 'v2.036'}


def rollout():
    return {'id': BATCH, 'generation': 3, 'version': 1, 'state': 'active',
            'action': 'upgrade', 'release': 'v2.036', 'created': 1800000000,
            'updated': 1800000000, 'stop_reason': None, 'stop_job_id': None,
            'job_ids': [JOB], 'counts': {state: int(state == 'queued') for state in hosts.JOB_STATES},
            'release_check': evidence(), 'commit_pinned': False}


def current():
    return {**host(), 'batches': []}


def preview():
    return {'host': current(), 'plan': {'schema_version': 1, 'host_id': HOST,
            'host_version': 2, 'host_generation': 3, 'generated_at': 1800000000,
            'expires_at': 1800000180, 'read_only': True, 'stop_on_failure': True,
            'can_start': True, 'items': selection()['items'], 'release_check': evidence(),
            'commit_pinned': False, 'plan_token': PLAN_TOKEN}}


class ObserverRolloutBridge(TestCase):
    def setUp(self):
        self.user = {'id': UUID(int=1), 'role': 'admin'}
        app = FastAPI()
        app.include_router(fleet.router_for(lambda: self.user))
        self.client = TestClient(app)

    def test_plan_is_read_only_for_admin_without_mutation_uuid(self):
        with patch.object(fleet, 'relay', return_value=JSONResponse(preview())) as relay:
            response = self.client.post('/api/v1/vpn/fleet/observer_host_plan',
                                        json={'payload': selection()})
            self.assertEqual(response.status_code, 200)
            relay.assert_called_once_with('observer_host_plan', self.user, selection())
        with patch.object(fleet, 'relay') as relay:
            response = self.client.post('/api/v1/vpn/fleet/observer_host_batch_cancel',
                json={'request_id': str(UUID(int=44)), 'payload': {
                    'id': HOST, 'version': 2, 'batch_id': BATCH, 'batch_version': 1}})
            self.assertEqual(response.status_code, 403)
            relay.assert_not_called()

    def test_legacy_shop_never_receives_reviewed_request(self):
        cases = [('observer_host_plan', selection(), None),
                 ('observer_host_jobs', {**selection(), 'plan_token': PLAN_TOKEN}, UUID(int=45)),
                 ('observer_host_batch_cancel', {'id': HOST, 'version': 2,
                    'batch_id': BATCH, 'batch_version': 1}, UUID(int=46))]
        for action, payload, rid in cases:
            with self.subTest(action=action), patch.object(fleet, '_relay', return_value=JSONResponse(
                    {'capabilities': {'observer_hosts': True, 'observer_host_rollouts': False}})) as relay:
                with self.assertRaises(HTTPException) as error:
                    fleet.relay(action, self.user, payload, rid)
                self.assertEqual(error.exception.detail, 'wg_observer_host_rollout_upgrade_required')
                relay.assert_called_once_with('snapshot', self.user)

    def test_supported_review_preserves_opaque_token_and_exact_request_id(self):
        payload = {**selection(), 'plan_token': PLAN_TOKEN}
        rid = UUID(int=47)
        response = JSONResponse({'host': current(), 'jobs': [job()], 'batch': rollout()})
        with patch.object(fleet, '_relay', side_effect=[JSONResponse({'capabilities': {
                'observer_hosts': True, 'observer_host_rollouts': True}}), response]) as relay:
            self.assertIs(fleet.relay('observer_host_jobs', self.user, payload, rid), response)
            self.assertEqual(relay.call_args_list, [call('snapshot', self.user),
                call('observer_host_jobs', self.user, payload, rid)])

    def test_new_payloads_reject_mixed_actions_releases_and_boolean_versions(self):
        changes = [{'action': 'install'}, {'release': 'v2.035'}]
        for change in changes:
            value = selection()
            second = {**value['items'][0], 'installation_id': 'wg2', **change}
            value['items'].append(second)
            for action, payload in [('observer_host_plan', value),
                                    ('observer_host_jobs', {**value, 'plan_token': PLAN_TOKEN})]:
                with self.subTest(action=action, change=change), self.assertRaises(HTTPException):
                    fleet.payload_for(action, payload)
            # Old callers may still send heterogeneous direct jobs.
            self.assertEqual(len(fleet.payload_for('observer_host_jobs', value)['items']), 2)
        for version in (True, 0, '1'):
            with self.assertRaises(HTTPException):
                fleet.payload_for('observer_host_batch_cancel', {'id': HOST, 'version': 2,
                    'batch_id': BATCH, 'batch_version': version})

    def test_plan_matches_exact_host_selection_and_safe_catalogue_evidence(self):
        result = fleet.project('observer_host_plan', preview(), False, selection())
        self.assertEqual(result['plan']['items'], selection()['items'])
        self.assertFalse(result['plan']['commit_pinned'])
        self.assertEqual(result['plan']['plan_token'], PLAN_TOKEN)
        bad = [({'host_id': str(UUID(int=777))}), {'host_version': 3}, {'host_generation': True},
               {'read_only': False}, {'stop_on_failure': False}, {'commit_pinned': True},
               {'expires_at': 1800000181}, {'plan_token': 'x' * 2049}]
        for change in bad:
            value = preview()
            value['plan'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                fleet.project('observer_host_plan', value, False, selection())
        for field, value in (('url', 'https://attacker.invalid/' + TOKEN),
                             ('tag', 'v2.035'), ('commit', TOKEN), ('published_at', True)):
            data = preview()
            data['plan']['release_check'][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                hosts.project('observer_host_plan', data, selection(), fleet.BRIDGE_URL)
        value = preview()
        value['plan']['items'][0]['fingerprint'] = 'b' * 64
        with self.assertRaises(ValueError):
            hosts.project('observer_host_plan', value, selection(), fleet.BRIDGE_URL)

    def test_batch_projection_drops_local_diagnostics_but_keeps_failure_counts(self):
        value = rollout()
        value.update(command=TOKEN, local_path=TOKEN, raw_exception=TOKEN)
        value['release_check']['secret'] = TOKEN
        projected = hosts.batch(value)
        self.assertNotIn(TOKEN, json.dumps(projected))
        self.assertEqual(sum(projected['counts'].values()), len(projected['job_ids']))
        for change in ({'commit_pinned': True}, {'job_ids': [JOB, JOB]}, {'generation': True},
                       {'stop_reason': TOKEN}, {'stop_job_id': str(UUID(int=999))}, {'state': 'finished'}):
            invalid = {**value, **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                hosts.batch(invalid)
        value['counts']['queued'] = True
        with self.assertRaises(ValueError):
            hosts.batch(value)

    def test_planned_enqueue_and_cancel_reject_mixed_batch_identity(self):
        value = {'host': current(), 'jobs': [job()], 'batch': rollout()}
        payload = {**selection(), 'plan_token': PLAN_TOKEN}
        self.assertEqual(hosts.project('observer_host_jobs', value, payload, fleet.BRIDGE_URL)['batch']['id'], BATCH)
        value['batch']['job_ids'] = [str(UUID(int=333))]
        with self.assertRaises(ValueError):
            hosts.project('observer_host_jobs', value, payload, fleet.BRIDGE_URL)
        value = {'host': current(), 'batch': rollout()}
        requested = {'id': HOST, 'version': 2, 'batch_id': BATCH, 'batch_version': 1}
        with self.assertRaises(ValueError):
            hosts.project('observer_host_batch_cancel', value, requested, fleet.BRIDGE_URL)
        value['batch']['counts'].update(queued=0, cancelled=1)
        value['batch'].update(state='finished', version=2, stop_reason='cancelled')
        projected = hosts.project('observer_host_batch_cancel', value, requested, fleet.BRIDGE_URL)
        self.assertEqual(projected['batch']['counts']['cancelled'], 1)
        requested['batch_id'] = str(UUID(int=555))
        with self.assertRaises(ValueError):
            hosts.project('observer_host_batch_cancel', value, requested, fleet.BRIDGE_URL)

    def test_declared_rollouts_require_valid_batch_inventory(self):
        value = {'nodes': [], 'operations': [], 'policy': {'enabled': False, 'version': 1},
                 'capabilities': {'observer_hosts': True, 'observer_host_rollouts': True},
                 'observer_hosts': [host()]}
        with self.assertRaises(ValueError):
            fleet.project('snapshot', value, False)
        value['observer_hosts'][0]['batches'] = [rollout()]
        self.assertEqual(fleet.project('snapshot', value, False)['observer_hosts'][0]['batches'][0]['id'], BATCH)
        value['observer_hosts'][0]['batches'] *= 2
        with self.assertRaises(ValueError):
            fleet.project('snapshot', value, False)

    def test_recover_plan_has_no_catalogue_or_tag(self):
        selected, value = selection(), preview()
        selected['items'][0].update(action='recover')
        selected['items'][0].pop('release')
        value['plan'].update(items=copy.deepcopy(selected['items']), release_check=None)
        projected = hosts.project('observer_host_plan', value, selected, fleet.BRIDGE_URL)
        self.assertIsNone(projected['plan']['release_check'])
        value['plan']['release_check'] = evidence()
        with self.assertRaises(ValueError):
            hosts.project('observer_host_plan', value, selected, fleet.BRIDGE_URL)

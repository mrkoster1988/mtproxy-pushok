"""Observer control capability, identity and secret boundaries in the Mini bridge."""
import copy
import json
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import call, patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'api'))

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from app import vpn_fleet as fleet, vpn_observer_hosts as hosts


HOST = str(UUID(int=101))
JOB = str(UUID(int=102))
TOKEN = 'synthetic-host-bearer-must-not-leak-1234567890'


def installation():
    return {'id': 'wg1', 'kind': 'server', 'name': 'wg1',
            'binding': {'server_id': 'server-1', 'server_version': 2,
                        'probe_id': 'probe-1', 'generation': 3},
            'fingerprint': 'a' * 64, 'status': 'installed', 'release': 'v2.035',
            'timer_enabled': True, 'timer_active': False, 'error_code': None,
            'reported_at': 1800000000, 'binding_status': 'current'}


def job():
    return {'id': JOB, 'installation_id': 'wg1', 'action': 'upgrade',
            'release': 'v2.036', 'state': 'queued', 'error_code': None,
            'created': 1800000000, 'updated': 1800000000}


def host():
    return {'id': HOST, 'name': 'Внешняя проверка', 'version': 2, 'generation': 3,
            'status': 'active', 'last_seen': 1800000000, 'online': True,
            'installations': [installation()], 'jobs': [job()]}


def enrollment():
    poll = 'https://pushok.shop/shop/api/admin/wg-fleet/observer-hosts/poll'
    return {'host': host(), 'host_enrollment': {'host_id': HOST, 'generation': 3, 'token': TOKEN},
            'host_setup': {'schema_version': 1, 'poll_url': poll, 'config_template': {
                'schema_version': 1, 'host_id': HOST, 'generation': 3, 'poll_url': poll,
                'token_file': '<PRIVATE_HOST_TOKEN_FILE>', 'state_file': '<PERSISTENT_HOST_STATE_FILE>',
                'installations': []}}}


def batch():
    return {'id': HOST, 'version': 2, 'items': [{'installation_id': 'wg1',
            'fingerprint': 'a' * 64, 'action': 'upgrade', 'release': 'v2.036'}]}


class ObserverHostBridge(TestCase):
    def setUp(self):
        self.user = {'id': UUID(int=1), 'role': 'admin'}
        app = FastAPI()
        app.include_router(fleet.router_for(lambda: self.user))
        self.client = TestClient(app)

    def test_reads_are_projected_without_host_secrets_or_local_paths(self):
        value = host()
        value.update(token=TOKEN, token_hash=TOKEN, last_response=TOKEN)
        value['installations'][0].update(config_file=TOKEN, token_file=TOKEN, private_key=TOKEN,
                                         last_probe='healthy')
        value['installations'][0]['binding']['private_key'] = TOKEN
        value['installations'][0]['error_code'] = TOKEN
        value['jobs'][0].update(fingerprint=TOKEN, assignment={'secret': TOKEN}, command=TOKEN)
        projected = hosts.host(value)
        self.assertNotIn(TOKEN, json.dumps(projected))
        self.assertNotIn('last_probe', projected['installations'][0])
        self.assertEqual(projected['installations'][0]['error_code'], 'agent_error')
        self.assertNotIn('traffic_verified', projected)

    def test_old_shop_has_no_host_controls_or_unvalidated_inventory(self):
        value = {'nodes': [], 'operations': [], 'policy': {'enabled': False, 'version': 1},
                 'observer_hosts': [{'token': TOKEN}]}
        projected = fleet.project('snapshot', value, False)
        self.assertFalse(projected['capabilities']['observer_hosts'])
        self.assertEqual(projected['observer_hosts'], [])
        value['capabilities'] = {'observer_hosts': 1}
        self.assertFalse(fleet.project('snapshot', value, True)['capabilities']['observer_hosts'])
        value['capabilities']['observer_hosts'] = True
        with self.assertRaises(ValueError):
            fleet.project('snapshot', value, True)
        value['observer_hosts'] = [host()]
        self.assertEqual(fleet.project('snapshot', value, False)['observer_hosts'][0]['id'], HOST)

    def test_every_host_mutation_requires_developer_before_transport(self):
        with patch.object(fleet, 'relay') as relay:
            for action in hosts.ACTIONS:
                response = self.client.post('/api/v1/vpn/fleet/' + action,
                    json={'request_id': str(UUID(int=3)), 'payload': batch()})
                self.assertEqual(response.status_code, 403)
            relay.assert_not_called()

    def test_host_payloads_reject_shell_paths_duplicates_and_ambiguous_releases(self):
        self.user['is_developer'] = True
        invalid_items = [
            {'installation_id': '../wg1'}, {'installation_id': '/wg1'},
            {'fingerprint': 'prefix' + 'a' * 64}, {'action': 'shell'},
            {'release': 'prefixv2.036'}, {'release': 'https://attacker.invalid/code.py'},
            {'release': None}, {'action': 'recover'}, {'command': TOKEN}, {'path': TOKEN},
        ]
        with patch.object(fleet, 'relay') as relay:
            for change in invalid_items:
                payload = batch()
                payload['items'][0].update(change)
                response = self.client.post('/api/v1/vpn/fleet/observer_host_jobs',
                    json={'request_id': str(UUID(int=4)), 'payload': payload})
                self.assertEqual(response.status_code, 422, change)
                self.assertNotIn(TOKEN, response.text)
            payload = batch()
            payload['items'] *= 2
            self.assertEqual(self.client.post('/api/v1/vpn/fleet/observer_host_jobs',
                json={'request_id': str(UUID(int=4)), 'payload': payload}).status_code, 422)
            relay.assert_not_called()
        recover = batch()
        recover['items'][0].update(action='recover')
        del recover['items'][0]['release']
        self.assertEqual(fleet.payload_for('observer_host_jobs', recover), recover)

    def test_capability_preflight_never_sends_unsupported_host_mutation(self):
        for supported in (False, None):
            with patch.object(fleet, '_relay', return_value=JSONResponse(
                    {'capabilities': {'observer_hosts': supported}})) as relay:
                with self.assertRaises(HTTPException) as error:
                    fleet.relay('observer_host_jobs', self.user, batch(), UUID(int=5))
                self.assertEqual(error.exception.detail, 'wg_observer_host_upgrade_required')
                relay.assert_called_once_with('snapshot', self.user)
        with patch.object(fleet, '_relay', side_effect=HTTPException(503, 'unavailable')) as relay:
            with self.assertRaises(HTTPException):
                fleet.relay('observer_host_jobs', self.user, batch(), UUID(int=5))
            relay.assert_called_once_with('snapshot', self.user)

    def test_supported_preflight_preserves_exact_batch_and_request_id(self):
        payload = batch()
        reply = JSONResponse({'host': host(), 'jobs': [job()]})
        with patch.object(fleet, '_relay', side_effect=[JSONResponse(
                {'capabilities': {'observer_hosts': True}}), reply]) as relay:
            self.assertIs(fleet.relay('observer_host_jobs', self.user, payload, UUID(int=6)), reply)
            self.assertEqual(relay.call_args_list, [call('snapshot', self.user),
                call('observer_host_jobs', self.user, payload, UUID(int=6))])

    def test_only_current_enrollment_exports_host_token(self):
        original = enrollment()
        original['host_setup']['instructions'] = [TOKEN]
        original['host_setup']['config_template']['secret'] = TOKEN
        result = fleet.project('observer_host_enroll', original, True, {'name': 'Внешняя проверка'})
        self.assertEqual(result['host_enrollment']['token'], TOKEN)
        self.assertNotIn(TOKEN, json.dumps(result['host_setup']))
        self.assertEqual(result['host_setup']['config_template']['installations'], [])
        for action in ('observer_host_revoke', 'observer_host_jobs', 'observer_host_cancel'):
            value = {'host': host(), 'host_enrollment': original['host_enrollment'],
                     'jobs': [job()], 'job': job()}
            requested = batch() if action == 'observer_host_jobs' else {'id': HOST, 'job_id': JOB}
            self.assertNotIn(TOKEN, json.dumps(fleet.project(action, value, True, requested)))
        with self.assertRaises(ValueError):
            fleet.project('observer_host_enroll', original, False, {})

    def test_enrollment_rejects_mixed_identity_and_token_destination(self):
        changes = [
            ('host_enrollment', 'host_id', str(UUID(int=333))),
            ('host_enrollment', 'generation', 4),
            ('host_enrollment', 'generation', True),
            ('host_setup', 'poll_url', 'https://attacker.invalid/observer-hosts/poll'),
            ('host_setup', 'poll_url', enrollment()['host_setup']['poll_url'] + '?token=' + TOKEN),
        ]
        for field, key, value in changes:
            original = enrollment()
            original[field][key] = value
            with self.assertRaises(ValueError, msg=(field, key)):
                fleet.project('observer_host_enroll', original, True, {})
        for key, value in (('host_id', str(UUID(int=333))), ('generation', 4),
                           ('state_file', '/actual/private/state'), ('installations', [installation()])):
            original = enrollment()
            original['host_setup']['config_template'][key] = value
            with self.assertRaises(ValueError, msg=key):
                fleet.project('observer_host_enroll', original, True, {})

    def test_jobs_reply_must_match_the_reviewed_batch(self):
        result = {'host': host(), 'jobs': [job()]}
        self.assertEqual(fleet.project('observer_host_jobs', result, True, batch())['jobs'][0]['id'], JOB)
        for change in ({'installation_id': 'wg2'}, {'release': 'v2.037'},
                       {'action': 'install'}, {'id': 'bad-id'}):
            broken = copy.deepcopy(result)
            broken['jobs'][0].update(change)
            with self.assertRaises(ValueError):
                fleet.project('observer_host_jobs', broken, True, batch())
        for rows in ([], [job(), job()]):
            with self.assertRaises(ValueError):
                fleet.project('observer_host_jobs', {'host': host(), 'jobs': rows}, True, batch())
        result['host']['id'] = str(UUID(int=444))
        with self.assertRaises(ValueError):
            fleet.project('observer_host_jobs', result, True, batch())

    def test_uuid_slots_and_largest_batch_fit_the_existing_signed_bridge_limit(self):
        payload = batch()
        payload['items'][0]['installation_id'] = str(UUID(int=666))
        self.assertEqual(fleet.payload_for('observer_host_jobs', payload), payload)
        payload['items'] = [{'installation_id': ('a' * 61) + str(index).zfill(3),
            'fingerprint': 'a' * 64, 'action': 'upgrade', 'release': 'v999999.999'} for index in range(64)]
        parsed = fleet.payload_for('observer_host_jobs', payload)
        envelope = {'action': 'observer_host_jobs', 'actor': str(UUID(int=1)), 'actor_role': 'developer',
                    'payload': parsed, 'request_id': str(UUID(int=2))}
        self.assertLess(len(json.dumps(envelope, separators=(',', ':')).encode()), 16384)
        payload['items'][0]['installation_id'] += 'x'
        with self.assertRaises(HTTPException):
            fleet.payload_for('observer_host_jobs', payload)

    def test_cancel_reply_cannot_hide_a_different_job(self):
        with self.assertRaises(ValueError):
            fleet.project('observer_host_cancel', {'host': host(), 'job': job()}, True,
                          {'id': HOST, 'job_id': str(UUID(int=555))})

    def test_typed_generation_and_unique_inventory_are_required(self):
        for change in ({'generation': True}, {'version': False}, {'status': TOKEN}):
            with self.assertRaises(ValueError):
                hosts.host({**host(), **change})
        duplicate = host()
        duplicate['installations'] *= 2
        with self.assertRaises(ValueError):
            hosts.host(duplicate)
        with self.assertRaises(ValueError):
            hosts.snapshot([host(), host()])

    def test_enrollment_rotation_requires_matching_version_and_safe_name(self):
        for payload in ({'id': HOST, 'name': 'A'}, {'version': 1, 'name': 'A'},
                        {'name': 'A\u202e'}, {'id': HOST, 'version': True, 'name': 'A'}):
            with self.assertRaises(HTTPException):
                fleet.payload_for('observer_host_enroll', payload)
        self.assertEqual(fleet.payload_for('observer_host_enroll', {'id': HOST, 'version': 1, 'name': ' A '}),
                         {'id': HOST, 'version': 1, 'name': 'A'})

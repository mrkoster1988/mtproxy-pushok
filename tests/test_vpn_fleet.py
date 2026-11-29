"""Fleet permissions, signed requests and secret-safe upstream projections."""
import copy
import hmac
import json
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'api'))

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from app import vpn_fleet


def node():
    return {'id': 'server-1', 'name': 'Amsterdam', 'location': 'NL', 'domain': 'wg1.pushok.shop',
            'endpoint_ip': '8.8.8.8', 'dns_state': 'ready', 'state': 'disabled', 'health': 'ok',
            'traffic_verified': False, 'load_score': 0.25, 'capacity': 500, 'occupied': 10,
            'primary_count': 7, 'standby_count': 3, 'version': 1, 'checked_at': 1800000000,
            'api_checked_at': 1799999990, 'probe_status': 'stale', 'archived': False,
            'readiness': {'can_activate': False, 'eligible_for_new': False,
                'activation_blockers': ['probe_stale'], 'allocation_blockers': ['probe_stale', 'node_inactive'],
                'configuration_scope': 'standard'},
            'observer': {'registered': True, 'probe_id': 'probe-1', 'generation': 7, 'status': 'stale',
                'failure_code': None, 'checked_at': 1800000000, 'received_at': 1800000001, 'report_expires_at': 1800000180},
            'error_code': None, 'private_key': 'secret-never-export',
            'settings': {'api': 'wgdashboard', 'url': 'https://wg-panel.example', 'token': 'panel-secret',
                         'configuration': 'wg0', 'panel_timezone': 'Europe/Moscow',
                         'schedule_expiry': True, 'token_configured': True}}


def probe_setup(row=None):
    row = row or node()
    report = 'https://pushok.shop/shop/api/admin/wg-fleet/probes/report'
    return {'schema_version': 1, 'report_url': report,
        'assignment_url': 'https://pushok.shop/shop/api/admin/wg-fleet/probes/assignment',
        'config_template': {'schema_version': 1, 'server_id': row['id'], 'server_version': row['version'],
            'probe_id': row['observer']['probe_id'], 'generation': row['observer']['generation'],
            **{key: '<REQUIRED_VALUE>' for key in ('namespace', 'interface', 'server_public_key', 'dns_server',
                'https_url', 'bandwidth_capacity_bps', 'token_file', 'state_file')},
            'https_status': 200, 'report_url': report,
            'metrics_ssh': {'port': 22, **{key: '<REQUIRED_VALUE>' for key in
                ('host', 'user', 'private_key_file', 'known_hosts_file', 'interface')}}},
        'required_inputs': ['namespace', 'metrics_ssh.private_key_file', 'token_file'],
        'instructions': ['Заполните шаблон на независимом узле проверки.']}


def plan_fixture():
    return {'schema_version': 1, 'source_server_id': 'server-1', 'source_version': 1,
        'policy_version': 2, 'generated_at': 1800000000, 'expires_at': 1800000120,
        'read_only': True, 'capacity_reserved': False, 'mode': 'planned',
        'deadline': 1800086400, 'can_start': True,
        'counts': dict.fromkeys(vpn_fleet.PLAN_COUNTS, 0),
        'targets': [{'id': 'server-2', 'name': 'Reserve', 'current_used': 3, 'capacity': 10,
                     'existing_reservations': 1, 'new_reservations': 2, 'free_after': 5}],
        'blockers': [], 'warnings': ['client_receipt_unknown'],
        'plan_token': 'gAAAAA-fixture-opaque-plan-token-not-a-real-secret-1234567890=='}


class FleetAuthorization(TestCase):
    def setUp(self):
        self.user = {'id': UUID(int=1), 'role': 'advertiser'}
        app = FastAPI()
        app.include_router(vpn_fleet.router_for(lambda: self.user))
        self.client = TestClient(app)

    def test_reads_are_staff_only_before_shop_is_called(self):
        with patch.object(vpn_fleet, 'relay', return_value={}) as relay:
            for role in ('advertiser', 'operator', 'moderator'):
                self.user['role'] = role
                for url in ('/api/v1/vpn/fleet', '/api/v1/vpn/fleet/migrations/move-1'):
                    self.assertEqual(self.client.get(url).status_code, 403)
            relay.assert_not_called()
            self.user['role'] = 'admin'
            self.assertEqual(self.client.get('/api/v1/vpn/fleet').status_code, 200)
            self.user.update(role='advertiser', is_developer=True)
            self.assertEqual(self.client.get('/api/v1/vpn/fleet').status_code, 200)

    def test_mutations_require_owner_or_developer_flags(self):
        request = {'request_id': str(UUID(int=2)), 'payload': {'id': 'server-1'}}
        with patch.object(vpn_fleet, 'relay', return_value={}) as relay:
            for role in ('advertiser', 'operator', 'moderator', 'admin', 'developer'):
                self.user['role'] = role
                for action in vpn_fleet.SCHEMAS:
                    self.assertEqual(self.client.post('/api/v1/vpn/fleet/' + action, json=request).status_code, 403)
            relay.assert_not_called()
            self.user['is_owner'] = True
            self.assertEqual(self.client.post('/api/v1/vpn/fleet/check', json=request).status_code, 200)
            relay.assert_called_once_with('check', self.user, {'id': 'server-1'}, UUID(int=2))

    def test_caller_cannot_override_actor_or_send_unvalidated_payload(self):
        self.user['is_developer'] = True
        with patch.object(vpn_fleet, 'relay') as relay:
            request = {'request_id': str(UUID(int=2)), 'payload': {'id': 'server-1', 'actor': 'victim'}}
            reply = self.client.post('/api/v1/vpn/fleet/check', json=request)
            self.assertEqual(reply.status_code, 422)
            self.assertEqual(reply.json()['detail'], 'wg_fleet_invalid_input')
            request['payload'] = {'id': 'server-1', 'version': 1, 'state': 'active', 'settings': {'token': 'do-not-echo'}}
            reply = self.client.post('/api/v1/vpn/fleet/state', json=request)
            self.assertEqual(reply.status_code, 422)
            self.assertNotIn('do-not-echo', reply.text)
            for envelope in ({'payload': {'settings': {'token': 'do-not-echo'}}},
                             {'request_id': 'invalid', 'payload': {}, 'token': 'do-not-echo'},
                             ['do-not-echo'], None):
                reply = self.client.post('/api/v1/vpn/fleet/create', json=envelope)
                self.assertEqual(reply.status_code, 422)
                self.assertEqual(reply.json()['detail'], 'wg_fleet_invalid_input')
                self.assertNotIn('do-not-echo', reply.text)
            relay.assert_not_called()

    def test_create_connection_and_optional_token_update(self):
        create = {'name': 'Amsterdam', 'location': 'NL', 'capacity': 500, 'endpoint_ip': '8.8.8.8',
                  'settings': {'url': 'https://wg-panel.example/', 'token': 'panel-secret-' * 3, 'configuration': 'wg0'}}
        payload = vpn_fleet.payload_for('create', create)
        self.assertEqual(payload['settings']['token'], 'panel-secret-' * 3)
        self.assertEqual(payload['settings']['url'], 'https://wg-panel.example')
        update = {**create, 'id': 'server-1', 'version': 1}
        del update['settings']['token']
        updated = vpn_fleet.payload_for('update', update)
        self.assertNotIn('token', updated['settings'])
        update['endpoint_ip'] = ''
        self.assertNotIn('endpoint_ip', vpn_fleet.payload_for('update', update))
        for ip in ('127.0.0.1', '10.0.0.1', 'ff00::1', 'https://8.8.8.8'):
            with self.assertRaises(HTTPException):
                vpn_fleet.payload_for('update', {**update, 'endpoint_ip': ip})
        for url in ('https://user:secret@panel.example', 'https://panel.example?token=secret', 'file:///etc/passwd'):
            with self.assertRaises(HTTPException):
                vpn_fleet.payload_for('create', {**create, 'settings': {**create['settings'], 'token': 'panel-secret-' * 3, 'url': url}})

    def test_observer_requests_bind_version_and_current_identity(self):
        self.user['is_developer'] = True
        request_id = str(UUID(int=5))
        with patch.object(vpn_fleet, 'relay', return_value={}) as relay:
            for action in ('probe_enroll', 'probe_setup'):
                reply = self.client.post('/api/v1/vpn/fleet/' + action,
                    json={'request_id': request_id, 'payload': {'id': 'server-1', 'version': 1}})
                self.assertEqual(reply.status_code, 200)
                relay.assert_called_with(action, self.user, {'id': 'server-1', 'version': 1}, UUID(int=5))
            target = {'id': 'server-1', 'version': 1, 'probe_id': 'probe-1', 'generation': 7}
            self.assertEqual(self.client.post('/api/v1/vpn/fleet/probe_revoke',
                json={'request_id': request_id, 'payload': target}).status_code, 200)
            relay.assert_called_with('probe_revoke', self.user, target, UUID(int=5))
            relay.reset_mock()
            for invalid in ({'id': 'server-1', 'version': 1}, {**target, 'generation': True},
                            {**target, 'token': 'must-not-echo'}, {**target, 'probe_id': 'bad/identity'}):
                reply = self.client.post('/api/v1/vpn/fleet/probe_revoke',
                    json={'request_id': request_id, 'payload': invalid})
                self.assertEqual(reply.status_code, 422)
                self.assertNotIn('must-not-echo', reply.text)
            relay.assert_not_called()

    def test_drain_preview_is_staff_read_only_and_has_no_mutation_receipt(self):
        request = {'payload': {'id': 'server-1', 'version': 1}}
        with patch.object(vpn_fleet, 'relay', return_value={}) as relay:
            for role in ('advertiser', 'operator', 'moderator', 'developer'):
                self.user['role'] = role
                self.assertEqual(self.client.post('/api/v1/vpn/fleet/drain_plan', json=request).status_code, 403)
            relay.assert_not_called()
            self.user['role'] = 'admin'
            reply = self.client.post('/api/v1/vpn/fleet/drain_plan', json=request)
            self.assertEqual(reply.status_code, 200)
            relay.assert_called_once_with('drain_plan', self.user,
                {'id': 'server-1', 'version': 1, 'deadline_hours': 24, 'lost': False})
            relay.reset_mock()
            for invalid in ({**request, 'request_id': str(UUID(int=8))},
                            {'payload': {**request['payload'], 'lost': 'false'}},
                            {'payload': {**request['payload'], 'version': True}},
                            {'payload': {**request['payload'], 'actor': 'never-export'}},
                            ['never-export'], None):
                reply = self.client.post('/api/v1/vpn/fleet/drain_plan', json=invalid)
                self.assertEqual(reply.status_code, 422)
                self.assertNotIn('never-export', reply.text)
            relay.assert_not_called()

    def test_topology_and_separation_inputs_preserve_omitted_values(self):
        update = {'id': 'server-1', 'version': 1, 'provider': ' Provider A ', 'failure_domain': ' DC 1 '}
        projected = vpn_fleet.payload_for('update', update)
        self.assertEqual(projected['provider'], 'Provider A')
        self.assertEqual(projected['failure_domain'], 'DC 1')
        omitted = vpn_fleet.payload_for('update', {'id': 'server-1', 'version': 1, 'name': 'Name'})
        self.assertNotIn('provider', omitted)
        self.assertNotIn('failure_domain', omitted)
        for bad in ('bad\nlabel', '\tProvider', 'bad\x7flabel', 'bad\u202elabel', 'A'*81, False):
            with self.assertRaises(HTTPException):
                vpn_fleet.payload_for('update', {**update, 'provider': bad})
        self.assertNotIn('standby_separation', vpn_fleet.payload_for('policy', {'version': 1, 'enabled': True}))
        for rule in vpn_fleet.SEPARATIONS:
            self.assertEqual(vpn_fleet.payload_for('policy', {'version': 1, 'enabled': True,
                'standby_separation': rule})['standby_separation'], rule)
        with self.assertRaises(HTTPException):
            vpn_fleet.payload_for('policy', {'version': 1, 'enabled': True, 'standby_separation': 'nearest'})

    def test_drain_token_is_optional_for_old_clients_and_bounded_for_new_ones(self):
        payload = {'id': 'server-1', 'version': 1, 'deadline_hours': 24}
        self.assertNotIn('plan_token', vpn_fleet.payload_for('drain', payload))
        token = plan_fixture()['plan_token']
        self.assertEqual(vpn_fleet.payload_for('drain', {**payload, 'plan_token': token})['plan_token'], token)
        for bad in ('short', token+'\nnever-export', ' '+token, token+'\n', 'A'*4097, {}, True):
            with self.assertRaises(HTTPException) as failure:
                vpn_fleet.payload_for('drain', {**payload, 'plan_token': bad})
            self.assertEqual(failure.exception.detail, 'wg_fleet_invalid_input')


class FleetBridge(TestCase):
    def setUp(self):
        self.user = {'id': UUID(int=1), 'role': 'advertiser', 'is_developer': True}
        self.session = MagicMock()
        self.session.__enter__.return_value = self.session
        self.reply = self.session.post.return_value
        self.reply.status_code = 200
        self.capability_reply = MagicMock(status_code=200)
        self.capability_reply.json.return_value = {'nodes': [], 'operations': [], 'observer_hosts': [],
            'policy': {'enabled': True, 'version': 1},
            'capabilities': {key: True for key in vpn_fleet.CAPABILITIES}}

    def call(self, action='snapshot', payload=None, request_id=None):
        self.session.post.side_effect = lambda *args, **kwargs: (
            self.capability_reply if action != 'snapshot' and json.loads(kwargs['data'])['action'] == 'snapshot'
            else self.reply)
        with patch.dict(vpn_fleet.os.environ, {'FLOW_SHOP_BRIDGE_SECRET': 'ab' * 32}), \
                patch.object(vpn_fleet.time, 'time', return_value=1800000000), \
                patch.object(vpn_fleet.requests, 'Session', return_value=self.session):
            return vpn_fleet.relay(action, self.user, payload, request_id)

    def test_capabilities_are_strict_and_older_shop_defaults_to_unavailable(self):
        snapshot = {'nodes': [], 'operations': [], 'policy': {'enabled': True, 'version': 1}}
        for raw in (None, [], True, {'drain_plan': 1, 'standby_separation': 'true', 'topology': {}}):
            self.reply.json.return_value = {**snapshot, 'capabilities': raw}
            result = json.loads(self.call().body)
            self.assertEqual(result['capabilities'], dict.fromkeys(vpn_fleet.CAPABILITIES, False))
        self.reply.json.return_value = snapshot
        self.assertEqual(json.loads(self.call().body)['capabilities'], dict.fromkeys(vpn_fleet.CAPABILITIES, False))
        self.reply.json.return_value = {**snapshot, 'capabilities': {'topology': True, 'token': 'never-export'}}
        result = json.loads(self.call().body)
        self.assertEqual(result['capabilities'], {'drain_plan': False, 'standby_separation': False,
                                                  'topology': True, 'observer_hosts': False,
                                                  'observer_host_rollouts': False})
        self.assertNotIn('never-export', json.dumps(result))

    def test_new_actions_require_one_authenticated_capability_read_before_any_mutation(self):
        cases = [('drain_plan', {'id': 'server-1', 'version': 1}, {'plan': plan_fixture()}),
                 ('policy', {'version': 1, 'enabled': True, 'standby_count': 1, 'standby_separation': 'different_provider'},
                  {'policy': {'version': 2, 'enabled': True, 'standby_separation': 'different_provider'}}),
                 ('create', {'provider': 'Provider A'}, {'node': node()}),
                 ('update', {'id': 'server-1', 'version': 1, 'failure_domain': ''}, {'node': node()}),
                 ('drain', {'id': 'server-1', 'version': 1, 'plan_token': plan_fixture()['plan_token']},
                  {'operation': {'id': 'move-1', 'source_server_id': 'server-1', 'state': 'preparing'}})]
        for action, payload, result in cases:
            for supported in (False, True):
                with self.subTest(action=action, supported=supported):
                    self.session.post.reset_mock()
                    snapshot = {'nodes': [], 'operations': [], 'policy': {'enabled': True, 'version': 1}}
                    if supported:
                        snapshot['capabilities'] = dict.fromkeys(vpn_fleet.CAPABILITIES, True)
                        snapshot['observer_hosts'] = []
                    self.capability_reply.json.return_value = snapshot
                    self.reply.json.return_value = result
                    rid = None if action == 'drain_plan' else UUID(int=31)
                    if supported:
                        self.call(action, payload, rid)
                    else:
                        with self.assertRaises(HTTPException) as failure:
                            self.call(action, payload, rid)
                        self.assertEqual(failure.exception.detail, 'wg_fleet_upgrade_required')
                    sent = [json.loads(call.kwargs['data']) for call in self.session.post.call_args_list]
                    self.assertEqual([request['action'] for request in sent], ['snapshot', action] if supported else ['snapshot'])
                    self.assertNotIn('request_id', sent[0])
                    self.assertEqual(sent[0]['payload'], {})
                    for call in self.session.post.call_args_list:
                        body = call.kwargs['data']
                        proof = '1800000000:' + hmac.digest(bytes.fromhex('ab' * 32), vpn_fleet.DOMAIN + b'1800000000:' + body, 'sha256').hex()
                        self.assertEqual(call.kwargs['headers']['X-Pushok-Management'], proof)
                    if supported:
                        self.assertEqual(sent[-1]['payload'], payload)
                        if rid:
                            self.assertEqual(sent[-1]['request_id'], str(rid))

    def test_failed_capability_read_never_sends_the_new_action_and_legacy_commands_still_work(self):
        self.capability_reply.status_code = 503
        self.capability_reply.json.return_value = {'detail': 'token=never-export'}
        with self.assertRaises(HTTPException) as failure:
            self.call('policy', {'enabled': True, 'standby_separation': 'different_provider'}, UUID(int=32))
        self.assertEqual(failure.exception.detail, 'wg_fleet_change_unconfirmed')
        self.assertEqual([json.loads(call.kwargs['data'])['action'] for call in self.session.post.call_args_list], ['snapshot'])
        for action, payload, result in (
                ('policy', {'version': 1, 'enabled': True, 'standby_count': 1}, {'policy': {'enabled': True, 'version': 2}}),
                ('update', {'id': 'server-1', 'version': 1, 'name': 'Name'}, {'node': node()}),
                ('drain', {'id': 'server-1', 'version': 1, 'deadline_hours': 24}, {'operation': {'id': 'move-1'}})):
            self.session.post.reset_mock()
            self.reply.json.return_value = result
            self.call(action, payload, UUID(int=33))
            self.assertEqual([json.loads(call.kwargs['data'])['action'] for call in self.session.post.call_args_list], [action])

    def test_signature_binds_actor_role_action_body_and_idempotency_key(self):
        self.reply.json.return_value = {'node': node()}
        result = self.call('check', {'id': 'server-1'}, UUID(int=2))
        args, kwargs = self.session.post.call_args
        self.assertEqual(args[0], vpn_fleet.BRIDGE_URL)
        body = kwargs['data']
        proof = kwargs['headers']['X-Pushok-Management']
        self.assertEqual(proof, '1800000000:' + hmac.digest(bytes.fromhex('ab' * 32),
                         vpn_fleet.DOMAIN + b'1800000000:' + body, 'sha256').hex())
        sent = json.loads(body)
        self.assertEqual(sent['actor'], str(self.user['id']))
        self.assertEqual(sent['actor_role'], 'developer')
        self.assertEqual(sent['request_id'], str(UUID(int=2)))
        self.assertEqual(sent['action'], 'check')
        self.assertFalse(kwargs['allow_redirects'])
        self.assertFalse(self.session.trust_env)
        self.assertEqual(result.headers['cache-control'], 'private, no-store')
        self.assertFalse(json.loads(result.body)['node']['traffic_verified'])
        self.assertEqual(json.loads(result.body)['node']['api_checked_at'], 1799999990)
        self.assertEqual(json.loads(result.body)['node']['checked_at'], 1800000000)
        self.assertEqual(json.loads(result.body)['node']['probe_status'], 'stale')

    def test_snapshot_drops_all_tokens_and_admin_connection_settings(self):
        snapshot = {'nodes': [node()], 'operations': [], 'policy': {'version': 1, 'enabled': False, 'standby_count': 1}}
        self.reply.json.return_value = snapshot
        data = json.loads(self.call().body)
        self.assertTrue(data['can_manage'])
        self.assertTrue(data['nodes'][0]['settings']['token_configured'])
        self.assertNotIn('panel-secret', json.dumps(data))
        self.assertNotIn('secret-never-export', json.dumps(data))
        self.user.update(is_developer=False, role='admin')
        data = json.loads(self.call().body)
        self.assertFalse(data['can_manage'])
        self.assertNotIn('settings', data['nodes'][0])
        self.assertEqual(json.loads(self.session.post.call_args.kwargs['data'])['actor_role'], 'admin')

    def test_accepted_migration_stays_pending_and_errors_are_sanitized(self):
        self.reply.status_code = 202
        self.reply.json.return_value = {'operation': {'id': 'move-1', 'source_server_id': 'server-1',
            'state': 'queued', 'total': 7, 'completed': 0, 'failed': 0, 'error': 'token=do-not-echo'}}
        result = self.call('drain', {'id': 'server-1'}, UUID(int=2))
        self.assertEqual(result.status_code, 202)
        self.assertEqual(json.loads(result.body)['operation']['state'], 'queued')
        self.assertEqual(json.loads(result.body)['operation']['completed'], 0)
        self.assertNotIn('do-not-echo', result.body.decode())
        for status, detail, expected in ((409, 'wg_fleet_changed', 'wg_fleet_changed'),
                                         (503, 'Connection failed: token=secret', 'wg_fleet_change_unconfirmed'),
                                         (403, 'wg_fleet_management_disabled', 'wg_fleet_management_disabled'),
                                         (503, 'Управление серверами из Mini App не настроено.', 'wg_fleet_management_disabled'),
                                         (409, 'Сначала подтвердите DNS WireGuard.', 'wg_fleet_dns_not_ready'),
                                         (409, 'RemoteRevokeUnconfirmed', 'wg_fleet_remote_revoke_unconfirmed'),
                                         (401, 'Недействительный запрос управления.', 'wg_fleet_integration')):
            self.reply.status_code = status
            self.reply.json.return_value = {'detail': detail}
            with self.assertRaises(HTTPException) as error:
                self.call('drain', {'id': 'server-1'}, UUID(int=2))
            self.assertEqual(error.exception.status_code, status)
            self.assertEqual(error.exception.detail, expected)

    def test_redirect_malformed_and_unconfirmed_ok_are_failures(self):
        for status, result in ((302, {'node': node()}), (200, []), (200, {'ok': True})):
            self.reply.status_code = status
            self.reply.json.return_value = result
            with self.assertRaises(HTTPException) as error:
                self.call('create', {}, UUID(int=2))
            self.assertEqual(error.exception.status_code, 503)
            self.assertEqual(error.exception.detail, 'wg_fleet_change_unconfirmed')

    def test_projection_removes_credentials_and_query_from_legacy_panel_url(self):
        info = vpn_fleet.safe_settings({'url': 'https://user:secret@panel.example:443/path?token=hidden#secret'})
        self.assertEqual(info['url'], 'https://panel.example:443/path')
        self.assertNotIn('secret', json.dumps(info))

    def test_readiness_and_observer_are_projected_without_secrets_or_false_readiness(self):
        row = node()
        row['readiness'].update(can_activate=True, eligible_for_new=False,
            activation_blockers=[], allocation_blockers=['policy_disabled'], token='never-export')
        row['observer'].update(token='never-export', failure_code='https_failed', raw_output='never-export')
        projected = vpn_fleet.node(row)
        self.assertTrue(projected['readiness']['can_activate'])
        self.assertFalse(projected['readiness']['eligible_for_new'])
        self.assertEqual(projected['readiness']['allocation_blockers'], ['policy_disabled'])
        self.assertEqual(projected['observer']['failure_code'], 'https_failed')
        self.assertEqual(projected['observer']['received_at'], 1800000001)
        self.assertNotIn('never-export', json.dumps(projected))
        row['readiness'].update(can_activate=True, eligible_for_new=True,
            activation_blockers=['token=never-export'], allocation_blockers=[])
        row['observer'].update(status=['never-export'], generation=True, failure_code='token=never-export')
        projected = vpn_fleet.node(row)
        self.assertFalse(projected['readiness']['can_activate'])
        self.assertFalse(projected['readiness']['eligible_for_new'])
        self.assertEqual(projected['readiness']['activation_blockers'], ['unknown'])
        self.assertEqual(projected['observer']['status'], 'unknown')
        self.assertIsNone(projected['observer']['generation'])
        self.assertNotIn('never-export', json.dumps(projected))

    def test_enrollment_is_the_only_projection_that_exports_its_current_token(self):
        row = node()
        row['version'] = 2
        token = 'fixture-observer-token-not-a-real-secret-123456'
        identity = {'server_id': row['id'], 'server_version': 2,
                    'probe_id': row['observer']['probe_id'], 'generation': row['observer']['generation']}
        reply = {'node': row, 'enrollment': {**identity, 'token': token, 'private_key': 'never-export'},
                 'setup': probe_setup(row)}
        self.reply.json.return_value = reply
        response = self.call('probe_enroll', {'id': row['id'], 'version': 1}, UUID(int=7))
        projected = json.loads(response.body)
        self.assertEqual(projected['enrollment'], {**identity, 'token': token})
        self.assertEqual(response.headers['cache-control'], 'private, no-store')
        self.assertNotIn('never-export', response.body.decode())
        first_request = self.session.post.call_args.kwargs['data']
        # A metadata-only edit may advance the version, while the same replay keeps its identity and token.
        row['version'] = 3
        reply['enrollment']['server_version'] = 3
        reply['setup'] = probe_setup(row)
        replay = json.loads(self.call('probe_enroll', {'id': row['id'], 'version': 1}, UUID(int=7)).body)
        self.assertEqual(replay['enrollment']['token'], token)
        self.assertEqual(replay['enrollment']['server_version'], 3)
        self.assertEqual(first_request, self.session.post.call_args.kwargs['data'])
        self.reply.json.return_value = {'nodes': [row], 'operations': [],
            'policy': {'enabled': False, 'version': 1}, 'enrollment': reply['enrollment'], 'setup': reply['setup']}
        self.assertNotIn(token, self.call().body.decode())
        self.user.update(is_developer=False, role='admin')
        self.reply.json.return_value = reply
        with self.assertRaises(HTTPException):
            self.call('probe_enroll', {'id': row['id'], 'version': 1}, UUID(int=7))

    def test_enrollment_rejects_mixed_observer_identity_in_setup(self):
        row = node()
        reply = {'node': row, 'enrollment': {'server_id': row['id'], 'server_version': row['version'],
            'probe_id': 'probe-1', 'generation': 7, 'token': 'fixture-observer-token-not-a-real-secret-123456'},
            'setup': probe_setup(row)}
        for changed in ({'probe_id': 'other-probe'}, {'generation': 8}):
            broken = copy.deepcopy(reply)
            broken['setup']['config_template'].update(changed)
            self.reply.json.return_value = broken
            with self.assertRaises(HTTPException) as failure:
                self.call('probe_enroll', {'id': row['id'], 'version': row['version']}, UUID(int=8))
            self.assertEqual(failure.exception.detail, 'wg_fleet_change_unconfirmed')

    def test_public_setup_is_bounded_and_rejects_credentials_or_wrong_report_origin(self):
        original = probe_setup()
        extra = copy.deepcopy(original)
        extra.update(token='never-export')
        extra['config_template'].update(private_key='never-export', token='never-export')
        extra['config_template']['metrics_ssh']['password'] = 'never-export'
        self.reply.json.return_value = {'setup': extra}
        result = self.call('probe_setup', {'id': 'server-1', 'version': 1}, UUID(int=9))
        self.assertNotIn('never-export', result.body.decode())
        self.assertEqual(result.headers['cache-control'], 'private, no-store')
        for field, value in (('report_url', 'https://other.invalid/probes/report'),
                             ('assignment_url', original['assignment_url'] + '?token=never-export')):
            broken = copy.deepcopy(original)
            broken[field] = value
            self.reply.json.return_value = {'setup': broken}
            with self.assertRaises(HTTPException) as failure:
                self.call('probe_setup', {'id': 'server-1', 'version': 1}, UUID(int=9))
            self.assertEqual(failure.exception.detail, 'wg_fleet_change_unconfirmed')
        broken = copy.deepcopy(original)
        broken['config_template']['token_file'] = 'actual-token-never-export'
        self.reply.json.return_value = {'setup': broken}
        with self.assertRaises(HTTPException):
            self.call('probe_setup', {'id': 'server-1', 'version': 1}, UUID(int=9))

    def test_revoke_replay_may_return_current_replacement_without_claiming_it_was_revoked(self):
        current = node()
        current['observer'].update(probe_id='replacement', generation=8, status='never_reported')
        self.reply.json.return_value = {'node': current, 'token': 'never-export'}
        reply = self.call('probe_revoke', {'id': 'server-1', 'version': 1, 'probe_id': 'probe-1', 'generation': 7}, UUID(int=10))
        projected = json.loads(reply.body)
        self.assertTrue(projected['node']['observer']['registered'])
        self.assertEqual(projected['node']['observer']['probe_id'], 'replacement')
        self.assertNotIn('never-export', reply.body.decode())
        for code in ('wg_fleet_observer_changed', 'wg_fleet_observer_inactive', 'wg_fleet_observer_receipt_unavailable'):
            self.reply.status_code = 409
            self.reply.json.return_value = {'detail': code}
            with self.assertRaises(HTTPException) as failure:
                self.call('probe_revoke', {}, UUID(int=10))
            self.assertEqual(failure.exception.detail, code)

    def test_plan_projection_drops_unapproved_fields_and_preserves_staff_read_scope(self):
        value = plan_fixture()
        value.update(private_key='never-export', actor='never-export')
        value['counts']['token'] = 'never-export'
        value['targets'][0].update(settings={'token': 'never-export'}, account_id='never-export')
        self.reply.json.return_value = {'plan': value, 'token': 'never-export'}
        self.user.update(is_developer=False, role='admin')
        response = self.call('drain_plan', {'id': 'server-1', 'version': 1, 'deadline_hours': 24, 'lost': False})
        projected = json.loads(response.body)['plan']
        self.assertEqual(projected, plan_fixture())
        self.assertNotIn('never-export', response.body.decode())
        self.assertEqual(response.headers['cache-control'], 'private, no-store')
        sent = json.loads(self.session.post.call_args.kwargs['data'])
        self.assertNotIn('request_id', sent)
        self.assertEqual(sent['actor_role'], 'admin')
        self.assertEqual(sent['action'], 'drain_plan')

    def test_malformed_or_mismatched_plans_never_enable_a_migration(self):
        original = plan_fixture()
        changes = [
            {'schema_version': True}, {'read_only': False}, {'capacity_reserved': True},
            {'source_server_id': 'server-9'}, {'source_version': True}, {'policy_version': True},
            {'mode': 'lost'}, {'expires_at': original['generated_at']},
            {'expires_at': original['generated_at']+121}, {'plan_token': 'never-export'},
            {'counts': {**original['counts'], 'new_slots_needed': -1}},
            {'counts': {**original['counts'], 'technical_devices': True}},
            {'blockers': [{'code': 'capacity_shortfall', 'count': 1}]},
            {'can_start': False}, {'warnings': ['never-export']},
            {'targets': [{**original['targets'][0], 'capacity': False}]},
            {'targets': [{**original['targets'][0], 'free_after': None}]},
            {'targets': original['targets']*2},
        ]
        for changed in changes:
            with self.subTest(changed=tuple(changed)):
                self.reply.json.return_value = {'plan': {**copy.deepcopy(original), **changed}}
                with self.assertRaises(HTTPException) as failure:
                    self.call('drain_plan', {'id': 'server-1', 'version': 1})
                self.assertEqual(failure.exception.detail, 'wg_fleet_node_unavailable')

    def test_plan_errors_and_topology_projection_are_safe(self):
        for code in ('wg_fleet_plan_changed', 'wg_fleet_plan_expired', 'wg_fleet_plan_invalid', 'wg_fleet_plan_not_ready'):
            self.reply.status_code = 409
            self.reply.json.return_value = {'detail': code, 'token': 'never-export'}
            with self.assertRaises(HTTPException) as failure:
                self.call('drain', {}, UUID(int=20))
            self.assertEqual(failure.exception.detail, code)
        row = node()
        row['topology'] = {'provider': 'Provider A', 'failure_domain': 'DC 1', 'token': 'never-export'}
        row['resilience'] = {key: 0 for key in vpn_fleet.RESILIENCE_COUNTS}
        row['resilience']['subscriptions'] = 5
        row['resilience']['accounts'] = ['never-export']
        projected = vpn_fleet.node(row)
        self.assertEqual(projected['topology'], {'provider': 'Provider A', 'failure_domain': 'DC 1'})
        self.assertEqual(projected['resilience']['subscriptions'], 5)
        self.assertNotIn('never-export', json.dumps(projected))
        self.assertEqual(vpn_fleet.node(node())['topology'], {'provider': '', 'failure_domain': ''})
        self.assertIsNone(vpn_fleet.node(node())['resilience'])
        self.assertEqual(vpn_fleet.policy({'enabled': True, 'version': 1})['standby_separation'], 'any')
        for bad in (-1, True, float('nan')):
            row['resilience']['standby_ready'] = bad
            with self.assertRaises(ValueError):
                vpn_fleet.node(row)

    def test_additional_endpoint_edit_notice_uses_valid_inventory_without_exporting_it(self):
        endpoint = {'id': 'endpoint-1', 'server_id': 'server-1', 'version': 2,
            'family': 6, 'address': '2606:4700:4700::1111', 'port': 51820,
            'enabled': False, 'is_default': False, 'token': 'never-export',
            'health': {'private_key': 'never-export'}}
        row = {**node(), 'endpoints': [endpoint]}
        self.reply.json.return_value = {'nodes': [row], 'operations': [],
            'policy': {'version': 1, 'enabled': True}}
        for user in ({'role': 'advertiser', 'is_developer': True},
                     {'role': 'admin', 'is_developer': False}):
            self.user.update(user)
            response = self.call()
            projected = json.loads(response.body)['nodes'][0]
            self.assertIs(projected['has_additional_endpoints'], True)
            self.assertNotIn('endpoints', projected)
            for hidden in ('2606:4700:4700::1111', 'endpoint-1', 'never-export'):
                self.assertNotIn(hidden, response.body.decode())
        for invalid in (None, {}, 'false', [], [None], [{'is_default': False}],
                        [{**endpoint, 'is_default': 'false'}], [{**endpoint, 'is_default': 0}],
                        [{**endpoint, 'is_default': True}], [{**endpoint, 'id': 'primary'}],
                        [{**endpoint, 'id': []}], [{**endpoint, 'server_id': 'server-2'}],
                        [{**endpoint, 'version': True}], [{**endpoint, 'family': True}],
                        [{**endpoint, 'family': 4}], [{**endpoint, 'port': True}],
                        [{**endpoint, 'port': 0}], [{**endpoint, 'enabled': 1}],
                        [{**endpoint, 'address': '::1'}], [{**endpoint, 'address': 'not-an-ip'}],
                        [{**endpoint, 'address': '2606:4700:4700::1111%eth0'}]):
            with self.subTest(inventory=invalid):
                projected = vpn_fleet.node({**node(), 'has_additional_endpoints': True, 'endpoints': invalid})
                self.assertIs(projected['has_additional_endpoints'], False)
        self.assertIs(vpn_fleet.node(node())['has_additional_endpoints'], False)

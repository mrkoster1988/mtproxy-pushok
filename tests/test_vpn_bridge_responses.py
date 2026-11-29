"""Treat malformed Shop responses as unavailable before using account projections."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import requests
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'api'))
from app import vpn_cabinet, vpn_settings


def reply(status, data):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(data).encode()
    return response


class ShopResponseBoundary(unittest.TestCase):
    uid = UUID('00112233-4455-6677-8899-aabbccddeeff')

    def setUp(self):
        for target, value in (('_sample', None), ('_expires', 0)):
            mocked = patch.object(vpn_cabinet, target, value)
            mocked.start()
            self.addCleanup(mocked.stop)
        mocked = patch.object(requests, 'Session')
        self.session = mocked.start()
        self.addCleanup(mocked.stop)
        self.upstream = self.session.return_value.__enter__.return_value
        for module in (vpn_cabinet, vpn_settings):
            mocked = patch.object(module, 'bridge_key', return_value=b'x' * 32)
            mocked.start()
            self.addCleanup(mocked.stop)

    def snapshot(self, accounts):
        return {'accounts': accounts, 'sampled_at': 1800000000}

    def test_dashboard_rejects_malformed_accounts_before_database_lookup(self):
        user = {'id': self.uid, 'role': 'admin'}
        app = FastAPI()
        app.include_router(vpn_cabinet.router_for(lambda: 'unused', lambda: user))
        malformed = [
            {'not-a-uuid': {}}, {self.uid.hex: {}}, {str(self.uid).upper(): {}},
            *({str(self.uid): value} for value in (None, [], 'account', 1)),
            *({str(self.uid): {'last_seen': value}} for value in ('recent', [], {}, True, 1.25)),
            *({str(self.uid): {'endpoint_ip': value}} for value in ([], {}, 123)),
        ]
        with TestClient(app, raise_server_exceptions=False) as client, \
                patch.object(vpn_cabinet.psycopg, 'connect') as connect:
            for accounts in malformed:
                with self.subTest(accounts=accounts):
                    vpn_cabinet.invalidate()
                    self.upstream.get.return_value = reply(200, self.snapshot(accounts))
                    response = client.get('/api/v1/vpn/dashboard')
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(response.json()['detail'], 'vpn_observations_unavailable')
            connect.assert_not_called()

    def test_observations_preserve_reminder_fields_and_cache_valid_snapshot(self):
        account = dict(state='pending', last_seen=None, endpoint_ip=None,
                       activity_known=False, ever_used=False, first_profile_unissued=True,
                       activity_seen=0, periods=[])
        data = dict(self.snapshot({str(self.uid): account}), activity_schema=1,
                    unlinked_telegram_ids=[1234], unlinked_activity={'1234': account})
        self.upstream.get.return_value = reply(200, data)
        first = vpn_cabinet.observations()
        self.assertEqual(first, data)
        self.assertIs(vpn_cabinet.observations(), first)
        self.upstream.get.assert_called_once()
        self.assertFalse(self.upstream.trust_env)
        self.assertFalse(self.upstream.get.call_args.kwargs['allow_redirects'])

    def test_invalid_observations_retry_after_short_failure_cache(self):
        self.upstream.get.return_value = reply(200, self.snapshot({'broken': {}}))
        with patch.object(vpn_cabinet.time, 'monotonic', return_value=100) as clock:
            for _ in range(2):
                with self.assertRaises(HTTPException) as failure:
                    vpn_cabinet.observations()
                self.assertEqual(failure.exception.status_code, 503)
            self.upstream.get.assert_called_once()
            clock.return_value = 106
            data = self.snapshot({str(self.uid): {'last_seen': 1800000000, 'endpoint_ip': '192.0.2.1'}})
            self.upstream.get.return_value = reply(200, data)
            self.assertEqual(vpn_cabinet.observations(), data)
            self.assertEqual(self.upstream.get.call_count, 2)

    def test_management_non_object_errors_are_safe_and_unconfirmed(self):
        change = vpn_cabinet.Change(action='restore', subscription_id='wg',
                                    request_id=UUID(int=3), before=1, value=1)
        for status in (404, 409, 422, 502, 503):
            for value in ([], None, 'upstream diagnostic'):
                with self.subTest(status=status, value=value):
                    self.upstream.post.return_value = reply(status, value)
                    with self.assertRaises(HTTPException) as failure:
                        vpn_cabinet.change_subscription(UUID(int=1), self.uid, change)
                    self.assertEqual((failure.exception.status_code, failure.exception.detail),
                                     (503, 'vpn_change_unconfirmed'))

    def test_settings_require_exact_200_object(self):
        for status, value in ((200, []), (200, None), (200, 'unexpected'),
                              (201, {'ok': True}), (204, {}), (302, {}), (307, {})):
            with self.subTest(status=status, value=value):
                self.upstream.post.return_value = reply(status, value)
                with self.assertRaises(HTTPException) as failure:
                    vpn_settings.shop('read', {})
                self.assertEqual((failure.exception.status_code, failure.exception.detail),
                                 (503, 'vpn_shop_unavailable'))

    def test_settings_non_object_error_responses_are_unavailable(self):
        for status in (404, 409, 422):
            for value in ([], None, 'upstream diagnostic'):
                with self.subTest(status=status, value=value):
                    self.upstream.post.return_value = reply(status, value)
                    with self.assertRaises(HTTPException) as failure:
                        vpn_settings.shop('access', {})
                    self.assertEqual((failure.exception.status_code, failure.exception.detail),
                                     (503, 'vpn_shop_unavailable'))

    def test_settings_keep_valid_success_and_known_conflicts(self):
        data = {'enabled': True, 'days': 7, 'max_users': 50, 'used': 2, 'remaining': 48, 'version': 3}
        self.upstream.post.return_value = reply(200, data)
        response = vpn_settings.shop('read', {})
        self.assertEqual(json.loads(response.body), data)
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        for detail, expected in (('vpn_policy_changed', 'vpn_policy_changed'),
                                 ({'code': 'vpn_order_issuing', 'order_id': 'order'}, 'vpn_pending_operation')):
            self.upstream.post.return_value = reply(409, {'detail': detail})
            with self.assertRaises(HTTPException) as conflict:
                vpn_settings.shop('access', {})
            self.assertEqual((conflict.exception.status_code, conflict.exception.detail), (409, expected))

    def test_bridge_errors_do_not_expose_upstream_details(self):
        change = vpn_cabinet.Change(action='restore', subscription_id='wg',
                                    request_id=UUID(int=3), before=1, value=1)
        calls = (
            (lambda: vpn_cabinet.change_subscription(UUID(int=1), self.uid, change),
             'vpn_change_conflict', 'vpn_change_unconfirmed'),
            (lambda: vpn_settings.shop('access', {}), 'vpn_policy_changed', 'vpn_shop_unavailable'),
        )
        for call, conflict_code, unavailable_code in calls:
            for detail in ('<html>private upstream diagnostic</html>', {'secret': 'private'}, ['private']):
                with self.subTest(code=conflict_code, detail=detail):
                    self.upstream.post.return_value = reply(409, {'detail': detail})
                    with self.assertRaises(HTTPException) as error:
                        call()
                    self.assertEqual((error.exception.status_code, error.exception.detail), (409, conflict_code))
            invalid = reply(422, None)
            invalid._content = b'<html>private upstream diagnostic</html>'
            self.upstream.post.return_value = invalid
            with self.assertRaises(HTTPException) as error:
                call()
            self.assertEqual((error.exception.status_code, error.exception.detail), (503, unavailable_code))

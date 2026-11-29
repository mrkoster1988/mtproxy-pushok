import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_postgres
from app import design_blocks, main


class DesignBlocksTests(unittest.TestCase):
    def test_defaults_persistence_access_and_validation(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
            design_blocks, 'FILE', Path(folder) / 'blocks.json'
        ), TestClient(main.app) as client:
            main.app.dependency_overrides.clear()
            try:
                default = {'team_count_enabled': True, 'vpn_announcement_enabled': False,
                           'vpn_announcement_text': ''}
                self.assertEqual(design_blocks.read(), default)
                self.assertEqual(client.get('/api/v1/design-blocks').status_code, 401)
                self.assertEqual(client.put('/api/v1/admin/design-blocks', json=default).status_code, 401)

                for role in ('advertiser', 'operator', 'moderator'):
                    main.app.dependency_overrides[main.get_current_user] = lambda role=role: {
                        'role': role, 'id': 'test'
                    }
                    self.assertEqual(client.get('/api/v1/design-blocks').json(), default)
                    self.assertEqual(client.get('/api/v1/admin/design-blocks').status_code, 403)
                    self.assertEqual(client.put('/api/v1/admin/design-blocks', json=default).status_code, 403)

                main.app.dependency_overrides[main.get_current_user] = lambda: {
                    'role': 'admin', 'id': 'test'
                }
                for bad in (
                    {'vpn_announcement_enabled': True, 'vpn_announcement_text': '   '},
                    {'team_count_enabled': 'false'},
                    {'vpn_announcement_enabled': True, 'vpn_announcement_text': 'x' * 601},
                    {'unknown_setting': True},
                ):
                    self.assertEqual(client.put('/api/v1/admin/design-blocks', json=bad).status_code, 422)
                self.assertEqual(design_blocks.read(), default)

                payload = {'team_count_enabled': False, 'vpn_announcement_enabled': True,
                           'vpn_announcement_text': '  Внимание!\\nПроверьте подключение.  '}
                saved = client.put('/api/v1/admin/design-blocks', json=payload)
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(saved.headers['cache-control'], 'private, no-store')
                self.assertEqual(saved.json()['vpn_announcement_text'],
                                 'Внимание!\\nПроверьте подключение.')
                self.assertEqual(client.get('/api/v1/design-blocks').json(), saved.json())
                self.assertEqual(design_blocks.read(), saved.json())
                self.assertEqual(client.get('/api/v1/admin/design-blocks').json(), saved.json())
                self.assertEqual(client.get('/api/v1/design-blocks').headers['cache-control'],
                                 'private, no-store')
                self.assertEqual(client.put('/api/v1/admin/design-blocks', json=default).status_code, 200)
                self.assertEqual(design_blocks.read(), default)
                draft = {**default, 'vpn_announcement_text': 'Черновик для администратора'}
                self.assertEqual(client.put('/api/v1/admin/design-blocks', json=draft).status_code, 200)
                self.assertEqual(client.get('/api/v1/admin/design-blocks').json()['vpn_announcement_text'],
                                 draft['vpn_announcement_text'])
                self.assertEqual(client.get('/api/v1/design-blocks').json()['vpn_announcement_text'], '')
            finally:
                main.app.dependency_overrides.clear()

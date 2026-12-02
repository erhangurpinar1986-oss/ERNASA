"""ERNASA CONTROL — BÖRÜ güvenli salt okunur API testleri."""
import json
import os
import tempfile
import time
import types
import unittest
from contextlib import closing
from decimal import Decimal

from control import app as c
from control import billing_catalog, boru_api as b


class H:
    def __init__(self, db_path, auth='', ip='10.0.0.1'):
        self.headers = {'Authorization': auth}
        self.server = types.SimpleNamespace(db_path=db_path)
        self.client_address = (ip, 1)
        self.out = None

    def reply(self, code, body=b'', content=''):
        self.out = (code, body)


def call(db_path, name, auth='', post=False, ip='10.0.0.1'):
    h = H(db_path, auth, ip)
    handled = b.handle(h, '/api/boru/v1/' + name, post)
    return handled, h.out


class BoruApiTest(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix='.db')
        c.init(self.path)
        os.environ['ERNASA_BORU_API_ENABLED'] = '1'
        b._hits.clear(); b._fails.clear()
        with closing(c.connect(self.path)) as db:
            self.key_id, self.token = b.create_key(db, 'test', 30, ['overview', 'catalog'])
        self.auth = 'Bearer ' + self.token

    def tearDown(self):
        os.environ.pop('ERNASA_BORU_API_ENABLED', None)

    def test_disabled_by_default(self):
        os.environ.pop('ERNASA_BORU_API_ENABLED')
        self.assertEqual(call(self.path, 'overview', self.auth)[1][0], 404)

    def test_other_paths_untouched(self):
        self.assertFalse(b.handle(H(self.path), '/firmalar', False))

    def test_read_only(self):
        self.assertEqual(call(self.path, 'overview', self.auth, post=True)[1][0], 405)

    def test_requires_valid_key(self):
        self.assertEqual(call(self.path, 'overview', '')[1][0], 401)
        self.assertEqual(call(self.path, 'overview', 'Bearer boru_x_y')[1][0], 401)
        self.assertEqual(call(self.path, 'overview', self.auth)[1][0], 200)

    def test_only_hash_is_stored(self):
        with closing(c.connect(self.path)) as db:
            dump = json.dumps([tuple(r) for r in db.execute('SELECT * FROM boru_api_keys').fetchall()])
        self.assertNotIn(self.token, dump)

    def test_expired_key_rejected(self):
        with closing(c.connect(self.path)) as db:
            db.execute('UPDATE boru_api_keys SET expires_at=? WHERE id=?', (int(time.time()) - 1, self.key_id)); db.commit()
        self.assertEqual(call(self.path, 'overview', self.auth)[1][0], 401)

    def test_revoked_key_rejected(self):
        with closing(c.connect(self.path)) as db:
            self.assertEqual(b.revoke_key(db, self.key_id), 1)
        self.assertEqual(call(self.path, 'overview', self.auth)[1][0], 401)

    def test_max_lifetime_and_scopes_validated(self):
        with closing(c.connect(self.path)) as db:
            with self.assertRaises(ValueError):
                b.create_key(db, 'x', 365, ['overview'])
            with self.assertRaises(ValueError):
                b.create_key(db, 'x', 10, ['write'])

    def test_scope_enforced(self):
        self.assertEqual(call(self.path, 'pipeline', self.auth)[1][0], 403)

    def test_rate_limit_per_key(self):
        for _ in range(b.RATE_PER_MIN):
            self.assertEqual(call(self.path, 'catalog', self.auth)[1][0], 200)
        self.assertEqual(call(self.path, 'catalog', self.auth)[1][0], 429)

    def test_failed_auth_throttled_per_client(self):
        for _ in range(b.FAIL_PER_MIN):
            call(self.path, 'overview', 'Bearer boru_bad_bad', ip='10.9.9.9')
        self.assertEqual(call(self.path, 'overview', self.auth, ip='10.9.9.9')[1][0], 429)
        self.assertEqual(call(self.path, 'overview', self.auth, ip='10.1.1.1')[1][0], 200)

    def test_audit_log_written_without_secret(self):
        call(self.path, 'overview', self.auth); call(self.path, 'overview', '')
        with closing(c.connect(self.path)) as db:
            rows = [tuple(r) for r in db.execute('SELECT key_id, endpoint, status FROM boru_api_audit').fetchall()]
            dump = json.dumps([tuple(r) for r in db.execute('SELECT * FROM boru_api_audit').fetchall()])
        self.assertIn((self.key_id, 'overview', 200), rows)
        self.assertIn((None, 'overview', 401), rows)
        self.assertNotIn(self.token, dump)

    def test_catalog_matches_control_without_changes(self):
        before = [(p.name, p.monthly_usd, p.capacity) for p in billing_catalog.HR_FLOW]
        data = json.loads(call(self.path, 'catalog', self.auth)[1][1])
        self.assertEqual([(p['ad'], Decimal(p['aylik_usd']), p['kapasite']) for p in data['hr_flow_ats']], before)
        self.assertEqual([(p.name, p.monthly_usd, p.capacity) for p in billing_catalog.HR_FLOW], before)

    def test_overview_has_no_personal_fields(self):
        body = call(self.path, 'overview', self.auth)[1][1].decode()
        for field in ('email', 'secret', 'phone', 'token', 'password'):
            self.assertNotIn(field, body)

    def test_cli_create_list_revoke(self):
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            b.main(['--db', self.path, 'create', '--days', '7', '--scopes', 'catalog'])
            b.main(['--db', self.path, 'list'])
        text = out.getvalue()
        self.assertIn('boru_', text)
        key_id = text.split('id=')[1].split(',')[0]
        with contextlib.redirect_stdout(io.StringIO()):
            b.main(['--db', self.path, 'revoke', key_id])
        with closing(c.connect(self.path)) as db:
            self.assertTrue(any(k['id'] == key_id and k['revoked_at'] for k in b.list_keys(db)))


if __name__ == '__main__':
    unittest.main()

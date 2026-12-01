import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server.http import CatalogServer
from server.store import Store

KEY = 'test-access-key-1234567890'


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        store = Store(Path(self.temp.name) / 'catalog.sqlite3')
        store.initialize()
        self.server = CatalogServer(('127.0.0.1', 0), store, KEY)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def request(self, path, method='GET', data=None, key=KEY, content_type='application/json'):
        headers = {}
        if key is not None: headers['Authorization'] = 'Bearer ' + key
        if data is not None:
            if not isinstance(data, bytes): data = json.dumps(data, ensure_ascii=False).encode()
            headers['Content-Type'] = content_type
        request = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            content = json.loads(raw) if response.headers.get_content_type() == 'application/json' else raw
            return response.status, content, response.headers

    def test_auth_health_and_static_security_headers(self):
        status, data, _ = self.request('/api/health', key=None)
        self.assertEqual((status, data['app']), (200, 'termo-catalog'))
        status, data, headers = self.request('/api/products', key=None)
        self.assertEqual(status, 401)
        self.assertEqual(data['error']['code'], 'unauthorized')
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertEqual(self.request('/api/products', key='wrong')[0], 401)
        status, html, headers = self.request('/', key=None)
        self.assertEqual(status, 200)
        self.assertIn('Каталог товаров', html.decode())
        self.assertIn("script-src 'self'", headers['Content-Security-Policy'])
        self.assertEqual(headers['X-Frame-Options'], 'DENY')
        self.assertEqual(self.request('/server/store.py', key=None)[0], 404)
        self.assertEqual(self.request('/%2e%2e/server/store.py', key=None)[0], 404)

    def test_api_crud_and_conflicts(self):
        status, result, _ = self.request('/api/manufacturers', 'POST', {'name': 'Новый', 'notes': ''})
        self.assertEqual(status, 201)
        manufacturer_id = result['id']
        status, product, _ = self.request('/api/products', 'POST', {'name': 'Продукт', 'manufacturer_id': manufacturer_id, 'hs_code': '000123'})
        self.assertEqual(status, 201)
        self.assertEqual(product['hs_code'], '000123')
        product_id = product['id']
        status, results, _ = self.request('/api/products?search=%D0%BF%D1%80%D0%BE%D0%B4%D1%83%D0%BA%D1%82')
        self.assertEqual(status, 200)
        self.assertTrue(any(p['id'] == product_id for p in results['items']))
        status, updated, _ = self.request(f'/api/products/{product_id}', 'PUT', {'name': 'Изменён', 'manufacturer_id': manufacturer_id, 'revision': 1})
        self.assertEqual((status, updated['revision']), (200, 2))
        self.assertEqual(self.request(f'/api/products/{product_id}?revision=1', 'DELETE')[0], 409)
        self.assertEqual(self.request(f'/api/manufacturers/{manufacturer_id}?revision=1', 'DELETE')[0], 409)
        self.assertEqual(self.request(f'/api/products/{product_id}?revision=2', 'DELETE')[0], 200)
        self.assertEqual(self.request(f'/api/manufacturers/{manufacturer_id}?revision=1', 'DELETE')[0], 200)

    def test_rejects_invalid_payloads_and_pagination(self):
        self.assertEqual(self.request('/api/products?page=0')[0], 400)
        self.assertEqual(self.request('/api/products?page_size=101')[0], 400)
        self.assertEqual(self.request('/api/products?marker=unsafe')[0], 400)
        self.assertEqual(self.request('/api/products?page=1&page=2')[0], 400)
        self.assertEqual(self.request('/api/products', 'POST', b'{bad json')[0], 400)
        self.assertEqual(self.request('/api/products', 'POST', b'{}', content_type='text/plain')[0], 415)
        self.assertEqual(self.request('/api/products', 'POST', b'x' * (256 * 1024 + 1))[0], 413)


if __name__ == '__main__': unittest.main()

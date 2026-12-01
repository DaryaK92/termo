import json
from pathlib import Path
import threading
from tempfile import TemporaryDirectory
import unittest

from server.errors import AppError
from server.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'catalog.sqlite3')
        self.store.initialize()

    def test_excel_seed_preserves_rows_codes_and_comments(self):
        self.assertEqual(self.store.summary(), {'products': 486, 'manufacturers': 94, 'ref': 28, 'un': 27})
        product = self.store.products(search='AZELOGLICINA')['items'][0]
        self.assertEqual(product['manufacturer_name'], 'Sinerga')
        self.assertEqual(product['hs_code'], '29224985')
        self.assertEqual(product['notes'], 'не замораживать')
        self.assertEqual(product['source_row'], 563)
        decimal_code = self.store.products(search='CROSCARMELLOSE SODIUM BP/USP ACROCELL R')['items'][0]
        self.assertEqual(decimal_code['hs_code'], '3912.31')
        manufacturer = next(m for m in self.store.manufacturers() if m['name'] == 'Prodor')
        self.assertIn('сухого льда', manufacturer['notes'])
        empty = next(m for m in self.store.manufacturers() if 'SUNLAND' in m['name'])
        self.assertEqual(empty['product_count'], 0)
        self.assertIn('For silicone emulsion products', self.store.products(search='For silicone emulsion products')['items'][0]['notes'])

    def test_seed_is_not_reimported_when_data_is_deleted(self):
        product = self.store.products(page_size=1)['items'][0]
        self.store.delete_product(product['id'], product['revision'])
        self.store.initialize()
        self.assertEqual(self.store.summary()['products'], 485)
        with self.assertRaises(AppError) as caught:
            self.store.get_product(product['id'])
        self.assertEqual(caught.exception.status, 404)

    def test_unicode_literal_search_and_filters(self):
        self.assertEqual(self.store.products(search='ФЕРМЕНТНЫЕ')['total'], 1)
        self.assertEqual(self.store.products(search="%' OR 1=1 --")['total'], 0)
        self.assertEqual(self.store.products(marker='ref')['total'], 28)
        self.assertEqual(self.store.products(marker='un')['total'], 27)
        first = self.store.products(page=1, page_size=5)
        second = self.store.products(page=2, page_size=5)
        self.assertFalse({x['id'] for x in first['items']} & {x['id'] for x in second['items']})

    def test_manufacturer_and_product_crud_with_optimistic_locking(self):
        m = self.store.create_manufacturer({'name': 'Новый производитель', 'notes': 'Примечание'})
        with self.assertRaises(AppError) as caught:
            self.store.create_manufacturer({'name': 'НОВЫЙ ПРОИЗВОДИТЕЛЬ'})
        self.assertEqual(caught.exception.status, 409)
        product = self.store.create_product({
            'manufacturer_id': m['id'], 'name': 'Новый товар', 'unit': 'кг', 'temperature': '2–8 °C',
            'adr': 'UN 3082', 'non_tariff_measures': 'сертификат', 'hs_code': '001234', 'notes': '<b>текст</b>',
        })
        self.assertEqual(product['hs_code'], '001234')
        self.assertEqual(product['notes'], '<b>текст</b>')
        with self.assertRaises(AppError) as caught:
            self.store.delete_manufacturer(m['id'], m['revision'])
        self.assertEqual(caught.exception.status, 409)
        updated = self.store.update_product(product['id'], {
            'manufacturer_id': m['id'], 'name': 'Другое имя', 'revision': product['revision'], 'hs_code': '001234',
        })
        self.assertEqual(updated['revision'], 2)
        for operation in (
            lambda: self.store.update_product(product['id'], {'manufacturer_id': m['id'], 'name': 'Старое', 'revision': 1}),
            lambda: self.store.delete_product(product['id'], 1),
        ):
            with self.assertRaises(AppError) as caught:
                operation()
            self.assertEqual(caught.exception.status, 409)
        m2 = self.store.update_manufacturer(m['id'], {'name': 'Переименованный', 'notes': '', 'revision': m['revision']})
        self.assertEqual(self.store.get_product(product['id'])['manufacturer_name'], 'Переименованный')
        with self.assertRaises(AppError):
            self.store.delete_manufacturer(m['id'], m['revision'])
        self.store.delete_product(product['id'], updated['revision'])
        self.store.delete_manufacturer(m['id'], m2['revision'])
        self.assertNotIn(m['id'], [item['id'] for item in self.store.manufacturers()])

    def test_two_simultaneous_writers_do_not_silently_overwrite(self):
        product = self.store.products(page_size=1)['items'][0]
        barrier = threading.Barrier(2)
        results = []
        def write(name):
            barrier.wait()
            try:
                self.store.update_product(product['id'], {'name': name, 'manufacturer_id': product['manufacturer_id'], 'revision': product['revision']})
                results.append('ok')
            except AppError as error:
                results.append(error.status)
        threads = [threading.Thread(target=write, args=(name,)) for name in ('Первый', 'Второй')]
        for thread in threads: thread.start()
        for thread in threads: thread.join(20)
        self.assertEqual(sorted(map(str, results)), ['409', 'ok'])
        self.assertIn(self.store.get_product(product['id'])['name'], ('Первый', 'Второй'))

    def test_validation_and_failed_initial_import_are_transactional(self):
        for invalid in ({'name': '', 'manufacturer_id': 1}, {'name': 'a', 'manufacturer_id': True},
                        {'name': 'a', 'manufacturer_id': 1, 'unknown': 'x'}, {'name': 'a\x00b', 'manufacturer_id': 1}):
            with self.assertRaises(AppError): self.store.create_product(invalid)
        bad_seed = Path(self.temp.name) / 'broken.json'
        bad_seed.write_text(json.dumps({'source': 'bad', 'manufacturers': [{'name': 'broken'}]}), encoding='utf-8')
        other_path = Path(self.temp.name) / 'new.sqlite3'
        with self.assertRaises(KeyError): Store(other_path, bad_seed).initialize()
        recovered = Store(other_path)
        recovered.initialize()
        self.assertEqual(recovered.summary()['products'], 486)


if __name__ == '__main__': unittest.main()

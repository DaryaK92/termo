import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from server.windows_config import CONFIG_NAME, configure_environment, initialize, validate


class WindowsConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / 'program-data'

    def test_first_install_creates_random_key_and_preserves_it_on_upgrade(self):
        config = initialize(self.directory)
        self.assertEqual(config['port'], 8000)
        self.assertEqual(config['backup_time'], '02:00')
        self.assertEqual(config['backup_retention'], 30)
        self.assertGreaterEqual(len(config['access_key']), 32)
        self.assertEqual(initialize(self.directory), config)
        self.assertEqual(json.loads((self.directory / CONFIG_NAME).read_text(encoding='utf-8')), config)
        if os.name != 'nt': self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)

    def test_sets_all_server_environment_values(self):
        config = initialize(self.directory)
        with patch.dict(os.environ, {}, clear=True):
            configure_environment(self.directory)
            self.assertEqual(os.environ['TERMO_ACCESS_KEY'], config['access_key'])
            self.assertEqual(os.environ['TERMO_HOST'], '0.0.0.0')
            self.assertEqual(os.environ['TERMO_PORT'], '8000')
            self.assertEqual(Path(os.environ['TERMO_DB_PATH']), self.directory / 'catalog.sqlite3')
            self.assertEqual(Path(os.environ['TERMO_BACKUP_DIR']), self.directory / 'backups')

    def test_invalid_configuration_fails_closed(self):
        good = initialize(self.directory)
        for change in ({'access_key': 'weak'}, {'port': 0}, {'port': True}, {'backup_time': '25:00'}, {'backup_retention': 0}, {'version': 2}):
            with self.assertRaises(ValueError): validate({**good, **change})
        (self.directory / CONFIG_NAME).write_text('{"version":2}', encoding='utf-8')
        with self.assertRaises(ValueError): initialize(self.directory)


if __name__ == '__main__': unittest.main()

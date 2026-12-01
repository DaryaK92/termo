'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM, VirtualConsole } = require('jsdom');
const ROOT = path.resolve(__dirname, '..');
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function waitFor(predicate, description) {
  const until = Date.now() + 5000;
  while (Date.now() < until) { if (predicate()) return; await pause(20); }
  throw new Error(`Timed out waiting for ${description}`);
}

test('server manager displays credentials, preserves edits and controls the service', async (t) => {
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', (error) => errors.push(error.message));
  const state = {
    serviceState: 4, healthy: true,
    config: { version: 1, access_key: 'sample-long-key-123456789', port: 8000, backup_time: '02:00', backup_retention: 30 },
    addresses: ['http://192.168.1.20:8000'], database: 'C:\\ProgramData\\TermoCatalog\\catalog.sqlite3',
    backupDirectory: 'C:\\ProgramData\\TermoCatalog\\backups', lastBackup: null,
  };
  const calls = [];
  const api = {
    status: async () => structuredClone(state),
    copy: async (...args) => { calls.push(['copy', ...args]); },
    service: async (action) => { calls.push(['service', action]); state.serviceState = action === 'stop' ? 1 : 4; state.healthy = action !== 'stop'; },
    save: async (settings) => { calls.push(['save', settings]); Object.assign(state.config, {
      port: Number(settings.port), backup_time: settings.backup_time, backup_retention: Number(settings.backup_retention),
    }); },
    backup: async () => 'termo-manual-test.sqlite3',
    open: async (...args) => { calls.push(['open', ...args]); },
  };
  const dom = new JSDOM(fs.readFileSync(path.join(ROOT, 'server_desktop/index.html'), 'utf8'), {
    url: 'http://localhost/', runScripts: 'outside-only', virtualConsole,
    beforeParse(window) { window.termoServer = api; window.confirm = () => true; },
  });
  t.after(() => dom.window.close());
  dom.window.eval(fs.readFileSync(path.join(ROOT, 'server_desktop/manager.js'), 'utf8'));
  const $ = (query) => dom.window.document.querySelector(query);
  await waitFor(() => !$('#content').hidden, 'server status');
  assert.match($('#status-title').textContent, /работает/);
  assert.equal($('#key').value, state.config.access_key);
  assert.equal($('#key').type, 'password');
  $('#show-key').click();
  assert.equal($('#key').type, 'text');
  const form = $('#settings-form');
  form.elements.port.value = '8123';
  form.elements.port.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  $('#copy-address').click();
  await waitFor(() => calls.some((call) => call[0] === 'copy'), 'copy address');
  await waitFor(() => !$('#toast').hidden, 'copy confirmation');
  assert.equal(form.elements.port.value, '8123', 'copy must not discard unsaved settings');
  form.dispatchEvent(new dom.window.Event('submit', { bubbles: true, cancelable: true }));
  await waitFor(() => calls.some((call) => call[0] === 'save'), 'save settings');
  assert.equal(state.config.port, 8123);
  await waitFor(() => !$('#stop').disabled, 'save completion');
  $('#stop').click();
  await waitFor(() => $('#status-title').textContent === 'Сервер остановлен', 'stop service');
  assert.equal($('#backup-now').disabled, true);
  assert.deepEqual(errors, []);
});

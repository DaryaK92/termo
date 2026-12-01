'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const net = require('node:net');
const { spawn } = require('node:child_process');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..');
const KEY = 'ui-test-access-key-123456789';
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function waitFor(condition, description, timeout = 10000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (await condition()) return;
    await pause(30);
  }
  throw new Error(`Timed out waiting for ${description}`);
}
async function unusedPort() {
  const server = net.createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  await new Promise((resolve) => server.close(resolve));
  return port;
}

// Real HTTP server + DOM interaction: login, search, edit, conflicts, delete, and XSS-safe rendering.
test('HTML catalog workflows against the real server', { timeout: 45000 }, async (t) => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'termo-ui-'));
  const port = await unusedPort();
  const origin = `http://127.0.0.1:${port}`;
  const child = spawn('python3', ['-m', 'server'], {
    cwd: ROOT,
    env: { ...process.env, TERMO_HOST: '127.0.0.1', TERMO_PORT: String(port),
      TERMO_DB_PATH: path.join(temp, 'catalog.sqlite3'), TERMO_BACKUP_DIR: path.join(temp, 'backups'), TERMO_ACCESS_KEY: KEY },
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  let logs = '';
  child.stderr.on('data', (part) => { logs += part; });
  t.after(async () => {
    child.kill('SIGTERM');
    if (child.exitCode === null) await Promise.race([new Promise((resolve) => child.once('exit', resolve)), pause(3000)]);
    fs.rmSync(temp, { recursive: true, force: true });
  });
  await waitFor(async () => {
    if (child.exitCode !== null) throw new Error(`Server stopped: ${logs}`);
    try { return (await fetch(`${origin}/api/health`)).ok; } catch (_) { return false; }
  }, 'server startup');

  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', (error) => errors.push(error.message));
  const dom = new JSDOM(fs.readFileSync(path.join(ROOT, 'web/index.html'), 'utf8'), {
    url: origin + '/', runScripts: 'outside-only', virtualConsole,
    beforeParse(window) {
      window.fetch = (url, options) => fetch(new URL(url, origin), options);
      window.confirm = () => true;
      window.HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
      window.HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
    },
  });
  t.after(() => dom.window.close());
  dom.window.eval(fs.readFileSync(path.join(ROOT, 'web/app.js'), 'utf8'));
  const document = dom.window.document;
  const $ = (selector) => document.querySelector(selector);
  const submit = (selector) => $(selector).dispatchEvent(new dom.window.Event('submit', { bubbles: true, cancelable: true }));
  const input = (selector, value) => {
    $(selector).value = value;
    $(selector).dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  };

  assert.equal($('#login-view').hidden, false);
  input('#access-key', 'incorrect');
  submit('#login-form');
  await waitFor(() => !$('#login-error').hidden, 'invalid key error');
  input('#access-key', KEY);
  submit('#login-form');
  await waitFor(() => !$('#app-view').hidden && $('#stat-products').textContent === '486' && $('#products-body').children.length === 20, 'catalog load');
  assert.equal($('#stat-manufacturers').textContent, '94');
  assert.equal($('#products-body').children.length, 20);

  input('#product-search', 'AZELOGLICINA');
  await waitFor(() => $('#products-count').textContent === '1' && $('#products-body').textContent.includes('AZELOGLICINA'), 'search');
  $('#products-body .item-link').click();
  await waitFor(() => $('#detail-dialog').open, 'product details');
  assert.match($('#detail-content').textContent, /не замораживать/);
  assert.match($('#detail-content').textContent, /29224985/);
  $('#detail-dialog .close-dialog').click();

  $('[data-view="manufacturers"]').click();
  $('#add-main').click();
  $('#manufacturer-form').elements.name.value = 'Тестовый производитель';
  $('#manufacturer-form').elements.notes.value = 'Служебное примечание';
  submit('#manufacturer-form');
  await waitFor(() => !$('#manufacturer-dialog').open && $('#stat-manufacturers').textContent === '95', 'new manufacturer');
  $('[data-view="products"]').click();
  $('#reset-filters').click();
  await waitFor(() => $('#products-count').textContent === '486', 'reset filters');
  $('#add-main').click();
  const productForm = $('#product-form');
  productForm.elements.name.value = 'Тестовый объект';
  productForm.elements.manufacturer_id.value = [...productForm.elements.manufacturer_id.options].find((option) => option.textContent === 'Тестовый производитель').value;
  productForm.elements.hs_code.value = '000123';
  productForm.elements.notes.value = '<img src=x onerror=alert(1)>';
  submit('#product-form');
  await waitFor(() => !$('#product-dialog').open && $('#stat-products').textContent === '487', 'new product');
  input('#product-search', 'Тестовый объект');
  await waitFor(() => $('#products-count').textContent === '1' && $('#products-body').textContent.includes('Тестовый объект'), 'new product search');
  $('#products-body .item-link').click();
  await waitFor(() => $('#detail-dialog').open, 'new product details');
  assert.match($('#detail-content').textContent, /000123/);
  assert.match($('#detail-content').textContent, /<img src=x onerror=alert\(1\)>/);
  assert.equal($('#detail-content').querySelector('img'), null);

  $('#edit-product').click();
  assert.equal($('#product-dialog').open, true);
  const headers = { Authorization: `Bearer ${KEY}`, 'Content-Type': 'application/json' };
  const listing = await (await fetch(`${origin}/api/products?search=${encodeURIComponent('Тестовый объект')}`, { headers })).json();
  const current = listing.items[0];
  const external = await fetch(`${origin}/api/products/${current.id}`, { method: 'PUT', headers, body: JSON.stringify({
    name: current.name, manufacturer_id: current.manufacturer_id, hs_code: current.hs_code, notes: 'Изменено другим пользователем', revision: current.revision,
  }) });
  assert.equal(external.status, 200);
  productForm.elements.notes.value = 'Не потерять этот текст';
  submit('#product-form');
  await waitFor(() => !$('#product-form-error').hidden, 'concurrent edit warning');
  assert.match($('#product-form-error').textContent, /другим пользователем/);
  assert.equal(productForm.elements.notes.value, 'Не потерять этот текст');
  $('#product-dialog .close-dialog').click();
  $('#detail-dialog .close-dialog').click();
  $('#refresh-products').click();
  await waitFor(() => $('#products-body').textContent.includes('Тестовый объект'), 'refresh after conflict');
  $('#products-body .item-link').click();
  await waitFor(() => $('#detail-dialog').open && $('#detail-content').textContent.includes('Изменено другим пользователем'), 'fresh details');
  $('#delete-product').click();
  await waitFor(() => !$('#detail-dialog').open && $('#stat-products').textContent === '486', 'delete product');

  $('[data-view="manufacturers"]').click();
  input('#manufacturer-search', 'Тестовый производитель');
  await waitFor(() => $('#manufacturers-count').textContent === '1', 'manufacturer search');
  $('#manufacturers-body .item-link').click();
  assert.equal($('#delete-manufacturer').disabled, false);
  $('#delete-manufacturer').click();
  await waitFor(() => !$('#manufacturer-dialog').open && $('#stat-manufacturers').textContent === '94', 'delete manufacturer');
  $('#logout').click();
  assert.equal($('#login-view').hidden, false);
  assert.equal(dom.window.sessionStorage.getItem('termo_access_key'), null);
  assert.deepEqual(errors, []);
});

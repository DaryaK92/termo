/* The catalog never inserts user-provided text as HTML. */
'use strict';

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const state = {
  token: '', view: 'products', manufacturers: [], products: [],
  page: 1, pageSize: 20, total: 0, productRequest: 0,
  editingProduct: null, editingManufacturer: null, detail: null,
};

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

function sessionGet() {
  try { return sessionStorage.getItem('termo_access_key') || ''; } catch (_) { return ''; }
}
function sessionSet(value) {
  try {
    if (value) sessionStorage.setItem('termo_access_key', value);
    else sessionStorage.removeItem('termo_access_key');
  } catch (_) { /* The app can still work for this page's lifetime. */ }
}

async function api(path, options = {}, token = state.token) {
  const headers = { 'Authorization': `Bearer ${token}` };
  const request = { method: options.method || 'GET', headers, cache: 'no-store' };
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    request.body = JSON.stringify(options.body);
  }
  let response;
  try { response = await fetch(path, request); }
  catch (_) { throw new ApiError('Не удалось связаться с сервером. Проверьте подключение.', 0); }
  let data;
  try { data = await response.json(); }
  catch (_) { throw new ApiError('Сервер вернул неожиданный ответ.', response.status); }
  if (!response.ok) throw new ApiError(data.error?.message || 'Ошибка сервера.', response.status);
  return data;
}

let toastTimer;
function toast(message, error = false) {
  const node = $('#toast');
  node.textContent = message;
  node.classList.toggle('error', error);
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 4500);
}
function showLogin(message = '') {
  state.token = '';
  state.productRequest += 1;
  sessionSet('');
  $$('dialog[open]').forEach((dialog) => dialog.close());
  $('#app-view').hidden = true;
  $('#startup').hidden = true;
  $('#login-view').hidden = false;
  $('#access-key').value = '';
  $('#login-error').textContent = message;
  $('#login-error').hidden = !message;
  $('#http-warning').hidden = location.protocol !== 'http:';
  $('#access-key').focus();
}
function handleError(error) {
  if (error.status === 401) { showLogin('Сеанс завершён. Введите ключ доступа ещё раз.'); return; }
  if (error.status === 0) $('#connection-label').textContent = 'Нет связи с сервером';
  toast(error.message || 'Не удалось выполнить действие.', true);
}
function connected() { $('#connection-label').textContent = 'Сервер подключён'; }

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function cell(text, className = '') {
  const td = element('td', className);
  td.textContent = text || '—';
  if (!text) td.classList.add('cell-muted');
  else td.title = text;
  return td;
}
function clipCell(text) {
  const td = element('td');
  const span = element('span', `cell-clip${text ? '' : ' cell-muted'}`, text || '—');
  if (text) span.title = text;
  td.append(span);
  return td;
}
function actionButton(label, callback) {
  const button = element('button', 'icon-button row-action', '›');
  button.type = 'button';
  button.setAttribute('aria-label', label);
  button.title = label;
  button.addEventListener('click', callback);
  return button;
}
function showDialog(dialog) { if (!dialog.open) dialog.showModal(); }

function renderSummary(summary) {
  $('#stat-products').textContent = summary.products.toLocaleString('ru-RU');
  $('#stat-manufacturers').textContent = summary.manufacturers.toLocaleString('ru-RU');
  $('#stat-ref').textContent = summary.ref.toLocaleString('ru-RU');
  $('#stat-un').textContent = summary.un.toLocaleString('ru-RU');
}
function setManufacturerOptions() {
  for (const [selector, placeholder] of [['#manufacturer-filter', 'Все производители'], ['#product-manufacturer', 'Выберите производителя']]) {
    const select = $(selector);
    const previous = select.value;
    select.replaceChildren(new Option(placeholder, ''));
    for (const manufacturer of state.manufacturers) select.add(new Option(manufacturer.name, String(manufacturer.id)));
    if ([...select.options].some((option) => option.value === previous)) select.value = previous;
  }
}
function renderProducts(data) {
  state.products = data.items;
  state.total = data.total;
  const body = $('#products-body');
  body.replaceChildren();
  for (const product of data.items) {
    const row = element('tr');
    const nameCell = element('td');
    const name = element('button', 'item-link', product.name);
    name.type = 'button';
    name.addEventListener('click', () => openDetail(product.id));
    nameCell.append(name);
    row.append(nameCell, clipCell(product.manufacturer_name), cell(product.unit), clipCell(product.temperature));
    const adrCell = element('td');
    if (product.adr) {
      const badge = element('span', `adr-badge${/\bUN\s*\d{4}\b/i.test(product.adr) ? ' un' : ''}`, product.adr);
      badge.title = product.adr;
      adrCell.append(badge);
    } else {
      adrCell.textContent = '—';
      adrCell.classList.add('cell-muted');
    }
    row.append(adrCell, cell(product.hs_code, 'code'));
    const actions = element('td');
    actions.append(actionButton(`Открыть ${product.name}`, () => openDetail(product.id)));
    row.append(actions);
    body.append(row);
  }
  $('#products-empty').hidden = data.items.length !== 0;
  $('#products-count').textContent = data.total.toLocaleString('ru-RU');
  const start = data.total ? (data.page - 1) * data.page_size + 1 : 0;
  const end = Math.min(data.page * data.page_size, data.total);
  $('#products-range').textContent = `Показано ${start}–${end} из ${data.total.toLocaleString('ru-RU')}`;
  $('#page-number').textContent = String(data.page);
  $('#previous-page').disabled = data.page <= 1;
  $('#next-page').disabled = data.page * data.page_size >= data.total;
}
async function loadProducts() {
  const requestNumber = ++state.productRequest;
  const params = new URLSearchParams({
    page: String(state.page), page_size: String(state.pageSize),
    search: $('#product-search').value.trim(),
    manufacturer_id: $('#manufacturer-filter').value,
    marker: $('#marker-filter').value,
  });
  const data = await api(`/api/products?${params}`);
  if (requestNumber !== state.productRequest) return;
  if (!data.items.length && data.total && state.page > 1) {
    state.page = Math.ceil(data.total / state.pageSize);
    return loadProducts();
  }
  connected();
  renderProducts(data);
}
function renderManufacturers() {
  const query = $('#manufacturer-search').value.trim().toLocaleLowerCase();
  const filtered = state.manufacturers.filter((m) => `${m.name} ${m.notes}`.toLocaleLowerCase().includes(query));
  const body = $('#manufacturers-body');
  body.replaceChildren();
  for (const manufacturer of filtered) {
    const row = element('tr');
    const nameCell = element('td');
    const name = element('button', 'item-link', manufacturer.name);
    name.type = 'button';
    name.addEventListener('click', () => openManufacturer(manufacturer));
    nameCell.append(name);
    const countCell = element('td');
    const count = element('button', 'text-button', String(manufacturer.product_count));
    count.type = 'button';
    count.title = 'Показать товары производителя';
    count.addEventListener('click', () => {
      switchView('products');
      $('#product-search').value = '';
      $('#marker-filter').value = 'all';
      $('#manufacturer-filter').value = String(manufacturer.id);
      state.page = 1;
      loadProducts().catch(handleError);
    });
    countCell.append(count);
    const actions = element('td');
    actions.append(actionButton(`Изменить ${manufacturer.name}`, () => openManufacturer(manufacturer)));
    row.append(nameCell, countCell, clipCell(manufacturer.notes), actions);
    body.append(row);
  }
  $('#manufacturers-empty').hidden = filtered.length !== 0;
  $('#manufacturers-count').textContent = filtered.length.toLocaleString('ru-RU');
  $('#manufacturers-range').textContent = `Показано производителей: ${filtered.length.toLocaleString('ru-RU')}`;
}
async function refreshAll() {
  const [summary, manufacturers] = await Promise.all([api('/api/summary'), api('/api/manufacturers')]);
  renderSummary(summary);
  state.manufacturers = manufacturers.items;
  setManufacturerOptions();
  renderManufacturers();
  await loadProducts();
}
function switchView(view) {
  state.view = view;
  $('#products-view').hidden = view !== 'products';
  $('#manufacturers-view').hidden = view !== 'manufacturers';
  const isProducts = view === 'products';
  $('#page-title').textContent = isProducts ? 'Каталог товаров' : 'Производители';
  $('#breadcrumb-current').textContent = isProducts ? 'Каталог товаров' : 'Производители';
  $('#page-description').textContent = isProducts ? 'Вся информация о товарах и условиях перевозки — в одном месте.' : 'Компании, их товары и примечания в общем справочнике.';
  $('#add-main-label').textContent = isProducts ? 'Добавить товар' : 'Добавить производителя';
  $$('.nav-item').forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current');
  });
}
function setMarker(marker) {
  switchView('products');
  $('#marker-filter').value = marker;
  $('#manufacturer-filter').value = '';
  $('#product-search').value = '';
  state.page = 1;
  loadProducts().catch(handleError);
}

async function openDetail(id) {
  try {
    const product = await api(`/api/products/${id}`);
    state.detail = product;
    $('#detail-name').textContent = product.name;
    $('#detail-manufacturer').textContent = product.manufacturer_name;
    const content = $('#detail-content');
    content.replaceChildren();
    const entries = [
      ['Единица измерения', product.unit], ['Терморежим', product.temperature],
      ['ADR', product.adr], ['Нетарифные меры', product.non_tariff_measures],
      ['HS код', product.hs_code], ['Примечание к товару', product.notes],
      ['Примечание к производителю', product.manufacturer_notes],
    ];
    for (const [label, value] of entries) {
      const row = element('div', 'detail-row');
      row.append(element('div', 'detail-label', label), element('div', `detail-value${value ? '' : ' empty'}`, value || 'Не указано'));
      content.append(row);
    }
    showDialog($('#detail-dialog'));
  } catch (error) { handleError(error); }
}
function openProduct(product = null) {
  state.editingProduct = product;
  const form = $('#product-form');
  form.reset();
  $('#product-form-error').hidden = true;
  $('#product-dialog-title').textContent = product ? 'Редактировать товар' : 'Новый товар';
  if (product) {
    for (const name of ['name', 'unit', 'temperature', 'adr', 'non_tariff_measures', 'hs_code', 'notes']) form.elements[name].value = product[name] || '';
    form.elements.manufacturer_id.value = String(product.manufacturer_id);
  }
  showDialog($('#product-dialog'));
  form.elements.name.focus();
}
function openManufacturer(manufacturer = null) {
  state.editingManufacturer = manufacturer;
  const form = $('#manufacturer-form');
  form.reset();
  $('#manufacturer-form-error').hidden = true;
  $('#manufacturer-dialog-title').textContent = manufacturer ? 'Редактировать производителя' : 'Новый производитель';
  $('#delete-manufacturer').hidden = !manufacturer;
  $('#manufacturer-required').hidden = !!manufacturer;
  $('#delete-manufacturer').disabled = !!manufacturer && manufacturer.product_count > 0;
  $('#delete-manufacturer').title = manufacturer?.product_count ? 'Сначала удалите или перенесите товары производителя' : 'Удалить производителя';
  if (manufacturer) {
    form.elements.name.value = manufacturer.name;
    form.elements.notes.value = manufacturer.notes;
  }
  showDialog($('#manufacturer-dialog'));
  form.elements.name.focus();
}
function formError(selector, error) {
  if (error.status === 401) { handleError(error); return; }
  const target = $(selector);
  target.textContent = error.message;
  target.hidden = false;
}
async function withSubmitDisabled(form, action) {
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  try { await action(); } finally { button.disabled = false; }
}

$('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const token = $('#access-key').value.trim();
  $('#login-error').hidden = true;
  await withSubmitDisabled(form, async () => {
    try {
      await api('/api/summary', {}, token);
      state.token = token;
      sessionSet(token);
      $('#access-key').value = '';
      $('#login-view').hidden = true;
      $('#app-view').hidden = false;
      await refreshAll();
    } catch (error) {
      if (state.token) { handleError(error); return; }
      $('#login-error').textContent = error.message;
      $('#login-error').hidden = false;
    }
  });
});
$('#logout').addEventListener('click', () => showLogin());
$$('.nav-item').forEach((button) => button.addEventListener('click', () => switchView(button.dataset.view)));
$$('[data-stat]').forEach((button) => button.addEventListener('click', () => {
  if (button.dataset.stat === 'manufacturers') switchView('manufacturers');
  else setMarker(button.dataset.stat);
}));
$('#add-main').addEventListener('click', () => state.view === 'products' ? openProduct() : openManufacturer());
$('#add-manufacturer-inline').addEventListener('click', () => openManufacturer());
$$('.close-dialog').forEach((button) => button.addEventListener('click', () => button.closest('dialog').close()));
$('#refresh-products').addEventListener('click', () => refreshAll().then(() => toast('Каталог обновлён')).catch(handleError));
$('#refresh-manufacturers').addEventListener('click', () => refreshAll().then(() => toast('Справочник обновлён')).catch(handleError));

let searchTimer;
$('#product-search').addEventListener('input', () => {
  state.page = 1;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadProducts().catch(handleError), 250);
});
for (const selector of ['#manufacturer-filter', '#marker-filter']) {
  $(selector).addEventListener('change', () => { state.page = 1; loadProducts().catch(handleError); });
}
$('#reset-filters').addEventListener('click', () => {
  $('#product-search').value = '';
  $('#manufacturer-filter').value = '';
  $('#marker-filter').value = 'all';
  state.page = 1;
  loadProducts().catch(handleError);
});
$('#manufacturer-search').addEventListener('input', renderManufacturers);
$('#reset-manufacturers').addEventListener('click', () => { $('#manufacturer-search').value = ''; renderManufacturers(); });
$('#previous-page').addEventListener('click', () => { if (state.page > 1) { state.page -= 1; loadProducts().catch(handleError); } });
$('#next-page').addEventListener('click', () => { if (state.page * state.pageSize < state.total) { state.page += 1; loadProducts().catch(handleError); } });

$('#product-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form).entries());
  data.manufacturer_id = Number(data.manufacturer_id);
  const editing = state.editingProduct;
  if (editing) data.revision = editing.revision;
  $('#product-form-error').hidden = true;
  await withSubmitDisabled(form, async () => {
    try {
      await api(editing ? `/api/products/${editing.id}` : '/api/products', { method: editing ? 'PUT' : 'POST', body: data });
    } catch (error) { formError('#product-form-error', error); return; }
    $('#product-dialog').close();
    if ($('#detail-dialog').open) $('#detail-dialog').close();
    toast(editing ? 'Изменения сохранены' : 'Товар добавлен');
    try { await refreshAll(); } catch (error) { handleError(error); }
  });
});
$('#manufacturer-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form).entries());
  const editing = state.editingManufacturer;
  if (editing) data.revision = editing.revision;
  $('#manufacturer-form-error').hidden = true;
  await withSubmitDisabled(form, async () => {
    let saved;
    try {
      saved = await api(editing ? `/api/manufacturers/${editing.id}` : '/api/manufacturers', { method: editing ? 'PUT' : 'POST', body: data });
    } catch (error) { formError('#manufacturer-form-error', error); return; }
    $('#manufacturer-dialog').close();
    toast(editing ? 'Изменения сохранены' : 'Производитель добавлен');
    try {
      await refreshAll();
      if ($('#product-dialog').open && !editing) $('#product-manufacturer').value = String(saved.id);
    } catch (error) { handleError(error); }
  });
});
$('#edit-product').addEventListener('click', async () => {
  if (!state.detail) return;
  if (!state.manufacturers.some((item) => item.id === state.detail.manufacturer_id)) {
    try {
      state.manufacturers = (await api('/api/manufacturers')).items;
      setManufacturerOptions();
      renderManufacturers();
    } catch (error) { handleError(error); return; }
  }
  openProduct(state.detail);
});
$('#delete-product').addEventListener('click', async () => {
  const product = state.detail;
  if (!product || !window.confirm(`Удалить товар «${product.name}»?`)) return;
  try {
    await api(`/api/products/${product.id}?revision=${product.revision}`, { method: 'DELETE' });
    $('#detail-dialog').close();
    toast('Товар удалён');
    await refreshAll();
  } catch (error) { handleError(error); }
});
$('#delete-manufacturer').addEventListener('click', async () => {
  const manufacturer = state.editingManufacturer;
  if (!manufacturer || !window.confirm(`Удалить производителя «${manufacturer.name}»?`)) return;
  try {
    await api(`/api/manufacturers/${manufacturer.id}?revision=${manufacturer.revision}`, { method: 'DELETE' });
    $('#manufacturer-dialog').close();
    toast('Производитель удалён');
    await refreshAll();
  } catch (error) { formError('#manufacturer-form-error', error); }
});

(async function start() {
  const token = sessionGet();
  if (!token) { showLogin(); return; }
  state.token = token;
  try {
    await refreshAll();
    $('#startup').hidden = true;
    $('#app-view').hidden = false;
  } catch (error) { showLogin(error.status === 401 ? 'Сеанс завершён. Введите ключ доступа ещё раз.' : error.message); }
})();

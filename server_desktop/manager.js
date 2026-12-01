'use strict';
const $ = (selector) => document.querySelector(selector);
let current = null;
let dirty = false;
let working = false;
let toastTimer;

function showToast(message, bad = false) {
  const node = $('#toast');
  node.textContent = message;
  node.classList.toggle('bad', bad);
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 4500);
}
function friendly(error) {
  const message = String(error?.message || 'Операция не выполнена.');
  return message.replace(/^Error invoking remote method '[^']+': Error: /, '');
}
function render(state) {
  current = state;
  const isRunning = state.serviceState === 4;
  const healthy = isRunning && state.healthy;
  const status = healthy ? ['Сервер работает', 'ДОСТУПЕН', 'Служба запущена и готова принимать подключения.'] :
    isRunning ? ['Служба запущена, сервер недоступен', 'ПРОВЕРКА', 'Подождите несколько секунд. Если проблема сохраняется, проверьте журнал и порт.'] :
    state.serviceState === 1 ? ['Сервер остановлен', 'ОСТАНОВЛЕН', 'Пользователи не могут подключаться, а резервное копирование приостановлено.'] :
    state.serviceState === 0 ? ['Служба не установлена', 'НЕДОСТУПЕН', 'Переустановите сервер от имени администратора.'] :
    ['Служба меняет состояние', 'ОЖИДАНИЕ', 'Дождитесь завершения операции и обновите состояние.'];
  $('#status-title').textContent = status[0];
  $('#status-badge').textContent = status[1];
  $('#status-badge').classList.toggle('bad', !healthy);
  $('#status-description').textContent = status[2];
  $('#start').disabled = working || state.serviceState !== 1;
  $('#stop').disabled = working || !isRunning;
  $('#restart').disabled = working || !isRunning;
  $('#backup-now').disabled = working || !healthy;
  $('#open-catalog').disabled = working || !healthy;
  $('#settings-form button[type="submit"]').disabled = working || state.serviceState === 0;
  $('#key').value = state.config.access_key;
  const select = $('#address');
  const previous = select.value;
  select.replaceChildren();
  const addresses = state.addresses.length ? state.addresses : [`http://127.0.0.1:${state.config.port}`];
  for (const address of addresses) select.add(new Option(address, address));
  if (addresses.includes(previous)) select.value = previous;
  if (!dirty) {
    const form = $('#settings-form');
    form.elements.port.value = state.config.port;
    form.elements.backup_time.value = state.config.backup_time;
    form.elements.backup_retention.value = state.config.backup_retention;
  }
  $('#database-path').textContent = state.database;
  $('#backup-path').textContent = state.backupDirectory;
  $('#last-backup').textContent = state.lastBackup?.name || 'Пока нет';
  $('#last-backup-time').textContent = state.lastBackup ? new Date(state.lastBackup.time).toLocaleString('ru-RU') : 'Первая копия будет создана по расписанию';
  $('#loading').hidden = true;
  $('#error').hidden = true;
  $('#content').hidden = false;
}
async function refresh() {
  try { render(await window.termoServer.status()); }
  catch (error) {
    $('#loading').hidden = true;
    $('#error').textContent = friendly(error);
    $('#error').hidden = false;
  }
}
async function perform(action, success) {
  if (working) return;
  working = true;
  if (current) render(current);
  try {
    const result = await action();
    showToast(typeof success === 'function' ? success(result) : success);
    await refresh();
  } catch (error) { showToast(friendly(error), true); await refresh(); }
  finally { working = false; if (current) render(current); }
}

$('#refresh').addEventListener('click', refresh);
$('#settings-form').addEventListener('input', () => { dirty = true; });
$('#settings-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.currentTarget).entries());
  perform(async () => { await window.termoServer.save(data); dirty = false; }, 'Настройки сохранены, служба перезапущена');
});
$('#start').addEventListener('click', () => perform(() => window.termoServer.service('start'), 'Служба запущена'));
$('#restart').addEventListener('click', () => perform(() => window.termoServer.service('restart'), 'Служба перезапущена'));
$('#stop').addEventListener('click', () => {
  if (window.confirm('Остановить сервер? Пользователи потеряют доступ, а автоматические копии будут приостановлены.')) {
    perform(() => window.termoServer.service('stop'), 'Служба остановлена');
  }
});
$('#backup-now').addEventListener('click', () => perform(() => window.termoServer.backup(), (name) => `Копия создана: ${name}`));
$('#copy-address').addEventListener('click', () => perform(() => window.termoServer.copy('address', $('#address').value), 'Адрес скопирован'));
$('#copy-key').addEventListener('click', () => perform(() => window.termoServer.copy('key'), 'Ключ скопирован'));
$('#show-key').addEventListener('click', () => {
  const input = $('#key');
  input.type = input.type === 'password' ? 'text' : 'password';
  $('#show-key').textContent = input.type === 'password' ? 'Показать ключ' : 'Скрыть ключ';
});
for (const [selector, kind] of [['#open-catalog', 'catalog'], ['#open-backups', 'backups'], ['#open-data', 'data'], ['#open-logs', 'logs']]) {
  $(selector).addEventListener('click', () => perform(() => window.termoServer.open(kind), 'Открыто'));
}
refresh();
setInterval(() => { if (!working) refresh(); }, 10000);

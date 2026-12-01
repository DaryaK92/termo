/* Windows desktop shell: the catalog itself is served by the configured server. */
'use strict';

const { app, BrowserWindow, Menu, ipcMain, dialog, session, net } = require('electron');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

app.setName('Термо');
let mainWindow = null;
let settingsWindow = null;
let serverUrl = '';
let reportingLoadFailure = false;

function normalizeServer(raw) {
  if (typeof raw !== 'string' || raw.length > 2048) throw new Error('Укажите адрес сервера.');
  let url;
  try { url = new URL(raw.trim()); } catch (_) { throw new Error('Введите полный адрес, например https://catalog.example.com.'); }
  if (!['http:', 'https:'].includes(url.protocol) || !url.hostname || url.username || url.password ||
      url.pathname !== '/' || url.search || url.hash) {
    throw new Error('Укажите только адрес сервера с http:// или https://, без пути, логина и параметров.');
  }
  return url.origin;
}

function settingsPath() { return path.join(app.getPath('userData'), 'connection.json'); }
async function readSettings() {
  try {
    const data = JSON.parse(await fs.readFile(settingsPath(), 'utf8'));
    return normalizeServer(data.serverUrl);
  } catch (_) { return ''; }
}
async function saveSettings(url) {
  await fs.mkdir(app.getPath('userData'), { recursive: true });
  const temp = `${settingsPath()}.tmp`;
  await fs.writeFile(temp, JSON.stringify({ serverUrl: url }, null, 2), { encoding: 'utf8', mode: 0o600 });
  await fs.rename(temp, settingsPath());
}
async function checkServer(url) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 8000);
  try {
    const response = await net.fetch(`${url}/api/health`, { signal: abort.signal, redirect: 'error' });
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (data.app !== 'termo-catalog' || data.status !== 'ok') throw new Error();
  } catch (_) {
    throw new Error('Не удалось подключиться к серверу Термо. Проверьте адрес, сеть и сертификат HTTPS.');
  } finally { clearTimeout(timer); }
}
function restrictWindow(window, allowedOrigin) {
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  for (const eventName of ['will-navigate', 'will-redirect']) {
    window.webContents.on(eventName, (event, target) => {
      try { if (new URL(target).origin !== allowedOrigin()) event.preventDefault(); }
      catch (_) { event.preventDefault(); }
    });
  }
}
function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1440, height: 940, minWidth: 800, minHeight: 580,
    backgroundColor: '#f5f8f6', title: 'Термо — каталог продукции', show: false,
    icon: path.join(__dirname, 'assets', 'icon.ico'),
    webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true },
  });
  restrictWindow(mainWindow, () => serverUrl);
  mainWindow.once('ready-to-show', () => mainWindow?.show());
  mainWindow.on('closed', () => { mainWindow = null; });
  return mainWindow;
}
async function showCatalog(url) {
  const window = mainWindow || createMainWindow();
  try {
    await window.loadURL(url);
    if (!window.isDestroyed()) window.show();
  } catch (_) {
    if (window.isDestroyed() || reportingLoadFailure) return;
    reportingLoadFailure = true;
    window.show();
    const result = await dialog.showMessageBox(window, {
      type: 'warning', title: 'Нет связи с сервером',
      message: 'Не удалось открыть каталог.',
      detail: 'Проверьте подключение к сети и доступность сервера. Можно повторить попытку или изменить адрес.',
      buttons: ['Повторить', 'Изменить адрес'], defaultId: 0, cancelId: 1, noLink: true,
    });
    reportingLoadFailure = false;
    if (window.isDestroyed()) return;
    if (result.response === 0) showCatalog(serverUrl); else showSettings();
  }
}
function showSettings() {
  if (settingsWindow && !settingsWindow.isDestroyed()) { settingsWindow.focus(); return; }
  settingsWindow = new BrowserWindow({
    width: 560, height: 525, minWidth: 480, minHeight: 480, resizable: true,
    title: 'Подключение к серверу', backgroundColor: '#f4f8f5',
    parent: mainWindow || undefined, modal: !!mainWindow, autoHideMenuBar: true,
    icon: path.join(__dirname, 'assets', 'icon.ico'),
    webPreferences: {
      preload: path.join(__dirname, 'settings-preload.js'),
      nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true,
    },
  });
  const expected = pathToFileURL(path.join(__dirname, 'settings.html')).href;
  settingsWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  settingsWindow.webContents.on('will-navigate', (event, target) => { if (target !== expected) event.preventDefault(); });
  settingsWindow.loadFile(path.join(__dirname, 'settings.html'));
  settingsWindow.on('closed', () => { settingsWindow = null; if (!mainWindow) app.quit(); });
}
function requireSettingsSender(event) {
  if (!settingsWindow || event.sender !== settingsWindow.webContents || event.senderFrame !== settingsWindow.webContents.mainFrame) {
    throw new Error('Действие недоступно.');
  }
}

ipcMain.handle('settings:get', (event) => { requireSettingsSender(event); return serverUrl; });
ipcMain.handle('settings:connect', async (event, raw) => {
  requireSettingsSender(event);
  try {
    const url = normalizeServer(raw);
    await checkServer(url);
    await saveSettings(url);
    serverUrl = url;
    const window = settingsWindow;
    // Create the main window before closing settings so the application remains open.
    if (!mainWindow) createMainWindow();
    showCatalog(url);
    setImmediate(() => { if (window && !window.isDestroyed()) window.close(); });
    return { ok: true };
  } catch (error) { return { ok: false, message: error.message || 'Не удалось сохранить настройки.' }; }
});

app.whenReady().then(async () => {
  session.defaultSession.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
  session.defaultSession.setPermissionCheckHandler(() => false);
  session.defaultSession.on('will-download', (event) => event.preventDefault());
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'Подключение', submenu: [
      { label: 'Изменить адрес сервера…', click: showSettings },
      { label: 'Обновить каталог', accelerator: 'CommandOrControl+R', click: () => { if (mainWindow && serverUrl) showCatalog(serverUrl); } },
      { type: 'separator' }, { label: 'Выход', click: () => app.quit() },
    ] },
    { label: 'Правка', submenu: [ { role: 'undo', label: 'Отменить' }, { role: 'redo', label: 'Повторить' }, { type: 'separator' },
      { role: 'cut', label: 'Вырезать' }, { role: 'copy', label: 'Копировать' }, { role: 'paste', label: 'Вставить' }, { role: 'selectAll', label: 'Выделить всё' } ] },
  ]));
  if (process.argv.includes('--ci-smoke-test')) {
    // Exercise the installed application's real settings page and isolated IPC bridge.
    showSettings();
    const window = settingsWindow;
    const timeout = setTimeout(() => { console.error('Settings page timed out'); app.exit(1); }, 20000);
    window.webContents.once('did-fail-load', () => { clearTimeout(timeout); app.exit(1); });
    window.webContents.once('did-finish-load', async () => {
      try {
        const result = await window.webContents.executeJavaScript(`(async () => ({
          hasInput: !!document.querySelector('#server-url'),
          hasForm: !!document.querySelector('#connection-form'),
          saved: await window.termoSettings.get()
        }))()`);
        if (!result.hasInput || !result.hasForm || typeof result.saved !== 'string') throw new Error('Invalid settings page');
        clearTimeout(timeout);
        app.exit(0);
      } catch (error) {
        console.error('Settings smoke test failed:', error);
        clearTimeout(timeout);
        app.exit(1);
      }
    });
    return;
  }
  serverUrl = await readSettings();
  if (serverUrl) showCatalog(serverUrl); else showSettings();
});
app.on('window-all-closed', () => app.quit());

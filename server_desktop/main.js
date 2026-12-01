'use strict';

const { app, BrowserWindow, Menu, ipcMain, clipboard, shell, net, session, dialog } = require('electron');
const os = require('node:os');
const fs = require('node:fs/promises');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { pathToFileURL } = require('node:url');
const { createServer } = require('node:net');

const run = promisify(execFile);
app.setName('Термо — сервер');
const hasLock = app.requestSingleInstanceLock();
if (!hasLock) app.quit();
let window = null;
let busy = false;
app.on('second-instance', () => { if (window) { if (window.isMinimized()) window.restore(); window.focus(); } });

const dataDir = () => path.join(process.env.PROGRAMDATA || 'C:\\ProgramData', 'TermoCatalog');
const configPath = () => path.join(dataDir(), 'server.json');
const backupDir = () => path.join(dataDir(), 'backups');
const serviceExe = () => path.join(process.resourcesPath, 'service', 'TermoService.exe');
const backendExe = () => path.join(process.resourcesPath, 'backend', 'TermoBackend.exe');

function validateConfig(value) {
  if (!value || value.version !== 1 || !/^[A-Za-z0-9_-]{16,128}$/.test(value.access_key || '') ||
      !Number.isInteger(value.port) || value.port < 1024 || value.port > 65535 ||
      !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value.backup_time || '') ||
      !Number.isInteger(value.backup_retention) || value.backup_retention < 1 || value.backup_retention > 3650) {
    throw new Error('Файл настроек сервера повреждён. Обратитесь к администратору.');
  }
  return value;
}
async function readConfig() {
  try { return validateConfig(JSON.parse(await fs.readFile(configPath(), 'utf8'))); }
  catch (error) {
    if (error instanceof SyntaxError || error.code === 'ENOENT') throw new Error('Настройки сервера не найдены. Переустановите сервер от имени администратора.');
    throw error;
  }
}
async function writeConfig(value) {
  validateConfig(value);
  const temp = path.join(dataDir(), `.server-${process.pid}-${Date.now()}.tmp`);
  try {
    await fs.writeFile(temp, JSON.stringify(value, null, 2) + '\n', { encoding: 'utf8', mode: 0o600, flag: 'wx' });
    await fs.rename(temp, configPath());
  } finally { await fs.rm(temp, { force: true }); }
}
async function serviceCommand(command) {
  try {
    const { stdout } = await run(serviceExe(), [`--${command}`], { windowsHide: true, timeout: 45000, maxBuffer: 1024 * 1024 });
    return stdout.trim();
  } catch (error) {
    throw new Error(`Не удалось выполнить действие со службой. Проверьте права администратора и журнал сервера. (${error.code || 'ошибка'})`);
  }
}
async function isHealthy(port) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 2500);
  try {
    const response = await net.fetch(`http://127.0.0.1:${port}/api/health`, { signal: abort.signal, redirect: 'error' });
    if (!response.ok) return false;
    const data = await response.json();
    return data.app === 'termo-catalog' && data.status === 'ok';
  } catch (_) { return false; }
  finally { clearTimeout(timer); }
}
function addresses(port) {
  const result = new Set();
  for (const interfaces of Object.values(os.networkInterfaces())) {
    for (const item of interfaces || []) {
      if (item.family === 'IPv4' && !item.internal && !item.address.startsWith('169.254.')) {
        result.add(`http://${item.address}:${port}`);
      }
    }
  }
  return [...result].sort();
}
async function lastBackup() {
  try {
    const files = (await fs.readdir(backupDir())).filter((name) => /^termo-(?:\d{4}-\d{2}-\d{2}|manual-\d{8}-\d{6}-[0-9a-f]{8})\.sqlite3$/.test(name));
    const withDates = await Promise.all(files.map(async (name) => ({ name, time: (await fs.stat(path.join(backupDir(), name))).mtimeMs })));
    withDates.sort((a, b) => b.time - a.time);
    return withDates[0] || null;
  } catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
async function status() {
  const config = await readConfig();
  const serviceState = Number(await serviceCommand('status'));
  const healthy = serviceState === 4 && await isHealthy(config.port);
  return { serviceState, healthy, config, addresses: addresses(config.port),
    database: path.join(dataDir(), 'catalog.sqlite3'), backupDirectory: backupDir(), lastBackup: await lastBackup() };
}
function requireSender(event) {
  if (!window || event.sender !== window.webContents || event.senderFrame !== window.webContents.mainFrame) throw new Error('Действие недоступно.');
}
async function exclusive(action) {
  if (busy) throw new Error('Другая операция ещё выполняется.');
  busy = true;
  try { return await action(); } finally { busy = false; }
}
async function assertPortAvailable(port) {
  await new Promise((resolve, reject) => {
    const listener = createServer();
    listener.once('error', () => reject(new Error('Порт уже занят. Укажите другой порт.')));
    listener.listen({ port, host: '0.0.0.0', exclusive: true }, () => listener.close(resolve));
  });
}
async function saveSettings(settings) {
  return exclusive(async () => {
    const current = await readConfig();
    if (!settings || typeof settings !== 'object') throw new Error('Некорректные настройки.');
    const next = { ...current, port: Number(settings.port), backup_time: String(settings.backup_time || ''),
      backup_retention: Number(settings.backup_retention) };
    try { validateConfig(next); } catch (_) { throw new Error('Проверьте порт (1024–65535), время и количество копий (1–3650).'); }
    if (next.port !== current.port) await assertPortAvailable(next.port);
    await serviceCommand('stop');
    try {
      await writeConfig(next);
      await serviceCommand('start');
    } catch (error) {
      try { await writeConfig(current); await serviceCommand('start'); } catch (_) { /* Tell the user below. */ }
      throw new Error('Не удалось применить настройки. Предыдущие настройки восстановлены; проверьте состояние службы.');
    }
    return true;
  });
}

ipcMain.handle('server:status', (event) => { requireSender(event); return status(); });
ipcMain.handle('server:service', (event, action) => {
  requireSender(event);
  if (!['start', 'stop', 'restart'].includes(action)) throw new Error('Недопустимое действие.');
  return exclusive(async () => {
    if (action === 'stop' || action === 'restart') await serviceCommand('stop');
    if (action === 'start' || action === 'restart') await serviceCommand('start');
    return true;
  });
});
ipcMain.handle('server:save', (event, settings) => { requireSender(event); return saveSettings(settings); });
ipcMain.handle('server:backup', (event) => {
  requireSender(event);
  return exclusive(async () => {
    try {
      const { stdout } = await run(backendExe(), ['--backup-now'], { windowsHide: true, timeout: 120000, maxBuffer: 1024 * 1024 });
      return path.basename(stdout.trim());
    } catch (_) { throw new Error('Не удалось создать копию. Проверьте базу, права и свободное место.'); }
  });
});
ipcMain.handle('server:copy', async (event, kind, selected) => {
  requireSender(event);
  if (kind === 'key') clipboard.writeText((await readConfig()).access_key);
  else if (kind === 'address') {
    const config = await readConfig();
    const available = addresses(config.port);
    if (!available.length) available.push(`http://127.0.0.1:${config.port}`);
    if (!available.includes(selected)) throw new Error('Выберите адрес сервера из списка.');
    clipboard.writeText(selected);
  } else throw new Error('Недопустимое действие.');
  return true;
});
ipcMain.handle('server:open', async (event, kind) => {
  requireSender(event);
  if (kind === 'catalog') {
    const config = await readConfig();
    await shell.openExternal(`http://127.0.0.1:${config.port}/`);
  } else if (kind === 'backups' || kind === 'data' || kind === 'logs') {
    const target = kind === 'backups' ? backupDir() : kind === 'logs' ? path.join(dataDir(), 'logs') : dataDir();
    await fs.mkdir(target, { recursive: true });
    const error = await shell.openPath(target);
    if (error) throw new Error('Не удалось открыть папку.');
  } else throw new Error('Недопустимое действие.');
  return true;
});

if (hasLock) app.whenReady().then(async () => {
  // Data are restricted to administrators. Request elevation only when the
  // caller lacks access; keeping the executable asInvoker lets Chromium start
  // its sandboxed children even in elevated sessions.
  try { await fs.access(configPath()); }
  catch (error) {
    if (process.platform === 'win32' && ['EACCES', 'EPERM'].includes(error.code)) {
      app.releaseSingleInstanceLock();
      try { await run(serviceExe(), ['--open-manager-as-admin'], { windowsHide: true, timeout: 120000 }); }
      catch (_) { dialog.showErrorBox('Термо — сервер', 'Для управления сервером необходимы права администратора. Подтвердите запрос Windows и повторите запуск.'); }
      app.quit();
      return;
    }
  }
  Menu.setApplicationMenu(null);
  session.defaultSession.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  session.defaultSession.setPermissionCheckHandler(() => false);
  session.defaultSession.on('will-download', (event) => event.preventDefault());
  window = new BrowserWindow({ width: 1020, height: 830, minWidth: 760, minHeight: 600,
    title: 'Термо — сервер', backgroundColor: '#f5f8f6', autoHideMenuBar: true,
    icon: path.join(__dirname, '..', 'desktop', 'assets', 'icon.ico'),
    webPreferences: { preload: path.join(__dirname, 'preload.js'), nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true } });
  const expected = pathToFileURL(path.join(__dirname, 'index.html')).href;
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.webContents.on('will-navigate', (event, target) => { if (target !== expected) event.preventDefault(); });
  window.loadFile(path.join(__dirname, 'index.html'));
  if (process.argv.includes('--ci-smoke-test')) {
    const timeout = setTimeout(() => app.exit(1), 30000);
    window.webContents.once('did-fail-load', () => { clearTimeout(timeout); app.exit(1); });
    window.webContents.once('did-finish-load', async () => {
      try {
        const value = await window.webContents.executeJavaScript(`(async () => ({
          hasForm: !!document.querySelector('#settings-form'),
          state: await window.termoServer.status()
        }))()`);
        if (!value.hasForm || !value.state.config.access_key || value.state.serviceState !== 4) throw new Error('Server manager test failed');
        clearTimeout(timeout);
        app.exit(0);
      } catch (error) { console.error(error); clearTimeout(timeout); app.exit(1); }
    });
  }
});
app.on('window-all-closed', () => app.quit());

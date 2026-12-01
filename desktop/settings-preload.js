'use strict';
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('termoSettings', {
  get: () => ipcRenderer.invoke('settings:get'),
  connect: (url) => ipcRenderer.invoke('settings:connect', url),
});

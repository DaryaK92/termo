'use strict';
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('termoServer', {
  status: () => ipcRenderer.invoke('server:status'),
  service: (action) => ipcRenderer.invoke('server:service', action),
  save: (settings) => ipcRenderer.invoke('server:save', settings),
  backup: () => ipcRenderer.invoke('server:backup'),
  copy: (kind, value) => ipcRenderer.invoke('server:copy', kind, value),
  open: (kind) => ipcRenderer.invoke('server:open', kind),
});

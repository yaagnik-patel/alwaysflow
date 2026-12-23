const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('alwaysflowDesktop', {
  setMode: (mode, height) => ipcRenderer.invoke('pill:set-mode', { mode, height }),
  moveBy: (dx, dy) => ipcRenderer.send('pill:move-by', { dx, dy }),
  dragStart: () => ipcRenderer.send('pill:drag-start'),
  dragStep: () => ipcRenderer.send('pill:drag-step'),
  openDashboard: () => ipcRenderer.invoke('pill:open-dashboard'),
  openOnboarding: () => ipcRenderer.invoke('pill:open-onboarding'),
  finishOnboarding: () => ipcRenderer.invoke('pill:finish-onboarding'),
  quitApp: () => ipcRenderer.invoke('pill:quit'),
  focusWindow: () => ipcRenderer.invoke('pill:focus'),
  apiBase: 'http://127.0.0.1:8788',
  wsBase: 'ws://127.0.0.1:8788/ws',
});

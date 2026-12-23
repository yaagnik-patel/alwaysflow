const { app, BrowserWindow, ipcMain, screen } = require('electron');
const { spawn } = require('child_process');
const http = require('http');
const path = require('path');
const { pathToFileURL } = require('url');

const API_HOST = '127.0.0.1';
const API_PORT = 8788;
const PILL_WIDTH = 420;
const PILL_BASE_H = 62;
const ORB_SIZE = 168;

let pyProc = null;
let pillWin = null;
let dashWin = null;
let onboardWin = null;
let currentMode = 'pill';
let currentPillH = PILL_BASE_H;
let orbPos = null;
let pillPos = null;
let dragAnchor = null;

function httpJson(method, pathname, body) {
  return new Promise((resolve) => {
    const data = body ? JSON.stringify(body) : null;
    const req = http.request(
      {
        hostname: API_HOST,
        port: API_PORT,
        path: pathname,
        method,
        timeout: 1500,
        headers: data
          ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data) }
          : undefined,
      },
      (res) => {
        let out = '';
        res.on('data', (c) => (out += c));
        res.on('end', () => {
          try {
            resolve({ status: res.statusCode, data: JSON.parse(out) });
          } catch {
            resolve({ status: res.statusCode, data: null });
          }
        });
      }
    );
    req.on('error', () => resolve(null));
    req.on('timeout', () => {
      req.destroy();
      resolve(null);
    });
    if (data) req.write(data);
    req.end();
  });
}

async function ensureBackend() {
  const ok = await httpJson('GET', '/api/health');
  if (ok && ok.status === 200) return true;

  const repoRoot = path.resolve(__dirname, '..', '..');
  const pyExe = path.join(repoRoot, '.venv', 'Scripts', 'python.exe');
  const env = { ...process.env, PYTHONPATH: path.join(repoRoot, 'src') };
  pyProc = spawn(pyExe, ['-m', 'alwaysflow.cli', 'server', '--port', String(API_PORT), '--exclude-pid', String(process.pid)], {
    cwd: repoRoot,
    env,
    windowsHide: true,
    stdio: 'ignore',
  });

  const deadline = Date.now() + 9000;
  while (Date.now() < deadline) {
    const ping = await httpJson('GET', '/api/health');
    if (ping && ping.status === 200) return true;
    await new Promise((r) => setTimeout(r, 200));
  }
  return false;
}

function getNativeHwnd(win) {
  try {
    const buf = win.getNativeWindowHandle();
    if (!buf || buf.length < 4) return null;
    return buf.length >= 8 ? Number(buf.readBigUInt64LE(0)) : buf.readUInt32LE(0);
  } catch {
    return null;
  }
}

function reportBounds() {
  if (!pillWin || pillWin.isDestroyed()) return;
  const b = pillWin.getBounds();
  const scale = screen.getDisplayMatching(b).scaleFactor || 1;
  const rect = [
    Math.round(b.x * scale),
    Math.round(b.y * scale),
    Math.round((b.x + b.width) * scale),
    Math.round((b.y + b.height) * scale),
  ];
  httpJson('POST', '/api/ui-rect', { rect, hwnd: getNativeHwnd(pillWin), pid: process.pid });
}

function clampToWorkArea(x, y, w, h, mode = currentMode) {
  const disp = screen.getDisplayNearestPoint({ x: Math.round(x + w / 2), y: Math.round(y + h / 2) });
  const wa = disp.bounds || screen.getPrimaryDisplay().bounds;
  const padX = mode === 'orb' ? -30 : 0;
  const padTop = mode === 'orb' ? -32 : 0;
  const nx = Math.max(wa.x + padX, Math.min(wa.x + wa.width - w - padX, Math.round(x)));
  const ny = Math.max(wa.y + padTop, Math.min(wa.y + wa.height - h - (mode === 'orb' ? -24 : 4), Math.round(y)));
  return { x: nx, y: ny };
}

function uiUrl(view) {
  if (process.env.VITE_DEV_URL) {
    return `${process.env.VITE_DEV_URL}?view=${view}`;
  }
  const idx = path.join(__dirname, '..', 'dist', 'index.html');
  return `${pathToFileURL(idx).href}?view=${view}`;
}

function createPillWindow() {
  const wa = screen.getPrimaryDisplay().workArea;
  const x = wa.x + Math.round((wa.width - PILL_WIDTH) / 2);
  const y = wa.y + 10;
  pillPos = { x, y };
  orbPos = { x: wa.x + wa.width - ORB_SIZE - 12, y: wa.y + 6 };

  pillWin = new BrowserWindow({
    width: PILL_WIDTH,
    height: PILL_BASE_H,
    x,
    y,
    transparent: true,
    frame: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    hasShadow: false,
    backgroundColor: '#00000000',
    icon: path.join(__dirname, '..', 'public', 'alwaysflow.ico'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  pillWin.setAlwaysOnTop(true, 'screen-saver');
  pillWin.loadURL(uiUrl('pill'));
  pillWin.on('moved', reportBounds);
  pillWin.on('resized', reportBounds);
  pillWin.on('closed', () => {
    pillWin = null;
  });
  setTimeout(reportBounds, 600);
}

function openDashboardWindow() {
  if (dashWin && !dashWin.isDestroyed()) {
    dashWin.show();
    dashWin.focus();
    return;
  }
  dashWin = new BrowserWindow({
    width: 920,
    height: 670,
    title: 'AlwaysFlow · API, Pricing & Token Optimizer Dashboard',
    backgroundColor: '#0b1120',
    autoHideMenuBar: true,
    icon: path.join(__dirname, '..', 'public', 'alwaysflow.ico'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  dashWin.loadURL(uiUrl('dashboard'));
  dashWin.on('closed', () => {
    dashWin = null;
  });
}

function openOnboardingWindow() {
  if (onboardWin && !onboardWin.isDestroyed()) {
    onboardWin.show();
    onboardWin.focus();
    return;
  }
  onboardWin = new BrowserWindow({
    width: 720,
    height: 540,
    title: 'Welcome to AlwaysFlow · Setup',
    backgroundColor: '#090b12',
    autoHideMenuBar: true,
    resizable: false,
    icon: path.join(__dirname, '..', 'public', 'alwaysflow.ico'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  onboardWin.loadURL(uiUrl('onboarding'));
  onboardWin.on('closed', () => {
    onboardWin = null;
  });
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (pillWin) {
      pillWin.show();
      pillWin.focus();
    }
  });

  app.whenReady().then(async () => {
    await ensureBackend();
    createPillWindow();
    const st = await httpJson('GET', '/api/state');
    if (st && st.status === 200 && st.data && !st.data.onboarded) {
      openOnboardingWindow();
    }

    ipcMain.handle('pill:set-mode', (_evt, { mode, height }) => {
      if (!pillWin || pillWin.isDestroyed()) return;
      const b = pillWin.getBounds();
      if (mode === 'orb') {
        if (currentMode !== 'orb') {
          pillPos = { x: b.x, y: b.y };
        }
        currentMode = 'orb';
        const target = clampToWorkArea(orbPos.x, orbPos.y, ORB_SIZE, ORB_SIZE, 'orb');
        orbPos = target;
        pillWin.setMinimumSize(ORB_SIZE, ORB_SIZE);
        pillWin.setMaximumSize(ORB_SIZE, ORB_SIZE);
        pillWin.setBounds({ x: target.x, y: target.y, width: ORB_SIZE, height: ORB_SIZE });
      } else {
        const h = Math.max(PILL_BASE_H, Math.min(340, Math.round(height || PILL_BASE_H)));
        currentPillH = h;
        let basePos = pillPos || { x: b.x, y: b.y };
        if (currentMode === 'orb') {
          orbPos = { x: b.x, y: b.y };
          basePos = { x: b.x + ORB_SIZE - PILL_WIDTH, y: b.y + Math.round((ORB_SIZE - h) / 2) };
        }
        currentMode = mode || 'pill';
        const target = clampToWorkArea(basePos.x, basePos.y, PILL_WIDTH, h, 'pill');
        pillPos = target;
        pillWin.setMinimumSize(PILL_WIDTH, h);
        pillWin.setMaximumSize(PILL_WIDTH, h);
        pillWin.setBounds({ x: target.x, y: target.y, width: PILL_WIDTH, height: h });
        pillWin.show();
        pillWin.focus();
      }
      reportBounds();
    });

    ipcMain.on('pill:drag-start', () => {
      if (!pillWin || pillWin.isDestroyed()) return;
      const pt = screen.getCursorScreenPoint();
      const base = currentMode === 'orb' ? (orbPos || pillWin.getBounds()) : (pillPos || pillWin.getBounds());
      dragAnchor = { cx0: pt.x, cy0: pt.y, wx0: base.x, wy0: base.y };
    });

    ipcMain.on('pill:drag-step', () => {
      if (!pillWin || pillWin.isDestroyed() || !dragAnchor) return;
      const pt = screen.getCursorScreenPoint();
      const w = currentMode === 'orb' ? ORB_SIZE : PILL_WIDTH;
      const h = currentMode === 'orb' ? ORB_SIZE : currentPillH;
      const target = clampToWorkArea(
        dragAnchor.wx0 + (pt.x - dragAnchor.cx0),
        dragAnchor.wy0 + (pt.y - dragAnchor.cy0),
        w,
        h
      );
      pillWin.setMinimumSize(w, h);
      pillWin.setMaximumSize(w, h);
      pillWin.setBounds({ x: target.x, y: target.y, width: w, height: h });
      if (currentMode === 'orb') orbPos = target;
      else pillPos = target;
    });

    ipcMain.on('pill:move-by', (_evt, { dx, dy }) => {
      if (!pillWin || pillWin.isDestroyed()) return;
      const w = currentMode === 'orb' ? ORB_SIZE : PILL_WIDTH;
      const h = currentMode === 'orb' ? ORB_SIZE : currentPillH;
      const b = pillWin.getBounds();
      const target = clampToWorkArea(b.x + dx, b.y + dy, w, h);
      pillWin.setMinimumSize(w, h);
      pillWin.setMaximumSize(w, h);
      pillWin.setBounds({ x: target.x, y: target.y, width: w, height: h });
      if (currentMode === 'orb') orbPos = target;
      else pillPos = target;
    });

    ipcMain.handle('pill:open-dashboard', () => {
      openDashboardWindow();
    });

    ipcMain.handle('pill:open-onboarding', () => {
      openOnboardingWindow();
    });

    ipcMain.handle('pill:finish-onboarding', () => {
      if (onboardWin && !onboardWin.isDestroyed()) {
        onboardWin.close();
      }
      if (pillWin && !pillWin.isDestroyed()) {
        pillWin.show();
        pillWin.focus();
      }
    });

    ipcMain.handle('pill:focus', () => {
      if (pillWin && !pillWin.isDestroyed()) {
        pillWin.show();
        pillWin.focus();
      }
    });

    ipcMain.handle('pill:quit', () => {
      app.quit();
    });
  });

  app.on('will-quit', () => {
    if (pyProc && !pyProc.killed) {
      try {
        pyProc.kill();
      } catch {}
    }
  });

  app.on('window-all-closed', () => {
    app.quit();
  });
}

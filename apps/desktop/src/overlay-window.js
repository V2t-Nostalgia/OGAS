"use strict";
const { t } = require("./localization");
const { sameAppDocument } = require("./navigation");

// The in-game overlay: a frameless, transparent, always-on-top window holding a
// small status beacon that expands into a compact panel. It is click-through
// except while the renderer reports the pointer over beacon or panel.

const { DEFAULT_OVERLAY } = require("./preferences-store");

const BEACON = Object.freeze({ width: 56, height: 56 });
const PANEL = Object.freeze({ width: 380, height: 520 });
const MARGIN = 16;

function clamp(value, minimum, maximum) {
  return Math.min(Math.max(value, minimum), Math.max(minimum, maximum));
}

// Collapsed beacon bounds: the persisted position, else the configured corner.
function beaconBounds(overlay, workArea) {
  const { width, height } = BEACON;
  if (overlay.position) {
    return {
      x: clamp(overlay.position.x, workArea.x, workArea.x + workArea.width - width),
      y: clamp(overlay.position.y, workArea.y, workArea.y + workArea.height - height),
      width,
      height,
    };
  }
  const right = overlay.corner.endsWith("right");
  const bottom = overlay.corner.startsWith("bottom");
  return {
    x: right ? workArea.x + workArea.width - width - MARGIN : workArea.x + MARGIN,
    y: bottom ? workArea.y + workArea.height - height - MARGIN : workArea.y + MARGIN,
    width,
    height,
  };
}

// Expanded panel bounds: grow from the beacon toward the screen interior so the
// beacon stays where the player put it.
function panelBounds(beacon, workArea) {
  const { width, height } = PANEL;
  const growLeft = beacon.x + beacon.width / 2 > workArea.x + workArea.width / 2;
  const growUp = beacon.y + beacon.height / 2 > workArea.y + workArea.height / 2;
  const x = growLeft ? beacon.x + beacon.width - width : beacon.x;
  const y = growUp ? beacon.y + beacon.height - height : beacon.y;
  return {
    x: clamp(x, workArea.x, workArea.x + workArea.width - width),
    y: clamp(y, workArea.y, workArea.y + workArea.height - height),
    width,
    height,
  };
}

class OverlayController {
  constructor({ BrowserWindow, screen, globalShortcut, preferences, preload, url, onState }) {
    this.BrowserWindow = BrowserWindow;
    this.screen = screen;
    this.globalShortcut = globalShortcut;
    this.preferences = preferences;
    this.preload = preload;
    this.url = url;
    this.onState = onState || (() => {});
    this.window = null;
    this.expanded = false;
    this.interactive = false;
    this.hotkey = null;
    this.hotkeyRegistered = false;
    this.beacon = null;
  }

  settings() {
    return this.preferences.overlay();
  }

  workArea() {
    const position = this.beacon || this.settings().position;
    const display = position ? this.screen.getDisplayNearestPoint({ x: position.x, y: position.y }) : this.screen.getPrimaryDisplay();
    return display.workArea;
  }

  state() {
    const overlay = this.settings();
    return {
      ...overlay,
      expanded: this.expanded,
      interactive: this.interactive,
      hotkeyRegistered: this.hotkeyRegistered,
      bounds: this.window && !this.window.isDestroyed() ? this.window.getBounds() : null,
    };
  }

  publish() {
    const state = this.state();
    this.onState(state);
    return state;
  }

  apply() {
    const overlay = this.settings();
    this.registerHotkey(overlay.enabled ? overlay.hotkey : null);
    if (!overlay.enabled) {
      this.destroy();
      return this.publish();
    }
    if (!this.window || this.window.isDestroyed()) this.create();
    this.beacon = beaconBounds(overlay, this.workArea());
    this.layout();
    return this.publish();
  }

  create() {
    this.window = new this.BrowserWindow({
      ...BEACON,
      show: false,
      frame: false,
      transparent: true,
      resizable: false,
      movable: false,
      minimizable: false,
      maximizable: false,
      fullscreenable: false,
      skipTaskbar: true,
      hasShadow: false,
      alwaysOnTop: true,
      focusable: false,
      backgroundColor: "#00000000",
      title: t("ovl.title"),
      webPreferences: {
        preload: this.preload,
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        webSecurity: true,
        spellcheck: false,
        backgroundThrottling: true,
      },
    });
    this.window.setAlwaysOnTop(true, "screen-saver");
    this.window.setVisibleOnAllWorkspaces?.(true, { visibleOnFullScreen: true });
    this.window.setIgnoreMouseEvents(true, { forward: true });
    this.window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    this.window.webContents.on("will-navigate", (event, url) => {
      if (!sameAppDocument(url, this.window.webContents.getURL())) event.preventDefault();
    });
    this.window.on("closed", () => {
      this.window = null;
    });
    this.window.loadURL(this.url);
  }

  layout() {
    if (!this.window || this.window.isDestroyed()) return;
    const overlay = this.settings();
    const bounds = this.expanded ? panelBounds(this.beacon, this.workArea()) : this.beacon;
    this.window.setBounds(bounds);
    this.window.setFocusable(this.expanded);
    if (this.expanded) {
      this.window.showInactive();
      this.window.focus();
    } else if (overlay.beaconHidden) {
      this.window.hide();
    } else {
      this.window.showInactive();
    }
  }

  registerHotkey(accelerator) {
    if (this.hotkey === accelerator && (this.hotkeyRegistered || !accelerator)) return;
    if (this.hotkey) this.globalShortcut.unregister(this.hotkey);
    this.hotkey = accelerator;
    this.hotkeyRegistered = false;
    if (!accelerator) return;
    try {
      this.hotkeyRegistered = this.globalShortcut.register(accelerator, () => this.toggle());
    } catch {
      this.hotkeyRegistered = false;
    }
  }

  configure(patch) {
    const allowed = {};
    for (const key of ["enabled", "hotkey", "corner", "beaconHidden"]) {
      if (patch && Object.hasOwn(patch, key)) allowed[key] = patch[key];
    }
    // A new corner discards the dragged position so the beacon moves there.
    if (Object.hasOwn(allowed, "corner")) allowed.position = null;
    this.preferences.set({ overlay: allowed });
    return this.apply();
  }

  setExpanded(expanded) {
    if (!this.settings().enabled) return this.publish();
    if (!this.window || this.window.isDestroyed()) this.apply();
    this.expanded = Boolean(expanded);
    if (!this.expanded) this.setInteractive(false);
    this.layout();
    return this.publish();
  }

  toggle() {
    return this.setExpanded(!this.expanded);
  }

  setInteractive(interactive) {
    this.interactive = Boolean(interactive);
    if (this.window && !this.window.isDestroyed()) {
      this.window.setIgnoreMouseEvents(!this.interactive, { forward: true });
    }
    return this.state();
  }

  dragBy(dx, dy) {
    if (!this.window || this.window.isDestroyed() || this.expanded) return this.state();
    const area = this.workArea();
    this.beacon = {
      ...this.beacon,
      x: clamp(Math.round(this.beacon.x + Number(dx || 0)), area.x, area.x + area.width - BEACON.width),
      y: clamp(Math.round(this.beacon.y + Number(dy || 0)), area.y, area.y + area.height - BEACON.height),
    };
    this.window.setBounds(this.beacon);
    return this.state();
  }

  endDrag() {
    if (this.beacon) this.preferences.set({ overlay: { position: { x: this.beacon.x, y: this.beacon.y } } });
    return this.publish();
  }

  destroy() {
    if (this.window && !this.window.isDestroyed()) this.window.destroy();
    this.window = null;
    this.expanded = false;
    this.interactive = false;
  }

  dispose() {
    this.registerHotkey(null);
    this.destroy();
  }
}

module.exports = { BEACON, DEFAULT_OVERLAY, MARGIN, OverlayController, PANEL, beaconBounds, panelBounds };

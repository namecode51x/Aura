import { app, BrowserWindow, desktopCapturer, dialog, globalShortcut, ipcMain, Menu, nativeImage, Notification, powerMonitor, safeStorage, screen, session, shell, Tray } from 'electron';
import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { createHash, randomBytes, randomInt, scryptSync, timingSafeEqual } from 'node:crypto';
import { access, mkdir, readFile, rename, unlink, writeFile } from 'node:fs/promises';
import { createServer, type Server } from 'node:http';
import { constants } from 'node:fs';
import { join, resolve } from 'node:path';
import * as si from 'systeminformation';
import { TICKTICK_REDIRECT_URI } from '../shared';
import type { Alarm, AlarmDraft, ApiKeyStatus, AuraSection, AutomationPreview, AutomationRoutineDraft, AutomationSnapshot, DesktopPreferences, DesktopState, HydrationSnapshot, IntegrationCheck, IntegrationService, IntegrationStatus, IntegrationStatuses, IntegrationTask, IntegrationTaskSnapshot, LaunchApp, LaunchpadSnapshot, LocationEvent, LocationState, LlmProvider, ManualLocation, MediaControlAction, MediaState, MicrophoneDevice, MicrophoneStatus, PresenceState, StreamerPlatform, StreamerWatcher, StreamingCredentialStatus, StreamingPlatform, SystemMetrics, TickTickList, TasksHudPayload, TasksHudRead, UpdateState, VoiceCallState, VoiceIdentityStatus, WeatherState } from '../shared';
import { isHidePanelCommand, isPanelOpenCommand } from './voice-command';

interface UserSettings extends DesktopPreferences {
  launchAtLogin: boolean;
  microphoneMuted: boolean;
  streamerWatchers: StreamerWatcher[];
}

interface WakeMessage {
  type: 'ready' | 'command' | 'error' | 'audio-level' | 'partial' | 'speaker-model' | 'voice-sample' | 'voice-verification';
  message?: string;
  text?: string;
  level?: number;
  frames?: number;
  embedding?: unknown;
  available?: boolean;
}

interface VoiceProfile {
  version: 1;
  template: number[];
  threshold: number;
  sampleCount: 5;
}

interface AuraAccessCredential {
  version: 1;
  salt: string;
  hash: string;
  locked: boolean;
}

const defaultSettings: UserSettings = {
  launchAtLogin: false,
  microphoneMuted: false,
  assistantName: 'Aura',
  wakeWord: 'Aura',
  voiceInputMode: 'wake_word',
  personality: 'casual',
  systemPrompt: '',
  voiceEngine: 'edge',
  voiceId: 'es-ES-ElviraNeural',
  speechLanguage: 'es',
  speechRate: 1,
  speechVolume: 1,
  speakingOverlayEnabled: true,
  microphoneDevice: '',
  accentColor: '#54d9ff',
  animationIntensity: 70,
  animationStyle: 'hologram',
  lowPowerMode: false,
  wakeHotkey: 'CommandOrControl+Alt+J',
  closeToTray: true,
  mediaWidgetPlacement: 'taskbar',
  reminderNotifier: 'existing',
  manualLocation: null,
  modules: { map: true, weather: true, system: true },
  aiProvider: 'groq',
  groqModel: 'openai/gpt-oss-120b',
  openrouterModel: 'meta-llama/llama-3.3-70b-instruct',
  localModelUrl: 'http://127.0.0.1:1234/v1',
  localModel: 'local-model',
  streamerWatchers: [],
};
const PUSH_TO_TALK_SHORTCUT = 'CommandOrControl+Alt+K';
const allowedHotkeys = new Set([
  'CommandOrControl+Alt+J',
  'CommandOrControl+Alt+K',
  'CommandOrControl+Shift+Space',
]);
const llmProviders: LlmProvider[] = ['groq', 'openrouter'];
const integrationServices: IntegrationService[] = [
  'notion', 'ticktick', 'gmail', 'google_calendar', 'microsoft_calendar',
  'github',
];
const emptyIntegrationStatuses: IntegrationStatuses = {
  notion: { connected: false, configured: false },
  ticktick: { connected: false, configured: false },
  gmail: { connected: false, configured: false },
  google_calendar: { connected: false, configured: false },
  microsoft_calendar: { connected: false, configured: false },
  github: { connected: false, configured: false },
};
const emptyStreamingCredentialStatus: StreamingCredentialStatus = {
  twitch: false,
  kick: false,
};
const pendingIntegrationRequests = new Map<string, {
  resolve: (status: IntegrationStatus) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
const pendingIntegrationChecks = new Map<string, {
  resolve: (check: IntegrationCheck) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
const pendingIntegrationTaskRequests = new Map<string, {
  resolve: (snapshot: import('../shared').IntegrationTaskSnapshot) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
const queuedIntegrationTaskRequests: Array<{
  requestId: string;
  action: 'snapshot' | 'sync' | 'complete' | 'ticktick-lists' | 'ticktick-select';
  taskId?: number;
  listId?: string;
}> = [];
const pendingHydrationRequests = new Map<string, {
  resolve: (snapshot: HydrationSnapshot) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
const pendingAlarmRequests = new Map<string, {
  resolve: (alarms: Alarm[]) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
interface AutomationResponse {
  snapshot?: AutomationSnapshot;
  preview?: AutomationPreview;
}
const pendingAutomationRequests = new Map<string, {
  resolve: (response: AutomationResponse) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
const pendingStreamingCredentialRequests = new Map<string, {
  resolve: (status: StreamingCredentialStatus) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
interface LaunchpadResponse {
  apps?: LaunchApp[];
  openAppsFull?: boolean;
}
const pendingLaunchpadRequests = new Map<string, {
  resolve: (response: LaunchpadResponse) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
const auraSections = new Set<AuraSection>([
  'inicio', 'chat', 'lanzadera', 'tareas', 'automatizaciones', 'pantalla',
  'mapa', 'clima', 'sistema', 'configuracion', 'personalizacion',
]);
const presenceStates = new Set<PresenceState>([
  'ACTIVA', 'ATENTA', 'DESCANSO', 'AUSENTE-TRABAJANDO', 'disabled',
]);
let presenceState: PresenceState | null = null;

let mainWindow: BrowserWindow | null = null;
let quickBarWindow: BrowserWindow | null = null;
let commandPaletteWindow: BrowserWindow | null = null;
let mediaWidgetWindow: BrowserWindow | null = null;
let speakingOverlayWindow: BrowserWindow | null = null;
let mediaWidgetReady = false;
let mediaWidgetPendingShow = false;
let speakingOverlayReady = false;
let speakingOverlayPendingShow = false;
let tasksHudWindow: BrowserWindow | null = null;
let tasksHudReady = false;
let tasksHudPayload: TasksHudPayload | null = null;
let tasksHudPendingShow = false;
let tasksHudSpeaking = false;
let tray: Tray | null = null;
let wakeWorker: ChildProcessWithoutNullStreams | null = null;
let conversationWorker: ChildProcessWithoutNullStreams | null = null;
let locationWorker: ChildProcessWithoutNullStreams | null = null;
let mediaWorker: ChildProcessWithoutNullStreams | null = null;
let settings = { ...defaultSettings };
let voiceProfile: VoiceProfile | null = null;
let accessCredential: AuraAccessCredential | null = null;
let accessLocked = false;
let voiceSessionVerified = false;
let userWelcomedThisLaunch = false;
let panelWelcomedThisLaunch = false;
let passwordFailures = 0;
let passwordCooldownUntil = 0;
let voiceModelAvailable = false;
let voiceEnrollmentSamples: number[][] = [];
let voiceEnrollmentTimer: NodeJS.Timeout | null = null;
let voiceChallengeTimer: NodeJS.Timeout | null = null;
let voiceChallengePromptWatchdog: NodeJS.Timeout | null = null;
let voiceChallengeWords: string[] = [];
let voiceChallengeAttempts = 0;
let voiceChallengePromptPending = false;
let voiceIdentityStatus: VoiceIdentityStatus = {
  state: 'not-enrolled',
  samplesCollected: 0,
  message: 'Aún no has registrado tu voz.',
  passwordConfigured: false,
};
let encryptedApiKeys: Partial<Record<LlmProvider, string>> = {};
let apiKeys: Partial<Record<LlmProvider, string>> = {};
const deletedApiKeys = new Set<LlmProvider>();
let microphone: MicrophoneStatus = 'starting';
let microphoneDevicesQuery: Promise<MicrophoneDevice[]> | null = null;
let statusMessage = 'Iniciando servicios locales…';
let quitting = false;
let startupHidden = process.argv.includes('--hidden');
let mainWindowReady = false;
let pendingWindowOpen: 'window' | 'control-panel' | null = null;
let pendingSection: AuraSection | null = null;
let stdoutBuffer = '';
let conversationStdoutBuffer = '';
let locationStdoutBuffer = '';
let mediaStdoutBuffer = '';
let conversationReady = false;
let conversationRestartTimer: NodeJS.Timeout | null = null;
let conversationResponseTimer: NodeJS.Timeout | null = null;
let voiceCallState: VoiceCallState = 'inactive';
let locationTrackingRequested = false;
let currentLocation: LocationState = { status: 'starting' };
let reverseGeocodeKey = '';
let weatherEnabled = false;
let systemMetricsEnabled = false;
let weatherTimer: NodeJS.Timeout | null = null;
let systemMetricsTimer: NodeJS.Timeout | null = null;
let panelHideTimer: NodeJS.Timeout | null = null;
let speakingOverlayHideTimer: NodeJS.Timeout | null = null;
let updateState: UpdateState = { status: 'idle', currentVersion: app.getVersion() };
let weatherRequestKey = '';
let weatherRequestInProgress = false;
let systemMetricsRequestInProgress = false;
let lastWeather: WeatherState | null = null;
let mediaState: MediaState = { status: 'idle' };
let mediaCommandId = 0;
let integrationStatuses: IntegrationStatuses = {
  notion: { ...emptyIntegrationStatuses.notion },
  ticktick: { ...emptyIntegrationStatuses.ticktick },
  gmail: { ...emptyIntegrationStatuses.gmail },
  google_calendar: { ...emptyIntegrationStatuses.google_calendar },
  microsoft_calendar: { ...emptyIntegrationStatuses.microsoft_calendar },
  github: { ...emptyIntegrationStatuses.github },
};
let streamingCredentials: StreamingCredentialStatus = {
  ...emptyStreamingCredentialStatus,
};
let tickTickOAuthServer: Server | null = null;
let cancelTickTickOAuth: (() => void) | null = null;
let googleOAuthServer: Server | null = null;
let cancelGoogleOAuth: (() => void) | null = null;
let microsoftOAuthServer: Server | null = null;
let cancelMicrosoftOAuth: (() => void) | null = null;
const pendingMediaCommands = new Map<number, {
  resolve: (success: boolean) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}>();
const pendingConversationMessages: Array<{ text: string; voice: boolean }> = [];
const pendingVoiceNotices: string[] = [];
let locationPermissionNoticeSent = false;
const weatherRefreshInterval = 10 * 60 * 1000;
const manualLocationMinimumAccuracy = 5_000;
const defaultSystemMetricsRefreshInterval = 15_000;
let systemMetricsRefreshInterval = defaultSystemMetricsRefreshInterval;
const voiceEnrollmentSampleCount = 5;
const voiceChallengeTimeoutMs = 10_000;
const speakerVectorSize = 128;
const minimumSpeakerFrames = 300;
const maxVoiceMatchDistance = 0.55;
const voiceChallengeWordPool = [
  'luna', 'faro', 'nube', 'verde', 'cobre', 'bosque', 'claro', 'pino',
  'norte', 'calma', 'rio', 'brisa', 'campo', 'estrella', 'puerto', 'viento',
];

const locationWatcherScript = `
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Device
$watcher = New-Object System.Device.Location.GeoCoordinateWatcher
$lastStatus = ''
$lastLatitude = [double]::NaN
$lastLongitude = [double]::NaN
$retryAt = [DateTime]::MinValue
function Send-LocationEvent($type, $location) {
  $json = @{ type = $type; location = $location } | ConvertTo-Json -Compress -Depth 4
  [Console]::Out.WriteLine($json)
  [Console]::Out.Flush()
}
try {
  $watcher.Start()
  while ($true) {
    $status = $watcher.Status.ToString()
    if ($status -eq 'Ready' -and !$watcher.Position.Location.IsUnknown) {
      $position = $watcher.Position.Location
      $latitude = [double]$position.Latitude
      $longitude = [double]$position.Longitude
      if ($status -ne $lastStatus -or
          [Math]::Abs($latitude - $lastLatitude) -gt 0.00005 -or
          [Math]::Abs($longitude - $lastLongitude) -gt 0.00005) {
        Send-LocationEvent 'position' @{
          status = 'ready'
          latitude = $latitude
          longitude = $longitude
          accuracy = [double]$position.HorizontalAccuracy
        }
        $lastLatitude = $latitude
        $lastLongitude = $longitude
      }
      $lastStatus = $status
    } else {
      $mappedStatus = if ($status -eq 'Disabled') { 'permission-denied' } else { 'searching' }
      if ($mappedStatus -ne $lastStatus) {
        $message = if ($mappedStatus -eq 'permission-denied') {
          'Activa los servicios de ubicación de Windows para ver el mapa.'
        } else {
          'Esperando una ubicación disponible de Windows…'
        }
        Send-LocationEvent 'state' @{ status = $mappedStatus; message = $message }
        $lastStatus = $mappedStatus
      }
      if ((Get-Date) -ge $retryAt) {
        $watcher.Stop()
        $watcher.TryStart($false, [TimeSpan]::FromSeconds(5)) | Out-Null
        $retryAt = (Get-Date).AddSeconds(10)
      }
    }
    Start-Sleep -Milliseconds 1000
  }
} catch {
  Send-LocationEvent 'state' @{ status = 'unavailable'; message = 'Windows no pudo consultar la ubicación de este equipo.' }
  exit 2
} finally {
  $watcher.Stop()
}
`;

function currentState(): DesktopState {
  return {
    microphone,
    launchAtLogin: settings.launchAtLogin,
    wakeWordEnabled: !settings.microphoneMuted,
    message: statusMessage,
  };
}

function broadcastState(): void {
  const state = currentState();
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('aura:state', state);
  updateTray();
}

function setStatus(next: MicrophoneStatus, message: string): void {
  microphone = next;
  statusMessage = message;
  broadcastState();
}

function publishVoiceIdentityStatus(next: Omit<VoiceIdentityStatus, 'passwordConfigured'>): void {
  voiceIdentityStatus = {
    ...next,
    state: accessLocked ? 'locked' : next.state,
    passwordConfigured: Boolean(accessCredential),
  };
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('aura:voice-identity-status', next);
  }
}

function clearVoiceIdentityOperations(): void {
  if (voiceChallengeTimer !== null) clearTimeout(voiceChallengeTimer);
  if (voiceEnrollmentTimer !== null) clearTimeout(voiceEnrollmentTimer);
  voiceChallengeTimer = null;
  voiceEnrollmentTimer = null;
  voiceChallengeWords = [];
  voiceChallengeAttempts = 0;
  voiceEnrollmentSamples = [];
}

function normalizeSpeakerVector(value: unknown, frames: unknown): number[] | null {
  if (typeof frames !== 'number' || !Number.isInteger(frames) || frames < minimumSpeakerFrames
    || !Array.isArray(value) || value.length !== speakerVectorSize
    || value.some((component) => typeof component !== 'number' || !Number.isFinite(component))) {
    return null;
  }
  const magnitude = Math.sqrt(value.reduce((sum: number, component) => sum + component * component, 0));
  if (!Number.isFinite(magnitude) || magnitude <= 1e-8) return null;
  return value.map((component) => component / magnitude);
}

function voiceCosineDistance(left: number[], right: number[]): number {
  const similarity = left.reduce((sum, component, index) => sum + component * right[index], 0);
  return 1 - Math.max(-1, Math.min(1, similarity));
}

function makeVoiceProfile(samples: number[][]): VoiceProfile {
  if (samples.length !== voiceEnrollmentSampleCount) {
    throw new Error(`Se necesitan ${voiceEnrollmentSampleCount} muestras para guardar tu voz.`);
  }
  const average = Array.from({ length: speakerVectorSize }, (_, index) => (
    samples.reduce((sum, sample) => sum + sample[index], 0)
  ));
  const magnitude = Math.sqrt(average.reduce((sum, component) => sum + component * component, 0));
  if (!Number.isFinite(magnitude) || magnitude <= 1e-8) {
    throw new Error('Las muestras no permiten crear un perfil de voz válido.');
  }
  const template = average.map((component) => component / magnitude);
  const maxEnrollmentDistance = Math.max(...samples.map((sample) => voiceCosineDistance(sample, template)));
  if (maxEnrollmentDistance > 0.42) {
    throw new Error('Las muestras son demasiado diferentes. Registra tu voz de nuevo en un lugar silencioso.');
  }
  return {
    version: 1,
    template,
    threshold: Math.min(maxVoiceMatchDistance, maxEnrollmentDistance + 0.12),
    sampleCount: voiceEnrollmentSampleCount,
  };
}

function validateVoiceProfile(value: unknown): VoiceProfile {
  if (!isRecord(value) || value.version !== 1 || value.sampleCount !== voiceEnrollmentSampleCount) {
    throw new Error('El perfil de voz guardado tiene un formato no válido.');
  }
  const template = normalizeSpeakerVector(value.template, minimumSpeakerFrames);
  if (template === null || typeof value.threshold !== 'number' || !Number.isFinite(value.threshold)
    || value.threshold < 0 || value.threshold > maxVoiceMatchDistance) {
    throw new Error('El perfil de voz guardado está incompleto o dañado.');
  }
  return {
    version: 1,
    template,
    threshold: value.threshold,
    sampleCount: voiceEnrollmentSampleCount,
  };
}

function voiceProfileMatches(embedding: unknown, frames: unknown): boolean {
  if (!voiceProfile) return false;
  const candidate = normalizeSpeakerVector(embedding, frames);
  return candidate !== null
    && voiceCosineDistance(voiceProfile.template, candidate) <= voiceProfile.threshold;
}

function iconPath(): string {
  if (app.isPackaged) return join(process.resourcesPath, 'aura.ico');
  return resolve(app.getAppPath(), '..', 'assets', 'logo.ico');
}

function isTrustedRendererUrl(rawUrl: string, devUrl?: string): boolean {
  try {
    const url = new URL(rawUrl);
    if (app.isPackaged) return url.protocol === 'file:';
    if (!devUrl) return url.protocol === 'file:';
    const trusted = new URL(devUrl);
    return url.origin === trusted.origin;
  } catch {
    return false;
  }
}

function hardenWebContents(contents: Electron.WebContents, devUrl?: string): void {
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
  const denyNavigation = (event: Electron.Event, url: string): void => {
    if (!isTrustedRendererUrl(url, devUrl)) event.preventDefault();
  };
  contents.on('will-navigate', denyNavigation);
  contents.on('will-redirect', denyNavigation);
  contents.on('will-attach-webview', (event) => event.preventDefault());
}

function installElectronSecurityPolicy(): void {
  const devUrl = process.env.ELECTRON_RENDERER_URL;
  const trustedConnect = devUrl ? `connect-src 'self' ${new URL(devUrl).origin} ws://127.0.0.1:* ws://localhost:*` : "connect-src 'self'";
  const contentSecurityPolicy = [
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    trustedConnect,
    "object-src 'none'",
    "base-uri 'none'",
    "frame-ancestors 'none'",
  ].join('; ');

  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    if (isTrustedRendererUrl(details.url, devUrl)) {
      callback({ responseHeaders: {
        ...details.responseHeaders,
        'Content-Security-Policy': [contentSecurityPolicy],
        'X-Content-Type-Options': ['nosniff'],
        'Referrer-Policy': ['no-referrer'],
      } });
      return;
    }
    callback({ responseHeaders: details.responseHeaders });
  });
  session.defaultSession.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
  session.defaultSession.setPermissionCheckHandler(() => false);
}

function makeTrayMenu(): Electron.Menu {
  const items: Electron.MenuItemConstructorOptions[] = [
    { label: 'Abrir panel', click: showWindow, type: 'normal' },
    {
      label: mediaWidgetWindow?.isVisible() ? 'Ocultar widget de música' : 'Abrir widget de música',
      click: toggleMediaWidget,
    },
    {
      label: settings.microphoneMuted ? 'Activar micrófono' : 'Silenciar micrófono',
      click: () => void setMicrophoneMuted(!settings.microphoneMuted),
    },
    { label: 'Configuración', click: showWindow     },
    { label: 'Actualizaciones manuales · ver Configuración', enabled: false },
    { type: 'separator' },
    { label: 'Salir de Aura', click: quitApplication },
  ];
  return Menu.buildFromTemplate(items);
}

function updateTray(): void {
  if (!tray || tray.isDestroyed()) return;
  const listening = microphone === 'listening';
  tray.setToolTip(
    listening
      ? 'Aura · Micrófono activo · «Aura»'
      : `Aura · ${statusMessage}`,
  );
  tray.setContextMenu(makeTrayMenu());
}

function isMediaWindowSender(sender: Electron.WebContents): boolean {
  const window = BrowserWindow.fromWebContents(sender);
  return window === mainWindow || window === mediaWidgetWindow;
}

function publishUpdateState(next: UpdateState): UpdateState {
  updateState = next;
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('aura:update-state', updateState);
  updateTray();
  return updateState;
}

function checkForUpdates(): UpdateState {
  return publishUpdateState({
    status: 'unsupported',
    currentVersion: app.getVersion(),
    message: 'Esta copia usa un repositorio privado y no puede descargar actualizaciones de forma segura. Descarga AuraSetup.exe desde la release privada e instálalo manualmente; tus datos locales se conservan.',
  });
}

function installUpdate(): void {
  throw new Error('Las actualizaciones de Aura se instalan manualmente con AuraSetup.exe.');
}

function initializeUpdateState(): void {
  updateState = {
    status: 'unsupported',
    currentVersion: app.getVersion(),
    message: 'Esta copia usa un repositorio privado y no puede descargar actualizaciones de forma segura. Descarga AuraSetup.exe desde la release privada e instálalo manualmente; tus datos locales se conservan.',
  };
}

function animatePanel(animation: 'enter' | 'exit'): void {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents.send('aura:panel-animation', animation);
}

function focusMainWindow(window: BrowserWindow): void {
  if (window.isDestroyed()) return;
  if (window.isMinimized()) window.restore();
  if (!window.isVisible()) window.show();
  window.moveTop();
  window.focus();
}

function revealWindow(mode: 'window' | 'control-panel' = 'window'): void {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const window = mainWindow;
  if (panelHideTimer) {
    clearTimeout(panelHideTimer);
    panelHideTimer = null;
  }
  if (!mainWindowReady) {
    pendingWindowOpen = mode;
    return;
  }
  pendingWindowOpen = null;
  focusMainWindow(window);
  animatePanel('enter');
}

function showWindow(): void {
  revealWindow('window');
}

function navigateToSection(section: AuraSection): void {
  if (section === 'mapa' && !settings.modules.map) {
    settings = { ...settings, modules: { ...settings.modules, map: true } };
    broadcastPreferences();
    void saveSettings().catch((error: unknown) => {
      console.error('No se pudo guardar el módulo Mapa en la configuración:', error);
    });
  }
  revealWindow('window');
  if (mainWindow && !mainWindow.isDestroyed() && mainWindowReady) {
    pendingSection = null;
    mainWindow.webContents.send('aura:navigate-section', section);
    return;
  }
  pendingSection = section;
}

function showControlPanel(): void {
  revealWindow('control-panel');
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (!mainWindowReady) return;
  if (!mainWindow.isFullScreen()) mainWindow.setFullScreen(true);
  focusMainWindow(mainWindow);
  mainWindow.webContents.send('aura:control-panel-open');
  if (voiceSessionVerified && !panelWelcomedThisLaunch) {
    panelWelcomedThisLaunch = true;
    speakVoicePrompt('Panel de control activo, señor Justin.');
  }
}

function hideWindow(): void {
  if (!mainWindow || mainWindow.isDestroyed() || !mainWindow.isVisible() || panelHideTimer) return;
  animatePanel('exit');
  panelHideTimer = setTimeout(() => {
    panelHideTimer = null;
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.hide();
  }, 260);
}

function showQuickBar(): void {
  if (!quickBarWindow || quickBarWindow.isDestroyed()) return;
  if (quickBarWindow.isVisible()) {
    requestQuickBarClose();
    return;
  }
  const cursor = screen.getCursorScreenPoint();
  const display = screen.getDisplayNearestPoint(cursor);
  const bounds = quickBarWindow.getBounds();
  const cardHeight = 46;
  const shadowMargin = 26;
  const x = Math.round(display.workArea.x + (display.workArea.width - bounds.width) / 2);
  const y = Math.round(display.workArea.y + display.workArea.height / 6 - cardHeight / 2 - shadowMargin);
  quickBarWindow.setPosition(x, y);
  quickBarWindow.show();
  quickBarWindow.focus();
  quickBarWindow.webContents.focus();
  const window = quickBarWindow;
  const focusRetry = setTimeout(() => {
    if (quickBarWindow === window && !window.isDestroyed()
      && window.isVisible() && !window.isFocused()) {
      window.focus();
      window.webContents.focus();
    }
  }, 120);
  focusRetry.unref();
  quickBarWindow.webContents.send('aura:quickbar-opened');
}

function requestQuickBarClose(): void {
  const window = quickBarWindow;
  if (!window || window.isDestroyed() || !window.isVisible()) return;
  window.webContents.send('aura:quickbar-close-requested');
  const timeout = setTimeout(() => {
    if (quickBarWindow === window && !window.isDestroyed() && window.isVisible()) window.hide();
  }, 240);
  timeout.unref();
}

function normalizeMediaCommand(command: string): string {
  return command.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
}

function isMediaWidgetCommand(command: string): boolean {
  const normalized = normalizeMediaCommand(command);
  return /\bwidget\b/.test(normalized)
    && /\b(abr(e|ir)|muestra|mostrar|pon|coloca|colocar|saca|cierra|cerrar|oculta|ocultar|minimiza)\b/.test(normalized);
}

function handleMediaWidgetCommand(command: string): boolean {
  if (!isMediaWidgetCommand(command)) return false;
  const normalized = normalizeMediaCommand(command);
  if (/\b(cierra|cerrar|oculta|ocultar|minimiza)\b/.test(normalized)) {
    hideMediaWidget();
    return true;
  }
  const placement = /\b(barra|tareas|windows)\b/.test(normalized)
    ? 'taskbar'
    : /\bescritorio\b/.test(normalized)
      ? 'desktop'
      : settings.mediaWidgetPlacement;
  showMediaWidget(placement);
  if (placement !== settings.mediaWidgetPlacement) {
    void setMediaWidgetPlacement(placement).catch((error: unknown) => {
      console.error('No se pudo guardar la ubicación del widget multimedia:', error);
    });
  }
  return true;
}

function submitCommand(command: string, source: 'voice' | 'keyboard'): void {
  if (accessLocked) {
    mainWindow?.webContents.send('aura:conversation-event', {
      type: 'error',
      text: 'Aura está bloqueada. Desbloquéala con tu contraseña personal.',
    });
    return;
  }
  const text = command.trim();
  if (!text) return;
  if (isPanelOpenCommand(text)) {
    quickBarWindow?.hide();
    mainWindow?.webContents.send('aura:user-command', text, source);
    showControlPanel();
    return;
  }
  handleMediaWidgetCommand(text);
  mainWindow?.webContents.send('aura:user-command', text, source);
  sendConversation(text, source === 'voice');
}

function handleWakeCommand(command: string): void {
  if (accessLocked) return;
  mainWindow?.webContents.send('aura:wake-command', command);
  if (isHidePanelCommand(command)) {
    hideWindow();
    return;
  }
  if (isPanelOpenCommand(command)) {
    quickBarWindow?.hide();
    showControlPanel();
    return;
  }
  handleMediaWidgetCommand(command);
}

function welcomeVerifiedUser(command?: string): void {
  voiceSessionVerified = true;
  const opensPanel = Boolean(command && isPanelOpenCommand(command));
  if (!userWelcomedThisLaunch) {
    userWelcomedThisLaunch = true;
    if (opensPanel) panelWelcomedThisLaunch = true;
    speakVoicePrompt(opensPanel
      ? 'Bienvenido, señor Justin. Panel de control activo.'
      : 'Bienvenido, señor Justin. Aura está lista.');
  } else if (opensPanel && !panelWelcomedThisLaunch) {
    panelWelcomedThisLaunch = true;
    speakVoicePrompt('Panel de control activo, señor Justin.');
  }
}

function acceptVoiceCommand(command: string): void {
  if (accessLocked) return;
  welcomeVerifiedUser(command);
  if (command) {
    mainWindow?.webContents.send('aura:user-command', command, 'voice');
    handleWakeCommand(command);
    if (isPanelOpenCommand(command)) return;
    sendConversation(command, true);
  } else if (conversationWorker && !conversationWorker.killed && conversationReady) {
    speakVoicePrompt('Dígame, señor. ¿Qué necesita?');
  }
}

async function handleVoiceEnrollmentSample(embedding: unknown, frames: unknown): Promise<void> {
  if (voiceIdentityStatus.state !== 'enrolling') return;
  const vector = normalizeSpeakerVector(embedding, frames);
  if (vector === null) {
    publishVoiceIdentityStatus({
      state: 'enrolling',
      samplesCollected: voiceEnrollmentSamples.length,
      message: `Muestra demasiado corta. Habla durante unos 4 segundos (${voiceEnrollmentSamples.length}/${voiceEnrollmentSampleCount}).`,
    });
    return;
  }
  voiceEnrollmentSamples.push(vector);
  if (voiceEnrollmentSamples.length < voiceEnrollmentSampleCount) {
    publishVoiceIdentityStatus({
      state: 'enrolling',
      samplesCollected: voiceEnrollmentSamples.length,
      message: `Muestra ${voiceEnrollmentSamples.length} de ${voiceEnrollmentSampleCount} guardada temporalmente. Continúa con otra frase.`,
    });
    return;
  }

  if (voiceEnrollmentTimer !== null) clearTimeout(voiceEnrollmentTimer);
  voiceEnrollmentTimer = null;
  const samples = voiceEnrollmentSamples;
  voiceEnrollmentSamples = [];
  wakeWorker?.stdin.write('voice-cancel\n');
  try {
    const profile = makeVoiceProfile(samples);
    await saveVoiceProfile(profile);
    voiceProfile = profile;
    publishVoiceIdentityStatus({
      state: 'enrolled',
      samplesCollected: voiceEnrollmentSampleCount,
      message: 'Tu perfil de voz quedó cifrado y guardado solo en este equipo.',
    });
  } catch (error) {
    console.error('No se pudo completar el registro de voz:', error);
    publishVoiceIdentityStatus({
      state: voiceProfile ? 'enrolled' : 'error',
      samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
      message: error instanceof Error ? error.message : String(error),
    });
  }
}

function parseWorkerOutput(chunk: Buffer): void {
  stdoutBuffer += chunk.toString('utf8');
  const lines = stdoutBuffer.split(/\r?\n/);
  stdoutBuffer = lines.pop() ?? '';
  for (const line of lines) {
    if (!line.trim()) continue;
    let event: WakeMessage;
    try {
      event = JSON.parse(line) as WakeMessage;
    } catch (error) {
      console.error('Respuesta inválida del proceso de voz:', line, error);
      continue;
    }
    if (event.type === 'ready') {
      setStatus('listening', event.message ?? 'Escuchando «Aura» localmente.');
    } else if (event.type === 'speaker-model') {
      voiceModelAvailable = event.available === true;
      if (!voiceModelAvailable) {
        publishVoiceIdentityStatus({
          state: 'unavailable',
          samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
          message: event.message || 'El modelo local de identidad de voz no está disponible.',
        });
      } else if (voiceProfile) {
        publishVoiceIdentityStatus({
          state: 'enrolled',
          samplesCollected: voiceEnrollmentSampleCount,
          message: 'Tu perfil local cifrado está activo.',
        });
      }
    } else if (event.type === 'command' && typeof event.text === 'string') {
      const command = event.text.trim();
      if (voiceProfile) {
        if (voiceProfileMatches(event.embedding, event.frames)) {
          if (accessLocked) {
            void grantAuraAccess('Voz reconocida. Aura está desbloqueada.', command)
              .then(() => acceptVoiceCommand(command))
              .catch((error: unknown) => {
                console.error('No se pudo desbloquear Aura tras verificar la voz:', error);
                publishVoiceIdentityStatus({
                  state: 'locked',
                  samplesCollected: voiceEnrollmentSampleCount,
                  message: 'No se pudo completar el desbloqueo por voz. Usa tu contraseña de Aura.',
                });
              });
          } else {
            acceptVoiceCommand(command);
          }
        } else {
          beginVoiceChallenge();
        }
        continue;
      }
      if (accessLocked) {
        publishVoiceIdentityStatus({
          state: 'locked',
          samplesCollected: 0,
          message: 'Aura está bloqueada. Usa la contraseña de Aura para continuar.',
        });
        continue;
      }
      if (command) {
        acceptVoiceCommand(command);
      } else if (conversationWorker && !conversationWorker.killed && conversationReady) {
        speakVoicePrompt('Dígame, señor. ¿Qué necesita?');
      }
    } else if (event.type === 'voice-sample') {
      void handleVoiceEnrollmentSample(event.embedding, event.frames);
    } else if (event.type === 'voice-verification') {
      void handleVoiceVerification(
        typeof event.text === 'string' ? event.text : '',
        event.embedding,
        event.frames,
      ).catch((error: unknown) => {
        console.error('No se pudo completar la verificación de voz:', error);
        publishVoiceIdentityStatus({
          state: accessLocked ? 'locked' : 'error',
          samplesCollected: voiceEnrollmentSampleCount,
          message: 'No se pudo completar la verificación. Usa tu contraseña de Aura si quedó bloqueada.',
        });
      });
    } else if (event.type === 'audio-level' && typeof event.level === 'number') {
      mainWindow?.webContents.send('aura:audio-level', Math.max(0, Math.min(1, event.level)));
    } else if (event.type === 'partial' && typeof event.text === 'string') {
      mainWindow?.webContents.send('aura:voice-partial', event.text);
    } else if (event.type === 'error') {
      setStatus('unavailable', event.message ?? 'No se pudo iniciar la escucha local.');
      tray?.displayBalloon({ title: 'Aura', content: statusMessage });
    }
  }
}

function pythonExecutable(): string {
  if (process.env.AURA_PYTHON) return process.env.AURA_PYTHON;
  if (app.isPackaged) {
    return join(process.resourcesPath, 'python', 'python.exe');
  }
  return resolve(app.getAppPath(), '..', '.venv', 'Scripts', 'python.exe');
}

async function fileExists(filePath: string): Promise<boolean> {
  try {
    await access(filePath, constants.F_OK);
    return true;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return false;
    throw error;
  }
}

function queryMicrophoneDevices(): Promise<MicrophoneDevice[]> {
  if (microphoneDevicesQuery) return microphoneDevicesQuery;
  const request = queryMicrophoneDevicesOnce();
  microphoneDevicesQuery = request;
  void request.then(
    () => {
      if (microphoneDevicesQuery === request) microphoneDevicesQuery = null;
    },
    () => {
      if (microphoneDevicesQuery === request) microphoneDevicesQuery = null;
    },
  );
  return request;
}

async function queryMicrophoneDevicesOnce(): Promise<MicrophoneDevice[]> {
  const executable = app.isPackaged
    ? join(process.resourcesPath, 'aura-wake-word-worker.exe')
    : pythonExecutable();
  const script = join(app.getAppPath(), 'electron', 'main', 'wake-word-worker.py');
  let command = executable;
  let args = app.isPackaged ? ['--list-devices'] : [script, '--list-devices'];
  if (!app.isPackaged && !process.env.AURA_PYTHON && !(await fileExists(executable))) {
    command = 'python';
  } else if (!(await fileExists(executable))) {
    throw new Error('No encuentro el proceso local para consultar los micrófonos.');
  }

  return new Promise((resolveDevices, rejectDevices) => {
    const worker = spawn(command, args, {
      cwd: app.isPackaged ? process.resourcesPath : app.getAppPath(),
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    let settled = false;
    const timeout = setTimeout(() => {
      if (settled) return;
      settled = true;
      worker.kill();
      rejectDevices(new Error('La consulta de micrófonos tardó demasiado.'));
    }, 30000);
    worker.stdout.on('data', (chunk: Buffer) => { stdout += chunk.toString('utf8'); });
    worker.stderr.on('data', (chunk: Buffer) => { stderr += chunk.toString('utf8'); });
    worker.on('error', (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      rejectDevices(new Error(`No pude consultar los micrófonos: ${error.message}`));
    });
    worker.on('close', (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      try {
        const event = JSON.parse(stdout.trim()) as {
          type?: string;
          message?: string;
          devices?: Array<{ index?: unknown; name?: unknown; default?: unknown }>;
        };
        if (code !== 0 || event.type === 'error') {
          throw new Error(event.message || stderr.trim() || `El proceso terminó (${code ?? 'sin código'}).`);
        }
        if (event.type !== 'devices' || !Array.isArray(event.devices)) {
          throw new Error('La respuesta de la lista de micrófonos no es válida.');
        }
        const devices = event.devices.map((device) => {
          if (typeof device.index !== 'number' || !Number.isInteger(device.index)
            || typeof device.name !== 'string' || typeof device.default !== 'boolean') {
            throw new Error('Windows devolvió un dispositivo de audio con formato inválido.');
          }
          return { index: device.index, name: device.name, default: device.default };
        });
        resolveDevices(devices);
      } catch (error) {
        rejectDevices(error instanceof Error ? error : new Error(String(error)));
      }
    });
  });
}

function handlePushToTalk(): void {
  if (settings.microphoneMuted || accessLocked) return;
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    setStatus('starting', 'El servicio de voz aún está iniciando.');
    return;
  }
  try {
    conversationWorker.stdin.write(`${JSON.stringify({ type: 'toggle-listening' })}\n`);
  } catch {
    setStatus('unavailable', 'No se pudo activar el micrófono desde el atajo.');
  }
}

async function startWakeWorker(): Promise<void> {
  if (settings.microphoneMuted) {
    setStatus('muted', 'El micrófono está silenciado.');
    return;
  }
  if (settings.voiceInputMode === 'push_to_talk') {
    voiceModelAvailable = false;
    stdoutBuffer = '';
    if (!globalShortcut.register(PUSH_TO_TALK_SHORTCUT, handlePushToTalk)) {
      setStatus('unavailable', `No se pudo registrar el atajo ${PUSH_TO_TALK_SHORTCUT} para push-to-talk.`);
      return;
    }
    setStatus('listening', `Push-to-talk listo: pulsa ${PUSH_TO_TALK_SHORTCUT} para encender o apagar el micrófono.`);
    return;
  }
  let command = app.isPackaged
    ? join(process.resourcesPath, 'aura-wake-word-worker.exe')
    : pythonExecutable();
  if (!app.isPackaged && !process.env.AURA_PYTHON && !(await fileExists(command))) {
    command = 'python';
  }
  const args = app.isPackaged
    ? []
    : [join(app.getAppPath(), 'electron', 'main', 'wake-word-worker.py')];
  const model = app.isPackaged
    ? join(process.resourcesPath, 'models', 'vosk-model-small-es-0.42')
    : join(
      process.env.LOCALAPPDATA ?? app.getPath('userData'),
      'AURA Desktop',
      'models',
      'vosk-model-small-es-0.42',
    );
  const speakerModel = app.isPackaged
    ? join(process.resourcesPath, 'models', 'vosk-model-spk-0.4')
    : join(
      process.env.LOCALAPPDATA ?? app.getPath('userData'),
      'AURA Desktop',
      'models',
      'vosk-model-spk-0.4',
    );
  if (app.isPackaged && !(await fileExists(command))) {
    setStatus('unavailable', 'No encuentro el proceso local de escucha de Aura.');
    return;
  }
  if (!(await fileExists(model))) {
    setStatus('unavailable', 'No encuentro el modelo español de voz. Instálalo desde la configuración.');
    return;
  }
  setStatus('starting', 'Cargando el modelo de escucha local…');
  voiceModelAvailable = false;
  stdoutBuffer = '';
  wakeWorker = spawn(command, [...args, model, settings.microphoneDevice, settings.wakeWord, speakerModel], {
    cwd: app.isPackaged ? process.resourcesPath : app.getAppPath(),
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  wakeWorker.stdout.on('data', parseWorkerOutput);
  wakeWorker.stderr.on('data', (chunk: Buffer) => {
    const detail = chunk.toString('utf8').trim();
    if (detail) console.error('[Aura voz]', detail);
  });
  const worker = wakeWorker;
  worker.on('error', (error) => {
    if (wakeWorker !== worker) return;
    const operationInterrupted = voiceIdentityStatus.state === 'enrolling'
      || voiceIdentityStatus.state === 'verifying';
    wakeWorker = null;
    clearVoiceIdentityOperations();
    voiceModelAvailable = false;
    setStatus('unavailable', `No se pudo iniciar el proceso de voz: ${error.message}`);
    if (voiceProfile || operationInterrupted) {
      publishVoiceIdentityStatus({
        state: 'unavailable',
        samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
        message: 'El proceso de escucha falló. No se verificó ni ejecutó ningún comando.',
      });
    }
  });
  worker.on('close', (code) => {
    const wasActive = wakeWorker === worker;
    const operationInterrupted = voiceIdentityStatus.state === 'enrolling'
      || voiceIdentityStatus.state === 'verifying';
    if (wasActive) wakeWorker = null;
    if (wasActive && !quitting && !settings.microphoneMuted) {
      clearVoiceIdentityOperations();
      voiceModelAvailable = false;
      setStatus('unavailable', `El proceso de escucha terminó inesperadamente (${code ?? 'sin código'}).`);
      if (voiceProfile || operationInterrupted) {
        publishVoiceIdentityStatus({
          state: 'unavailable',
          samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
          message: 'El proceso de escucha terminó. No se verificó ni ejecutó ningún comando.',
        });
      }
    }
  });
}

function stopWakeWorker(): Promise<void> {
  if (globalShortcut.isRegistered(PUSH_TO_TALK_SHORTCUT)) {
    globalShortcut.unregister(PUSH_TO_TALK_SHORTCUT);
  }
  const worker = wakeWorker;
  wakeWorker = null;
  voiceModelAvailable = false;
  if (!worker || worker.exitCode !== null) return Promise.resolve();
  return new Promise<void>((resolveWorker) => {
    let completed = false;
    const timeout = setTimeout(() => {
      if (worker.exitCode === null) worker.kill();
    }, 3500);
    const finish = () => {
      if (completed) return;
      completed = true;
      clearTimeout(timeout);
      resolveWorker();
    };
    worker.once('close', finish);
    if (!worker.stdin.destroyed) worker.stdin.write('stop\n');
  });
}

async function restartWakeWorker(): Promise<void> {
  cancelVoiceChallenge();
  if (voiceEnrollmentTimer !== null) cancelVoiceEnrollment();
  await stopWakeWorker();
  await startWakeWorker();
}

function scheduleConversationRestart(reason: string): void {
  if (quitting || conversationRestartTimer !== null) return;
  conversationRestartTimer = setTimeout(() => {
    conversationRestartTimer = null;
    if (!conversationWorker || conversationWorker.killed || !conversationReady) {
      console.warn(`[Aura cerebro] reiniciando después de: ${reason}`);
      startConversationWorker();
    }
  }, 800);
}

function sendConversation(text: string, voice: boolean): void {
  if (accessLocked) {
    mainWindow?.webContents.send('aura:conversation-event', {
      type: 'error',
      text: 'Aura está bloqueada. Desbloquéala con tu contraseña personal.',
    });
    return;
  }
  mainWindow?.webContents.send('aura:conversation-event', {
    type: 'state',
    state: 'thinking',
  });
  if (!conversationWorker || conversationWorker.killed) {
    if (pendingConversationMessages.length < 20) {
      pendingConversationMessages.push({ text, voice });
      return;
    }
    mainWindow?.webContents.send('aura:conversation-event', {
      type: 'error',
      text: 'El servicio de conversación aún no está listo; intenta de nuevo en unos segundos.',
    });
    return;
  }
  if (!conversationReady) {
    if (pendingConversationMessages.length < 20) {
      pendingConversationMessages.push({ text, voice });
    } else {
      mainWindow?.webContents.send('aura:conversation-event', {
        type: 'error',
        text: 'La cola de conversación está llena; espera un momento y vuelve a intentarlo.',
      });
    }
    return;
  }
  try {
    conversationWorker.stdin.write(`${JSON.stringify({ type: 'message', text, voice })}\n`);
    if (conversationResponseTimer !== null) clearTimeout(conversationResponseTimer);
    conversationResponseTimer = setTimeout(() => {
      conversationResponseTimer = null;
      mainWindow?.webContents.send('aura:conversation-event', {
        type: 'error',
        text: 'Aura no respondió a tiempo. El servicio se está recuperando; inténtalo otra vez.',
      });
      scheduleConversationRestart('sin respuesta del cerebro durante 45 segundos');
    }, 45_000);
  } catch (error) {
    mainWindow?.webContents.send('aura:conversation-event', {
      type: 'error',
      text: 'No se pudo entregar el mensaje al cerebro de Aura.',
    });
  }
}

function positionSpeakingOverlay(): void {
  const window = speakingOverlayWindow;
  if (!window || window.isDestroyed()) return;
  const area = screen.getPrimaryDisplay().workArea;
  const [width, height] = window.getSize();
  window.setPosition(
    Math.round(area.x + area.width - width - 18),
    Math.round(area.y + area.height - height - 18),
  );
}

function createSpeakingOverlayWindow(): void {
  speakingOverlayWindow = new BrowserWindow({
    width: 270,
    height: 86,
    show: false,
    frame: false,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    focusable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    transparent: true,
    hasShadow: false,
    backgroundColor: '#00000000',
    title: 'Aura · Voz',
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  speakingOverlayWindow.setAlwaysOnTop(true, 'floating');
  speakingOverlayWindow.setIgnoreMouseEvents(true, { forward: true });
  const devUrl = process.env.ELECTRON_RENDERER_URL;
  hardenWebContents(speakingOverlayWindow.webContents, devUrl);
  if (devUrl) {
    const url = new URL(devUrl);
    url.searchParams.set('speakingOverlay', '1');
    void speakingOverlayWindow.loadURL(url.toString());
  } else {
    void speakingOverlayWindow.loadFile(join(__dirname, '../renderer/index.html'), {
      query: { speakingOverlay: '1' },
    });
  }
  speakingOverlayWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  speakingOverlayWindow.on('ready-to-show', () => {
    speakingOverlayReady = true;
    speakingOverlayWindow?.webContents.send('aura:preferences', preferencesSnapshot());
    if (speakingOverlayPendingShow && settings.speakingOverlayEnabled) {
      showSpeakingOverlay();
    }
  });
  speakingOverlayWindow.on('closed', () => {
    speakingOverlayWindow = null;
    speakingOverlayReady = false;
    speakingOverlayPendingShow = false;
  });
}

function showSpeakingOverlay(): void {
  if (!settings.speakingOverlayEnabled) return;
  if (!speakingOverlayWindow || speakingOverlayWindow.isDestroyed()) {
    createSpeakingOverlayWindow();
  }
  const window = speakingOverlayWindow;
  if (!window || window.isDestroyed()) return;
  speakingOverlayPendingShow = true;
  if (!speakingOverlayReady) return;
  positionSpeakingOverlay();
  if (!window.isVisible()) window.showInactive();
  window.moveTop();
  window.webContents.send('aura:conversation-event', {
    type: 'state',
    state: 'speaking',
  });
  speakingOverlayPendingShow = false;
}

function hideSpeakingOverlay(): void {
  speakingOverlayPendingShow = false;
  speakingOverlayWindow?.hide();
}

function updateSpeakingOverlay(state: string): void {
  if (state === 'speaking') {
    if (speakingOverlayHideTimer) clearTimeout(speakingOverlayHideTimer);
    speakingOverlayHideTimer = null;
    showSpeakingOverlay();
  } else if (state === 'idle') {
    if (speakingOverlayHideTimer) clearTimeout(speakingOverlayHideTimer);
    speakingOverlayHideTimer = setTimeout(() => {
      speakingOverlayHideTimer = null;
      hideSpeakingOverlay();
    }, 850);
    speakingOverlayHideTimer.unref();
  } else {
    if (speakingOverlayHideTimer) clearTimeout(speakingOverlayHideTimer);
    speakingOverlayHideTimer = null;
    hideSpeakingOverlay();
  }
}

function acknowledgeReminderNotification(requestId: string, delivered: boolean): void {
  if (!conversationWorker || conversationWorker.killed) return;
  try {
    conversationWorker.stdin.write(`${JSON.stringify({
      type: 'notification-ack', requestId, delivered,
    })}\n`);
  } catch (error) {
    console.error('No se pudo devolver la confirmación del recordatorio:', error);
  }
}

function showReminderNotification(requestId: string, text: string): void {
  if (!Notification.isSupported()) {
    acknowledgeReminderNotification(requestId, false);
    return;
  }
  let settled = false;
  let timeout: NodeJS.Timeout | null = null;
  const settle = (delivered: boolean): void => {
    if (settled) return;
    settled = true;
    if (timeout) clearTimeout(timeout);
    acknowledgeReminderNotification(requestId, delivered);
  };
  try {
    const notification = new Notification({
      title: 'Aura · Recordatorio',
      body: text.slice(0, 240),
      silent: true,
    });
    notification.once('show', () => settle(true));
    notification.once('failed', () => settle(false));
    notification.once('close', () => settle(false));
    timeout = setTimeout(() => settle(false), 8000);
    notification.show();
  } catch (error) {
    console.error('No se pudo mostrar el recordatorio de Aura:', error);
    settle(false);
  }
}

function showAlarmDialog(alarm: unknown): void {
  if (!isRecord(alarm) || typeof alarm.id !== 'string'
    || !/^[a-f0-9]{32}$/.test(alarm.id)
    || typeof alarm.name !== 'string' || !alarm.name.trim()) return;
  showWindow();
  mainWindow?.webContents.send('aura:alarm-ringing', alarm);
}

function parseConversationOutput(chunk: Buffer): void {
  conversationStdoutBuffer += chunk.toString('utf8');
  const lines = conversationStdoutBuffer.split(/\r?\n/);
  conversationStdoutBuffer = lines.pop() ?? '';
  for (const line of lines) {
    if (!line.trim()) continue;
    try {
      const event = JSON.parse(line);
      if (event.type === 'error'
        || (event.type === 'message' && (event.role === 'assistant' || event.role === 'system'))
        || (event.type === 'state' && event.state === 'idle')) {
        if (conversationResponseTimer !== null) {
          clearTimeout(conversationResponseTimer);
          conversationResponseTimer = null;
        }
      }
      if (event.type === 'streaming-credential-status') {
        const status = parseStreamingCredentialStatus(event.status);
        if (status) publishStreamingCredentialStatus(status);
        else console.error('Aura devolvió un estado de credenciales de streaming inválido.');
        continue;
      }
      if (event.type === 'streaming-credential-status-error') {
        const message = typeof event.message === 'string'
          ? event.message
          : 'No se pudo leer el estado de las credenciales de streaming.';
        mainWindow?.webContents.send('aura:conversation-event', {
          type: 'error',
          text: message,
        });
        continue;
      }
      if (event.type === 'streaming-credential-result'
        && typeof event.requestId === 'string') {
        const pending = pendingStreamingCredentialRequests.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingStreamingCredentialRequests.delete(event.requestId);
          const status = parseStreamingCredentialStatus(event.status);
          if (!status) {
            pending.reject(new Error(
              'El controlador devolvió un estado de credenciales de streaming inválido.'));
          } else if (typeof event.error === 'string' && event.error) {
            publishStreamingCredentialStatus(status);
            pending.reject(new Error(event.error));
          } else {
            publishStreamingCredentialStatus(status);
            pending.resolve(status);
          }
        }
        continue;
      }
      if (event.type === 'integration-status') {
        const statuses = parseIntegrationStatuses(event.statuses);
        if (statuses) publishIntegrationStatuses(statuses);
        continue;
      }
      if (event.type === 'voice-call-state'
        && ['inactive', 'waiting', 'listening', 'thinking', 'speaking', 'paused']
          .includes(event.state)) {
        voiceCallState = event.state as VoiceCallState;
        mainWindow?.webContents.send('aura:voice-call-state', voiceCallState);
        continue;
      }
      if (event.type === 'tasks-hud') {
        // Bloqueada: las tareas no se muestran en pantalla.
        if (accessLocked) continue;
        const hudPayload = parseTasksHudPayload(event.payload);
        if (hudPayload) showTasksHud(hudPayload);
        else console.error('Aura envió una ventana de tareas inválida.');
        continue;
      }
      if (event.type === 'navigate-section') {
        if (typeof event.section === 'string' && auraSections.has(event.section as AuraSection)) {
          navigateToSection(event.section as AuraSection);
        } else {
          console.error('Aura pidió abrir una pantalla desconocida.');
        }
        continue;
      }
      if (event.type === 'integration-result' && typeof event.requestId === 'string') {
        const pending = pendingIntegrationRequests.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingIntegrationRequests.delete(event.requestId);
          const status = parseIntegrationStatus(event.status);
          if (status) {
            if (isIntegrationService(event.service)) {
              publishIntegrationStatuses({
                ...integrationStatuses,
                [event.service]: status,
              });
            }
            if (typeof event.error === 'string' && event.error) {
              pending.reject(new Error(event.error));
            } else {
              pending.resolve(status);
            }
          } else {
            pending.reject(new Error('El controlador devolvió un estado de integración inválido.'));
          }
        }
        continue;
      }
      if (event.type === 'integration-check-result'
        && typeof event.requestId === 'string') {
        const pending = pendingIntegrationChecks.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingIntegrationChecks.delete(event.requestId);
          if (event.ok === true
            && typeof event.identity === 'string'
            && typeof event.detail === 'string') {
            pending.resolve({
              ok: true,
              identity: event.identity,
              detail: event.detail,
            });
          } else {
            pending.reject(new Error(
              typeof event.error === 'string' && event.error
                ? event.error
                : typeof event.detail === 'string' && event.detail
                  ? event.detail
                  : 'No se pudo comprobar la conexión.'));
          }
        }
        continue;
      }
      if (event.type === 'integration-tasks-result'
        && typeof event.requestId === 'string') {
        const pending = pendingIntegrationTaskRequests.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingIntegrationTaskRequests.delete(event.requestId);
          const snapshot = parseIntegrationTaskSnapshot(event.snapshot);
          if (!snapshot) {
            pending.reject(new Error('El controlador devolvió una lista de tareas inválida.'));
          } else if (typeof event.error === 'string' && event.error) {
            pending.reject(new Error(event.error));
          } else {
            pending.resolve(snapshot);
          }
        }
        continue;
      }
      if (event.type === 'hydration-result'
        && typeof event.requestId === 'string') {
        const pending = pendingHydrationRequests.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingHydrationRequests.delete(event.requestId);
          if (typeof event.error === 'string' && event.error) {
            pending.reject(new Error(event.error));
          } else {
            const snapshot = parseHydrationSnapshot(event.snapshot);
            if (!snapshot) {
              pending.reject(new Error('El controlador devolvió un estado de hidratación inválido.'));
            } else {
              pending.resolve(snapshot);
            }
          }
        }
        continue;
      }
      if (event.type === 'alarm-ui-result'
        && typeof event.requestId === 'string') {
        const pending = pendingAlarmRequests.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingAlarmRequests.delete(event.requestId);
          if (typeof event.error === 'string' && event.error) {
            pending.reject(new Error(event.error));
          } else {
            const alarms = isRecord(event.snapshot) ? parseAlarmList(event.snapshot.alarms) : null;
            if (!alarms) {
              pending.reject(new Error('El controlador devolvió una lista de alarmas inválida.'));
            } else {
              pending.resolve(alarms);
            }
          }
        }
        continue;
      }
      if (event.type === 'automation-result'
        && typeof event.requestId === 'string') {
        const pending = pendingAutomationRequests.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingAutomationRequests.delete(event.requestId);
          if (typeof event.error === 'string' && event.error) {
            pending.reject(new Error(event.error));
          } else if (event.preview !== undefined && event.preview !== null) {
            const preview = parseAutomationPreview(event.preview);
            if (!preview) {
              pending.reject(new Error('El controlador devolvió una vista previa de rutina inválida.'));
            } else {
              pending.resolve({ preview });
            }
          } else {
            const snapshot = parseAutomationSnapshot(event.snapshot);
            if (!snapshot) {
              pending.reject(new Error('El controlador devolvió un estado de automatización inválido.'));
            } else {
              pending.resolve({ snapshot });
            }
          }
        }
        continue;
      }
      if (event.type === 'presence'
        && typeof event.state === 'string'
        && presenceStates.has(event.state as PresenceState)) {
        presenceState = event.state as PresenceState;
        mainWindow?.webContents.send('aura:presence', presenceState);
        continue;
      }
      if (event.type === 'launchpad-result'
        && typeof event.requestId === 'string') {
        const pending = pendingLaunchpadRequests.get(event.requestId);
        if (pending) {
          clearTimeout(pending.timer);
          pendingLaunchpadRequests.delete(event.requestId);
          if (typeof event.error === 'string' && event.error) {
            pending.reject(new Error(event.error));
          } else if (Array.isArray(event.apps)) {
            const apps = parseLaunchApps(event.apps);
            if (!apps) pending.reject(new Error('El controlador devolvió un catálogo de aplicaciones inválido.'));
            else pending.resolve({ apps, openAppsFull: event.openAppsFull === true });
          } else {
            pending.resolve({});
          }
        }
        continue;
      }
      if (event.type === 'reminder-notification') {
        if (typeof event.requestId !== 'string'
          || !/^[a-f0-9]{32}$/.test(event.requestId)
          || typeof event.text !== 'string' || !event.text.trim()) {
          console.error('Aura devolvió una solicitud de notificación inválida.');
        } else {
          showReminderNotification(event.requestId, event.text);
        }
        continue;
      }
      if (event.type === 'hydration-notification') {
        if (typeof event.text !== 'string' || !event.text.trim()) {
          console.error('Aura devolvió un aviso de hidratación vacío o inválido.');
        } else if (Notification.isSupported()) {
          new Notification({
            title: 'Aura · Hidratación',
            body: event.text.slice(0, 240),
            silent: true,
          }).show();
        } else {
          console.error('Las notificaciones del sistema no están disponibles para Aura.');
        }
        continue;
      }
      if (event.type === 'alarm-notification') {
        if (typeof event.shortTone !== 'boolean' || !isRecord(event.alarm)) {
          console.error('Aura devolvió una notificación de alarma inválida.');
        } else {
          showAlarmDialog(event.alarm);
        }
        continue;
      }
      if (event.type === 'ready') {
        conversationReady = true;
        sendControllerSettings();
        sendControllerApiKeys();
        flushQueuedIntegrationTaskRequests();
        for (const pending of pendingConversationMessages.splice(0)) {
          sendConversation(pending.text, pending.voice);
        }
        for (const notice of pendingVoiceNotices.splice(0)) {
          speakLocationNotice(notice);
        }
      }
      if (event.type === 'error') {
        pendingConversationMessages.splice(0);
        pendingVoiceNotices.splice(0);
        finishVoiceChallengePrompt();
      }
      if (event.type === 'state' && event.state) {
        updateSpeakingOverlay(event.state);
        updateTasksHudSpeaking(event.state);
      }
      speakingOverlayWindow?.webContents.send('aura:conversation-event', event);
      if (event.type === 'state' && event.state === 'speaking') {
        wakeWorker?.stdin.write('pause\n');
      } else if (event.type === 'state' && event.state === 'idle') {
        wakeWorker?.stdin.write('resume\n');
        finishVoiceChallengePrompt();
      }

      mainWindow?.webContents.send('aura:conversation-event', event);
    } catch (error) {
      console.error('Respuesta inválida del servicio de conversación:', error);
    }
  }
}

function parseIntegrationStatus(value: unknown): IntegrationStatus | null {
  if (!isRecord(value) || typeof value.connected !== 'boolean'
    || typeof value.configured !== 'boolean') return null;
  return { connected: value.connected, configured: value.configured };
}

function parseIntegrationStatuses(value: unknown): IntegrationStatuses | null {
  if (!isRecord(value)) return null;
  const notion = parseIntegrationStatus(value.notion);
  const ticktick = parseIntegrationStatus(value.ticktick);
  const gmail = parseIntegrationStatus(value.gmail);
  const google_calendar = parseIntegrationStatus(value.google_calendar);
  const microsoft_calendar = parseIntegrationStatus(value.microsoft_calendar);
  const github = parseIntegrationStatus(value.github);
  return notion && ticktick && gmail && google_calendar && microsoft_calendar && github
    ? { notion, ticktick, gmail, google_calendar, microsoft_calendar, github } : null;
}

function parseIntegrationTask(value: unknown): IntegrationTask | null {
  if (!isRecord(value)) return null;
  if (typeof value.id !== 'number' || typeof value.title !== 'string'
    || typeof value.description !== 'string' || typeof value.project !== 'string'
    || typeof value.status !== 'string') return null;
  if (value.status !== 'pending' && value.status !== 'completed') return null;
  if (value.source !== 'aura' && value.source !== 'notion' && value.source !== 'ticktick') return null;
  const sources = Array.isArray(value.sources) ? value.sources : [value.source];
  if (sources.length === 0 || sources.some((source) => (
    source !== 'aura' && source !== 'notion' && source !== 'ticktick'
  ))) return null;
  return {
    id: value.id,
    title: value.title,
    description: value.description,
    project: value.project,
    dueUtc: typeof value.dueUtc === 'string' ? value.dueUtc : null,
    dueDisplay: typeof value.dueDisplay === 'string' ? value.dueDisplay : '',
    status: value.status,
    source: value.source,
    sources,
    notionUrl: typeof value.notionUrl === 'string' ? value.notionUrl : '',
    tickTickTaskId: typeof value.tickTickTaskId === 'string' ? value.tickTickTaskId : '',
    tickTickListId: typeof value.tickTickListId === 'string' ? value.tickTickListId : '',
    needsRetry: value.needsRetry === true,
    lastError: typeof value.lastError === 'string' ? value.lastError : '',
    updatedAt: typeof value.updatedAt === 'number' ? value.updatedAt : 0,
  };
}

function parseIntegrationTaskSnapshot(value: unknown): IntegrationTaskSnapshot | null {
  if (!isRecord(value) || !Array.isArray(value.tasks) || !isRecord(value.sync)
    || !isRecord(value.integrations)) return null;
  const integrations = parseIntegrationStatuses(value.integrations);
  if (!integrations) return null;
  const tasks: IntegrationTask[] = [];
  for (const item of value.tasks) {
    const task = parseIntegrationTask(item);
    if (!task) return null;
    tasks.push(task);
  }
  const tickTickLists: TickTickList[] = [];
  if (Array.isArray(value.tickTickLists)) {
    for (const item of value.tickTickLists) {
      if (isRecord(item) && typeof item.id === 'string' && typeof item.name === 'string') {
        tickTickLists.push({ id: item.id, name: item.name });
      }
    }
  }
  return {
    tasks,
    sync: {
      lastSuccess: typeof value.sync.lastSuccess === 'number' ? value.sync.lastSuccess : null,
      lastError: typeof value.sync.lastError === 'string' ? value.sync.lastError : '',
    },
    integrations,
    tickTickLists,
    tickTickSelected: typeof value.tickTickSelected === 'string' ? value.tickTickSelected : '',
    tickTickListsError: typeof value.tickTickListsError === 'string' ? value.tickTickListsError : '',
  };
}

function parseHydrationSnapshot(value: unknown): HydrationSnapshot | null {
  if (!isRecord(value)
    || typeof value.enabled !== 'boolean'
    || typeof value.wake_time !== 'string'
    || typeof value.sleep_time !== 'string'
    || typeof value.prompts_per_day !== 'number'
    || !Number.isInteger(value.prompts_per_day)
    || typeof value.intervalMinutes !== 'number'
    || !Number.isInteger(value.intervalMinutes)
    || !Array.isArray(value.days)
    || value.days.some((day) => typeof day !== 'number' || !Number.isInteger(day) || day < 0 || day > 6)
    || typeof value.dailyGoalGlasses !== 'number'
    || !Number.isInteger(value.dailyGoalGlasses)
    || typeof value.pausedUntil !== 'number'
    || !Number.isFinite(value.pausedUntil)
    || !Array.isArray(value.historyWeek)
    || typeof value.checkInsToday !== 'number'
    || !Number.isInteger(value.checkInsToday)
    || !(value.lastIntakeAt === null || (typeof value.lastIntakeAt === 'number' && Number.isFinite(value.lastIntakeAt)))
    || !(value.nextPromptAt === null || (typeof value.nextPromptAt === 'number' && Number.isFinite(value.nextPromptAt)))) {
    return null;
  }
  const historyWeek = value.historyWeek.map((entry) => {
    if (!isRecord(entry) || typeof entry.localDate !== 'string'
      || typeof entry.count !== 'number' || !Number.isInteger(entry.count) || entry.count < 0) return null;
    return { localDate: entry.localDate, count: entry.count };
  });
  if (historyWeek.some((entry) => entry === null)) return null;
  return {
    enabled: value.enabled,
    wakeTime: value.wake_time,
    sleepTime: value.sleep_time,
    promptsPerDay: value.prompts_per_day,
    intervalMinutes: value.intervalMinutes,
    days: value.days as number[],
    dailyGoalGlasses: value.dailyGoalGlasses,
    pausedUntil: value.pausedUntil,
    checkInsToday: value.checkInsToday,
    lastIntakeAt: value.lastIntakeAt,
    nextPromptAt: value.nextPromptAt,
    historyWeek: historyWeek as Array<{ localDate: string; count: number }>,
  };
}

function parseAlarmList(value: unknown): Alarm[] | null {
  if (!Array.isArray(value)) return null;
  const alarms: Alarm[] = [];
  for (const item of value) {
    if (!isRecord(item)
      || typeof item.id !== 'string' || !/^[a-f0-9]{32}$/.test(item.id)
      || typeof item.name !== 'string'
      || typeof item.nextFireAt !== 'number' || !Number.isFinite(item.nextFireAt)
      || typeof item.localTime !== 'string'
      || !Array.isArray(item.days)
      || item.days.some((day) => typeof day !== 'number' || !Number.isInteger(day) || day < 0 || day > 6)
      || typeof item.enabled !== 'boolean'
      || !['local', 'gentle', 'bright', 'spotify'].includes(String(item.tone))
      || typeof item.snoozeMinutes !== 'number' || ![5, 10, 15].includes(item.snoozeMinutes)
      || typeof item.ringing !== 'boolean'
      || typeof item.lastState !== 'string'
      || !(item.lastFiredAt === null || (typeof item.lastFiredAt === 'number' && Number.isFinite(item.lastFiredAt)))) {
      return null;
    }
    alarms.push({
      id: item.id,
      name: item.name,
      nextFireAt: item.nextFireAt,
      localTime: item.localTime,
      days: item.days as number[],
      enabled: item.enabled,
      tone: item.tone as Alarm['tone'],
      snoozeMinutes: item.snoozeMinutes,
      ringing: item.ringing,
      lastState: item.lastState,
      lastFiredAt: item.lastFiredAt,
    });
  }
  return alarms;
}

function parseAlarmDraft(value: unknown): AlarmDraft {
  if (!isRecord(value)
    || typeof value.name !== 'string' || value.name.trim().length < 1 || value.name.length > 120
    || typeof value.dueAt !== 'number' || !Number.isFinite(value.dueAt)
    || !Array.isArray(value.days)
    || value.days.length > 7
    || value.days.some((day) => typeof day !== 'number' || !Number.isInteger(day) || day < 0 || day > 6)
    || new Set(value.days).size !== value.days.length
    || !['local', 'gentle', 'bright'].includes(String(value.tone))
    || typeof value.snoozeMinutes !== 'number' || ![5, 10, 15].includes(value.snoozeMinutes)) {
    throw new TypeError('Los datos de la alarma no son válidos.');
  }
  return {
    name: value.name.trim(),
    dueAt: value.dueAt,
    days: value.days as number[],
    tone: value.tone as AlarmDraft['tone'],
    snoozeMinutes: value.snoozeMinutes,
  };
}

function isAutomationRoutineStatus(value: unknown): value is AutomationSnapshot['routines'][number]['status'] {
  return value === 'queued' || value === 'running' || value === 'paused'
    || value === 'awaiting_approval' || value === 'approval_pending'
    || value === 'completed' || value === 'failed' || value === 'blocked'
    || value === 'cancelled';
}

function parseAutomationSnapshot(value: unknown): AutomationSnapshot | null {
  if (!isRecord(value) || typeof value.paused !== 'boolean'
    || typeof value.enabled !== 'boolean'
    || typeof value.presence_mode !== 'string'
    || !Array.isArray(value.routines) || !Array.isArray(value.skills)) {
    return null;
  }
  const routines: AutomationSnapshot['routines'] = [];
  for (const item of value.routines) {
    if (!isRecord(item) || typeof item.job_id !== 'number'
      || !Number.isInteger(item.job_id) || item.job_id < 1
      || typeof item.name !== 'string' || typeof item.skill_id !== 'string'
      || typeof item.action_summary !== 'string'
      || typeof item.risk_level !== 'number' || !Number.isInteger(item.risk_level)
      || !isAutomationRoutineStatus(item.status)
      || typeof item.next_run_at !== 'number' || !Number.isFinite(item.next_run_at)
      || !(item.repeat_seconds === null
        || (typeof item.repeat_seconds === 'number' && Number.isInteger(item.repeat_seconds)))
      || typeof item.run_count !== 'number' || !Number.isInteger(item.run_count)
      || typeof item.last_error !== 'string'
      || typeof item.result_summary !== 'string'
      || !Array.isArray(item.runs)) return null;
    const runs: AutomationSnapshot['routines'][number]['runs'] = [];
    for (const run of item.runs) {
      if (!isRecord(run) || typeof run.started_at !== 'number'
        || !Number.isFinite(run.started_at)
        || !(run.completed_at === null
          || (typeof run.completed_at === 'number' && Number.isFinite(run.completed_at)))
        || !isAutomationRoutineStatus(run.status)
        || typeof run.error_code !== 'string') return null;
      runs.push({
        startedAt: run.started_at,
        completedAt: run.completed_at,
        status: run.status,
        errorCode: run.error_code,
      });
    }
    routines.push({
      jobId: item.job_id,
      name: item.name,
      skillId: item.skill_id,
      actionSummary: item.action_summary,
      riskLevel: item.risk_level,
      status: item.status,
      nextRunAt: item.next_run_at,
      repeatSeconds: item.repeat_seconds,
      runCount: item.run_count,
      lastError: item.last_error,
      resultSummary: item.result_summary,
      runs,
    });
  }
  const skills: AutomationSnapshot['skills'] = [];
  for (const item of value.skills) {
    if (!isRecord(item) || typeof item.skill_id !== 'string'
      || typeof item.name !== 'string' || typeof item.description !== 'string'
      || !isRecord(item.parameters) || !isRecord(item.parameters.properties)
      || !Array.isArray(item.parameters.required)
      || item.parameters.required.some((field) => typeof field !== 'string')
      || !Array.isArray(item.network_domains)
      || item.network_domains.some((domain) => typeof domain !== 'string')) return null;
    const properties: AutomationSnapshot['skills'][number]['parameters']['properties'] = {};
    for (const [field, schema] of Object.entries(item.parameters.properties)) {
      if (!isRecord(schema)
        || (schema.type !== undefined
          && schema.type !== 'string' && schema.type !== 'integer'
          && schema.type !== 'number' && schema.type !== 'boolean')
        || (schema.description !== undefined && typeof schema.description !== 'string')) return null;
      properties[field] = {
        type: schema.type as AutomationSnapshot['skills'][number]['parameters']['properties'][string]['type'],
        description: schema.description as string | undefined,
        minimum: typeof schema.minimum === 'number' ? schema.minimum : undefined,
        maximum: typeof schema.maximum === 'number' ? schema.maximum : undefined,
        minLength: typeof schema.minLength === 'number' ? schema.minLength : undefined,
        maxLength: typeof schema.maxLength === 'number' ? schema.maxLength : undefined,
        enum: Array.isArray(schema.enum)
          ? schema.enum.filter((entry): entry is string | number | boolean =>
            typeof entry === 'string' || typeof entry === 'number' || typeof entry === 'boolean')
          : undefined,
      };
    }
    skills.push({
      skillId: item.skill_id,
      name: item.name,
      description: item.description,
      parameters: {
        properties,
        required: item.parameters.required as string[],
      },
      networkDomains: item.network_domains as string[],
    });
  }
  return {
    paused: value.paused,
    enabled: value.enabled,
    presenceMode: value.presence_mode,
    routines,
    skills,
  };
}

function parseAutomationPreview(value: unknown): AutomationPreview | null {
  if (!isRecord(value) || typeof value.name !== 'string'
    || typeof value.skill_id !== 'string' || typeof value.skill_name !== 'string'
    || typeof value.action_summary !== 'string'
    || typeof value.repeat_seconds !== 'number'
    || !Number.isInteger(value.repeat_seconds)
    || !Array.isArray(value.network_domains)
    || value.network_domains.some((domain) => typeof domain !== 'string')) return null;
  return {
    name: value.name,
    skill_id: value.skill_id,
    skill_name: value.skill_name,
    action_summary: value.action_summary,
    repeat_seconds: value.repeat_seconds,
    network_domains: value.network_domains,
  };
}

function parseStreamingCredentialStatus(value: unknown): StreamingCredentialStatus | null {
  if (!isRecord(value)
    || typeof value.twitch !== 'boolean'
    || typeof value.kick !== 'boolean') return null;
  return { twitch: value.twitch, kick: value.kick };
}

function isStreamingPlatform(value: unknown): value is StreamingPlatform {
  return value === 'twitch' || value === 'kick';
}

function isStreamerPlatform(value: unknown): value is StreamerPlatform {
  return value === 'twitch' || value === 'kick' || value === 'youtube' || value === 'tiktok';
}

function normalizeStreamerWatcher(value: unknown): StreamerWatcher | null {
  if (!isRecord(value)) return null;
  if (!isStreamerPlatform(value.platform) || typeof value.username !== 'string') return null;
  const username = value.username.trim();
  if (!username) return null;
  const channelId = typeof value.channelId === 'string' ? value.channelId.trim() : '';
  const displayName = typeof value.displayName === 'string' ? value.displayName.trim() : '';
  return {
    platform: value.platform,
    username,
    ...(channelId ? { channelId } : {}),
    ...(displayName ? { displayName } : {}),
  };
}

function readStreamerWatchers(value: unknown): StreamerWatcher[] {
  if (!Array.isArray(value)) return [];
  const normalized = value.map((item) => normalizeStreamerWatcher(item)).filter((item): item is StreamerWatcher => item !== null);
  const deduped: StreamerWatcher[] = [];
  const seen = new Set<string>();
  for (const watcher of normalized) {
    const key = `${watcher.platform}:${watcher.username.toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);
    deduped.push(watcher);
  }
  return deduped;
}

function publishStreamingCredentialStatus(status: StreamingCredentialStatus): void {
  streamingCredentials = { ...status };
  mainWindow?.webContents.send(
    'aura:streaming-credential-status', streamingCredentials);
}

function publishMediaState(next: MediaState): void {
  mediaState = next;
  mainWindow?.webContents.send('aura:media-state', mediaState);
  mediaWidgetWindow?.webContents.send('aura:media-state', mediaState);
}

function mediaStateFromSnapshot(value: unknown): MediaState | null {
  if (value === null) return { status: 'idle' };
  if (!isRecord(value)
    || typeof value.title !== 'string'
    || typeof value.artist !== 'string'
    || typeof value.appName !== 'string'
    || typeof value.playing !== 'boolean') return null;
  return {
    status: value.playing ? 'playing' : 'paused',
    title: value.title.slice(0, 300),
    artist: value.artist.slice(0, 300),
    appName: value.appName.slice(0, 80),
    ...(finiteNumber(value.positionSeconds) ? { positionSeconds: value.positionSeconds } : {}),
    ...(finiteNumber(value.durationSeconds) ? { durationSeconds: value.durationSeconds } : {}),
  };
}

function parseMediaWorkerOutput(chunk: Buffer): void {
  mediaStdoutBuffer += chunk.toString('utf8');
  const lines = mediaStdoutBuffer.split(/\r?\n/);
  mediaStdoutBuffer = lines.pop() ?? '';
  for (const line of lines) {
    if (!line.trim()) continue;
    let event: unknown;
    try {
      event = JSON.parse(line);
    } catch (error) {
      console.error('Respuesta inválida del servicio multimedia:', line, error);
      continue;
    }
    if (!isRecord(event) || typeof event.type !== 'string') continue;
    if (event.type === 'media-state') {
      const next = mediaStateFromSnapshot(event.media);
      if (!next) {
        console.error('El servicio multimedia devolvió metadatos no válidos.');
        continue;
      }
      publishMediaState(next);
    } else if (event.type === 'media-error') {
      publishMediaState({
        status: 'unavailable',
        message: typeof event.message === 'string' ? event.message.slice(0, 300) : 'Control multimedia no disponible.',
      });
    } else if (event.type === 'media-command-result'
      && typeof event.id === 'number' && typeof event.success === 'boolean') {
      const pending = pendingMediaCommands.get(event.id);
      if (!pending) continue;
      clearTimeout(pending.timer);
      pendingMediaCommands.delete(event.id);
      pending.resolve(event.success);
    }
  }
}

function failPendingMediaCommands(message: string): void {
  for (const [id, pending] of pendingMediaCommands) {
    clearTimeout(pending.timer);
    pending.reject(new Error(message));
    pendingMediaCommands.delete(id);
  }
}

function failPendingIntegrationRequests(message: string): void {
  for (const [requestId, pending] of pendingIntegrationRequests) {
    clearTimeout(pending.timer);
    pending.reject(new Error(message));
    pendingIntegrationRequests.delete(requestId);
  }
}

function failPendingIntegrationChecks(message: string): void {
  for (const [requestId, pending] of pendingIntegrationChecks) {
    clearTimeout(pending.timer);
    pending.reject(new Error(message));
    pendingIntegrationChecks.delete(requestId);
  }
}

function failPendingIntegrationTaskRequests(message: string): void {
  queuedIntegrationTaskRequests.splice(0);
  for (const [requestId, pending] of pendingIntegrationTaskRequests) {
    clearTimeout(pending.timer);
    pending.reject(new Error(message));
    pendingIntegrationTaskRequests.delete(requestId);
  }
}

function failPendingAutomationRequests(message: string): void {
  for (const [requestId, pending] of pendingAutomationRequests) {
    clearTimeout(pending.timer);
    pending.reject(new Error(message));
    pendingAutomationRequests.delete(requestId);
  }
}

function sendControllerIntegrationTaskRequest(request: {
  requestId: string;
  action: 'snapshot' | 'sync' | 'complete' | 'ticktick-lists' | 'ticktick-select';
  taskId?: number;
  listId?: string;
}): void {
  if (!pendingIntegrationTaskRequests.has(request.requestId)) return;
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    queuedIntegrationTaskRequests.push(request);
    return;
  }
  try {
    conversationWorker.stdin.write(`${JSON.stringify({
      type: 'integration-tasks-action',
      ...request,
    })}\n`);
  } catch (error) {
    const pending = pendingIntegrationTaskRequests.get(request.requestId);
    if (!pending) return;
    clearTimeout(pending.timer);
    pendingIntegrationTaskRequests.delete(request.requestId);
    pending.reject(new Error(
      'No se pudo enviar la solicitud al controlador de Aura.',
      { cause: error }));
  }
}

function flushQueuedIntegrationTaskRequests(): void {
  for (const request of queuedIntegrationTaskRequests.splice(0)) {
    sendControllerIntegrationTaskRequest(request);
  }
}

function failPendingStreamingCredentialRequests(message: string): void {
  for (const [requestId, pending] of pendingStreamingCredentialRequests) {
    clearTimeout(pending.timer);
    pending.reject(new Error(message));
    pendingStreamingCredentialRequests.delete(requestId);
  }
}

function launchMediaWorker(command: string, args: string[]): void {
  mediaStdoutBuffer = '';
  mediaWorker = spawn(command, args, {
    cwd: app.isPackaged ? process.resourcesPath : app.getAppPath(),
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  mediaWorker.stdout.on('data', parseMediaWorkerOutput);
  mediaWorker.stderr.on('data', (chunk: Buffer) => {
    const detail = chunk.toString('utf8').trim();
    if (detail) console.error('[Aura multimedia]', detail);
  });
  mediaWorker.on('error', (error) => {
    mediaWorker = null;
    publishMediaState({ status: 'unavailable', message: `No se pudo iniciar el servicio multimedia: ${error.message}` });
    failPendingMediaCommands('El servicio multimedia de Aura no está disponible.');
  });
  mediaWorker.on('close', (code) => {
    mediaWorker = null;
    if (!quitting) {
      publishMediaState({
        status: 'unavailable',
        message: `El servicio multimedia terminó (${code ?? 'sin código'}).`,
      });
      failPendingMediaCommands('El servicio multimedia de Aura se detuvo.');
    }
  });
}

function startMediaWorker(): void {
  if (process.platform !== 'win32') {
    publishMediaState({
      status: 'unavailable',
      message: 'El widget multimedia requiere una sesión de medios de Windows.',
    });
    return;
  }
  const executable = app.isPackaged
    ? join(process.resourcesPath, 'aura-media-session-worker.exe')
    : pythonExecutable();
  const script = join(app.getAppPath(), 'electron', 'main', 'media-session-worker.py');
  const args = app.isPackaged ? [] : [script];
  void fileExists(executable).then((exists) => {
    if (!exists && !app.isPackaged && !process.env.AURA_PYTHON) {
      launchMediaWorker('python', [script]);
      return;
    }
    if (!exists) throw new Error('No encuentro el servicio multimedia de Aura.');
    launchMediaWorker(executable, args);
  }).catch((error: unknown) => {
    publishMediaState({
      status: 'unavailable',
      message: error instanceof Error ? error.message : String(error),
    });
  });
}

function controlMedia(action: MediaControlAction): Promise<boolean> {
  const worker = mediaWorker;
  if (!worker || worker.killed || worker.stdin.destroyed) {
    throw new Error('El servicio multimedia de Aura no está disponible.');
  }
  const id = ++mediaCommandId;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pendingMediaCommands.delete(id);
      reject(new Error('Windows no respondió al control multimedia.'));
    }, 5000);
    timer.unref();
    pendingMediaCommands.set(id, { resolve, reject, timer });
    worker.stdin.write(`${JSON.stringify({ type: 'control', id, action })}\n`, (error) => {
      if (!error) return;
      clearTimeout(timer);
      pendingMediaCommands.delete(id);
      reject(error);
    });
  });
}

function publishLocation(event: LocationEvent): void {
  currentLocation = event.location;
  mainWindow?.webContents.send('aura:location', event);
  if (weatherEnabled && event.type === 'position' && event.location.status === 'ready') {
    if (event.location.place && lastWeather?.status === 'ready'
      && lastWeather.latitude === event.location.latitude
      && lastWeather.longitude === event.location.longitude) {
      publishWeather({ ...lastWeather, place: event.location.place });
    }
    void refreshWeather(event.location);
  }
}

function publishManualLocation(): void {
  const manualLocation = settings.manualLocation;
  if (!manualLocation) return;
  publishLocation({
    type: 'position',
    location: {
      status: 'ready',
      source: 'manual',
      ...manualLocation,
    },
  });
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function arrayField(record: Record<string, unknown>, key: string): unknown[] | null {
  const value = record[key];
  return Array.isArray(value) ? value : null;
}

function finiteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function validWeatherState(value: unknown): value is WeatherState {
  if (!isRecord(value) || value.status !== 'ready' || typeof value.offline !== 'boolean'
    || typeof value.fetchedAt !== 'string' || !finiteNumber(value.latitude)
    || !finiteNumber(value.longitude) || !isRecord(value.current)
    || !Array.isArray(value.hourly) || !Array.isArray(value.daily)) return false;
  const current = value.current;
  return finiteNumber(current.code) && finiteNumber(current.temperature)
    && finiteNumber(current.feelsLike) && finiteNumber(current.humidity)
    && finiteNumber(current.wind) && finiteNumber(current.rain)
    && value.hourly.every((hour) => isRecord(hour) && typeof hour.time === 'string'
      && finiteNumber(hour.code) && finiteNumber(hour.temperature)
      && finiteNumber(hour.rainProbability))
    && value.daily.every((day) => isRecord(day) && typeof day.date === 'string'
      && finiteNumber(day.code) && finiteNumber(day.high)
      && finiteNumber(day.low) && finiteNumber(day.rainProbability));
}

function publishWeather(weather: WeatherState): void {
  lastWeather = weather;
  mainWindow?.webContents.send('aura:weather', weather);
}

async function loadWeatherCache(): Promise<WeatherState | null> {
  try {
    const raw = await readFile(join(app.getPath('userData'), 'weather-cache.json'), 'utf8');
    const parsed: unknown = JSON.parse(raw);
    return validWeatherState(parsed) ? parsed : null;
  } catch (error) {
    if (isRecord(error) && error.code === 'ENOENT') return null;
    console.warn('No se pudo leer la caché meteorológica:', error);
    return null;
  }
}

async function fetchWeather(location: LocationState): Promise<WeatherState> {
  if (typeof location.latitude !== 'number' || typeof location.longitude !== 'number') {
    throw new Error('La ubicación no incluye coordenadas válidas.');
  }
  const url = new URL('https://api.open-meteo.com/v1/forecast');
  url.searchParams.set('latitude', String(location.latitude));
  url.searchParams.set('longitude', String(location.longitude));
  url.searchParams.set('current', 'temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m');
  url.searchParams.set('hourly', 'temperature_2m,precipitation_probability,weather_code');
  url.searchParams.set('daily', 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max');
  url.searchParams.set('forecast_days', '7');
  url.searchParams.set('timezone', 'auto');
  const response = await fetch(url, { signal: AbortSignal.timeout(12000) });
  if (!response.ok) throw new Error(`Open-Meteo respondió ${response.status}.`);
  const raw: unknown = await response.json();
  if (!isRecord(raw) || !isRecord(raw.current) || !isRecord(raw.hourly) || !isRecord(raw.daily)) {
    throw new Error('Open-Meteo devolvió datos meteorológicos incompletos.');
  }
  const hourlyTimes = arrayField(raw.hourly, 'time');
  const hourlyTemperatures = arrayField(raw.hourly, 'temperature_2m');
  const hourlyRainProbabilities = arrayField(raw.hourly, 'precipitation_probability');
  const hourlyCodes = arrayField(raw.hourly, 'weather_code');
  const dailyDates = arrayField(raw.daily, 'time');
  const dailyCodes = arrayField(raw.daily, 'weather_code');
  const dailyHighs = arrayField(raw.daily, 'temperature_2m_max');
  const dailyLows = arrayField(raw.daily, 'temperature_2m_min');
  const dailyRainProbabilities = arrayField(raw.daily, 'precipitation_probability_max');
  if (!hourlyTimes || !hourlyTemperatures || !hourlyRainProbabilities || !hourlyCodes
    || !dailyDates || !dailyCodes || !dailyHighs || !dailyLows || !dailyRainProbabilities) {
    throw new Error('Open-Meteo devolvió datos meteorológicos incompletos.');
  }
  const timezone = typeof raw.timezone === 'string' ? raw.timezone : undefined;
  const localTimeParts = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(new Date());
  const localHour = `${localTimeParts.find((part) => part.type === 'year')?.value ?? ''}-${localTimeParts.find((part) => part.type === 'month')?.value ?? ''}-${localTimeParts.find((part) => part.type === 'day')?.value ?? ''}T${localTimeParts.find((part) => part.type === 'hour')?.value ?? ''}`;
  const current = raw.current;
  const temperature = current.temperature_2m;
  const feelsLike = current.apparent_temperature;
  const humidity = current.relative_humidity_2m;
  const wind = current.wind_speed_10m;
  const rain = current.precipitation;
  const currentCode = current.weather_code;
  if (typeof temperature !== 'number' || !Number.isFinite(temperature)
    || typeof feelsLike !== 'number' || !Number.isFinite(feelsLike)
    || typeof humidity !== 'number' || !Number.isFinite(humidity)
    || typeof wind !== 'number' || !Number.isFinite(wind)
    || typeof rain !== 'number' || !Number.isFinite(rain)
    || typeof currentCode !== 'number' || !Number.isFinite(currentCode)) {
    throw new Error('Open-Meteo devolvió valores actuales no válidos.');
  }
  const hourly = hourlyTimes.flatMap((time, index) => {
    const hourlyTemperature = hourlyTemperatures[index];
    const rainProbability = hourlyRainProbabilities[index];
    const code = hourlyCodes[index];
    return typeof time === 'string' && time.slice(0, 13) >= localHour
      && finiteNumber(hourlyTemperature)
      && finiteNumber(rainProbability) && finiteNumber(code)
      ? [{ time, temperature: hourlyTemperature, rainProbability, code }]
      : [];
  }).slice(0, 12);
  const daily = dailyDates.flatMap((date, index) => {
    const high = dailyHighs[index];
    const low = dailyLows[index];
    const rainProbability = dailyRainProbabilities[index];
    const code = dailyCodes[index];
    return typeof date === 'string' && finiteNumber(high) && finiteNumber(low)
      && finiteNumber(rainProbability) && finiteNumber(code)
      ? [{ date, high, low, rainProbability, code }]
      : [];
  });
  if (hourly.length === 0 || daily.length === 0) {
    throw new Error('Open-Meteo no devolvió previsiones horarias y diarias.');
  }
  return {
    status: 'ready',
    offline: false,
    fetchedAt: new Date().toISOString(),
    place: location.place ?? 'Ubicación actual',
    latitude: location.latitude,
    longitude: location.longitude,
    current: {
      code: currentCode,
      temperature,
      feelsLike,
      humidity,
      wind,
      rain,
    },
    hourly,
    daily,
  };
}

async function refreshWeather(location: LocationState, force = false): Promise<void> {
  if (weatherRequestInProgress || !weatherEnabled) return;
  const key = `${location.latitude},${location.longitude}`;
  if (!force && weatherRequestKey === key && lastWeather?.status === 'ready'
    && Date.now() - Date.parse(lastWeather.fetchedAt ?? '') < weatherRefreshInterval) return;
  weatherRequestInProgress = true;
  weatherRequestKey = key;
  try {
    const weather = await fetchWeather(location);
    if (!weatherEnabled || currentLocation.latitude !== location.latitude
      || currentLocation.longitude !== location.longitude) return;
    publishWeather(weather);
    try {
      await writeFile(join(app.getPath('userData'), 'weather-cache.json'), JSON.stringify(weather), 'utf8');
    } catch (error) {
      console.warn('No se pudo guardar la caché meteorológica:', error);
    }
  } catch (error) {
    console.warn('No se pudo actualizar el clima desde Open-Meteo:', error);
    if (!weatherEnabled || currentLocation.latitude !== location.latitude
      || currentLocation.longitude !== location.longitude) return;
    const cached = await loadWeatherCache();
    const matchesLocation = cached && typeof location.latitude === 'number'
      && typeof location.longitude === 'number'
      && typeof cached.latitude === 'number' && typeof cached.longitude === 'number'
      && Math.abs(cached.latitude - location.latitude) < 0.05
      && Math.abs(cached.longitude - location.longitude) < 0.05;
    if (matchesLocation) {
      publishWeather({ ...cached, offline: true, message: 'Sin conexión · mostrando el último dato guardado.' });
    } else {
      publishWeather({
        status: 'unavailable',
        offline: true,
        message: 'No se pudo conectar con el servicio meteorológico. Se reintentará automáticamente.',
      });
    }
  } finally {
    weatherRequestInProgress = false;
    if (weatherEnabled && currentLocation.status === 'ready'
      && weatherRequestKey !== `${currentLocation.latitude},${currentLocation.longitude}`) {
      void refreshWeather(currentLocation, true);
    }
  }
}

async function publishSystemMetrics(): Promise<void> {
  if (!systemMetricsEnabled || systemMetricsRequestInProgress || !mainWindow || mainWindow.isDestroyed()) return;
  systemMetricsRequestInProgress = true;
  try {
    const [cpu, load, memory, disks, battery, networkStats] = await Promise.all([
      si.cpu(),
      si.currentLoad(),
      si.mem(),
      si.fsSize(),
      si.battery(),
      si.networkStats(),
    ]);
    if (!systemMetricsEnabled || !mainWindow || mainWindow.isDestroyed()) return;
    if (disks.length === 0 || memory.total <= 0) throw new Error('No se encontraron volúmenes o memoria utilizables.');
    const systemDrive = process.env.SystemDrive?.toLowerCase();
    const disk = (systemDrive
      ? disks.find((entry) => entry.mount.toLowerCase().startsWith(systemDrive))
      : undefined) ?? disks.reduce((largest, current) => current.size > largest.size ? current : largest);
    const network = networkStats.find((entry) => entry.operstate === 'up' && entry.iface !== 'lo')
      ?? networkStats[0];
    const bytesToGiB = (bytes: number) => Number((bytes / 1024 ** 3).toFixed(1));
    const metrics: SystemMetrics = {
      capturedAt: new Date().toISOString(),
      online: network?.operstate === 'up',
      cpu: { usage: Number(load.currentLoad.toFixed(1)), cores: cpu.cores, model: cpu.brand.trim() },
      memory: {
        used: bytesToGiB(memory.used),
        total: bytesToGiB(memory.total),
        usage: Number((memory.used / memory.total * 100).toFixed(1)),
      },
      disk: {
        used: bytesToGiB(disk.used),
        total: bytesToGiB(disk.size),
        usage: Number(disk.use.toFixed(1)),
        mount: disk.mount,
      },
      battery: {
        available: battery.hasBattery,
        ...(battery.hasBattery ? {
          percent: battery.percent,
          charging: battery.isCharging,
          timeRemaining: battery.timeRemaining,
        } : {}),
      },
      network: {
        name: network?.iface ?? 'Sin interfaz activa',
        download: network ? Math.max(0, network.rx_sec) : 0,
        upload: network ? Math.max(0, network.tx_sec) : 0,
      },
    };
    mainWindow.webContents.send('aura:system-metrics', metrics);
  } catch (error) {
    console.error('No se pudo leer la telemetría del sistema:', error);
    mainWindow?.webContents.send(
      'aura:system-error',
      error instanceof Error ? error.message : String(error),
    );
  } finally {
    systemMetricsRequestInProgress = false;
  }
}

async function setDashboardModule(
  module: 'weather' | 'system',
  enabled: boolean,
  refreshIntervalMs = defaultSystemMetricsRefreshInterval,
): Promise<void> {
  if (module === 'weather') {
    weatherEnabled = enabled;
    if (weatherTimer) clearInterval(weatherTimer);
    weatherTimer = null;
    if (!enabled) return;
    const cached = await loadWeatherCache();
    if (cached) {
      lastWeather = cached;
      const hasCurrentLocation = currentLocation.status === 'ready';
      publishWeather({
        ...cached,
        offline: !hasCurrentLocation,
        message: hasCurrentLocation
          ? 'Actualizando datos meteorológicos…'
          : 'Último dato guardado · esperando la ubicación de Windows.',
      });
    } else {
      publishWeather({
        status: 'loading',
        offline: false,
        message: 'Esperando la ubicación de Windows para consultar el clima…',
      });
    }
    if (currentLocation.status === 'ready') void refreshWeather(currentLocation, true);
    weatherTimer = setInterval(() => {
      if (currentLocation.status === 'ready') void refreshWeather(currentLocation, true);
    }, weatherRefreshInterval);
    return;
  }
  if (refreshIntervalMs !== 5000 && refreshIntervalMs !== 15_000) {
    throw new RangeError('El intervalo de telemetría solicitado no está permitido.');
  }
  systemMetricsRefreshInterval = refreshIntervalMs;
  systemMetricsEnabled = enabled;
  if (systemMetricsTimer) clearInterval(systemMetricsTimer);
  systemMetricsTimer = null;
  if (enabled) {
    void publishSystemMetrics();
    systemMetricsTimer = setInterval(() => void publishSystemMetrics(), systemMetricsRefreshInterval);
  }
}

function isLocationStatus(value: unknown): value is LocationState['status'] {
  return value === 'starting' || value === 'searching' || value === 'ready'
    || value === 'permission-denied' || value === 'unavailable';
}

function parseLocationOutput(worker: ChildProcessWithoutNullStreams, chunk: Buffer): void {
  if (locationWorker !== worker) return;
  locationStdoutBuffer += chunk.toString('utf8');
  const lines = locationStdoutBuffer.split(/\r?\n/);
  locationStdoutBuffer = lines.pop() ?? '';
  for (const line of lines) {
    if (!line.trim()) continue;
    try {
      const event: unknown = JSON.parse(line);
      if (!isRecord(event) || !isRecord(event.location)
        || !isLocationStatus(event.location.status)) {
        throw new TypeError('El proceso de ubicación devolvió un estado no válido.');
      }
      const location: LocationState = {
        status: event.location.status,
        ...(event.location.status === 'ready' ? { source: 'windows' as const } : {}),
        ...(typeof event.location.message === 'string' ? { message: event.location.message } : {}),
        ...(typeof event.location.place === 'string' ? { place: event.location.place } : {}),
        ...(typeof event.location.latitude === 'number' ? { latitude: event.location.latitude } : {}),
        ...(typeof event.location.longitude === 'number' ? { longitude: event.location.longitude } : {}),
        ...(typeof event.location.accuracy === 'number' ? { accuracy: event.location.accuracy } : {}),
      };
      if (settings.manualLocation
        && (location.status !== 'ready'
          || typeof location.accuracy !== 'number'
          || location.accuracy > manualLocationMinimumAccuracy)) {
        publishManualLocation();
        continue;
      }
      if (location.status === 'ready') {
        if (typeof location.latitude !== 'number' || !Number.isFinite(location.latitude)
          || location.latitude < -90 || location.latitude > 90
          || typeof location.longitude !== 'number' || !Number.isFinite(location.longitude)
          || location.longitude < -180 || location.longitude > 180) {
          throw new TypeError('El proceso de ubicación devolvió coordenadas no válidas.');
        }
        if (typeof location.accuracy !== 'number' || location.accuracy > manualLocationMinimumAccuracy) {
          publishLocation({
            type: 'position',
            location: { ...location, place: 'Ubicación aproximada de Windows' },
          });
          continue;
        }
        publishLocation({ type: 'position', location: { ...location, place: undefined } });
        void resolveLocationPlace(worker, location.latitude, location.longitude);
      } else {
        publishLocation({ type: 'state', location });
        if (location.status === 'permission-denied' && !locationPermissionNoticeSent) {
          locationPermissionNoticeSent = true;
          speakLocationNotice('Jefe, necesito que actives la ubicación en tu PC.');
        }
      }
    } catch (error) {
      console.error('Respuesta inválida del servicio de ubicación:', error);
    }
  }
}

async function resolveLocationPlace(
  worker: ChildProcessWithoutNullStreams,
  latitude: number,
  longitude: number,
): Promise<void> {
  const key = `${latitude.toFixed(4)},${longitude.toFixed(4)}`;
  if (key === reverseGeocodeKey || locationWorker !== worker) return;
  reverseGeocodeKey = key;
  try {
    const url = new URL('https://photon.komoot.io/reverse/');
    url.searchParams.set('lat', latitude.toFixed(4));
    url.searchParams.set('lon', longitude.toFixed(4));
    url.searchParams.set('lang', 'es');
    const response = await fetch(url, { signal: AbortSignal.timeout(8000) });
    if (!response.ok) throw new Error(`El servicio de direcciones respondió ${response.status}.`);
    const data: unknown = await response.json();
    if (!isRecord(data) || !Array.isArray(data.features)
      || !isRecord(data.features[0]) || !isRecord(data.features[0].properties)) {
      throw new Error('El servicio de direcciones no devolvió un lugar.');
    }
    const properties = data.features[0].properties;
    const street = [properties.street, properties.housenumber]
      .filter((part): part is string => typeof part === 'string' && part.length > 0)
      .join(' ');
    const city = [properties.city, properties.town, properties.village, properties.locality]
      .find((part): part is string => typeof part === 'string' && part.length > 0);
    const place = [street, city ?? properties.state]
      .filter((part): part is string => typeof part === 'string' && part.length > 0)
      .join(', ');
    if (!place) throw new Error('No se encontró una dirección para esta ubicación.');
    if (locationWorker === worker && currentLocation.status === 'ready'
      && reverseGeocodeKey === key
      && currentLocation.latitude === latitude
      && currentLocation.longitude === longitude) {
      publishLocation({
        type: 'position',
        location: { ...currentLocation, place },
      });
    }
  } catch (error) {
    if (locationWorker === worker && reverseGeocodeKey === key
      && currentLocation.latitude === latitude
      && currentLocation.longitude === longitude) {
      reverseGeocodeKey = '';
      console.warn('No se pudo resolver el nombre de la ubicación:', error);
      publishLocation({
        type: 'position',
        location: { ...currentLocation, place: 'Dirección no disponible' },
      });
    }
  }
}

function speakLocationNotice(text: string): void {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    if (pendingVoiceNotices.length < 5) pendingVoiceNotices.push(text);
    return;
  }
  conversationWorker.stdin.write(`${JSON.stringify({ type: 'speak', text })}\n`);
}

function stopLocationTracking(): void {
  locationTrackingRequested = false;
  reverseGeocodeKey = '';
  const worker = locationWorker;
  locationWorker = null;
  locationStdoutBuffer = '';
  if (worker && !worker.killed) worker.kill();
}

function startLocationTracking(): void {
  locationTrackingRequested = true;
  locationPermissionNoticeSent = false;
  publishManualLocation();
  if (locationWorker && !locationWorker.killed) return;
  if (process.platform !== 'win32') {
    if (settings.manualLocation) return;
    publishLocation({
      type: 'state',
      location: {
        status: 'unavailable',
        message: 'La ubicación de Windows solo está disponible en este sistema operativo.',
      },
    });
    return;
  }
  if (!settings.manualLocation) {
    publishLocation({
      type: 'state',
      location: { status: 'starting', message: 'Conectando con la ubicación de Windows…' },
    });
  }
  locationStdoutBuffer = '';
  const encodedScript = Buffer.from(locationWatcherScript, 'utf16le').toString('base64');
  const worker = spawn('powershell.exe', [
    '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', encodedScript,
  ], {
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  locationWorker = worker;
  worker.stdin.end();
  worker.stdout.on('data', (chunk: Buffer) => parseLocationOutput(worker, chunk));
  worker.stderr.on('data', (chunk: Buffer) => {
    const detail = chunk.toString('utf8').trim();
    if (detail) console.error('[Aura ubicación]', detail);
  });
  worker.on('error', (error) => {
    if (locationWorker !== worker) return;
    locationWorker = null;
    if (settings.manualLocation) {
      publishManualLocation();
      console.error('Falló el servicio de ubicación de Windows; se conserva el respaldo manual:', error);
      return;
    }
    publishLocation({
      type: 'state',
      location: {
        status: 'unavailable',
        message: `No se pudo iniciar la ubicación de Windows: ${error.message}`,
      },
    });
  });
  worker.on('close', (code) => {
    if (locationWorker !== worker) return;
    locationWorker = null;
    if (locationTrackingRequested && !quitting) {
      if (settings.manualLocation) {
        publishManualLocation();
        return;
      }
      publishLocation({
        type: 'state',
        location: {
          status: 'unavailable',
          message: `El servicio de ubicación terminó (${code ?? 'sin código'}).`,
        },
      });
    }
  });
}

function launchConversationWorker(command: string, args: string[]): void {
  conversationStdoutBuffer = '';
  conversationReady = false;
  conversationWorker = spawn(command, args, {
    cwd: app.isPackaged ? process.resourcesPath : app.getAppPath(),
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  conversationWorker.stdout.on('data', parseConversationOutput);
  conversationWorker.stderr.on('data', (chunk: Buffer) => {
    const detail = chunk.toString('utf8').trim();
    if (detail) console.error('[Aura cerebro]', detail);
  });
  conversationWorker.on('error', (error) => {
    conversationWorker = null;
    conversationReady = false;
    failPendingIntegrationRequests(`El controlador de Aura terminó inesperadamente: ${error.message}`);
    failPendingIntegrationTaskRequests(`El controlador de Aura terminó inesperadamente: ${error.message}`);
    failPendingAutomationRequests(`El controlador de Aura terminó inesperadamente: ${error.message}`);
    failPendingStreamingCredentialRequests(
      `El controlador de Aura terminó inesperadamente: ${error.message}`);
    pendingConversationMessages.splice(0);
    pendingVoiceNotices.splice(0);
    mainWindow?.webContents.send('aura:conversation-event', {
      type: 'error',
      text: `No se pudo iniciar el cerebro de Aura: ${error.message}`,
    });
    scheduleConversationRestart(error.message);
  });
  conversationWorker.on('close', (code) => {
    conversationWorker = null;
    conversationReady = false;
    failPendingIntegrationRequests(`El servicio de conversación terminó (${code ?? 'sin código'}).`);
    failPendingIntegrationTaskRequests(`El servicio de conversación terminó (${code ?? 'sin código'}).`);
    failPendingAutomationRequests(`El servicio de conversación terminó (${code ?? 'sin código'}).`);
    failPendingStreamingCredentialRequests(
      `El servicio de conversación terminó (${code ?? 'sin código'}).`);
    pendingVoiceNotices.splice(0);
    if (!quitting) {
      mainWindow?.webContents.send('aura:conversation-event', {
        type: 'error',
        text: `El servicio de conversación terminó (${code ?? 'sin código'}).`,
      });
      scheduleConversationRestart(`cierre del proceso (${code ?? 'sin código'})`);
    }
  });
}

function startConversationWorker(): void {
  if (conversationRestartTimer !== null) {
    clearTimeout(conversationRestartTimer);
    conversationRestartTimer = null;
  }
  const executable = app.isPackaged
    ? join(process.resourcesPath, 'aura-controller-worker.exe')
    : pythonExecutable();
  const script = join(app.getAppPath(), 'electron', 'main', 'aura-controller-worker.py');
  const args = app.isPackaged ? [] : [script];
  void fileExists(executable).then((exists) => {
    if (!exists && !app.isPackaged && !process.env.AURA_PYTHON) {
      launchConversationWorker('python', [script]);
      return;
    }
    if (!exists) throw new Error('No encuentro el proceso local del cerebro de Aura.');
    launchConversationWorker(executable, args);
  }).catch((error: unknown) => {
    pendingConversationMessages.splice(0);
    pendingVoiceNotices.splice(0);
    mainWindow?.webContents.send('aura:conversation-event', {
      type: 'error',
      text: error instanceof Error ? error.message : String(error),
    });
  });
}

async function setMicrophoneMuted(muted: boolean): Promise<DesktopState> {
  const previous = settings.microphoneMuted;
  settings.microphoneMuted = muted;
  try {
    await saveSettings();
  } catch (error) {
    settings.microphoneMuted = previous;
    throw error;
  }
  if (muted) {
    cancelVoiceEnrollment();
    cancelVoiceChallenge();
    await stopWakeWorker();
    setStatus('muted', 'El micrófono está silenciado.');
  } else {
    await startWakeWorker();
  }
  return currentState();
}

async function settingsPath(): Promise<string> {
  const directory = app.getPath('userData');
  await mkdir(directory, { recursive: true });
  return join(directory, 'settings.json');
}

function preferencesSnapshot(): DesktopPreferences {
  const { launchAtLogin: _launchAtLogin, microphoneMuted: _microphoneMuted, ...preferences } = settings;
  return preferences;
}

async function setMediaWidgetPlacement(
  placement: DesktopPreferences['mediaWidgetPlacement'],
): Promise<void> {
  const previous = settings.mediaWidgetPlacement;
  settings.mediaWidgetPlacement = placement;
  try {
    await saveSettings();
  } catch (error) {
    settings.mediaWidgetPlacement = previous;
    throw error;
  }
  positionMediaWidget(placement);
  broadcastPreferences();
}

function isValidWakeWord(value: unknown): value is string {
  return typeof value === 'string'
    && value.trim().length >= 2 && value.trim().length <= 24
    && /^[\p{L}\d][\p{L}\d -]*$/u.test(value.trim());
}

function parseManualLocation(value: unknown): ManualLocation | null {
  if (value === undefined || value === null) return null;
  if (!isRecord(value)
    || !finiteNumber(value.latitude)
    || value.latitude < -90 || value.latitude > 90
    || !finiteNumber(value.longitude)
    || value.longitude < -180 || value.longitude > 180
    || typeof value.place !== 'string'
    || value.place.trim().length < 2 || value.place.length > 120
    || !finiteNumber(value.accuracy)
    || value.accuracy < 100 || value.accuracy > 100_000) {
    throw new TypeError('La ubicación manual no es válida.');
  }
  return {
    latitude: value.latitude,
    longitude: value.longitude,
    place: value.place.trim(),
    accuracy: value.accuracy,
  };
}

function validatePreferences(value: unknown): DesktopPreferences {
  if (!isRecord(value)) throw new TypeError('Las preferencias deben ser un objeto.');
  if (!isValidWakeWord(value.wakeWord)) {
    throw new TypeError('La palabra de activación debe tener entre 2 y 24 letras.');
  }
  if (value.voiceInputMode !== 'wake_word' && value.voiceInputMode !== 'push_to_talk') {
    throw new TypeError('El modo de entrada de voz seleccionado no es válido.');
  }
  if (value.personality !== 'casual' && value.personality !== 'formal' && value.personality !== 'playful') {
    throw new TypeError('La personalidad seleccionada no es válida.');
  }
  if (typeof value.systemPrompt !== 'string' || value.systemPrompt.length > 4000) {
    throw new TypeError('El prompt debe ser texto de hasta 4000 caracteres.');
  }
  if (value.voiceEngine !== 'edge' && value.voiceEngine !== 'kokoro' && value.voiceEngine !== 'sapi') {
    throw new TypeError('El motor de voz seleccionado no es válido.');
  }
  const voiceOptions: Record<DesktopPreferences['voiceEngine'], ReadonlySet<string>> = {
    edge: new Set(['es-ES-ElviraNeural', 'es-ES-AlvaroNeural', 'es-MX-DaliaNeural', 'es-MX-JorgeNeural']),
    kokoro: new Set(['ef_dora', 'em_alex', 'em_santa']),
    sapi: new Set(['', 'default']),
  };
  if (typeof value.voiceId !== 'string' || !voiceOptions[value.voiceEngine].has(value.voiceId)) {
    throw new TypeError('La voz seleccionada no es compatible con el motor.');
  }
  if (value.speechLanguage !== 'es' && value.speechLanguage !== 'en'
    && value.speechLanguage !== 'auto') {
    throw new TypeError('El idioma de transcripción no es válido.');
  }
  if (typeof value.speechRate !== 'number' || !Number.isFinite(value.speechRate)
    || value.speechRate < 0.5 || value.speechRate > 2) {
    throw new TypeError('La velocidad de voz debe estar entre 0,5 y 2.');
  }
  if (typeof value.speechVolume !== 'number' || !Number.isFinite(value.speechVolume)
    || value.speechVolume < 0 || value.speechVolume > 1) {
    throw new TypeError('El volumen de voz debe estar entre 0 y 100 %.');
  }
  if (typeof value.microphoneDevice !== 'string' || value.microphoneDevice.length > 120) {
    throw new TypeError('El nombre del micrófono no puede superar 120 caracteres.');
  }
  if (typeof value.accentColor !== 'string' || !/^#[0-9a-f]{6}$/i.test(value.accentColor)) {
    throw new TypeError('El color de acento debe ser hexadecimal #RRGGBB.');
  }
  if (typeof value.animationIntensity !== 'number' || !Number.isInteger(value.animationIntensity)
    || value.animationIntensity < 0 || value.animationIntensity > 100) {
    throw new TypeError('La intensidad de animación debe estar entre 0 y 100.');
  }
  if (value.animationStyle !== 'reactor' && value.animationStyle !== 'rings'
    && value.animationStyle !== 'waveform' && value.animationStyle !== 'waves'
    && value.animationStyle !== 'orb' && value.animationStyle !== 'hologram') {
    throw new TypeError('El estilo de animación seleccionado no es válido.');
  }
  if (typeof value.lowPowerMode !== 'boolean'
    || typeof value.closeToTray !== 'boolean'
    || typeof value.speakingOverlayEnabled !== 'boolean') {
    throw new TypeError('La configuración de energía o cierre no es válida.');
  }
  if (value.mediaWidgetPlacement !== 'desktop' && value.mediaWidgetPlacement !== 'taskbar') {
    throw new TypeError('La ubicación del widget multimedia no es válida.');
  }
  if (value.reminderNotifier !== 'existing' && value.reminderNotifier !== 'aura'
    && value.reminderNotifier !== 'ticktick') {
    throw new TypeError('El notificador de recordatorios seleccionado no es válido.');
  }
  if (typeof value.wakeHotkey !== 'string' || !allowedHotkeys.has(value.wakeHotkey)) {
    throw new TypeError('El atajo seleccionado no está disponible.');
  }
  if (value.aiProvider !== 'groq' && value.aiProvider !== 'openrouter'
    && value.aiProvider !== 'local') {
    throw new TypeError('El proveedor de IA seleccionado no es válido.');
  }
  if (typeof value.groqModel !== 'string' || value.groqModel.length > 120
    || typeof value.openrouterModel !== 'string' || value.openrouterModel.length > 120
    || typeof value.localModelUrl !== 'string' || value.localModelUrl.length > 256
    || typeof value.localModel !== 'string' || value.localModel.length > 120) {
    throw new TypeError('La dirección o el modelo local no son válidos.');
  }
  if (!isRecord(value.modules)
    || typeof value.modules.map !== 'boolean'
    || typeof value.modules.weather !== 'boolean'
    || typeof value.modules.system !== 'boolean') {
    throw new TypeError('La configuración de módulos no es válida.');
  }
  const manualLocation = parseManualLocation(value.manualLocation);
  const modules = value.modules;
  return {
    assistantName: 'Aura',
    wakeWord: value.wakeWord.trim(),
    voiceInputMode: value.voiceInputMode,
    personality: value.personality,
    systemPrompt: value.systemPrompt.trim(),
    voiceEngine: value.voiceEngine,
    voiceId: value.voiceId,
    speechLanguage: value.speechLanguage,
    speechRate: value.speechRate,
    speechVolume: value.speechVolume,
    speakingOverlayEnabled: value.speakingOverlayEnabled,
    microphoneDevice: value.microphoneDevice.trim(),
    accentColor: value.accentColor.toLowerCase(),
    animationIntensity: value.animationIntensity,
    animationStyle: value.animationStyle,
    lowPowerMode: value.lowPowerMode,
    wakeHotkey: value.wakeHotkey,
    closeToTray: value.closeToTray,
    mediaWidgetPlacement: value.mediaWidgetPlacement,
    reminderNotifier: value.reminderNotifier,
    manualLocation,
    modules: {
      map: modules.map === true,
      weather: modules.weather === true,
      system: modules.system === true,
    },
    aiProvider: value.aiProvider,
    groqModel: value.groqModel.trim(),
    openrouterModel: value.openrouterModel.trim(),
    localModelUrl: value.localModelUrl.trim(),
    localModel: value.localModel.trim(),
  };
}

function loadPreferences(parsed: Record<string, unknown>): DesktopPreferences {
  const candidate: Record<string, unknown> = {
    ...defaultSettings,
    ...parsed,
    modules: isRecord(parsed.modules) ? { ...defaultSettings.modules, ...parsed.modules } : defaultSettings.modules,
  };
  const preferences = { ...candidate };
  delete preferences.launchAtLogin;
  delete preferences.microphoneMuted;
  try {
    return validatePreferences(preferences);
  } catch (error) {
    console.warn('Se ignoraron preferencias inválidas de Aura:', error);
    return { ...defaultSettings, modules: { ...defaultSettings.modules } };
  }
}

async function loadSettings(): Promise<void> {
  const path = await settingsPath();
  try {
    const parsed: unknown = JSON.parse(await readFile(path, 'utf8'));
    if (!isRecord(parsed)) throw new Error('El archivo de configuración no contiene un objeto.');
    const preferences = loadPreferences(parsed);
    settings = {
      ...defaultSettings,
      ...preferences,
      launchAtLogin: typeof parsed.launchAtLogin === 'boolean' ? parsed.launchAtLogin : false,
      microphoneMuted: typeof parsed.microphoneMuted === 'boolean' ? parsed.microphoneMuted : false,
      streamerWatchers: readStreamerWatchers(parsed.streamerWatchers),
    };
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
      settings = { ...defaultSettings };
      return;
    }
    throw error;
  }
}

async function saveSettings(): Promise<void> {
  const path = await settingsPath();
  const temporary = `${path}.tmp`;
  await writeFile(temporary, `${JSON.stringify(settings, null, 2)}\n`, 'utf8');
  await rename(temporary, path);
}

function getStreamerWatchers(): StreamerWatcher[] {
  return settings.streamerWatchers.map((watcher) => ({ ...watcher }));
}

async function addStreamerWatcher(watcher: unknown): Promise<StreamerWatcher[]> {
  const normalized = normalizeStreamerWatcher(watcher);
  if (!normalized) {
    throw new TypeError('El vigilante debe incluir plataforma y username válidos.');
  }
  const next = readStreamerWatchers([...settings.streamerWatchers, normalized]);
  settings.streamerWatchers = next;
  await saveSettings();
  return getStreamerWatchers();
}

async function removeStreamerWatcher(platform: unknown, username: unknown): Promise<StreamerWatcher[]> {
  if (!isStreamerPlatform(platform) || typeof username !== 'string') {
    throw new TypeError('El vigilante a eliminar no es válido.');
  }
  const trimmed = username.trim();
  settings.streamerWatchers = settings.streamerWatchers.filter(
    (watcher) => !(watcher.platform === platform && watcher.username === trimmed),
  );
  await saveSettings();
  return getStreamerWatchers();
}

function getApiKeyStatus(): ApiKeyStatus {
  return {
    groq: Boolean(encryptedApiKeys.groq),
    openrouter: Boolean(encryptedApiKeys.openrouter),
  };
}

async function apiKeysPath(): Promise<string> {
  const directory = app.getPath('userData');
  await mkdir(directory, { recursive: true });
  return join(directory, 'encrypted-api-keys.json');
}

async function voiceProfilePath(): Promise<string> {
  const directory = app.getPath('userData');
  await mkdir(directory, { recursive: true });
  return join(directory, 'encrypted-voice-profile.json');
}

async function auraCredentialPath(): Promise<string> {
  const directory = app.getPath('userData');
  await mkdir(directory, { recursive: true });
  return join(directory, 'encrypted-aura-access.json');
}

async function encryptStoredValue(value: string): Promise<string> {
  return (await safeStorage.encryptStringAsync(value)).toString('base64');
}

async function decryptStoredValue(ciphertext: string): Promise<{
  value: string;
  ciphertext: string;
}> {
  const decrypted = await safeStorage.decryptStringAsync(
    Buffer.from(ciphertext, 'base64'));
  return {
    value: decrypted.result,
    ciphertext: decrypted.shouldReEncrypt
      ? await encryptStoredValue(decrypted.result)
      : ciphertext,
  };
}

async function writeEncryptedRecord(path: string, value: unknown): Promise<void> {
  const temporary = `${path}.tmp`;
  await writeFile(temporary, `${JSON.stringify(value)}\n`, 'utf8');
  await rename(temporary, path);
}

async function persistAuraCredential(credential: AuraAccessCredential): Promise<void> {
  if (!await safeStorage.isAsyncEncryptionAvailable()) {
    throw new Error('El almacenamiento cifrado de Windows no está disponible para la contraseña de Aura.');
  }
  const path = await auraCredentialPath();
  const encrypted = await encryptStoredValue(JSON.stringify(credential));
  await writeEncryptedRecord(path, { version: 1, credential: encrypted });
}

async function loadAuraCredential(): Promise<void> {
  const path = await auraCredentialPath();
  let contents: string;
  try {
    contents = await readFile(path, 'utf8');
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return;
    throw new Error('No se pudo leer la credencial cifrada de Aura.', { cause: error });
  }
  if (!await safeStorage.isAsyncEncryptionAvailable()) {
    publishVoiceIdentityStatus({
      state: 'error',
      samplesCollected: 0,
      message: 'Windows no ofrece almacenamiento cifrado para la contraseña de Aura.',
    });
    return;
  }
  try {
    const stored: unknown = JSON.parse(contents);
    if (!isRecord(stored) || stored.version !== 1 || typeof stored.credential !== 'string'
      || stored.credential.length > 4096) {
      throw new Error('El archivo cifrado de la contraseña tiene un formato no válido.');
    }
    const decrypted = await decryptStoredValue(stored.credential);
    const parsed: unknown = JSON.parse(decrypted.value);
    if (!isRecord(parsed) || parsed.version !== 1
      || typeof parsed.salt !== 'string' || !/^[a-f\d]{32}$/i.test(parsed.salt)
      || typeof parsed.hash !== 'string' || !/^[a-f\d]{128}$/i.test(parsed.hash)
      || typeof parsed.locked !== 'boolean') {
      throw new Error('La credencial descifrada de Aura tiene un formato no válido.');
    }
    if (decrypted.ciphertext !== stored.credential) {
      await writeEncryptedRecord(path, {
        version: 1,
        credential: decrypted.ciphertext,
      });
    }
    accessCredential = {
      version: 1,
      salt: parsed.salt,
      hash: parsed.hash,
      locked: parsed.locked,
    };
    accessLocked = parsed.locked;
    publishVoiceIdentityStatus({
      state: accessLocked ? 'locked' : 'not-enrolled',
      samplesCollected: 0,
      message: accessLocked
        ? 'Aura quedó bloqueada. Introduce tu contraseña personal para continuar.'
        : 'Contraseña propia de Aura disponible en este equipo.',
    });
  } catch (error) {
    console.error('No se pudo abrir la contraseña cifrada de Aura:', error);
    publishVoiceIdentityStatus({
      state: 'error',
      samplesCollected: 0,
      message: 'No se pudo abrir la contraseña cifrada de Aura. Revisa los datos locales de la aplicación.',
    });
  }
}

async function setAuraPassword(password: string): Promise<void> {
  if (accessLocked) throw new Error('Desbloquea Aura antes de cambiar su contraseña.');
  if (accessCredential) throw new Error('La contraseña de Aura ya está configurada.');
  const byteLength = Buffer.byteLength(password, 'utf8');
  if (password.length < 8 || password.length > 128 || byteLength > 256 || password.trim().length === 0) {
    throw new TypeError('Usa una contraseña de Aura de 8 a 128 caracteres, que no sea solo espacios.');
  }
  const salt = randomBytes(16);
  const credential: AuraAccessCredential = {
    version: 1,
    salt: salt.toString('hex'),
    hash: scryptSync(password, salt, 64, { N: 32_768, maxmem: 64 * 1024 * 1024 }).toString('hex'),
    locked: false,
  };
  await persistAuraCredential(credential);
  accessCredential = credential;
  publishVoiceIdentityStatus({
    state: voiceProfile ? 'enrolled' : 'not-enrolled',
    samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
    message: 'Contraseña propia de Aura configurada y cifrada en este equipo.',
  });
}

async function grantAuraAccess(message: string, command?: string): Promise<void> {
  if (accessLocked && accessCredential) {
    const unlockedCredential = { ...accessCredential, locked: false };
    await persistAuraCredential(unlockedCredential);
    accessCredential = unlockedCredential;
  }
  accessLocked = false;
  passwordFailures = 0;
  passwordCooldownUntil = 0;
  publishVoiceIdentityStatus({
    state: voiceProfile ? 'enrolled' : 'not-enrolled',
    samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
    message,
  });
  welcomeVerifiedUser(command);
}

async function unlockAuraWithPassword(password: string): Promise<void> {
  if (!accessLocked) return;
  if (!accessCredential) throw new Error('La contraseña de Aura aún no está configurada.');
  if (Date.now() < passwordCooldownUntil) {
    const seconds = Math.ceil((passwordCooldownUntil - Date.now()) / 1000);
    throw new Error(`Espera ${seconds} segundos antes de volver a intentarlo.`);
  }
  if (typeof password !== 'string' || password.length > 128) {
    throw new TypeError('La contraseña introducida no es válida.');
  }
  const expected = Buffer.from(accessCredential.hash, 'hex');
  const actual = scryptSync(password, Buffer.from(accessCredential.salt, 'hex'), expected.length, {
    N: 32_768,
    maxmem: 64 * 1024 * 1024,
  });
  if (!timingSafeEqual(expected, actual)) {
    passwordFailures += 1;
    if (passwordFailures >= 5) {
      passwordFailures = 0;
      passwordCooldownUntil = Date.now() + 60_000;
      publishVoiceIdentityStatus({
        state: 'locked',
        samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
        message: 'Demasiados intentos. Aura pausó la contraseña por 60 segundos.',
      });
      throw new Error('Demasiados intentos. Espera 60 segundos para volver a probar.');
    }
    const attemptsLeft = 5 - passwordFailures;
    publishVoiceIdentityStatus({
      state: 'locked',
      samplesCollected: voiceProfile ? voiceEnrollmentSampleCount : 0,
      message: `Contraseña incorrecta. Quedan ${attemptsLeft} intentos antes de una pausa de 60 segundos.`,
    });
    throw new Error(`Contraseña incorrecta. Quedan ${attemptsLeft} intentos.`);
  }
  await grantAuraAccess('Aura desbloqueada con tu contraseña personal.');
}

async function loadVoiceProfile(): Promise<void> {
  const path = await voiceProfilePath();
  let contents: string;
  try {
    contents = await readFile(path, 'utf8');
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return;
    throw new Error('No se pudo leer el perfil cifrado de voz.', { cause: error });
  }
  if (!await safeStorage.isAsyncEncryptionAvailable()) {
    publishVoiceIdentityStatus({
      state: 'error',
      samplesCollected: 0,
      message: 'Windows no ofrece almacenamiento cifrado para desbloquear tu perfil de voz.',
    });
    return;
  }
  try {
    const stored: unknown = JSON.parse(contents);
    if (!isRecord(stored) || stored.version !== 1 || typeof stored.profile !== 'string'
      || stored.profile.length > 16_384) {
      throw new Error('El archivo del perfil cifrado tiene un formato no válido.');
    }
    const decrypted = await decryptStoredValue(stored.profile);
    voiceProfile = validateVoiceProfile(JSON.parse(decrypted.value) as unknown);
    if (decrypted.ciphertext !== stored.profile) {
      await writeEncryptedRecord(path, {
        version: 1,
        profile: decrypted.ciphertext,
      });
    }
    publishVoiceIdentityStatus({
      state: 'enrolled',
      samplesCollected: voiceEnrollmentSampleCount,
      message: 'Tu perfil local cifrado está activo.',
    });
  } catch (error) {
    console.error('No se pudo descifrar el perfil de identidad de voz:', error);
    publishVoiceIdentityStatus({
      state: 'error',
      samplesCollected: 0,
      message: 'No se pudo abrir tu perfil de voz. Vuelve a registrarlo desde Personalización.',
    });
  }
}

async function saveVoiceProfile(profile: VoiceProfile): Promise<void> {
  if (!await safeStorage.isAsyncEncryptionAvailable()) {
    throw new Error('Windows no ofrece almacenamiento cifrado para guardar tu perfil de voz.');
  }
  const path = await voiceProfilePath();
  const encrypted = await encryptStoredValue(JSON.stringify(profile));
  await writeEncryptedRecord(path, { version: 1, profile: encrypted });
}

function cancelVoiceChallenge(): void {
  if (voiceChallengeTimer !== null) clearTimeout(voiceChallengeTimer);
  if (voiceChallengePromptWatchdog !== null) clearTimeout(voiceChallengePromptWatchdog);
  voiceChallengeTimer = null;
  voiceChallengePromptWatchdog = null;
  voiceChallengeWords = [];
  voiceChallengeAttempts = 0;
  voiceChallengePromptPending = false;
  if (wakeWorker && !wakeWorker.killed && !wakeWorker.stdin.destroyed) {
    wakeWorker.stdin.write('voice-cancel\n');
  }
}

function normalizeChallengeText(text: string): string[] {
  return text.toLocaleLowerCase('es-CL')
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .match(/[\p{L}\d]+/gu) ?? [];
}

function containsChallengeWords(text: string): boolean {
  const transcript = normalizeChallengeText(text);
  let nextWord = 0;
  for (const token of transcript) {
    if (token === voiceChallengeWords[nextWord]) nextWord += 1;
    if (nextWord === voiceChallengeWords.length) return true;
  }
  return false;
}

function speakVoicePrompt(text: string): boolean {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) return false;
  conversationWorker.stdin.write(`${JSON.stringify({ type: 'speak', text })}\n`);
  return true;
}

function startVoiceChallengeTimeout(): void {
  if (voiceChallengeTimer !== null) return;
  voiceChallengeTimer = setTimeout(() => {
    voiceChallengeTimer = null;
    void lockAura();
  }, voiceChallengeTimeoutMs);
}

function finishVoiceChallengePrompt(): void {
  if (!voiceChallengePromptPending) return;
  voiceChallengePromptPending = false;
  if (voiceChallengePromptWatchdog !== null) clearTimeout(voiceChallengePromptWatchdog);
  voiceChallengePromptWatchdog = null;
  startVoiceChallengeTimeout();
}

function issueVoiceChallengePrompt(retry: boolean): void {
  if (!wakeWorker || wakeWorker.killed || wakeWorker.stdin.destroyed) return;
  if (retry && voiceChallengeTimer !== null) {
    clearTimeout(voiceChallengeTimer);
    voiceChallengeTimer = null;
  }
  wakeWorker.stdin.write('voice-verify\n');
  const phrase = voiceChallengeWords.join(', ');
  const fullPhrase = `Soy el usuario autorizado de Aura y confirmo mi identidad. Mis palabras son: ${phrase}.`;
  const prompt = retry
    ? `No te escuché con claridad. Repite esta frase completa: ${fullPhrase}`
    : `No pude verificar tu voz. Para confirmar tu identidad, repite esta frase completa: ${fullPhrase}`;
  publishVoiceIdentityStatus({
    state: accessLocked ? 'locked' : 'verifying',
    samplesCollected: voiceEnrollmentSampleCount,
    message: accessLocked ? 'Aura sigue bloqueada. Puedes repetir la comprobación de voz o escribir tu contraseña de Aura.' : prompt,
  });
  voiceChallengePromptPending = speakVoicePrompt(prompt);
  if (voiceChallengePromptPending) {
    voiceChallengePromptWatchdog = setTimeout(() => {
      voiceChallengePromptWatchdog = null;
      finishVoiceChallengePrompt();
    }, 15000);
  } else {
    startVoiceChallengeTimeout();
  }
}

async function lockAura(): Promise<void> {
  cancelVoiceChallenge();
  if (!accessCredential) {
    publishVoiceIdentityStatus({
      state: 'error',
      samplesCollected: voiceEnrollmentSampleCount,
      message: 'Configura una contraseña de Aura en Personalización antes de activar la defensa por voz.',
    });
    return;
  }
  accessLocked = true;
  voiceSessionVerified = false;
  hideTasksHud();
  showControlPanel();
  publishVoiceIdentityStatus({
    state: 'locked',
    samplesCollected: voiceEnrollmentSampleCount,
    message: 'Aura está bloqueada. Escribe tu contraseña de Aura o vuelve a verificar tu voz.',
  });
  const lockedCredential = { ...accessCredential, locked: true };
  try {
    await persistAuraCredential(lockedCredential);
    accessCredential = lockedCredential;
  } catch (error) {
    console.error('No se pudo persistir el bloqueo de Aura:', error);
    publishVoiceIdentityStatus({
      state: 'locked',
      samplesCollected: voiceEnrollmentSampleCount,
      message: 'Aura está bloqueada en esta sesión, pero no pudo guardar el bloqueo cifrado.',
    });
  }
}

function beginVoiceChallenge(): void {
  if (!voiceProfile) {
    publishVoiceIdentityStatus({
      state: 'not-enrolled',
      samplesCollected: 0,
      message: 'Registra tu voz para activar la verificación de identidad.',
    });
    return;
  }
  if (!voiceModelAvailable || !wakeWorker || wakeWorker.killed) {
    publishVoiceIdentityStatus({
      state: 'unavailable',
      samplesCollected: voiceEnrollmentSampleCount,
      message: 'La verificación de voz no está disponible. No se ejecutó el comando.',
    });
    return;
  }
  if (!accessCredential) {
    showControlPanel();
    publishVoiceIdentityStatus({
      state: 'error',
      samplesCollected: voiceEnrollmentSampleCount,
      message: 'Configura una contraseña de Aura en Personalización para activar la defensa por voz.',
    });
    speakVoicePrompt('Jefe, configura primero tu contraseña de Aura en Personalización.');
    return;
  }
  if (voiceChallengeTimer !== null) return;
  const selected: string[] = [];
  while (selected.length < 3) {
    const word = voiceChallengeWordPool[randomInt(voiceChallengeWordPool.length)];
    if (!selected.includes(word)) selected.push(word);
  }
  voiceChallengeWords = selected;
  voiceChallengeAttempts = 0;
  issueVoiceChallengePrompt(false);
  showControlPanel();
}

async function handleVoiceVerification(text: string, embedding: unknown, frames: unknown): Promise<void> {
  if (voiceChallengeTimer === null) return;
  if (containsChallengeWords(text) && voiceProfileMatches(embedding, frames)) {
    cancelVoiceChallenge();
    if (accessLocked) {
      await grantAuraAccess('Identidad confirmada por voz. Aura está desbloqueada.');
    } else {
      publishVoiceIdentityStatus({
        state: 'enrolled',
        samplesCollected: voiceEnrollmentSampleCount,
        message: 'Voz confirmada. Aura está lista.',
      });
      welcomeVerifiedUser();
    }
    return;
  }
  voiceChallengeAttempts += 1;
  if (voiceChallengeAttempts < 2) {
    issueVoiceChallengePrompt(true);
  } else {
    publishVoiceIdentityStatus({
      state: accessLocked ? 'locked' : 'verifying',
      samplesCollected: voiceEnrollmentSampleCount,
      message: accessLocked
        ? 'No pude verificar esa voz. Aura sigue bloqueada; usa tu contraseña de Aura o repite el reto.'
        : 'Aún no pude confirmar tu voz. Aura se bloqueará si no se verifica antes de que termine el tiempo.',
    });
  }
}

async function startVoiceEnrollment(): Promise<void> {
  if (accessLocked) throw new Error('Desbloquea Aura antes de registrar una voz.');
  if (!accessCredential) throw new Error('Configura primero una contraseña propia de Aura.');
  if (settings.microphoneMuted) throw new Error('Activa el micrófono antes de registrar tu voz.');
  if (!voiceModelAvailable) throw new Error('El modelo local de identidad de voz aún no está listo.');
  if (!wakeWorker || wakeWorker.killed || wakeWorker.stdin.destroyed) {
    throw new Error('El proceso de escucha no está disponible; revisa el estado del micrófono.');
  }
  cancelVoiceChallenge();
  voiceEnrollmentSamples = [];
  if (voiceEnrollmentTimer !== null) clearTimeout(voiceEnrollmentTimer);
  voiceEnrollmentTimer = setTimeout(() => {
    voiceEnrollmentTimer = null;
    voiceEnrollmentSamples = [];
    wakeWorker?.stdin.write('voice-cancel\n');
    publishVoiceIdentityStatus({
      state: voiceProfile ? 'enrolled' : 'error',
      samplesCollected: 0,
      message: 'El registro expiró. Vuelve a intentarlo en un lugar silencioso.',
    });
  }, 120_000);
  wakeWorker.stdin.write('voice-enroll\n');
  publishVoiceIdentityStatus({
    state: 'enrolling',
    samplesCollected: 0,
    message: `Di ${voiceEnrollmentSampleCount} frases distintas de unos 4 segundos, en un lugar silencioso.`,
  });
}

function cancelVoiceEnrollment(): void {
  if (voiceEnrollmentTimer !== null) clearTimeout(voiceEnrollmentTimer);
  voiceEnrollmentTimer = null;
  voiceEnrollmentSamples = [];
  wakeWorker?.stdin.write('voice-cancel\n');
  publishVoiceIdentityStatus(voiceProfile
    ? { state: 'enrolled', samplesCollected: voiceEnrollmentSampleCount, message: 'Se conservó tu perfil de voz anterior.' }
    : { state: 'not-enrolled', samplesCollected: 0, message: 'Registro de voz cancelado.' });
}

async function deleteVoiceIdentity(): Promise<void> {
  if (accessLocked) throw new Error('Desbloquea Aura antes de borrar los datos de identidad.');
  cancelVoiceEnrollment();
  cancelVoiceChallenge();
  for (const path of [await voiceProfilePath(), await auraCredentialPath()]) {
    try {
      await unlink(path);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {
        throw new Error('No se pudieron borrar los datos de identidad de Aura.', { cause: error });
      }
    }
  }
  voiceProfile = null;
  accessCredential = null;
  accessLocked = false;
  voiceSessionVerified = false;
  publishVoiceIdentityStatus({
    state: 'not-enrolled',
    samplesCollected: 0,
    message: 'Perfil de voz y contraseña de Aura eliminados de este equipo.',
  });
}

async function loadApiKeys(): Promise<void> {
  if (!await safeStorage.isAsyncEncryptionAvailable()) {
    throw new Error('Windows no ofrece almacenamiento cifrado seguro para las claves de API.');
  }
  const path = await apiKeysPath();
  let parsed: unknown;
  try {
    parsed = JSON.parse(await readFile(path, 'utf8'));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return;
    throw new Error('No se pudo leer el archivo cifrado de claves de API.', { cause: error });
  }
  if (!isRecord(parsed) || parsed.version !== 1 || !isRecord(parsed.keys)) {
    throw new Error('El archivo cifrado de claves de API tiene un formato no válido.');
  }
  let reencrypted = false;
  for (const provider of llmProviders) {
    if (Array.isArray(parsed.deleted) && parsed.deleted.includes(provider)) {
      deletedApiKeys.add(provider);
    }
    const ciphertext = parsed.keys[provider];
    if (ciphertext === undefined) continue;
    if (typeof ciphertext !== 'string' || ciphertext.length > 8192) {
      throw new Error(`La clave cifrada de ${provider} tiene un formato no válido.`);
    }
    try {
      const decrypted = await decryptStoredValue(ciphertext);
      const plaintext = decrypted.value;
      if (plaintext.length < 8 || plaintext.length > 512) {
        throw new Error('La longitud descifrada no es válida.');
      }
      encryptedApiKeys[provider] = decrypted.ciphertext;
      apiKeys[provider] = plaintext;
      reencrypted ||= decrypted.ciphertext !== ciphertext;
    } catch (error) {
      throw new Error(`No se pudo descifrar la clave guardada de ${provider}.`, { cause: error });
    }
  }
  if (reencrypted) await saveApiKeys();
}

async function saveApiKeys(): Promise<void> {
  const path = await apiKeysPath();
  const temporary = `${path}.tmp`;
  const serialized = JSON.stringify({
    version: 1,
    keys: encryptedApiKeys,
    deleted: [...deletedApiKeys],
  });
  await writeFile(temporary, `${serialized}\n`, 'utf8');
  await rename(temporary, path);
}

function isLlmProvider(value: unknown): value is LlmProvider {
  return value === 'groq' || value === 'openrouter';
}

function sendControllerSettings(): void {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) return;
  conversationWorker.stdin.write(`${JSON.stringify({
    type: 'preferences',
    preferences: {
      assistantName: settings.assistantName,
      wakeWord: settings.wakeWord,
      voiceInputMode: settings.voiceInputMode,
      microphoneDevice: settings.microphoneDevice,
      personality: settings.personality,
      systemPrompt: settings.systemPrompt,
      voiceEngine: settings.voiceEngine,
      voiceId: settings.voiceId,
      speechLanguage: settings.speechLanguage,
      speechRate: settings.speechRate,
      speechVolume: settings.speechVolume,
      reminderNotifier: settings.reminderNotifier,
      aiProvider: settings.aiProvider,
      groqModel: settings.groqModel,
      openrouterModel: settings.openrouterModel,
      localModelUrl: settings.localModelUrl,
      localModel: settings.localModel,
    },
  })}\n`);
}

function sendControllerApiKeys(): void {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) return;
  for (const provider of llmProviders) {
    const key = apiKeys[provider];
    if (key) {
      conversationWorker.stdin.write(`${JSON.stringify({ type: 'secret-set', provider, key })}\n`);
    } else if (deletedApiKeys.has(provider)) {
      conversationWorker.stdin.write(`${JSON.stringify({ type: 'secret-delete', provider })}\n`);
    }
  }
}

function isIntegrationService(value: unknown): value is IntegrationService {
  return value === 'notion' || value === 'ticktick'
    || value === 'gmail' || value === 'google_calendar'
    || value === 'microsoft_calendar' || value === 'github';
}

function publishIntegrationStatuses(next: IntegrationStatuses): void {
  integrationStatuses = Object.fromEntries(integrationServices.map((service) => [
    service, { ...next[service] },
  ])) as IntegrationStatuses;
  mainWindow?.webContents.send('aura:integration-status', integrationStatuses);
}

function requestStreamingCredentialAction(
  platform: StreamingPlatform,
  action: 'save' | 'delete',
  values: Record<string, string> = {},
): Promise<StreamingCredentialStatus> {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    return Promise.reject(new Error(
      'El servicio de Aura aún no está listo. Espera unos segundos y vuelve a intentarlo.'));
  }
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveRequest, rejectRequest) => {
    const timer = setTimeout(() => {
      pendingStreamingCredentialRequests.delete(requestId);
      rejectRequest(new Error(
        'El Administrador de credenciales de Windows tardó demasiado al guardar.'));
    }, 20_000);
    pendingStreamingCredentialRequests.set(requestId, {
      resolve: resolveRequest,
      reject: rejectRequest,
      timer,
    });
    try {
      conversationWorker!.stdin.write(`${JSON.stringify({
        type: 'streaming-credential-action',
        requestId,
        platform,
        action,
        ...values,
      })}\n`);
    } catch (error) {
      clearTimeout(timer);
      pendingStreamingCredentialRequests.delete(requestId);
      rejectRequest(new Error(
        'No se pudo enviar la solicitud al controlador de Aura.',
        { cause: error }));
    }
  });
}

function requestControllerIntegrationTasks(
  action: 'snapshot' | 'sync' | 'complete' | 'ticktick-lists' | 'ticktick-select',
  taskId?: number,
  listId?: string,
): Promise<IntegrationTaskSnapshot> {
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveRequest, rejectRequest) => {
    const timer = setTimeout(() => {
      pendingIntegrationTaskRequests.delete(requestId);
      for (let index = queuedIntegrationTaskRequests.length - 1; index >= 0; index -= 1) {
        if (queuedIntegrationTaskRequests[index].requestId === requestId) {
          queuedIntegrationTaskRequests.splice(index, 1);
        }
      }
      rejectRequest(new Error(
        conversationReady
          ? 'La consulta de tareas tardó demasiado.'
          : 'El servicio de Aura no estuvo listo a tiempo.'));
    }, 120_000);
    pendingIntegrationTaskRequests.set(requestId, {
      resolve: resolveRequest,
      reject: rejectRequest,
      timer,
    });
    sendControllerIntegrationTaskRequest({
      requestId,
      action,
      taskId,
      listId,
    });
  });
}

function requestControllerHydration(
  action: 'snapshot' | 'configure' | 'intake' | 'pause',
  config?: Pick<HydrationSnapshot, 'enabled' | 'wakeTime' | 'sleepTime' | 'promptsPerDay' | 'intervalMinutes' | 'days' | 'dailyGoalGlasses'>,
): Promise<HydrationSnapshot> {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    return Promise.reject(new Error('El servicio de Aura aún no está listo. Espera unos segundos y vuelve a intentarlo.'));
  }
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveRequest, rejectRequest) => {
    const timer = setTimeout(() => {
      pendingHydrationRequests.delete(requestId);
      rejectRequest(new Error('La solicitud de hidratación tardó demasiado.'));
    }, 15_000);
    pendingHydrationRequests.set(requestId, {
      resolve: resolveRequest,
      reject: rejectRequest,
      timer,
    });
    try {
      conversationWorker!.stdin.write(`${JSON.stringify({
        type: 'hydration-action',
        requestId,
        action,
        config: config ? {
          enabled: config.enabled,
          wake_time: config.wakeTime,
          sleep_time: config.sleepTime,
          prompts_per_day: config.promptsPerDay,
          interval_minutes: config.intervalMinutes,
          days: config.days,
          daily_goal_glasses: config.dailyGoalGlasses,
        } : undefined,
      })}\n`);
    } catch (error) {
      clearTimeout(timer);
      pendingHydrationRequests.delete(requestId);
      rejectRequest(new Error('No se pudo enviar la solicitud al controlador de Aura.', { cause: error }));
    }
  });
}

function requestControllerAlarm(
  action: 'snapshot' | 'create' | 'update' | 'enable' | 'delete' | 'stop' | 'snooze',
  payload?: { alarmId?: string; enabled?: boolean; draft?: AlarmDraft },
): Promise<Alarm[]> {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    return Promise.reject(new Error('El servicio de Aura aún no está listo. Espera unos segundos y vuelve a intentarlo.'));
  }
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveRequest, rejectRequest) => {
    const timer = setTimeout(() => {
      pendingAlarmRequests.delete(requestId);
      rejectRequest(new Error('La solicitud de alarmas tardó demasiado.'));
    }, 15_000);
    pendingAlarmRequests.set(requestId, { resolve: resolveRequest, reject: rejectRequest, timer });
    try {
      conversationWorker!.stdin.write(`${JSON.stringify({
        type: 'alarm-ui-action', requestId, action, payload,
      })}\n`);
    } catch (error) {
      clearTimeout(timer);
      pendingAlarmRequests.delete(requestId);
      rejectRequest(new Error('No se pudo enviar la solicitud al controlador de Aura.', { cause: error }));
    }
  });
}

function parseAutomationDraft(value: unknown): AutomationRoutineDraft {
  if (!isRecord(value)
    || typeof value.name !== 'string'
    || typeof value.skillId !== 'string'
    || !isRecord(value.arguments)
    || typeof value.repeatSeconds !== 'number'
    || !Number.isInteger(value.repeatSeconds)
    || value.repeatSeconds < 3600 || value.repeatSeconds > 30 * 86400) {
    throw new TypeError('Los datos de la rutina no son válidos.');
  }
  if (value.name.trim().length < 1 || value.name.length > 60
    || value.skillId.length > 80) {
    throw new TypeError('El nombre o la acción de la rutina no son válidos.');
  }
  const args: Record<string, string | number | boolean> = {};
  for (const [key, item] of Object.entries(value.arguments)) {
    if (!key || key.length > 80
      || (typeof item !== 'string' && typeof item !== 'number'
        && typeof item !== 'boolean')
      || (typeof item === 'number' && !Number.isFinite(item))
      || (typeof item === 'string' && item.length > 2000)) {
      throw new TypeError('Los parámetros de la rutina no son válidos.');
    }
    args[key] = item;
  }
  if (JSON.stringify(args).length > 8192) {
    throw new TypeError('Los parámetros de la rutina superan el límite permitido.');
  }
  return {
    name: value.name.trim(),
    skillId: value.skillId,
    arguments: args,
    repeatSeconds: value.repeatSeconds,
  };
}

function requestControllerAutomation(
  action: 'snapshot' | 'preview' | 'create' | 'pause' | 'resume'
    | 'delete' | 'pause_all' | 'resume_all',
  payload: Record<string, unknown> = {},
): Promise<AutomationResponse> {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    return Promise.reject(new Error('El servicio de Aura aún no está listo. Espera unos segundos y vuelve a intentarlo.'));
  }
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveRequest, rejectRequest) => {
    const timer = setTimeout(() => {
      pendingAutomationRequests.delete(requestId);
      rejectRequest(new Error('La solicitud de automatización tardó demasiado.'));
    }, 20_000);
    pendingAutomationRequests.set(requestId, {
      resolve: resolveRequest,
      reject: rejectRequest,
      timer,
    });
    try {
      conversationWorker!.stdin.write(`${JSON.stringify({
        type: 'automation-action',
        requestId,
        action,
        payload,
      })}\n`);
    } catch (error) {
      clearTimeout(timer);
      pendingAutomationRequests.delete(requestId);
      rejectRequest(new Error(
        'No se pudo enviar la solicitud al controlador de Aura.',
        { cause: error }));
    }
  });
}

function automationSnapshot(response: AutomationResponse): AutomationSnapshot {
  if (!response.snapshot) {
    throw new Error('El controlador no devolvió el estado de automatización.');
  }
  return response.snapshot;
}

function requestControllerIntegration(
  service: IntegrationService,
  action: 'connect-notion' | 'connect-ticktick' | 'connect-google'
    | 'connect-microsoft' | 'connect-github' | 'disconnect',
  values: Record<string, unknown> = {},
): Promise<IntegrationStatus> {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    return Promise.reject(new Error('El servicio de Aura aún no está listo. Espera unos segundos y vuelve a intentarlo.'));
  }
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveRequest, rejectRequest) => {
    const timer = setTimeout(() => {
      pendingIntegrationRequests.delete(requestId);
      const label = service === 'notion' ? 'Notion'
        : service === 'ticktick' ? 'TickTick'
          : service === 'gmail' ? 'Gmail'
            : service === 'google_calendar' ? 'Google Calendar'
              : service === 'github' ? 'GitHub'
                : 'Microsoft Calendar';
      rejectRequest(new Error(`La conexión con ${label} tardó demasiado. Comprueba internet e inténtalo otra vez.`));
    }, 120_000);
    pendingIntegrationRequests.set(requestId, {
      resolve: resolveRequest,
      reject: rejectRequest,
      timer,
    });
    try {
      conversationWorker!.stdin.write(`${JSON.stringify({
        type: 'integration-action',
        requestId,
        service,
        action,
        ...values,
      })}\n`);
    } catch (error) {
      clearTimeout(timer);
      pendingIntegrationRequests.delete(requestId);
      rejectRequest(new Error('No se pudo enviar la solicitud al controlador de Aura.', { cause: error }));
    }
  });
}

function requestIntegrationCheck(service: IntegrationService): Promise<IntegrationCheck> {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    return Promise.reject(new Error('El servicio de Aura aún no está listo. Espera unos segundos y vuelve a intentarlo.'));
  }
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveCheck, rejectCheck) => {
    const timer = setTimeout(() => {
      pendingIntegrationChecks.delete(requestId);
      const label = service === 'notion' ? 'Notion'
        : service === 'ticktick' ? 'TickTick'
          : service === 'gmail' ? 'Gmail'
            : service === 'google_calendar' ? 'Google Calendar'
              : service === 'github' ? 'GitHub'
                : 'Microsoft Calendar';
      rejectCheck(new Error(`La comprobación de ${label} tardó demasiado. Comprueba internet e inténtalo otra vez.`));
    }, 30_000);
    pendingIntegrationChecks.set(requestId, {
      resolve: resolveCheck,
      reject: rejectCheck,
      timer,
    });
    try {
      conversationWorker!.stdin.write(`${JSON.stringify({
        type: 'integration-action',
        requestId,
        service,
        action: 'test',
      })}\n`);
    } catch (error) {
      clearTimeout(timer);
      pendingIntegrationChecks.delete(requestId);
      rejectCheck(new Error('No se pudo enviar la comprobación al controlador de Aura.', { cause: error }));
    }
  });
}

async function waitForTickTickAuthorization(state: string): Promise<{
  code: Promise<string>;
  close: () => void;
}> {
  if (tickTickOAuthServer) throw new Error('Ya hay una autorización de TickTick en curso.');
  let resolveCode!: (code: string) => void;
  let rejectCode!: (error: Error) => void;
  let settled = false;
  const code = new Promise<string>((resolveCodePromise, rejectCodePromise) => {
    resolveCode = resolveCodePromise;
    rejectCode = rejectCodePromise;
  });
  const server = createServer((request, response) => {
    const requestUrl = new URL(request.url ?? '/', 'http://localhost');
    if (request.method !== 'GET' || requestUrl.pathname !== '/oauth/callback/ticktick') {
      response.writeHead(404);
      response.end();
      return;
    }
    const returnedState = requestUrl.searchParams.get('state') ?? '';
    const expected = Buffer.from(state);
    const received = Buffer.from(returnedState);
    if (expected.length !== received.length || !timingSafeEqual(expected, received)) {
      response.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end('La autorización de Aura no coincide. Vuelve a intentarlo desde Aura.');
      return;
    }
    const providerError = requestUrl.searchParams.get('error');
    const authorizationCode = requestUrl.searchParams.get('code');
    response.writeHead(providerError || !authorizationCode ? 400 : 200, {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'Referrer-Policy': 'no-referrer',
    });
    response.end(providerError || !authorizationCode
      ? 'TickTick no autorizó el acceso. Puedes cerrar esta pestaña y volver a Aura.'
      : 'TickTick quedó autorizado. Puedes cerrar esta pestaña y volver a Aura.');
    if (settled) return;
    settled = true;
    clearTimeout(timeout);
    server.close();
    tickTickOAuthServer = null;
    cancelTickTickOAuth = null;
    if (providerError || !authorizationCode) {
      rejectCode(new Error('TickTick no autorizó el acceso. Revisa la app y vuelve a intentarlo.'));
    } else {
      resolveCode(authorizationCode);
    }
  });
  tickTickOAuthServer = server;
  const timeout = setTimeout(() => {
    if (settled) return;
    settled = true;
    server.close();
    tickTickOAuthServer = null;
    cancelTickTickOAuth = null;
    rejectCode(new Error('No se recibió la autorización de TickTick en 2 minutos.'));
  }, 120_000);
  try {
    await new Promise<void>((resolveListen, rejectListen) => {
      server.once('error', rejectListen);
      server.listen(8737, 'localhost', resolveListen);
    });
  } catch (error) {
    clearTimeout(timeout);
    tickTickOAuthServer = null;
    throw new Error('No se pudo iniciar el retorno local de TickTick en el puerto 8737. Cierra otra instancia de Aura e inténtalo de nuevo.', { cause: error });
  }
  const close = () => {
    if (settled) return;
    settled = true;
    clearTimeout(timeout);
    server.close();
    tickTickOAuthServer = null;
    cancelTickTickOAuth = null;
    rejectCode(new Error('La autorización de TickTick se canceló.'));
  };
  cancelTickTickOAuth = close;
  return { code, close };
}

async function waitForGoogleAuthorization(state: string): Promise<{
  code: Promise<string>;
  close: () => void;
  redirectUri: string;
}> {
  if (tickTickOAuthServer || googleOAuthServer) {
    throw new Error('Ya hay una autorización en curso. Espera o cancélala antes de iniciar otra.');
  }
  let resolveCode!: (code: string) => void;
  let rejectCode!: (error: Error) => void;
  let settled = false;
  const code = new Promise<string>((resolve, reject) => {
    resolveCode = resolve;
    rejectCode = reject;
  });
  const expectedPath = '/';
  const server = createServer((request, response) => {
    const requestUrl = new URL(request.url ?? '/', 'http://127.0.0.1');
    if (request.method !== 'GET' || requestUrl.pathname !== expectedPath) {
      response.writeHead(404);
      response.end();
      return;
    }
    const returnedState = requestUrl.searchParams.get('state') ?? '';
    const expected = Buffer.from(state);
    const received = Buffer.from(returnedState);
    if (expected.length !== received.length || !timingSafeEqual(expected, received)) {
      response.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end('La autorización de Aura no coincide. Vuelve a intentarlo desde Aura.');
      return;
    }
    const providerError = requestUrl.searchParams.get('error');
    const authorizationCode = requestUrl.searchParams.get('code');
    response.writeHead(providerError || !authorizationCode ? 400 : 200, {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'Referrer-Policy': 'no-referrer',
    });
    response.end(providerError || !authorizationCode
      ? 'Google no autorizó el acceso. Puedes cerrar esta pestaña y volver a Aura.'
      : 'Google quedó autorizado. Puedes cerrar esta pestaña y volver a Aura.');
    if (settled) return;
    settled = true;
    clearTimeout(timeout);
    server.close();
    googleOAuthServer = null;
    cancelGoogleOAuth = null;
    if (providerError || !authorizationCode) {
      rejectCode(new Error('Google no autorizó el acceso. Revisa la app OAuth y vuelve a intentarlo.'));
    } else {
      resolveCode(authorizationCode);
    }
  });
  googleOAuthServer = server;
  const timeout = setTimeout(() => {
    if (settled) return;
    settled = true;
    server.close();
    googleOAuthServer = null;
    cancelGoogleOAuth = null;
    rejectCode(new Error('No se recibió la autorización de Google en 2 minutos.'));
  }, 120_000);
  try {
    await new Promise<void>((resolve, reject) => {
      server.once('error', reject);
      server.listen(0, '127.0.0.1', resolve);
    });
  } catch (error) {
    clearTimeout(timeout);
    googleOAuthServer = null;
    throw new Error('No se pudo iniciar el retorno local de Google en el puerto 8737. Cierra otra autorización de Aura e inténtalo de nuevo.', { cause: error });
  }
  const address = server.address();
  if (!address || typeof address === 'string') {
    clearTimeout(timeout);
    server.close();
    googleOAuthServer = null;
    throw new Error('No se pudo obtener el retorno local de Google.');
  }
  const redirectUri = `http://127.0.0.1:${address.port}`;
  const close = () => {
    if (settled) return;
    settled = true;
    clearTimeout(timeout);
    server.close();
    googleOAuthServer = null;
    cancelGoogleOAuth = null;
    rejectCode(new Error('La autorización de Google se canceló.'));
  };
  cancelGoogleOAuth = close;
  return { code, close, redirectUri };
}

async function waitForMicrosoftAuthorization(state: string): Promise<{
  code: Promise<string>;
  close: () => void;
  redirectUri: string;
}> {
  if (tickTickOAuthServer || googleOAuthServer || microsoftOAuthServer) {
    throw new Error('Ya hay una autorización en curso. Espera o cancélala antes de iniciar otra.');
  }
  let resolveCode!: (code: string) => void;
  let rejectCode!: (error: Error) => void;
  let settled = false;
  const code = new Promise<string>((resolve, reject) => {
    resolveCode = resolve;
    rejectCode = reject;
  });
  const server = createServer((request, response) => {
    const requestUrl = new URL(request.url ?? '/', 'http://localhost');
    if (request.method !== 'GET' || requestUrl.pathname !== '/') {
      response.writeHead(404);
      response.end();
      return;
    }
    const returnedState = requestUrl.searchParams.get('state') ?? '';
    const expected = Buffer.from(state);
    const received = Buffer.from(returnedState);
    if (expected.length !== received.length || !timingSafeEqual(expected, received)) {
      response.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end('La autorización de Aura no coincide. Vuelve a intentarlo desde Aura.');
      return;
    }
    const providerError = requestUrl.searchParams.get('error');
    const authorizationCode = requestUrl.searchParams.get('code');
    response.writeHead(providerError || !authorizationCode ? 400 : 200, {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'Referrer-Policy': 'no-referrer',
    });
    response.end(providerError || !authorizationCode
      ? 'Microsoft no autorizó el acceso. Puedes cerrar esta pestaña y volver a Aura.'
      : 'Microsoft Calendar quedó autorizado. Puedes cerrar esta pestaña y volver a Aura.');
    if (settled) return;
    settled = true;
    clearTimeout(timeout);
    server.close();
    microsoftOAuthServer = null;
    cancelMicrosoftOAuth = null;
    if (providerError || !authorizationCode) {
      rejectCode(new Error('Microsoft no autorizó el acceso. Revisa la app y vuelve a intentarlo.'));
    } else {
      resolveCode(authorizationCode);
    }
  });
  microsoftOAuthServer = server;
  const timeout = setTimeout(() => {
    if (settled) return;
    settled = true;
    server.close();
    microsoftOAuthServer = null;
    cancelMicrosoftOAuth = null;
    rejectCode(new Error('No se recibió la autorización de Microsoft en 2 minutos.'));
  }, 120_000);
  try {
    await new Promise<void>((resolve, reject) => {
      server.once('error', reject);
      server.listen(0, 'localhost', resolve);
    });
  } catch (error) {
    clearTimeout(timeout);
    microsoftOAuthServer = null;
    throw new Error('No se pudo iniciar el retorno local de Microsoft. Cierra otra autorización e inténtalo de nuevo.', { cause: error });
  }
  const address = server.address();
  if (!address || typeof address === 'string') {
    clearTimeout(timeout);
    server.close();
    microsoftOAuthServer = null;
    throw new Error('No se pudo obtener el retorno local de Microsoft.');
  }
  const redirectUri = `http://localhost:${address.port}`;
  const close = () => {
    if (settled) return;
    settled = true;
    clearTimeout(timeout);
    server.close();
    microsoftOAuthServer = null;
    cancelMicrosoftOAuth = null;
    rejectCode(new Error('La autorización de Microsoft se canceló.'));
  };
  cancelMicrosoftOAuth = close;
  return { code, close, redirectUri };
}

async function connectGoogle(service: 'gmail' | 'google_calendar', clientId: string, clientSecret: string): Promise<IntegrationStatus> {
  const id = clientId.trim();
  const secret = clientSecret.trim();
  if (id.length < 8 || id.length > 256 || secret.length < 8 || secret.length > 512
    || /[\r\n\0]/.test(id) || /[\r\n\0]/.test(secret)) {
    throw new TypeError('El Client ID o el Client Secret de Google no tienen un formato válido.');
  }
  if (process.platform !== 'win32') {
    throw new Error('La conexión de Google requiere Windows y el Administrador de credenciales.');
  }
  const state = randomBytes(32).toString('hex');
  const codeVerifier = randomBytes(32).toString('base64url');
  const codeChallenge = createHash('sha256').update(codeVerifier).digest('base64url');
  const callback = await waitForGoogleAuthorization(state);
  try {
    const authorizationUrl = new URL('https://accounts.google.com/o/oauth2/v2/auth');
    authorizationUrl.search = new URLSearchParams({
      client_id: id,
      redirect_uri: callback.redirectUri,
      response_type: 'code',
      scope: service === 'gmail'
        ? 'https://www.googleapis.com/auth/gmail.metadata'
        : 'https://www.googleapis.com/auth/calendar.readonly',
      access_type: 'offline',
      prompt: 'consent',
      state,
      code_challenge: codeChallenge,
      code_challenge_method: 'S256',
    }).toString();
    await shell.openExternal(authorizationUrl.toString());
    const code = await callback.code;
    const tokenResponse = await fetch('https://oauth2.googleapis.com/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        client_id: id,
        ...(secret ? { client_secret: secret } : {}),
        code,
        code_verifier: codeVerifier,
        grant_type: 'authorization_code',
        redirect_uri: callback.redirectUri,
      }),
      signal: AbortSignal.timeout(15_000),
    });
    if (!tokenResponse.ok) {
      throw new Error(`Google rechazó el intercambio OAuth (HTTP ${tokenResponse.status}). Revisa las credenciales y el URI de retorno.`);
    }
    const tokens: unknown = await tokenResponse.json();
    if (!isRecord(tokens) || typeof tokens.access_token !== 'string'
      || tokens.access_token.trim().length < 8) {
      throw new Error('Google devolvió una respuesta de autorización inválida.');
    }
    return await requestControllerIntegration(service, 'connect-google', {
      clientId: id,
      clientSecret: secret,
      accessToken: tokens.access_token,
      ...(typeof tokens.refresh_token === 'string' ? { refreshToken: tokens.refresh_token } : {}),
      ...(Number.isInteger(tokens.expires_in) && (tokens.expires_in as number) >= 0
        ? { expiresIn: tokens.expires_in }
        : {}),
    });
  } finally {
    callback.close();
  }
}

async function connectMicrosoftCalendar(clientId: string): Promise<IntegrationStatus> {
  const id = clientId.trim();
  if (id.length < 8 || id.length > 256 || /[\r\n\0]/.test(id)) {
    throw new TypeError('El Client ID de Microsoft no tiene un formato válido.');
  }
  if (process.platform !== 'win32') {
    throw new Error('La conexión de Microsoft Calendar requiere Windows y el Administrador de credenciales.');
  }
  const state = randomBytes(32).toString('hex');
  const codeVerifier = randomBytes(32).toString('base64url');
  const codeChallenge = createHash('sha256').update(codeVerifier).digest('base64url');
  const callback = await waitForMicrosoftAuthorization(state);
  try {
    const authorizationUrl = new URL(
      'https://login.microsoftonline.com/common/oauth2/v2.0/authorize');
    authorizationUrl.search = new URLSearchParams({
      client_id: id,
      redirect_uri: callback.redirectUri,
      response_type: 'code',
      response_mode: 'query',
      scope: 'offline_access Calendars.Read',
      state,
      code_challenge: codeChallenge,
      code_challenge_method: 'S256',
    }).toString();
    await shell.openExternal(authorizationUrl.toString());
    const code = await callback.code;
    const tokenResponse = await fetch(
      'https://login.microsoftonline.com/common/oauth2/v2.0/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams({
          client_id: id,
          scope: 'offline_access Calendars.Read',
          code,
          code_verifier: codeVerifier,
          grant_type: 'authorization_code',
          redirect_uri: callback.redirectUri,
        }),
        signal: AbortSignal.timeout(15_000),
      });
    if (!tokenResponse.ok) {
      throw new Error(`Microsoft rechazó el intercambio OAuth (HTTP ${tokenResponse.status}). Revisa el Client ID y el URI de retorno local.`);
    }
    const tokens: unknown = await tokenResponse.json();
    if (!isRecord(tokens) || typeof tokens.access_token !== 'string'
      || tokens.access_token.trim().length < 8
      || typeof tokens.refresh_token !== 'string'
      || tokens.refresh_token.trim().length < 8
      || !Number.isInteger(tokens.expires_in)
      || (tokens.expires_in as number) < 1) {
      throw new Error('Microsoft devolvió una autorización incompleta; vuelve a intentarlo y concede acceso sin conexión.');
    }
    return await requestControllerIntegration(
      'microsoft_calendar', 'connect-microsoft', {
        clientId: id,
        accessToken: tokens.access_token,
        refreshToken: tokens.refresh_token,
        expiresIn: tokens.expires_in,
      });
  } finally {
    callback.close();
  }
}

async function connectTickTick(clientId: string, clientSecret: string): Promise<IntegrationStatus> {
  const id = clientId.trim();
  const secret = clientSecret.trim();
  if (id.length < 8 || id.length > 256 || secret.length < 8 || secret.length > 512
    || /[\r\n\0]/.test(id) || /[\r\n\0]/.test(secret)) {
    throw new TypeError('El Client ID o el Client Secret de TickTick no tienen un formato válido.');
  }
  if (process.platform !== 'win32') {
    throw new Error('La conexión de TickTick requiere Windows y el Administrador de credenciales.');
  }
  const state = randomBytes(32).toString('hex');
  const callback = await waitForTickTickAuthorization(state);
  try {
    const authorizationUrl = new URL('https://ticktick.com/oauth/authorize');
    authorizationUrl.search = new URLSearchParams({
      client_id: id,
      scope: 'tasks:read tasks:write',
      state,
      redirect_uri: TICKTICK_REDIRECT_URI,
      response_type: 'code',
    }).toString();
    await shell.openExternal(authorizationUrl.toString());
    const code = await callback.code;
    const tokenResponse = await fetch('https://ticktick.com/oauth/token', {
      method: 'POST',
      headers: {
        Authorization: `Basic ${Buffer.from(`${id}:${secret}`).toString('base64')}`,
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: new URLSearchParams({
        grant_type: 'authorization_code',
        code,
        redirect_uri: TICKTICK_REDIRECT_URI,
      }),
      signal: AbortSignal.timeout(15_000),
    });
    if (!tokenResponse.ok) {
      throw new Error(`TickTick rechazó el intercambio OAuth (HTTP ${tokenResponse.status}). Revisa las credenciales y el URI de retorno.`);
    }
    const tokens: unknown = await tokenResponse.json();
    if (!isRecord(tokens) || typeof tokens.access_token !== 'string'
      || tokens.access_token.trim().length < 8) {
      throw new Error('TickTick devolvió una respuesta de autorización inválida.');
    }
    return await requestControllerIntegration('ticktick', 'connect-ticktick', {
      clientId: id,
      clientSecret: secret,
      accessToken: tokens.access_token,
      ...(typeof tokens.refresh_token === 'string' ? { refreshToken: tokens.refresh_token } : {}),
      ...(Number.isInteger(tokens.expires_in) && (tokens.expires_in as number) >= 0
        ? { expiresIn: tokens.expires_in }
        : {}),
    });
  } finally {
    callback.close();
  }
}

async function updatePreferences(value: unknown): Promise<DesktopPreferences> {
  const next = validatePreferences(value);
  const previous = preferencesSnapshot();
  const wakeWordChanged = next.wakeWord !== settings.wakeWord
    || next.microphoneDevice !== settings.microphoneDevice;
  const voiceInputChanged = wakeWordChanged
    || next.voiceInputMode !== settings.voiceInputMode;
  const hotkeyChanged = next.wakeHotkey !== settings.wakeHotkey;
  const mediaPlacementChanged = next.mediaWidgetPlacement !== settings.mediaWidgetPlacement;
  const manualLocationChanged = JSON.stringify(next.manualLocation) !== JSON.stringify(settings.manualLocation);
  if (hotkeyChanged) {
    globalShortcut.unregister(settings.wakeHotkey);
    if (!globalShortcut.register(next.wakeHotkey, showQuickBar)) {
      globalShortcut.register(settings.wakeHotkey, showQuickBar);
      throw new Error(`No se pudo registrar el atajo ${next.wakeHotkey}; se conservó el anterior.`);
    }
  }
  settings = { ...settings, ...next };
  try {
    await saveSettings();
  } catch (error) {
    settings = { ...settings, ...previous };
    if (hotkeyChanged) {
      globalShortcut.unregister(next.wakeHotkey);
      globalShortcut.register(previous.wakeHotkey, showQuickBar);
    }
    throw error;
  }
  broadcastPreferences();
  if (voiceInputChanged) await restartWakeWorker();
  if (mediaPlacementChanged) positionMediaWidget(next.mediaWidgetPlacement);
  if (manualLocationChanged) {
    reverseGeocodeKey = '';
    if (next.manualLocation) {
      publishManualLocation();
    } else {
      publishLocation({
        type: 'state',
        location: { status: 'starting', message: 'Volviendo a la ubicación automática de Windows…' },
      });
      if (locationTrackingRequested) {
        stopLocationTracking();
        startLocationTracking();
      }
    }
  }
  if (!next.speakingOverlayEnabled) {
    if (speakingOverlayHideTimer) clearTimeout(speakingOverlayHideTimer);
    speakingOverlayHideTimer = null;
    hideSpeakingOverlay();
  }
  if (wakeWordChanged && !settings.microphoneMuted) await restartWakeWorker();
  sendControllerSettings();
  return preferencesSnapshot();
}

function broadcastPreferences(): void {
  mainWindow?.webContents.send('aura:preferences', preferencesSnapshot());
  mediaWidgetWindow?.webContents.send('aura:media-widget-accent', settings.accentColor);
  speakingOverlayWindow?.webContents.send('aura:preferences', preferencesSnapshot());
}

async function saveApiKey(provider: LlmProvider, key: string): Promise<ApiKeyStatus> {
  if (!await safeStorage.isAsyncEncryptionAvailable()) {
    throw new Error('El almacenamiento cifrado de Windows no está disponible.');
  }
  const value = key.trim();
  if (value.length < 8 || value.length > 512 || /[\r\n\0]/.test(value)) {
    throw new TypeError('La clave debe tener entre 8 y 512 caracteres, en una sola línea.');
  }
  const previousCiphertext = encryptedApiKeys[provider];
  const previousKey = apiKeys[provider];
  const wasDeleted = deletedApiKeys.has(provider);
  const ciphertext = await encryptStoredValue(value);
  encryptedApiKeys[provider] = ciphertext;
  apiKeys[provider] = value;
  deletedApiKeys.delete(provider);
  try {
    await saveApiKeys();
  } catch (error) {
    if (previousCiphertext) encryptedApiKeys[provider] = previousCiphertext;
    else delete encryptedApiKeys[provider];
    if (previousKey) apiKeys[provider] = previousKey;
    else delete apiKeys[provider];
    if (wasDeleted) deletedApiKeys.add(provider);
    throw error;
  }
  sendControllerApiKeys();
  return getApiKeyStatus();
}

async function deleteApiKey(provider: LlmProvider): Promise<ApiKeyStatus> {
  const previousCiphertext = encryptedApiKeys[provider];
  const previousKey = apiKeys[provider];
  const wasDeleted = deletedApiKeys.has(provider);
  delete encryptedApiKeys[provider];
  delete apiKeys[provider];
  deletedApiKeys.add(provider);
  try {
    await saveApiKeys();
  } catch (error) {
    if (previousCiphertext) encryptedApiKeys[provider] = previousCiphertext;
    if (previousKey) apiKeys[provider] = previousKey;
    if (!wasDeleted) deletedApiKeys.delete(provider);
    throw error;
  }
  if (conversationWorker && !conversationWorker.killed && conversationReady) {
    conversationWorker.stdin.write(`${JSON.stringify({ type: 'secret-delete', provider })}\n`);
  }
  return getApiKeyStatus();
}

async function setLaunchAtLogin(enabled: boolean): Promise<DesktopState> {
  if (process.platform !== 'win32') {
    throw new Error('El inicio con Windows solo está disponible en Windows.');
  }
  const previous = settings.launchAtLogin;
  settings.launchAtLogin = enabled;
  try {
    app.setLoginItemSettings({ openAtLogin: enabled, args: ['--hidden'] });
    await saveSettings();
  } catch (error) {
    settings.launchAtLogin = previous;
    try {
      app.setLoginItemSettings({ openAtLogin: previous, args: ['--hidden'] });
    } catch (rollbackError) {
      throw new AggregateError(
        [error, rollbackError],
        'No se pudo guardar ni restaurar el inicio automático de Aura.',
      );
    }
    throw error;
  }
  broadcastState();
  return currentState();
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1024,
    height: 720,
    minWidth: 580,
    minHeight: 480,
    show: false,
    frame: false,
    title: 'Aura',
    backgroundColor: '#00000000',
    backgroundMaterial: process.platform === 'win32' ? 'acrylic' : undefined,
    roundedCorners: true,
    icon: iconPath(),
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  const devUrl = process.env.ELECTRON_RENDERER_URL;
  hardenWebContents(mainWindow.webContents, devUrl);
  if (devUrl) {
    void mainWindow.loadURL(devUrl).catch((error: unknown) => {
      console.error('No se pudo iniciar el renderer de desarrollo de Aura:', error);
    });
  } else {
    void mainWindow.loadFile(join(__dirname, '../renderer/index.html')).catch((error: unknown) => {
      console.error('No se pudo abrir el renderer instalado de Aura:', error);
    });
  }

  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  let rendererRecoveryAttempted = false;
  mainWindow.webContents.on('preload-error', (_event, preloadPath, error) => {
    console.error(`No se pudo iniciar el preload de Aura (${preloadPath}):`, error);
  });
  mainWindow.webContents.on('console-message', (details) => {
    if (details.level === 'error') {
      console.error(`Error del renderer de Aura (${details.sourceId}:${details.lineNumber}): ${details.message}`);
    }
  });
  mainWindow.webContents.on('did-finish-load', () => {
    void mainWindow?.webContents.executeJavaScript(
      '({ bridge: typeof window.aura, root: document.getElementById("root")?.childElementCount ?? 0, text: document.getElementById("root")?.innerText.slice(0, 160) ?? "", url: location.href })',
    ).then((result: { bridge: string; root: number; text: string; url: string }) => {
      console.info('Renderer de Aura cargado:', { ...result, packaged: app.isPackaged });
      if (result.bridge !== 'object') {
        console.error('El preload terminó de cargar, pero la API segura de Aura no está disponible.');
      }
      if (result.root === 0) {
        console.error('El renderer terminó de cargar, pero no dibujó contenido en el panel.');
      }
    }).catch((error: unknown) => {
      console.error('No se pudo verificar el renderer de Aura:', error);
    });
  });
  mainWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
    if (isMainFrame && errorCode !== -3) {
      console.error(`No se pudo cargar el panel de Aura (${errorCode}): ${errorDescription} · ${validatedURL}`);
    }
  });
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    console.error('El proceso visual del panel de Aura terminó:', details);
    if (rendererRecoveryAttempted || quitting || mainWindow?.isDestroyed()) return;
    rendererRecoveryAttempted = true;
    setTimeout(() => {
      if (mainWindow && !mainWindow.isDestroyed() && !quitting) mainWindow.webContents.reload();
    }, 500);
  });
  mainWindow.webContents.on('will-navigate', (event, url) => {
    const permitted = devUrl ? url.startsWith(devUrl) : url.startsWith('file://');
    if (!permitted) event.preventDefault();
  });
  mainWindow.on('close', (event) => {
    if (!quitting) {
      event.preventDefault();
      if (settings.closeToTray) hideWindow();
      else quitApplication();
    }
  });
  mainWindow.on('ready-to-show', () => {
    mainWindowReady = true;
    if (presenceState) mainWindow?.webContents.send('aura:presence', presenceState);
    if (accessLocked) showControlPanel();
    else if (pendingWindowOpen === 'control-panel') showControlPanel();
    else if (pendingWindowOpen === 'window' || !startupHidden) showWindow();
    if (pendingSection) {
      const section = pendingSection;
      pendingSection = null;
      mainWindow?.webContents.send('aura:navigate-section', section);
    }
  });
  mainWindow.on('show', () => {
    if (mainWindow) focusMainWindow(mainWindow);
  });
  mainWindow.on('enter-full-screen', () => {
    if (mainWindow && !mainWindow.isDestroyed()) focusMainWindow(mainWindow);
  });
  mainWindow.on('closed', () => {
    mainWindow = null;
    mainWindowReady = false;
    pendingWindowOpen = null;
    pendingSection = null;
  });
}

// ── Ventana «Tareas de hoy» (HUD) ────────────────────────────────────────────
// Aura la abre cuando le piden «mira qué tenemos hoy en TickTick». El payload
// llega del controlador Python con las tareas REALES ya leídas; aquí solo se
// valida y se muestra. Es una ventana propia, no el panel de control.

const tasksHudDays = new Set<string>(['today', 'tomorrow', 'day_after_tomorrow', 'today_tomorrow']);
const TASKS_HUD_MAX_ROWS = 60;

function hudText(value: unknown, limit: number): string {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, limit) : '';
}

function hudInt(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? Math.trunc(value) : fallback;
}

function parseTasksHudPayload(value: unknown): TasksHudPayload | null {
  if (!value || typeof value !== 'object') return null;
  const raw = value as Record<string, unknown>;
  if (typeof raw.day !== 'string' || !tasksHudDays.has(raw.day)) return null;
  if (!Array.isArray(raw.tasks)) return null;
  const tasks: TasksHudPayload['tasks'] = [];
  for (const item of raw.tasks.slice(0, TASKS_HUD_MAX_ROWS)) {
    if (!item || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    const title = hudText(row.title, 200);
    if (!title) continue;
    const time = typeof row.time === 'string' && /^\d{2}:\d{2}$/.test(row.time) ? row.time : null;
    tasks.push({
      id: hudText(row.id, 64),
      title,
      notes: hudText(row.notes, 240),
      time,
      allDay: time === null,
      dayOffset: Math.max(-3650, Math.min(3650, hudInt(row.dayOffset))),
      dueEpochMs: hudInt(row.dueEpochMs),
      overdue: row.overdue === true,
    });
  }
  const read: TasksHudRead = raw.read === 'silent' ? 'silent' : 'read';
  return {
    day: raw.day as TasksHudPayload['day'],
    label: hudText(raw.label, 40),
    dateLabel: hudText(raw.dateLabel, 60),
    generatedAt: hudInt(raw.generatedAt, Date.now()),
    timezone: hudText(raw.timezone, 64),
    zoneOffsetMinutes: Math.max(-14 * 60, Math.min(14 * 60, hudInt(raw.zoneOffsetMinutes))),
    read,
    overdueCount: Math.max(0, hudInt(raw.overdueCount)),
    total: Math.max(tasks.length, hudInt(raw.total, tasks.length)),
    truncated: Math.max(0, hudInt(raw.truncated)),
    tasks,
  };
}

function positionTasksHud(): void {
  const window = tasksHudWindow;
  if (!window || window.isDestroyed()) return;
  const area = screen.getPrimaryDisplay().workArea;
  const height = Math.max(420, Math.min(680, area.height - 48));
  const width = 456;
  window.setBounds({
    x: Math.round(area.x + area.width - width - 28),
    y: Math.round(area.y + Math.max(16, (area.height - height) / 2)),
    width,
    height,
  });
}

function createTasksHudWindow(): void {
  tasksHudWindow = new BrowserWindow({
    width: 456,
    height: 640,
    show: false,
    frame: false,
    resizable: false,
    maximizable: false,
    minimizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    transparent: true,
    hasShadow: false,
    backgroundColor: '#00000000',
    title: 'Aura · Tareas de hoy',
    icon: iconPath(),
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  tasksHudWindow.setAlwaysOnTop(true, 'floating');
  const devUrl = process.env.ELECTRON_RENDERER_URL;
  hardenWebContents(tasksHudWindow.webContents, devUrl);
  if (devUrl) {
    const url = new URL(devUrl);
    url.searchParams.set('tasksHud', '1');
    void tasksHudWindow.loadURL(url.toString());
  } else {
    void tasksHudWindow.loadFile(join(__dirname, '../renderer/index.html'), {
      query: { tasksHud: '1' },
    });
  }
  tasksHudWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  tasksHudWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
    if (isMainFrame && errorCode !== -3) {
      console.error(`No se pudo cargar la ventana de tareas (${errorCode}): ${errorDescription} · ${validatedURL}`);
    }
  });
  let rendererRecoveryAttempted = false;
  tasksHudWindow.webContents.on('render-process-gone', (_event, details) => {
    console.error('El proceso visual de la ventana de tareas terminó:', details);
    tasksHudReady = false;
    if (rendererRecoveryAttempted || quitting || tasksHudWindow?.isDestroyed()) return;
    rendererRecoveryAttempted = true;
    setTimeout(() => {
      if (!tasksHudWindow || tasksHudWindow.isDestroyed() || quitting) return;
      tasksHudPendingShow = tasksHudPayload !== null;
      void tasksHudWindow.webContents.reload();
    }, 500);
  });
  tasksHudWindow.on('ready-to-show', () => {
    tasksHudReady = true;
    if (tasksHudPendingShow && tasksHudPayload) revealTasksHud();
  });
  tasksHudWindow.on('close', (event) => {
    if (!quitting) {
      event.preventDefault();
      hideTasksHud();
    }
  });
  tasksHudWindow.on('closed', () => {
    tasksHudWindow = null;
    tasksHudReady = false;
    tasksHudPendingShow = false;
  });
}

function revealTasksHud(): void {
  const window = tasksHudWindow;
  if (!window || window.isDestroyed()) return;
  tasksHudPendingShow = false;
  positionTasksHud();
  window.setAlwaysOnTop(true, 'floating');
  // showInactive: no le roba el teclado a lo que el usuario esté escribiendo.
  if (!window.isVisible()) window.showInactive();
  window.moveTop();
}

function showTasksHud(payload: TasksHudPayload): void {
  tasksHudPayload = payload;
  if (!tasksHudWindow || tasksHudWindow.isDestroyed()) createTasksHudWindow();
  const window = tasksHudWindow;
  if (!window || window.isDestroyed()) return;
  if (tasksHudReady) {
    window.webContents.send('aura:tasks-hud', payload);
    revealTasksHud();
  } else {
    tasksHudPendingShow = true;
  }
}

function hideTasksHud(): void {
  tasksHudPendingShow = false;
  tasksHudWindow?.hide();
}

function updateTasksHudSpeaking(state: string): void {
  const speaking = state === 'speaking';
  if (speaking === tasksHudSpeaking) return;
  tasksHudSpeaking = speaking;
  const window = tasksHudWindow;
  if (window && !window.isDestroyed() && tasksHudReady) {
    window.webContents.send('aura:tasks-hud-speaking', speaking);
  }
}

function positionMediaWidget(placement: DesktopPreferences['mediaWidgetPlacement']): void {
  const window = mediaWidgetWindow;
  if (!window || window.isDestroyed()) return;
  const area = screen.getPrimaryDisplay().workArea;
  const [width, height] = window.getSize();
  const x = Math.round(area.x + Math.max(12, area.width - width - 18));
  const y = placement === 'taskbar'
    ? Math.round(area.y + Math.max(12, area.height - height - 14))
    : Math.round(area.y + 32);
  window.setPosition(x, y);
}

function createMediaWidgetWindow(): void {
  mediaWidgetWindow = new BrowserWindow({
    width: 390,
    height: 174,
    minWidth: 350,
    maxWidth: 460,
    minHeight: 150,
    maxHeight: 210,
    show: false,
    frame: false,
    resizable: true,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    transparent: true,
    hasShadow: false,
    backgroundColor: '#00000000',
    title: 'Aura · Widget de música',
    icon: iconPath(),
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  mediaWidgetWindow.setAlwaysOnTop(true, 'floating');
  const devUrl = process.env.ELECTRON_RENDERER_URL;
  hardenWebContents(mediaWidgetWindow.webContents, devUrl);
  if (devUrl) {
    const url = new URL(devUrl);
    url.searchParams.set('mediaWidget', '1');
    void mediaWidgetWindow.loadURL(url.toString());
  } else {
    void mediaWidgetWindow.loadFile(join(__dirname, '../renderer/index.html'), {
      query: { mediaWidget: '1' },
    });
  }

  mediaWidgetWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  let rendererRecoveryAttempted = false;
  mediaWidgetWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
    if (isMainFrame && errorCode !== -3) {
      console.error(`No se pudo cargar el widget multimedia (${errorCode}): ${errorDescription} · ${validatedURL}`);
    }
  });
  mediaWidgetWindow.webContents.on('render-process-gone', (_event, details) => {
    console.error('El proceso visual del widget multimedia terminó:', details);
    mediaWidgetReady = false;
    if (rendererRecoveryAttempted || quitting || mediaWidgetWindow?.isDestroyed()) return;
    rendererRecoveryAttempted = true;
    setTimeout(() => {
      if (!mediaWidgetWindow || mediaWidgetWindow.isDestroyed() || quitting) return;
      mediaWidgetPendingShow = true;
      void mediaWidgetWindow.webContents.reload();
    }, 500);
  });
  mediaWidgetWindow.webContents.on('will-navigate', (event, url) => {
    const permitted = devUrl ? url.startsWith(devUrl) : url.startsWith('file://');
    if (!permitted) event.preventDefault();
  });
  mediaWidgetWindow.on('ready-to-show', () => {
    mediaWidgetReady = true;
    if (mediaWidgetPendingShow && mediaWidgetWindow && !mediaWidgetWindow.isDestroyed()) {
      mediaWidgetPendingShow = false;
      mediaWidgetWindow.show();
      mediaWidgetWindow.moveTop();
      updateTray();
    }
  });
  mediaWidgetWindow.on('close', (event) => {
    if (!quitting) {
      event.preventDefault();
      mediaWidgetPendingShow = false;
      mediaWidgetWindow?.hide();
      updateTray();
    }
  });
  mediaWidgetWindow.on('closed', () => {
    mediaWidgetWindow = null;
    mediaWidgetReady = false;
    mediaWidgetPendingShow = false;
  });
}

function showMediaWidget(placement = settings.mediaWidgetPlacement): void {
  if (!mediaWidgetWindow || mediaWidgetWindow.isDestroyed()) createMediaWidgetWindow();
  const window = mediaWidgetWindow;
  if (!window || window.isDestroyed()) return;
  positionMediaWidget(placement);
  window.setAlwaysOnTop(true, 'floating');
  if (mediaWidgetReady) {
    if (!window.isVisible()) window.show();
    window.moveTop();
    updateTray();
  } else {
    mediaWidgetPendingShow = true;
  }
}

function hideMediaWidget(): void {
  mediaWidgetPendingShow = false;
  mediaWidgetWindow?.hide();
  updateTray();
}

function toggleMediaWidget(): void {
  if (mediaWidgetWindow?.isVisible()) hideMediaWidget();
  else showMediaWidget();
}

function createQuickBarWindow(): void {
  quickBarWindow = new BrowserWindow({
    width: 492,
    height: 98,
    minWidth: 492,
    maxWidth: 492,
    minHeight: 98,
    maxHeight: 98,
    show: false,
    frame: false,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    transparent: true,
    hasShadow: false,
    backgroundColor: '#00000000',
    title: 'Aura · Comando rápido',
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  const devUrl = process.env.ELECTRON_RENDERER_URL;
  hardenWebContents(quickBarWindow.webContents, devUrl);
  if (devUrl) {
    const url = new URL(devUrl);
    url.searchParams.set('quickbar', '1');
    void quickBarWindow.loadURL(url.toString());
  } else {
    void quickBarWindow.loadFile(join(__dirname, '../renderer/index.html'), {
      query: { quickbar: '1' },
    });
  }

  quickBarWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  quickBarWindow.on('blur', () => {
    const window = quickBarWindow;
    if (!window || window.isDestroyed()) return;
    const timeout = setTimeout(() => {
      if (quickBarWindow === window && !window.isDestroyed()
        && window.isVisible() && !window.isFocused()) requestQuickBarClose();
    }, 250);
    timeout.unref();
  });
  quickBarWindow.on('close', (event) => {
    if (!quitting) {
      event.preventDefault();
      quickBarWindow?.hide();
    }
  });
  quickBarWindow.on('closed', () => {
    quickBarWindow = null;
  });
}

function handleWindowAction(action: unknown, sender: Electron.WebContents): void {
  if (typeof action !== 'string') throw new TypeError('Acción de ventana no válida.');
  const window = BrowserWindow.fromWebContents(sender);
  if (!window || window.isDestroyed()) return;
  switch (action) {
    case 'minimize':
      window.minimize();
      return;
    case 'maximize':
      if (window === mainWindow) {
        if (window.isFullScreen()) window.setFullScreen(false);
        if (window.isMaximized()) window.unmaximize();
        else window.maximize();
      }
      return;
    case 'fullscreen':
      if (window === mainWindow) window.setFullScreen(!window.isFullScreen());
      return;
    case 'close':
      if (window === mainWindow) hideWindow();
      else window.hide();
      return;
    case 'hide-quick-bar':
      if (window === quickBarWindow) window.hide();
      return;
    case 'open-palette':
      if (window === mainWindow) showCommandPalette();
      return;
    case 'close-palette':
      if (window === commandPaletteWindow) hideCommandPalette();
      return;
    default:
      throw new TypeError(`Acción de ventana no reconocida: ${action}`);
  }
}

function createCommandPaletteWindow(): void {
  const palette = new BrowserWindow({
    width: 720,
    height: 520,
    minWidth: 560,
    minHeight: 380,
    show: false,
    frame: false,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    transparent: true,
    hasShadow: false,
    backgroundColor: '#00000000',
    title: 'Aura · Paleta de comandos',
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  commandPaletteWindow = palette;
  const devUrl = process.env.ELECTRON_RENDERER_URL;
  hardenWebContents(palette.webContents, devUrl);
  if (devUrl) {
    const url = new URL(devUrl);
    url.searchParams.set('palette', '1');
    void palette.loadURL(url.toString());
  } else {
    void palette.loadFile(join(__dirname, '../renderer/index.html'), {
      query: { palette: '1' },
    });
  }
  palette.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  const area = screen.getDisplayNearestPoint(
    mainWindow && !mainWindow.isDestroyed()
      ? mainWindow.getBounds()
      : screen.getCursorScreenPoint(),
  ).workArea;
  palette.setPosition(
    Math.round(area.x + (area.width - 720) / 2),
    Math.round(area.y + area.height * 0.18),
  );
  palette.once('ready-to-show', () => {
    if (!palette.isDestroyed()) {
      palette.show();
      palette.focus();
      palette.webContents.focus();
    }
  });
  palette.on('blur', () => {
    if (commandPaletteWindow === palette && !palette.isDestroyed() && palette.isVisible()) {
      palette.hide();
    }
  });
  palette.on('close', (event) => {
    if (!quitting) {
      event.preventDefault();
      palette.hide();
    }
  });
  if (commandPaletteWindow === palette) palette.on('closed', () => { commandPaletteWindow = null; });
}

function showCommandPalette(): void {
  if (commandPaletteWindow && !commandPaletteWindow.isDestroyed()) {
    commandPaletteWindow.destroy();
    commandPaletteWindow = null;
  }
  createCommandPaletteWindow();
}

function hideCommandPalette(): void {
  commandPaletteWindow?.hide();
}

function parseLaunchApps(value: unknown): LaunchApp[] | null {
  if (!Array.isArray(value)) return null;
  const apps: LaunchApp[] = [];
  const seen = new Set<string>();
  for (const item of value) {
    if (apps.length >= 600) break;
    if (!isRecord(item)) continue;
    if (typeof item.name !== 'string' || !item.name.trim() || item.name.length > 200) continue;
    if (typeof item.id !== 'string' || !item.id || item.id.length > 300) continue;
    const source = item.source;
    if (source !== 'allowlist' && source !== 'installed' && source !== 'store' && source !== 'steam') continue;
    const key = item.name.trim().toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    apps.push({ id: item.id, name: item.name.trim(), source });
  }
  return apps;
}

function requestLaunchpad(action: 'list' | 'launch', name?: string): Promise<LaunchpadResponse> {
  if (!conversationWorker || conversationWorker.killed || !conversationReady) {
    return Promise.reject(new Error('El servicio de Aura aún no está listo. Espera unos segundos y vuelve a intentarlo.'));
  }
  const requestId = randomBytes(16).toString('hex');
  return new Promise((resolveRequest, rejectRequest) => {
    const timer = setTimeout(() => {
      pendingLaunchpadRequests.delete(requestId);
      rejectRequest(new Error(action === 'list'
        ? 'El catálogo de aplicaciones tardó demasiado. Inténtalo otra vez.'
        : 'La apertura tardó demasiado; revisa el registro de Aura.'));
    }, 20_000);
    pendingLaunchpadRequests.set(requestId, { resolve: resolveRequest, reject: rejectRequest, timer });
    try {
      conversationWorker!.stdin.write(`${JSON.stringify({ type: 'launchpad-list', requestId, action, name })}\n`);
    } catch (error) {
      clearTimeout(timer);
      pendingLaunchpadRequests.delete(requestId);
      rejectRequest(new Error('No se pudo enviar la solicitud al controlador de Aura.', { cause: error }));
    }
  });
}

function quitApplication(): void {
  quitting = true;
  clearVoiceIdentityOperations();
  cancelTickTickOAuth?.();
  tickTickOAuthServer?.close();
  tickTickOAuthServer = null;
  cancelGoogleOAuth?.();
  googleOAuthServer?.close();
  googleOAuthServer = null;
  cancelMicrosoftOAuth?.();
  microsoftOAuthServer?.close();
  microsoftOAuthServer = null;
  failPendingIntegrationRequests('Aura se está cerrando.');
  failPendingIntegrationChecks('Aura se está cerrando.');
  failPendingStreamingCredentialRequests('Aura se está cerrando.');
  void stopWakeWorker();
  stopLocationTracking();
  weatherEnabled = false;
  systemMetricsEnabled = false;
  if (weatherTimer) clearInterval(weatherTimer);
  if (systemMetricsTimer) clearInterval(systemMetricsTimer);
  weatherTimer = null;
  systemMetricsTimer = null;
  if (speakingOverlayHideTimer) clearTimeout(speakingOverlayHideTimer);
  speakingOverlayHideTimer = null;
  if (conversationWorker && !conversationWorker.killed) {
    conversationWorker.stdin.write('{"type":"stop"}\n');
    const worker = conversationWorker;
    const timeout = setTimeout(() => {
      if (!worker.killed) worker.kill();
    }, 1800);
    timeout.unref();
  }
  if (mediaWorker && !mediaWorker.killed) {
    mediaWorker.stdin.write('{"type":"stop"}\n');
    const worker = mediaWorker;
    const timeout = setTimeout(() => {
      if (!worker.killed) worker.kill();
    }, 1200);
    timeout.unref();
  }
  failPendingMediaCommands('Aura se está cerrando.');
  globalShortcut.unregisterAll();
  quickBarWindow?.destroy();
  commandPaletteWindow?.destroy();
  mediaWidgetWindow?.destroy();
  speakingOverlayWindow?.destroy();
  tray?.destroy();
  tray = null;
  app.quit();
}

const hasInstanceLock = app.requestSingleInstanceLock();
if (!hasInstanceLock) {
  app.quit();
} else {
  app.on('second-instance', () => showWindow());
  app.whenReady().then(async () => {
    powerMonitor.on('resume', () => {
      if (conversationWorker && !conversationWorker.killed && conversationReady) {
        conversationWorker.stdin.write('{"type":"resume"}\n');
      }
    });
    try {
      installElectronSecurityPolicy();
      await loadSettings();
      await loadApiKeys();
      await loadAuraCredential();
      await loadVoiceProfile();
      app.setLoginItemSettings({ openAtLogin: settings.launchAtLogin, args: ['--hidden'] });
      createWindow();
      createQuickBarWindow();
      const icon = nativeImage.createFromPath(iconPath());
      if (icon.isEmpty()) throw new Error(`No se pudo cargar el icono de Aura: ${iconPath()}`);
      tray = new Tray(icon);
      tray.on('click', showWindow);
      updateTray();
      initializeUpdateState();

      if (!globalShortcut.register(settings.wakeHotkey, showQuickBar)) {
        tray.displayBalloon({ title: 'Aura', content: `No se pudo registrar el atajo ${settings.wakeHotkey}.` });
      }

      ipcMain.handle('aura:get-state', () => currentState());
      ipcMain.handle('aura:get-voice-call-state', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar el modo llamada.');
        }
        return voiceCallState;
      });
      ipcMain.handle('aura:set-microphone-muted', (_event, muted: unknown) => {
        if (typeof muted !== 'boolean') throw new TypeError('El estado del micrófono debe ser booleano.');
        return setMicrophoneMuted(muted);
      });
      ipcMain.handle('aura:set-launch-at-login', (_event, enabled: unknown) => {
        if (typeof enabled !== 'boolean') throw new TypeError('El inicio con Windows debe ser booleano.');
        return setLaunchAtLogin(enabled);
      });
      ipcMain.handle('aura:window-action', (event, action: unknown) => handleWindowAction(action, event.sender));
      ipcMain.handle('aura:get-launchpad', async (event) => {
        const sender = BrowserWindow.fromWebContents(event.sender);
        if (sender !== mainWindow && sender !== commandPaletteWindow) {
          throw new Error('Solo Aura puede consultar el catálogo de aplicaciones.');
        }
        if (accessLocked) throw new Error('Aura está bloqueada. Desbloquéala con tu contraseña personal.');
        const response = await requestLaunchpad('list');
        return {
          apps: response.apps ?? [],
          openAppsFull: response.openAppsFull === true,
          error: '',
        } satisfies LaunchpadSnapshot;
      });
      ipcMain.handle('aura:launch-app', async (event, id: unknown, name: unknown) => {
        const sender = BrowserWindow.fromWebContents(event.sender);
        if (sender !== mainWindow && sender !== commandPaletteWindow) {
          throw new Error('Solo Aura puede abrir aplicaciones desde su panel.');
        }
        if (typeof id !== 'string' || !id || id.length > 300) {
          throw new TypeError('La aplicación solicitada no es válida.');
        }
        if (typeof name !== 'string' || !name.trim() || name.length > 200
          || /[\u0000-\u001f\u007f]/.test(name)) {
          throw new TypeError('El nombre de la aplicación no es válido.');
        }
        if (accessLocked) throw new Error('Aura está bloqueada. Desbloquéala con tu contraseña personal.');
        await requestLaunchpad('launch', name.trim());
      });
      ipcMain.handle('aura:palette-command', (event, text: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== commandPaletteWindow) {
          throw new Error('Solo la paleta de Aura puede enviar comandos.');
        }
        if (typeof text !== 'string' || !text.trim() || text.length > 2000) {
          throw new TypeError('El comando debe ser texto de hasta 2000 caracteres.');
        }
        if (accessLocked) throw new Error('Aura está bloqueada. Desbloquéala con tu contraseña personal.');
        submitCommand(text, 'keyboard');
        hideCommandPalette();
      });
      ipcMain.handle('aura:open-section', (event, section: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== commandPaletteWindow) {
          throw new Error('Solo la paleta de Aura puede cambiar de pantalla.');
        }
        if (typeof section !== 'string' || !auraSections.has(section as AuraSection)) {
          throw new TypeError('La pantalla solicitada no es válida.');
        }
        revealWindow('window');
        hideCommandPalette();
        mainWindow?.webContents.send('aura:navigate-section', section as AuraSection);
      });
      ipcMain.handle('aura:get-update-state', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar las actualizaciones.');
        }
        return updateState;
      });
      ipcMain.handle('aura:check-updates', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede buscar actualizaciones.');
        }
        return checkForUpdates();
      });
      ipcMain.handle('aura:install-update', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede instalar actualizaciones.');
        }
        installUpdate();
      });
      ipcMain.handle('aura:get-media-state', (event) => {
        if (!isMediaWindowSender(event.sender)) {
          throw new Error('Solo Aura puede consultar la sesión multimedia.');
        }
        return mediaState;
      });
      ipcMain.handle('aura:media-control', (event, action: unknown) => {
        if (!isMediaWindowSender(event.sender)) {
          throw new Error('Solo Aura puede controlar la sesión multimedia.');
        }
        if (action !== 'play' && action !== 'pause' && action !== 'toggle'
          && action !== 'next' && action !== 'previous') {
          throw new TypeError('La acción multimedia no es válida.');
        }
        return controlMedia(action);
      });
      ipcMain.handle('aura:open-media-widget', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede abrir el widget multimedia.');
        }
        showMediaWidget();
      });
      ipcMain.handle('aura:close-media-widget', (event) => {
        if (!isMediaWindowSender(event.sender)) {
          throw new Error('Solo Aura puede ocultar el widget multimedia.');
        }
        hideMediaWidget();
      });
      ipcMain.handle('aura:get-media-widget-accent', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mediaWidgetWindow) {
          throw new Error('Solo el widget multimedia puede consultar su color.');
        }
        return settings.accentColor;
      });
      ipcMain.handle('aura:tasks-hud-get', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== tasksHudWindow) {
          throw new Error('Solo la ventana de tareas puede consultar sus datos.');
        }
        return {
          payload: accessLocked ? null : tasksHudPayload,
          accentColor: settings.accentColor,
          speaking: tasksHudSpeaking,
        };
      });
      ipcMain.handle('aura:tasks-hud-close', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== tasksHudWindow) {
          throw new Error('Solo la ventana de tareas puede cerrarse a sí misma.');
        }
        hideTasksHud();
      });
      ipcMain.handle('aura:submit-command', (event, command: unknown) => {
        if (typeof command !== 'string' || command.length > 2000) {
          throw new TypeError('El comando debe ser texto de hasta 2000 caracteres.');
        }
        if (BrowserWindow.fromWebContents(event.sender) !== quickBarWindow) {
          throw new Error('Solo la barra rápida puede enviar comandos escritos.');
        }
        if (accessLocked) throw new Error('Aura está bloqueada. Desbloquéala con tu contraseña personal.');
        submitCommand(command, 'keyboard');
        requestQuickBarClose();
      });

      ipcMain.handle('aura:send-conversation', (event, text: unknown, voice: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede iniciar una conversación.');
        }
        if (typeof text !== 'string' || text.trim().length === 0 || text.length > 8000) {
          throw new TypeError('El mensaje debe tener entre 1 y 8000 caracteres.');
        }
        if (typeof voice !== 'boolean') throw new TypeError('El origen de voz no es válido.');
        if (accessLocked) throw new Error('Aura está bloqueada. Desbloquéala con tu contraseña personal.');
        sendConversation(text, voice);
      });
      ipcMain.handle('aura:test-voice', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede probar la voz de Aura.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para probar su voz.');
        if (!conversationWorker || conversationWorker.killed || !conversationReady) {
          throw new Error('El servicio de voz todavía no está listo. Espera unos segundos y vuelve a probar.');
        }
        conversationWorker.stdin.write(`${JSON.stringify({
          type: 'speak',
          text: `A su servicio, señor. Soy ${settings.assistantName}. Prueba de voz completada.`,
        })}\n`);
      });
      ipcMain.handle('aura:get-microphone-devices', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar micrófonos.');
        }
        return queryMicrophoneDevices();
      });
      ipcMain.handle('aura:get-voice-identity-status', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar la identidad de voz.');
        }
        return voiceIdentityStatus;
      });
      ipcMain.handle('aura:set-password', (event, password: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede configurar la contraseña de Aura.');
        }
        if (typeof password !== 'string') throw new TypeError('La contraseña de Aura debe ser texto.');
        return setAuraPassword(password);
      });
      ipcMain.handle('aura:unlock-aura', (event, password: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede desbloquear Aura.');
        }
        if (typeof password !== 'string') throw new TypeError('La contraseña de Aura debe ser texto.');
        return unlockAuraWithPassword(password);
      });
      ipcMain.handle('aura:start-voice-enrollment', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede registrar una voz.');
        }
        return startVoiceEnrollment();
      });
      ipcMain.handle('aura:cancel-voice-enrollment', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede cancelar el registro de voz.');
        }
        cancelVoiceEnrollment();
      });
      ipcMain.handle('aura:delete-voice-identity', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede borrar el perfil de voz.');
        }
        return deleteVoiceIdentity();
      });
      ipcMain.handle('aura:set-location-tracking', (event, enabled: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede solicitar la ubicación.');
        }
        if (typeof enabled !== 'boolean') throw new TypeError('El estado del mapa debe ser booleano.');
        if (enabled) startLocationTracking();
        else stopLocationTracking();
      });
      ipcMain.handle('aura:open-location-settings', async (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede abrir la configuración de ubicación.');
        }
        if (process.platform !== 'win32') {
          throw new Error('La configuración de ubicación de Windows no está disponible en este sistema.');
        }
        await shell.openExternal('ms-settings:privacy-location');
      });
      ipcMain.handle('aura:open-external', async (event, url: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede abrir enlaces externos.');
        }
        if (typeof url !== 'string') {
          throw new TypeError('El enlace externo no es válido.');
        }
        let parsed: URL;
        try {
          parsed = new URL(url);
        } catch {
          throw new TypeError('El enlace externo no es válido.');
        }
        if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
          throw new TypeError('Solo se permiten enlaces HTTP o HTTPS.');
        }
        await shell.openExternal(parsed.toString());
      });
      ipcMain.handle('aura:set-dashboard-module', (event, module: unknown, enabled: unknown, refreshIntervalMs?: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede activar los módulos de telemetría.');
        }
        if ((module !== 'weather' && module !== 'system') || typeof enabled !== 'boolean') {
          throw new TypeError('La solicitud del módulo de telemetría no es válida.');
        }
        if (refreshIntervalMs !== undefined && typeof refreshIntervalMs !== 'number') {
          throw new TypeError('El intervalo de telemetría solicitado no es válido.');
        }
        return setDashboardModule(module, enabled, refreshIntervalMs);
      });
      ipcMain.handle('aura:get-preferences', (event) => {
        const sender = BrowserWindow.fromWebContents(event.sender);
        if (sender !== mainWindow && sender !== speakingOverlayWindow) {
          throw new Error('Solo Aura puede leer las preferencias de interfaz.');
        }
        return preferencesSnapshot();
      });
      ipcMain.handle('aura:update-preferences', (event, preferences: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede modificar las preferencias.');
        }
        return updatePreferences(preferences);
      });
      ipcMain.handle('aura:get-screen-sources', async (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar fuentes de pantalla.');
        }
        const sources = await desktopCapturer.getSources({
          types: ['screen', 'window'],
          thumbnailSize: { width: 320, height: 180 },
          fetchWindowIcons: false,
        });
        return sources.map((source) => ({
          id: source.id,
          name: source.name.slice(0, 160),
          thumbnail: source.thumbnail.toDataURL(),
          kind: source.id.startsWith('window:') ? 'window' : 'screen',
        }));
      });
      ipcMain.handle('aura:get-api-key-status', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar el estado de claves.');
        }
        return getApiKeyStatus();
      });
      ipcMain.handle('aura:set-api-key', (event, provider: unknown, key: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede guardar claves de API.');
        }
        if (!isLlmProvider(provider) || typeof key !== 'string') {
          throw new TypeError('La clave o el proveedor no son válidos.');
        }
        return saveApiKey(provider, key);
      });
      ipcMain.handle('aura:delete-api-key', (event, provider: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede borrar claves de API.');
        }
        if (!isLlmProvider(provider)) throw new TypeError('El proveedor no es válido.');
        return deleteApiKey(provider);
      });
      ipcMain.handle('aura:get-integration-status', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar las integraciones.');
        }
        return integrationStatuses;
      });
      ipcMain.handle('aura:get-integration-tasks', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar las tareas integradas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para consultar las tareas.');
        return requestControllerIntegrationTasks('snapshot');
      });
      ipcMain.handle('aura:sync-integration-tasks', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede sincronizar las integraciones.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para sincronizar.');
        return requestControllerIntegrationTasks('sync');
      });
      ipcMain.handle('aura:complete-integration-task', (event, taskId: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede completar tareas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para completar tareas.');
        if (typeof taskId !== 'number' || !Number.isInteger(taskId) || taskId < 1) {
          throw new TypeError('El identificador de tarea no es válido.');
        }
        return requestControllerIntegrationTasks('complete', taskId);
      });
      ipcMain.handle('aura:get-ticktick-lists', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar las listas de TickTick.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para consultar TickTick.');
        return requestControllerIntegrationTasks('ticktick-lists');
      });
      ipcMain.handle('aura:select-ticktick-list', (event, listId: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede elegir la lista de TickTick.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para configurar TickTick.');
        if (typeof listId !== 'string' || listId.length > 128 || /[\r\n\0]/.test(listId)) {
          throw new TypeError('La lista de TickTick no es válida.');
        }
        return requestControllerIntegrationTasks('ticktick-select', undefined, listId);
      });
      ipcMain.handle('aura:get-hydration', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar la hidratación.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para consultar estos ajustes.');
        return requestControllerHydration('snapshot');
      });
      ipcMain.handle('aura:configure-hydration', (event, value: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede configurar la hidratación.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para cambiar estos ajustes.');
        if (!isRecord(value)
          || typeof value.enabled !== 'boolean'
          || typeof value.wakeTime !== 'string'
          || typeof value.sleepTime !== 'string'
          || typeof value.promptsPerDay !== 'number'
          || !Number.isInteger(value.promptsPerDay)
          || typeof value.intervalMinutes !== 'number'
          || !Number.isInteger(value.intervalMinutes)
          || !Array.isArray(value.days)
          || value.days.length < 1 || value.days.length > 7
          || value.days.some((day) => typeof day !== 'number' || !Number.isInteger(day) || day < 0 || day > 6)
          || new Set(value.days).size !== value.days.length
          || typeof value.dailyGoalGlasses !== 'number'
          || !Number.isInteger(value.dailyGoalGlasses)) {
          throw new TypeError('Los ajustes de hidratación no son válidos.');
        }
        return requestControllerHydration('configure', {
          enabled: value.enabled,
          wakeTime: value.wakeTime,
          sleepTime: value.sleepTime,
          promptsPerDay: value.promptsPerDay,
          intervalMinutes: value.intervalMinutes,
          days: value.days as number[],
          dailyGoalGlasses: value.dailyGoalGlasses,
        });
      });
      ipcMain.handle('aura:record-hydration-intake', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede registrar una toma de agua.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para registrar agua.');
        return requestControllerHydration('intake');
      });
      ipcMain.handle('aura:pause-hydration', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede pausar la hidratación.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para pausar la hidratación.');
        return requestControllerHydration('pause');
      });
      ipcMain.handle('aura:get-alarms', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar las alarmas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para consultar las alarmas.');
        return requestControllerAlarm('snapshot');
      });
      ipcMain.handle('aura:create-alarm', (event, value: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede crear alarmas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para crear alarmas.');
        return requestControllerAlarm('create', { draft: parseAlarmDraft(value) });
      });
      ipcMain.handle('aura:update-alarm', (event, id: unknown, value: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede editar alarmas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para editar alarmas.');
        if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new TypeError('El identificador de alarma no es válido.');
        return requestControllerAlarm('update', { alarmId: id, draft: parseAlarmDraft(value) });
      });
      ipcMain.handle('aura:set-alarm-enabled', (event, id: unknown, enabled: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede activar o desactivar alarmas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para cambiar alarmas.');
        if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id) || typeof enabled !== 'boolean') {
          throw new TypeError('Los datos para activar la alarma no son válidos.');
        }
        return requestControllerAlarm('enable', { alarmId: id, enabled });
      });
      ipcMain.handle('aura:delete-alarm', (event, id: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede borrar alarmas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para borrar alarmas.');
        if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new TypeError('El identificador de alarma no es válido.');
        return requestControllerAlarm('delete', { alarmId: id });
      });
      ipcMain.handle('aura:stop-alarm', (event, id: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede apagar alarmas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para apagar alarmas.');
        if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new TypeError('El identificador de alarma no es válido.');
        return requestControllerAlarm('stop', { alarmId: id });
      });
      ipcMain.handle('aura:snooze-alarm', (event, id: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede posponer alarmas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para posponer alarmas.');
        if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new TypeError('El identificador de alarma no es válido.');
        return requestControllerAlarm('snooze', { alarmId: id });
      });
      ipcMain.handle('aura:get-automation-snapshot', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar las automatizaciones.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para revisar las automatizaciones.');
        return requestControllerAutomation('snapshot').then(automationSnapshot);
      });
      ipcMain.handle('aura:preview-automation', (event, value: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede previsualizar automatizaciones.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para previsualizar una rutina.');
        const draft = parseAutomationDraft(value);
        return requestControllerAutomation('preview', {
          name: draft.name,
          skill_id: draft.skillId,
          arguments: draft.arguments,
          repeat_seconds: draft.repeatSeconds,
        }).then((response) => {
          if (!response.preview) {
            throw new Error('El controlador no devolvió la vista previa de la rutina.');
          }
          return response.preview;
        });
      });
      ipcMain.handle('aura:create-automation', (event, value: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede crear automatizaciones.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para crear una rutina.');
        const draft = parseAutomationDraft(value);
        return requestControllerAutomation('create', {
          name: draft.name,
          skill_id: draft.skillId,
          arguments: draft.arguments,
          repeat_seconds: draft.repeatSeconds,
        }).then(automationSnapshot);
      });
      ipcMain.handle('aura:pause-automation', (event, jobId: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede pausar rutinas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para pausar rutinas.');
        if (typeof jobId !== 'number' || !Number.isInteger(jobId) || jobId < 1) {
          throw new TypeError('El identificador de rutina no es válido.');
        }
        return requestControllerAutomation('pause', { job_id: jobId })
          .then(automationSnapshot);
      });
      ipcMain.handle('aura:resume-automation', (event, jobId: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede reanudar rutinas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para reanudar rutinas.');
        if (typeof jobId !== 'number' || !Number.isInteger(jobId) || jobId < 1) {
          throw new TypeError('El identificador de rutina no es válido.');
        }
        return requestControllerAutomation('resume', { job_id: jobId })
          .then(automationSnapshot);
      });
      ipcMain.handle('aura:delete-automation', async (event, jobId: unknown) => {
        const parent = mainWindow;
        if (!parent || BrowserWindow.fromWebContents(event.sender) !== parent) {
          throw new Error('Solo el panel principal puede eliminar rutinas.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para eliminar rutinas.');
        if (typeof jobId !== 'number' || !Number.isInteger(jobId) || jobId < 1) {
          throw new TypeError('El identificador de rutina no es válido.');
        }
        const confirmation = await dialog.showMessageBox(parent, {
          type: 'warning',
          title: 'Eliminar rutina',
          message: `¿Eliminar la rutina #${jobId}?`,
          detail: 'No se volverá a ejecutar. Si está corriendo, Aura intentará detenerla de forma cooperativa.',
          buttons: ['Cancelar', 'Eliminar rutina'],
          defaultId: 0,
          cancelId: 0,
          noLink: true,
        });
        if (confirmation.response !== 1) {
          return {
            snapshot: automationSnapshot(
              await requestControllerAutomation('snapshot')),
            deleted: false,
          };
        }
        const snapshot = automationSnapshot(
          await requestControllerAutomation('delete', { job_id: jobId }));
        return { snapshot, deleted: true };
      });
      ipcMain.handle('aura:pause-all-automations', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede pausar automatizaciones.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para pausar las automatizaciones.');
        return requestControllerAutomation('pause_all').then(automationSnapshot);
      });
      ipcMain.handle('aura:resume-all-automations', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede reanudar automatizaciones.');
        }
        if (accessLocked) throw new Error('Desbloquea Aura para reanudar las automatizaciones.');
        return requestControllerAutomation('resume_all').then(automationSnapshot);
      });
      ipcMain.handle('aura:connect-notion', (event, token: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede conectar Notion.');
        }
        if (typeof token !== 'string' || token.trim().length < 20
          || token.trim().length > 512 || /[\r\n\0]/.test(token)) {
          throw new TypeError('El token de Notion debe tener entre 20 y 512 caracteres, en una sola línea.');
        }
        return requestControllerIntegration('notion', 'connect-notion', {
          token: token.trim(),
        });
      });
      ipcMain.handle('aura:connect-github', (event, token: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede conectar GitHub.');
        }
        if (typeof token !== 'string' || !/^[A-Za-z0-9_]{20,512}$/.test(token.trim())) {
          throw new TypeError('El token de GitHub debe tener entre 20 y 512 caracteres, en una sola línea.');
        }
        return requestControllerIntegration('github', 'connect-github', {
          token: token.trim(),
        });
      });
      ipcMain.handle('aura:connect-ticktick', async (event, clientId: unknown, clientSecret: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede conectar TickTick.');
        }
        if (typeof clientId !== 'string' || typeof clientSecret !== 'string') {
          throw new TypeError('Las credenciales de TickTick no son válidas.');
        }
        return connectTickTick(clientId, clientSecret);
      });
      ipcMain.handle('aura:cancel-ticktick-oauth', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede cancelar TickTick.');
        }
        cancelTickTickOAuth?.();
      });
      ipcMain.handle('aura:connect-google', async (event, service: unknown, clientId: unknown, clientSecret: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede conectar Google.');
        }
        if ((service !== 'gmail' && service !== 'google_calendar')
          || typeof clientId !== 'string' || typeof clientSecret !== 'string') {
          throw new TypeError('La cuenta o las credenciales de Google no son válidas.');
        }
        return connectGoogle(service, clientId, clientSecret);
      });
      ipcMain.handle('aura:cancel-google-oauth', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede cancelar Google OAuth.');
        }
        cancelGoogleOAuth?.();
      });
      ipcMain.handle('aura:connect-microsoft-calendar', async (event, clientId: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede conectar Microsoft Calendar.');
        }
        if (typeof clientId !== 'string') {
          throw new TypeError('El Client ID de Microsoft no es válido.');
        }
        return connectMicrosoftCalendar(clientId);
      });
      ipcMain.handle('aura:cancel-microsoft-oauth', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede cancelar Microsoft OAuth.');
        }
        cancelMicrosoftOAuth?.();
      });
      ipcMain.handle('aura:get-streaming-credential-status', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar credenciales de streaming.');
        }
        return streamingCredentials;
      });
      ipcMain.handle(
        'aura:save-streaming-credentials',
        (event, platform: unknown, clientId: unknown, clientSecret: unknown) => {
          if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
            throw new Error('Solo el panel principal puede guardar credenciales de streaming.');
          }
          if (!isStreamingPlatform(platform)
            || typeof clientId !== 'string'
            || typeof clientSecret !== 'string') {
            throw new TypeError('Las credenciales de streaming no son válidas.');
          }
          return requestStreamingCredentialAction(platform, 'save', {
            clientId,
            clientSecret,
          });
        },
      );
      ipcMain.handle(
        'aura:delete-streaming-credentials',
        (event, platform: unknown) => {
          if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
            throw new Error('Solo el panel principal puede borrar credenciales de streaming.');
          }
          if (!isStreamingPlatform(platform)) {
            throw new TypeError('La plataforma de streaming no es válida.');
          }
          return requestStreamingCredentialAction(platform, 'delete');
        },
      );
      ipcMain.handle('aura:get-streamer-watchers', (event) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede consultar los streamers vigilados.');
        }
        return getStreamerWatchers();
      });
      ipcMain.handle('aura:add-streamer-watcher', async (event, watcher: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede guardar streamers vigilados.');
        }
        return addStreamerWatcher(watcher);
      });
      ipcMain.handle('aura:remove-streamer-watcher', async (event, platform: unknown, username: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede borrar streamers vigilados.');
        }
        return removeStreamerWatcher(platform, username);
      });
      ipcMain.handle('aura:disconnect-integration', (event, service: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede desconectar integraciones.');
        }
        if (!isIntegrationService(service)) throw new TypeError('La integración no es válida.');
        return requestControllerIntegration(service, 'disconnect');
      });
      ipcMain.handle('aura:test-integration', (event, service: unknown) => {
        if (BrowserWindow.fromWebContents(event.sender) !== mainWindow) {
          throw new Error('Solo el panel principal puede comprobar integraciones.');
        }
        if (!isIntegrationService(service)) throw new TypeError('La integración no es válida.');
        return requestIntegrationCheck(service);
      });

      startConversationWorker();
      startMediaWorker();
      await startWakeWorker();
    } catch (error) {
      console.error('No se pudo iniciar Aura:', error);
      await dialog.showMessageBox({
        type: 'error',
        title: 'Aura',
        message: 'No se pudo iniciar Aura.',
        detail: error instanceof Error ? error.message : String(error),
      });
      quitApplication();
    }
  });
}

app.on('activate', showWindow);
app.on('before-quit', () => {
  quitting = true;
  clearVoiceIdentityOperations();
  cancelTickTickOAuth?.();
  tickTickOAuthServer?.close();
  tickTickOAuthServer = null;
  cancelGoogleOAuth?.();
  googleOAuthServer?.close();
  googleOAuthServer = null;
  cancelMicrosoftOAuth?.();
  microsoftOAuthServer?.close();
  microsoftOAuthServer = null;
  failPendingIntegrationRequests('Aura se está cerrando.');
  failPendingIntegrationChecks('Aura se está cerrando.');
  failPendingStreamingCredentialRequests('Aura se está cerrando.');
  void stopWakeWorker();
  stopLocationTracking();
  globalShortcut.unregisterAll();
});

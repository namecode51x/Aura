export type MicrophoneStatus = 'starting' | 'listening' | 'muted' | 'unavailable';

export interface DesktopState {
  microphone: MicrophoneStatus;
  launchAtLogin: boolean;
  wakeWordEnabled: boolean;
  message: string;
}

export interface ScreenSource {
  id: string;
  name: string;
  thumbnail: string;
  kind: 'screen' | 'window';
}

export type WindowAction = 'minimize' | 'maximize' | 'close' | 'fullscreen' | 'hide-quick-bar' | 'open-palette' | 'close-palette';

export type PresenceState = 'ACTIVA' | 'ATENTA' | 'DESCANSO' | 'AUSENTE-TRABAJANDO' | 'disabled';

export type AuraSection =
  | 'inicio'
  | 'chat'
  | 'lanzadera'
  | 'tareas'
  | 'automatizaciones'
  | 'pantalla'
  | 'mapa'
  | 'clima'
  | 'sistema'
  | 'configuracion'
  | 'personalizacion';

export interface LaunchApp {
  id: string;
  name: string;
  source: 'allowlist' | 'installed' | 'store' | 'steam';
}

export interface LaunchpadSnapshot {
  apps: LaunchApp[];
  openAppsFull: boolean;
  error: string;
}
export type PanelAnimation = 'enter' | 'exit';
export type UpdateStatus = 'idle' | 'checking' | 'current' | 'available' | 'downloading' | 'downloaded' | 'error' | 'unsupported';
export type CommandSource = 'voice' | 'keyboard';
export type LlmProvider = 'groq' | 'openrouter';
export type AiProvider = LlmProvider | 'local';
export type VoiceCallState = 'inactive' | 'waiting' | 'listening' | 'thinking' | 'speaking' | 'paused';
export type IntegrationService = 'notion' | 'ticktick' | 'gmail' | 'google_calendar' | 'microsoft_calendar' | 'github';
export type ReminderNotifier = 'existing' | 'aura' | 'ticktick';
export type StreamingPlatform = 'twitch' | 'kick';
export type StreamerPlatform = 'twitch' | 'kick' | 'youtube' | 'tiktok';
export type StreamingCredentialStatus = Record<StreamingPlatform, boolean>;

export interface StreamerWatcher {
  platform: StreamerPlatform;
  username: string;
  channelId?: string;
  displayName?: string;
}
export type MediaWidgetPlacement = 'desktop' | 'taskbar';
export type MediaControlAction = 'play' | 'pause' | 'toggle' | 'next' | 'previous';

export const TICKTICK_REDIRECT_URI = 'http://localhost:8737/oauth/callback/ticktick';

export interface IntegrationStatus {
  connected: boolean;
  configured: boolean;
}

export type IntegrationStatuses = Record<IntegrationService, IntegrationStatus>;

export interface IntegrationCheck {
  ok: boolean;
  identity: string;
  detail: string;
}

export type IntegrationTaskSource = 'aura' | 'notion' | 'ticktick';
export type IntegrationTaskStatus = 'pending' | 'completed';

export interface IntegrationTask {
  id: number;
  title: string;
  description: string;
  project: string;
  dueUtc: string | null;
  dueDisplay: string;
  status: IntegrationTaskStatus;
  source: IntegrationTaskSource;
  sources: IntegrationTaskSource[];
  notionUrl: string;
  tickTickTaskId: string;
  tickTickListId: string;
  needsRetry: boolean;
  lastError: string;
  updatedAt: number;
}

export interface IntegrationTaskSnapshot {
  tasks: IntegrationTask[];
  sync: {
    lastSuccess: number | null;
    lastError: string;
  };
  integrations: IntegrationStatuses;
  tickTickLists?: TickTickList[];
  tickTickSelected?: string;
  tickTickListsError?: string;
}

/** Una tarea REAL de TickTick tal como la dibuja la ventana «Tareas de hoy». */
export interface TasksHudTask {
  id: string;
  title: string;
  notes: string;
  /** «HH:MM» en la zona de Aura, o null si es de todo el día. */
  time: string | null;
  allDay: boolean;
  /** Días desde hoy (negativo = atrasada). */
  dayOffset: number;
  dueEpochMs: number;
  overdue: boolean;
}

export type TasksHudRead = 'read' | 'silent';

export interface TasksHudPayload {
  day: 'today' | 'tomorrow' | 'day_after_tomorrow' | 'today_tomorrow';
  label: string;
  dateLabel: string;
  generatedAt: number;
  timezone: string;
  zoneOffsetMinutes: number;
  read: TasksHudRead;
  overdueCount: number;
  total: number;
  truncated: number;
  tasks: TasksHudTask[];
}

export interface TasksHudSnapshot {
  payload: TasksHudPayload | null;
  accentColor: string;
  speaking: boolean;
}

export interface HydrationSnapshot {
  enabled: boolean;
  wakeTime: string;
  sleepTime: string;
  promptsPerDay: number;
  intervalMinutes: number;
  days: number[];
  dailyGoalGlasses: number;
  pausedUntil: number;
  checkInsToday: number;
  lastIntakeAt: number | null;
  nextPromptAt: number | null;
  historyWeek: Array<{ localDate: string; count: number }>;
}

export interface Alarm {
  id: string;
  name: string;
  nextFireAt: number;
  localTime: string;
  days: number[];
  enabled: boolean;
  tone: 'local' | 'gentle' | 'bright' | 'spotify';
  snoozeMinutes: number;
  ringing: boolean;
  lastState: string;
  lastFiredAt: number | null;
}

export interface AlarmDraft {
  name: string;
  dueAt: number;
  days: number[];
  tone: Alarm['tone'];
  snoozeMinutes: number;
}

export type AutomationRoutineStatus =
  | 'queued'
  | 'running'
  | 'paused'
  | 'awaiting_approval'
  | 'approval_pending'
  | 'completed'
  | 'failed'
  | 'blocked'
  | 'cancelled';

export interface AutomationParameter {
  type?: 'string' | 'integer' | 'number' | 'boolean';
  description?: string;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  enum?: Array<string | number | boolean>;
}

export interface AutomationSkill {
  skillId: string;
  name: string;
  description: string;
  parameters: {
    properties: Record<string, AutomationParameter>;
    required: string[];
  };
  networkDomains: string[];
}

export interface AutomationRun {
  startedAt: number;
  completedAt: number | null;
  status: AutomationRoutineStatus;
  errorCode: string;
}

export interface AutomationRoutine {
  jobId: number;
  name: string;
  skillId: string;
  actionSummary: string;
  riskLevel: number;
  status: AutomationRoutineStatus;
  nextRunAt: number;
  repeatSeconds: number | null;
  runCount: number;
  lastError: string;
  resultSummary: string;
  runs: AutomationRun[];
}

export interface AutomationSnapshot {
  paused: boolean;
  enabled: boolean;
  presenceMode: string;
  routines: AutomationRoutine[];
  skills: AutomationSkill[];
}

export interface AutomationRoutineDraft {
  name: string;
  skillId: string;
  arguments: Record<string, string | number | boolean>;
  repeatSeconds: number;
}

export interface AutomationPreview {
  name: string;
  skill_id: string;
  skill_name: string;
  action_summary: string;
  repeat_seconds: number;
  network_domains: string[];
}

export interface TickTickList {
  id: string;
  name: string;
}

export interface MediaState {
  status: 'playing' | 'paused' | 'idle' | 'unavailable';
  title?: string;
  artist?: string;
  appName?: string;
  positionSeconds?: number;
  durationSeconds?: number;
  message?: string;
}

export interface UpdateState {
  status: UpdateStatus;
  currentVersion: string;
  availableVersion?: string;
  percent?: number;
  message?: string;
}

export interface DesktopPreferences {
  assistantName: 'Aura';
  wakeWord: string;
  voiceInputMode: 'wake_word' | 'push_to_talk';
  personality: 'casual' | 'formal' | 'playful';
  systemPrompt: string;
  voiceEngine: 'edge' | 'kokoro' | 'sapi';
  voiceId: string;
  speechLanguage: 'es' | 'en' | 'auto';
  speechRate: number;
  speechVolume: number;
  speakingOverlayEnabled: boolean;
  microphoneDevice: string;
  accentColor: string;
  animationIntensity: number;
  animationStyle: 'reactor' | 'rings' | 'waveform' | 'waves' | 'orb' | 'hologram';
  lowPowerMode: boolean;
  wakeHotkey: string;
  closeToTray: boolean;
  mediaWidgetPlacement: MediaWidgetPlacement;
  reminderNotifier: ReminderNotifier;
  manualLocation: ManualLocation | null;
  modules: {
    map: boolean;
    weather: boolean;
    system: boolean;
  };
  aiProvider: AiProvider;
  groqModel: string;
  openrouterModel: string;
  localModelUrl: string;
  localModel: string;
}

export interface ManualLocation {
  latitude: number;
  longitude: number;
  place: string;
  accuracy: number;
}

export type ApiKeyStatus = Record<LlmProvider, boolean>;

export interface MicrophoneDevice {
  index: number;
  name: string;
  default: boolean;
}

export interface VoiceIdentityStatus {
  state: 'not-enrolled' | 'enrolling' | 'enrolled' | 'verifying' | 'locked' | 'unavailable' | 'error';
  samplesCollected: number;
  message: string;
  passwordConfigured: boolean;
}

export interface AuraDesktopApi {
  getState(): Promise<DesktopState>;
  setMicrophoneMuted(muted: boolean): Promise<DesktopState>;
  setLaunchAtLogin(enabled: boolean): Promise<DesktopState>;
  windowAction(action: WindowAction): Promise<void>;
  submitCommand(text: string): Promise<void>;
  getVoiceCallState(): Promise<VoiceCallState>;
  onVoiceCallState(callback: (state: VoiceCallState) => void): () => void;
  getIntegrationTasks(): Promise<IntegrationTaskSnapshot>;
  syncIntegrationTasks(): Promise<IntegrationTaskSnapshot>;
  completeIntegrationTask(taskId: number): Promise<IntegrationTaskSnapshot>;
  getTickTickLists(): Promise<IntegrationTaskSnapshot>;
  selectTickTickList(listId: string): Promise<IntegrationTaskSnapshot>;
  getHydrationSnapshot(): Promise<HydrationSnapshot>;
  configureHydration(settings: Pick<HydrationSnapshot, 'enabled' | 'wakeTime' | 'sleepTime' | 'promptsPerDay' | 'intervalMinutes' | 'days' | 'dailyGoalGlasses'>): Promise<HydrationSnapshot>;
  recordHydrationIntake(): Promise<HydrationSnapshot>;
  pauseHydration(): Promise<HydrationSnapshot>;
  getAlarms(): Promise<Alarm[]>;
  createAlarm(draft: AlarmDraft): Promise<Alarm[]>;
  updateAlarm(id: string, draft: AlarmDraft): Promise<Alarm[]>;
  setAlarmEnabled(id: string, enabled: boolean): Promise<Alarm[]>;
  deleteAlarm(id: string): Promise<Alarm[]>;
  stopAlarm(id: string): Promise<Alarm[]>;
  snoozeAlarm(id: string): Promise<Alarm[]>;
  getAutomationSnapshot(): Promise<AutomationSnapshot>;
  previewAutomation(draft: AutomationRoutineDraft): Promise<AutomationPreview>;
  createAutomation(draft: AutomationRoutineDraft): Promise<AutomationSnapshot>;
  pauseAutomation(jobId: number): Promise<AutomationSnapshot>;
  resumeAutomation(jobId: number): Promise<AutomationSnapshot>;
  deleteAutomation(jobId: number): Promise<{ snapshot: AutomationSnapshot; deleted: boolean }>;
  pauseAllAutomations(): Promise<AutomationSnapshot>;
  resumeAllAutomations(): Promise<AutomationSnapshot>;
  onState(callback: (state: DesktopState) => void): () => void;
  onWakeCommand(callback: (command: string) => void): () => void;
  onControlPanelOpen(callback: () => void): () => void;
  onUserCommand(callback: (command: string, source: CommandSource) => void): () => void;
  onAlarmRinging(callback: (alarm: Alarm) => void): () => void;
  onQuickBarOpened(callback: () => void): () => void;
  onQuickBarCloseRequested(callback: () => void): () => void;
  onConversationEvent(callback: (event: ConversationEvent) => void): () => void;
  onAudioLevel(callback: (level: number) => void): () => void;
  onVoicePartial(callback: (text: string) => void): () => void;
  onPanelAnimation(callback: (animation: PanelAnimation) => void): () => void;
  getUpdateState(): Promise<UpdateState>;
  checkForUpdates(): Promise<UpdateState>;
  installUpdate(): Promise<void>;
  onUpdateState(callback: (state: UpdateState) => void): () => void;
  getMediaState(): Promise<MediaState>;
  onMediaState(callback: (state: MediaState) => void): () => void;
  controlMedia(action: MediaControlAction): Promise<boolean>;
  openMediaWidget(): Promise<void>;
  closeMediaWidget(): Promise<void>;
  getMediaWidgetAccentColor(): Promise<string>;
  onMediaWidgetAccent(callback: (color: string) => void): () => void;
  getTasksHud(): Promise<TasksHudSnapshot>;
  closeTasksHud(): Promise<void>;
  onTasksHud(callback: (payload: TasksHudPayload) => void): () => void;
  onTasksHudSpeaking(callback: (speaking: boolean) => void): () => void;
  sendConversation(text: string, voice?: boolean): Promise<void>;
  testVoice(): Promise<void>;
  getMicrophoneDevices(): Promise<MicrophoneDevice[]>;
  getVoiceIdentityStatus(): Promise<VoiceIdentityStatus>;
  startVoiceEnrollment(): Promise<void>;
  cancelVoiceEnrollment(): Promise<void>;
  deleteVoiceIdentity(): Promise<void>;
  setAuraPassword(password: string): Promise<void>;
  unlockAura(password: string): Promise<void>;
  onVoiceIdentityStatus(callback: (status: VoiceIdentityStatus) => void): () => void;
  setLocationTracking(enabled: boolean): Promise<void>;
  openLocationSettings(): Promise<void>;
  openExternal(url: string): Promise<void>;
  getLaunchpad(): Promise<LaunchpadSnapshot>;
  launchApp(id: string, name: string): Promise<void>;
  runPaletteCommand(text: string): Promise<void>;
  openSection(section: AuraSection): Promise<void>;
  onNavigateSection(callback: (section: AuraSection) => void): () => void;
  onPresence(callback: (state: PresenceState) => void): () => void;
  onLocation(callback: (event: LocationEvent) => void): () => void;
  setDashboardModule(module: 'weather' | 'system', enabled: boolean, refreshIntervalMs?: number): Promise<void>;
  onWeather(callback: (weather: WeatherState) => void): () => void;
  onSystemMetrics(callback: (metrics: SystemMetrics) => void): () => void;
  onSystemError(callback: (message: string) => void): () => void;
  getPreferences(): Promise<DesktopPreferences>;
  updatePreferences(preferences: DesktopPreferences): Promise<DesktopPreferences>;
  onPreferences(callback: (preferences: DesktopPreferences) => void): () => void;
  getScreenSources(): Promise<ScreenSource[]>;
  getApiKeyStatus(): Promise<ApiKeyStatus>;
  setApiKey(provider: LlmProvider, key: string): Promise<ApiKeyStatus>;
  deleteApiKey(provider: LlmProvider): Promise<ApiKeyStatus>;
  getIntegrationStatuses(): Promise<IntegrationStatuses>;
  onIntegrationStatus(callback: (statuses: IntegrationStatuses) => void): () => void;
  connectNotion(token: string): Promise<IntegrationStatus>;
  connectGitHub(token: string): Promise<IntegrationStatus>;
  connectTickTick(clientId: string, clientSecret: string): Promise<IntegrationStatus>;
  connectGoogle(service: 'gmail' | 'google_calendar', clientId: string, clientSecret: string): Promise<IntegrationStatus>;
  cancelGoogleOAuth(): Promise<void>;
  connectMicrosoftCalendar(clientId: string): Promise<IntegrationStatus>;
  cancelMicrosoftOAuth(): Promise<void>;
  cancelTickTickOAuth(): Promise<void>;
  getStreamingCredentialStatus(): Promise<StreamingCredentialStatus>;
  onStreamingCredentialStatus(callback: (status: StreamingCredentialStatus) => void): () => void;
  saveStreamingCredentials(platform: StreamingPlatform, clientId: string, clientSecret: string): Promise<StreamingCredentialStatus>;
  deleteStreamingCredentials(platform: StreamingPlatform): Promise<StreamingCredentialStatus>;
  getStreamerWatchers(): Promise<StreamerWatcher[]>;
  addStreamerWatcher(watcher: StreamerWatcher): Promise<StreamerWatcher[]>;
  removeStreamerWatcher(platform: StreamerPlatform, username: string): Promise<StreamerWatcher[]>;
  disconnectIntegration(service: IntegrationService): Promise<IntegrationStatus>;
  testIntegration(service: IntegrationService): Promise<IntegrationCheck>;
}

export interface ConversationEvent {
  type: 'ready' | 'message' | 'state' | 'delta' | 'error';
  state?: 'idle' | 'listening' | 'thinking' | 'speaking';
  role?: 'user' | 'assistant' | 'system';
  text?: string;
  messages?: Array<{ role: 'user' | 'assistant' | 'system'; text: string }>;
}

export interface LocationState {
  status: 'starting' | 'searching' | 'ready' | 'permission-denied' | 'unavailable';
  source?: 'windows' | 'manual';
  latitude?: number;
  longitude?: number;
  accuracy?: number;
  place?: string;
  message?: string;
}

export interface LocationEvent {
  type: 'state' | 'position';
  location: LocationState;
}

export interface WeatherDay {
  date: string;
  code: number;
  high: number;
  low: number;
  rainProbability: number;
}

export interface WeatherHour {
  time: string;
  code: number;
  temperature: number;
  rainProbability: number;
}

export interface WeatherState {
  status: 'loading' | 'ready' | 'unavailable';
  offline: boolean;
  fetchedAt?: string;
  place?: string;
  latitude?: number;
  longitude?: number;
  current?: {
    code: number;
    temperature: number;
    feelsLike: number;
    humidity: number;
    wind: number;
    rain: number;
  };
  hourly?: WeatherHour[];
  daily?: WeatherDay[];
  message?: string;
}

export interface SystemMetrics {
  capturedAt: string;
  online: boolean;
  cpu: { usage: number; cores: number; model: string };
  memory: { used: number; total: number; usage: number };
  disk: { used: number; total: number; usage: number; mount: string };
  battery: { available: boolean; percent?: number; charging?: boolean; timeRemaining?: number };
  network: { name: string; download: number; upload: number };
}

declare global {
  interface Window {
    aura: AuraDesktopApi;
  }
}

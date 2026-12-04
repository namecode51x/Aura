export type MicrophoneStatus = 'starting' | 'listening' | 'muted' | 'unavailable';

export interface DesktopState {
  microphone: MicrophoneStatus;
  launchAtLogin: boolean;
  wakeWordEnabled: boolean;
  message: string;
}

export type WindowAction = 'minimize' | 'maximize' | 'close' | 'fullscreen' | 'hide-quick-bar';
export type PanelAnimation = 'enter' | 'exit';
export type UpdateStatus = 'idle' | 'checking' | 'current' | 'available' | 'downloading' | 'downloaded' | 'error' | 'unsupported';
export type CommandSource = 'voice' | 'keyboard';
export type LlmProvider = 'groq' | 'openrouter';
export type AiProvider = LlmProvider | 'local';
export type VoiceCallState = 'inactive' | 'waiting' | 'listening' | 'thinking' | 'speaking' | 'paused';
export type IntegrationService = 'notion' | 'ticktick' | 'gmail' | 'google_calendar';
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
  manualLocation: ManualLocation | null;
  modules: {
    map: boolean;
    weather: boolean;
    system: boolean;
  };
  aiProvider: AiProvider;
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
  onState(callback: (state: DesktopState) => void): () => void;
  onWakeCommand(callback: (command: string) => void): () => void;
  onControlPanelOpen(callback: () => void): () => void;
  onUserCommand(callback: (command: string, source: CommandSource) => void): () => void;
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
  onLocation(callback: (event: LocationEvent) => void): () => void;
  setDashboardModule(module: 'weather' | 'system', enabled: boolean, refreshIntervalMs?: number): Promise<void>;
  onWeather(callback: (weather: WeatherState) => void): () => void;
  onSystemMetrics(callback: (metrics: SystemMetrics) => void): () => void;
  onSystemError(callback: (message: string) => void): () => void;
  getPreferences(): Promise<DesktopPreferences>;
  updatePreferences(preferences: DesktopPreferences): Promise<DesktopPreferences>;
  onPreferences(callback: (preferences: DesktopPreferences) => void): () => void;
  getApiKeyStatus(): Promise<ApiKeyStatus>;
  setApiKey(provider: LlmProvider, key: string): Promise<ApiKeyStatus>;
  deleteApiKey(provider: LlmProvider): Promise<ApiKeyStatus>;
  getIntegrationStatuses(): Promise<IntegrationStatuses>;
  onIntegrationStatus(callback: (statuses: IntegrationStatuses) => void): () => void;
  connectNotion(token: string): Promise<IntegrationStatus>;
  connectTickTick(clientId: string, clientSecret: string): Promise<IntegrationStatus>;
  connectGoogle(service: 'gmail' | 'google_calendar', clientId: string, clientSecret: string): Promise<IntegrationStatus>;
  cancelGoogleOAuth(): Promise<void>;
  cancelTickTickOAuth(): Promise<void>;
  getStreamingCredentialStatus(): Promise<StreamingCredentialStatus>;
  onStreamingCredentialStatus(callback: (status: StreamingCredentialStatus) => void): () => void;
  saveStreamingCredentials(platform: StreamingPlatform, clientId: string, clientSecret: string): Promise<StreamingCredentialStatus>;
  deleteStreamingCredentials(platform: StreamingPlatform): Promise<StreamingCredentialStatus>;
  getStreamerWatchers(): Promise<StreamerWatcher[]>;
  addStreamerWatcher(watcher: StreamerWatcher): Promise<StreamerWatcher[]>;
  removeStreamerWatcher(platform: StreamerPlatform, username: string): Promise<StreamerWatcher[]>;
  disconnectIntegration(service: IntegrationService): Promise<IntegrationStatus>;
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

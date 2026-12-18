import { contextBridge, ipcRenderer } from 'electron';
import type { Alarm, AlarmDraft, AuraDesktopApi, AuraSection, AutomationRoutineDraft, CommandSource, ConversationEvent, DesktopPreferences, DesktopState, HydrationSnapshot, IntegrationService, IntegrationStatuses, LaunchpadSnapshot, LocationEvent, LlmProvider, MediaControlAction, MediaState, PanelAnimation, PresenceState, StreamingCredentialStatus, StreamingPlatform, SystemMetrics, TasksHudPayload, UpdateState, VoiceCallState, VoiceIdentityStatus, WeatherState, WindowAction } from '../shared';

let pendingNavigateSection: AuraSection | null = null;
let navigateSectionHandler: ((section: AuraSection) => void) | null = null;
ipcRenderer.on('aura:navigate-section', (_event, section: AuraSection) => {
  if (typeof section !== 'string') return;
  if (navigateSectionHandler) navigateSectionHandler(section);
  else pendingNavigateSection = section;
});

const api: AuraDesktopApi = {
  getState: () => ipcRenderer.invoke('aura:get-state'),
  setMicrophoneMuted: (muted) => ipcRenderer.invoke('aura:set-microphone-muted', muted),
  setLaunchAtLogin: (enabled) => ipcRenderer.invoke('aura:set-launch-at-login', enabled),
  windowAction: (action: WindowAction) => ipcRenderer.invoke('aura:window-action', action),
  submitCommand: (text: string) => ipcRenderer.invoke('aura:submit-command', text),
  getVoiceCallState: () => ipcRenderer.invoke('aura:get-voice-call-state'),
  onVoiceCallState: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, state: VoiceCallState) => callback(state);
    ipcRenderer.on('aura:voice-call-state', listener);
    return () => ipcRenderer.removeListener('aura:voice-call-state', listener);
  },
  getIntegrationTasks: () => ipcRenderer.invoke('aura:get-integration-tasks'),
  syncIntegrationTasks: () => ipcRenderer.invoke('aura:sync-integration-tasks'),
  completeIntegrationTask: (taskId: number) => ipcRenderer.invoke('aura:complete-integration-task', taskId),
  getTickTickLists: () => ipcRenderer.invoke('aura:get-ticktick-lists'),
  selectTickTickList: (listId: string) => ipcRenderer.invoke('aura:select-ticktick-list', listId),
  getHydrationSnapshot: () => ipcRenderer.invoke('aura:get-hydration'),
  configureHydration: (settings: Pick<HydrationSnapshot, 'enabled' | 'wakeTime' | 'sleepTime' | 'promptsPerDay' | 'intervalMinutes' | 'days' | 'dailyGoalGlasses'>) =>
    ipcRenderer.invoke('aura:configure-hydration', settings),
  recordHydrationIntake: () => ipcRenderer.invoke('aura:record-hydration-intake'),
  pauseHydration: () => ipcRenderer.invoke('aura:pause-hydration'),
  getAlarms: () => ipcRenderer.invoke('aura:get-alarms'),
  createAlarm: (draft: AlarmDraft) => ipcRenderer.invoke('aura:create-alarm', draft),
  updateAlarm: (id: string, draft: AlarmDraft) => ipcRenderer.invoke('aura:update-alarm', id, draft),
  setAlarmEnabled: (id: string, enabled: boolean) => ipcRenderer.invoke('aura:set-alarm-enabled', id, enabled),
  deleteAlarm: (id: string) => ipcRenderer.invoke('aura:delete-alarm', id),
  stopAlarm: (id: string) => ipcRenderer.invoke('aura:stop-alarm', id),
  snoozeAlarm: (id: string) => ipcRenderer.invoke('aura:snooze-alarm', id),
  getAutomationSnapshot: () => ipcRenderer.invoke('aura:get-automation-snapshot'),
  previewAutomation: (draft: AutomationRoutineDraft) => ipcRenderer.invoke('aura:preview-automation', draft),
  createAutomation: (draft: AutomationRoutineDraft) => ipcRenderer.invoke('aura:create-automation', draft),
  pauseAutomation: (jobId: number) => ipcRenderer.invoke('aura:pause-automation', jobId),
  resumeAutomation: (jobId: number) => ipcRenderer.invoke('aura:resume-automation', jobId),
  deleteAutomation: (jobId: number) => ipcRenderer.invoke('aura:delete-automation', jobId),
  pauseAllAutomations: () => ipcRenderer.invoke('aura:pause-all-automations'),
  resumeAllAutomations: () => ipcRenderer.invoke('aura:resume-all-automations'),
  onState: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, state: DesktopState) => callback(state);
    ipcRenderer.on('aura:state', listener);
    return () => ipcRenderer.removeListener('aura:state', listener);
  },
  onWakeCommand: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, command: string) => callback(command);
    ipcRenderer.on('aura:wake-command', listener);
    return () => ipcRenderer.removeListener('aura:wake-command', listener);
  },
  onControlPanelOpen: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('aura:control-panel-open', listener);
    return () => ipcRenderer.removeListener('aura:control-panel-open', listener);
  },
  onUserCommand: (callback) => {
    const listener = (
      _event: Electron.IpcRendererEvent,
      command: string,
      source: CommandSource,
    ) => callback(command, source);
    ipcRenderer.on('aura:user-command', listener);
    return () => ipcRenderer.removeListener('aura:user-command', listener);
  },
  onAlarmRinging: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, alarm: Alarm) => callback(alarm);
    ipcRenderer.on('aura:alarm-ringing', listener);
    return () => ipcRenderer.removeListener('aura:alarm-ringing', listener);
  },
  onQuickBarOpened: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('aura:quickbar-opened', listener);
    return () => ipcRenderer.removeListener('aura:quickbar-opened', listener);
  },
  onQuickBarCloseRequested: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('aura:quickbar-close-requested', listener);
    return () => ipcRenderer.removeListener('aura:quickbar-close-requested', listener);
  },
  onConversationEvent: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, message: ConversationEvent) => callback(message);
    ipcRenderer.on('aura:conversation-event', listener);
    return () => ipcRenderer.removeListener('aura:conversation-event', listener);
  },
  onAudioLevel: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, level: number) => callback(level);
    ipcRenderer.on('aura:audio-level', listener);
    return () => ipcRenderer.removeListener('aura:audio-level', listener);
  },
  onVoicePartial: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, text: string) => callback(text);
    ipcRenderer.on('aura:voice-partial', listener);
    return () => ipcRenderer.removeListener('aura:voice-partial', listener);
  },
  onPanelAnimation: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, animation: PanelAnimation) => callback(animation);
    ipcRenderer.on('aura:panel-animation', listener);
    return () => ipcRenderer.removeListener('aura:panel-animation', listener);
  },
  getUpdateState: () => ipcRenderer.invoke('aura:get-update-state'),
  checkForUpdates: () => ipcRenderer.invoke('aura:check-updates'),
  installUpdate: () => ipcRenderer.invoke('aura:install-update'),
  onUpdateState: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, state: UpdateState) => callback(state);
    ipcRenderer.on('aura:update-state', listener);
    return () => ipcRenderer.removeListener('aura:update-state', listener);
  },
  getMediaState: () => ipcRenderer.invoke('aura:get-media-state'),
  onMediaState: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, state: MediaState) => callback(state);
    ipcRenderer.on('aura:media-state', listener);
    return () => ipcRenderer.removeListener('aura:media-state', listener);
  },
  controlMedia: (action: MediaControlAction) => ipcRenderer.invoke('aura:media-control', action),
  openMediaWidget: () => ipcRenderer.invoke('aura:open-media-widget'),
  closeMediaWidget: () => ipcRenderer.invoke('aura:close-media-widget'),
  getMediaWidgetAccentColor: () => ipcRenderer.invoke('aura:get-media-widget-accent'),
  onMediaWidgetAccent: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, color: string) => callback(color);
    ipcRenderer.on('aura:media-widget-accent', listener);
    return () => ipcRenderer.removeListener('aura:media-widget-accent', listener);
  },
  getTasksHud: () => ipcRenderer.invoke('aura:tasks-hud-get'),
  closeTasksHud: () => ipcRenderer.invoke('aura:tasks-hud-close'),
  onTasksHud: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, payload: TasksHudPayload) => callback(payload);
    ipcRenderer.on('aura:tasks-hud', listener);
    return () => ipcRenderer.removeListener('aura:tasks-hud', listener);
  },
  onTasksHudSpeaking: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, speaking: boolean) => callback(speaking);
    ipcRenderer.on('aura:tasks-hud-speaking', listener);
    return () => ipcRenderer.removeListener('aura:tasks-hud-speaking', listener);
  },
  sendConversation: (text, voice = false) => ipcRenderer.invoke('aura:send-conversation', text, voice),
  testVoice: () => ipcRenderer.invoke('aura:test-voice'),
  getMicrophoneDevices: () => ipcRenderer.invoke('aura:get-microphone-devices'),
  getVoiceIdentityStatus: () => ipcRenderer.invoke('aura:get-voice-identity-status'),
  startVoiceEnrollment: () => ipcRenderer.invoke('aura:start-voice-enrollment'),
  cancelVoiceEnrollment: () => ipcRenderer.invoke('aura:cancel-voice-enrollment'),
  deleteVoiceIdentity: () => ipcRenderer.invoke('aura:delete-voice-identity'),
  setAuraPassword: (password) => ipcRenderer.invoke('aura:set-password', password),
  unlockAura: (password) => ipcRenderer.invoke('aura:unlock-aura', password),
  onVoiceIdentityStatus: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, status: VoiceIdentityStatus) => callback(status);
    ipcRenderer.on('aura:voice-identity-status', listener);
    return () => ipcRenderer.removeListener('aura:voice-identity-status', listener);
  },
  setLocationTracking: (enabled) => ipcRenderer.invoke('aura:set-location-tracking', enabled),
  openLocationSettings: () => ipcRenderer.invoke('aura:open-location-settings'),
  openExternal: (url: string) => ipcRenderer.invoke('aura:open-external', url),
  getLaunchpad: () => ipcRenderer.invoke('aura:get-launchpad'),
  launchApp: (id: string, name: string) => ipcRenderer.invoke('aura:launch-app', id, name),
  runPaletteCommand: (text: string) => ipcRenderer.invoke('aura:palette-command', text),
  openSection: (section: AuraSection) => ipcRenderer.invoke('aura:open-section', section),
  onNavigateSection: (callback) => {
    navigateSectionHandler = callback;
    if (pendingNavigateSection) {
      const pending = pendingNavigateSection;
      pendingNavigateSection = null;
      callback(pending);
    }
    return () => {
      if (navigateSectionHandler === callback) navigateSectionHandler = null;
    };
  },
  onPresence: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, state: PresenceState) => callback(state);
    ipcRenderer.on('aura:presence', listener);
    return () => ipcRenderer.removeListener('aura:presence', listener);
  },
  onLocation: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, location: LocationEvent) => callback(location);
    ipcRenderer.on('aura:location', listener);
    return () => ipcRenderer.removeListener('aura:location', listener);
  },
  setDashboardModule: (module, enabled, refreshIntervalMs) => ipcRenderer.invoke('aura:set-dashboard-module', module, enabled, refreshIntervalMs),
  onWeather: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, weather: WeatherState) => callback(weather);
    ipcRenderer.on('aura:weather', listener);
    return () => ipcRenderer.removeListener('aura:weather', listener);
  },
  onSystemMetrics: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, metrics: SystemMetrics) => callback(metrics);
    ipcRenderer.on('aura:system-metrics', listener);
    return () => ipcRenderer.removeListener('aura:system-metrics', listener);
  },
  onSystemError: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, message: string) => callback(message);
    ipcRenderer.on('aura:system-error', listener);
    return () => ipcRenderer.removeListener('aura:system-error', listener);
  },
  getPreferences: () => ipcRenderer.invoke('aura:get-preferences'),
  updatePreferences: (preferences: DesktopPreferences) => ipcRenderer.invoke('aura:update-preferences', preferences),
  onPreferences: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, preferences: DesktopPreferences) => callback(preferences);
    ipcRenderer.on('aura:preferences', listener);
    return () => ipcRenderer.removeListener('aura:preferences', listener);
  },
  getScreenSources: () => ipcRenderer.invoke('aura:get-screen-sources'),
  getApiKeyStatus: () => ipcRenderer.invoke('aura:get-api-key-status'),
  setApiKey: (provider: LlmProvider, key: string) => ipcRenderer.invoke('aura:set-api-key', provider, key),
  deleteApiKey: (provider: LlmProvider) => ipcRenderer.invoke('aura:delete-api-key', provider),
  getIntegrationStatuses: () => ipcRenderer.invoke('aura:get-integration-status'),
  onIntegrationStatus: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, statuses: IntegrationStatuses) => callback(statuses);
    ipcRenderer.on('aura:integration-status', listener);
    return () => ipcRenderer.removeListener('aura:integration-status', listener);
  },
  connectNotion: (token: string) => ipcRenderer.invoke('aura:connect-notion', token),
  connectGitHub: (token: string) => ipcRenderer.invoke('aura:connect-github', token),
  connectTickTick: (clientId: string, clientSecret: string) => ipcRenderer.invoke('aura:connect-ticktick', clientId, clientSecret),
  cancelTickTickOAuth: () => ipcRenderer.invoke('aura:cancel-ticktick-oauth'),
  connectGoogle: (service: 'gmail' | 'google_calendar', clientId: string, clientSecret: string) =>
    ipcRenderer.invoke('aura:connect-google', service, clientId, clientSecret),
  cancelGoogleOAuth: () => ipcRenderer.invoke('aura:cancel-google-oauth'),
  connectMicrosoftCalendar: (clientId: string) =>
    ipcRenderer.invoke('aura:connect-microsoft-calendar', clientId),
  cancelMicrosoftOAuth: () =>
    ipcRenderer.invoke('aura:cancel-microsoft-oauth'),
  getStreamingCredentialStatus: () => ipcRenderer.invoke('aura:get-streaming-credential-status'),
  onStreamingCredentialStatus: (callback) => {
    const listener = (_event: Electron.IpcRendererEvent, status: StreamingCredentialStatus) => callback(status);
    ipcRenderer.on('aura:streaming-credential-status', listener);
    return () => ipcRenderer.removeListener('aura:streaming-credential-status', listener);
  },
  saveStreamingCredentials: (platform: StreamingPlatform, clientId: string, clientSecret: string) =>
    ipcRenderer.invoke('aura:save-streaming-credentials', platform, clientId, clientSecret),
  deleteStreamingCredentials: (platform: StreamingPlatform) =>
    ipcRenderer.invoke('aura:delete-streaming-credentials', platform),
  getStreamerWatchers: () => ipcRenderer.invoke('aura:get-streamer-watchers'),
  addStreamerWatcher: (watcher) => ipcRenderer.invoke('aura:add-streamer-watcher', watcher),
  removeStreamerWatcher: (platform, username) => ipcRenderer.invoke('aura:remove-streamer-watcher', platform, username),
  disconnectIntegration: (service: IntegrationService) => ipcRenderer.invoke('aura:disconnect-integration', service),
  testIntegration: (service: IntegrationService) => ipcRenderer.invoke('aura:test-integration', service),
};

contextBridge.exposeInMainWorld('aura', Object.freeze(api));

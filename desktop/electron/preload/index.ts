import { contextBridge, ipcRenderer } from 'electron';
import type { AuraDesktopApi, CommandSource, ConversationEvent, DesktopPreferences, DesktopState, IntegrationService, IntegrationStatuses, LocationEvent, LlmProvider, MediaControlAction, MediaState, PanelAnimation, StreamingCredentialStatus, StreamingPlatform, SystemMetrics, UpdateState, VoiceCallState, VoiceIdentityStatus, WeatherState, WindowAction } from '../shared';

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
  connectTickTick: (clientId: string, clientSecret: string) => ipcRenderer.invoke('aura:connect-ticktick', clientId, clientSecret),
  cancelTickTickOAuth: () => ipcRenderer.invoke('aura:cancel-ticktick-oauth'),
  connectGoogle: (service: 'gmail' | 'google_calendar', clientId: string, clientSecret: string) =>
    ipcRenderer.invoke('aura:connect-google', service, clientId, clientSecret),
  cancelGoogleOAuth: () => ipcRenderer.invoke('aura:cancel-google-oauth'),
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
};

contextBridge.exposeInMainWorld('aura', Object.freeze(api));

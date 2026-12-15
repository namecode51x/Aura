import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { TICKTICK_REDIRECT_URI } from '../../electron/shared';
import type { AiProvider, Alarm, AlarmDraft, ApiKeyStatus, DesktopPreferences, HydrationSnapshot, IntegrationCheck, IntegrationService, IntegrationStatuses, LlmProvider, MicrophoneDevice, StreamerPlatform, StreamerWatcher, StreamingCredentialStatus, StreamingPlatform, TickTickList, UpdateState, VoiceIdentityStatus } from '../../electron/shared';
import { useConversationStore } from './conversation-store';

type SettingsPage = 'configuracion' | 'personalizacion';

const voiceChoices: Record<DesktopPreferences['voiceEngine'], { id: string; label: string }[]> = {
  edge: [
    { id: 'es-ES-ElviraNeural', label: 'Elvira · España' },
    { id: 'es-ES-AlvaroNeural', label: 'Álvaro · España' },
    { id: 'es-MX-DaliaNeural', label: 'Dalia · México' },
    { id: 'es-MX-JorgeNeural', label: 'Jorge · México' },
  ],
  kokoro: [
    { id: 'ef_dora', label: 'Dora · femenina' },
    { id: 'em_alex', label: 'Alex · masculina' },
    { id: 'em_santa', label: 'Santa · masculina' },
  ],
  sapi: [{ id: 'default', label: 'Voz española predeterminada de Windows' }],
};

// Presets del color de acento: pinta HUD, nucleo y holograma completo.
const accentPresets: [string, string][] = [
  ['Cian clásico', '#54d9ff'],
  ['Violeta nebulosa', '#8f7cff'],
  ['Magenta aurora', '#ff6de0'],
  ['Aqua esmeralda', '#3ff0b8'],
  ['Ámbar solar', '#ffc861'],
  ['Coral eléctrico', '#ff5f7a'],
  ['Cielo hielo', '#9ad7ff'],
];

const defaultHydrationSnapshot: HydrationSnapshot = {
  enabled: false,
  wakeTime: '08:00',
  sleepTime: '22:00',
  promptsPerDay: 4,
  intervalMinutes: 180,
  days: [0, 1, 2, 3, 4, 5, 6],
  dailyGoalGlasses: 6,
  pausedUntil: 0,
  checkInsToday: 0,
  lastIntakeAt: null,
  nextPromptAt: null,
  historyWeek: [],
};

const weekDays = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];

function toLocalDateTimeInput(timestamp = Date.now() + 60 * 60 * 1000): string {
  const date = new Date(timestamp);
  date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
  return date.toISOString().slice(0, 16);
}

function formatAlarmDate(timestamp: number): string {
  return new Intl.DateTimeFormat('es', {
    weekday: 'short', hour: '2-digit', minute: '2-digit', day: 'numeric', month: 'short',
  }).format(new Date(timestamp * 1000));
}

function Toggle({
  checked,
  label,
  description,
  onChange,
  disabled = false,
}: {
  checked: boolean;
  label: string;
  description: string;
  onChange: (enabled: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className="settings-toggle">
      <span><b>{label}</b><small>{description}</small></span>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <i aria-hidden="true" />
    </label>
  );
}

function SettingField({ label, description, children }: {
  label: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <label className="settings-field">
      <span>{label}</span>
      {description && <small>{description}</small>}
      {children}
    </label>
  );
}

function IntegrationCheckRow({ label, checking, check, onTest }: {
  label: string;
  checking: boolean;
  check: IntegrationCheck | undefined;
  onTest: () => void;
}) {
  return (
    <div className="integration-check-row">
      <button
        className="settings-action"
        type="button"
        disabled={checking}
        aria-label={`Probar conexión con ${label}`}
        onClick={onTest}
      >
        {checking ? 'COMPROBANDO…' : 'PROBAR CONEXIÓN'}
      </button>
      {check && (
        <small
          className={`settings-key-status${check.ok ? '' : ' settings-check-error'}`}
          role="status"
        >
          {check.ok
            ? `${check.identity}${check.detail ? ` · ${check.detail}` : ''}`
            : `Error: ${check.detail || check.identity || 'no se pudo comprobar la conexión.'}`}
        </small>
      )}
    </div>
  );
}

function ExternalHelpLink({ url, children, onError }: {
  url: string;
  children: ReactNode;
  onError: (message: string) => void;
}) {
  return (
    <button
      type="button"
      className="settings-external-link"
      title={url}
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        void window.aura.openExternal(url).catch((reason: unknown) => {
          onError(reason instanceof Error ? reason.message : String(reason));
        });
      }}
    >
      {children} <span aria-hidden="true">↗</span>
    </button>
  );
}

export function SettingsView({
  page,
  preferences,
  launchAtLogin,
  microphoneMuted,
  onSave,
  onLaunchAtLogin,
  onMicrophoneMuted,
  updateState,
  onCheckUpdates,
  onInstallUpdate,
}: {
  page: SettingsPage;
  preferences: DesktopPreferences;
  launchAtLogin: boolean;
  microphoneMuted: boolean;
  onSave: (preferences: DesktopPreferences) => Promise<void>;
  onLaunchAtLogin: (enabled: boolean) => Promise<void>;
  onMicrophoneMuted: (muted: boolean) => Promise<void>;
  updateState: UpdateState;
  onCheckUpdates: () => Promise<UpdateState>;
  onInstallUpdate: () => Promise<void>;
}) {
  const microphoneLevel = useConversationStore((store) => store.microphoneLevel);
  const [draft, setDraft] = useState(preferences);
  const [apiKeyStatus, setApiKeyStatus] = useState<ApiKeyStatus>({ groq: false, openrouter: false });
  const [provider, setProvider] = useState<LlmProvider>('groq');
  const [apiKey, setApiKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [tickTickConnecting, setTickTickConnecting] = useState(false);
  const [googleConnecting, setGoogleConnecting] = useState<'gmail' | 'google_calendar' | null>(null);
  const [tickTickRedirectRegisteredFor, setTickTickRedirectRegisteredFor] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [microphoneDevices, setMicrophoneDevices] = useState<MicrophoneDevice[]>([]);
  const [loadingMicrophones, setLoadingMicrophones] = useState(false);
  const [integrationStatuses, setIntegrationStatuses] = useState<IntegrationStatuses>({
    notion: { connected: false, configured: false },
    ticktick: { connected: false, configured: false },
    gmail: { connected: false, configured: false },
    google_calendar: { connected: false, configured: false },
    microsoft_calendar: { connected: false, configured: false },
    github: { connected: false, configured: false },
  });
  const [integrationChecks, setIntegrationChecks] = useState<Partial<Record<IntegrationService, IntegrationCheck>>>({});
  const [checkingIntegrations, setCheckingIntegrations] = useState<Partial<Record<IntegrationService, boolean>>>({});
  const [streamingCredentialStatus, setStreamingCredentialStatus] = useState<StreamingCredentialStatus>({
    twitch: false,
    kick: false,
  });
  const [streamingCredentialFields, setStreamingCredentialFields] = useState<
    Record<StreamingPlatform, { clientId: string; clientSecret: string }>
  >({
    twitch: { clientId: '', clientSecret: '' },
    kick: { clientId: '', clientSecret: '' },
  });
  const [streamerWatchers, setStreamerWatchers] = useState<StreamerWatcher[]>([]);
  const [newStreamer, setNewStreamer] = useState<{ platform: StreamerPlatform; username: string; channelId: string }>({
    platform: 'twitch',
    username: '',
    channelId: '',
  });
  const [voiceIdentity, setVoiceIdentity] = useState<VoiceIdentityStatus>({
    state: 'not-enrolled',
    samplesCollected: 0,
    message: 'Aún no has registrado tu voz.',
    passwordConfigured: false,
  });
  const [auraPassword, setAuraPassword] = useState('');
  const [auraPasswordConfirmation, setAuraPasswordConfirmation] = useState('');
  const [notionToken, setNotionToken] = useState('');
  const [githubToken, setGithubToken] = useState('');
  const [tickTickClientId, setTickTickClientId] = useState('');
  const [tickTickClientSecret, setTickTickClientSecret] = useState('');
  const [tickTickLists, setTickTickLists] = useState<TickTickList[]>([]);
  const [tickTickSelected, setTickTickSelected] = useState('');
  const [tickTickListsError, setTickTickListsError] = useState('');
  const [tickTickSyncing, setTickTickSyncing] = useState(false);
  const [tickTickSyncState, setTickTickSyncState] = useState<{ lastSuccess: number | null; lastError: string } | null>(null);
  const [googleClientId, setGoogleClientId] = useState('');
  const [microsoftCalendarClientId, setMicrosoftCalendarClientId] = useState('');
  const [microsoftCalendarConnecting, setMicrosoftCalendarConnecting] = useState(false);
  const [hydration, setHydration] = useState(defaultHydrationSnapshot);
  const [hydrationDraft, setHydrationDraft] = useState(defaultHydrationSnapshot);
  const [hydrationBusy, setHydrationBusy] = useState(false);
  const [alarms, setAlarms] = useState<Alarm[]>([]);
  const [alarmBusy, setAlarmBusy] = useState(false);
  const [editingAlarmId, setEditingAlarmId] = useState<string | null>(null);
  const [alarmDraft, setAlarmDraft] = useState({
    name: '', dueAt: toLocalDateTimeInput(), days: [] as number[],
    tone: 'local' as AlarmDraft['tone'], snoozeMinutes: 5,
  });
  const dirtyFields = useRef(new Set<keyof DesktopPreferences>());
  const connectedServicesKey = (Object.keys(integrationStatuses) as IntegrationService[])
    .filter((service) => integrationStatuses[service].connected)
    .sort()
    .join(',');

  const applyMicrophoneDevices = (devices: MicrophoneDevice[]) => {
    setMicrophoneDevices(devices);
    setDraft((current) => {
      if (current.microphoneDevice.startsWith('@index:')) return current;
      const matches = devices.filter((device) => device.name === current.microphoneDevice);
      if (!matches[0]) return current;
      dirtyFields.current.add('microphoneDevice');
      return { ...current, microphoneDevice: `@index:${matches[0].index}` };
    });
  };

  useEffect(() => {
    setDraft((current) => {
      const next = { ...preferences };
      for (const key of dirtyFields.current) {
        Object.assign(next, { [key]: current[key] });
      }
      return next;
    });
  }, [preferences]);
  useEffect(() => {
    let active = true;
    void window.aura.getHydrationSnapshot().then((snapshot) => {
      if (!active) return;
      setHydration(snapshot);
      setHydrationDraft(snapshot);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let active = true;
    void window.aura.getAlarms().then((items) => {
      if (active) setAlarms(items);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let active = true;
    void window.aura.getApiKeyStatus().then((status) => {
      if (active) setApiKeyStatus(status);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let active = true;
    const unsubscribe = window.aura.onIntegrationStatus((statuses) => {
      if (active) setIntegrationStatuses(statuses);
    });
    void window.aura.getIntegrationStatuses().then((statuses) => {
      if (active) setIntegrationStatuses(statuses);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => {
      active = false;
      if (typeof unsubscribe === 'function') unsubscribe();
    };
  }, []);
  useEffect(() => {
    for (const service of connectedServicesKey.split(',').filter(Boolean) as IntegrationService[]) {
      if (!integrationChecks[service] && !checkingIntegrations[service]) {
        void testIntegration(service);
      }
    }
    // Solo se ejecuta cuando cambia la lista de integraciones conectadas.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connectedServicesKey]);
  useEffect(() => {
    if (!integrationStatuses.ticktick.connected) {
      setTickTickLists([]);
      setTickTickSelected('');
      setTickTickListsError('');
      setTickTickSyncState(null);
      return;
    }
    let active = true;
    void window.aura.getTickTickLists().then((snapshot) => {
      if (!active) return;
      setTickTickLists(snapshot.tickTickLists ?? []);
      setTickTickSelected(snapshot.tickTickSelected ?? '');
      setTickTickListsError(snapshot.tickTickListsError ?? '');
      setTickTickSyncState(snapshot.sync);
    }).catch((reason: unknown) => {
      if (active) setTickTickListsError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => { active = false; };
  }, [integrationStatuses.ticktick.connected]);
  useEffect(() => {
    let active = true;
    const unsubscribe = window.aura.onStreamingCredentialStatus((status) => {
      if (active) setStreamingCredentialStatus(status);
    });
    void window.aura.getStreamingCredentialStatus().then((status) => {
      if (active) setStreamingCredentialStatus(status);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => {
      active = false;
      if (typeof unsubscribe === 'function') unsubscribe();
    };
  }, []);
  useEffect(() => {
    let active = true;
    const unsubscribe = window.aura.onVoiceIdentityStatus((status) => {
      if (active) setVoiceIdentity(status);
    });
    void window.aura.getVoiceIdentityStatus().then((status) => {
      if (active) setVoiceIdentity(status);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => {
      active = false;
      if (typeof unsubscribe === 'function') unsubscribe();
    };
  }, []);
  useEffect(() => {
    let active = true;
    void window.aura.getStreamerWatchers().then((watchers) => {
      if (active) setStreamerWatchers(watchers);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    let active = true;
    setLoadingMicrophones(true);
    void window.aura.getMicrophoneDevices().then((devices) => {
      if (active) applyMicrophoneDevices(devices);
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => {
      if (active) setLoadingMicrophones(false);
    });
    return () => { active = false; };
  }, []);

  const setField = <K extends keyof DesktopPreferences>(key: K, value: DesktopPreferences[K]) => {
    dirtyFields.current.add(key);
    setDraft((current) => ({ ...current, [key]: value }));
  };

  async function configureHydration(
    changes: Pick<HydrationSnapshot, 'enabled' | 'wakeTime' | 'sleepTime' | 'promptsPerDay' | 'intervalMinutes' | 'days' | 'dailyGoalGlasses'>,
  ) {
    setHydrationBusy(true);
    setError('');
    setNotice('');
    try {
      const snapshot = await window.aura.configureHydration(changes);
      setHydration(snapshot);
      setHydrationDraft(snapshot);
      setNotice(snapshot.enabled
        ? 'Se guardó tu horario de recordatorios de hidratación.'
        : 'Los recordatorios de hidratación están pausados.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setHydrationBusy(false);
    }
  }

  async function recordHydrationIntake() {
    setHydrationBusy(true);
    setError('');
    setNotice('');
    try {
      const snapshot = await window.aura.recordHydrationIntake();
      setHydration(snapshot);
      setHydrationDraft(snapshot);
      setNotice('Vaso registrado. El contador solo cambia cuando tú lo confirmas.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setHydrationBusy(false);
    }
  }

  async function pauseHydration() {
    setHydrationBusy(true);
    setError('');
    setNotice('');
    try {
      const snapshot = await window.aura.pauseHydration();
      setHydration(snapshot);
      setHydrationDraft(snapshot);
      setNotice('Pausé los avisos de agua durante dos horas.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setHydrationBusy(false);
    }
  }

  function resetAlarmDraft() {
    setEditingAlarmId(null);
    setAlarmDraft({ name: '', dueAt: toLocalDateTimeInput(), days: [], tone: 'local', snoozeMinutes: 5 });
  }

  async function saveAlarm() {
    const dueAt = new Date(alarmDraft.dueAt).getTime() / 1000;
    if (!Number.isFinite(dueAt) || dueAt <= Date.now() / 1000) {
      setError('Elige una fecha y hora futura para la alarma.');
      return;
    }
    setAlarmBusy(true);
    setError('');
    setNotice('');
    const wasFirstAlarm = alarms.length === 0 && !editingAlarmId;
    try {
      const draft: AlarmDraft = {
        name: alarmDraft.name.trim() || 'Alarma',
        dueAt,
        days: alarmDraft.days,
        tone: alarmDraft.tone,
        snoozeMinutes: alarmDraft.snoozeMinutes,
      };
      const next = editingAlarmId
        ? await window.aura.updateAlarm(editingAlarmId, draft)
        : await window.aura.createAlarm(draft);
      setAlarms(next);
      resetAlarmDraft();
      setNotice(wasFirstAlarm
        ? 'Alarma guardada. Para que suene, el PC debe permanecer encendido y Aura abierta.'
        : 'Alarma guardada.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setAlarmBusy(false);
    }
  }

  async function performAlarmAction(action: () => Promise<Alarm[]>, success: string) {
    setAlarmBusy(true);
    setError('');
    setNotice('');
    try {
      setAlarms(await action());
      setNotice(success);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setAlarmBusy(false);
    }
  }

  function editAlarm(alarm: Alarm) {
    setEditingAlarmId(alarm.id);
    setAlarmDraft({
      name: alarm.name,
      dueAt: toLocalDateTimeInput(alarm.nextFireAt * 1000),
      days: alarm.days,
      tone: alarm.tone === 'spotify' ? 'local' : alarm.tone,
      snoozeMinutes: alarm.snoozeMinutes,
    });
  }

  async function savePreferences() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await onSave(draft);
      dirtyFields.current.clear();
      setDraft(draft);
      setNotice('Ajustes guardados y aplicados.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function applyAnimationStyle(style: DesktopPreferences['animationStyle']) {
    if (style === preferences.animationStyle || busy) return;
    setField('animationStyle', style);
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await onSave({ ...preferences, animationStyle: style });
      dirtyFields.current.delete('animationStyle');
      setNotice('Animación aplicada y guardada.');
    } catch (reason) {
      dirtyFields.current.delete('animationStyle');
      setDraft((current) => ({
        ...current,
        animationStyle: preferences.animationStyle,
      }));
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function addStreamer() {
    const username = newStreamer.username.trim();
    if (!username) {
      setError('Escribe el nombre de usuario o canal del streamer.');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const next = await window.aura.addStreamerWatcher({
        platform: newStreamer.platform,
        username,
        channelId: newStreamer.channelId.trim() || undefined,
      });
      setStreamerWatchers(next);
      setNewStreamer({ platform: newStreamer.platform, username: '', channelId: '' });
      setNotice(`Streamer ${username} añadido a la vigilancia.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function removeStreamer(platform: StreamerPlatform, username: string) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const next = await window.aura.removeStreamerWatcher(platform, username);
      setStreamerWatchers(next);
      setNotice(`Streamer ${username} quitado de la vigilancia.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function testVoice() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await onSave(draft);
      await window.aura.testVoice();
      setNotice('Prueba enviada. Aura debería hablar y mostrar el overlay si está activado.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function saveApiKey() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.setApiKey(provider, apiKey);
      setApiKeyStatus(status);
      setApiKey('');
      setNotice('Clave cifrada y guardada de forma segura.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function removeApiKey() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      setApiKeyStatus(await window.aura.deleteApiKey(provider));
      setNotice('Clave eliminada del almacenamiento seguro.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function connectNotion() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.connectNotion(notionToken);
      setIntegrationStatuses((current) => ({ ...current, notion: status }));
      setNotionToken('');
      setNotice(status.configured
        ? 'Notion conectado. El token quedó guardado en el Administrador de credenciales de Windows.'
        : 'Notion autorizó el token, pero falta elegir una base o compartir páginas; revisa el chat de Aura.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function connectGitHub() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.connectGitHub(githubToken);
      setIntegrationStatuses((current) => ({ ...current, github: status }));
      setGithubToken('');
      setNotice(status.connected
        ? 'GitHub conectado. El token quedó guardado en el Administrador de credenciales de Windows.'
        : 'GitHub no completó la conexión; revisa el token e inténtalo otra vez.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function connectTickTick() {
    if (tickTickRedirectRegisteredFor !== tickTickClientId.trim()) {
      setError(`Primero registra y guarda ${TICKTICK_REDIRECT_URI} en la configuración de esta app de TickTick.`);
      return;
    }
    setBusy(true);
    setTickTickConnecting(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.connectTickTick(tickTickClientId, tickTickClientSecret);
      setIntegrationStatuses((current) => ({ ...current, ticktick: status }));
      setTickTickClientSecret('');
      setNotice('TickTick conectado. Aura sincroniza la Bandeja y todas tus listas de tareas.');
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      if (/redirect_uri|redirect uri|redirect-uri/i.test(message)) {
        setError(`TickTick rechazó el retorno OAuth. Registra y guarda exactamente ${TICKTICK_REDIRECT_URI} en la configuración de esa misma app de desarrollador; luego vuelve a conectar.`);
      } else if (/autorización de ticktick se canceló/i.test(message)) {
        setError(`Autorización cancelada. Si TickTick mostró “At least one redirect_uri must be registered with the client”, registra y guarda ${TICKTICK_REDIRECT_URI} en la app de desarrollador antes de reintentar.`);
      } else {
        setError(message);
      }
    } finally {
      setTickTickConnecting(false);
      setBusy(false);
    }
  }

  async function selectTickTickList(listId: string) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const snapshot = await window.aura.selectTickTickList(listId);
      setTickTickSelected(snapshot.tickTickSelected ?? '');
      setTickTickLists(snapshot.tickTickLists ?? []);
      setTickTickSyncState(snapshot.sync);
      setNotice(listId
        ? 'TickTick sincronizará solo esa lista.'
        : 'TickTick sincronizará la Bandeja y todas tus listas.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function syncTickTickNow() {
    setTickTickSyncing(true);
    setError('');
    setNotice('');
    try {
      const snapshot = await window.aura.syncIntegrationTasks();
      setTickTickSyncState(snapshot.sync);
      const total = snapshot.tasks.filter((task) => task.sources.includes('ticktick')).length;
      if (snapshot.sync.lastError) {
        setNotice(snapshot.sync.lastError);
      } else {
        setNotice(`TickTick sincronizado: ${total} tarea(s) en Aura.`);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setTickTickSyncing(false);
    }
  }

  async function connectGoogle(service: 'gmail' | 'google_calendar') {
    setBusy(true);
    setGoogleConnecting(service);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.connectGoogle(
        service, googleClientId, '');
      setIntegrationStatuses((current) => ({ ...current, [service]: status }));
      setNotice(`${service === 'gmail' ? 'Gmail' : 'Google Calendar'} conectado en modo de solo lectura. Los datos personales se procesan localmente y no se envían al modelo de nube.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setGoogleConnecting(null);
      setBusy(false);
    }
  }

  async function cancelGoogleConnection() {
    try {
      await window.aura.cancelGoogleOAuth();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  async function connectMicrosoftCalendar() {
    setBusy(true);
    setMicrosoftCalendarConnecting(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.connectMicrosoftCalendar(
        microsoftCalendarClientId);
      setIntegrationStatuses((current) => ({
        ...current, microsoft_calendar: status,
      }));
      setNotice(
        'Microsoft Calendar conectado. Aura comprobará cambios cada 5 minutos desde este equipo.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setMicrosoftCalendarConnecting(false);
      setBusy(false);
    }
  }

  async function cancelMicrosoftCalendarConnection() {
    try {
      await window.aura.cancelMicrosoftOAuth();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  async function copyTickTickRedirectUri() {
    setError('');
    setNotice('');
    try {
      await navigator.clipboard.writeText(TICKTICK_REDIRECT_URI);
      setNotice('URI de retorno copiada. Pégala y guarda los cambios en developer.ticktick.com.');
    } catch (reason) {
      setError(reason instanceof Error
        ? `No pude copiar el URI. Cópialo manualmente: ${TICKTICK_REDIRECT_URI}`
        : String(reason));
    }
  }

  async function saveStreamingCredentials(platform: StreamingPlatform) {
    const fields = streamingCredentialFields[platform];
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.saveStreamingCredentials(
        platform, fields.clientId, fields.clientSecret);
      setStreamingCredentialStatus(status);
      setStreamingCredentialFields((current) => ({
        ...current,
        [platform]: { clientId: '', clientSecret: '' },
      }));
      setNotice(`Credenciales de ${platform === 'twitch' ? 'Twitch' : 'Kick'} guardadas en el Administrador de credenciales de Windows.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function deleteStreamingCredentials(platform: StreamingPlatform) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.deleteStreamingCredentials(platform);
      setStreamingCredentialStatus(status);
      setNotice(`Credenciales de ${platform === 'twitch' ? 'Twitch' : 'Kick'} eliminadas.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function cancelTickTickConnection() {
    try {
      await window.aura.cancelTickTickOAuth();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  async function disconnectIntegration(service: IntegrationService) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const status = await window.aura.disconnectIntegration(service);
      setIntegrationStatuses((current) => ({ ...current, [service]: status }));
      setIntegrationChecks((current) => {
        const next = { ...current };
        delete next[service];
        return next;
      });
      const label = service === 'notion' ? 'Notion'
        : service === 'ticktick' ? 'TickTick'
          : service === 'github' ? 'GitHub'
            : service === 'microsoft_calendar' ? 'Microsoft Calendar'
              : service === 'gmail' ? 'Gmail' : 'Google Calendar';
      setNotice(`${label} desconectado y credenciales eliminadas.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function testIntegration(service: IntegrationService) {
    setCheckingIntegrations((current) => ({ ...current, [service]: true }));
    try {
      const result = await window.aura.testIntegration(service);
      setIntegrationChecks((current) => ({ ...current, [service]: result }));
    } catch (reason) {
      setIntegrationChecks((current) => ({
        ...current,
        [service]: {
          ok: false,
          identity: '',
          detail: reason instanceof Error ? reason.message : String(reason),
        },
      }));
    } finally {
      setCheckingIntegrations((current) => ({ ...current, [service]: false }));
    }
  }

  async function startVoiceEnrollment() {
    setError('');
    setNotice('');
    try {
      await window.aura.startVoiceEnrollment();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  async function configureAuraPassword() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (auraPassword !== auraPasswordConfirmation) {
        throw new Error('Las contraseñas no coinciden.');
      }
      await window.aura.setAuraPassword(auraPassword);
      setVoiceIdentity(await window.aura.getVoiceIdentityStatus());
      setAuraPassword('');
      setAuraPasswordConfirmation('');
      setNotice('Contraseña propia de Aura configurada y cifrada en este equipo.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function deleteVoiceIdentity() {
    if (!window.confirm('¿Eliminar el perfil de voz y la contraseña de Aura de este equipo? Tendrás que configurarlos de nuevo.')) return;
    setError('');
    setNotice('');
    try {
      await window.aura.deleteVoiceIdentity();
      setVoiceIdentity(await window.aura.getVoiceIdentityStatus());
      setNotice('El perfil de voz y la contraseña de Aura se eliminaron de este equipo.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  const voiceOptions = voiceChoices[draft.voiceEngine];
  const currentVoice = voiceOptions.some((voice) => voice.id === draft.voiceId)
    ? draft.voiceId
    : voiceOptions[0].id;
  const updateBusy = updateState.status === 'checking' || updateState.status === 'downloading';
  const updateMessage = {
    idle: updateState.message ?? 'Aura usa instalaciones manuales.',
    checking: 'Buscando una versión nueva de Aura…',
    current: `Aura está actualizada · versión ${updateState.currentVersion}`,
    available: `Nueva versión ${updateState.availableVersion ?? ''} encontrada. Preparando descarga…`,
    downloading: `Descargando versión ${updateState.availableVersion ?? ''} · ${updateState.percent ?? 0} %`,
    downloaded: `Versión ${updateState.availableVersion ?? ''} lista. Reinicia Aura para completar la actualización.`,
    error: `No se pudo actualizar Aura: ${updateState.message ?? 'error desconocido'}`,
    unsupported: updateState.message ?? 'Las actualizaciones se habilitan en la aplicación instalada.',
  }[updateState.status];

  return (
    <div className="settings-layout">
      {page === 'configuracion' ? (
        <>
          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>INICIO Y PRIVACIDAD</span><i>LOCAL</i></header>
            <Toggle
              checked={launchAtLogin}
              label="Iniciar con Windows"
              description="Aura permanece en la bandeja al iniciar sesión."
              onChange={(enabled) => void onLaunchAtLogin(enabled).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)))}
            />
            <Toggle
              checked={microphoneMuted}
              label="Micrófono"
              description={microphoneMuted ? 'La escucha de activación está detenida.' : 'La palabra de activación se procesa localmente.'}
              onChange={(muted) => void onMicrophoneMuted(muted).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)))}
            />
            <Toggle
              checked={draft.closeToTray}
              label="Cerrar a la bandeja"
              description="Al desactivarlo, el botón de cerrar sale completamente de Aura."
              onChange={(value) => setField('closeToTray', value)}
            />
            <SettingField label="Atajo de la barra rápida" description="Atajo global para abrir o cerrar la barra de comandos.">
              <select value={draft.wakeHotkey} onChange={(event) => setField('wakeHotkey', event.target.value)}>
                <option value="CommandOrControl+Alt+J">Ctrl + Alt + J</option>
                <option value="CommandOrControl+Alt+K">Ctrl + Alt + K</option>
                <option value="CommandOrControl+Shift+Space">Ctrl + Shift + Espacio</option>
              </select>
            </SettingField>
            <SettingField label="Posición del widget de música" description="Puedes arrastrarlo para ajustar su ubicación exacta.">
              <select
                value={draft.mediaWidgetPlacement}
                onChange={(event) => setField('mediaWidgetPlacement', event.target.value as DesktopPreferences['mediaWidgetPlacement'])}
              >
                <option value="taskbar">Junto a la barra de tareas</option>
                <option value="desktop">Escritorio · esquina superior derecha</option>
              </select>
            </SettingField>
            <SettingField
              label="Quién avisa los recordatorios"
              description="Al cambiar esta opción, Aura sincronizará la preferencia con TickTick. El valor inicial conserva el comportamiento actual."
            >
              <select
                value={draft.reminderNotifier}
                disabled={busy}
                onChange={(event) => setField(
                  'reminderNotifier',
                  event.target.value as DesktopPreferences['reminderNotifier'],
                )}
              >
                <option value="existing">Conservar comportamiento actual</option>
                <option value="aura">Aura · aviso local</option>
                <option value="ticktick">TickTick · aviso remoto</option>
              </select>
            </SettingField>
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>MÓDULOS</span><i>ACTIVACIÓN</i></header>
            <Toggle
              checked={draft.modules.map}
              label="Mapa y ubicación"
              description="Usa el proveedor de ubicación de Windows."
              onChange={(map) => setField('modules', { ...draft.modules, map })}
            />
            <Toggle
              checked={draft.modules.weather}
              label="Clima"
              description="Consulta Open-Meteo al abrir el módulo."
              onChange={(weather) => setField('modules', { ...draft.modules, weather })}
            />
            <Toggle
              checked={draft.modules.system}
              label="Telemetría del sistema"
              description="CPU, memoria, almacenamiento, batería y red."
              onChange={(system) => setField('modules', { ...draft.modules, system })}
            />
          </section>

          <section className="settings-card hud-panel alarm-water-card">
            <header className="panel-heading"><span>ALARMAS Y AGUA</span><i>{alarms.length} ALARMA(S)</i></header>
            <p className="update-message">Las alarmas locales necesitan el PC encendido y Aura abierta. No se activan temporizadores de despertar de Windows.</p>
            <div className="alarm-water-columns">
              <div className="alarm-column">
                <h3>{editingAlarmId ? 'EDITAR ALARMA' : 'NUEVA ALARMA'}</h3>
                <div className="settings-fields-grid">
                  <SettingField label="Nombre">
                    <input maxLength={120} value={alarmDraft.name} placeholder="Por ejemplo, reunión" disabled={alarmBusy}
                      onChange={(event) => setAlarmDraft((current) => ({ ...current, name: event.target.value }))} />
                  </SettingField>
                  <SettingField label="Fecha y hora local">
                    <input type="datetime-local" value={alarmDraft.dueAt} disabled={alarmBusy}
                      onChange={(event) => setAlarmDraft((current) => ({ ...current, dueAt: event.target.value }))} />
                  </SettingField>
                  <SettingField label="Tono">
                    <select value={alarmDraft.tone} disabled={alarmBusy}
                      onChange={(event) => setAlarmDraft((current) => ({ ...current, tone: event.target.value as AlarmDraft['tone'] }))}>
                      <option value="local">Local</option><option value="gentle">Suave</option><option value="bright">Brillante</option>
                    </select>
                  </SettingField>
                  <SettingField label="Posponer">
                    <select value={alarmDraft.snoozeMinutes} disabled={alarmBusy}
                      onChange={(event) => setAlarmDraft((current) => ({ ...current, snoozeMinutes: Number(event.target.value) }))}>
                      {[5, 10, 15].map((minutes) => <option key={minutes} value={minutes}>{minutes} minutos</option>)}
                    </select>
                  </SettingField>
                </div>
                <fieldset className="weekday-picker">
                  <legend>Repetir (sin días seleccionados = una vez)</legend>
                  {weekDays.map((day, index) => (
                    <label key={day}><input type="checkbox" checked={alarmDraft.days.includes(index)} disabled={alarmBusy}
                      onChange={(event) => setAlarmDraft((current) => ({
                        ...current,
                        days: event.target.checked
                          ? [...current.days, index].sort((a, b) => a - b)
                          : current.days.filter((value) => value !== index),
                      }))} />{day}</label>
                  ))}
                </fieldset>
                <div className="alarm-form-actions">
                  <button className="settings-action" type="button" disabled={alarmBusy} onClick={() => void saveAlarm()}>
                    {alarmBusy ? 'GUARDANDO…' : editingAlarmId ? 'GUARDAR CAMBIOS' : 'CREAR ALARMA'}
                  </button>
                  {editingAlarmId && <button className="settings-action secondary" type="button" disabled={alarmBusy} onClick={resetAlarmDraft}>CANCELAR EDICIÓN</button>}
                </div>
                <small>Si el sonido no se oye, revisa el volumen y la salida de audio de Windows. Aura no modifica el volumen del sistema ni confirma que Spotify esté reproduciendo.</small>
                <h3 className="alarm-list-heading">ALARMAS GUARDADAS</h3>
                {alarms.length === 0 ? <p className="update-message">Todavía no hay alarmas guardadas.</p> : (
                  <div className="alarm-list">
                    {alarms.map((alarm) => (
                      <article className="alarm-row" key={alarm.id}>
                        <div className="alarm-row-main">
                          <b>{alarm.name}</b>
                          <span>{alarm.days.length ? alarm.days.map((day) => weekDays[day]).join(', ') : formatAlarmDate(alarm.nextFireAt)}</span>
                          <small>{alarm.localTime} · {alarm.tone === 'bright' ? 'Brillante' : alarm.tone === 'gentle' ? 'Suave' : 'Local'} · posponer {alarm.snoozeMinutes} min · {alarm.lastState === 'missed' ? 'perdida' : alarm.ringing ? 'sonando' : alarm.enabled ? 'activa' : 'desactivada'}</small>
                        </div>
                        <div className="alarm-row-actions">
                          {alarm.ringing && <>
                            <button type="button" disabled={alarmBusy} onClick={() => void performAlarmAction(() => window.aura.stopAlarm(alarm.id), 'Alarma apagada.')}>APAGAR</button>
                            <button type="button" disabled={alarmBusy} onClick={() => void performAlarmAction(() => window.aura.snoozeAlarm(alarm.id), 'Alarma pospuesta.')}>POSPONER</button>
                          </>}
                          <button type="button" disabled={alarmBusy} onClick={() => void performAlarmAction(() => window.aura.setAlarmEnabled(alarm.id, !alarm.enabled), alarm.enabled ? 'Alarma desactivada.' : 'Alarma activada.')}>{alarm.enabled ? 'DESACTIVAR' : 'ACTIVAR'}</button>
                          <button type="button" disabled={alarmBusy} onClick={() => editAlarm(alarm)}>EDITAR</button>
                          <button type="button" disabled={alarmBusy} onClick={() => void performAlarmAction(() => window.aura.deleteAlarm(alarm.id), 'Alarma borrada.')}>BORRAR</button>
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </div>

              <div className="hydration-column">
                <h3>RECORDATORIOS AMABLES</h3>
                <Toggle checked={hydrationDraft.enabled} label="Activar hidratación" description="Apagado por defecto; solo avisa cuando usas el PC." disabled={hydrationBusy}
                  onChange={(enabled) => void configureHydration({ ...hydrationDraft, enabled })} />
                <div className="settings-fields-grid">
                  <SettingField label="Desde"><input type="time" value={hydrationDraft.wakeTime} disabled={hydrationBusy}
                    onChange={(event) => setHydrationDraft((current) => ({ ...current, wakeTime: event.target.value }))} /></SettingField>
                  <SettingField label="Hasta"><input type="time" value={hydrationDraft.sleepTime} disabled={hydrationBusy}
                    onChange={(event) => setHydrationDraft((current) => ({ ...current, sleepTime: event.target.value }))} /></SettingField>
                  <SettingField label="Intervalo"><select value={hydrationDraft.intervalMinutes} disabled={hydrationBusy}
                    onChange={(event) => setHydrationDraft((current) => ({ ...current, intervalMinutes: Number(event.target.value) }))}>
                    {[30, 60, 90, 120, 180, 240, 300, 360].map((minutes) => <option key={minutes} value={minutes}>{minutes} min</option>)}
                  </select></SettingField>
                  <SettingField label="Meta elegida (vasos/día)"><input type="number" min={1} max={30} value={hydrationDraft.dailyGoalGlasses} disabled={hydrationBusy}
                    onChange={(event) => setHydrationDraft((current) => ({ ...current, dailyGoalGlasses: Number(event.target.value) }))} /></SettingField>
                </div>
                <fieldset className="weekday-picker">
                  <legend>Días de avisos</legend>
                  {weekDays.map((day, index) => <label key={day}><input type="checkbox" checked={hydrationDraft.days.includes(index)} disabled={hydrationBusy}
                    onChange={(event) => setHydrationDraft((current) => ({ ...current, days: event.target.checked
                      ? [...current.days, index].sort((a, b) => a - b) : current.days.filter((value) => value !== index) }))} />{day}</label>)}
                </fieldset>
                <div className="alarm-form-actions">
                  <button className="settings-action" type="button" disabled={hydrationBusy} onClick={() => void configureHydration(hydrationDraft)}>{hydrationBusy ? 'GUARDANDO…' : 'GUARDAR AGUA'}</button>
                  <button className="settings-action secondary" type="button" disabled={hydrationBusy} onClick={() => void pauseHydration()}>PAUSAR 2 HORAS</button>
                  <button className="settings-action secondary" type="button" disabled={hydrationBusy} onClick={() => void recordHydrationIntake()}>REGISTRAR 1 VASO</button>
                </div>
                <p className="update-message">{hydration.checkInsToday} de {hydration.dailyGoalGlasses} vasos registrados hoy.{hydration.pausedUntil > Date.now() / 1000 ? ' Avisos pausados temporalmente.' : ''}</p>
                <div className="hydration-history" aria-label="Historial semanal de vasos registrados">
                  {hydration.historyWeek.map((day) => <div key={day.localDate} title={`${day.localDate}: ${day.count} vasos`}>
                    <span>{new Intl.DateTimeFormat('es', { weekday: 'short' }).format(new Date(`${day.localDate}T12:00:00`))}</span>
                    <i><b style={{ height: `${Math.min(100, day.count / Math.max(1, hydration.dailyGoalGlasses) * 100)}%` }} /></i>
                    <small>{day.count}</small>
                  </div>)}
                </div>
                <small>Solo se registra un vaso cuando lo confirmas. Los avisos fuera del horario, durante inactividad o tras una pausa no se acumulan. La meta es personal y no constituye consejo médico.</small>
              </div>
            </div>
          </section>

          <section className="settings-card hud-panel update-card" aria-live="polite">
            <header className="panel-heading"><span>ACTUALIZACIONES DE AURA</span><i>SEGURO</i></header>
            <p className={`update-message update-message--${updateState.status}`}>{updateMessage}</p>
            {updateState.status === 'downloading' && (
              <progress className="update-progress" max={100} value={updateState.percent ?? 0}>
                {updateState.percent ?? 0}%
              </progress>
            )}
            {updateState.status === 'downloaded' ? (
              <button className="settings-action" type="button" onClick={() => {
                void onInstallUpdate().catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)));
              }}>
                REINICIAR Y ACTUALIZAR
              </button>
            ) : (
              <button
                className="settings-action"
                type="button"
                disabled={updateBusy || updateState.status === 'unsupported'}
                onClick={() => {
                  void onCheckUpdates().catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)));
                }}
              >
                {updateState.status === 'unsupported' ? 'INSTALACIÓN MANUAL' : updateBusy ? 'BUSCANDO…' : 'BUSCAR ACTUALIZACIONES'}
              </button>
            )}
          </section>
        </>
      ) : (
        <>
          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>PERSONALIDAD</span><i>EN VIVO</i></header>
            <div className="settings-fields-grid">
              <SettingField label="Palabra de activación" description="Vosk busca esta frase al comienzo de lo que dices.">
                <input value={draft.wakeWord} maxLength={24} onChange={(event) => setField('wakeWord', event.target.value)} />
              </SettingField>
              <SettingField label="Tono">
                <select value={draft.personality} onChange={(event) => setField('personality', event.target.value as DesktopPreferences['personality'])}>
                  <option value="casual">Casual y cercano</option>
                  <option value="formal">Formal y respetuoso</option>
                  <option value="playful">Amistoso y juguetón</option>
                </select>
              </SettingField>
              <SettingField label="Color de acento">
                <span className="settings-color-control">
                  <input type="color" value={draft.accentColor} onChange={(event) => setField('accentColor', event.target.value)} />
                  <code>{draft.accentColor.toUpperCase()}</code>
                </span>
                <span className="settings-presets" role="group" aria-label="Colores de acento preestablecidos">
                  {accentPresets.map(([name, hex]) => (
                    <button
                      key={hex}
                      type="button"
                      className={`settings-swatch${draft.accentColor.toLowerCase() === hex.toLowerCase() ? ' settings-swatch--active' : ''}`}
                      style={{ background: hex, boxShadow: `0 0 9px ${hex}66` }}
                      title={name}
                      aria-label={`Acento ${name}`}
                      onClick={() => setField('accentColor', hex)}
                    />
                  ))}
                </span>
              </SettingField>
            </div>
            <SettingField label="Prompt del sistema" description="Instrucciones adicionales para el cerebro local. Máximo 4000 caracteres.">
              <textarea rows={5} maxLength={4000} value={draft.systemPrompt} onChange={(event) => setField('systemPrompt', event.target.value)} placeholder="Conserva el comportamiento base de Aura y añade tus instrucciones…" />
            </SettingField>
            <div className="settings-counter">{draft.systemPrompt.length} / 4000</div>
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>VOZ Y RENDIMIENTO</span><i>AUDIO</i></header>
            <div className="settings-fields-grid">
              <SettingField label="Motor de voz">
                <select
                  value={draft.voiceEngine}
                  onChange={(event) => {
                    const voiceEngine = event.target.value as DesktopPreferences['voiceEngine'];
                    dirtyFields.current.add('voiceEngine');
                    dirtyFields.current.add('voiceId');
                    setDraft((current) => ({ ...current, voiceEngine, voiceId: voiceChoices[voiceEngine][0].id }));
                  }}
                >
                  <option value="edge">Edge neural</option>
                  <option value="kokoro">Kokoro local</option>
                  <option value="sapi">Voz de Windows (SAPI)</option>
                </select>
              </SettingField>
              <SettingField label="Voz">
                <select value={currentVoice} onChange={(event) => setField('voiceId', event.target.value)}>
                  {voiceOptions.map((voice) => <option key={voice.id} value={voice.id}>{voice.label}</option>)}
                </select>
              </SettingField>
              <SettingField label="Idioma de transcripción" description="El detector local incluido está optimizado para español.">
                <select value={draft.speechLanguage} onChange={(event) => setField('speechLanguage', event.target.value as DesktopPreferences['speechLanguage'])}>
                  <option value="es">Español</option>
                  <option value="en">English</option>
                  <option value="auto">Automático</option>
                </select>
              </SettingField>
              <SettingField label={`Velocidad · ${draft.speechRate.toFixed(1)}×`}>
                <input type="range" min="0.5" max="2" step="0.1" value={draft.speechRate} onChange={(event) => setField('speechRate', Number(event.target.value))} />
              </SettingField>
              <SettingField label={`Volumen · ${Math.round(draft.speechVolume * 100)} %`}>
                <input type="range" min="0" max="1" step="0.05" value={draft.speechVolume} onChange={(event) => setField('speechVolume', Number(event.target.value))} />
              </SettingField>
              <SettingField label="Modo de entrada de voz" description="Palabra de activación: Aura escucha «Aura» localmente. Push-to-talk: pulsa Ctrl+Alt+K para encender o apagar el micrófono. Se aplica al guardar.">
                <select
                  value={draft.voiceInputMode}
                  onChange={(event) => setField('voiceInputMode', event.target.value as DesktopPreferences['voiceInputMode'])}
                >
                  <option value="wake_word">Palabra de activación («Aura»)</option>
                  <option value="push_to_talk">Push-to-talk (Ctrl+Alt+K)</option>
                </select>
              </SettingField>
              <SettingField label="Micrófono" description="Elige el dispositivo real de entrada. Automático usa el mejor micrófono disponible.">
                <select value={draft.microphoneDevice} onChange={(event) => setField('microphoneDevice', event.target.value)}>
                  <option value="">Automático · recomendado</option>
                  {draft.microphoneDevice && !microphoneDevices.some((device) => `@index:${device.index}` === draft.microphoneDevice) && (
                    <option value={draft.microphoneDevice}>No encontrado · {draft.microphoneDevice}</option>
                  )}
                  {microphoneDevices.map((device) => (
                    <option key={device.index} value={`@index:${device.index}`}>
                      {device.name}{device.default ? ' · predeterminado' : ''} · #{device.index}
                    </option>
                  ))}
                </select>
                <div className="microphone-test">
                  <span className="microphone-meter" role="meter" aria-label="Nivel de entrada del micrófono" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(microphoneLevel * 100)}>
                    <i style={{ transform: `scaleX(${Math.max(0, Math.min(1, microphoneLevel))})` }} />
                  </span>
                  <small>{microphoneMuted
                    ? 'Micrófono silenciado'
                    : microphoneDevices.length === 0
                      ? 'No se detectaron micrófonos de entrada'
                      : microphoneLevel > 0.015
                        ? 'Entrada de audio detectada'
                        : 'Habla para probar el micrófono'}</small>
                  <button type="button" disabled={loadingMicrophones} onClick={() => {
                    setLoadingMicrophones(true);
                    void window.aura.getMicrophoneDevices().then(applyMicrophoneDevices).catch((reason: unknown) => {
                      setError(reason instanceof Error ? reason.message : String(reason));
                    }).finally(() => setLoadingMicrophones(false));
                  }}>
                    {loadingMicrophones ? 'BUSCANDO…' : 'ACTUALIZAR'}
                  </button>
                </div>
              </SettingField>
              <SettingField label={`Intensidad de animación · ${draft.animationIntensity} %`}>
                <input type="range" min="0" max="100" step="5" value={draft.animationIntensity} onChange={(event) => setField('animationIntensity', Number(event.target.value))} />
              </SettingField>
            </div>
            <div className="visualizer-style-control">
              <div className="visualizer-style-heading">
                <b>FORMATO DE LA ANIMACIÓN DE AUDIO</b>
                <small>Al elegirlo se aplica de inmediato al núcleo y al overlay; los demás cambios se guardan aparte.</small>
              </div>
              <div className="visualizer-style-options" role="group" aria-label="Estilo de la animación de audio">
                {([
                  ['reactor', 'Reactor', 'Núcleo holográfico'],
                  ['rings', 'Anillos', 'Órbitas concéntricas'],
                  ['waveform', 'Espectro', 'Barras circulares de audio'],
                  ['waves', 'Ondas', 'Onda horizontal al centro'],
                  ['orb', 'Orbe', 'Esfera luminosa reactiva'],
                  ['hologram', 'Holograma', 'Asistente holográfica femenina'],
                ] as const).map(([style, label, description]) => (
                  <button
                    className={`visualizer-style-option${draft.animationStyle === style ? ' visualizer-style-option--active' : ''}`}
                    key={style}
                    type="button"
                    disabled={busy}
                    aria-pressed={draft.animationStyle === style}
                    onClick={() => void applyAnimationStyle(style)}
                  >
                    <span className={`visualizer-style-preview visualizer-style-preview--${style}`} aria-hidden="true">
                      <i /><i /><i />
                    </span>
                    <b>{label}</b>
                    <small>{description}</small>
                  </button>
                ))}
              </div>
            </div>
            <Toggle
              checked={draft.speakingOverlayEnabled}
              label="Overlay flotante al hablar"
              description="Muestra la tarjeta de voz y el visualizador elegido mientras Aura responde."
              onChange={(value) => setField('speakingOverlayEnabled', value)}
            />
            <button className="settings-action voice-test-button" type="button" disabled={busy} onClick={() => void testVoice()}>
              PROBAR VOZ Y OVERLAY
            </button>
            <Toggle
              checked={draft.lowPowerMode}
              label="Modo de bajo consumo"
              description="Reduce las animaciones decorativas del núcleo para disminuir el trabajo gráfico."
              onChange={(value) => setField('lowPowerMode', value)}
            />
          </section>

          <section className="settings-card hud-panel" aria-live="polite">
            <header className="panel-heading">
              <span>IDENTIDAD DE VOZ</span>
              <i>{voiceIdentity.state === 'enrolled' ? 'REGISTRADA' : voiceIdentity.state.toUpperCase()}</i>
            </header>
            <p className="settings-security-note">
              La verificación se ejecuta localmente. Aura guarda solo un perfil biométrico cifrado con Windows DPAPI; no conserva grabaciones ni envía tu voz a internet.
              No es infalible contra imitaciones. Si no logra verificarte, bloqueará Aura y pedirá tu contraseña propia; nunca bloquea ni desbloquea Windows.
            </p>
            <p className="settings-security-note">
              Después de verificar tu voz o contraseña, Aura te saludará como «Bienvenido, señor Justin». El perfil guardado por sí solo no cuenta como una verificación.
            </p>
            {!voiceIdentity.passwordConfigured && (
              <div className="aura-password-setup">
                <SettingField label="Contraseña propia de Aura" description="Usa una frase de al menos 8 caracteres. No es tu PIN ni contraseña de Windows.">
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={auraPassword}
                    onChange={(event) => setAuraPassword(event.target.value)}
                    maxLength={128}
                    placeholder="Crea tu contraseña de Aura"
                  />
                </SettingField>
                <SettingField label="Confirma la contraseña">
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={auraPasswordConfirmation}
                    onChange={(event) => setAuraPasswordConfirmation(event.target.value)}
                    maxLength={128}
                    placeholder="Repítela"
                  />
                </SettingField>
                <button
                  className="settings-action"
                  type="button"
                  disabled={busy || auraPassword.length < 8}
                  onClick={() => void configureAuraPassword()}
                >
                  CONFIGURAR CONTRASEÑA AURA
                </button>
              </div>
            )}
            <p className={`update-message${voiceIdentity.state === 'error' || voiceIdentity.state === 'unavailable' ? ' update-message--error' : ''}`} role="status">
              {voiceIdentity.message}
            </p>
            {voiceIdentity.state === 'enrolling' && (
              <progress className="update-progress" max={5} value={voiceIdentity.samplesCollected}>
                {voiceIdentity.samplesCollected}/5
              </progress>
            )}
            <div className="api-key-row">
              {voiceIdentity.state === 'enrolling' ? (
                <button className="settings-action" type="button" onClick={() => {
                  void window.aura.cancelVoiceEnrollment().catch((reason: unknown) => {
                    setError(reason instanceof Error ? reason.message : String(reason));
                  });
                }}>
                  CANCELAR REGISTRO
                </button>
              ) : (
                <button
                  className="settings-action"
                  type="button"
                  disabled={busy || microphoneMuted || voiceIdentity.state === 'unavailable' || !voiceIdentity.passwordConfigured}
                  onClick={() => void startVoiceEnrollment()}
                >
                  {voiceIdentity.state === 'enrolled' ? 'VOLVER A REGISTRAR MI VOZ' : 'REGISTRAR MI VOZ'}
                </button>
              )}
              <button
                className="settings-danger-button"
                type="button"
                disabled={busy || voiceIdentity.state !== 'enrolled'}
                onClick={() => void deleteVoiceIdentity()}
              >
                ELIMINAR PERFIL
              </button>
            </div>
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>CLAVES DEL CEREBRO</span><i>CIFRADO DPAPI</i></header>
            <p className="settings-security-note">Elige proveedor e ID exacto del modelo. Groq y OpenRouter usan su propia clave; si la elegida no está configurada, Aura no cambiará a escondidas de proveedor. Si un modelo en la nube no está disponible, Aura puede usar el proveedor alternativo. En modo local nunca cambia a la nube.</p>
            <SettingField label="Proveedor de IA activo">
              <select value={draft.aiProvider} onChange={(event) => setField('aiProvider', event.target.value as AiProvider)}>
                <option value="local">Modelo local · sin envío a la nube</option>
                <option value="groq">Groq · nube</option>
                <option value="openrouter">OpenRouter · nube</option>
              </select>
            </SettingField>
            {draft.aiProvider === 'groq' && (
              <SettingField label="ID exacto del modelo Groq">
                <input value={draft.groqModel} maxLength={120} onChange={(event) => setField('groqModel', event.target.value)} placeholder="openai/gpt-oss-120b" autoComplete="off" />
              </SettingField>
            )}
            {draft.aiProvider === 'openrouter' && (
              <SettingField label="ID exacto del modelo OpenRouter">
                <input value={draft.openrouterModel} maxLength={120} onChange={(event) => setField('openrouterModel', event.target.value)} placeholder="meta-llama/llama-3.3-70b-instruct" autoComplete="off" />
              </SettingField>
            )}
            {draft.aiProvider === 'local' && (
              <div className="settings-fields-grid">
                <SettingField label="Servidor local compatible con OpenAI">
                  <input value={draft.localModelUrl} maxLength={256} onChange={(event) => setField('localModelUrl', event.target.value)} placeholder="http://127.0.0.1:1234/v1" autoComplete="off" />
                </SettingField>
                <SettingField label="ID exacto del modelo instalado">
                  <input value={draft.localModel} maxLength={120} onChange={(event) => setField('localModel', event.target.value)} placeholder="local-model" autoComplete="off" />
                </SettingField>
              </div>
            )}
            <p className="settings-security-note">Las claves se cifran con safeStorage de Electron y la protección de Windows. Nunca se muestran después de guardarlas.</p>
            <div className="api-key-row">
              <select value={provider} onChange={(event) => setProvider(event.target.value as LlmProvider)}>
                <option value="groq">Groq</option>
                <option value="openrouter">OpenRouter</option>
              </select>
              <input
                type="password"
                autoComplete="new-password"
                value={apiKey}
                maxLength={512}
                onChange={(event) => setApiKey(event.target.value)}
                placeholder={apiKeyStatus[provider] ? 'Clave guardada · escribe para reemplazar' : 'Pega la clave de API'}
              />
              <button disabled={busy || apiKey.trim().length < 8} onClick={() => void saveApiKey()}>GUARDAR</button>
              <button className="settings-danger-button" disabled={busy || !apiKeyStatus[provider]} onClick={() => void removeApiKey()}>BORRAR</button>
            </div>
            <div className="settings-credential-help">
              <span>¿Dónde consigo la clave de {provider === 'groq' ? 'Groq' : 'OpenRouter'}?</span>
              <ExternalHelpLink
                url={provider === 'groq' ? 'https://console.groq.com/keys' : 'https://openrouter.ai/keys'}
                onError={setError}
              >
                Abrir {provider === 'groq' ? 'console.groq.com/keys' : 'openrouter.ai/keys'}
              </ExternalHelpLink>
            </div>
            <small className="settings-key-status">{apiKeyStatus[provider] ? 'CLAVE CIFRADA CONFIGURADA' : 'SIN CLAVE GUARDADA'}</small>
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>ESTADO DE STREAMERS</span><i>TWITCH · KICK</i></header>
            <p className="settings-security-note">
              Para verificar directos, crea una app de desarrollador en la plataforma y guarda aquí su Client ID y Client Secret. Aura consulta las APIs oficiales en tiempo real; los secretos se guardan en el Administrador de credenciales de Windows y nunca se muestran en el chat. La consulta automática intenta ambas plataformas y especifica cuál pudo verificar.
            </p>
            {([
              ['twitch', 'Twitch', 'dev.twitch.tv/console/apps'],
              ['kick', 'Kick', 'dev.kick.com'],
            ] as const).map(([platform, label, developerUrl]) => (
              <div className="streaming-credential-card" key={platform}>
                <header className="panel-heading">
                  <span>{label}</span>
                  <i>{streamingCredentialStatus[platform] ? 'CREDENCIALES GUARDADAS' : 'SIN CONFIGURAR'}</i>
                </header>
                <p className="settings-security-note">
                  Registra tu aplicación en {developerUrl}; usa credenciales de aplicación (Client ID y Client Secret), no una clave de transmisión.
                </p>
                <div className="settings-credential-help">
                  <span>¿Dónde creo la app de {label}?</span>
                  <ExternalHelpLink url={`https://${developerUrl}`} onError={setError}>
                    Abrir {developerUrl}
                  </ExternalHelpLink>
                </div>
                <div className="settings-fields-grid">
                  <SettingField label={`Client ID de ${label}`}>
                    <input
                      value={streamingCredentialFields[platform].clientId}
                      maxLength={256}
                      autoComplete="off"
                      onChange={(event) => setStreamingCredentialFields((current) => ({
                        ...current,
                        [platform]: { ...current[platform], clientId: event.target.value },
                      }))}
                      placeholder={streamingCredentialStatus[platform] ? 'Guardado · escribe para reemplazar' : 'Client ID'}
                    />
                  </SettingField>
                  <SettingField label={`Client Secret de ${label}`}>
                    <input
                      type="password"
                      value={streamingCredentialFields[platform].clientSecret}
                      maxLength={512}
                      autoComplete="new-password"
                      onChange={(event) => setStreamingCredentialFields((current) => ({
                        ...current,
                        [platform]: { ...current[platform], clientSecret: event.target.value },
                      }))}
                      placeholder={streamingCredentialStatus[platform] ? 'Guardado · escribe para reemplazar' : 'Client Secret'}
                    />
                  </SettingField>
                </div>
                <div className="api-key-row">
                  <button
                    className="settings-action"
                    type="button"
                    disabled={busy || streamingCredentialFields[platform].clientId.trim().length < 3 || streamingCredentialFields[platform].clientSecret.trim().length < 8}
                    onClick={() => void saveStreamingCredentials(platform)}
                  >
                    GUARDAR CREDENCIALES
                  </button>
                  <button
                    className="settings-danger-button"
                    type="button"
                    disabled={busy || !streamingCredentialStatus[platform]}
                    onClick={() => void deleteStreamingCredentials(platform)}
                  >
                    BORRAR
                  </button>
                </div>
              </div>
            ))}
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>STREAMERS EN VIGILIA</span><i>{streamerWatchers.length ? `${streamerWatchers.length} activos` : 'NINGUNO'}</i></header>
            <p className="settings-security-note">
              Añade aquí los canales que quieras vigilar para alertas de directo. La lista se guarda localmente en Aura y te permite activar Twitch, Kick, YouTube o TikTok desde el panel.
            </p>
            <div className="settings-fields-grid">
              <SettingField label="Plataforma">
                <select
                  value={newStreamer.platform}
                  onChange={(event) => setNewStreamer((current) => ({ ...current, platform: event.target.value as StreamerPlatform }))}
                >
                  <option value="twitch">Twitch</option>
                  <option value="kick">Kick</option>
                  <option value="youtube">YouTube</option>
                  <option value="tiktok">TikTok</option>
                </select>
              </SettingField>
              <SettingField label="Usuario o canal">
                <input
                  value={newStreamer.username}
                  maxLength={128}
                  onChange={(event) => setNewStreamer((current) => ({ ...current, username: event.target.value }))}
                  placeholder="ibai / pokimane / canal"
                />
              </SettingField>
              <SettingField label="Channel ID (solo YouTube)">
                <input
                  value={newStreamer.channelId}
                  maxLength={128}
                  onChange={(event) => setNewStreamer((current) => ({ ...current, channelId: event.target.value }))}
                  placeholder="Opcional para YouTube"
                />
              </SettingField>
            </div>
            <div className="api-key-row">
              <button className="settings-action" type="button" disabled={busy || !newStreamer.username.trim()} onClick={() => void addStreamer()}>
                AÑADIR STREAMER
              </button>
            </div>
            {streamerWatchers.length > 0 ? (
              <div className="streaming-credential-card">
                {streamerWatchers.map((watcher) => (
                  <div className="api-key-row" key={`${watcher.platform}:${watcher.username}`}>
                    <div className="settings-security-note" style={{ margin: 0, flex: 1 }}>
                      <b>{watcher.platform.toUpperCase()}</b> · {watcher.username}
                      {watcher.channelId ? ` · ${watcher.channelId}` : ''}
                    </div>
                    <button className="settings-danger-button" type="button" onClick={() => void removeStreamer(watcher.platform, watcher.username)}>
                      QUITAR
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="settings-security-note">Todavía no has añadido ningún streamer. Añade uno para empezar la vigilancia.</p>
            )}
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>NOTION</span><i>{integrationStatuses.notion.connected ? 'CONECTADO' : 'SIN CONECTAR'}</i></header>
            <p className="settings-security-note">
              Crea una integración interna en notion.so/profile/integrations y activa el permiso «Read content» (también «Insert content» para crear tareas o notas).
              Comparte cada página o base con esa integración desde «Connections». Pega aquí su «Internal Integration Secret», no el Integration ID.
              Aura valida el token y lo guarda en el Administrador de credenciales de Windows; nunca lo muestra en el chat.
            </p>
            <div className="settings-credential-help">
              <span>¿Dónde consigo el token de Notion?</span>
              <ExternalHelpLink url="https://www.notion.so/profile/integrations" onError={setError}>
                Abrir integraciones de Notion
              </ExternalHelpLink>
            </div>
            <SettingField label="Token de integración de Notion">
              <input
                type="password"
                autoComplete="new-password"
                value={notionToken}
                maxLength={512}
                onChange={(event) => setNotionToken(event.target.value)}
                placeholder={integrationStatuses.notion.connected ? 'Notion ya está conectado · pega otro token para reemplazarlo' : 'Pega el token secreto de Notion'}
              />
            </SettingField>
            <div className="api-key-row">
              <button
                className="settings-action"
                type="button"
                disabled={busy || notionToken.trim().length < 20}
                onClick={() => void connectNotion()}
              >
                CONECTAR NOTION
              </button>
              <button
                className="settings-danger-button"
                type="button"
                disabled={busy || !integrationStatuses.notion.connected}
                onClick={() => void disconnectIntegration('notion')}
              >
                DESCONECTAR
              </button>
            </div>
            <small className="settings-key-status">
              {integrationStatuses.notion.connected
                ? integrationStatuses.notion.configured ? 'TOKEN GUARDADO · INTEGRACIÓN ACTIVA' : 'AUTORIZADA · COMPARTE UNA PÁGINA O BASE'
                : 'SIN CREDENCIALES GUARDADAS'}
            </small>
            {integrationStatuses.notion.connected && (
              <IntegrationCheckRow
                label="Notion"
                checking={Boolean(checkingIntegrations.notion)}
                check={integrationChecks.notion}
                onTest={() => void testIntegration('notion')}
              />
            )}
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>GITHUB</span><i>{integrationStatuses.github.connected ? 'CONECTADO' : 'SIN CONECTAR'}</i></header>
            <p className="settings-security-note">
              Conecta tu cuenta con un token personal (PAT) de GitHub. Crea un token en github.com/settings/tokens: uno clásico con los scopes «repo» y «notifications», o uno granular con acceso de lectura a tus repositorios y lectura/escritura de Issues. Aura lo valida contra la API, lo guarda en el Administrador de credenciales de Windows y nunca lo muestra en el chat.
            </p>
            <div className="settings-credential-help">
              <span>¿Dónde consigo el token de GitHub?</span>
              <ExternalHelpLink url="https://github.com/settings/tokens" onError={setError}>
                Abrir tokens de GitHub
              </ExternalHelpLink>
              <ExternalHelpLink url="https://github.com/settings/tokens?type=beta" onError={setError}>
                Tokens granulares
              </ExternalHelpLink>
            </div>
            <SettingField label="Token personal de GitHub">
              <input
                type="password"
                autoComplete="new-password"
                value={githubToken}
                maxLength={512}
                onChange={(event) => setGithubToken(event.target.value)}
                placeholder={integrationStatuses.github.connected ? 'GitHub ya está conectado · pega otro token para reemplazarlo' : 'ghp_… o github_pat_…'}
              />
            </SettingField>
            <div className="api-key-row">
              <button
                className="settings-action"
                type="button"
                disabled={busy || githubToken.trim().length < 20}
                onClick={() => void connectGitHub()}
              >
                CONECTAR GITHUB
              </button>
              <button
                className="settings-danger-button"
                type="button"
                disabled={busy || !integrationStatuses.github.connected}
                onClick={() => void disconnectIntegration('github')}
              >
                DESCONECTAR
              </button>
            </div>
            <small className="settings-key-status">
              {integrationStatuses.github.connected
                ? 'TOKEN GUARDADO · CUENTA CONECTADA'
                : 'SIN CREDENCIALES GUARDADAS'}
            </small>
            {integrationStatuses.github.connected && (
              <IntegrationCheckRow
                label="GitHub"
                checking={Boolean(checkingIntegrations.github)}
                check={integrationChecks.github}
                onTest={() => void testIntegration('github')}
              />
            )}
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>TICKTICK</span><i>{integrationStatuses.ticktick.connected ? 'CONECTADO' : 'SIN CONECTAR'}</i></header>
            <p className="settings-security-note">
              TickTick no usa aquí un token de cuenta: necesitas el Client ID y Client Secret de una app tuya en developer.ticktick.com.
              En la configuración de esa misma app, agrega el URI de retorno siguiente y guarda los cambios antes de conectar:
              <code className="integration-redirect-uri">{TICKTICK_REDIRECT_URI}</code>.
              Debe coincidir literalmente: mismo protocolo, host, puerto y ruta; sin barra final. Si TickTick muestra “At least one redirect_uri must be registered with the client”, esa URI todavía no está registrada en esa app: introducir el Client ID y el secreto no la registra. Aura abre TickTick para que autorices lectura y escritura; el secreto y los tokens se guardan en el Administrador de credenciales de Windows.
            </p>
            <div className="settings-credential-help">
              <span>¿Dónde consigo el Client ID y el Client Secret?</span>
              <ExternalHelpLink url="https://developer.ticktick.com/manage" onError={setError}>
                Abrir developer.ticktick.com
              </ExternalHelpLink>
            </div>
            <div className="ticktick-redirect-confirmation">
              <button
                className="settings-action"
                type="button"
                onClick={() => void copyTickTickRedirectUri()}
              >
                COPIAR URI DE RETORNO
              </button>
              <label>
                <input
                  type="checkbox"
                  checked={tickTickRedirectRegisteredFor === tickTickClientId.trim()
                    && tickTickClientId.trim().length > 0}
                  onChange={(event) => setTickTickRedirectRegisteredFor(
                    event.target.checked ? tickTickClientId.trim() : '')}
                />
                <span>Ya guardé este URI en la app de TickTick correspondiente a este Client ID.</span>
              </label>
            </div>
            <div className="settings-fields-grid">
              <SettingField label="Client ID de TickTick">
                <input
                  value={tickTickClientId}
                  maxLength={256}
                  onChange={(event) => {
                    setTickTickClientId(event.target.value);
                    setTickTickRedirectRegisteredFor('');
                  }}
                  autoComplete="off"
                />
              </SettingField>
              <SettingField label="Client Secret de TickTick">
                <input type="password" value={tickTickClientSecret} maxLength={512} onChange={(event) => setTickTickClientSecret(event.target.value)} autoComplete="new-password" />
              </SettingField>
            </div>
            <div className="api-key-row">
              <button
                className="settings-action"
                type="button"
                disabled={busy || tickTickClientId.trim().length < 8
                  || tickTickClientSecret.trim().length < 8
                  || tickTickRedirectRegisteredFor !== tickTickClientId.trim()}
                onClick={() => void connectTickTick()}
              >
                {tickTickConnecting ? 'ESPERANDO AUTORIZACIÓN…' : 'CONECTAR TICKTICK'}
              </button>
              {tickTickConnecting && (
                <button
                  className="settings-danger-button"
                  type="button"
                  onClick={() => void cancelTickTickConnection()}
                >
                  CANCELAR
                </button>
              )}
              <button
                className="settings-danger-button"
                type="button"
                disabled={busy || !integrationStatuses.ticktick.connected}
                onClick={() => void disconnectIntegration('ticktick')}
              >
                DESCONECTAR
              </button>
            </div>
            {integrationStatuses.ticktick.connected && (
              <>
                <div className="settings-fields-grid">
                  <SettingField
                    label="Listas que sincroniza Aura"
                    description={tickTickSelected
                      ? 'Solo la lista elegida (las tareas ya importadas se conservan).'
                      : 'Bandeja + todas tus listas de tareas.'}
                  >
                    <select
                      value={tickTickSelected}
                      disabled={busy}
                      onChange={(event) => void selectTickTickList(event.target.value)}
                    >
                      <option value="">Todas las listas (recomendado)</option>
                      {tickTickLists.map((list) => (
                        <option key={list.id} value={list.id}>{list.name}</option>
                      ))}
                    </select>
                  </SettingField>
                </div>
                {tickTickListsError && (
                  <p className="settings-security-note">
                    No pude leer tus listas de TickTick: {tickTickListsError}
                  </p>
                )}
                <div className="api-key-row">
                  <button
                    className="settings-action"
                    type="button"
                    disabled={busy || tickTickSyncing}
                    onClick={() => void syncTickTickNow()}
                  >
                    {tickTickSyncing ? 'SINCRONIZANDO…' : 'SINCRONIZAR AHORA'}
                  </button>
                  <small className="settings-key-status" style={{ margin: 0 }}>
                    {tickTickSyncState?.lastError
                      ? `Aviso de sincronización: ${tickTickSyncState.lastError}`
                      : tickTickSyncState?.lastSuccess
                        ? `Última sincronización: ${new Date(tickTickSyncState.lastSuccess * 1000).toLocaleString()}`
                        : 'Aún no sincronizado'}
                  </small>
                </div>
              </>
            )}
            <small className="settings-key-status">
              {integrationStatuses.ticktick.connected
                ? integrationStatuses.ticktick.configured ? 'CUENTA AUTORIZADA · SINCRONIZACIÓN ACTIVA' : 'CUENTA AUTORIZADA · ACTIVANDO SINCRONIZACIÓN'
                : 'SIN AUTORIZACIÓN GUARDADA'}
            </small>
            {integrationStatuses.ticktick.connected && (
              <IntegrationCheckRow
                label="TickTick"
                checking={Boolean(checkingIntegrations.ticktick)}
                check={integrationChecks.ticktick}
                onTest={() => void testIntegration('ticktick')}
              />
            )}
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading"><span>GOOGLE · GMAIL Y CALENDAR</span><i>{integrationStatuses.gmail.connected || integrationStatuses.google_calendar.connected ? 'LECTURA ACTIVA' : 'SIN CONECTAR'}</i></header>
            <p className="settings-security-note">
              Conecta Gmail y Calendar por separado con permisos de solo lectura. AURA consulta únicamente remitente, asunto y fecha de correos sin leer, y título y horario de eventos próximos; nunca descarga cuerpos, descripciones ni archivos. Los detalles se muestran solo en esta sesión, se resumen localmente y no se envían al modelo de nube.
            </p>
            <p className="settings-security-note">
              En Google Cloud crea un cliente OAuth de tipo aplicación de escritorio y activa Gmail API y Google Calendar API. AURA usa el navegador del sistema, un retorno local temporal y PKCE; no necesita Client Secret ni registrar una URL de retorno.
            </p>
            <div className="settings-credential-help">
              <span>¿Dónde creo el Client ID?</span>
              <ExternalHelpLink url="https://console.cloud.google.com/apis/credentials" onError={setError}>
                Abrir credenciales de Google Cloud
              </ExternalHelpLink>
              <ExternalHelpLink url="https://console.cloud.google.com/apis/library/gmail.googleapis.com" onError={setError}>
                Activar Gmail API
              </ExternalHelpLink>
              <ExternalHelpLink url="https://console.cloud.google.com/apis/library/calendar-json.googleapis.com" onError={setError}>
                Activar Calendar API
              </ExternalHelpLink>
            </div>
            <div className="settings-fields-grid">
              <SettingField label="Client ID de Google">
                <input value={googleClientId} maxLength={256} onChange={(event) => setGoogleClientId(event.target.value)} autoComplete="off" />
              </SettingField>
            </div>
            <div className="api-key-row">
              <button className="settings-action" type="button" disabled={busy || googleClientId.trim().length < 8} onClick={() => void connectGoogle('gmail')}>
                {googleConnecting === 'gmail' ? 'ESPERANDO GOOGLE…' : integrationStatuses.gmail.connected ? 'VOLVER A CONECTAR GMAIL' : 'CONECTAR GMAIL'}
              </button>
              <button className="settings-action" type="button" disabled={busy || googleClientId.trim().length < 8} onClick={() => void connectGoogle('google_calendar')}>
                {googleConnecting === 'google_calendar' ? 'ESPERANDO GOOGLE…' : integrationStatuses.google_calendar.connected ? 'VOLVER A CONECTAR CALENDAR' : 'CONECTAR CALENDAR'}
              </button>
              {googleConnecting && <button className="settings-danger-button" type="button" onClick={() => void cancelGoogleConnection()}>CANCELAR</button>}
              <button className="settings-danger-button" type="button" disabled={busy || !integrationStatuses.gmail.connected} onClick={() => void disconnectIntegration('gmail')}>DESCONECTAR GMAIL</button>
              <button className="settings-danger-button" type="button" disabled={busy || !integrationStatuses.google_calendar.connected} onClick={() => void disconnectIntegration('google_calendar')}>DESCONECTAR CALENDAR</button>
            </div>
            <small className="settings-key-status">
              Gmail: {integrationStatuses.gmail.connected ? 'CONECTADO · SOLO LECTURA' : 'SIN AUTORIZACIÓN'} · Calendar: {integrationStatuses.google_calendar.connected ? 'CONECTADO · SOLO LECTURA' : 'SIN AUTORIZACIÓN'}
            </small>
            {integrationStatuses.gmail.connected && (
              <IntegrationCheckRow
                label="Gmail"
                checking={Boolean(checkingIntegrations.gmail)}
                check={integrationChecks.gmail}
                onTest={() => void testIntegration('gmail')}
              />
            )}
            {integrationStatuses.google_calendar.connected && (
              <IntegrationCheckRow
                label="Google Calendar"
                checking={Boolean(checkingIntegrations.google_calendar)}
                check={integrationChecks.google_calendar}
                onTest={() => void testIntegration('google_calendar')}
              />
            )}
          </section>

          <section className="settings-card hud-panel">
            <header className="panel-heading">
              <span>MICROSOFT CALENDAR · CAMBIOS</span>
              <i>{integrationStatuses.microsoft_calendar.connected
                ? 'LECTURA ACTIVA' : 'SIN CONECTAR'}</i>
            </header>
            <p className="settings-security-note">
              Aura consulta con Microsoft Graph los cambios de eventos de los próximos 7 días cada 5 minutos. Graph devuelve temporalmente objetos de evento; Aura descarta sus detalles, guarda solo el cursor Delta en el Administrador de credenciales de Windows y muestra avisos genéricos. No persiste los eventos, no los envía a un modelo ni expone un endpoint público. La primera consulta establece la base y no genera avisos.
            </p>
            <p className="settings-security-note">
              Registra una app en Microsoft Entra para cuentas personales y organizacionales, agrega «Aplicaciones móviles y de escritorio» con el retorno local http://localhost y el permiso delegado Calendars.Read. No necesitas Client Secret.
            </p>
            <div className="settings-credential-help">
              <ExternalHelpLink
                url="https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
                onError={setError}
              >
                Abrir registros de aplicaciones de Microsoft Entra
              </ExternalHelpLink>
              <ExternalHelpLink
                url="https://learn.microsoft.com/en-us/graph/api/event-delta?view=graph-rest-1.0"
                onError={setError}
              >
                Documentación de Calendar Delta
              </ExternalHelpLink>
            </div>
            <div className="settings-fields-grid">
              <SettingField label="Client ID de la aplicación Microsoft">
                <input
                  value={microsoftCalendarClientId}
                  maxLength={256}
                  onChange={(event) => setMicrosoftCalendarClientId(event.target.value)}
                  autoComplete="off"
                />
              </SettingField>
            </div>
            <div className="api-key-row">
              <button
                className="settings-action"
                type="button"
                disabled={busy || microsoftCalendarClientId.trim().length < 8}
                onClick={() => void connectMicrosoftCalendar()}
              >
                {microsoftCalendarConnecting
                  ? 'ESPERANDO MICROSOFT…'
                  : integrationStatuses.microsoft_calendar.connected
                    ? 'VOLVER A CONECTAR' : 'CONECTAR MICROSOFT CALENDAR'}
              </button>
              {microsoftCalendarConnecting && (
                <button
                  className="settings-danger-button"
                  type="button"
                  onClick={() => void cancelMicrosoftCalendarConnection()}
                >
                  CANCELAR
                </button>
              )}
              <button
                className="settings-danger-button"
                type="button"
                disabled={busy || !integrationStatuses.microsoft_calendar.connected}
                onClick={() => void disconnectIntegration('microsoft_calendar')}
              >
                DESCONECTAR
              </button>
            </div>
            <small className="settings-key-status">
              Microsoft Calendar: {integrationStatuses.microsoft_calendar.connected
                ? 'CONECTADO · SOLO LECTURA · SONDEO LOCAL CADA 5 MIN'
                : 'SIN AUTORIZACIÓN GUARDADA'}
            </small>
            {integrationStatuses.microsoft_calendar.connected && (
              <IntegrationCheckRow
                label="Microsoft Calendar"
                checking={Boolean(checkingIntegrations.microsoft_calendar)}
                check={integrationChecks.microsoft_calendar}
                onTest={() => void testIntegration('microsoft_calendar')}
              />
            )}
          </section>
        </>
      )}

      {(error || notice) && (
        <p className={`settings-feedback${error ? ' is-error' : ''}`} role="status">{error || notice}</p>
      )}
      <footer className="settings-footer">
        <span>Los cambios se aplican localmente.</span>
        <button disabled={busy} onClick={() => void savePreferences()}>
          GUARDAR AJUSTES
        </button>
      </footer>
    </div>
  );
}

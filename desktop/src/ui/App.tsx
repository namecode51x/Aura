import { lazy, Suspense, useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import type {
  AuraSection,
  CommandSource,
  DesktopPreferences,
  DesktopState,
  LocationState,
  PresenceState,
  SystemMetrics,
  UpdateState,
  VoiceCallState,
  VoiceIdentityStatus,
  WeatherState,
} from '../../electron/shared';
import { motion } from 'framer-motion';
import { QuickBar } from './QuickBar';
import { MediaWidget } from './MediaWidget';
import { SpeakingOverlay } from './SpeakingOverlay';
import { CommandPalette } from './CommandPalette';
import { TasksHud } from './TasksHud';
import { HomeView } from './HomeView';
import { Launchpad } from './Launchpad';
import { SectionLoading, Sidebar, TitleBar, sectionTitles } from './Shell';
import type { Section } from './Shell';
import { useConversationStore } from './conversation-store';

const ChatView = lazy(() => import('./ChatView').then((module) => ({ default: module.ChatView })));
const LocationMap = lazy(() => import('./LocationMap').then((module) => ({ default: module.LocationMap })));
const WeatherView = lazy(() => import('./WeatherView').then((module) => ({ default: module.WeatherView })));
const SystemView = lazy(() => import('./SystemView').then((module) => ({ default: module.SystemView })));
const SettingsView = lazy(() => import('./SettingsView').then((module) => ({ default: module.SettingsView })));
const TasksView = lazy(() => import('./TasksView').then((module) => ({ default: module.TasksView })));
const ScreenView = lazy(() => import('./ScreenView').then((module) => ({ default: module.ScreenView })));
const AutomationView = lazy(() => import('./AutomationView').then((module) => ({ default: module.AutomationView })));

const initialPreferences: DesktopPreferences = {
  aiProvider: 'groq',
  groqModel: 'openai/gpt-oss-120b',
  openrouterModel: 'meta-llama/llama-3.3-70b-instruct',
  localModelUrl: 'http://127.0.0.1:1234/v1',
  localModel: 'local-model',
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
};

const initialState: DesktopState = {
  microphone: 'starting',
  launchAtLogin: false,
  wakeWordEnabled: true,
  message: 'Iniciando servicios locales…',
};
const initialLocation: LocationState = {
  status: 'starting',
  message: 'Conectando con la ubicación de Windows…',
};
const initialWeather: WeatherState = {
  status: 'loading',
  offline: false,
};
const initialUpdateState: UpdateState = {
  status: 'unsupported',
  currentVersion: '—',
  message: 'Las actualizaciones se instalan manualmente con AuraSetup.exe.',
};

const knownSections = new Set<string>([
  'inicio', 'chat', 'lanzadera', 'tareas', 'automatizaciones', 'pantalla',
  'mapa', 'clima', 'sistema', 'configuracion', 'personalizacion',
]);

function isQuickBar(): boolean {
  return new URLSearchParams(window.location.search).has('quickbar');
}

function isMediaWidget(): boolean {
  return new URLSearchParams(window.location.search).has('mediaWidget');
}

function isSpeakingOverlay(): boolean {
  return new URLSearchParams(window.location.search).has('speakingOverlay');
}

function isPalette(): boolean {
  return new URLSearchParams(window.location.search).has('palette');
}

function isTasksHud(): boolean {
  return new URLSearchParams(window.location.search).has('tasksHud');
}

/** Precarga los modulos principales durante el tiempo libre del hilo. */
function preloadSections(): void {
  const load = () => {
    void import('./ChatView');
    void import('./TasksView');
    void import('./AutomationView');
    void import('./SettingsView');
  };
  const idle = (window as Window & { requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number }).requestIdleCallback;
  if (typeof idle === 'function') idle(load, { timeout: 2500 });
  else window.setTimeout(load, 1200);
}

function AuraAccessLock({ message }: { message: string }) {
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function unlock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await window.aura.unlockAura(password);
      setPassword('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="aura-lock-backdrop" role="dialog" aria-modal="true" aria-labelledby="aura-lock-title">
      <form className="aura-lock-panel hud-panel" onSubmit={(event) => void unlock(event)}>
        <span className="eyebrow">AURA · ACCESO PROTEGIDO</span>
        <h2 id="aura-lock-title">Aura está bloqueada</h2>
        <p>{message}</p>
        <label className="aura-lock-field">
          <span>Contraseña propia de Aura</span>
          <input
            type="password"
            autoComplete="current-password"
            autoFocus
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            maxLength={128}
            aria-describedby="aura-lock-error"
          />
        </label>
        <p className="aura-lock-error" id="aura-lock-error" role="alert">{error}</p>
        <button className="settings-action" type="submit" disabled={busy || !password}>
          {busy ? 'VERIFICANDO…' : 'DESBLOQUEAR AURA'}
        </button>
        <small>Esta contraseña solo desbloquea Aura; no sustituye la seguridad de Windows.</small>
      </form>
    </div>
  );
}

export function App() {
  const [panelAnimation, setPanelAnimation] = useState<'enter' | 'exit' | null>('enter');
  const [state, setState] = useState(initialState);
  const [callState, setCallState] = useState<VoiceCallState>('inactive');
  const [activeSection, setActiveSection] = useState<Section>('inicio');
  const [location, setLocation] = useState(initialLocation);
  const [weather, setWeather] = useState(initialWeather);
  const [systemMetrics, setSystemMetrics] = useState<SystemMetrics | null>(null);
  const [systemError, setSystemError] = useState('');
  const [updateState, setUpdateState] = useState(initialUpdateState);
  const [telemetryHistory, setTelemetryHistory] = useState<number[]>([]);
  const [preferences, setPreferences] = useState(initialPreferences);
  const [presence, setPresence] = useState<PresenceState | null>(null);
  const [hearing, setHearing] = useState(false);
  const [voiceIdentity, setVoiceIdentity] = useState<VoiceIdentityStatus>({
    state: 'not-enrolled',
    samplesCollected: 0,
    message: 'Aún no has registrado tu voz.',
    passwordConfigured: false,
  });
  const [message, setMessage] = useState('En espera de una orden.');
  const applyConversationEvent = useConversationStore((store) => store.applyEvent);
  const setMicrophoneLevel = useConversationStore((store) => store.setMicrophoneLevel);

  useEffect(() => {
    if (isQuickBar() || isMediaWidget() || isSpeakingOverlay() || isPalette() || isTasksHud()) return;
    let active = true;
    void window.aura.getState().then((next) => {
      if (active) setState(next);
    });
    void window.aura.getPreferences().then((next) => {
      if (active) setPreferences(next);
    }).catch((error: unknown) => {
      if (active) setMessage(error instanceof Error ? error.message : String(error));
    });
    void window.aura.getVoiceIdentityStatus().then((identity) => {
      if (active) {
        setVoiceIdentity(identity);
        if (identity.state === 'locked') setMessage(identity.message);
      }
    }).catch((error: unknown) => {
      if (active) setMessage(error instanceof Error ? error.message : String(error));
    });
    void window.aura.getUpdateState().then((next) => {
      if (active) setUpdateState(next);
    }).catch((error: unknown) => {
      if (active) setMessage(error instanceof Error ? error.message : String(error));
    });
    const unsubscribe = window.aura.onState(setState);
    const unsubscribeVoiceCallState = window.aura.onVoiceCallState(setCallState);
    void window.aura.getVoiceCallState().then(setCallState).catch((error: unknown) => {
      if (active) setMessage(error instanceof Error ? error.message : String(error));
    });
    const unsubscribeCommand = window.aura.onWakeCommand((command) => {
      setMessage(`Te escuché: “${command}”`);
    });
    const unsubscribeControlPanelOpen = window.aura.onControlPanelOpen(() => {
      setActiveSection('inicio');
    });
    const unsubscribeNavigate = window.aura.onNavigateSection((section: AuraSection) => {
      if (knownSections.has(section)) setActiveSection(section as Section);
    });
    const unsubscribePresence = window.aura.onPresence(setPresence);
    const unsubscribeUserCommand = window.aura.onUserCommand((command, source: CommandSource) => {
      setMessage(`${source === 'voice' ? 'Te escuché' : 'Comando escrito'}: “${command}”`);
    });
    const unsubscribeConversation = window.aura.onConversationEvent(applyConversationEvent);
    const unsubscribeAudio = window.aura.onAudioLevel(setMicrophoneLevel);
    const unsubscribePanelAnimation = window.aura.onPanelAnimation((animation) => {
      setPanelAnimation(animation);
    });
    const unsubscribeUpdateState = window.aura.onUpdateState(setUpdateState);
    const unsubscribeLocation = window.aura.onLocation((event) => setLocation(event.location));
    const unsubscribeWeather = window.aura.onWeather(setWeather);
    const unsubscribeSystemMetrics = window.aura.onSystemMetrics((metrics) => {
      setSystemMetrics(metrics);
      setSystemError('');
      setTelemetryHistory((previous) => [...previous.slice(-27), metrics.cpu.usage]);
    });
    const unsubscribeSystemError = window.aura.onSystemError(setSystemError);
    const unsubscribePreferences = window.aura.onPreferences(setPreferences);
    const unsubscribeVoiceIdentity = window.aura.onVoiceIdentityStatus((identity) => {
      setVoiceIdentity(identity);
      if (identity.state === 'verifying' || identity.state === 'error' || identity.state === 'unavailable') {
        setMessage(identity.message);
      }
      if (identity.state === 'locked') setMessage(identity.message);
    });
    requestAnimationFrame(preloadSections);
    return () => {
      active = false;
      const subscriptions = [
        unsubscribe,
        unsubscribeControlPanelOpen,
        unsubscribeNavigate,
        unsubscribePresence,
        unsubscribeVoiceCallState,
        unsubscribeCommand,
        unsubscribeUserCommand,
        unsubscribeConversation,
        unsubscribeAudio,
        unsubscribePanelAnimation,
        unsubscribeUpdateState,
        unsubscribeLocation,
        unsubscribeWeather,
        unsubscribeSystemMetrics,
        unsubscribeSystemError,
        unsubscribePreferences,
        unsubscribeVoiceIdentity,
      ];
      for (const unsubscribeSubscription of subscriptions) {
        if (typeof unsubscribeSubscription === 'function') unsubscribeSubscription();
      }
    };
  }, []);

  useEffect(() => {
    if (isQuickBar() || isMediaWidget() || isSpeakingOverlay() || isPalette() || isTasksHud()) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        void window.aura.windowAction('open-palette');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  useEffect(() => {
    if (isQuickBar() || isMediaWidget() || isSpeakingOverlay() || isPalette() || isTasksHud()) return;
    let active = true;
    const clear = window.setTimeout(() => { if (active) setHearing(false); }, 0);
    const unsubscribe = window.aura.onVoicePartial((text) => {
      if (!active) return;
      setHearing(Boolean(text));
    });
    return () => {
      active = false;
      window.clearTimeout(clear);
      if (typeof unsubscribe === 'function') unsubscribe();
    };
  }, []);

  useEffect(() => {
    if (isQuickBar() || isMediaWidget() || isSpeakingOverlay() || isPalette() || isTasksHud()) return;
    let active = true;
    const updateModules = () => {
      const visible = !document.hidden;
      const trackLocation = visible
        && ((activeSection === 'mapa' && preferences.modules.map)
          || (activeSection === 'clima' && preferences.modules.weather));
      const enableWeather = visible && activeSection === 'clima' && preferences.modules.weather;
      const enableSystem = visible
        && preferences.modules.system
        && (activeSection === 'sistema' || activeSection === 'inicio');
      const systemRefreshInterval = activeSection === 'sistema' ? 5000 : 15000;
      void window.aura.setLocationTracking(trackLocation).catch((error: unknown) => {
        if (!active) return;
        const detail = error instanceof Error ? error.message : String(error);
        setLocation({ status: 'unavailable', message: detail });
      });
      void window.aura.setDashboardModule('weather', enableWeather).catch((error: unknown) => {
        if (active && enableWeather) setWeather({ status: 'unavailable', offline: true, message: error instanceof Error ? error.message : String(error) });
      });
      void window.aura.setDashboardModule('system', enableSystem, systemRefreshInterval).catch((error: unknown) => {
        if (active && enableSystem) setSystemError(error instanceof Error ? error.message : String(error));
      });
    };
    updateModules();
    document.addEventListener('visibilitychange', updateModules);
    return () => {
      active = false;
      document.removeEventListener('visibilitychange', updateModules);
      void window.aura.setLocationTracking(false).catch((error: unknown) => {
        console.error('No se pudo detener el seguimiento de ubicación:', error);
      });
      void window.aura.setDashboardModule('weather', false).catch((error: unknown) => {
        console.error('No se pudo detener el módulo meteorológico:', error);
      });
      void window.aura.setDashboardModule('system', false).catch((error: unknown) => {
        console.error('No se pudo detener la telemetría del sistema:', error);
      });
    };
  }, [activeSection, preferences.modules]);

  useEffect(() => {
    if (isMediaWidget() || isSpeakingOverlay() || isTasksHud()) return;
    document.documentElement.style.setProperty('--cyan', preferences.accentColor);
    document.documentElement.style.setProperty('--animation-intensity', `${preferences.animationIntensity / 100}`);
  }, [preferences.accentColor, preferences.animationIntensity]);

  async function savePreferences(next: DesktopPreferences): Promise<void> {
    const saved = await window.aura.updatePreferences(next);
    setPreferences(saved);
    if ((activeSection === 'mapa' && !saved.modules.map)
      || (activeSection === 'clima' && !saved.modules.weather)
      || (activeSection === 'sistema' && !saved.modules.system)) {
      setActiveSection('inicio');
    }
  }

  async function updateLaunchAtLogin(enabled: boolean): Promise<void> {
    setState(await window.aura.setLaunchAtLogin(enabled));
  }

  async function updateMicrophoneMuted(muted: boolean): Promise<void> {
    setState(await window.aura.setMicrophoneMuted(muted));
  }

  async function checkForUpdates(): Promise<UpdateState> {
    const next = await window.aura.checkForUpdates();
    setUpdateState(next);
    return next;
  }

  async function installUpdate(): Promise<void> {
    await window.aura.installUpdate();
  }

  if (isQuickBar()) return <QuickBar />;
  if (isMediaWidget()) return <MediaWidget compact />;
  if (isSpeakingOverlay()) return <SpeakingOverlay />;
  if (isPalette()) return <CommandPalette />;
  if (isTasksHud()) return <TasksHud />;

  function renderSection() {
    switch (activeSection) {
      case 'inicio':
        return (
          <HomeView
            state={state}
            callState={callState}
            message={message}
            systemMetrics={systemMetrics}
            telemetryHistory={telemetryHistory}
            lowPowerMode={preferences.lowPowerMode}
            animationStyle={preferences.animationStyle}
            preferences={preferences}
            voiceIdentity={voiceIdentity}
            systemError={systemError}
            presence={presence}
            onOpenChat={() => setActiveSection('chat')}
            onOpenTasks={() => setActiveSection('tareas')}
            onOpenSystem={() => setActiveSection('sistema')}
            onOpenSettings={() => setActiveSection('configuracion')}
            onOpenLaunchpad={() => setActiveSection('lanzadera')}
          />
        );
      case 'chat':
        return <ChatView />;
      case 'lanzadera':
        return <Launchpad />;
      case 'tareas':
        return <TasksView />;
      case 'automatizaciones':
        return <AutomationView />;
      case 'pantalla':
        return <ScreenView />;
      case 'mapa':
        return (
          <LocationMap
            location={location}
            locationOverride={preferences.manualLocation}
            onSetLocationOverride={async (manualLocation) => {
              await savePreferences({ ...preferences, manualLocation });
            }}
            onRetry={() => {
              void window.aura.setLocationTracking(true).catch((error: unknown) => {
                setLocation({ status: 'unavailable', message: error instanceof Error ? error.message : String(error) });
              });
            }}
          />
        );
      case 'clima':
        return (
          <WeatherView
            weather={weather}
            location={location}
            onOpenMap={() => setActiveSection('mapa')}
            onRetry={() => {
              void window.aura.setDashboardModule('weather', true).catch((error: unknown) => {
                setWeather({
                  status: 'unavailable',
                  offline: true,
                  message: error instanceof Error ? error.message : String(error),
                });
              });
            }}
          />
        );
      case 'sistema':
        return <SystemView metrics={systemMetrics} error={systemError} />;
      default:
        return (
          <SettingsView
            page={activeSection}
            preferences={preferences}
            launchAtLogin={state.launchAtLogin}
            microphoneMuted={state.microphone === 'muted'}
            onSave={savePreferences}
            onLaunchAtLogin={updateLaunchAtLogin}
            onMicrophoneMuted={updateMicrophoneMuted}
            updateState={updateState}
            onCheckUpdates={checkForUpdates}
            onInstallUpdate={installUpdate}
          />
        );
    }
  }

  return (
    <>
      <main
        inert={voiceIdentity.state === 'locked'}
        className={`app-shell${preferences.lowPowerMode ? ' app-shell--low-power' : ''}${panelAnimation ? ` app-shell--${panelAnimation === 'enter' ? 'entering' : 'exiting'}` : ''}${hearing ? ' core-hearing' : ''}`}
        onAnimationEnd={(event) => {
          if (event.target === event.currentTarget && event.animationName.startsWith('panel-')) {
            setPanelAnimation(null);
          }
        }}
      >
      <Sidebar active={activeSection} onSelect={setActiveSection} preferences={preferences} />
      <section className="workspace">
        <TitleBar
          section={activeSection}
          presence={presence}
          online={systemMetrics?.online}
          systemError={systemError}
        />
        <div className="content">
          {activeSection !== 'inicio' && (
            <div className="page-heading">
              <div>
                <p className="eyebrow">AURA PERSONAL INTELLIGENCE <span>/</span> MÓDULO</p>
                <h1>{sectionTitles[activeSection]}</h1>
              </div>
              <div className="heading-time">
                <PresenceClock />
              </div>
            </div>
          )}
          <motion.div
            className="section-transition"
            key={activeSection}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
          >
            <Suspense fallback={<SectionLoading />}>
              {renderSection()}
            </Suspense>
          </motion.div>
          <footer className="workspace-footer">
            <span><i /> AURA CORE <b>1.0</b></span>
            <span>LOCAL FIRST <i>·</i> PRIVACY BY DESIGN</span>
          </footer>
        </div>
      </section>
      </main>
      {voiceIdentity.state === 'locked' && <AuraAccessLock message={voiceIdentity.message} />}
    </>
  );
}

function PresenceClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <>
      <span>{now.toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>
      <small>LOCAL · {now.toLocaleDateString('es-CL')}</small>
    </>
  );
}

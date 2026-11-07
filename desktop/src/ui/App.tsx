import { lazy, memo, Suspense, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import type { CommandSource, DesktopPreferences, DesktopState, LocationState, SystemMetrics, UpdateState, VoiceIdentityStatus, WeatherState } from '../../electron/shared';
import { AnimatePresence, motion } from 'framer-motion';
import { QuickBar } from './QuickBar';
import { Reactor } from './Reactor';
import { MediaWidget } from './MediaWidget';
import { SpeakingOverlay } from './SpeakingOverlay';
import { useConversationStore } from './conversation-store';

const ChatView = lazy(() => import('./ChatView').then((module) => ({ default: module.ChatView })));
const LocationMap = lazy(() => import('./LocationMap').then((module) => ({ default: module.LocationMap })));
const WeatherView = lazy(() => import('./WeatherView').then((module) => ({ default: module.WeatherView })));
const SystemView = lazy(() => import('./SystemView').then((module) => ({ default: module.SystemView })));
const SettingsView = lazy(() => import('./SettingsView').then((module) => ({ default: module.SettingsView })));

type Section = 'inicio' | 'chat' | 'mapa' | 'clima' | 'sistema' | 'configuracion' | 'personalizacion';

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
const initialPreferences: DesktopPreferences = {
  assistantName: 'Aura',
  wakeWord: 'Aura',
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
  manualLocation: null,
  modules: { map: true, weather: true, system: true },
};

const navigation: { id: Section; label: string; icon: string }[] = [
  { id: 'inicio', label: 'Inicio', icon: '⌂' },
  { id: 'chat', label: 'Chat', icon: '◌' },
  { id: 'mapa', label: 'Mapa', icon: '⌖' },
  { id: 'clima', label: 'Clima', icon: '◉' },
  { id: 'sistema', label: 'Sistema', icon: '▦' },
  { id: 'configuracion', label: 'Configuración', icon: '⚙' },
  { id: 'personalizacion', label: 'Personalización', icon: '✳' },
];

const sectionTitles: Record<Section, string> = {
  inicio: 'Centro de control',
  chat: 'Conversación',
  mapa: 'Mapa en tiempo real',
  clima: 'Centro meteorológico',
  sistema: 'Estado del sistema',
  configuracion: 'Configuración',
  personalizacion: 'Personalización avanzada',
};

function isQuickBar(): boolean {
  return new URLSearchParams(window.location.search).has('quickbar');
}

function isMediaWidget(): boolean {
  return new URLSearchParams(window.location.search).has('mediaWidget');
}

function isSpeakingOverlay(): boolean {
  return new URLSearchParams(window.location.search).has('speakingOverlay');
}

function WindowControls() {
  return (
    <div className="window-controls" aria-label="Controles de ventana">
      <button aria-label="Minimizar ventana" title="Minimizar ventana" onClick={() => void window.aura.windowAction('minimize')}>
        <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 9h8" /></svg>
      </button>
      <button aria-label="Maximizar o restaurar" title="Maximizar o restaurar" onClick={() => void window.aura.windowAction('maximize')}>
        <svg viewBox="0 0 12 12" aria-hidden="true"><rect x="2.5" y="2.5" width="7" height="7" rx=".5" /></svg>
      </button>
      <button aria-label="Alternar pantalla completa" title="Alternar pantalla completa" onClick={() => void window.aura.windowAction('fullscreen')}>
        <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 4V2h2m4 0h2v2m0 4v2H8m-4 0H2V8" /></svg>
      </button>
      <button className="window-close" aria-label="Ocultar en la bandeja" title="Ocultar en la bandeja" onClick={() => void window.aura.windowAction('close')}>
        <svg viewBox="0 0 12 12" aria-hidden="true"><path d="m3 3 6 6M9 3 3 9" /></svg>
      </button>
    </div>
  );
}

function Sidebar({
  active,
  onSelect,
  preferences,
}: {
  active: Section;
  onSelect: (section: Section) => void;
  preferences: DesktopPreferences;
}) {
  const visibleNavigation = navigation.filter((item) => {
    if (item.id === 'mapa') return preferences.modules.map;
    if (item.id === 'clima') return preferences.modules.weather;
    if (item.id === 'sistema') return preferences.modules.system;
    return true;
  });
  return (
    <aside className="sidebar">
      <div className="sidebar-brand">
        <span className="sidebar-emblem" aria-hidden="true">A</span>
        <span className="sidebar-brand-copy"><b>AURA</b><small>SISTEMA PERSONAL</small></span>
      </div>
      <div className="nav-caption">PLATAFORMA</div>
      <nav className="side-nav" aria-label="Navegación principal">
        {visibleNavigation.map((item) => (
          <button
            key={item.id}
            className={`nav-item${active === item.id ? ' nav-item--active' : ''}`}
            onClick={() => onSelect(item.id)}
            aria-current={active === item.id ? 'page' : undefined}
            title={item.label}
          >
            <span className="nav-icon" aria-hidden="true">{item.icon}</span>
            <span className="nav-label">{item.label}</span>
            {active === item.id && <span className="nav-active-mark" />}
          </button>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <span className="sidebar-bottom-dot" />
        <span className="sidebar-bottom-copy">SISTEMA OPERATIVO</span>
        <strong>EN LÍNEA</strong>
      </div>
    </aside>
  );
}

function HomeClock({ seconds = false }: { seconds?: boolean }) {
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), seconds ? 1000 : 30_000);
    return () => window.clearInterval(timer);
  }, [seconds]);

  return (
    <>
      <span>{now.toLocaleTimeString('es-CL', seconds
        ? { hour: '2-digit', minute: '2-digit', second: '2-digit' }
        : { hour: '2-digit', minute: '2-digit' })}</span>
      {seconds && <small>LOCAL · {now.toLocaleDateString('es-CL')}</small>}
    </>
  );
}

function HomeActivityText({ message }: { message: string }) {
  const streamingText = useConversationStore((store) => store.streamingText);
  const latestMessage = useConversationStore((store) => store.messages.at(-1)?.text ?? '');
  const [voicePartial, setVoicePartial] = useState('');
  const timer = useRef<number | null>(null);

  useEffect(() => {
    const clearPartial = () => {
      setVoicePartial('');
      if (timer.current !== null) window.clearTimeout(timer.current);
      timer.current = null;
    };
    const unsubscribePartial = window.aura.onVoicePartial((text) => {
      setVoicePartial(text);
      if (timer.current !== null) window.clearTimeout(timer.current);
      timer.current = text ? window.setTimeout(clearPartial, 1800) : null;
    });
    const unsubscribeCommand = window.aura.onUserCommand(clearPartial);
    return () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
      unsubscribePartial();
      unsubscribeCommand();
    };
  }, []);

  return <>{voicePartial ? `TE ESCUCHO: ${voicePartial}` : streamingText || latestMessage || message}</>;
}

function HomeView({
  state,
  message,
  systemMetrics,
  telemetryHistory,
  lowPowerMode,
  animationStyle,
}: {
  state: DesktopState;
  message: string;
  systemMetrics: SystemMetrics | null;
  telemetryHistory: number[];
  lowPowerMode: boolean;
  animationStyle: DesktopPreferences['animationStyle'];
}) {
  const microphoneLabel = {
    starting: 'Iniciando',
    listening: 'Escuchando Aura',
    muted: 'Micrófono silenciado',
    unavailable: 'Escucha no disponible',
  }[state.microphone];

  return (
    <>
      <section className="hero-panel hud-panel">
        <div className="hero-copy">
          <p className="eyebrow">INTERFAZ DE INTELIGENCIA PERSONAL <span>·</span> NÚCLEO 01</p>
          <h2>Hola, señor. <span>Soy Aura.</span></h2>
          <p className="hero-subtitle">Tu centro de control está preparado.</p>
        </div>
        <div className={`listen-pill listen-pill--${state.microphone}`}>
          <i />
          <span>{microphoneLabel}</span>
        </div>
        <div className="hero-corners" aria-hidden="true" />
      </section>

      <section className="main-grid">
        <aside className="readout-panel hud-panel">
          <div className="panel-heading"><span>ESTADO DE AURA</span><i>SYS.01</i></div>
          <div className="readout-row">
            <span className="readout-symbol">⌁</span>
            <span><small>INTERFAZ</small><b>HUD activa</b></span>
            <i className="readout-ok" />
          </div>
          <div className="readout-row">
            <span className="readout-symbol">◉</span>
            <span><small>MICRÓFONO</small><b>{microphoneLabel}</b></span>
            <i className={state.microphone === 'listening' ? 'readout-ok' : 'readout-idle'} />
          </div>
          <div className="readout-row">
            <span className="readout-symbol">⌘</span>
            <span><small>ACTIVACIÓN LOCAL</small><b>{state.wakeWordEnabled ? 'Palabra Aura' : 'Desactivada'}</b></span>
            <i className={state.wakeWordEnabled ? 'readout-ok' : 'readout-idle'} />
          </div>
          <div className="readout-note">{state.message}</div>
        </aside>

        <div className="reactor-stage">
          <div className="reactor-grid" aria-hidden="true" />
          <Reactor lowPower={lowPowerMode} style={animationStyle} />
          <ReactorCaption />
          <div className="reactor-readout reactor-readout--left">CORE // 01<br /><b>ENERGÍA ESTABLE</b></div>
          <div className="reactor-readout reactor-readout--right">LINK // LOCAL<br /><b>CIFRADO ACTIVO</b></div>
        </div>

        <aside className="readout-panel hud-panel telemetry">
          <div className="panel-heading"><span>TELEMETRÍA</span><i>LIVE</i></div>
          <div className="clock-readout"><HomeClock /></div>
          <div className="date-readout"><DateReadout /></div>
          <div className="telemetry-divider" />
          <div className="telemetry-metric"><span>ESTADO DEL SISTEMA</span><b><i />{systemMetrics ? (systemMetrics.online ? ' CONECTADO' : ' SIN RED') : ' LEYENDO'}</b></div>
          <div className="telemetry-bars" aria-hidden="true">
            {telemetryHistory.map((usage, index) => <i key={`${index}-${telemetryHistory.length}`} style={{ height: `${Math.max(4, usage)}%` }} />)}
          </div>
          <div className="telemetry-caption">CPU {systemMetrics ? `${Math.round(systemMetrics.cpu.usage)}%` : '—'} <span>{systemMetrics ? `RAM ${Math.round(systemMetrics.memory.usage)}%` : 'ESPERANDO DATOS'}</span></div>
        </aside>
      </section>

      <MediaWidget />

      <section className="transcript-panel hud-panel" aria-live="polite">
        <span className="transcript-mark">›</span>
        <span className="transcript-label">ÚLTIMA ACTIVIDAD</span>
        <span className="transcript-text"><HomeActivityText message={message} /></span>
        <button
          className="mic-toggle"
          onClick={() => void window.aura.setMicrophoneMuted(state.microphone !== 'muted')}
          title={state.microphone === 'muted' ? 'Activar micrófono' : 'Silenciar micrófono'}
        >
          <span>{state.microphone === 'muted' ? '◉' : '◎'}</span>
          {state.microphone === 'muted' ? 'ACTIVAR MICRO' : 'SILENCIAR MICRO'}
        </button>
      </section>
    </>
  );
}

const MemoizedHomeView = memo(HomeView);

function ReactorCaption() {
  const activity = useConversationStore((store) => store.phase);
  return <div className="reactor-caption"><i /> NÚCLEO DE AURA <span>{activity.toUpperCase()}</span></div>;
}

function DateReadout() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return <>{now.toLocaleDateString('es-CL', { weekday: 'long', day: '2-digit', month: 'long' })}</>;
}

function SectionLoading() {
  return (
    <div className="section-loading" role="status" aria-live="polite">
      <i />
      <span>CARGANDO MÓDULO</span>
    </div>
  );
}

function SectionPlaceholder({ section }: { section: Section }) {
  const descriptions: Record<Section, string> = {
    inicio: '',
    chat: 'La conversación unificada de voz y texto comparte historial y respuestas en streaming.',
    mapa: 'La ubicación se obtiene mediante el servicio de ubicación de Windows.',
    clima: 'Consulta condiciones y pronósticos meteorológicos basados en tu ubicación.',
    sistema: 'Consulta métricas actuales de hardware y conectividad.',
    configuracion: 'Los ajustes editables se incorporan en la fase 6.',
    personalizacion: 'La personalización avanzada se incorpora en la fase 6.',
  };

  return (
    <section className="section-placeholder hud-panel">
      <p className="eyebrow">MÓDULO AURA <span>·</span> PERSONALIZACIÓN</p>
      <h2>{sectionTitles[section]}</h2>
      <p>{descriptions[section]}</p>
      <div className="placeholder-readout"><i /> MÓDULO PLANIFICADO <b>{section.toUpperCase()}</b></div>
    </section>
  );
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
  const [activeSection, setActiveSection] = useState<Section>('inicio');
  const [location, setLocation] = useState(initialLocation);
  const [weather, setWeather] = useState(initialWeather);
  const [systemMetrics, setSystemMetrics] = useState<SystemMetrics | null>(null);
  const [systemError, setSystemError] = useState('');
  const [updateState, setUpdateState] = useState(initialUpdateState);
  const [telemetryHistory, setTelemetryHistory] = useState<number[]>([]);
  const [preferences, setPreferences] = useState(initialPreferences);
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
    if (isQuickBar() || isMediaWidget() || isSpeakingOverlay()) return;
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
    const unsubscribeCommand = window.aura.onWakeCommand((command) => {
      setMessage(`Te escuché: “${command}”`);
    });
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
    return () => {
      active = false;
      unsubscribe();
      unsubscribeCommand();
      unsubscribeUserCommand();
      unsubscribeConversation();
      unsubscribeAudio();
      unsubscribePanelAnimation();
      unsubscribeUpdateState();
      unsubscribeLocation();
      unsubscribeWeather();
      unsubscribeSystemMetrics();
      unsubscribeSystemError();
      unsubscribePreferences();
      unsubscribeVoiceIdentity();
    };
  }, []);

  useEffect(() => {
    if (isQuickBar() || isMediaWidget() || isSpeakingOverlay()) return;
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
    if (isMediaWidget() || isSpeakingOverlay()) return;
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

  return (
    <>
      <main
        inert={voiceIdentity.state === 'locked'}
        className={`app-shell${preferences.lowPowerMode ? ' app-shell--low-power' : ''}${panelAnimation ? ` app-shell--${panelAnimation === 'enter' ? 'entering' : 'exiting'}` : ''}`}
        onAnimationEnd={(event) => {
          if (event.target === event.currentTarget && event.animationName.startsWith('panel-')) {
            setPanelAnimation(null);
          }
        }}
      >
      <Sidebar active={activeSection} onSelect={setActiveSection} preferences={preferences} />
      <section className="workspace">
        <header className="titlebar">
          <div className="titlebar-drag">
            <span className="breadcrumb">AURA <i>/</i> {sectionTitles[activeSection]}</span>
                <span className="titlebar-status"><i /> SISTEMA SEGURO</span>
          </div>
          <WindowControls />
        </header>
        <div className="content">
          <div className="page-heading">
            <div>
              <p className="eyebrow">AURA PERSONAL INTELLIGENCE</p>
              <h1>{sectionTitles[activeSection]}</h1>
            </div>
            <div className="heading-time">
              <HomeClock seconds />
            </div>
          </div>
          <AnimatePresence mode="wait" initial={false}>
            <motion.div
              className="section-transition"
              key={activeSection}
              initial={{ opacity: 0, y: 7 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -5 }}
              transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
            >
              <Suspense fallback={<SectionLoading />}>
              {activeSection === 'inicio'
                ? (
                  <MemoizedHomeView
                    state={state}
                    message={message}
                    systemMetrics={systemMetrics}
                    telemetryHistory={telemetryHistory}
                    lowPowerMode={preferences.lowPowerMode}
                    animationStyle={preferences.animationStyle}
                  />
                )
                : activeSection === 'chat'
                  ? <ChatView />
                  : activeSection === 'mapa'
                    ? <LocationMap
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
                  : activeSection === 'clima'
                    ? <WeatherView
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
                  : activeSection === 'sistema'
                    ? <SystemView metrics={systemMetrics} error={systemError} />
                  : activeSection === 'configuracion' || activeSection === 'personalizacion'
                    ? <SettingsView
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
                  : <SectionPlaceholder section={activeSection} />}
              </Suspense>
            </motion.div>
          </AnimatePresence>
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

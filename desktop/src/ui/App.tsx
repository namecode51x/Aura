import { lazy, memo, Suspense, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import type { CommandSource, DesktopPreferences, DesktopState, LocationState, SystemMetrics, UpdateState, VoiceCallState, VoiceIdentityStatus, WeatherState } from '../../electron/shared';
import { AnimatePresence, motion } from 'framer-motion';
import { QuickBar } from './QuickBar';
import { Reactor } from './Reactor';
import { MediaWidget } from './MediaWidget';
import { SpeakingOverlay } from './SpeakingOverlay';
import { useConversationStore } from './conversation-store';
import { DashboardOperations } from './DashboardOperations';

const ChatView = lazy(() => import('./ChatView').then((module) => ({ default: module.ChatView })));
const LocationMap = lazy(() => import('./LocationMap').then((module) => ({ default: module.LocationMap })));
const WeatherView = lazy(() => import('./WeatherView').then((module) => ({ default: module.WeatherView })));
const SystemView = lazy(() => import('./SystemView').then((module) => ({ default: module.SystemView })));
const SettingsView = lazy(() => import('./SettingsView').then((module) => ({ default: module.SettingsView })));
const TasksView = lazy(() => import('./TasksView').then((module) => ({ default: module.TasksView })));
const ScreenView = lazy(() => import('./ScreenView').then((module) => ({ default: module.ScreenView })));
const AutomationView = lazy(() => import('./AutomationView').then((module) => ({ default: module.AutomationView })));

type Section = 'inicio' | 'chat' | 'tareas' | 'automatizaciones' | 'pantalla' | 'mapa' | 'clima' | 'sistema' | 'configuracion' | 'personalizacion';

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
  aiProvider: 'groq',
  groqModel: 'openai/gpt-oss-120b',
  openrouterModel: 'meta-llama/llama-3.3-70b-instruct',
  localModelUrl: 'http://127.0.0.1:1234/v1',
  localModel: 'local-model',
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
  reminderNotifier: 'existing',
  manualLocation: null,
  modules: { map: true, weather: true, system: true },
};

const navigation: { id: Section; label: string; icon: string }[] = [
  { id: 'inicio', label: 'Inicio', icon: 'home' },
  { id: 'chat', label: 'Conversación', icon: 'chat' },
  { id: 'tareas', label: 'Tareas', icon: 'tasks' },
  { id: 'automatizaciones', label: 'Automatizaciones', icon: 'automation' },
  { id: 'pantalla', label: 'Pantalla en vivo', icon: 'screen' },
  { id: 'mapa', label: 'Mapa', icon: 'map' },
  { id: 'clima', label: 'Clima', icon: 'weather' },
  { id: 'sistema', label: 'Sistema', icon: 'system' },
  { id: 'configuracion', label: 'Ajustes', icon: 'settings' },
  { id: 'personalizacion', label: 'Personalizar', icon: 'spark' },
];

const sectionTitles: Record<Section, string> = {
  inicio: 'Centro de control',
  chat: 'Conversación',
  tareas: 'Tareas e integraciones',
  automatizaciones: 'Centro de automatización',
  pantalla: 'Pantalla en vivo',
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

function NavGlyph({ name }: { name: string }) {
  const paths: Record<string, string> = {
    home: 'M3.5 10.5 12 3l8.5 7.5M5.5 9v11h13V9M9 20v-6h6v6',
    chat: 'M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l-2 2v-6a7.5 7.5 0 1 1 17-3.5Z M7.5 10h9M7.5 14h6',
    tasks: 'm4 12 5 5L20 6M4 4h4M4 20h4',
    automation: 'M12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1m0-12.8-2.1 2.1m-8.6 8.6-2.1 2.1M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z',
    screen: 'M3 5.5h18v13H3zM8 21h8M12 18.5V21',
    map: 'M12 21s7-6.1 7-12a7 7 0 1 0-14 0c0 5.9 7 12 7 12Z M12 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
    mic: 'M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3ZM5 11a7 7 0 0 0 14 0M12 18v3M9 21h6',
    weather: 'M7.5 18.5h9a4.5 4.5 0 0 0 .4-9 6 6 0 0 0-11.5 1.8 3.7 3.7 0 0 0 2.1 7.2Z M8 3.5v1M3.5 8h1M17.5 4.8l-.7.7',
    system: 'M8 3h8v18H8zM3 8h5M16 8h5M3 16h5M16 16h5M11 7h2M11 12h2M11 17h2',
    settings: 'M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4Z M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-1.6 2.8-.2-.1a1.7 1.7 0 0 0-1.8.3l-.2.1h-3.2l-.1-.2a1.7 1.7 0 0 0-1.6-1l-.3.1-2.8-1.6.1-.2a1.7 1.7 0 0 0-.3-1.8l-.1-.2v-3.2l.2-.1a1.7 1.7 0 0 0 1-1.6l-.1-.3 1.6-2.8.2.1a1.7 1.7 0 0 0 1.8-.3l.2-.1h3.2l.1.2a1.7 1.7 0 0 0 1.6 1l.3-.1 2.8 1.6-.1.2a1.7 1.7 0 0 0 .3 1.8l.1.2v3.2Z',
    spark: 'm12 2 1.8 6.2L20 10l-6.2 1.8L12 18l-1.8-6.2L4 10l6.2-1.8L12 2ZM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16Z',
  };
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={paths[name] ?? paths.spark} />
    </svg>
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
        <span className="sidebar-emblem" aria-hidden="true"><span>A</span><i /></span>
        <span className="sidebar-brand-copy"><b>AURA</b><small>INTELLIGENCE SYSTEM</small></span>
      </div>
      <div className="nav-caption">WORKSPACE <span>01</span></div>
      <nav className="side-nav" aria-label="Navegación principal">
        {visibleNavigation.map((item) => (
          <button
            key={item.id}
            className={`nav-item${active === item.id ? ' nav-item--active' : ''}`}
            onClick={() => onSelect(item.id)}
            aria-current={active === item.id ? 'page' : undefined}
            title={item.label}
          >
            <span className="nav-icon"><NavGlyph name={item.icon} /></span>
            <span className="nav-label">{item.label}</span>
            {active === item.id && <span className="nav-active-mark" />}
          </button>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <span className="sidebar-bottom-mark"><i /></span>
        <span className="sidebar-bottom-copy"><b>ENTORNO LOCAL</b><small>Privacidad activa</small></span>
        <strong>01</strong>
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
      if (typeof unsubscribePartial === 'function') unsubscribePartial();
      if (typeof unsubscribeCommand === 'function') unsubscribeCommand();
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
  callState,
  onOpenChat,
  onOpenTasks,
  onOpenSystem,
  onOpenSettings,
  preferences,
  voiceIdentity,
  systemError,
}: {
  state: DesktopState;
  message: string;
  systemMetrics: SystemMetrics | null;
  telemetryHistory: number[];
  lowPowerMode: boolean;
  animationStyle: DesktopPreferences['animationStyle'];
  callState: VoiceCallState;
  onOpenChat: () => void;
  onOpenTasks: () => void;
  onOpenSystem: () => void;
  onOpenSettings: () => void;
  preferences: DesktopPreferences;
  voiceIdentity: VoiceIdentityStatus;
  systemError: string;
}) {
  const [callPending, setCallPending] = useState(false);
  const [callError, setCallError] = useState('');
  const assistantPhase = useConversationStore((store) => store.phase);
  const callActive = callState !== 'inactive';

  return (
    <div className="aura-dashboard">
      <section className="dashboard-intro">
        <div className="dashboard-intro-copy">
          <p className="eyebrow"><span className="eyebrow-line" /> AURA INTELLIGENCE <span className="eyebrow-divider">/</span> CENTRO DE MANDO</p>
          <h2>Buenas. <span>¿Qué hacemos hoy?</span></h2>
          <p>Tu espacio de control personal, listo cuando lo necesites.</p>
        </div>
        <div className="dashboard-intro-clock"><HomeClock seconds /><span>HORA LOCAL · SESIÓN SEGURA</span></div>
      </section>

      <DashboardOperations
        state={state}
        systemMetrics={systemMetrics}
        systemError={systemError}
        telemetryHistory={telemetryHistory}
        callState={callState}
        preferences={preferences}
        voiceIdentity={voiceIdentity}
        message={message}
        onOpenChat={onOpenChat}
        onOpenTasks={onOpenTasks}
        onOpenSystem={onOpenSystem}
        onOpenSettings={onOpenSettings}
      >
      <section className="dashboard-command-grid">
        <article className="core-console">
          <header className="core-console-header">
            <div className="core-title"><span className="core-index">01</span><div><small>AURA CORE</small><h3>Núcleo de asistencia</h3></div></div>
            <span className={`core-status ${callActive || state.microphone === 'listening' ? 'is-active' : ''}`}><i /> {callActive ? 'SESIÓN ACTIVA' : state.microphone === 'listening' ? 'AURA ACTIVA' : state.microphone === 'starting' ? 'INICIANDO SISTEMA' : state.microphone === 'unavailable' ? 'REVISAR AUDIO' : 'MICRÓFONO EN PAUSA'}</span>
          </header>
          <div className={`core-visual core-visual--${assistantPhase}`}>
            <div className="core-grid-lines" aria-hidden="true" />
            <div className="core-coordinate core-coordinate--left">AURA / CORE-01<br /><b>ENCRYPTED · LOCAL</b></div>
            <div className="core-coordinate core-coordinate--right">VOICE CHANNEL<br /><b>{state.microphone === 'muted' ? 'MUTED' : state.microphone.toUpperCase()}</b></div>
            <div className="core-orbit core-orbit--one" /><div className="core-orbit core-orbit--two" />
            <Reactor key={animationStyle} lowPower={lowPowerMode} style={animationStyle} />
            <div className="core-readout"><i /><span>{assistantPhase === 'idle' ? 'EN ESPERA' : assistantPhase === 'listening' ? 'ESCUCHANDO' : assistantPhase === 'thinking' ? 'PROCESANDO' : 'RESPONDIENDO'}</span></div>
            <span className="core-scanline" aria-hidden="true" />
          </div>
          <footer className="core-console-footer">
            <div className="core-footnote"><span className="core-footnote-mark">A</span><span><b>{assistantPhase === 'idle' ? 'A tu disposición' : assistantPhase === 'listening' ? 'Te estoy escuchando' : assistantPhase === 'thinking' ? 'Estoy analizando tu solicitud' : 'Preparando una respuesta'}</b><small>Habla con Aura o envía un mensaje seguro.</small></span></div>
            <div className="core-actions">
              <button className="core-action-primary" onClick={onOpenChat}><NavGlyph name="chat" /><span>Iniciar conversación</span><b>↗</b></button>
              <button className={`core-action-mic ${state.microphone === 'muted' ? 'is-muted' : ''}`} onClick={() => void window.aura.setMicrophoneMuted(state.microphone !== 'muted')} aria-label={state.microphone === 'muted' ? 'Activar micrófono' : 'Silenciar micrófono'} title={state.microphone === 'muted' ? 'Activar micrófono' : 'Silenciar micrófono'}><NavGlyph name="mic" /></button>
            </div>
          </footer>
        </article>

        <div className="dashboard-intel-column">
          <article className="intel-card intel-card--activity">
            <header className="intel-heading"><div><small>SEÑAL RECIENTE</small><h3>Actividad</h3></div><span className="intel-time"><HomeClock /></span></header>
            <div className="intel-timeline">
              <div className="intel-event"><span className="intel-event-mark"><i /></span><div><b>Estado de Aura</b><p>{state.message}</p><small>AHORA · SISTEMA</small></div></div>
              <div className="intel-event intel-event--conversation"><span className="intel-event-mark"><i /></span><div><b>Conversación reciente</b><p><HomeActivityText message="Aún no hay actividad reciente." /></p><small>CANAL LOCAL</small></div></div>
            </div>
            <button className="intel-link" onClick={onOpenChat}>Abrir conversación <span>↗</span></button>
          </article>

          <article className="intel-card intel-card--actions">
            <header className="intel-heading"><div><small>OPERACIONES</small><h3>Accesos rápidos</h3></div><span className="intel-index">02</span></header>
            <div className="intel-quick-actions">
              <button onClick={() => void window.aura.setMicrophoneMuted(state.microphone !== 'muted')}><span className="quick-action-icon"><NavGlyph name="mic" /></span><span><b>{state.microphone === 'muted' ? 'Activar micrófono' : 'Silenciar micrófono'}</b><small>Entrada de voz</small></span><i>↗</i></button>
              <button disabled={callPending} onClick={() => { const command = callActive ? 'termina la llamada' : 'inicia la llamada'; setCallPending(true); setCallError(''); void window.aura.sendConversation(command).catch((reason: unknown) => setCallError(reason instanceof Error ? reason.message : String(reason))).finally(() => setCallPending(false)); }}><span className="quick-action-icon quick-action-icon--violet"><NavGlyph name="chat" /></span><span><b>{callPending ? 'Conectando…' : callActive ? 'Finalizar llamada' : 'Abrir modo llamada'}</b><small>Audio en tiempo real</small></span><i>↗</i></button>
            </div>
            {callError && <p role="alert" className="tasks-error">{callError}</p>}
          </article>
          <MediaWidget />
        </div>
      </section>
      </DashboardOperations>

      <footer className="dashboard-footer-strip">
        <span><i /> ENLACE LOCAL CIFRADO</span><span>PRIVACIDAD POR DISEÑO</span><span>TELEMETRÍA EN TIEMPO REAL <b>·</b> {lowPowerMode ? 'BAJO CONSUMO' : 'NORMAL'}</span>
      </footer>
    </div>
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
    tareas: 'Tareas locales, Notion y TickTick unificadas en una vista verificable.',
    automatizaciones: 'Crea, revisa y pausa rutinas seguras. Las ejecuciones siguen sujetas a presencia, límites y permisos.',
    pantalla: 'Vista local y temporal de tu monitor o una ventana, sin guardar capturas ni usar tokens.',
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
  const [callState, setCallState] = useState<VoiceCallState>('inactive');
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
      const subscriptions = [
        unsubscribe,
        unsubscribeControlPanelOpen,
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
                <span className={`titlebar-status${systemError ? ' titlebar-status--error' : systemMetrics?.online === false ? ' titlebar-status--offline' : ''}`}>
                  <i /> {systemError ? 'TELEMETRÍA NO DISP.' : systemMetrics ? (systemMetrics.online ? 'SERVICIOS EN LÍNEA' : 'MODO SIN RED') : 'RUNTIME LOCAL'}
                </span>
          </div>
          <WindowControls />
        </header>
        <div className="content">
          {activeSection !== 'inicio' && (
            <div className="page-heading">
              <div>
                <p className="eyebrow">AURA PERSONAL INTELLIGENCE <span>/</span> MÓDULO</p>
                <h1>{sectionTitles[activeSection]}</h1>
              </div>
              <div className="heading-time">
                <HomeClock seconds />
              </div>
            </div>
          )}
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
                    callState={callState}
                    message={message}
                    systemMetrics={systemMetrics}
                    telemetryHistory={telemetryHistory}
                    lowPowerMode={preferences.lowPowerMode}
                    animationStyle={preferences.animationStyle}
                    preferences={preferences}
                    voiceIdentity={voiceIdentity}
                    systemError={systemError}
                    onOpenChat={() => setActiveSection('chat')}
                    onOpenTasks={() => setActiveSection('tareas')}
                    onOpenSystem={() => setActiveSection('sistema')}
                    onOpenSettings={() => setActiveSection('configuracion')}
                  />
                )
                : activeSection === 'chat'
                  ? <ChatView />
                : activeSection === 'tareas'
                  ? <TasksView />
                  : activeSection === 'automatizaciones'
                    ? <AutomationView />
                  : activeSection === 'pantalla'
                    ? <ScreenView />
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

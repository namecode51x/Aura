import { useEffect, useState } from 'react';
import type { DesktopPreferences, PresenceState } from '../../electron/shared';

export type Section =
  | 'inicio'
  | 'chat'
  | 'tareas'
  | 'lanzadera'
  | 'automatizaciones'
  | 'pantalla'
  | 'mapa'
  | 'clima'
  | 'sistema'
  | 'configuracion'
  | 'personalizacion';

export const navigation: { id: Section; label: string; icon: string }[] = [
  { id: 'inicio', label: 'Inicio', icon: 'home' },
  { id: 'chat', label: 'Conversación', icon: 'chat' },
  { id: 'lanzadera', label: 'Lanzadera', icon: 'launch' },
  { id: 'tareas', label: 'Tareas', icon: 'tasks' },
  { id: 'automatizaciones', label: 'Automatizaciones', icon: 'automation' },
  { id: 'pantalla', label: 'Pantalla en vivo', icon: 'screen' },
  { id: 'mapa', label: 'Mapa', icon: 'map' },
  { id: 'clima', label: 'Clima', icon: 'weather' },
  { id: 'sistema', label: 'Sistema', icon: 'system' },
  { id: 'configuracion', label: 'Ajustes', icon: 'settings' },
  { id: 'personalizacion', label: 'Personalizar', icon: 'spark' },
];

export const sectionTitles: Record<Section, string> = {
  inicio: 'Centro de control',
  chat: 'Conversación',
  lanzadera: 'Lanzadera',
  tareas: 'Tareas e integraciones',
  automatizaciones: 'Centro de automatización',
  pantalla: 'Pantalla en vivo',
  mapa: 'Mapa en tiempo real',
  clima: 'Centro meteorológico',
  sistema: 'Estado del sistema',
  configuracion: 'Configuración',
  personalizacion: 'Personalización avanzada',
};

export function NavGlyph({ name }: { name: string }) {
  const paths: Record<string, string> = {
    home: 'M3.5 10.5 12 3l8.5 7.5M5.5 9v11h13V9M9 20v-6h6v6',
    chat: 'M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l-2 2v-6a7.5 7.5 0 1 1 17-3.5Z M7.5 10h9M7.5 14h6',
    launch: 'M12 3.5 14 9l5.5 2-5.5 2-2 5.5-2-5.5L4.5 11 10 9l2-5.5ZM18 15.5l.8 2.2 2.2.8-2.2.8L18 21.5l-.8-2.2-2.2-.8 2.2-.8.8-2.2Z',
    tasks: 'm4 12 5 5L20 6M4 4h4M4 20h4',
    automation: 'M12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1m0-12.8-2.1 2.1m-8.6 8.6-2.1 2.1M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z',
    screen: 'M3 5.5h18v13H3zM8 21h8M12 18.5V21',
    map: 'M12 21s7-6.1 7-12a7 7 0 1 0-14 0c0 5.9 7 12 7 12Z M12 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
    mic: 'M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3ZM5 11a7 7 0 0 0 14 0M12 18v3M9 21h6',
    weather: 'M7.5 18.5h9a4.5 4.5 0 0 0 .4-9 6 6 0 0 0-11.5 1.8 3.7 3.7 0 0 0 2.1 7.2Z M8 3.5v1M3.5 8h1M17.5 4.8l-.7.7',
    system: 'M8 3h8v18H8zM3 8h5M16 8h5M3 16h5M16 16h5M11 7h2M11 12h2M11 17h2',
    settings: 'M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4Z M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-1.6 2.8-.2-.1a1.7 1.7 0 0 0-1.8.3l-.2.1h-3.2l-.1-.2a1.7 1.7 0 0 0-1.6-1l-.3.1-2.8-1.6.1-.2a1.7 1.7 0 0 0-.3-1.8l-.1-.2v-3.2l.2-.1a1.7 1.7 0 0 0 1-1.6l-.1-.3 1.6-2.8.2.1a1.7 1.7 0 0 0 1.8-.3l.2-.1h3.2l.1.2a1.7 1.7 0 0 0 1.6 1l.3-.1 2.8 1.6-.1.2a1.7 1.7 0 0 0 .3 1.8l.1.2v3.2Z',
    spark: 'm12 2 1.8 6.2L20 10l-6.2 1.8L12 18l-1.8-6.2L4 10l6.2-1.8L12 2ZM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16Z',
    palette: 'M4 12h6M7 9v6M14 12h6',
  };
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={paths[name] ?? paths.spark} />
    </svg>
  );
}

export function WindowControls() {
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

export function HomeClock({ seconds = false }: { seconds?: boolean }) {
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

const presenceLabels: Record<PresenceState, string> = {
  ACTIVA: 'EN LÍNEA',
  ATENTA: 'ATENTA',
  DESCANSO: 'DESCANSO',
  'AUSENTE-TRABAJANDO': 'AUSENTE · TRABAJANDO',
  disabled: 'PRESENCIA APAGADA',
};

function presenceTone(presence: PresenceState, online: boolean | undefined, hasError: boolean): string {
  if (hasError || online === false) return 'offline';
  if (presence === 'ACTIVA' || presence === 'ATENTA') return 'active';
  if (presence === 'DESCANSO') return 'rest';
  if (presence === 'AUSENTE-TRABAJANDO') return 'away';
  return 'rest';
}

export function PresenceChip({
  presence,
  online,
  systemError,
}: {
  presence: PresenceState | null;
  online: boolean | undefined;
  systemError: string;
}) {
  const hasError = Boolean(systemError);
  const tone = presenceTone(presence ?? 'disabled', online, hasError);
  const label = systemError
    ? 'TELEMETRÍA NO DISP.'
    : online === false
      ? 'SIN RED'
      : presence
        ? presenceLabels[presence]
        : 'RUNTIME LOCAL';
  return (
    <span className={`presence-chip presence-chip--${tone}`} role="status" aria-live="polite">
      <i aria-hidden="true" /> {label}
    </span>
  );
}

export function Sidebar({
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

export function TitleBar({
  section,
  presence,
  online,
  systemError,
}: {
  section: Section;
  presence: PresenceState | null;
  online: boolean | undefined;
  systemError: string;
}) {
  return (
    <header className="titlebar">
      <div className="titlebar-drag">
        <span className="breadcrumb">AURA <i>/</i> {sectionTitles[section]}</span>
        <PresenceChip presence={presence} online={online} systemError={systemError} />
      </div>
      <WindowControls />
    </header>
  );
}

export function SectionLoading() {
  return (
    <div className="section-skeleton" role="status" aria-live="polite" aria-label="Cargando módulo">
      <span className="section-skeleton-block section-skeleton-block--wide" />
      <div className="section-skeleton-row">
        <span className="section-skeleton-block" />
        <span className="section-skeleton-block" />
        <span className="section-skeleton-block" />
      </div>
      <span className="section-skeleton-block section-skeleton-block--tall" />
    </div>
  );
}

import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type {
  DesktopPreferences,
  DesktopState,
  IntegrationTask,
  IntegrationTaskSnapshot,
  SystemMetrics,
  VoiceCallState,
  VoiceIdentityStatus,
} from '../../electron/shared';
import { useConversationStore } from './conversation-store';

type AssistantPhase = 'idle' | 'listening' | 'thinking' | 'speaking';
type SnapshotState = 'loading' | 'ready' | 'error';

const phaseLabels: Record<AssistantPhase, string> = {
  idle: 'En espera',
  listening: 'Escuchando',
  thinking: 'Procesando',
  speaking: 'Respondiendo',
};

const callLabels: Record<VoiceCallState, string> = {
  inactive: 'Sin llamada',
  waiting: 'Conectando',
  listening: 'Escuchando',
  thinking: 'Procesando voz',
  speaking: 'Respondiendo por voz',
  paused: 'Llamada en pausa',
};

const integrationLabels = [
  ['notion', 'Notion'],
  ['ticktick', 'TickTick'],
  ['gmail', 'Gmail'],
  ['google_calendar', 'Google Calendar'],
  ['github', 'GitHub'],
] as const;

function pendingCount(snapshot: IntegrationTaskSnapshot | null): number {
  return snapshot?.tasks.filter((task) => task.status === 'pending').length ?? 0;
}

function formatBytesAsGb(bytes: number): string {
  return `${(bytes / (1024 ** 3)).toFixed(1)} GB`;
}

function formatLastSync(timestamp: number | null | undefined): string {
  if (!timestamp) return 'Aún no sincronizado';
  return new Date(timestamp * 1000).toLocaleTimeString('es-CL', {
    hour: '2-digit',
    minute: '2-digit',
  });
}

function taskSourceLabel(task: IntegrationTask): string {
  return task.sources.map((source) => source === 'aura' ? 'AURA' : source.toUpperCase()).join(' · ');
}

export function DashboardOperations({
  children,
  state,
  systemMetrics,
  systemError,
  telemetryHistory,
  callState,
  preferences,
  voiceIdentity,
  message,
  onOpenChat,
  onOpenTasks,
  onOpenSystem,
  onOpenSettings,
}: {
  children: ReactNode;
  state: DesktopState;
  systemMetrics: SystemMetrics | null;
  systemError: string;
  telemetryHistory: number[];
  callState: VoiceCallState;
  preferences: DesktopPreferences;
  voiceIdentity: VoiceIdentityStatus;
  message: string;
  onOpenChat: () => void;
  onOpenTasks: () => void;
  onOpenSystem: () => void;
  onOpenSettings: () => void;
}) {
  const assistantPhase = useConversationStore((store) => store.phase);
  const messages = useConversationStore((store) => store.messages);
  const [snapshot, setSnapshot] = useState<IntegrationTaskSnapshot | null>(null);
  const snapshotRef = useRef<IntegrationTaskSnapshot | null>(null);
  const [snapshotState, setSnapshotState] = useState<SnapshotState>('loading');
  const [taskError, setTaskError] = useState('');
  const [syncing, setSyncing] = useState(false);
  const [pendingDelta, setPendingDelta] = useState<number | null>(null);
  const [voiceTestState, setVoiceTestState] = useState<'idle' | 'playing' | 'done' | 'error'>('idle');
  const [voiceTestError, setVoiceTestError] = useState('');

  const acceptSnapshot = (next: IntegrationTaskSnapshot) => {
    const previous = snapshotRef.current;
    if (previous) setPendingDelta(pendingCount(next) - pendingCount(previous));
    snapshotRef.current = next;
    setSnapshot(next);
    setSnapshotState('ready');
  };

  useEffect(() => {
    let active = true;
    void window.aura.getIntegrationTasks()
      .then((next) => {
        if (!active) return;
        acceptSnapshot(next);
        setTaskError('');
      })
      .catch((reason: unknown) => {
        if (!active) return;
        setSnapshotState('error');
        setTaskError(reason instanceof Error ? reason.message : 'No se pudo consultar la cola de tareas.');
      });
    return () => {
      active = false;
    };
  }, []);

  async function syncTasks() {
    setSyncing(true);
    setTaskError('');
    try {
      acceptSnapshot(await window.aura.syncIntegrationTasks());
    } catch (reason) {
      const detail = reason instanceof Error ? reason.message : 'La sincronización no terminó.';
      setTaskError(detail);
      if (!snapshotRef.current) setSnapshotState('error');
    } finally {
      setSyncing(false);
    }
  }

  async function testVoice() {
    setVoiceTestState('playing');
    setVoiceTestError('');
    try {
      await window.aura.testVoice();
      setVoiceTestState('done');
      window.setTimeout(() => setVoiceTestState('idle'), 2200);
    } catch (reason) {
      setVoiceTestState('error');
      setVoiceTestError(reason instanceof Error ? reason.message : 'No se pudo iniciar la prueba de voz.');
    }
  }

  const pendingTasks = snapshot?.tasks.filter((task) => task.status === 'pending') ?? [];
  const connectedServices = snapshot
    ? integrationLabels.filter(([service]) => snapshot.integrations[service].connected).length
    : null;
  const cpuDelta = telemetryHistory.length > 1
    ? telemetryHistory[telemetryHistory.length - 1] - telemetryHistory[telemetryHistory.length - 2]
    : null;
  const phaseLabel = callState !== 'inactive' ? callLabels[callState] : phaseLabels[assistantPhase];
  const agentBusy = assistantPhase !== 'idle' || callState !== 'inactive';
  const latestMessage = messages.at(-1)?.text || 'Sin mensajes recientes en esta sesión.';
  const memoryPercent = systemMetrics?.memory.usage;
  const memoryUsed = systemMetrics ? formatBytesAsGb(systemMetrics.memory.used) : '—';
  const memoryTotal = systemMetrics ? formatBytesAsGb(systemMetrics.memory.total) : '—';
  const providerLabel = preferences.aiProvider === 'local'
    ? `Modelo local · ${preferences.localModel}`
    : preferences.aiProvider === 'groq'
      ? `Groq · ${preferences.groqModel}`
      : `OpenRouter · ${preferences.openrouterModel}`;
  const engineLabel = preferences.voiceEngine === 'edge'
    ? 'Edge TTS'
    : preferences.voiceEngine === 'kokoro'
      ? 'Kokoro local'
      : 'Windows SAPI';
  const microphoneLabel = {
    starting: 'Iniciando',
    listening: 'Disponible',
    muted: 'Silenciado',
    unavailable: 'No disponible',
  }[state.microphone];
  const identityLabel = {
    'not-enrolled': 'Sin enrolar',
    enrolling: 'Registro en curso',
    enrolled: 'Voz registrada',
    verifying: 'Verificando',
    locked: 'Aura bloqueada',
    unavailable: 'No disponible',
    error: 'Revisar estado',
  }[voiceIdentity.state];

  return (
    <>
      {children}

      <section className="dashboard-priority-strip" aria-label="Métricas prioritarias">
        <article className="priority-card priority-card--system">
          <header className="priority-card-heading">
            <span className="priority-index">01</span>
            <div><small>SALUD DEL SISTEMA</small><h3>Recursos locales</h3></div>
            <span className={`module-status${systemError ? ' module-status--error' : systemMetrics?.online ? ' module-status--ok' : ' module-status--loading'}`}>
              <i />{systemError ? 'ERROR' : systemMetrics ? (systemMetrics.online ? 'EN LÍNEA' : 'SIN CONEXIÓN') : 'LEYENDO'}
            </span>
          </header>
          <div className="priority-dual-metric">
            <div>
              <span className="priority-value">{systemMetrics ? `${Math.round(systemMetrics.cpu.usage)}%` : '—'}</span>
              <small>CPU <span>· {systemMetrics?.cpu.cores ?? '—'} núcleos</span></small>
            </div>
            <div>
              <span className="priority-value">{memoryPercent == null ? '—' : `${Math.round(memoryPercent)}%`}</span>
              <small>RAM <span>· {memoryUsed} / {memoryTotal}</span></small>
            </div>
          </div>
          <footer className="priority-card-foot">
            <span className="priority-sparkline" aria-hidden="true">
              {telemetryHistory.slice(-12).map((value, index) => (
                <i key={`${index}-${telemetryHistory.length}`} style={{ height: `${Math.max(12, Math.min(100, value))}%` }} />
              ))}
            </span>
            <span className="priority-comparison">
              {cpuDelta == null
                ? 'Esperando comparación'
                : `${cpuDelta > 0 ? '+' : ''}${cpuDelta.toFixed(1)} pp CPU vs. lectura previa`}
            </span>
            <button type="button" className="module-link" onClick={onOpenSystem}>Detalle <span aria-hidden="true">↗</span></button>
          </footer>
        </article>

        <article className="priority-card priority-card--agent">
          <header className="priority-card-heading">
            <span className="priority-index">02</span>
            <div><small>AGENTE PRINCIPAL</small><h3>Aura Core</h3></div>
            <span className={`module-status${agentBusy ? ' module-status--running' : ' module-status--idle'}`}>
              <i />{agentBusy ? 'EJECUTANDO' : 'EN ESPERA'}
            </span>
          </header>
          <div className="priority-agent-state">
            <span className={`agent-state-mark${agentBusy ? ' is-running' : ''}`} aria-hidden="true"><i /></span>
            <div><b>{phaseLabel}</b><small>Runtime principal · ejecución local</small></div>
          </div>
          <footer className="priority-card-foot">
            <span className="priority-comparison">Sin agentes secundarios configurados</span>
            <button type="button" className="module-link" onClick={onOpenChat}>Abrir chat <span aria-hidden="true">↗</span></button>
          </footer>
        </article>

        <article className="priority-card priority-card--queue">
          <header className="priority-card-heading">
            <span className="priority-index">03</span>
            <div><small>COLA DE TAREAS</small><h3>Pendientes</h3></div>
            <span className={`module-status${snapshotState === 'error' ? ' module-status--error' : snapshotState === 'loading' ? ' module-status--loading' : pendingTasks.some((task) => task.needsRetry) ? ' module-status--attention' : ' module-status--ok'}`}>
              <i />{snapshotState === 'error' ? 'ERROR' : snapshotState === 'loading' ? 'LEYENDO' : pendingTasks.some((task) => task.needsRetry) ? 'ATENCIÓN' : 'ACTUAL'}
            </span>
          </header>
          <div className="priority-queue-value">
            <span className="priority-value">{snapshotState === 'ready' ? pendingTasks.length : '—'}</span>
            <small>tareas abiertas</small>
          </div>
          <footer className="priority-card-foot">
            <span className="priority-comparison">
              {snapshotState === 'error'
                ? 'No se pudo leer la cola'
                : pendingDelta == null
                  ? `${snapshot?.tasks.length ?? '—'} tareas en total`
                  : `${pendingDelta > 0 ? '+' : ''}${pendingDelta} vs. lectura anterior`}
            </span>
            <button type="button" className="module-link" onClick={onOpenTasks}>Ver cola <span aria-hidden="true">↗</span></button>
          </footer>
        </article>
      </section>

      <details className="dashboard-more">
        <summary>Más detalles del sistema</summary>
      <section className="dashboard-module-section" aria-labelledby="dashboard-modules-title">
        <header className="dashboard-module-section-heading">
          <div><p className="eyebrow"><span className="eyebrow-line" /> TELEMETRÍA Y OPERACIONES</p><h2 id="dashboard-modules-title">Módulos del sistema</h2></div>
          <span className="module-section-note">DATOS LOCALES · ESTADO ACTUAL</span>
        </header>

        <div className="dashboard-module-grid">
          <article className="dashboard-module-card module-card--agent">
            <ModuleHeading index="A1" eyebrow="RUNTIME" title="Agentes activos" status={agentBusy ? 'running' : 'idle'} statusLabel={agentBusy ? 'EN EJECUCIÓN' : 'EN ESPERA'} />
            <div className="module-agent-row"><span className={`module-agent-orb${agentBusy ? ' is-running' : ''}`}><i /></span><div><b>Aura Core</b><small>{phaseLabel} · proceso principal</small></div></div>
            <div className="module-note">Este build opera con un único agente. No se muestran agentes secundarios ficticios.</div>
          </article>

          <article className="dashboard-module-card module-card--tasks">
            <ModuleHeading index="A2" eyebrow="OPERACIONES" title="Cola de tareas" status={snapshotState === 'loading' ? 'loading' : snapshotState === 'error' ? 'error' : pendingTasks.some((task) => task.needsRetry) ? 'attention' : 'ready'} statusLabel={snapshotState === 'loading' ? 'CARGANDO' : snapshotState === 'error' ? 'ERROR' : pendingTasks.some((task) => task.needsRetry) ? 'REVISAR' : `${pendingTasks.length} ABIERTAS`} />
            {snapshotState === 'loading' && <div className="module-skeleton-list" role="status" aria-label="Cargando tareas"><i /><i /><i /></div>}
            {snapshotState === 'error' && <div className="module-empty module-empty--error" role="alert"><b>No se pudo cargar la cola</b><small>{taskError || 'Comprueba la conexión local e inténtalo de nuevo.'}</small><button type="button" className="module-link" onClick={() => void syncTasks()}>Reintentar</button></div>}
            {snapshotState === 'ready' && pendingTasks.length === 0 && <div className="module-empty"><b>Sin tareas pendientes</b><small>Cuando Aura o una integración tengan trabajo abierto, aparecerá aquí.</small></div>}
            {snapshotState === 'ready' && pendingTasks.length > 0 && <div className="module-task-list">{pendingTasks.slice(0, 3).map((task) => <button type="button" className={`module-task-row${task.needsRetry ? ' is-attention' : ''}`} key={task.id} onClick={onOpenTasks}><span className="module-task-dot" /><span><b>{task.title}</b><small>{taskSourceLabel(task)}{task.dueDisplay ? ` · ${task.dueDisplay}` : ''}</small></span>{task.needsRetry && <em>REVISAR</em>}</button>)}</div>}
            {taskError && snapshotState === 'ready' && <p className="module-inline-error" role="status">Sincronización: {taskError}</p>}
            <footer className="module-card-footer"><span>Última sync · {formatLastSync(snapshot?.sync.lastSuccess)}</span><button type="button" className="module-link" disabled={syncing} onClick={() => void syncTasks()}>{syncing ? 'Sincronizando…' : 'Sincronizar'} <span aria-hidden="true">↻</span></button></footer>
          </article>

          <article className="dashboard-module-card module-card--logs">
            <ModuleHeading index="A3" eyebrow="EVENTOS" title="Logs en vivo" status="running" statusLabel="STREAM" />
            <DashboardLiveLog
              assistantPhase={assistantPhase}
              latestMessage={latestMessage}
              message={systemError || message}
              hasError={Boolean(systemError)}
            />
            <footer className="module-card-footer"><span>Eventos visibles de esta sesión</span><button type="button" className="module-link" onClick={onOpenChat}>Conversación <span aria-hidden="true">↗</span></button></footer>
          </article>

          <article className="dashboard-module-card module-card--usage">
            <ModuleHeading index="A4" eyebrow="MODELO" title="Tokens y costo" status="unavailable" statusLabel="SIN MEDICIÓN" />
            <div className="usage-provider"><span className="usage-provider-mark">LLM</span><div><b>{providerLabel}</b><small>Proveedor configurado</small></div></div>
            <div className="usage-metrics"><div><small>TOKENS</small><b>— <span>tokens</span></b></div><div><small>COSTO</small><b>— <span>USD</span></b></div></div>
            <p className="module-note">El cliente de escritorio aún no recibe el uso por petición; no se estiman cifras.</p>
          </article>

          <article className="dashboard-module-card module-card--access">
            <ModuleHeading index="A5" eyebrow="SEGURIDAD" title="Acceso y permisos" status={state.microphone === 'unavailable' || voiceIdentity.state === 'error' ? 'error' : voiceIdentity.state === 'locked' ? 'attention' : 'ready'} statusLabel={voiceIdentity.state === 'locked' ? 'DESBLOQUEO' : state.microphone === 'unavailable' ? 'AUDIO NO DISP.' : 'ESTADO LOCAL'} />
            <div className="module-state-list">
              <div><span>Canal de micrófono</span><b className={state.microphone === 'unavailable' ? 'text-state--error' : state.microphone === 'muted' ? 'text-state--attention' : ''}>{microphoneLabel}</b></div>
              <div><span>Identidad de voz</span><b className={voiceIdentity.state === 'locked' || voiceIdentity.state === 'error' ? 'text-state--attention' : ''}>{identityLabel}</b></div>
              <div><span>Protección local</span><b>{voiceIdentity.passwordConfigured ? 'Contraseña activa' : 'Sin contraseña'}</b></div>
            </div>
            <footer className="module-card-footer"><span>El estado no sustituye permisos de Windows</span><button type="button" className="module-link" onClick={onOpenSettings}>Ajustes <span aria-hidden="true">↗</span></button></footer>
          </article>

          <article className="dashboard-module-card module-card--integrations">
            <ModuleHeading index="A6" eyebrow="SERVICIOS" title="Integraciones" status={snapshotState === 'loading' ? 'loading' : snapshotState === 'error' ? 'error' : connectedServices === 0 ? 'disconnected' : 'ready'} statusLabel={snapshotState === 'loading' ? 'VERIFICANDO' : snapshotState === 'error' ? 'NO DISPONIBLE' : connectedServices === 0 ? 'DESCONECTADAS' : `${connectedServices ?? 0} CONECTADAS`} />
            {snapshotState === 'loading' && <div className="module-skeleton-list module-skeleton-list--short" role="status" aria-label="Consultando integraciones"><i /><i /></div>}
            {snapshotState === 'error' && <div className="module-empty module-empty--error" role="status"><b>Estado no disponible</b><small>{taskError}</small></div>}
            {snapshotState === 'ready' && snapshot && <div className="integration-list">{integrationLabels.map(([service, label]) => {
              const integration = snapshot.integrations[service];
              const connected = integration.connected;
              const configured = integration.configured;
              return <div className="integration-row" key={service}><i className={connected ? 'is-connected' : configured ? 'is-configured' : ''} /><span>{label}</span><small>{connected ? 'Conectada' : configured ? 'Configurada' : 'Desconectada'}</small></div>;
            })}</div>}
            <footer className="module-card-footer"><span>Conexiones reportadas por Aura</span><button type="button" className="module-link" onClick={onOpenSettings}>Gestionar <span aria-hidden="true">↗</span></button></footer>
          </article>

          <article className="dashboard-module-card module-card--voice">
            <ModuleHeading index="A7" eyebrow="AUDIO" title="Voz y TTS" status={state.microphone === 'unavailable' ? 'error' : state.microphone === 'muted' ? 'attention' : 'ready'} statusLabel={state.microphone === 'unavailable' ? 'NO DISPONIBLE' : state.microphone === 'muted' ? 'MIC. SILENCIADO' : 'LISTO'} />
            <div className="voice-engine-row"><span className="voice-engine-wave" aria-hidden="true"><i /><i /><i /><i /><i /></span><div><b>{engineLabel}</b><small>{preferences.voiceId || 'Voz del sistema'}</small></div></div>
            <div className="voice-meta"><span>{preferences.speechLanguage.toUpperCase()}</span><span>VELOCIDAD {preferences.speechRate.toFixed(2)}×</span><span>OVERLAY {preferences.speakingOverlayEnabled ? 'ON' : 'OFF'}</span></div>
            <button type="button" className="module-test-button" disabled={voiceTestState === 'playing'} onClick={() => void testVoice()}>{voiceTestState === 'playing' ? 'Reproduciendo prueba…' : voiceTestState === 'done' ? 'Prueba iniciada' : 'Probar voz'} <span aria-hidden="true">▶</span></button>
            {voiceTestError && <p className="module-inline-error" role="alert">{voiceTestError}</p>}
          </article>

          <article className="dashboard-module-card module-card--memory">
            <ModuleHeading index="A8" eyebrow="CONTEXTO" title="Memoria local" status="ready" statusLabel="SESIÓN ACTIVA" />
            <div className="memory-count"><b>{messages.length}</b><span>mensajes cargados</span></div>
            <div className="memory-meter" role="meter" aria-label="Mensajes cargados en el contexto de conversación" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(messages.length, 100)}><i style={{ width: `${Math.min(messages.length, 100)}%` }} /></div>
            <p className="module-note">El contador refleja el contexto disponible en esta sesión, no el total histórico almacenado.</p>
            <footer className="module-card-footer"><span>Contexto local · máximo visible 100</span><button type="button" className="module-link" onClick={onOpenChat}>Abrir chat <span aria-hidden="true">↗</span></button></footer>
          </article>
        </div>
      </section>
      </details>
    </>
  );
}

function DashboardLiveLog({
  assistantPhase,
  latestMessage,
  message,
  hasError,
}: {
  assistantPhase: AssistantPhase;
  latestMessage: string;
  message: string;
  hasError: boolean;
}) {
  const isStreaming = useConversationStore((store) => store.streamingText.length > 0);
  const [visibleStream, setVisibleStream] = useState('');

  useEffect(() => {
    if (!isStreaming) {
      setVisibleStream('');
      return undefined;
    }

    const syncLatestChunk = () => {
      setVisibleStream(useConversationStore.getState().streamingText);
    };
    syncLatestChunk();
    const timer = window.setInterval(syncLatestChunk, 240);
    return () => window.clearInterval(timer);
  }, [isStreaming]);

  return (
    <div className="module-log-list" aria-live="off">
      <p><time>AHORA</time><span className={`log-level${hasError ? ' log-level--error' : ''}`}>{hasError ? 'ERR' : 'SYS'}</span><span>{message}</span></p>
      <p><time>CHAT</time><span className="log-level">{assistantPhase === 'thinking' ? 'RUN' : 'MSG'}</span><span>{visibleStream || latestMessage}</span></p>
    </div>
  );
}

function ModuleHeading({
  index,
  eyebrow,
  title,
  status,
  statusLabel,
}: {
  index: string;
  eyebrow: string;
  title: string;
  status: 'running' | 'idle' | 'ready' | 'loading' | 'error' | 'attention' | 'disconnected' | 'unavailable';
  statusLabel: string;
}) {
  return (
    <header className="module-card-heading">
      <span className="module-card-index">{index}</span>
      <div><small>{eyebrow}</small><h3>{title}</h3></div>
      <span className={`module-status module-status--${status}`}><i />{statusLabel}</span>
    </header>
  );
}

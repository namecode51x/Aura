import { memo, useEffect, useRef, useState } from 'react';
import type {
  DesktopPreferences,
  DesktopState,
  PresenceState,
  SystemMetrics,
  VoiceCallState,
  VoiceIdentityStatus,
} from '../../electron/shared';
import { Reactor } from './Reactor';
import { MediaWidget } from './MediaWidget';
import { DashboardOperations } from './DashboardOperations';
import { HomeClock, NavGlyph, PresenceChip } from './Shell';
import { useConversationStore } from './conversation-store';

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

export const HomeView = memo(function HomeView({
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
  onOpenLaunchpad,
  preferences,
  voiceIdentity,
  systemError,
  presence,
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
  onOpenLaunchpad: () => void;
  preferences: DesktopPreferences;
  voiceIdentity: VoiceIdentityStatus;
  systemError: string;
  presence: PresenceState | null;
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
          <h2>Tu centro de control <span>para hoy</span></h2>
          <p>Asistencia local, contexto claro y acciones a tu alcance.</p>
        </div>
        <div className="dashboard-intro-clock">
          <HomeClock seconds />
          <PresenceChip presence={presence} online={systemMetrics?.online} systemError={systemError} />
        </div>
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
              <button onClick={onOpenLaunchpad}><span className="quick-action-icon"><NavGlyph name="launch" /></span><span><b>Abrir lanzadera</b><small>Apps y sitios · Ctrl+K</small></span><i>↗</i></button>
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
});

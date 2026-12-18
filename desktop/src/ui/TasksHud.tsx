import { useEffect, useMemo, useState, type CSSProperties } from 'react';
import type { TasksHudPayload, TasksHudTask } from '../../electron/shared';

/**
 * Ventana «Tareas de hoy». Aura la abre sola cuando le piden ver lo que hay
 * en TickTick; no es el panel de control. Todo lo que se muestra viene de las
 * tareas reales que TickTick devolvió; el reloj, la cuenta atrás y la línea
 * «ahora» se recalculan aquí cada segundo con la zona horaria de Aura.
 */

type RowState = 'overdue' | 'past' | 'next' | 'upcoming' | 'allday';

type Row =
  | { kind: 'group'; key: string; label: string; count: number; danger?: boolean }
  | { kind: 'task'; key: string; task: TasksHudTask; state: RowState }
  | { kind: 'now'; key: string };

const pad = (value: number) => String(value).padStart(2, '0');

function zoneClock(nowMs: number, offsetMinutes: number) {
  const shifted = new Date(nowMs + offsetMinutes * 60_000);
  return {
    hours: shifted.getUTCHours(),
    minutes: shifted.getUTCMinutes(),
    seconds: shifted.getUTCSeconds(),
  };
}

function span(milliseconds: number): string {
  const minutes = Math.round(Math.abs(milliseconds) / 60_000);
  if (minutes < 1) return 'ahora';
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours >= 24) {
    const days = Math.floor(hours / 24);
    return days === 1 ? '1 día' : `${days} días`;
  }
  const rest = minutes % 60;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

const DAY_NAMES: Record<number, string> = { 0: 'Hoy', 1: 'Mañana', 2: 'Pasado mañana' };

function buildRows(payload: TasksHudPayload, nowMs: number): Row[] {
  const overdue = payload.tasks.filter((task) => task.overdue);
  const byDay = new Map<number, TasksHudTask[]>();
  for (const task of payload.tasks) {
    if (task.overdue) continue;
    const list = byDay.get(task.dayOffset) ?? [];
    list.push(task);
    byDay.set(task.dayOffset, list);
  }
  const days = [...byDay.keys()].sort((a, b) => a - b);
  const showHeaders = overdue.length > 0 || days.length > 1;
  const rows: Row[] = [];

  if (overdue.length) {
    rows.push({ kind: 'group', key: 'g-overdue', label: 'Atrasadas', count: overdue.length, danger: true });
    for (const task of overdue) {
      rows.push({ kind: 'task', key: `t-${task.id}-${task.dueEpochMs}`, task, state: 'overdue' });
    }
  }

  let nextAssigned = false;
  for (const day of days) {
    const list = byDay.get(day) ?? [];
    if (showHeaders) {
      rows.push({ kind: 'group', key: `g-${day}`, label: DAY_NAMES[day] ?? `En ${day} días`, count: list.length });
    }
    const hasTimed = list.some((task) => !task.allDay);
    let nowPlaced = false;
    for (const task of list) {
      if (day === 0 && hasTimed && !nowPlaced && !task.allDay && task.dueEpochMs > nowMs) {
        rows.push({ kind: 'now', key: 'now' });
        nowPlaced = true;
      }
      let state: RowState;
      if (task.allDay) {
        state = 'allday';
      } else if (task.dueEpochMs <= nowMs) {
        state = 'past';
      } else if (!nextAssigned) {
        state = 'next';
        nextAssigned = true;
      } else {
        state = 'upcoming';
      }
      rows.push({ kind: 'task', key: `t-${task.id}-${task.dueEpochMs}`, task, state });
    }
    if (day === 0 && hasTimed && !nowPlaced) rows.push({ kind: 'now', key: 'now' });
  }
  return rows;
}

function overdueLabel(task: TasksHudTask): string {
  if (task.dayOffset === -1) return 'ayer';
  return `hace ${Math.abs(task.dayOffset)} días`;
}

function DayRing({ fraction, count, tick }: { fraction: number; count: number; tick: number }) {
  const radius = 44;
  const circumference = 2 * Math.PI * radius;
  const angle = fraction * 2 * Math.PI - Math.PI / 2;
  const dotX = 60 + radius * Math.cos(angle);
  const dotY = 60 + radius * Math.sin(angle);
  return (
    <div className="th-ring" role="img" aria-label={`${count} tareas pendientes; el día va al ${Math.round(fraction * 100)} por ciento`}>
      <svg viewBox="0 0 120 120" aria-hidden="true">
        <defs>
          <filter id="th-glow" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation="2.2" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
        </defs>
        <circle className="th-ring-ticks" cx="60" cy="60" r="56" />
        <circle className="th-ring-track" cx="60" cy="60" r={radius} />
        <circle
          className="th-ring-arc"
          cx="60" cy="60" r={radius}
          strokeDasharray={`${circumference * fraction} ${circumference}`}
          transform="rotate(-90 60 60)"
          filter="url(#th-glow)"
        />
        <circle className="th-ring-inner" cx="60" cy="60" r="35" />
        <circle className="th-ring-dot" cx={dotX} cy={dotY} r="3.4" filter="url(#th-glow)" key={tick} />
      </svg>
      <div className="th-ring-core">
        <b>{count}</b>
        <span>{count === 1 ? 'pendiente' : 'pendientes'}</span>
      </div>
    </div>
  );
}

function VoiceStrip({ read, speaking }: { read: 'read' | 'silent'; speaking: boolean }) {
  if (read === 'silent') {
    return (
      <div className="th-voice is-silent" role="status">
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 6h3l3-3v10L5 10H2zM11 5l4 6M15 5l-4 6" /></svg>
        <span>Solo en pantalla, sin voz</span>
      </div>
    );
  }
  return (
    <div className={`th-voice${speaking ? ' is-speaking' : ''}`} role="status">
      <span className="th-eq" aria-hidden="true"><i /><i /><i /><i /><i /></span>
      <span>{speaking ? 'Aura está leyendo' : 'Lectura en voz alta activada'}</span>
    </div>
  );
}

export function TasksHud() {
  const [payload, setPayload] = useState<TasksHudPayload | null>(null);
  const [speaking, setSpeaking] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [refreshes, setRefreshes] = useState(0);

  useEffect(() => {
    let active = true;
    void window.aura.getTasksHud().then((snapshot) => {
      if (!active) return;
      document.documentElement.style.setProperty('--cyan', snapshot.accentColor);
      setPayload(snapshot.payload);
      setSpeaking(snapshot.speaking);
    }).catch(() => undefined);
    const offPayload = window.aura.onTasksHud((next) => {
      setPayload(next);
      setRefreshes((count) => count + 1);
      setNow(Date.now());
    });
    const offSpeaking = window.aura.onTasksHudSpeaking(setSpeaking);
    return () => {
      active = false;
      offPayload();
      offSpeaking();
    };
  }, []);

  useEffect(() => {
    let timer: number | null = null;
    const start = () => {
      if (timer !== null) return;
      setNow(Date.now());
      timer = window.setInterval(() => setNow(Date.now()), 1000);
    };
    const stop = () => {
      if (timer === null) return;
      window.clearInterval(timer);
      timer = null;
    };
    const onVisibility = () => (document.hidden ? stop() : start());
    document.addEventListener('visibilitychange', onVisibility);
    if (!document.hidden) start();
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') void window.aura.closeTasksHud();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const rows = useMemo(() => (payload ? buildRows(payload, now) : []), [payload, now]);
  if (!payload) return null;

  const clock = zoneClock(now, payload.zoneOffsetMinutes);
  const fraction = (clock.hours * 3600 + clock.minutes * 60 + clock.seconds) / 86_400;
  const next = rows.find((row): row is Extract<Row, { kind: 'task' }> => row.kind === 'task' && row.state === 'next');
  const pendingCount = payload.total;
  const ageMs = now - payload.generatedAt;
  const updated = ageMs < 45_000 ? 'justo ahora' : `hace ${span(ageMs)}`;
  let rowIndex = 0;

  return (
    <div className="th-root">
      <section className="th-frame" aria-label={`Tareas de ${payload.label.toLowerCase()} en TickTick`}>
        <div className="th-glass">
          <header className="th-head">
            <DayRing fraction={fraction} count={pendingCount} tick={clock.minutes} />
            <div className="th-head-copy">
              <div className="th-clock" aria-label={`${pad(clock.hours)}:${pad(clock.minutes)}`}>
                {pad(clock.hours)}:{pad(clock.minutes)}<small>{pad(clock.seconds)}</small>
              </div>
              <div className="th-date">{payload.dateLabel}</div>
              <div className="th-chips">
                {payload.overdueCount > 0 && (
                  <span className="th-chip is-danger">
                    {payload.overdueCount === 1 ? '1 atrasada' : `${payload.overdueCount} atrasadas`}
                  </span>
                )}
                {next ? (
                  <span className="th-chip is-next">
                    Próxima en {span(next.task.dueEpochMs - now)}
                  </span>
                ) : pendingCount > 0 ? (
                  <span className="th-chip">Sin más horas por delante</span>
                ) : null}
              </div>
            </div>
            <button
              type="button"
              className="th-close"
              onClick={() => void window.aura.closeTasksHud()}
              aria-label="Cerrar ventana de tareas"
              title="Cerrar (Esc)"
            >
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 3.5l9 9M12.5 3.5l-9 9" /></svg>
            </button>
          </header>

          <VoiceStrip read={payload.read} speaking={speaking} />

          <div className="th-body">
            {rows.length === 0 ? (
              <div className="th-empty">
                <svg viewBox="0 0 48 48" aria-hidden="true"><circle cx="24" cy="24" r="17" /><path d="M16 25l6 6 11-13" /></svg>
                <b>Sin tareas para {payload.label.toLowerCase()}</b>
                <span>Si agregas una en TickTick, di «mira qué tenemos hoy» y la actualizo.</span>
              </div>
            ) : (
              <ul className="th-list" key={refreshes}>
                {rows.map((row) => {
                  const style = { '--i': rowIndex++ } as CSSProperties;
                  if (row.kind === 'group') {
                    return (
                      <li className={`th-group${row.danger ? ' is-danger' : ''}`} key={row.key} style={style}>
                        <span>{row.label}</span>
                        <em>{row.count}</em>
                      </li>
                    );
                  }
                  if (row.kind === 'now') {
                    return (
                      <li className="th-now" key={row.key} style={style} aria-label={`Ahora, ${pad(clock.hours)}:${pad(clock.minutes)}`}>
                        <span className="th-when">Ahora</span>
                        <i className="th-node" aria-hidden="true" />
                        <span className="th-now-line"><b>{pad(clock.hours)}:{pad(clock.minutes)}</b></span>
                      </li>
                    );
                  }
                  const { task, state } = row;
                  const relative = state === 'next'
                    ? `en ${span(task.dueEpochMs - now)}`
                    : state === 'past'
                      ? `hace ${span(now - task.dueEpochMs)}`
                      : state === 'overdue'
                        ? overdueLabel(task)
                        : '';
                  return (
                    <li className={`th-task is-${state}`} key={row.key} style={style}>
                      <span className="th-when">{task.time ?? 'Todo el día'}</span>
                      <i className="th-node" aria-hidden="true" />
                      <div className="th-card">
                        <div className="th-card-top">
                          <b>{task.title}</b>
                          {relative && <span className="th-rel">{relative}</span>}
                        </div>
                        {task.notes && <p>{task.notes}</p>}
                      </div>
                    </li>
                  );
                })}
                {payload.truncated > 0 && (
                  <li className="th-more" style={{ '--i': rowIndex } as CSSProperties}>
                    y {payload.truncated} más en TickTick
                  </li>
                )}
              </ul>
            )}
          </div>

          <footer className="th-foot">
            <span><i className="th-live" aria-hidden="true" />TickTick · actualizado {updated}</span>
            <span className="th-hint">Esc para cerrar</span>
          </footer>
        </div>
      </section>
    </div>
  );
}

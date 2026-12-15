import { useEffect, useMemo, useState } from 'react';
import type { IntegrationTask, IntegrationTaskSnapshot } from '../../electron/shared';

type TaskFilter = 'todos' | 'hoy' | 'pendientes' | 'completadas' | 'notion' | 'ticktick';

export function TasksView() {
  const [snapshot, setSnapshot] = useState<IntegrationTaskSnapshot | null>(null);
  const [filter, setFilter] = useState<TaskFilter>('pendientes');
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function refresh() {
    setBusy(true);
    setError('');
    try {
      setSnapshot(await window.aura.getIntegrationTasks());
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No pude cargar las tareas.');
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, 30_000);
    const onVisibility = () => {
      if (!document.hidden) void refresh();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  async function synchronize() {
    setBusy(true);
    setError('');
    try {
      setSnapshot(await window.aura.syncIntegrationTasks());
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : 'La sincronización no terminó.';
      await refresh();
      setError(message);
    } finally {
      setBusy(false);
    }
  }

  async function complete(task: IntegrationTask) {
    setBusy(true);
    setError('');
    try {
      setSnapshot(await window.aura.completeIntegrationTask(task.id));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No pude completar la tarea.');
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  const filtered = useMemo(() => {
    const today = new Date();
    const todayKey = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
    const needle = query.trim().toLocaleLowerCase();
    return (snapshot?.tasks ?? []).filter((task) => {
      if (filter === 'pendientes' && task.status !== 'pending') return false;
      if (filter === 'completadas' && task.status !== 'completed') return false;
      if (filter === 'notion' && !task.sources.includes('notion')) return false;
      if (filter === 'ticktick' && !task.sources.includes('ticktick')) return false;
      if (filter === 'hoy') {
        if (task.status !== 'pending' || !task.dueUtc) return false;
        const due = new Date(task.dueUtc);
        if (Number.isNaN(due.getTime())) return false;
        const dueKey = `${due.getFullYear()}-${String(due.getMonth() + 1).padStart(2, '0')}-${String(due.getDate()).padStart(2, '0')}`;
        if (dueKey !== todayKey) return false;
      }
      if (needle && !`${task.title} ${task.description} ${task.project}`.toLocaleLowerCase().includes(needle)) return false;
      return true;
    });
  }, [snapshot, filter, query]);

  const lastSuccess = snapshot?.sync.lastSuccess
    ? new Date(snapshot.sync.lastSuccess * 1000).toLocaleString()
    : 'Todavía no sincronizado';

  return (
    <section className="tasks-view hud-panel" aria-label="Tareas e integraciones">
      <header className="tasks-toolbar">
        <div className="tasks-search">
          <span aria-hidden="true">⌕</span>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Buscar tareas..."
            aria-label="Buscar tareas"
          />
        </div>
        <button type="button" className="tasks-sync" disabled={busy} onClick={() => void synchronize()}>
          {busy ? 'SINCRONIZANDO' : 'SINCRONIZAR AHORA'}
        </button>
      </header>

      <nav className="tasks-filters" aria-label="Filtros de tareas">
        {([
          ['todos', 'TODAS'],
          ['hoy', 'HOY'],
          ['pendientes', 'PENDIENTES'],
          ['completadas', 'COMPLETADAS'],
          ['notion', 'NOTION'],
          ['ticktick', 'TICKTICK'],
        ] as [TaskFilter, string][]).map(([id, label]) => (
          <button
            type="button"
            key={id}
            className={filter === id ? 'is-active' : ''}
            onClick={() => setFilter(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      <div className="tasks-status">
        <span><i className={snapshot?.integrations.notion.connected ? 'is-on' : ''} /> NOTION</span>
        <span><i className={snapshot?.integrations.ticktick.connected ? 'is-on' : ''} /> TICKTICK</span>
        <small>Última sincronización: {lastSuccess}</small>
      </div>

      {error && <div className="tasks-error" role="alert">{error}</div>}
      {snapshot?.sync.lastError && (
        <div className="tasks-error" role="status">
          Último error de sincronización: {snapshot.sync.lastError}
        </div>
      )}

      <div className="tasks-list" aria-live="polite">
        {!snapshot && busy && (
          <div className="tasks-empty">Cargando tareas locales...</div>
        )}
        {snapshot && filtered.length === 0 && (
          <div className="tasks-empty">
            <span>✓</span>
            <b>Sin tareas en esta vista</b>
            <small>Las tareas aparecen al sincronizar o al crearlas desde Aura.</small>
          </div>
        )}
        {filtered.map((task) => (
          <article className={`task-row task-row--${task.status}`} key={task.id}>
            <button
              type="button"
              className="task-check"
              disabled={busy || task.status === 'completed'}
              onClick={() => void complete(task)}
              aria-label={task.status === 'completed' ? 'Tarea completada' : `Completar ${task.title}`}
            >
              {task.status === 'completed' ? '✓' : ''}
            </button>
            <div className="task-copy">
              <b>{task.title}</b>
              {task.description && <p>{task.description}</p>}
              <div className="task-meta">
                {task.sources.map((source) => (
                  <span className={`task-source task-source--${source}`} key={source}>
                    {source === 'aura' ? 'AURA' : source.toUpperCase()}
                  </span>
                ))}
                {task.dueDisplay && <span>{task.dueDisplay}</span>}
                {task.project && <span>{task.project}</span>}
              </div>
              {(task.needsRetry || task.lastError) && (
                <small className="task-error">Requiere atención: {task.lastError || 'sincronización pendiente'}</small>
              )}
            </div>
            {task.notionUrl && (
              <a className="task-open" href={task.notionUrl} target="_blank" rel="noreferrer">ABRIR</a>
            )}
          </article>
        ))}
      </div>
    </section>
  );
}

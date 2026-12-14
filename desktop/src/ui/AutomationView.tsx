import { useCallback, useEffect, useMemo, useState } from 'react';
import type {
  AutomationPreview,
  AutomationRoutine,
  AutomationRoutineDraft,
  AutomationSkill,
  AutomationSnapshot,
} from '../../electron/shared';

const statusLabels: Record<AutomationRoutine['status'], string> = {
  queued: 'EN COLA',
  running: 'EN CURSO',
  paused: 'PAUSADA',
  awaiting_approval: 'POR APROBAR',
  approval_pending: 'REVISIÓN',
  completed: 'COMPLETADA',
  failed: 'FALLÓ',
  blocked: 'BLOQUEADA',
  cancelled: 'CANCELADA',
};

function formatDate(timestamp: number | null): string {
  if (timestamp === null) return 'Sin ejecuciones todavía';
  return new Date(timestamp * 1000).toLocaleString('es-CL', {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}

function intervalLabel(seconds: number): string {
  const hours = Math.round(seconds / 3600);
  if (hours % 24 === 0) {
    const days = hours / 24;
    return `cada ${days} día${days === 1 ? '' : 's'}`;
  }
  return `cada ${hours} hora${hours === 1 ? '' : 's'}`;
}

function parseArguments(skill: AutomationSkill, values: Record<string, string | boolean>): Record<string, string | number | boolean> {
  const args: Record<string, string | number | boolean> = {};
  const required = new Set(skill.parameters.required);
  for (const [key, schema] of Object.entries(skill.parameters.properties)) {
    const raw = values[key];
    if (schema.type === 'integer' || schema.type === 'number') {
      if (raw === undefined || raw === '') {
        if (required.has(key)) throw new Error(`Completa «${key}».`);
        continue;
      }
      const number = Number(raw);
      if (!Number.isFinite(number)
        || (schema.type === 'integer' && !Number.isInteger(number))
        || (schema.minimum !== undefined && number < schema.minimum)
        || (schema.maximum !== undefined && number > schema.maximum)) {
        throw new Error(`El valor de «${key}» no está dentro del rango permitido.`);
      }
      args[key] = number;
      continue;
    }
    if (schema.type === 'boolean') {
      if (typeof raw === 'boolean') args[key] = raw;
      else if (required.has(key)) args[key] = false;
      continue;
    }
    if (typeof raw !== 'string' || !raw.trim()) {
      if (required.has(key)) throw new Error(`Completa «${key}».`);
      continue;
    }
    const value = raw.trim();
    if ((schema.minLength !== undefined && value.length < schema.minLength)
      || (schema.maxLength !== undefined && value.length > schema.maxLength)) {
      throw new Error(`Revisa la longitud de «${key}».`);
    }
    if (schema.enum && !schema.enum.includes(value)) {
      throw new Error(`El valor de «${key}» no está permitido.`);
    }
    args[key] = value;
  }
  return args;
}

function RoutineFields({
  skill,
  values,
  onChange,
}: {
  skill: AutomationSkill;
  values: Record<string, string | boolean>;
  onChange: (key: string, value: string | boolean) => void;
}) {
  const fields = Object.entries(skill.parameters.properties);
  if (fields.length === 0) {
    return <p className="automation-no-args">Esta rutina no necesita parámetros.</p>;
  }
  return (
    <div className="automation-fields">
      {fields.map(([key, schema]) => {
        const label = key.replace(/_/g, ' ');
        if (schema.enum) {
          return (
            <label className="automation-field" key={key}>
              <span>{label}{skill.parameters.required.includes(key) ? ' · requerido' : ''}</span>
              <select
                value={String(values[key] ?? '')}
                onChange={(event) => onChange(key, event.target.value)}
              >
                <option value="">Selecciona…</option>
                {schema.enum.map((option) => (
                  <option key={String(option)} value={String(option)}>{String(option)}</option>
                ))}
              </select>
              {schema.description && <small>{schema.description}</small>}
            </label>
          );
        }
        if (schema.type === 'boolean') {
          return (
            <label className="automation-field automation-field--check" key={key}>
              <input
                type="checkbox"
                checked={values[key] === true}
                onChange={(event) => onChange(key, event.target.checked)}
              />
              <span>{schema.description || label}</span>
            </label>
          );
        }
        const numeric = schema.type === 'integer' || schema.type === 'number';
        return (
          <label className="automation-field" key={key}>
            <span>{label}{skill.parameters.required.includes(key) ? ' · requerido' : ''}</span>
            <input
              type={numeric ? 'number' : 'text'}
              min={numeric ? schema.minimum : undefined}
              max={numeric ? schema.maximum : undefined}
              maxLength={numeric ? undefined : schema.maxLength}
              value={String(values[key] ?? '')}
              onChange={(event) => onChange(key, event.target.value)}
            />
            {schema.description && <small>{schema.description}</small>}
          </label>
        );
      })}
    </div>
  );
}

function RoutineCard({
  routine,
  busy,
  onPause,
  onResume,
  onDelete,
}: {
  routine: AutomationRoutine;
  busy: boolean;
  onPause: (jobId: number) => void;
  onResume: (jobId: number) => void;
  onDelete: (jobId: number) => void;
}) {
  const lastRun = routine.runs[0];
  return (
    <article className="automation-card">
      <header className="automation-card-header">
        <div>
          <p className="automation-kicker">#{routine.jobId} · {routine.skillId}</p>
          <h3>{routine.name}</h3>
        </div>
        <span className={`automation-status automation-status--${routine.status}`}>
          <i />{statusLabels[routine.status]}
        </span>
      </header>
      <p className="automation-action">{routine.actionSummary}</p>
      <div className="automation-meta">
        <span>{routine.repeatSeconds ? intervalLabel(routine.repeatSeconds) : 'Sin recurrencia'}</span>
        <span>{routine.runCount} ejecución{routine.runCount === 1 ? '' : 'es'}</span>
        <span>Próxima: {routine.status === 'paused' ? 'pausada' : formatDate(routine.nextRunAt)}</span>
      </div>
      <div className="automation-run">
        <b>Última ejecución</b>
        <span>{lastRun ? `${statusLabels[lastRun.status]} · ${formatDate(lastRun.startedAt)}` : 'Sin ejecuciones todavía'}</span>
        {routine.resultSummary && <p>{routine.resultSummary}</p>}
        {routine.lastError && <p className="automation-run-error">{routine.lastError}</p>}
      </div>
      {routine.runs.length > 1 && (
        <details className="automation-history">
          <summary>Historial reciente ({routine.runs.length})</summary>
          <ul>
            {routine.runs.slice(0, 5).map((run, index) => (
              <li key={`${routine.jobId}-${run.startedAt}-${index}`}>
                <span>{statusLabels[run.status]}</span>
                <time>{formatDate(run.startedAt)}</time>
                {run.errorCode && <small>{run.errorCode}</small>}
              </li>
            ))}
          </ul>
        </details>
      )}
      <footer className="automation-card-actions">
        {routine.status === 'paused' ? (
          <button type="button" disabled={busy} onClick={() => onResume(routine.jobId)}>Reanudar</button>
        ) : routine.status === 'queued' ? (
          <button type="button" disabled={busy} onClick={() => onPause(routine.jobId)}>Pausar</button>
        ) : null}
        <button
          className="automation-delete"
          type="button"
          disabled={busy}
          onClick={() => onDelete(routine.jobId)}
        >
          Eliminar…
        </button>
      </footer>
    </article>
  );
}

export function AutomationView() {
  const [snapshot, setSnapshot] = useState<AutomationSnapshot | null>(null);
  const [skillId, setSkillId] = useState('');
  const [routineName, setRoutineName] = useState('');
  const [intervalHours, setIntervalHours] = useState('24');
  const [argumentValues, setArgumentValues] = useState<Record<string, string | boolean>>({});
  const [preview, setPreview] = useState<AutomationPreview | null>(null);
  const [previewFingerprint, setPreviewFingerprint] = useState('');
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const selectedSkill = useMemo(
    () => snapshot?.skills.find((skill) => skill.skillId === skillId) ?? null,
    [snapshot, skillId],
  );

  const currentFingerprint = useCallback(() => JSON.stringify({
    name: routineName.trim(),
    skillId,
    argumentValues,
    intervalHours,
  }), [routineName, skillId, argumentValues, intervalHours]);

  const refresh = useCallback(async (showLoading = true) => {
    if (showLoading) setLoading(true);
    try {
      const next = await window.aura.getAutomationSnapshot();
      setSnapshot(next);
      setError('');
      setSkillId((current) => current && next.skills.some((skill) => skill.skillId === current)
        ? current
        : next.skills[0]?.skillId ?? '');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (showLoading) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => { void refresh(false); }, 30_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    const values: Record<string, string | boolean> = {};
    for (const [key, schema] of Object.entries(selectedSkill?.parameters.properties ?? {})) {
      if (schema.type === 'boolean') values[key] = false;
      else if (schema.enum?.length) values[key] = String(schema.enum[0]);
      else values[key] = '';
    }
    setArgumentValues(values);
    setPreview(null);
    setPreviewFingerprint('');
  }, [selectedSkill?.skillId]);

  async function perform(action: string, operation: () => Promise<AutomationSnapshot>) {
    setBusyAction(action);
    setError('');
    setNotice('');
    try {
      setSnapshot(await operation());
      setNotice(action);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusyAction('');
    }
  }

  function makeDraft(): AutomationRoutineDraft {
    if (!selectedSkill) throw new Error('Selecciona una acción segura para la rutina.');
    const hours = Number(intervalHours);
    if (!Number.isInteger(hours) || hours < 1 || hours > 720) {
      throw new Error('El intervalo debe estar entre 1 hora y 30 días.');
    }
    if (!routineName.trim()) throw new Error('Escribe un nombre para la rutina.');
    return {
      name: routineName.trim(),
      skillId: selectedSkill.skillId,
      arguments: parseArguments(selectedSkill, argumentValues),
      repeatSeconds: hours * 3600,
    };
  }

  async function previewRoutine() {
    setBusyAction('preview');
    setError('');
    setNotice('');
    try {
      const draft = makeDraft();
      const result = await window.aura.previewAutomation(draft);
      setPreview(result);
      setPreviewFingerprint(currentFingerprint());
    } catch (reason) {
      setPreview(null);
      setPreviewFingerprint('');
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusyAction('');
    }
  }

  async function createRoutine() {
    if (!preview || previewFingerprint !== currentFingerprint()) return;
    setBusyAction('create');
    setError('');
    setNotice('');
    try {
      setSnapshot(await window.aura.createAutomation(makeDraft()));
      setPreview(null);
      setPreviewFingerprint('');
      setRoutineName('');
      setNotice('Rutina guardada. Su primera ejecución será después del intervalo.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusyAction('');
    }
  }

  const setField = (key: string, value: string | boolean) => {
    setArgumentValues((current) => ({ ...current, [key]: value }));
  };

  const routines = snapshot?.routines ?? [];
  const previewIsCurrent = Boolean(preview && previewFingerprint === currentFingerprint());

  return (
    <section className="automation-view">
      <header className="automation-intro hud-panel">
        <div>
          <p className="eyebrow">AURA AUTOMATION <span>/</span> CONTROL LOCAL</p>
          <h2>Rutinas seguras, bajo tu control.</h2>
          <p>Configura acciones verificadas, revisa su historial y pausa la cola cuando quieras.</p>
        </div>
        <button type="button" className="automation-refresh" disabled={loading} onClick={() => void refresh()}>
          {loading ? 'CARGANDO…' : 'ACTUALIZAR'}
        </button>
      </header>

      <div className={`automation-system-state${snapshot?.paused ? ' is-paused' : ''}`} role="status" aria-live="polite">
        <span><i />{snapshot?.paused ? 'COLA PAUSADA' : snapshot?.enabled ? 'COLA DISPONIBLE' : 'COLA DESACTIVADA'}</span>
        <p>
          Las rutinas solo comienzan en AUSENTE-TRABAJANDO. Pausar la cola impide
          nuevas ejecuciones; una acción ya iniciada puede terminar.
          {snapshot?.presenceMode && ` Estado actual: ${snapshot.presenceMode.replace(/_/g, ' ')}.`}
        </p>
        {snapshot && (
          <button
            type="button"
            disabled={Boolean(busyAction) || !snapshot.enabled}
            onClick={() => void perform(
              snapshot.paused ? 'Cola reanudada.' : 'Nuevas ejecuciones pausadas.',
              () => snapshot.paused
                ? window.aura.resumeAllAutomations()
                : window.aura.pauseAllAutomations(),
            )}
          >
            {snapshot.paused ? 'Reanudar cola' : 'Pausar nuevas ejecuciones'}
          </button>
        )}
      </div>

      {error && <p className="automation-feedback automation-feedback--error" role="alert">{error}</p>}
      {notice && <p className="automation-feedback" role="status">{notice}</p>}

      <div className="automation-layout">
        <section className="automation-builder hud-panel" aria-labelledby="automation-create-title">
          <p className="automation-kicker">NUEVA RUTINA · BAJO RIESGO</p>
          <h3 id="automation-create-title">Preparar automatización</h3>
          <p className="automation-builder-help">
            Solo aparecen acciones locales o de lectura aprobadas para ejecución recurrente.
            La primera ejecución espera el intervalo completo.
          </p>
          <label className="automation-field">
            <span>Nombre de la rutina</span>
            <input
              type="text"
              maxLength={60}
              value={routineName}
              onChange={(event) => setRoutineName(event.target.value)}
              placeholder="Ej.: revisar pendientes del día"
            />
          </label>
          <label className="automation-field">
            <span>Acción permitida</span>
            <select value={skillId} onChange={(event) => setSkillId(event.target.value)}>
              {(snapshot?.skills ?? []).map((skill) => (
                <option key={skill.skillId} value={skill.skillId}>{skill.name}</option>
              ))}
            </select>
          </label>
          {selectedSkill && (
            <>
              <p className="automation-skill-description">{selectedSkill.description}</p>
              <RoutineFields skill={selectedSkill} values={argumentValues} onChange={setField} />
              <label className="automation-field">
                <span>Frecuencia · de 1 hora a 30 días</span>
                <div className="automation-interval">
                  <input
                    type="number"
                    min={1}
                    max={720}
                    step={1}
                    value={intervalHours}
                    onChange={(event) => setIntervalHours(event.target.value)}
                  />
                  <span>horas</span>
                </div>
              </label>
              <div className="automation-actions">
                <button type="button" disabled={Boolean(busyAction)} onClick={() => void previewRoutine()}>
                  {busyAction === 'preview' ? 'REVISANDO…' : 'PREVISUALIZAR'}
                </button>
                {previewIsCurrent && (
                  <button type="button" disabled={Boolean(busyAction)} onClick={() => void createRoutine()}>
                    {busyAction === 'create' ? 'GUARDANDO…' : 'CONFIRMAR Y GUARDAR'}
                  </button>
                )}
              </div>
            </>
          )}
          {preview && previewIsCurrent && (
            <div className="automation-preview" role="status">
              <b>Revisa antes de guardar</b>
              <span>{preview.skill_name} · {intervalLabel(preview.repeat_seconds)}</span>
              <p>{preview.action_summary}</p>
              <small>
                {preview.network_domains.length
                  ? `Conexiones declaradas: ${preview.network_domains.join(', ')}`
                  : 'No declara acceso a red.'}
                {' '}La primera ejecución será después del intervalo y requiere
                que Aura esté en AUSENTE-TRABAJANDO.
              </small>
            </div>
          )}
        </section>

        <section className="automation-routines" aria-labelledby="automation-list-title">
          <header className="automation-list-header">
            <div>
              <p className="automation-kicker">ESTADO Y RESULTADOS</p>
              <h3 id="automation-list-title">Tus rutinas <span>{routines.length}</span></h3>
            </div>
          </header>
          {loading && !snapshot ? (
            <div className="automation-empty" role="status">Conectando con el controlador local…</div>
          ) : routines.length === 0 ? (
            <div className="automation-empty">
              <b>Aún no hay rutinas</b>
              <span>Previsualiza una acción segura para revisar exactamente qué hará Aura.</span>
            </div>
          ) : (
            <div className="automation-cards">
              {routines.map((routine) => (
                <RoutineCard
                  key={routine.jobId}
                  routine={routine}
                  busy={Boolean(busyAction)}
                  onPause={(jobId) => void perform('Rutina pausada.', () => window.aura.pauseAutomation(jobId))}
                  onResume={(jobId) => void perform('Rutina reanudada.', () => window.aura.resumeAutomation(jobId))}
                  onDelete={(jobId) => {
                    setBusyAction('delete');
                    setError('');
                    setNotice('');
                    void window.aura.deleteAutomation(jobId).then((result) => {
                      setSnapshot(result.snapshot);
                      setNotice(result.deleted ? 'Rutina eliminada.' : 'No se eliminó la rutina.');
                    }).catch((reason: unknown) => {
                      setError(reason instanceof Error ? reason.message : String(reason));
                    }).finally(() => setBusyAction(''));
                  }}
                />
              ))}
            </div>
          )}
        </section>
      </div>
    </section>
  );
}

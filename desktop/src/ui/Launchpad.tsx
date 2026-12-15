import { useEffect, useMemo, useState } from 'react';
import type { LaunchApp, LaunchpadSnapshot } from '../../electron/shared';

function initial(name: string): string {
  const trimmed = name.trim();
  return trimmed ? trimmed.slice(0, 1) : '?';
}

export function Launchpad() {
  const [snapshot, setSnapshot] = useState<LaunchpadSnapshot | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [notice, setNotice] = useState('');
  const [launching, setLaunching] = useState<string | null>(null);

  function load() {
    setState('loading');
    setError('');
    void window.aura.getLaunchpad()
      .then((next) => {
        setSnapshot(next);
        setState('ready');
        if (next.error) setError(next.error);
      })
      .catch((reason: unknown) => {
        setState('error');
        setError(reason instanceof Error ? reason.message : 'No se pudo leer el catálogo de aplicaciones.');
      });
  }

  useEffect(() => {
    load();
  }, []);

  const apps = useMemo(() => {
    const list = snapshot?.apps ?? [];
    const term = query.trim().toLowerCase();
    if (!term) return list;
    return list.filter((app) => app.name.toLowerCase().includes(term));
  }, [snapshot, query]);

  async function launch(app: LaunchApp) {
    setLaunching(app.id);
    setNotice('');
    setError('');
    try {
      await window.aura.launchApp(app.id, app.name);
      setNotice(`Aura está abriendo ${app.name}.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo abrir esa aplicación.');
    } finally {
      setLaunching(null);
    }
  }

  return (
    <section className="launchpad">
      <header className="launchpad-head">
        <div>
          <p className="eyebrow">AURA · LANZADERA</p>
          <h2>Abrir cualquier cosa</h2>
          <p>
            {state === 'loading'
              ? 'Indexando aplicaciones instaladas…'
              : `${apps.length} de ${snapshot?.apps.length ?? 0} destinos disponibles.`}
          </p>
        </div>
        <label className="launchpad-search">
          <span className="sr-only">Buscar una aplicación</span>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Buscar app instalada…"
            autoComplete="off"
            spellCheck={false}
          />
        </label>
      </header>

      {snapshot?.openAppsFull === false && (
        <p className="launchpad-note">
          El permiso para abrir cualquier app está apagado. Aura solo abre las aplicaciones
          del catálogo local y su lista permitida; las rutas fuera de esas listas se rechazan.
        </p>
      )}

      {error && <p className="launchpad-error" role="alert">{error}</p>}
      {notice && <p className="launchpad-toast" role="status">{notice}</p>}

      {state === 'loading' && (
        <div className="section-skeleton" role="status" aria-live="polite">
          <div className="section-skeleton-row">
            <span className="section-skeleton-block" />
            <span className="section-skeleton-block" />
            <span className="section-skeleton-block" />
          </div>
          <div className="section-skeleton-row">
            <span className="section-skeleton-block" />
            <span className="section-skeleton-block" />
            <span className="section-skeleton-block" />
          </div>
        </div>
      )}

      {state === 'ready' && apps.length === 0 && (
        <div className="launchpad-empty">
          <b>Sin resultados.</b>
          <p>
            {snapshot?.apps.length
              ? 'Ninguna aplicación coincide con la búsqueda.'
              : 'Windows no devolvió aplicaciones instaladas. Abre Aura de nuevo para reintentar el índice.'}
          </p>
        </div>
      )}

      {state === 'ready' && apps.length > 0 && (
        <div className="launchpad-grid">
          {apps.map((app) => (
            <button
              key={app.id}
              className="launchpad-tile"
              onClick={() => void launch(app)}
              disabled={launching !== null}
              title={`Abrir ${app.name}`}
            >
              <span className="launchpad-tile-glyph" aria-hidden="true">{initial(app.name)}</span>
              <span className="launchpad-tile-copy">
                <b>{app.name}</b>
                <small>
                  {launching === app.id
                    ? 'Abriendo…'
                    : app.source === 'allowlist' ? 'Lista permitida' : 'Instalada'}
                </small>
              </span>
            </button>
          ))}
        </div>
      )}

      {state === 'error' && (
        <button className="hud-action" onClick={load}>REINTENTAR CATÁLOGO</button>
      )}
    </section>
  );
}

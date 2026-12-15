import { useEffect, useMemo, useRef, useState } from 'react';
import type { AuraSection, LaunchApp } from '../../electron/shared';
import { navigation, sectionTitles } from './Shell';

type PaletteItem = {
  key: string;
  title: string;
  subtitle: string;
  tag: string;
  glyph: string;
  run: () => Promise<void> | void;
};

const sites: Array<{ name: string; subtitle: string }> = [
  { name: 'youtube', subtitle: 'youtube.com' },
  { name: 'spotify', subtitle: 'open.spotify.com' },
  { name: 'github', subtitle: 'github.com' },
  { name: 'gmail', subtitle: 'mail.google.com' },
  { name: 'notion', subtitle: 'notion.so' },
  { name: 'whatsapp', subtitle: 'web.whatsapp.com' },
  { name: 'twitch', subtitle: 'twitch.tv' },
  { name: 'chatgpt', subtitle: 'chat.openai.com' },
  { name: 'drive', subtitle: 'drive.google.com' },
  { name: 'calendar', subtitle: 'calendar.google.com' },
];

const commands: Array<{ name: string; subtitle: string }> = [
  { name: 'ayuda', subtitle: 'Ver todo lo que Aura puede hacer' },
  { name: 'mis tareas', subtitle: 'Listar tareas pendientes' },
  { name: 'revisa aura', subtitle: 'Diagnóstico local' },
  { name: 'qué estás haciendo', subtitle: 'Estado del trabajo activo' },
  { name: 'mis recordatorios', subtitle: 'Recordatorios pendientes' },
  { name: 'zona horaria', subtitle: 'Zona actual de Aura' },
  { name: 'pon música', subtitle: 'Reproducir en Spotify' },
  { name: 'estado de la memoria', subtitle: 'Índice local de contenido' },
];

function normalize(text: string): string {
  return text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase().trim();
}

export function CommandPalette() {
  const [query, setQuery] = useState('');
  const [apps, setApps] = useState<LaunchApp[]>([]);
  const [appError, setAppError] = useState('');
  const [appsLoading, setAppsLoading] = useState(true);
  const [selected, setSelected] = useState(0);
  const [error, setError] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    document.documentElement.classList.add('palette-html');
    document.body.classList.add('palette-body');
    requestAnimationFrame(() => inputRef.current?.focus());
    let active = true;
    void window.aura.getLaunchpad()
      .then((snapshot) => {
        if (!active) return;
        setApps(snapshot.apps);
        if (snapshot.error) setAppError(snapshot.error);
      })
      .catch((reason: unknown) => {
        if (!active) return;
        setAppError(reason instanceof Error ? reason.message : 'No se pudo leer el catálogo de apps.');
      })
      .finally(() => {
        if (active) setAppsLoading(false);
      });
    const close = () => { void window.aura.windowAction('close-palette'); };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      active = false;
      document.documentElement.classList.remove('palette-html');
      document.body.classList.remove('palette-body');
      window.removeEventListener('keydown', onKeyDown);
    };
  }, []);

  const items = useMemo<PaletteItem[]>(() => {
    const term = normalize(query);
    const matches = (...fields: string[]) => !term || fields.some((field) => normalize(field).includes(term));

    const appItems: PaletteItem[] = apps
      .filter((app) => matches(app.name))
      .slice(0, 20)
      .map((app) => ({
        key: `app:${app.id}`,
        title: app.name,
        subtitle: app.source === 'allowlist' ? 'Aplicación en tu lista permitida' : 'Aplicación instalada',
        tag: 'APP',
        glyph: app.name.trim().slice(0, 1).toUpperCase() || '?',
        run: async () => {
          await window.aura.launchApp(app.id, app.name);
          await window.aura.windowAction('close-palette');
        },
      }));

    const sectionItems: PaletteItem[] = navigation
      .filter((item) => matches(item.label, item.id))
      .map((item) => ({
        key: `section:${item.id}`,
        title: sectionTitles[item.id],
        subtitle: 'Ir a esta pantalla de Aura',
        tag: 'IR',
        glyph: '›',
        run: async () => {
          await window.aura.openSection(item.id as AuraSection);
          await window.aura.windowAction('close-palette');
        },
      }));

    const siteItems: PaletteItem[] = sites
      .filter((site) => matches(site.name, site.subtitle))
      .map((site) => ({
        key: `site:${site.name}`,
        title: site.name,
        subtitle: `${site.subtitle} · Aura confirma el dominio antes de abrir`,
        tag: 'SITIO',
        glyph: '↗',
        run: async () => {
          await window.aura.runPaletteCommand(`abre ${site.name}`);
          await window.aura.windowAction('close-palette');
        },
      }));

    const commandItems: PaletteItem[] = commands
      .filter((command) => matches(command.name, command.subtitle))
      .map((command) => ({
        key: `command:${command.name}`,
        title: command.name,
        subtitle: command.subtitle,
        tag: 'COMANDO',
        glyph: '⌘',
        run: async () => {
          await window.aura.runPaletteCommand(command.name);
          await window.aura.windowAction('close-palette');
        },
      }));

    const typed = query.trim();
    const extra: PaletteItem[] = typed
      ? [{
        key: 'typed',
        title: `Enviar «${typed}» a Aura`,
        subtitle: 'Se entrega por el canal normal, con sus permisos y auditoría',
        tag: 'AURA',
        glyph: '✦',
        run: async () => {
          await window.aura.runPaletteCommand(typed);
          await window.aura.windowAction('close-palette');
        },
      }]
      : [];

    return [...appItems, ...sectionItems, ...siteItems, ...commandItems, ...extra];
  }, [apps, query]);

  useEffect(() => {
    setSelected((current) => Math.min(current, Math.max(0, items.length - 1)));
  }, [items.length]);

  useEffect(() => {
    const node = listRef.current?.querySelector<HTMLElement>('[aria-selected="true"]');
    node?.scrollIntoView({ block: 'nearest' });
  }, [selected, items.length]);

  async function run(item: PaletteItem) {
    setError('');
    try {
      await item.run();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Aura no pudo completar esa acción.');
    }
  }

  function onInputKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setSelected((current) => (items.length ? (current + 1) % items.length : 0));
      return;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      setSelected((current) => (items.length ? (current - 1 + items.length) % items.length : 0));
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      const item = items[selected];
      if (item) void run(item);
    }
  }

  return (
    <main className="palette-shell">
      <div className="palette-panel">
        <div className="palette-search">
          <span className="palette-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5" /></svg>
          </span>
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => { setQuery(event.target.value); setSelected(0); }}
            onKeyDown={onInputKeyDown}
            placeholder="Abre una app, ve a una pantalla o escribe un comando…"
            aria-label="Buscar en Aura"
            aria-controls="palette-results"
            role="combobox"
            aria-expanded="true"
            aria-autocomplete="list"
            autoComplete="off"
            spellCheck={false}
          />
          <span className="palette-hint">ESC</span>
        </div>

        <div className="palette-results" id="palette-results" role="listbox" ref={listRef}>
          {items.length === 0 && (
            <p className="palette-empty">
              {appsLoading
                ? 'Indexando aplicaciones instaladas…'
                : appError || 'Nada coincide. Pulsa Enter para enviar el texto a Aura.'}
            </p>
          )}
          {items.map((item, index) => (
            <button
              key={item.key}
              className="palette-item"
              role="option"
              aria-selected={index === selected}
              onMouseEnter={() => setSelected(index)}
              onClick={() => void run(item)}
            >
              <span className="palette-item-icon" aria-hidden="true">{item.glyph}</span>
              <span className="palette-item-copy">
                <b>{item.title}</b>
                <small>{item.subtitle}</small>
              </span>
              <span className="palette-item-tag">{item.tag}</span>
            </button>
          ))}
        </div>

        {error && <p className="palette-error" role="alert">{error}</p>}

        <footer className="palette-footer">
          <span>{appsLoading ? 'INDEXANDO APPS…' : `${items.length} RESULTADOS`}</span>
          <span>↑ ↓ MOVER · ENTER ABRIR · ESC CERRAR</span>
        </footer>
      </div>
    </main>
  );
}

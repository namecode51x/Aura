import { useLayoutEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';

export function QuickBar() {
  const [command, setCommand] = useState('');
  const [replayEntrance, setReplayEntrance] = useState(true);
  const [closing, setClosing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => {
    let active = true;
    const close = () => {
      if (active) setClosing(true);
    };
    document.body.classList.add('quickbar-body');
    document.documentElement.classList.add('quickbar-html');
    const focusInput = () => requestAnimationFrame(() => inputRef.current?.focus());
    focusInput();
    const unsubscribe = window.aura.onQuickBarOpened(() => {
      setClosing(false);
      setSubmitting(false);
      setError('');
      setReplayEntrance(false);
      requestAnimationFrame(() => {
        setReplayEntrance(true);
        inputRef.current?.focus();
      });
    });
    const unsubscribeClose = window.aura.onQuickBarCloseRequested(close);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.body.classList.remove('quickbar-body');
      document.documentElement.classList.remove('quickbar-html');
      active = false;
      if (typeof unsubscribe === 'function') unsubscribe();
      if (typeof unsubscribeClose === 'function') unsubscribeClose();
      window.removeEventListener('keydown', onKeyDown);
    };
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = command.trim();
    if (!text) {
      setClosing(true);
      return;
    }
    if (submitting) return;
    setSubmitting(true);
    setError('');
    try {
      await window.aura.submitCommand(text);
      setCommand('');
      setClosing(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo enviar el comando. Intenta de nuevo.');
      requestAnimationFrame(() => inputRef.current?.focus());
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="quickbar-shell">
      <div className="quickbar-meta">
        {error
          ? <span className="quickbar-error" role="alert">ERROR <b>/</b> {error}</span>
          : <span><i aria-hidden="true" /> AURA <b>/</b> COMANDO RÁPIDO</span>}
        <kbd>ESC <small>CERRAR</small></kbd>
      </div>
      <form
        className={`quickbar-pill${replayEntrance ? ' quickbar-pill--enter' : ''}${closing ? ' quickbar-pill--exit' : ''}`}
        aria-label="Comando rápido de Aura"
        aria-busy={submitting}
        onAnimationEnd={(event) => {
          if (closing && event.animationName === 'quickbar-exit') {
            void window.aura.windowAction('hide-quick-bar');
          }
        }}
        onSubmit={(event) => void submit(event)}
      >
        <span className="quickbar-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24"><path d="M12 1.5c1.35 5.77 4.73 9.15 10.5 10.5-5.77 1.35-9.15 4.73-10.5 10.5C10.65 16.73 7.27 13.35 1.5 12 7.27 10.65 10.65 7.27 12 1.5Z" /><circle cx="12" cy="12" r="1.15" /></svg>
        </span>
        <input
          ref={inputRef}
          value={command}
          onChange={(event) => setCommand(event.target.value)}
          placeholder="¿En qué puedo ayudarte hoy?"
          aria-label="Escribe un comando para Aura"
          aria-describedby="quickbar-help"
          aria-keyshortcuts="Enter Escape"
          disabled={submitting}
          autoComplete="off"
          spellCheck={false}
        />
        <span className={`quickbar-hint${command.trim() ? ' quickbar-hint--visible' : ''}`} aria-hidden="true" title="Enviar comando">↵</span>
      </form>
      <span className="sr-only" id="quickbar-help">Presiona Enter para enviar o Escape para cerrar.</span>
    </main>
  );
}

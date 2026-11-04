import { useLayoutEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';

export function QuickBar() {
  const [command, setCommand] = useState('');
  const [replayEntrance, setReplayEntrance] = useState(true);
  const [closing, setClosing] = useState(false);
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
      unsubscribe();
      unsubscribeClose();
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
    await window.aura.submitCommand(text);
    setCommand('');
    setClosing(true);
  }

  return (
    <main className="quickbar-shell">
      <form
        className={`quickbar-pill${replayEntrance ? ' quickbar-pill--enter' : ''}${closing ? ' quickbar-pill--exit' : ''}`}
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
          autoComplete="off"
          spellCheck={false}
        />
        <span className={`quickbar-hint${command.trim() ? ' quickbar-hint--visible' : ''}`} aria-hidden="true">↵</span>
      </form>
    </main>
  );
}

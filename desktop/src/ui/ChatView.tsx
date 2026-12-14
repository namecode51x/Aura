import { useEffect, useRef, useState } from 'react';
import type { FormEvent, KeyboardEvent } from 'react';
import ReactMarkdown from 'react-markdown';
import { useConversationStore } from './conversation-store';

const phaseLabels = {
  idle: 'LISTA',
  listening: 'ESCUCHANDO',
  thinking: 'PENSANDO',
  speaking: 'HABLANDO',
} as const;

export function ChatView() {
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const messages = useConversationStore((store) => store.messages);
  const phase = useConversationStore((store) => store.phase);
  const streamingText = useConversationStore((store) => store.streamingText);
  const applyConversationEvent = useConversationStore((store) => store.applyEvent);
  const transcriptEnd = useRef<HTMLDivElement>(null);
  const responseTimeout = useRef<number | null>(null);
  const responseBaseline = useRef(messages.length);

  useEffect(() => {
    transcriptEnd.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, streamingText]);
  useEffect(() => {
    const last = messages.at(-1);
    if (sending && last && messages.length > responseBaseline.current
      && (last.role === 'assistant' || last.role === 'system')) {
      setSending(false);
      if (responseTimeout.current !== null) {
        window.clearTimeout(responseTimeout.current);
        responseTimeout.current = null;
      }
    }
  }, [sending, messages]);

  useEffect(() => () => {
    if (responseTimeout.current !== null) window.clearTimeout(responseTimeout.current);
  }, []);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = draft.trim();
    if (!text) return;
    setDraft('');
    responseBaseline.current = messages.length;
    setSending(true);
    applyConversationEvent({
      type: 'message',
      role: 'user',
      text,
    });
    if (responseTimeout.current !== null) window.clearTimeout(responseTimeout.current);
    responseTimeout.current = window.setTimeout(() => {
      responseTimeout.current = null;
      setSending(false);
      applyConversationEvent({
        type: 'error',
        text: 'Aura no respondió a tiempo. El servicio se está recuperando; inténtalo otra vez.',
      });
    }, 45_000);
    try {
      await window.aura.sendConversation(text, false);
    } catch (error) {
      if (responseTimeout.current !== null) {
        window.clearTimeout(responseTimeout.current);
        responseTimeout.current = null;
      }
      setSending(false);
      applyConversationEvent({
        type: 'error',
        text: error instanceof Error ? error.message : 'No se pudo enviar el mensaje a Aura.',
      });
    }
  }

  function onComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  return (
    <section className="chat-view hud-panel" aria-label="Conversación de Aura">
      <header className="chat-toolbar">
        <div><span className="chat-live-dot" /><span>CANAL PRIVADO</span><i>·</i><b>HISTORIAL LOCAL</b></div>
        <span className={`chat-phase chat-phase--${phase}`}>{sending ? 'ENVIANDO' : phaseLabels[phase]}</span>
      </header>
      <div className="chat-messages" aria-live="polite">
        {messages.length === 0 && !streamingText && (
          <div className="chat-empty">
            <span className="chat-empty-mark">A</span>
            <h2>¿Qué necesita, señor?</h2>
            <p>Escriba aquí o active la voz con «Aura». Le responderé directo y sin vueltas.</p>
          </div>
        )}
        {messages.map((message) => (
          <article className={`chat-message chat-message--${message.role}`} key={message.id}>
            <span className="chat-avatar">{message.role === 'user' ? 'TÚ' : message.role === 'assistant' ? 'A' : 'SYS'}</span>
            <div className="chat-bubble">
              <span className="chat-speaker">{message.role === 'user' ? 'TÚ' : message.role === 'assistant' ? 'AURA' : 'SISTEMA'}</span>
              <div className="markdown-copy"><ReactMarkdown>{message.text}</ReactMarkdown></div>
            </div>
          </article>
        ))}
        {streamingText && (
          <article className="chat-message chat-message--assistant">
            <span className="chat-avatar">A</span>
            <div className="chat-bubble">
              <span className="chat-speaker">AURA · EN VIVO</span>
              <div className="markdown-copy"><ReactMarkdown>{streamingText}</ReactMarkdown><i className="stream-caret" /></div>
            </div>
          </article>
        )}
        <div ref={transcriptEnd} />
      </div>
      <form className="chat-composer" onSubmit={(event) => void send(event)}>
        <textarea
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onComposerKeyDown}
          placeholder="Escribe un mensaje…"
          aria-label="Mensaje para Aura"
          rows={1}
          maxLength={8000}
        />
        <span className="composer-shortcut">ENTER ↵</span>
        <button type="submit" disabled={!draft.trim() || sending} aria-label="Enviar mensaje">↑</button>
      </form>
    </section>
  );
}

import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import type { ConversationEvent, DesktopPreferences } from '../../electron/shared';
import { Reactor } from './Reactor';

export function SpeakingOverlay() {
  const [speaking, setSpeaking] = useState(true);
  const [caption, setCaption] = useState('');
  const [animationStyle, setAnimationStyle] = useState<DesktopPreferences['animationStyle']>('reactor');
  const level = useRef(0);
  const hideTimer = useRef<number | null>(null);

  useEffect(() => {
    document.documentElement.classList.add('speaking-overlay-html');
    document.body.classList.add('speaking-overlay-body');
    void window.aura.getPreferences().then((preferences) => {
      document.documentElement.style.setProperty('--cyan', preferences.accentColor);
      setAnimationStyle(preferences.animationStyle);
    }).catch((error: unknown) => {
      console.error('No se pudo cargar el color del overlay de voz:', error);
    });
    const unsubscribeConversation = window.aura.onConversationEvent((event: ConversationEvent) => {
      if (event.type === 'state' && event.state) {
        if (event.state === 'speaking') {
          if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
          hideTimer.current = null;
          setSpeaking(true);
        } else if (event.state === 'idle') {
          if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
          hideTimer.current = window.setTimeout(() => setSpeaking(false), 500);
        } else {
          setSpeaking(false);
          setCaption('');
        }
      } else if (event.type === 'delta' && event.text) {
        setCaption((current) => `${current}${event.text}`.slice(-180));
      } else if (event.type === 'message' && event.role === 'assistant' && event.text) {
        setCaption(event.text.slice(-180));
      } else if (event.type === 'error' && event.text) {
        setCaption(event.text.slice(-180));
        setSpeaking(false);
      }
    });
    const unsubscribeAudio = window.aura.onAudioLevel((nextLevel) => {
      level.current = nextLevel;
    });
    const unsubscribePreferences = window.aura.onPreferences((preferences) => {
      document.documentElement.style.setProperty('--cyan', preferences.accentColor);
      setAnimationStyle(preferences.animationStyle);
    });
    return () => {
      if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
      unsubscribeConversation();
      unsubscribeAudio();
      unsubscribePreferences();
      document.documentElement.classList.remove('speaking-overlay-html');
      document.body.classList.remove('speaking-overlay-body');
    };
  }, []);

  return (
    <AnimatePresence>
      {speaking && (
        <motion.main
        className="speaking-overlay"
        initial={{ opacity: 0, scale: 0.88, y: 12 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        exit={{ opacity: 0, scale: 0.92, y: 8 }}
        transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
        aria-live="polite"
        aria-label="Aura está hablando"
        >
        <div className="speaking-overlay-core">
          <Reactor activity="speaking" levelRef={level} style={animationStyle} />
          <div className="speaking-overlay-header"><i /> AURA <span>RESPONDIENDO</span></div>
          <div className="speaking-overlay-wave" aria-hidden="true">
            {Array.from({ length: 17 }, (_, index) => (
              <i key={index} style={{ animationDelay: `${index * -0.07}s` }} />
            ))}
          </div>
        </div>
        <p className="speaking-overlay-caption">{caption || 'A su servicio, señor.'}</p>
        </motion.main>
      )}
    </AnimatePresence>
  );
}

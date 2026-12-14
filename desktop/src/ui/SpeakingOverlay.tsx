import { useEffect, useRef, useState } from 'react';
import type { CSSProperties, MutableRefObject } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import type { ConversationEvent, DesktopPreferences } from '../../electron/shared';
import { Reactor } from './Reactor';

function AudioSignal({
  levelRef,
  disabled,
}: {
  levelRef: MutableRefObject<number>;
  disabled: boolean;
}) {
  const signalRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (disabled) return undefined;
    let frame = 0;
    const update = () => {
      const raw = Number.isFinite(levelRef.current) ? levelRef.current : 0;
      const level = Math.min(1, Math.max(0, raw));
      signalRef.current?.style.setProperty('--audio-level', String(level));
      frame = window.requestAnimationFrame(update);
    };
    frame = window.requestAnimationFrame(update);
    return () => window.cancelAnimationFrame(frame);
  }, [disabled, levelRef]);

  return (
    <div ref={signalRef} className="speaking-overlay-signal" aria-hidden="true">
      {Array.from({ length: 13 }, (_, index) => (
        <i key={index} style={{ '--signal-index': index } as CSSProperties} />
      ))}
    </div>
  );
}

export function SpeakingOverlay() {
  const [speaking, setSpeaking] = useState(true);
  const [animationStyle, setAnimationStyle] = useState<DesktopPreferences['animationStyle']>('reactor');
  const [lowPower, setLowPower] = useState(false);
  const level = useRef(0);
  const hideTimer = useRef<number | null>(null);
  const receivedPreferenceUpdate = useRef(false);
  const reducedMotion = useReducedMotion() ?? false;
  const limitMotion = lowPower || reducedMotion;

  useEffect(() => {
    document.documentElement.classList.add('speaking-overlay-html');
    document.body.classList.add('speaking-overlay-body');
    const applyPreferences = (preferences: DesktopPreferences) => {
      document.documentElement.style.setProperty('--cyan', preferences.accentColor);
      document.documentElement.style.setProperty(
        '--animation-intensity',
        String(preferences.animationIntensity / 100),
      );
      setAnimationStyle(preferences.animationStyle);
      setLowPower(preferences.lowPowerMode);
    };
    void window.aura.getPreferences().then((preferences) => {
      if (!receivedPreferenceUpdate.current) applyPreferences(preferences);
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
        }
      } else if (event.type === 'error') {
        setSpeaking(false);
      }
    });
    const unsubscribeAudio = window.aura.onAudioLevel((nextLevel) => {
      level.current = nextLevel;
    });
    const unsubscribePreferences = window.aura.onPreferences((preferences) => {
      receivedPreferenceUpdate.current = true;
      applyPreferences(preferences);
    });
    return () => {
      if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
      if (typeof unsubscribeConversation === 'function') unsubscribeConversation();
      if (typeof unsubscribeAudio === 'function') unsubscribeAudio();
      if (typeof unsubscribePreferences === 'function') unsubscribePreferences();
      document.documentElement.classList.remove('speaking-overlay-html');
      document.body.classList.remove('speaking-overlay-body');
    };
  }, []);

  return (
    <AnimatePresence>
      {speaking && (
        <motion.main
          className={`speaking-overlay speaking-overlay--${animationStyle}${lowPower ? ' speaking-overlay--low-power' : ''}`}
          initial={limitMotion ? false : { opacity: 0, scale: 0.96, y: 10 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={limitMotion ? { opacity: 0 } : { opacity: 0, scale: 0.98, y: 6 }}
          transition={{ duration: limitMotion ? 0.08 : 0.28, ease: [0.22, 1, 0.36, 1] }}
          aria-live="polite"
          aria-label="Aura está hablando"
        >
          <div className="speaking-overlay-card">
            <div className="speaking-overlay-visual" aria-hidden="true">
              <Reactor
                key={animationStyle}
                activity="speaking"
                levelRef={level}
                style={animationStyle}
                lowPower={lowPower}
              />
            </div>
            <div className="speaking-overlay-content">
              <header className="speaking-overlay-header">
                <span className="speaking-overlay-mark" aria-hidden="true">A</span>
                <span className="speaking-overlay-brand">
                  <b>AURA</b>
                  <small>VOICE LINK / LOCAL</small>
                </span>
                <span className="speaking-overlay-live"><i /> HABLANDO</span>
              </header>
              <div className="speaking-overlay-readout">
                <span><b>RESPUESTA EN CURSO</b><small>Señal procesada en tiempo real</small></span>
                <AudioSignal levelRef={level} disabled={limitMotion} />
              </div>
            </div>
          </div>
        </motion.main>
      )}
    </AnimatePresence>
  );
}

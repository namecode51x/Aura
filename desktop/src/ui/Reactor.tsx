import { memo, useEffect, useRef, useState } from 'react';
import type { MutableRefObject } from 'react';
import { useConversationStore } from './conversation-store';
import { HologramFigure } from './Hologram';

type Activity = 'idle' | 'listening' | 'thinking' | 'speaking';

export type ReactorStyle = 'reactor' | 'rings' | 'waveform' | 'waves' | 'orb' | 'hologram';

function makeWavePath(amplitude: number, frequency: number, phase: number): string {
  return Array.from({ length: 33 }, (_, index) => {
    const x = 56 + index * 6.5;
    const y = 160 + Math.sin(index / 32 * Math.PI * 2 * frequency + phase) * amplitude;
    return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)} ${y.toFixed(1)}`;
  }).join(' ');
}

const CenterWaves = memo(function CenterWaves({ pathsRef }: { pathsRef: MutableRefObject<Array<SVGPathElement | null>> }) {
  return (
    <g className="reactor-center-waves" aria-hidden="true">
      {[0, 1, 2].map((index) => (
        <path
          key={index}
          ref={(node) => { pathsRef.current[index] = node; }}
          d={makeWavePath(5, 1.4 + index * 0.55, index * 1.8)}
          className={`reactor-center-wave reactor-center-wave--${index + 1}`}
        />
      ))}
    </g>
  );
});

const WaveformBars = memo(function WaveformBars({ linesRef }: { linesRef: MutableRefObject<Array<SVGLineElement | null>> }) {
  return (
    <g className="reactor-waveform" aria-hidden="true">
      {Array.from({ length: 48 }, (_, index) => {
        const angle = index * 7.5;
        return (
          <line
            key={index}
            ref={(node) => { linesRef.current[index] = node; }}
            x1="160"
            y1="78.5"
            x2="160"
            y2="85.5"
            transform={`rotate(${angle} 160 160)`}
            strokeWidth="1.5"
            opacity=".45"
          />
        );
      })}
    </g>
  );
});

export function Reactor({
  activity: activityOverride,
  levelRef,
  lowPower = false,
  style = 'reactor',
}: {
  activity?: Activity;
  levelRef?: MutableRefObject<number>;
  lowPower?: boolean;
  style?: ReactorStyle;
}) {
  const storeActivity = useConversationStore((store) => store.phase);
  const activity = activityOverride ?? storeActivity;
  const [visible, setVisible] = useState(!document.hidden);
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const storeLevel = useRef(useConversationStore.getState().microphoneLevel);
  const visualLevel = useRef(0);
  const canvasRef = useRef<HTMLDivElement>(null);
  const audioPulse = useRef<SVGCircleElement>(null);
  const orbPulse = useRef<SVGCircleElement>(null);
  const centerWavePaths = useRef<Array<SVGPathElement | null>>([]);
  const waveformLines = useRef<Array<SVGLineElement | null>>([]);
  const level = levelRef ?? storeLevel;

  useEffect(() => {
    const updateVisibility = () => setVisible(!document.hidden);
    document.addEventListener('visibilitychange', updateVisibility);
    return () => document.removeEventListener('visibilitychange', updateVisibility);
  }, []);

  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    const updateMotionPreference = () => setReducedMotion(query.matches);
    query.addEventListener('change', updateMotionPreference);
    return () => query.removeEventListener('change', updateMotionPreference);
  }, []);

  useEffect(() => {
    return useConversationStore.subscribe((store, previous) => {
      if (store.microphoneLevel !== previous.microphoneLevel) {
        storeLevel.current = store.microphoneLevel;
      }
    });
  }, []);

  useEffect(() => {
    if (!visible || lowPower || reducedMotion || style === 'hologram' || (activity !== 'listening' && activity !== 'speaking')) return undefined;
    const syncAudioShape = () => {
      const rawLevel = level.current;
      const inputAmplitude = Math.min(
        1,
        Math.max(0, Number.isFinite(rawLevel) ? rawLevel : 0),
      );
      const speakingPulse = 0.18 + (Math.sin(performance.now() / 170) + 1) * 0.12;
      const targetAmplitude = activity === 'speaking'
        ? Math.max(inputAmplitude, speakingPulse)
        : inputAmplitude;
      const smoothing = targetAmplitude > visualLevel.current ? .32 : .16;
      visualLevel.current += (targetAmplitude - visualLevel.current) * smoothing;
      const amplitude = visualLevel.current;
      canvasRef.current?.style.setProperty('--audio-level', amplitude.toFixed(3));
      audioPulse.current?.setAttribute('r', String(69 + amplitude * 8));
      audioPulse.current?.setAttribute('stroke-opacity', String(0.13 + amplitude * 0.3));
      orbPulse.current?.setAttribute('r', String(48 + amplitude * 18));
      if (style === 'waves') {
        centerWavePaths.current.forEach((path, index) => {
          if (path) path.setAttribute('d', makeWavePath(5 + amplitude * (18 - index * 3), 1.4 + index * 0.55, index * 1.8));
        });
      }
      if (style === 'waveform') {
        waveformLines.current.forEach((line, index) => {
          if (!line) return;
          const modulation = (Math.sin(index * 2.4) + 1) / 2;
          const length = 7 + amplitude * (8 + modulation * 16);
          line.setAttribute('y1', String(82 - length / 2));
          line.setAttribute('y2', String(82 + length / 2));
          line.setAttribute('stroke-width', String(1.5 + amplitude * 2.5));
          line.setAttribute('opacity', String(0.45 + amplitude * 0.5));
        });
      }
    };

    syncAudioShape();
    const timer = window.setInterval(syncAudioShape, 100);
    return () => {
      window.clearInterval(timer);
      audioPulse.current?.setAttribute('r', '69');
      audioPulse.current?.setAttribute('stroke-opacity', '.13');
      orbPulse.current?.setAttribute('r', '48');
      visualLevel.current = 0;
      canvasRef.current?.style.setProperty('--audio-level', '0');
    };
  }, [activity, level, lowPower, reducedMotion, style, visible]);

  return (
      <div
        ref={canvasRef}
        className={`reactor-canvas reactor-canvas--${activity} reactor-canvas--${style}${lowPower ? ' reactor-canvas--low-power' : ''}`}
      role="img"
      aria-label={`Núcleo de Aura: ${activity}`}
    >
      {style === 'hologram' ? (
        <HologramFigure activity={activity} levelRef={level} lowPower={lowPower} />
      ) : (
        <svg className="reactor-svg" viewBox="0 0 320 320" aria-hidden="true">
          <defs>
            <radialGradient id="reactor-core-gradient">
              <stop offset="0" stopColor="#e9fdff" />
              <stop offset=".18" stopColor="#a8f4ff" />
              <stop offset=".48" stopColor="#42c8ee" stopOpacity=".82" />
              <stop offset="1" stopColor="#1683bb" stopOpacity="0" />
            </radialGradient>
            <radialGradient id="reactor-halo-gradient">
              <stop offset="0" stopColor="#21bde9" stopOpacity=".2" />
              <stop offset="1" stopColor="#21bde9" stopOpacity="0" />
            </radialGradient>
            <radialGradient id="reactor-orb-gradient">
              <stop offset="0" stopColor="#effdff" />
              <stop offset=".24" stopColor="#8cecff" stopOpacity=".96" />
              <stop offset=".58" stopColor="#29bce9" stopOpacity=".76" />
              <stop offset="1" stopColor="#1683bb" stopOpacity="0" />
            </radialGradient>
          </defs>
          <circle cx="160" cy="160" r="118" fill="url(#reactor-halo-gradient)" />
          <circle
            ref={audioPulse}
            className="reactor-audio-pulse"
            cx="160"
            cy="160"
            r="69"
            fill="none"
            stroke="var(--cyan)"
            strokeOpacity=".13"
            strokeWidth="1"
          />
          <g className="reactor-orbit reactor-orbit--outer">
            <circle cx="160" cy="160" r="116" fill="none" stroke="#52ddff" strokeOpacity=".54" strokeWidth="1.5" strokeDasharray="2 7 42 8 3 12" />
            <circle cx="160" cy="44" r="2.2" fill="#b9f6ff" />
            <circle cx="160" cy="276" r="1.7" fill="#47c8ed" />
          </g>
          <g className="reactor-orbit reactor-orbit--tilt">
            <ellipse cx="160" cy="160" rx="99" ry="48" fill="none" stroke="#b4f6ff" strokeOpacity=".75" strokeWidth="1.2" strokeDasharray="54 8 18 12" />
            <path d="M66 143a99 48 0 0 1 39-27" fill="none" stroke="#70edff" strokeWidth="2" />
            <circle cx="68" cy="145" r="3" fill="#a8f4ff" />
          </g>
          <g className="reactor-orbit reactor-orbit--cross">
            <ellipse cx="160" cy="160" rx="48" ry="99" fill="none" stroke="#38aee8" strokeOpacity=".85" strokeWidth="1.3" strokeDasharray="36 10 5 9 22 14" />
            <circle cx="160" cy="61" r="2.4" fill="#65e1fa" />
            <circle cx="160" cy="259" r="1.8" fill="#42bce3" />
          </g>
          <g className="reactor-orbit reactor-orbit--inner">
            <circle cx="160" cy="160" r="54" fill="none" stroke="#70edff" strokeOpacity=".72" strokeWidth="1" strokeDasharray="24 5 3 7" />
            <path d="M160 98v13m0 98v13m62-62h-13m-98 0h-13" stroke="#9cefff" strokeOpacity=".7" strokeWidth="1.2" />
          </g>
          <CenterWaves pathsRef={centerWavePaths} />
          <WaveformBars linesRef={waveformLines} />
          <g className="reactor-orb-visual" aria-hidden="true">
            <circle className="reactor-orb-aura" cx="160" cy="160" r="70" fill="url(#reactor-halo-gradient)" />
            <circle className="reactor-orb-shell" cx="160" cy="160" r="52" fill="none" stroke="#65dfff" strokeOpacity=".7" strokeWidth="1" strokeDasharray="2 5 28 8" />
            <circle ref={orbPulse} className="reactor-orb-pulse" cx="160" cy="160" r="48" fill="url(#reactor-orb-gradient)" />
            <circle cx="160" cy="160" r="30" fill="none" stroke="#d7faff" strokeOpacity=".7" strokeWidth="1" />
            <circle cx="160" cy="160" r="17" fill="url(#reactor-orb-gradient)" />
            <circle cx="160" cy="160" r="5" fill="#fff" />
          </g>
          <circle className="reactor-core-halo" cx="160" cy="160" r="35" fill="url(#reactor-core-gradient)" />
          <circle className="reactor-core" cx="160" cy="160" r="12" fill="#bff8ff" />
          <circle cx="160" cy="160" r="3" fill="#fff" />
          <g className="reactor-particles" fill="#a8f4ff">
            <circle cx="82" cy="93" r="2" />
            <circle cx="224" cy="91" r="1.5" />
            <circle cx="239" cy="194" r="2" />
            <circle cx="88" cy="220" r="1.4" />
            <circle cx="119" cy="56" r="1.3" />
            <circle cx="201" cy="265" r="1.4" />
            <circle cx="266" cy="143" r="1.2" />
            <circle cx="55" cy="174" r="1.5" />
          </g>
        </svg>
      )}
    </div>
  );
}

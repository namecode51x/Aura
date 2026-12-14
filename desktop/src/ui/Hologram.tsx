import { memo, useEffect, useId, useRef, useState } from 'react';
import type { AnimationEvent as ReactAnimationEvent, MutableRefObject } from 'react';
import hologramGirlSrc from '../assets/aura-hologram-girl.png';

type Activity = 'idle' | 'listening' | 'thinking' | 'speaking';
type Stage = 'off' | 'materialize' | 'steady' | 'dematerialize';

const signalBars = [0, 1, 2, 3, 4, 5, 6, 7, 8];
const ringCount = 3;

function HologramFigureImpl({
  activity,
  levelRef,
  lowPower = false,
}: {
  activity: Activity;
  levelRef?: MutableRefObject<number>;
  lowPower?: boolean;
}) {
  const [stage, setStage] = useState<Stage>(lowPower ? 'steady' : 'off');
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const previousActivity = useRef(activity);
  const core = useRef<SVGCircleElement>(null);
  const halo = useRef<SVGCircleElement>(null);
  const bars = useRef<Array<SVGRectElement | null>>([]);
  const rings = useRef<Array<SVGEllipseElement | null>>([]);
  const instanceId = useId().replace(/:/g, '');
  const gradientId = `aura-signal-${instanceId}`;

  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    const updateMotionPreference = () => setReducedMotion(query.matches);
    query.addEventListener('change', updateMotionPreference);
    return () => query.removeEventListener('change', updateMotionPreference);
  }, []);

  useEffect(() => {
    if (lowPower || reducedMotion) {
      setStage('steady');
      return undefined;
    }
    setStage('materialize');
    return undefined;
  }, [lowPower, reducedMotion]);

  useEffect(() => {
    const previous = previousActivity.current;
    if (activity === previousActivity.current) return undefined;
    previousActivity.current = activity;
    if (lowPower || reducedMotion) return undefined;
    if (activity === 'speaking' && previous !== 'speaking') {
      setStage('materialize');
    } else if (previous === 'speaking' && activity === 'idle') {
      setStage('dematerialize');
    }
    return undefined;
  }, [activity, lowPower, reducedMotion]);

  // Sync solo atributos SVG, sin estado React ni filtro SVG costoso por frame.
  useEffect(() => {
    const resetAudioShape = () => {
      core.current?.setAttribute('r', '7');
      halo.current?.setAttribute('opacity', '0.12');
      bars.current.forEach((bar) => {
        bar?.setAttribute('y', '238');
        bar?.setAttribute('height', '8');
      });
      rings.current.forEach((ring, index) => {
        ring?.setAttribute('rx', String(53 + index * 13));
        ring?.setAttribute('ry', String(5 + index * 0.7));
        ring?.setAttribute('opacity', '0');
      });
    };

    if (activity !== 'speaking' || lowPower || reducedMotion) {
      resetAudioShape();
      return undefined;
    }

    const syncAudioShape = () => {
      const rawLevel = levelRef?.current ?? 0;
      const inputAmplitude = Math.min(
        1,
        Math.max(0, Number.isFinite(rawLevel) ? rawLevel : 0),
      );
      const speakingPulse = 0.18 + (Math.sin(performance.now() / 170) + 1) * 0.12;
      const amplitude = Math.max(inputAmplitude, speakingPulse);
      core.current?.setAttribute('r', (7 + amplitude * 2).toFixed(1));
      halo.current?.setAttribute('opacity', (0.12 + amplitude * 0.2).toFixed(2));

      const midpoint = (signalBars.length - 1) / 2;
      bars.current.forEach((bar, index) => {
        if (!bar) return;
        const profile = 1 - Math.abs(index - midpoint) / (midpoint + 1);
        const height = 2.5 + amplitude * (4 + profile * 12);
        bar.setAttribute('y', (242 - height / 2).toFixed(1));
        bar.setAttribute('height', height.toFixed(1));
      });

      rings.current.forEach((ring, index) => {
        if (!ring) return;
        ring.setAttribute('rx', (53 + index * 13 + amplitude * 8).toFixed(1));
        ring.setAttribute('ry', (5 + amplitude * 2).toFixed(1));
        ring.setAttribute('opacity', (0.1 + amplitude * 0.22).toFixed(2));
      });
    };

    syncAudioShape();
    const timer = window.setInterval(syncAudioShape, 100);
    return () => {
      window.clearInterval(timer);
      resetAudioShape();
    };
  }, [activity, levelRef, lowPower, reducedMotion]);

  function handleAnimationEnd(event: ReactAnimationEvent) {
    if (event.animationName.startsWith('holo-materialize') || event.animationName.startsWith('holo-dematerialize')) {
      setStage('steady');
    }
  }

  const stageClass = lowPower || reducedMotion ? 'steady' : stage;

  return (
    <svg className="holo-svg aura-signal-svg" viewBox="0 0 320 320" aria-hidden="true">
      <defs>
        <radialGradient id={`${gradientId}-core`}>
          <stop offset="0" stopColor="#b7f7ff" stopOpacity=".92" />
          <stop offset=".28" stopColor="#54d9ff" stopOpacity=".72" />
          <stop offset="1" stopColor="#1686a9" stopOpacity=".12" />
        </radialGradient>
        <radialGradient id={`${gradientId}-halo`}>
          <stop offset="0" stopColor="#42d9ff" stopOpacity=".22" />
          <stop offset="1" stopColor="#42d9ff" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${gradientId}-hair`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#dffbff" stopOpacity=".76" />
          <stop offset=".48" stopColor="#54d9ff" stopOpacity=".48" />
          <stop offset="1" stopColor="#1686a9" stopOpacity=".28" />
        </linearGradient>
        <linearGradient id={`${gradientId}-silhouette`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#b9f5ff" stopOpacity=".46" />
          <stop offset=".58" stopColor="#54d9ff" stopOpacity=".2" />
          <stop offset="1" stopColor="#1686a9" stopOpacity=".08" />
        </linearGradient>
      </defs>

      <g className={`holo-scene holo-scene--${stageClass} aura-signal-scene`} onAnimationEnd={handleAnimationEnd}>
        <g className="holo-figure aura-signal-figure">
          <circle className="aura-signal-halo" cx="160" cy="143" r="108" fill={`url(#${gradientId}-halo)`} />
          <circle className="aura-signal-orbit aura-signal-orbit--outer" cx="160" cy="151" r="119" />
          <circle className="aura-signal-orbit aura-signal-orbit--inner" cx="160" cy="151" r="101" />
          <path className="aura-signal-arc" d="M 70 94 A 116 116 0 0 1 130 39" />
          <path className="aura-signal-arc aura-signal-arc--secondary" d="M 243 218 A 116 116 0 0 1 202 258" />
          <circle className="aura-signal-node" cx="160" cy="30" r="2.3" />
          <circle className="aura-signal-node aura-signal-node--secondary" cx="160" cy="270" r="1.7" />

          <g className="holo-aura-field" aria-hidden="true">
            <ellipse className="holo-aura-ring holo-aura-ring--one" cx="160" cy="151" rx="124" ry="145" />
            <ellipse className="holo-aura-ring holo-aura-ring--two" cx="160" cy="151" rx="132" ry="154" />
            <path className="holo-aura-sweep" d="M 43 120 A 134 154 0 0 1 112 22" />
            <path className="holo-aura-sweep holo-aura-sweep--secondary" d="M 208 281 A 134 154 0 0 1 277 182" />
            <circle className="holo-particle holo-particle--1" cx="54" cy="195" r="1.5" />
            <circle className="holo-particle holo-particle--2" cx="79" cy="119" r="1" />
            <circle className="holo-particle holo-particle--3" cx="102" cy="52" r="1.4" />
            <circle className="holo-particle holo-particle--4" cx="139" cy="25" r=".9" />
            <circle className="holo-particle holo-particle--5" cx="216" cy="51" r="1.3" />
            <circle className="holo-particle holo-particle--6" cx="248" cy="106" r="1" />
            <circle className="holo-particle holo-particle--7" cx="264" cy="171" r="1.5" />
            <circle className="holo-particle holo-particle--8" cx="228" cy="245" r="1" />
            <circle className="holo-particle holo-particle--9" cx="166" cy="278" r="1.4" />
            <circle className="holo-particle holo-particle--10" cx="101" cy="251" r=".9" />
          </g>

          <image className="holo-real-figure" href={hologramGirlSrc} x="29" y="3" width="262" height="262" preserveAspectRatio="xMidYMid meet" aria-label="Aura, asistente holográfica" />
          <path className="holo-real-scan" d="M 38 76 H 282 M 38 127 H 282 M 38 178 H 282 M 38 229 H 282" />
          <ellipse className="holo-real-floor" cx="160" cy="252" rx="78" ry="7" />

          <g className="aura-signal-ripples" aria-hidden="true">
            {Array.from({ length: ringCount }, (_, index) => (
              <ellipse
                key={index}
                ref={(node) => { rings.current[index] = node; }}
                className={`aura-signal-ripple aura-signal-ripple--${index + 1}`}
                cx="160"
                cy="252"
                rx={66 + index * 15}
                ry={5 + index * 0.7}
                fill="none"
              />
            ))}
          </g>

          <circle ref={halo} className="aura-signal-core-halo" cx="160" cy="213" r="26" fill={`url(#${gradientId}-halo)`} opacity=".12" />
          <circle ref={core} className="aura-signal-core" cx="160" cy="213" r="7" fill={`url(#${gradientId}-core)`} />
          <circle className="aura-signal-core-outline" cx="160" cy="213" r="14" fill="none" />
          <circle className="aura-signal-core-center" cx="160" cy="213" r="2" />

          <g className="aura-signal-bars" aria-hidden="true">
            {signalBars.map((index) => (
              <rect
                key={index}
                ref={(node) => { bars.current[index] = node; }}
                x={130 + index * 7.5}
                y="260"
                width="3.8"
                height="8"
                rx="1.9"
              />
            ))}
          </g>
        </g>
      </g>
    </svg>
  );
}

export const HologramFigure = memo(HologramFigureImpl);

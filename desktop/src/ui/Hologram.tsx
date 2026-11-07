import { memo, useEffect, useRef, useState } from 'react';
import type { AnimationEvent as ReactAnimationEvent, MutableRefObject } from 'react';

type Activity = 'idle' | 'listening' | 'thinking' | 'speaking';

type Stage = 'off' | 'materialize' | 'steady' | 'dematerialize';

/**
 * Holograma proyectado de AURA (estilo asistente de IA, tipo Cortana):
 * busto femenino luminoso con halo, cono de luz y pedestal, scanlines,
 * particulas ascendentes y labios sincronizados al nivel de audio.
 *
 * Animaciones de entrada y salida: al montar y al empezar a hablar se
 * MATERIALIZA (barrido de luz + parpadeo de encendido); cuando termina de
 * hablar se DESMATERIALIZA hacia el modo de espera (silueta tenue). El
 * modo de bajo consumo salta las animaciones y deja la silueta estatica.
 */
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
  const previousActivity = useRef(activity);
  const mouth = useRef<SVGEllipseElement>(null);
  const chestCore = useRef<SVGPathElement>(null);

  // Entrada al montar (una sola vez).
  useEffect(() => {
    if (lowPower) return undefined;
    setStage('materialize');
    return undefined;
  }, [lowPower]);

  // Transiciones: empezar a hablar -> materializar; terminar -> desmaterializar.
  useEffect(() => {
    if (lowPower) return undefined;
    const previous = previousActivity.current;
    if (activity === previousActivity.current) return undefined;
    previousActivity.current = activity;
    if (activity === 'speaking' && previous !== 'speaking') {
      setStage('materialize');
    } else if (previous === 'speaking' && activity === 'idle') {
      setStage('dematerialize');
    }
    return undefined;
  }, [activity, lowPower]);

  // Labios y nucleo del pecho sincronizados al audio (rAF, sin re-renders).
  useEffect(() => {
    if (activity !== 'speaking' || lowPower) return undefined;
    let raf = 0;
    const tick = () => {
      const amplitude = Math.min(1, Math.max(0, levelRef?.current ?? 0));
      const eased = amplitude < 0.28 ? amplitude / 0.28 * 0.6 : 0.6 + (amplitude - 0.28) * 0.5;
      mouth.current?.setAttribute('opacity', String(0.14 + eased * 0.86));
      mouth.current?.setAttribute('ry', String(1.9 + eased * 3.1));
      mouth.current?.setAttribute('rx', String(5 + eased * 2.2));
      chestCore.current?.setAttribute('opacity', String(0.38 + eased * 0.62));
      chestCore.current?.setAttribute('filter', eased > 0.55 ? 'url(#holo-glow-strong)' : 'url(#holo-glow)');
      raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => {
      window.cancelAnimationFrame(raf);
      mouth.current?.setAttribute('opacity', '0.14');
      mouth.current?.setAttribute('ry', '1.9');
      mouth.current?.setAttribute('rx', '5');
      chestCore.current?.setAttribute('opacity', '0.38');
      chestCore.current?.setAttribute('filter', 'url(#holo-glow)');
    };
  }, [activity, levelRef, lowPower]);

  function handleAnimationEnd(event: ReactAnimationEvent) {
    if (event.animationName.startsWith('holo-materialize') || event.animationName.startsWith('holo-dematerialize')) {
      setStage('steady');
    }
  }

  const stageClass = lowPower ? 'steady' : stage;

  return (
    <svg className="holo-svg" viewBox="0 0 320 320" role="img" aria-label={`Holograma de Aura: ${activity}`}>
      <defs>
        <linearGradient id="holo-cone-gradient" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" style={{ stopColor: 'var(--cyan)', stopOpacity: 0.2 }} />
          <stop offset=".55" style={{ stopColor: 'var(--cyan)', stopOpacity: 0.06 }} />
          <stop offset="1" style={{ stopColor: 'var(--violet)', stopOpacity: 0 }} />
        </linearGradient>
        <linearGradient id="holo-figure-gradient" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" style={{ stopColor: 'var(--cyan)', stopOpacity: 0.34 }} />
          <stop offset=".42" style={{ stopColor: 'var(--cyan)', stopOpacity: 0.14 }} />
          <stop offset="1" style={{ stopColor: 'var(--violet)', stopOpacity: 0.1 }} />
        </linearGradient>
        <linearGradient id="holo-hair-gradient" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" style={{ stopColor: 'var(--cyan)', stopOpacity: 0.5 }} />
          <stop offset="1" style={{ stopColor: 'var(--magenta)', stopOpacity: 0.12 }} />
        </linearGradient>
        <radialGradient id="holo-head-halo">
          <stop offset="0" style={{ stopColor: 'var(--cyan)', stopOpacity: 0.4 }} />
          <stop offset="1" style={{ stopColor: 'var(--cyan)', stopOpacity: 0 }} />
        </radialGradient>
        <filter id="holo-glow" x="-60%" y="-60%" width="220%" height="220%">
          <feGaussianBlur stdDeviation="2.4" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
        <filter id="holo-glow-strong" x="-80%" y="-80%" width="260%" height="260%">
          <feGaussianBlur stdDeviation="4.6" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/* Escena holografica: aqui vive la fase materialize/steady/dematerialize */}
      <g className={`holo-scene holo-scene--${stageClass}`} onAnimationEnd={handleAnimationEnd}>
        {/* Halo tras la cabeza */}
        <circle className="holo-halo" cx="160" cy="126" r="86" fill="url(#holo-head-halo)" />

        {/* Cono de proyeccion + base fisica */}
        <g className="holo-cone">
          <path d="M138 262 L106 66 L214 66 L182 262 Z" fill="url(#holo-cone-gradient)" />
        </g>
        <g className="holo-base">
          <ellipse cx="160" cy="266" rx="58" ry="9" style={{ fill: 'var(--cyan)' }} opacity=".08" />
          <ellipse cx="160" cy="266" rx="58" ry="9" fill="none" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".4" strokeWidth="1" />
          <ellipse cx="160" cy="266" rx="30" ry="4.6" style={{ fill: 'var(--cyan)' }} opacity=".3" filter="url(#holo-glow)" />
        </g>

        {/* Lineas de escaneo horizontales dentro del cono */}
        <g className="holo-scanlines" aria-hidden="true">
          {[96, 116, 136, 156, 176, 196, 216, 236].map((y, index) => (
            <line key={y} x1={112 + (index % 2) * 4} y1={y} x2={208 - (index % 2) * 4} y2={y}
              style={{ stroke: 'var(--cyan)' }} strokeOpacity=".12" strokeWidth="1" />
          ))}
        </g>

        {/* Barrido de encendido (solo durante la materializacion) */}
        <g className="holo-entrance" aria-hidden="true">
          <rect className="holo-scan-beam" x="102" y="258" width="116" height="3" rx="1.5" fill="#f4feff" />
          <rect className="holo-scan-trail" x="102" y="258" width="116" height="52" fill="url(#holo-cone-gradient)" opacity=".5" />
        </g>

        {/* Particulas ascendentes */}
        <g className="holo-particles" aria-hidden="true">
          {[
            [130, 250, 1.6, 0], [166, 254, 1.2, -1.1], [192, 248, 1.9, -2.2],
            [148, 252, 1.1, -3], [204, 251, 1.4, -3.9], [138, 255, 1.3, -4.6],
            [178, 249, 1.1, -5.4], [156, 250, 1.7, -6.2],
          ].map(([cx, cy, r, delay], index) => (
            <circle key={index} className={`holo-particle holo-particle--${index + 1}`} cx={cx} cy={cy} r={r}
              style={{ fill: index % 3 === 1 ? 'var(--magenta)' : 'var(--cyan)' }} />
          ))}
        </g>

        {/* La figura: busto femenino holografico */}
        <g className="holo-figure">
          {/* Peinado voluminoso detras de la cabeza */}
          <path className="holo-hair-back"
            d="M113 190 C100 156 104 112 130 94 C147 81 173 81 190 94 C216 112 220 156 207 190 C214 148 202 116 160 112 C118 116 106 148 113 190 Z"
            fill="url(#holo-hair-gradient)" opacity=".5" />
          {/* Melena lateral cayendo sobre los hombros */}
          <path className="holo-strand holo-strand--left" d="M114 148 C108 186 112 220 124 248" fill="none"
            style={{ stroke: 'var(--cyan)' }} strokeOpacity=".45" strokeWidth="2" strokeLinecap="round" />
          <path className="holo-strand holo-strand--left" d="M121 156 C118 190 120 214 128 240" fill="none"
            style={{ stroke: 'var(--cyan)' }} strokeOpacity=".28" strokeWidth="1.2" strokeLinecap="round" />
          <path className="holo-strand holo-strand--right" d="M206 148 C212 186 208 220 196 248" fill="none"
            style={{ stroke: 'var(--cyan)' }} strokeOpacity=".45" strokeWidth="2" strokeLinecap="round" />
          <path className="holo-strand holo-strand--right" d="M199 156 C202 190 200 214 192 240" fill="none"
            style={{ stroke: 'var(--magenta)' }} strokeOpacity=".3" strokeWidth="1.2" strokeLinecap="round" />

          {/* Rostro */}
          <path className="holo-face"
            d="M140 122 C140 104 149 95 160 95 C171 95 180 104 180 122 C180 144 172 164 160 170 C148 164 140 144 140 122 Z"
            fill="url(#holo-figure-gradient)" />
          <path className="holo-face" d="M140 122 C140 104 149 95 160 95 C171 95 180 104 180 122 C180 144 172 164 160 170 C148 164 140 144 140 122 Z"
            fill="none" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".55" strokeWidth="1" />

          {/* Ojos luminosos */}
          <ellipse className="holo-eye" cx="150" cy="128" rx="3.4" ry="1.7" fill="#f2feff" filter="url(#holo-glow)" />
          <ellipse className="holo-eye" cx="170" cy="128" rx="3.4" ry="1.7" fill="#f2feff" filter="url(#holo-glow)" />

          {/* Pomulos y nariz sutiles */}
          <path d="M143 138 C146 143 149 145 152 146" fill="none" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".25" strokeWidth="1" />
          <path d="M177 138 C174 143 171 145 168 146" fill="none" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".25" strokeWidth="1" />
          <path d="M160 132 L160 139" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".2" strokeWidth="1" strokeLinecap="round" />

          {/* Boca reactiva */}
          <ellipse ref={mouth} className="holo-mouth" cx="160" cy="149" rx="5" ry="1.9" fill="#ffffff" opacity=".14" filter="url(#holo-glow)" />

          {/* Cuello y torso */}
          <path className="holo-neck"
            d="M150 164 C151 172 150 178 146 182 L174 182 C170 178 169 172 170 164 C163 170 157 170 150 164 Z"
            fill="url(#holo-figure-gradient)" opacity=".8" />
          <path className="holo-torso"
            d="M104 252 C108 222 122 200 146 186 L152 181 L168 181 L174 186 C198 200 212 222 216 252 Z"
            fill="url(#holo-figure-gradient)" />
          <path className="holo-torso" d="M104 252 C108 222 122 200 146 186 L152 181 L168 181 L174 186 C198 200 212 222 216 252 Z"
            fill="none" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".45" strokeWidth="1" />
          {/* Escote tecnico y nucleo del pecho */}
          <path d="M146 186 L160 208 L174 186" fill="none" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".35" strokeWidth="1" />
          <path d="M140 196 C152 190 168 190 180 196" fill="none" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".22" strokeWidth="1" />
          <path d="M139 216 L181 216" style={{ stroke: 'var(--cyan)' }} strokeOpacity=".14" strokeWidth="1" strokeDasharray="3 4" />
          <path ref={chestCore} className="holo-core" d="M160 200 L166 206 L160 212 L154 206 Z"
            style={{ fill: 'var(--cyan)' }} opacity=".38" filter="url(#holo-glow)" />

          {/* Ondas de voz que emanan del pecho al hablar */}
          <g className="holo-voice-rings" aria-hidden="true">
            {[0, 1, 2].map((index) => (
              <ellipse key={index} className={`holo-ring holo-ring--${index + 1}`} cx="160" cy="212"
                rx={18 + index * 11} ry={2.6 + index * 0.6} fill="none"
                style={{ stroke: index === 1 ? 'var(--magenta)' : 'var(--cyan)' }} strokeWidth="1" />
            ))}
          </g>

          {/* Reflejo del busto sobre la base */}
          <g className="holo-reflection" aria-hidden="true">
            <ellipse cx="160" cy="259" rx="34" ry="4.5" style={{ fill: 'var(--cyan)' }} opacity=".1" />
          </g>
        </g>
      </g>
    </svg>
  );
}

export const HologramFigure = memo(HologramFigureImpl);

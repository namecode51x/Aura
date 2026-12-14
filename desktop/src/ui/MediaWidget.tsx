import { useEffect, useState } from 'react';
import type { MediaControlAction, MediaState } from '../../electron/shared';

const initialMediaState: MediaState = { status: 'idle' };

function formatTime(seconds: number | undefined): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return '—:—';
  const total = Math.floor(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}

export function MediaWidget({ compact = false }: { compact?: boolean }) {
  const [media, setMedia] = useState(initialMediaState);
  const [actionError, setActionError] = useState('');
  const hasTrack = media.status === 'playing' || media.status === 'paused';
  const duration = media.durationSeconds ?? 0;
  const position = Math.min(media.positionSeconds ?? 0, duration || Number.POSITIVE_INFINITY);
  const progress = duration > 0 ? Math.min(100, (position / duration) * 100) : 0;

  useEffect(() => {
    if (!compact) return;
    document.documentElement.classList.add('media-widget-html');
    document.body.classList.add('media-widget-body');
    void window.aura.getMediaWidgetAccentColor().then((accentColor) => {
      document.documentElement.style.setProperty('--cyan', accentColor);
    }).catch((error: unknown) => {
      setActionError(error instanceof Error ? error.message : String(error));
    });
    const unsubscribeAccent = window.aura.onMediaWidgetAccent((color) => {
      document.documentElement.style.setProperty('--cyan', color);
    });
    return () => {
      if (typeof unsubscribeAccent === 'function') unsubscribeAccent();
      document.documentElement.classList.remove('media-widget-html');
      document.body.classList.remove('media-widget-body');
    };
  }, [compact]);

  useEffect(() => {
    let active = true;
    void window.aura.getMediaState().then((state) => {
      if (active) setMedia(state);
    }).catch((error: unknown) => {
      if (active) setMedia({
        status: 'unavailable',
        message: error instanceof Error ? error.message : String(error),
      });
    });
    const unsubscribe = window.aura.onMediaState(setMedia);
    return () => {
      active = false;
      if (typeof unsubscribe === 'function') unsubscribe();
    };
  }, []);

  async function runAction(action: MediaControlAction): Promise<void> {
    setActionError('');
    try {
      if (!await window.aura.controlMedia(action)) {
        setActionError('Windows no encontró una sesión que acepte ese control.');
      }
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error));
    }
  }

  async function closeWidget(): Promise<void> {
    try {
      await window.aura.closeMediaWidget();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error));
    }
  }

  async function openWidget(): Promise<void> {
    try {
      await window.aura.openMediaWidget();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error));
    }
  }

  return (
    <section className={`media-card hud-panel${compact ? ' media-card--compact' : ''}`}>
      <header className={compact ? 'media-widget-drag' : 'media-card-heading'}>
        <div className="media-card-title">
          <span className="media-card-mark" aria-hidden="true">♫</span>
          <span>
            <b>AHORA SUENA</b>
            <small>
              {media.appName
                ? `${media.appName} · ${media.status === 'playing' ? 'REPRODUCIENDO' : 'EN PAUSA'}`
                : 'SESIÓN MULTIMEDIA DE WINDOWS'}
            </small>
          </span>
        </div>
        <div className="media-card-window-actions">
          {!compact && (
            <button type="button" onClick={() => void openWidget()} title="Mostrar el widget flotante sobre el escritorio">
              MOSTRAR WIDGET FLOTANTE
            </button>
          )}
          {compact && (
            <button
              type="button"
              className="media-widget-close"
              aria-label="Ocultar widget de música"
              title="Ocultar widget"
              onClick={() => void closeWidget()}
            >×</button>
          )}
        </div>
      </header>

      <div className="media-card-body">
        <div className="media-track-art" aria-hidden="true">
          <span>♫</span><i /><i /><i /><i /><i />
        </div>
        <div className="media-track-details">
          <b title={media.title}>{hasTrack ? media.title : media.status === 'unavailable' ? 'Servicio no disponible' : 'Sin reproducción activa'}</b>
          <span title={media.artist}>{hasTrack ? (media.artist || 'Artista no indicado') : media.message ?? 'Reproduce algo en Spotify, YouTube u otra app compatible.'}</span>
          <div className="media-progress" aria-label="Progreso de reproducción">
            <i style={{ width: `${progress}%` }} />
          </div>
          <div className="media-times"><span>{formatTime(media.positionSeconds)}</span><span>{formatTime(media.durationSeconds)}</span></div>
        </div>
        <div className="media-controls" aria-label="Controles multimedia">
          <button type="button" disabled={!hasTrack} aria-label="Pista anterior" title="Pista anterior" onClick={() => void runAction('previous')}>|◀</button>
          <button
            type="button"
            className="media-play-toggle"
            disabled={!hasTrack}
            aria-label={media.status === 'playing' ? 'Pausar' : 'Reproducir'}
            title={media.status === 'playing' ? 'Pausar' : 'Reproducir'}
            onClick={() => void runAction('toggle')}
          >{media.status === 'playing' ? 'Ⅱ' : '▶'}</button>
          <button type="button" disabled={!hasTrack} aria-label="Siguiente pista" title="Siguiente pista" onClick={() => void runAction('next')}>▶|</button>
        </div>
      </div>
      {actionError && <p className="media-action-error" role="status">{actionError}</p>}
      {compact && <small className="media-widget-hint">ARRÁSTRAME PARA CAMBIAR DE LUGAR</small>}
    </section>
  );
}

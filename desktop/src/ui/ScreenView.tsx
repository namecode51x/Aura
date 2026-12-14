import { useCallback, useEffect, useRef, useState } from 'react';
import type { ScreenSource } from '../../electron/shared';

export function ScreenView() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [sources, setSources] = useState<ScreenSource[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [running, setRunning] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadSources = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const next = await window.aura.getScreenSources();
      setSources(next);
      setSelectedId((current) => current && next.some((source) => source.id === current)
        ? current
        : next[0]?.id ?? '');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No pude consultar tus pantallas.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSources();
    return () => {
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    };
  }, [loadSources]);

  async function start(): Promise<void> {
    if (!selectedId) return;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    setError('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          // Electron exposes the selected desktop source through Chromium's
          // local capture constraints; frames never leave this renderer.
          mandatory: {
            chromeMediaSource: 'desktop',
            chromeMediaSourceId: selectedId,
          },
        },
      } as MediaStreamConstraints);
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play();
      }
      setRunning(true);
    } catch (reason) {
      setRunning(false);
      setError(reason instanceof Error ? reason.message : 'Windows rechazó la captura.');
    }
  }

  function stop(): void {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    setRunning(false);
  }

  return (
    <section className="screen-view hud-panel" aria-label="Pantalla en vivo">
      <header className="screen-toolbar">
        <div>
          <p className="eyebrow">AURA / VISIÓN LOCAL</p>
          <h2>Pantalla en vivo</h2>
          <p className="screen-subtitle">Mira tu PC en tiempo real sin enviar fotos ni gastar tokens.</p>
        </div>
        <div className={`screen-live-badge${running ? ' is-live' : ''}`}><i /> {running ? 'TRANSMISIÓN LOCAL' : 'DETENIDA'}</div>
      </header>

      <div className="screen-stage">
        {running
          ? <video ref={videoRef} className="screen-video" muted playsInline aria-label="Vista en vivo de tu pantalla" />
          : <div className="screen-empty"><span>◉</span><b>La vista está detenida</b><small>Elige una pantalla o ventana para empezar.</small></div>}
        <div className="screen-overlay"><span>LOCAL ONLY</span><span>NO STORAGE · NO AI UPLOAD</span></div>
      </div>

      <div className="screen-controls">
        <label className="screen-source-select">
          <span>FUENTE</span>
          <select value={selectedId} onChange={(event) => setSelectedId(event.target.value)} disabled={loading || running}>
            {sources.length === 0 && <option value="">{loading ? 'Buscando fuentes…' : 'No hay fuentes disponibles'}</option>}
            {sources.map((source) => <option key={source.id} value={source.id}>{source.kind === 'screen' ? 'Monitor' : 'Ventana'} · {source.name}</option>)}
          </select>
        </label>
        <button type="button" className="screen-secondary" onClick={() => void loadSources()} disabled={loading || running}>Actualizar</button>
        {running
          ? <button type="button" className="screen-danger" onClick={stop}>Detener vista</button>
          : <button type="button" className="screen-primary" onClick={() => void start()} disabled={!selectedId || loading}>Compartir pantalla local</button>}
      </div>
      <div className="screen-privacy"><i /> Privacidad activa: los frames viven en memoria del panel, no se guardan en disco y no llegan al cerebro de Aura.</div>
      {error && <p className="tasks-error" role="alert">{error}</p>}
    </section>
  );
}

import { useEffect, useState } from 'react';
import type { SystemMetrics } from '../../electron/shared';

function formatRate(bytesPerSecond: number): string {
  if (bytesPerSecond >= 1024 ** 2) return `${(bytesPerSecond / 1024 ** 2).toFixed(1)} MB/s`;
  if (bytesPerSecond >= 1024) return `${(bytesPerSecond / 1024).toFixed(0)} KB/s`;
  return `${bytesPerSecond.toFixed(0)} B/s`;
}

function MetricBar({ value }: { value: number }) {
  return (
    <div className="metric-bar" aria-label={`${Math.round(value)} por ciento`}>
      <i style={{ width: `${Math.min(100, Math.max(0, value))}%` }} />
    </div>
  );
}

export function SystemView({ metrics, error }: { metrics: SystemMetrics | null; error: string }) {
  const [history, setHistory] = useState<number[]>([]);

  useEffect(() => {
    if (!metrics) return;
    setHistory((previous) => [...previous.slice(-35), metrics.cpu.usage]);
  }, [metrics?.capturedAt]);

  if (!metrics) {
    return (
      <section className="system-empty hud-panel">
        <span className="system-loading-ring" />
        <p className="eyebrow">TELEMETRÍA LOCAL</p>
        <h2>{error ? 'Telemetría no disponible' : 'Leyendo sensores del sistema'}</h2>
        <p>{error || 'CPU, memoria, almacenamiento, batería y red se actualizan cada 5 segundos.'}</p>
      </section>
    );
  }

  return (
    <div className="system-layout">
      {error && <div className="system-error" role="status">{error} · Reintentando automáticamente.</div>}
      <section className="system-card-grid">
        <article className="system-card hud-panel">
          <div className="system-card-top"><span>PROCESADOR</span><i>CPU</i></div>
          <strong>{Math.round(metrics.cpu.usage)}<small>%</small></strong>
          <p>{metrics.cpu.model || `${metrics.cpu.cores} núcleos lógicos`}</p>
          <MetricBar value={metrics.cpu.usage} />
          <footer>{metrics.cpu.cores} núcleos · carga total</footer>
        </article>
        <article className="system-card hud-panel">
          <div className="system-card-top"><span>MEMORIA</span><i>RAM</i></div>
          <strong>{metrics.memory.used}<small> GB</small></strong>
          <p>de {metrics.memory.total} GB en uso</p>
          <MetricBar value={metrics.memory.usage} />
          <footer>{Math.round(metrics.memory.usage)}% de memoria utilizada</footer>
        </article>
        <article className="system-card hud-panel">
          <div className="system-card-top"><span>ALMACENAMIENTO</span><i>DISCO</i></div>
          <strong>{metrics.disk.used}<small> GB</small></strong>
          <p>{metrics.disk.mount || 'Unidad principal'} · {metrics.disk.total} GB</p>
          <MetricBar value={metrics.disk.usage} />
          <footer>{Math.round(metrics.disk.usage)}% ocupado</footer>
        </article>
        <article className="system-card hud-panel">
          <div className="system-card-top"><span>BATERÍA</span><i>ENERGÍA</i></div>
          <strong>{metrics.battery.available ? `${Math.round(metrics.battery.percent ?? 0)}%` : 'AC'}</strong>
          <p>{metrics.battery.available
            ? metrics.battery.charging ? 'Conectada · cargando' : 'Alimentación por batería'
            : 'Equipo conectado a corriente'}</p>
          <MetricBar value={metrics.battery.available ? metrics.battery.percent ?? 0 : 100} />
          <footer>{metrics.battery.available && metrics.battery.timeRemaining && metrics.battery.timeRemaining > 0
            ? `${Math.floor(metrics.battery.timeRemaining)} min restantes`
            : 'Estado de alimentación'}</footer>
        </article>
      </section>

      <section className="system-chart hud-panel">
        <header className="panel-heading">
          <span>ACTIVIDAD DEL PROCESADOR</span>
          <i><b className="chart-legend-dot" /> EN TIEMPO REAL</i>
        </header>
        <div className="cpu-chart" role="img" aria-label="Historial reciente de carga de CPU">
          {history.map((usage, index) => (
            <i key={`${index}-${history.length}`} title={`${Math.round(usage)}%`} style={{ height: `${Math.max(3, usage)}%` }} />
          ))}
        </div>
        <footer className="system-network">
          <div><span className={`network-indicator${metrics.online ? '' : ' is-offline'}`} />{metrics.online ? 'CONECTADO' : 'SIN INTERFAZ ACTIVA'}<small>{metrics.network.name}</small></div>
          <div><span>↓</span> {formatRate(metrics.network.download)}</div>
          <div><span>↑</span> {formatRate(metrics.network.upload)}</div>
          <small>LECTURA {new Date(metrics.capturedAt).toLocaleTimeString('es-CL')}</small>
        </footer>
      </section>
    </div>
  );
}

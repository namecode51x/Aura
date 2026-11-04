import { useState } from 'react';
import type { LocationState, WeatherState } from '../../electron/shared';

function weatherLabel(code: number): string {
  if (code === 0) return 'Despejado';
  if (code <= 3) return 'Parcialmente nublado';
  if (code === 45 || code === 48) return 'Niebla';
  if (code >= 51 && code <= 57) return 'Llovizna';
  if (code >= 61 && code <= 67) return 'Lluvia';
  if (code >= 71 && code <= 77) return 'Nieve';
  if (code >= 80 && code <= 82) return 'Chubascos';
  if (code >= 85 && code <= 86) return 'Nieve';
  if (code >= 95) return 'Tormenta';
  return 'Condiciones variables';
}

function weatherSymbol(code: number): string {
  if (code === 0) return '☀';
  if (code <= 3) return '◒';
  if (code === 45 || code === 48) return '≋';
  if (code >= 71 && code <= 77 || code >= 85 && code <= 86) return '❄';
  if (code >= 95) return 'ϟ';
  if (code >= 51) return '☂';
  return '◌';
}

function dateLabel(date: string): string {
  return new Date(`${date}T12:00:00`).toLocaleDateString('es-CL', {
    weekday: 'short',
    day: '2-digit',
    month: 'short',
  });
}

export function WeatherView({
  weather,
  location,
  onOpenMap,
  onRetry,
}: {
  weather: WeatherState;
  location: LocationState;
  onOpenMap: () => void;
  onRetry: () => void;
}) {
  const [actionError, setActionError] = useState('');
  if (weather.status !== 'ready' || !weather.current) {
    const needsLocation = location.status !== 'ready';
    async function openLocationSettings() {
      setActionError('');
      try {
        await window.aura.openLocationSettings();
      } catch (error) {
        setActionError(error instanceof Error ? error.message : String(error));
      }
    }

    return (
      <section className="weather-empty hud-panel">
        <span className="weather-empty-symbol" aria-hidden="true">{needsLocation ? '⌖' : '◉'}</span>
        <p className="eyebrow">{needsLocation ? 'UBICACIÓN REQUERIDA' : 'SERVICIO METEOROLÓGICO'}</p>
        <h2>{needsLocation ? 'Esperando ubicación de Windows' : 'Clima temporalmente no disponible'}</h2>
        <p>{needsLocation
          ? location.message ?? weather.message ?? 'La ubicación de Windows todavía no está disponible.'
          : weather.message ?? 'No se pudo obtener el pronóstico. Comprueba la conexión e inténtalo de nuevo.'}</p>
        {location.status === 'permission-denied' ? (
          <button className="hud-action" onClick={() => void openLocationSettings()}>
            ABRIR CONFIGURACIÓN DE UBICACIÓN
          </button>
        ) : location.status === 'ready' ? (
          <button className="hud-action" onClick={onRetry}>REINTENTAR CONSULTA</button>
        ) : (
          <button className="hud-action" onClick={onOpenMap}>
            ABRIR MAPA Y DETECTAR UBICACIÓN
          </button>
        )}
        {actionError && <p className="location-error">{actionError}</p>}
      </section>
    );
  }

  const current = weather.current;
  const connectionLabel = weather.message?.startsWith('Actualizando')
    ? 'ACTUALIZANDO'
    : weather.offline ? 'SIN CONEXIÓN' : 'EN VIVO';
  return (
    <div className="weather-layout">
      <section className="weather-current hud-panel">
        <div className="weather-current-heading">
          <div>
            <p className="eyebrow">CONDICIONES ACTUALES <span>·</span> OPEN-METEO</p>
            <h2>{weather.place ?? 'Ubicación actual'}</h2>
          </div>
          <span className={`weather-connection${weather.offline ? ' is-offline' : ''}`}>
            <i /> {connectionLabel}
          </span>
        </div>
        <div className="weather-current-main">
          <span className="weather-symbol" aria-hidden="true">{weatherSymbol(current.code)}</span>
          <div className="weather-temperature">{Math.round(current.temperature)}<sup>°</sup></div>
          <div className="weather-condition">
            <b>{weatherLabel(current.code)}</b>
            <span>Sensación térmica {Math.round(current.feelsLike)}°</span>
          </div>
        </div>
        <div className="weather-details">
          <div><small>HUMEDAD</small><b>{Math.round(current.humidity)}<i>%</i></b></div>
          <div><small>VIENTO</small><b>{Math.round(current.wind)}<i>km/h</i></b></div>
          <div><small>PRECIPITACIÓN</small><b>{current.rain.toFixed(1)}<i>mm</i></b></div>
          <div><small>COORDENADAS</small><b>{weather.latitude?.toFixed(2)}°, {weather.longitude?.toFixed(2)}°</b></div>
        </div>
        <footer className="weather-updated">
          <span>{weather.message ?? (weather.offline ? 'Últimos datos guardados localmente' : 'Datos actualizados automáticamente')}</span>
          <span>ACTUALIZADO {weather.fetchedAt ? new Date(weather.fetchedAt).toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit' }) : '—'}</span>
        </footer>
      </section>

      <section className="forecast-panel hud-panel">
        <header className="panel-heading"><span>PRÓXIMAS HORAS</span><i>12 H</i></header>
        <div className="hourly-forecast">
          {weather.hourly?.map((hour) => (
            <article key={hour.time} className="forecast-hour">
              <span>{hour.time.slice(11, 16)}</span>
              <i aria-hidden="true">{weatherSymbol(hour.code)}</i>
              <b>{Math.round(hour.temperature)}°</b>
              <small>↧ {Math.round(hour.rainProbability)}%</small>
            </article>
          ))}
        </div>
      </section>

      <section className="forecast-panel hud-panel">
        <header className="panel-heading"><span>PRONÓSTICO EXTENDIDO</span><i>7 DÍAS</i></header>
        <div className="daily-forecast">
          {weather.daily?.map((day, index) => (
            <article key={day.date} className="forecast-day">
              <span>{index === 0 ? 'Hoy' : dateLabel(day.date)}</span>
              <i aria-hidden="true">{weatherSymbol(day.code)}</i>
              <small>↧ {Math.round(day.rainProbability)}%</small>
              <b>{Math.round(day.high)}° <em>{Math.round(day.low)}°</em></b>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}

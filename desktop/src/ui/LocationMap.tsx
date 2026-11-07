import { useEffect, useRef, useState } from 'react';
import { Circle, CircleMarker, MapContainer, TileLayer, useMap } from 'react-leaflet';
import type { LocationState, ManualLocation } from '../../electron/shared';
import 'leaflet/dist/leaflet.css';

const initialLocation: LocationState = {
  status: 'starting',
  message: 'Conectando con la ubicación de Windows…',
};

const sosuaManualLocation: ManualLocation = {
  latitude: 19.7666467,
  longitude: -70.5126227,
  place: 'Sosúa, Puerto Plata · ubicación manual',
  accuracy: 4000,
};

interface MapPlace {
  id: string;
  latitude: number;
  longitude: number;
  tags: Record<string, string>;
  distance: number;
}

interface CommonsPhoto {
  title: string;
  imageUrl: string;
  pageUrl: string;
  license: string;
  artist: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function distanceBetween(latitude: number, longitude: number, place: MapPlace): number {
  const radians = (degrees: number) => degrees * Math.PI / 180;
  const latitudeDelta = radians(place.latitude - latitude);
  const longitudeDelta = radians(place.longitude - longitude);
  const a = Math.sin(latitudeDelta / 2) ** 2
    + Math.cos(radians(latitude)) * Math.cos(radians(place.latitude)) * Math.sin(longitudeDelta / 2) ** 2;
  return 6_371_000 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function placeCategory(tags: Record<string, string>): string {
  const category = tags.amenity
    ? 'amenity'
    : tags.shop ? 'shop' : tags.tourism ? 'tourism' : 'leisure';
  const value = tags[category] ?? 'lugar';
  return value.replaceAll('_', ' ');
}

function formatDistance(distance: number): string {
  return distance < 1000 ? `${Math.round(distance)} m` : `${(distance / 1000).toFixed(1)} km`;
}

function cleanMetadata(value: unknown): string {
  return typeof value === 'string' ? value.replace(/<[^>]*>/g, '').trim() : '';
}

const overpassEndpoints = [
  'https://overpass-api.de/api/interpreter',
  'https://overpass.kumi.systems/api/interpreter',
  'https://overpass.private.coffee/api/interpreter',
];

function PlaceViewport({ place }: { place: MapPlace | null }) {
  const map = useMap();
  useEffect(() => {
    if (place) map.flyTo([place.latitude, place.longitude], Math.max(map.getZoom(), 16), { duration: 0.6 });
  }, [map, place]);
  return null;
}

function mapZoomForAccuracy(accuracy: number | undefined): number {
  if (typeof accuracy !== 'number') return 15;
  if (accuracy >= 25_000) return 8;
  if (accuracy >= 10_000) return 10;
  if (accuracy >= 2_000) return 12;
  return 15;
}

function MapViewport({
  latitude,
  longitude,
  accuracy,
}: {
  latitude: number;
  longitude: number;
  accuracy?: number;
}) {
  const map = useMap();
  useEffect(() => {
    map.flyTo([latitude, longitude], mapZoomForAccuracy(accuracy), { duration: 0.8 });
  }, [accuracy, latitude, longitude, map]);
  return null;
}

function DarkMapTiles({ onError }: { onError: (failed: boolean) => void }) {
  return (
    <TileLayer
      url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
      attribution="© OpenStreetMap contributors"
      eventHandlers={{
        load: () => onError(false),
        tileerror: () => onError(true),
      }}
    />
  );
}

function MapZoomControls() {
  const map = useMap();
  return (
    <div className="map-zoom-controls" aria-label="Controles de zoom">
      <button aria-label="Acercar" onClick={() => map.zoomIn()}>+</button>
      <button aria-label="Alejar" onClick={() => map.zoomOut()}>−</button>
    </div>
  );
}

export function LocationMap({
  location = initialLocation,
  locationOverride,
  onSetLocationOverride,
  onRetry,
}: {
  location?: LocationState;
  locationOverride: ManualLocation | null;
  onSetLocationOverride: (location: ManualLocation | null) => Promise<void>;
  onRetry: () => void;
}) {
  const [actionError, setActionError] = useState('');
  const [tileLoadError, setTileLoadError] = useState(false);
  const [savingLocationOverride, setSavingLocationOverride] = useState(false);
  const [places, setPlaces] = useState<MapPlace[]>([]);
  const [selectedPlace, setSelectedPlace] = useState<MapPlace | null>(null);
  const [placesOpen, setPlacesOpen] = useState(false);
  const [placesStatus, setPlacesStatus] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const [placesError, setPlacesError] = useState('');
  const [photos, setPhotos] = useState<CommonsPhoto[]>([]);
  const [photosStatus, setPhotosStatus] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const [photosError, setPhotosError] = useState('');
  const placesRequestRef = useRef<AbortController | null>(null);
  const hasCoordinates = location.status === 'ready'
    && typeof location.latitude === 'number'
    && typeof location.longitude === 'number';
  const latitude = location.latitude ?? 0;
  const longitude = location.longitude ?? 0;

  async function toggleLocationOverride() {
    setActionError('');
    setSavingLocationOverride(true);
    try {
      await onSetLocationOverride(locationOverride ? null : sosuaManualLocation);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error));
    } finally {
      setSavingLocationOverride(false);
    }
  }

  async function openLocationSettings() {
    setActionError('');
    try {
      await window.aura.openLocationSettings();
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      setActionError(detail);
    }
  }

  function retryLocation() {
    setActionError('');
    onRetry();
  }

  async function searchNearbyPlaces(options: { openPanel?: boolean } = {}) {
    if (!hasCoordinates) return;
    placesRequestRef.current?.abort();
    const requestController = new AbortController();
    placesRequestRef.current = requestController;
    if (options.openPanel !== false) setPlacesOpen(true);
    setPlacesStatus('loading');
    setPlacesError('');
    setSelectedPlace(null);
    const queryLatitude = latitude.toFixed(4);
    const queryLongitude = longitude.toFixed(4);
    const query = `[out:json][timeout:20];(nwr(around:5000,${queryLatitude},${queryLongitude})[name][amenity~"^(restaurant|cafe|bar|fast_food|pub|pharmacy|bank|fuel|hospital|clinic|school|university|cinema|theatre|library|post_office)$"];nwr(around:5000,${queryLatitude},${queryLongitude})[name][shop];nwr(around:5000,${queryLatitude},${queryLongitude})[name][tourism~"^(hotel|guest_house|attraction|museum|gallery)$"];nwr(around:5000,${queryLatitude},${queryLongitude})[name][leisure~"^(park|sports_centre|fitness_centre)$"];);out center tags 150;`;
    let lastError: unknown = null;
    try {
      for (const endpoint of overpassEndpoints) {
        try {
          const timeout = window.setTimeout(() => requestController.abort(), 12_000);
          const response = await fetch(`${endpoint}?data=${encodeURIComponent(query)}`, {
            signal: requestController.signal,
          });
          window.clearTimeout(timeout);
          if (!response.ok) throw new Error(`OpenStreetMap respondió HTTP ${response.status}.`);
          const payload: unknown = await response.json();
          if (!isRecord(payload) || !Array.isArray(payload.elements)) {
            throw new Error('La respuesta de OpenStreetMap no contiene resultados válidos.');
          }
          const nearby = payload.elements.flatMap((element): MapPlace[] => {
            if (!isRecord(element) || !isRecord(element.tags)
              || typeof element.type !== 'string' || typeof element.id !== 'number') return [];
            const tags = Object.fromEntries(
              Object.entries(element.tags).filter((entry): entry is [string, string] => typeof entry[1] === 'string'),
            );
            const coordinates = isRecord(element.center) ? element.center : element;
            if (typeof coordinates.lat !== 'number' || typeof coordinates.lon !== 'number' || !tags.name) return [];
            const place: MapPlace = {
              id: `${element.type}/${element.id}`,
              latitude: coordinates.lat,
              longitude: coordinates.lon,
              tags,
              distance: 0,
            };
            place.distance = distanceBetween(latitude, longitude, place);
            return [place];
          }).sort((first, second) => first.distance - second.distance);
          setPlaces(nearby);
          setPlacesStatus('ready');
          return;
        } catch (error) {
          if (requestController.signal.aborted) return;
          lastError = error;
        }
      }
      throw lastError ?? new Error('No se pudo consultar OpenStreetMap en este momento.');
    } catch (error) {
      if (requestController.signal.aborted) return;
      const detail = lastError instanceof Error ? lastError.message : String(lastError ?? error);
      setPlacesError(detail);
      setPlacesStatus('error');
    } finally {
      if (placesRequestRef.current === requestController) {
        placesRequestRef.current = null;
      }
    }
  }

  useEffect(() => () => {
    placesRequestRef.current?.abort();
  }, []);

  useEffect(() => {
    if (!selectedPlace) {
      setPhotos([]);
      setPhotosStatus('idle');
      setPhotosError('');
      return undefined;
    }
    const controller = new AbortController();
    setPhotos([]);
    setPhotosStatus('loading');
    setPhotosError('');
    const city = selectedPlace.tags['addr:city'] ?? '';
    const search = `${selectedPlace.tags.name} ${city}`.trim();
    const params = new URLSearchParams({
      action: 'query',
      generator: 'search',
      gsrsearch: search,
      gsrnamespace: '6',
      gsrlimit: '4',
      prop: 'imageinfo',
      iiprop: 'url|extmetadata',
      iiurlwidth: '720',
      format: 'json',
      origin: '*',
    });
    void fetch(`https://commons.wikimedia.org/w/api.php?${params}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(`Wikimedia Commons respondió HTTP ${response.status}.`);
        const payload: unknown = await response.json();
        if (!isRecord(payload) || !isRecord(payload.query) || !isRecord(payload.query.pages)) {
          setPhotos([]);
          setPhotosStatus('ready');
          return;
        }
        const results = Object.values(payload.query.pages).flatMap((page): CommonsPhoto[] => {
          if (!isRecord(page) || typeof page.title !== 'string' || !Array.isArray(page.imageinfo)) return [];
          const image = page.imageinfo[0];
          if (!isRecord(image) || !isRecord(image.extmetadata)) return [];
          const metadata = image.extmetadata;
          const imageUrl = typeof image.thumburl === 'string' ? image.thumburl : image.url;
          if (typeof imageUrl !== 'string' || typeof image.descriptionurl !== 'string') return [];
          return [{
            title: page.title.replace(/^File:/, ''),
            imageUrl,
            pageUrl: image.descriptionurl,
            license: cleanMetadata(isRecord(metadata.LicenseShortName) ? metadata.LicenseShortName.value : ''),
            artist: cleanMetadata(isRecord(metadata.Artist) ? metadata.Artist.value : ''),
          }];
        });
        setPhotos(results);
        setPhotosStatus('ready');
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setPhotosError(error instanceof Error ? error.message : String(error));
        setPhotosStatus('error');
      });
    return () => controller.abort();
  }, [selectedPlace]);

  const trackingLabel = {
    starting: 'CONECTANDO',
    searching: 'LOCALIZANDO',
    ready: 'TIEMPO REAL',
    'permission-denied': 'PERMISO REQUERIDO',
    unavailable: 'NO DISPONIBLE',
  }[location.status];

  return (
    <section className="location-view hud-panel" aria-label="Ubicación de Windows">
      <header className="location-toolbar">
        <div className="location-status">
          <span className={`location-status-dot location-status-dot--${location.status}`} />
          <span>{location.source === 'manual' ? 'UBICACIÓN MANUAL' : location.status === 'ready' ? 'UBICACIÓN ACTIVA' : 'UBICACIÓN DE WINDOWS'}</span>
          <i>·</i>
          <b>{location.source === 'manual' ? 'RESPALDO ACTIVO' : trackingLabel}</b>
        </div>
        <div className="location-toolbar-actions">
          <button
            className="location-manual-toggle"
            disabled={!hasCoordinates || placesStatus === 'loading'}
            onClick={() => {
              if (!placesOpen) void searchNearbyPlaces();
              else setPlacesOpen(false);
            }}
          >
            {placesStatus === 'loading' ? 'BUSCANDO…' : placesOpen ? 'OCULTAR LUGARES' : 'EXPLORAR LUGARES'}
          </button>
          <button
            className="location-manual-toggle"
            disabled={savingLocationOverride}
            onClick={() => void toggleLocationOverride()}
            title={locationOverride
              ? 'Quitar el respaldo manual y volver a depender de Windows'
              : 'Usar Sosúa como respaldo si Windows no conoce la ubicación con precisión'}
          >
            {savingLocationOverride
              ? 'GUARDANDO…'
              : locationOverride ? 'USAR SOLO WINDOWS' : 'FIJAR SOSÚA COMO RESPALDO'}
          </button>
          <button className="location-refresh" onClick={retryLocation}>
            <span aria-hidden="true">↻</span> REINTENTAR
          </button>
        </div>
      </header>
      {actionError && <p className="location-error location-error--toolbar" role="alert">{actionError}</p>}

      {hasCoordinates ? (
        <>
          <div className="location-summary">
            <div className="location-place">
              <span className="location-place-icon" aria-hidden="true">⌖</span>
              <div>
                <b>{location.place ?? 'Buscando dirección…'}</b>
                <small>
                  {latitude.toFixed(5)}° {latitude >= 0 ? 'N' : 'S'}
                  <i> · </i>
                  {longitude.toFixed(5)}° {longitude >= 0 ? 'E' : 'O'}
                </small>
              </div>
            </div>
            <div className="location-accuracy">
              <small>{location.source === 'manual' ? 'REFERENCIA MANUAL' : 'PRECISIÓN ESTIMADA'}</small>
              <b>{location.source === 'manual'
                ? 'ZONA DE SOSÚA · APROXIMADA'
                : typeof location.accuracy === 'number' ? `±${Math.round(location.accuracy)} m` : 'No disponible'}</b>
            </div>
          </div>
          <div className="location-map-frame">
            <MapContainer
              center={[latitude, longitude]}
              zoom={mapZoomForAccuracy(location.accuracy)}
              minZoom={3}
              maxZoom={19}
              zoomControl={false}
              scrollWheelZoom
              className="location-leaflet-map"
              aria-label="Mapa de la ubicación actual"
            >
              <DarkMapTiles onError={setTileLoadError} />
              <MapViewport latitude={latitude} longitude={longitude} accuracy={location.accuracy} />
              <PlaceViewport place={selectedPlace} />
              <MapZoomControls />
              {places.map((place) => (
                <CircleMarker
                  key={place.id}
                  center={[place.latitude, place.longitude]}
                  radius={selectedPlace?.id === place.id ? 7 : 5}
                  eventHandlers={{ click: () => setSelectedPlace(place) }}
                  pathOptions={{
                    color: selectedPlace?.id === place.id ? '#e5fbff' : '#64d8f5',
                    fillColor: selectedPlace?.id === place.id ? '#e5fbff' : '#28a8d1',
                    fillOpacity: 0.95,
                    weight: 1.5,
                  }}
                />
              ))}
              {typeof location.accuracy === 'number' && location.accuracy > 0 && (
                <Circle
                  center={[latitude, longitude]}
                  radius={location.accuracy}
                  pathOptions={{
                    color: '#54d9ff',
                    fillColor: '#54d9ff',
                    fillOpacity: 0.09,
                    weight: 1,
                  }}
                />
              )}
              <CircleMarker
                center={[latitude, longitude]}
                radius={22}
                pathOptions={{
                  className: 'location-marker-pulse',
                  color: '#54d9ff',
                  fillColor: '#54d9ff',
                  fillOpacity: 0.12,
                  weight: 1,
                }}
              />
              <CircleMarker
                center={[latitude, longitude]}
                radius={6}
                pathOptions={{
                  color: '#d8f8ff',
                  fillColor: '#54d9ff',
                  fillOpacity: 1,
                  weight: 2,
                }}
              />
            </MapContainer>
            {tileLoadError && (
              <div className="location-tile-error" role="status">
                No se pudieron cargar algunas teselas. Comprueba tu conexión.
              </div>
            )}
            {placesOpen && (
              <aside className="location-places-panel" aria-label="Lugares cercanos">
                <header className="location-places-heading">
                  <div><b>LUGARES CERCANOS</b><small>{placesStatus === 'ready' ? `${places.length} resultados · radio 5 km` : 'OPENSTREETMAP'}</small></div>
                  <button aria-label="Cerrar lugares cercanos" onClick={() => setPlacesOpen(false)}>×</button>
                </header>
                {placesStatus === 'loading' && <p className="location-places-message">Consultando datos abiertos cercanos…</p>}
                {placesStatus === 'error' && (
                  <div className="location-places-message location-places-message--error" role="alert">
                    <p>{placesError}</p>
                    <button onClick={() => void searchNearbyPlaces()}>VOLVER A INTENTAR</button>
                  </div>
                )}
                {placesStatus === 'ready' && places.length === 0 && (
                  <p className="location-places-message">OpenStreetMap todavía no tiene locales etiquetados en esta zona.</p>
                )}
                {places.length > 0 && (
                  <div className="location-place-list">
                    {places.map((place) => (
                      <button
                        key={place.id}
                        className={`location-place-result${selectedPlace?.id === place.id ? ' location-place-result--active' : ''}`}
                        onClick={() => setSelectedPlace(place)}
                      >
                        <span><b>{place.tags.name}</b><small>{placeCategory(place.tags)}</small></span>
                        <small>{formatDistance(place.distance)}</small>
                      </button>
                    ))}
                  </div>
                )}
                {selectedPlace && (
                  <div className="location-place-details">
                    <b>{selectedPlace.tags.name}</b>
                    <small className="location-place-kind">{placeCategory(selectedPlace.tags)} · {formatDistance(selectedPlace.distance)}</small>
                    {photosStatus === 'loading' && <small className="location-photo-message">Buscando imágenes con licencia abierta…</small>}
                    {photosStatus === 'error' && <small className="location-photo-message location-photo-message--error">{photosError}</small>}
                    {photosStatus === 'ready' && photos.length === 0 && <small className="location-photo-message">No se encontraron fotos de este lugar en Wikimedia Commons.</small>}
                    {photos.map((photo) => (
                      <figure className="location-place-photo" key={photo.pageUrl}>
                        <img src={photo.imageUrl} alt={`${photo.title} · ${selectedPlace.tags.name}`} loading="lazy" />
                        <figcaption>
                          {photo.artist && <span>{photo.artist}</span>}
                          {photo.license && <span>Licencia: {photo.license}</span>}
                          <span>FUENTE: WIKIMEDIA COMMONS</span>
                        </figcaption>
                      </figure>
                    ))}
                    <dl className="location-place-facts">
                      {([
                        ['Dirección', ['addr:street', 'addr:housenumber', 'addr:city']],
                        ['Horario', ['opening_hours']],
                        ['Teléfono', ['contact:phone', 'phone']],
                        ['Web', ['contact:website', 'website']],
                        ['Servicios', ['cuisine', 'internet_access', 'wheelchair', 'delivery', 'takeaway']],
                      ] as const).map(([label, keys]) => {
                        const values = keys.flatMap((key) => selectedPlace.tags[key] ? [selectedPlace.tags[key]] : []);
                        return values.length ? <div key={label}><dt>{label}</dt><dd>{values.join(' · ')}</dd></div> : null;
                      })}
                    </dl>
                  </div>
                )}
                <small className="location-places-attribution">Datos © OpenStreetMap contributors · Fotos © sus autores, Wikimedia Commons</small>
              </aside>
            )}
            <span className="location-map-corner location-map-corner--tl" />
            <span className="location-map-corner location-map-corner--br" />
          </div>
          <footer className="location-attribution">
            <span>MAPA © OPENSTREETMAP · DATOS ABIERTOS</span>
            <span>{location.source === 'manual'
              ? 'WINDOWS SE REANUDA SI OFRECE UNA POSICIÓN MÁS PRECISA'
              : 'LUGARES: OPENSTREETMAP · FOTOS: WIKIMEDIA COMMONS'}</span>
          </footer>
        </>
      ) : (
        <div className={`location-empty location-empty--${location.status}`}>
          <span className="location-empty-mark" aria-hidden="true">{location.status === 'permission-denied' ? '!' : '⌖'}</span>
          <h2>{location.status === 'permission-denied' ? 'Ubicación desactivada' : 'Buscando tu ubicación'}</h2>
          <p>
            {location.status === 'permission-denied'
              ? 'Jefe, necesito que actives la ubicación en tu PC. Aura la volverá a consultar automáticamente cuando Windows la habilite.'
              : location.message ?? 'Consultando el servicio de ubicación de Windows…'}
          </p>
          {actionError && <p className="location-error">{actionError}</p>}
          {location.status === 'permission-denied' && (
            <button className="location-settings-button" onClick={() => void openLocationSettings()}>
              ABRIR CONFIGURACIÓN DE UBICACIÓN
            </button>
          )}
          {location.status === 'unavailable' && (
            <button className="location-settings-button" onClick={retryLocation}>
              VOLVER A INTENTAR
            </button>
          )}
          <small>Ubicación obtenida por Windows; Aura no usa la geolocalización del navegador.</small>
        </div>
      )}
    </section>
  );
}

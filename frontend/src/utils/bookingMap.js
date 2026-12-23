import axios from 'axios';
import API_URL from '@/config';

export const isCoordinate = (position) => Array.isArray(position)
  && position.length === 2
  && position.every(Number.isFinite)
  && Math.abs(position[0]) <= 90
  && Math.abs(position[1]) <= 180;

export const isAddress = (address) => typeof address?.label === 'string'
  && address.label.trim().length > 0 && isCoordinate(address.position);

const normalizeLocationText = (value) => String(value || '')
  .normalize('NFD')
  .replace(/[\u0300-\u036f]/g, '')
  .toLowerCase();

export const getAddressTransportKind = (address) => {
  const label = normalizeLocationText(address?.label);
  const kind = normalizeLocationText(address?.kind).replace(/-/g, '_');
  const isStreetAddress = /^(rue|avenue|boulevard|route|chemin|impasse|allee|allée|place|voie)\b/.test(label);
  const airportKinds = new Set(['airport', 'aerodrome', 'aeroway']);
  const stationKinds = new Set(['railway_station', 'train_station']);
  if (
    airportKinds.has(kind)
    || (!isStreetAddress && /\b(aeroport|airport|cdg|orly|beauvais|roissy|charles de gaulle)\b/.test(label))
  ) {
    return 'airport';
  }
  if (
    stationKinds.has(kind)
    || (!isStreetAddress && /\b(gare|train station|railway station|station ferroviaire)\b/.test(label))
  ) {
    return 'station';
  }
  return null;
};

export const bookingCoordinates = (addresses) => {
  if (!isAddress(addresses?.pickup) || !isAddress(addresses?.dropoff)) {
    throw new Error('Choisissez et géocodez les adresses de départ et d’arrivée.');
  }
  return {
    pickup_lat: addresses.pickup.position[0], pickup_lng: addresses.pickup.position[1],
    dropoff_lat: addresses.dropoff.position[0], dropoff_lng: addresses.dropoff.position[1],
    pickup_postcode: addresses.pickup.postcode || null,
    dropoff_postcode: addresses.dropoff.postcode || null,
    pickup_location_kind: addresses.pickup.kind || null,
    dropoff_location_kind: addresses.dropoff.kind || null,
  };
};

export const addressesFromBooking = (booking) => {
  const address = (field) => {
    const result = {
      label: booking?.[`${field}_address`],
      position: [booking?.[`${field}_lat`], booking?.[`${field}_lng`]],
      postcode: booking?.[`${field}_postcode`] || null,
      kind: booking?.[`${field}_location_kind`] || null,
    };
    if (!isAddress(result)) return null;
    return {
      label: result.label,
      position: result.position,
      ...(result.postcode ? { postcode: result.postcode } : {}),
      ...(result.kind ? { kind: result.kind } : {}),
    };
  };
  return { pickup: address('pickup'), dropoff: address('dropoff') };
};

export const mapErrorMessage = (error, fallback) => typeof error?.response?.data?.detail === 'string'
  ? error.response.data.detail : fallback;

const readAddresses = (data) => {
  if (!Array.isArray(data?.features)) throw new Error('Réponse du service d’adresses invalide.');
  return data.features.map((feature) => {
    const properties = feature.properties || {};
    const coordinates = feature.geometry?.coordinates;
    const street = [properties.housenumber, properties.street].filter(Boolean).join(' ');
    const label = [...new Set([
      properties.name, street, properties.postcode, properties.city || properties.town || properties.village,
      properties.country,
    ].filter(Boolean))].join(', ');
    const osmKind = properties.osm_key === 'railway' && properties.osm_value === 'station'
      ? 'train_station'
      : properties.osm_key === 'aeroway' || properties.osm_value === 'aerodrome'
        ? 'airport'
        : properties.osm_value || properties.type || null;
    return {
      label,
      position: coordinates ? [coordinates[1], coordinates[0]] : null,
      postcode: properties.postcode || null,
      kind: osmKind,
    };
  }).filter(isAddress);
};

export const searchAddresses = async (query, signal) => {
  const response = await axios.post(`${API_URL}/api/map/search`, { q: query }, {
    signal,
    timeout: 15000,
    withCredentials: true,
  });
  return readAddresses(response.data);
};

export const reverseAddress = async (position, signal) => {
  if (!isCoordinate(position)) throw new Error('Position invalide.');
  const response = await axios.post(`${API_URL}/api/map/reverse`, { lat: position[0], lng: position[1] }, {
    signal,
    timeout: 15000,
    withCredentials: true,
  });
  const address = readAddresses(response.data)[0];
  if (!address) throw new Error('Aucune adresse trouvée à cet endroit. Choisissez un autre point.');
  return address;
};

export const fetchDrivingRoute = async (pickup, dropoff, signal) => {
  if (!isAddress(pickup) || !isAddress(dropoff)) throw new Error('Adresses invalides.');
  const response = await axios.post(`${API_URL}/api/map/route`, {
    pickup: { lat: pickup.position[0], lng: pickup.position[1] },
    dropoff: { lat: dropoff.position[0], lng: dropoff.position[1] },
  }, {
    signal,
    timeout: 15000,
    withCredentials: true,
  });
  const route = response.data?.routes?.[0];
  const positions = route?.geometry?.coordinates?.map((point) => [point[1], point[0]]);
  if (response.data?.code !== 'Ok' || !(route?.distance > 0) || !Number.isFinite(route.distance)
    || !(route.duration > 0) || !Number.isFinite(route.duration)
    || !positions || positions.length < 2 || !positions.every(isCoordinate)) {
    throw new Error('Aucun itinéraire routier disponible entre ces adresses.');
  }
  return {
    positions,
    distanceKm: Math.max(0.1, Math.round(route.distance / 100) / 10),
    durationMinutes: Math.max(1, Math.ceil(route.duration / 60)),
  };
};

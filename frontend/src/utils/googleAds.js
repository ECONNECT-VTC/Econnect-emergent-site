import {
  GA4_MEASUREMENT_ID,
  initializePublicAnalytics,
  isPublicAnalyticsPath,
} from '@/utils/analytics';

const GOOGLE_ADS_BOOKING_CONVERSION = 'AW-18623453589/lFqDCNnRgckdEJWzrbBF';
const GA4_EVENT_STORAGE_PREFIX = 'ga4_funnel_tracked_';
const trackedGa4Events = new Set();

const readTrackedEvent = (storageKey) => {
  try {
    return window.sessionStorage.getItem(storageKey) === '1';
  } catch {
    return trackedGa4Events.has(storageKey);
  }
};

const rememberTrackedEvent = (storageKey) => {
  try {
    window.sessionStorage.setItem(storageKey, '1');
  } catch {
    trackedGa4Events.add(storageKey);
  }
};

const trackGa4Event = (eventName, parameters = {}, dedupeKey = eventName) => {
  if (typeof window === 'undefined' || !isPublicAnalyticsPath(window.location.pathname)) {
    return false;
  }
  if (typeof window.gtag !== 'function' && !Array.isArray(window.dataLayer)) {
    initializePublicAnalytics(window.location.pathname);
  }

  const storageKey = `${GA4_EVENT_STORAGE_PREFIX}${eventName}_${dedupeKey}`;
  if (readTrackedEvent(storageKey)) return false;

  const eventParameters = {
    send_to: GA4_MEASUREMENT_ID,
    ...parameters,
  };
  if (typeof window.gtag === 'function') {
    window.gtag('event', eventName, eventParameters);
  } else if (Array.isArray(window.dataLayer)) {
    window.dataLayer.push(['event', eventName, eventParameters]);
  } else {
    return false;
  }
  rememberTrackedEvent(storageKey);
  return true;
};

const normalizeText = (value) => String(value || '')
  .normalize('NFD')
  .replace(/[\u0300-\u036f]/g, '')
  .toLowerCase();

export const classifyTripType = (pickup, dropoff) => {
  const route = normalizeText(`${pickup || ''} ${dropoff || ''}`);
  if (route.includes('disney')) return 'disney';
  if (route.includes('beauvais') || route.includes('bva')) return 'beauvais';
  if (route.includes('cdg') || route.includes('roissy') || route.includes('charles de gaulle')) return 'cdg';
  if (route.includes('orly')) return 'orly';
  return 'other';
};

export const classifyVehicleType = (value) => {
  const vehicle = normalizeText(value);
  if (vehicle.includes('van')) return 'van';
  if (vehicle.includes('berline')) return 'berline';
  return 'other';
};

const normalizeClickSource = (source) => {
  const allowedSources = new Set([
    'bottom_bar',
    'floating',
    'footer',
    'header',
    'hero',
    'quote',
    'services',
  ]);
  return allowedSources.has(source) ? source : 'other';
};

const trackContactClick = (eventName, source) => {
  const clickSource = normalizeClickSource(source);
  return trackGa4Event(eventName, {
    event_category: 'contact',
    click_source: clickSource,
    event_label: clickSource,
  }, clickSource);
};

export const trackWhatsAppClick = (source) => trackContactClick('whatsapp_click', source);

export const trackPhoneClick = (source) => trackContactClick('phone_click', source);

export const trackBookingClick = (source, mode) => {
  const clickSource = normalizeClickSource(source);
  const modeParameters = mode ? { mode } : {};
  return trackGa4Event('booking_click', {
    event_category: 'booking',
    click_source: clickSource,
    event_label: clickSource,
    ...modeParameters,
  }, [clickSource, mode].filter(Boolean).join('_'));
};

export const trackFormStart = (mode) => trackGa4Event(
  'form_start',
  typeof mode === 'string' && mode ? { mode } : {},
  typeof mode === 'string' && mode ? mode : 'default',
);

export const trackPickupSelected = () => trackGa4Event('pickup_selected');

export const trackDropoffSelected = () => trackGa4Event('dropoff_selected');

export const trackDateSelected = () => trackGa4Event('date_selected');

export const trackPriceShown = ({
  pickup,
  dropoff,
  transferType = 'simple',
  vehicle,
  price,
  mode,
}) => {
  const normalizedPrice = Number(price);
  if (!Number.isFinite(normalizedPrice) || normalizedPrice <= 0) return false;

  const tripType = classifyTripType(pickup, dropoff);
  const vehicleType = classifyVehicleType(vehicle);
  const roundedPrice = Number(normalizedPrice.toFixed(2));
  const signature = [tripType, transferType, vehicleType, String(roundedPrice), mode].filter(Boolean).join('_');

  return trackGa4Event('price_shown', {
    trip_type: tripType,
    transfer_type: transferType,
    vehicle_type: vehicleType,
    price: roundedPrice,
    currency: 'EUR',
    ...(mode ? { mode } : {}),
  }, signature);
};

const QUOTE_ERROR_REASONS = new Set([
  'address_search_unavailable',
  'addresses_required',
  'no_rate',
  'pricing_unavailable',
  'route_unavailable',
]);

export const trackQuoteError = (reason) => {
  const safeReason = QUOTE_ERROR_REASONS.has(reason) ? reason : 'pricing_unavailable';
  return trackGa4Event('quote_error', {
    error_reason: safeReason,
  });
};

export const trackBookingConversion = (bookingId) => {
  if (
    !bookingId
    || typeof window === 'undefined'
    || !isPublicAnalyticsPath(window.location.pathname)
  ) {
    return false;
  }
  if (typeof window.gtag !== 'function') initializePublicAnalytics(window.location.pathname);
  if (typeof window.gtag !== 'function') return false;

  const storageKey = `booking_conversion_tracked_${bookingId}`;
  try {
    if (window.sessionStorage.getItem(storageKey)) return false;
    window.gtag('event', 'conversion', {
      send_to: GOOGLE_ADS_BOOKING_CONVERSION,
      value: 0,
      currency: 'EUR',
    });
    window.sessionStorage.setItem(storageKey, '1');
    return true;
  } catch {
    return false;
  }
};

const bookingConfirmationParameters = (bookingId, amount) => {
  const transactionId = String(bookingId || '');
  const value = Number(amount);
  if (!transactionId || !Number.isFinite(value) || value <= 0) return null;
  return {
    transaction_id: transactionId,
    value: Number(value.toFixed(2)),
    currency: 'EUR',
    event_category: 'booking',
  };
};

export const trackGenerateLead = (bookingId, amount) => {
  const parameters = bookingConfirmationParameters(bookingId, amount);
  if (!parameters) return false;
  return trackGa4Event('generate_lead', parameters, String(bookingId));
};

export const trackBookingConfirmed = (bookingId, amount) => {
  const parameters = bookingConfirmationParameters(bookingId, amount);
  if (!parameters) return false;
  return trackGa4Event('booking_confirmed', parameters, String(bookingId));
};

export const trackPaymentStarted = (bookingId) => trackGa4Event('payment_started', {
  event_category: 'booking',
  payment_method: 'online',
}, String(bookingId || '').slice(0, 24));

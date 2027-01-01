export const GA4_MEASUREMENT_ID = 'G-X58BT0BG10';
export const GOOGLE_ADS_ID = 'AW-18623453589';

const INTERNAL_ROUTE_SEGMENTS = new Set(['admin', 'client', 'driver', 'login']);
const ID_SEGMENT = /^(?:\d+|[0-9a-f]{8}-[0-9a-f-]{27,}|[0-9a-f]{12,}|(?:booking|client|driver)[_-](?:[a-f0-9]{6,}|[a-z0-9]*\d[a-z0-9]*))$/i;

let initialized = false;
const ATTRIBUTION_PARAMETERS = new Set([
  'utm_source',
  'utm_medium',
  'utm_campaign',
  'utm_term',
  'utm_content',
  'utm_id',
  'gclid',
  'gbraid',
  'wbraid',
]);

const decodePathSegment = (segment) => {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
};

export const isInternalAnalyticsPath = (pathname = '') => {
  const segments = String(pathname || '')
    .split('/')
    .filter(Boolean)
    .map(decodePathSegment);
  return segments.some((segment) => INTERNAL_ROUTE_SEGMENTS.has(segment.toLowerCase()));
};

export const isPublicAnalyticsPath = (pathname = '') => (
  !isInternalAnalyticsPath(pathname)
);

export const sanitizeAnalyticsPath = (pathname = '/') => {
  const sanitized = String(pathname || '/')
    .split('/')
    .map((segment) => ID_SEGMENT.test(decodePathSegment(segment)) ? ':id' : segment)
    .join('/');
  return sanitized.startsWith('/') ? sanitized : `/${sanitized}`;
};

export const sanitizeAnalyticsSearch = (search = '') => {
  const source = new URLSearchParams(search);
  const safe = new URLSearchParams();
  ATTRIBUTION_PARAMETERS.forEach((name) => {
    const value = source.get(name);
    if (value) safe.set(name, value);
  });
  const sanitized = safe.toString();
  return sanitized ? `?${sanitized}` : '';
};

export const sanitizeAnalyticsLocation = (origin, pathname, search = '') => (
  `${origin}${sanitizeAnalyticsPath(pathname)}${sanitizeAnalyticsSearch(search)}`
);

const loadAnalyticsScript = () => {
  if (document.querySelector('script[data-google-analytics]')) return;
  const script = document.createElement('script');
  script.async = true;
  script.src = `https://www.googletagmanager.com/gtag/js?id=${GA4_MEASUREMENT_ID}`;
  script.dataset.googleAnalytics = GA4_MEASUREMENT_ID;
  document.head.appendChild(script);
};

export const initializePublicAnalytics = (pathname = window.location.pathname) => {
  if (typeof window === 'undefined' || !isPublicAnalyticsPath(pathname)) return false;

  window.dataLayer = window.dataLayer || [];
  window.gtag = window.gtag || function gtag(...args) {
    window.dataLayer.push(args);
  };
  loadAnalyticsScript();

  if (!initialized) {
    window.gtag('js', new Date());
    window.gtag('config', GA4_MEASUREMENT_ID, { send_page_view: false });
    window.gtag('config', GOOGLE_ADS_ID, { send_page_view: false });
    initialized = true;
  }
  return true;
};

export const trackPublicPageView = (
  pathname = window.location.pathname,
  search = window.location.search,
) => {
  if (pathname === '/') return false;
  if (!initializePublicAnalytics(pathname)) return false;

  const pagePath = sanitizeAnalyticsPath(pathname);
  window.gtag('event', 'page_view', {
    send_to: GA4_MEASUREMENT_ID,
    page_path: pagePath,
    page_location: sanitizeAnalyticsLocation(window.location.origin, pagePath, search),
    page_title: document.title,
  });
  return true;
};

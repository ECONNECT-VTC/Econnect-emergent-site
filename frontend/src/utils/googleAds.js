const GOOGLE_ADS_BOOKING_CONVERSION = 'AW-18623453589/lFqDCNnRgckdEJWzrbBF';

export const trackQuoteConversion = () => {
  if (typeof window === 'undefined' || typeof window.gtag !== 'function') {
    return false;
  }

  window.gtag('event', 'generate_lead', {
    lead_type: 'whatsapp_quote',
    value: 0,
    currency: 'EUR',
  });
  return true;
};

export const trackBookingConversion = (bookingId) => {
  if (!bookingId || typeof window === 'undefined' || typeof window.gtag !== 'function') {
    return false;
  }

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

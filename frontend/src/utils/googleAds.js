const GOOGLE_ADS_BOOKING_CONVERSION = 'AW-18623453589/lFqDCNnRgckdEJWzrbBF';

const trackContactClick = (eventName) => {
  if (typeof window === 'undefined' || typeof window.gtag !== 'function') {
    return false;
  }

  window.gtag('event', eventName, {
    event_category: 'contact',
    event_label: 'ads_landing',
  });
  return true;
};

export const trackWhatsAppClick = () => trackContactClick('whatsapp_click');

export const trackPhoneClick = () => trackContactClick('phone_click');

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

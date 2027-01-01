import {
  classifyTripType,
  classifyVehicleType,
  trackBookingConversion,
  trackBookingClick,
  trackDateSelected,
  trackDropoffSelected,
  trackFormStart,
  trackGenerateLead,
  trackBookingConfirmed,
  trackPhoneClick,
  trackPickupSelected,
  trackPriceShown,
  trackQuoteError,
  trackWhatsAppClick,
} from './googleAds';

describe('trackBookingConversion', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/fr');
    window.sessionStorage.clear();
    window.gtag = jest.fn();
  });

  it('tracks a confirmed booking once per booking', () => {
    expect(trackBookingConversion('booking-1')).toBe(true);
    expect(trackBookingConversion('booking-1')).toBe(false);
    expect(window.gtag).toHaveBeenCalledTimes(1);
    expect(window.gtag).toHaveBeenCalledWith('event', 'conversion', {
      send_to: 'AW-18623453589/lFqDCNnRgckdEJWzrbBF',
      value: 0,
      currency: 'EUR',
    });
  });

  it('does not track interactions without a confirmed booking', () => {
    expect(trackBookingConversion()).toBe(false);
    expect(window.gtag).not.toHaveBeenCalled();
  });

  it('does not send Ads conversions or GA4 events from internal routes', () => {
    window.history.replaceState({}, '', '/fr/%63lient/bookings/booking-1');

    expect(trackBookingConversion('booking-1')).toBe(false);
    expect(trackFormStart()).toBe(false);
    expect(trackBookingClick('quote')).toBe(false);
    expect(window.gtag).not.toHaveBeenCalled();
  });

  it('tracks contact clicks separately from lead conversions', () => {
    expect(trackWhatsAppClick('hero')).toBe(true);
    expect(trackPhoneClick('bottom_bar')).toBe(true);
    expect(window.gtag).toHaveBeenNthCalledWith(1, 'event', 'whatsapp_click', {
      send_to: 'G-X58BT0BG10',
      event_category: 'contact',
      click_source: 'hero',
      event_label: 'hero',
    });
    expect(window.gtag).toHaveBeenNthCalledWith(2, 'event', 'phone_click', {
      send_to: 'G-X58BT0BG10',
      event_category: 'contact',
      click_source: 'bottom_bar',
      event_label: 'bottom_bar',
    });
  });

  it('initializes the public tracker and records the conversion when gtag is unavailable', () => {
    window.gtag = undefined;

    expect(trackBookingConversion('booking-2')).toBe(true);
    expect(window.sessionStorage.getItem('booking_conversion_tracked_booking-2')).toBe('1');
    expect(window.dataLayer).toContainEqual(['event', 'conversion', {
      send_to: 'AW-18623453589/lFqDCNnRgckdEJWzrbBF',
      value: 0,
      currency: 'EUR',
    }]);
  });
});

describe('GA4 booking funnel', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/fr');
    window.sessionStorage.clear();
    window.gtag = jest.fn();
  });

  it('tracks each completed funnel step once per session visit', () => {
    expect(trackFormStart()).toBe(true);
    expect(trackFormStart()).toBe(false);
    expect(trackPickupSelected()).toBe(true);
    expect(trackPickupSelected()).toBe(false);
    expect(trackDropoffSelected()).toBe(true);
    expect(trackDropoffSelected()).toBe(false);
    expect(trackDateSelected()).toBe(true);
    expect(trackDateSelected()).toBe(false);

    expect(window.gtag.mock.calls.map(([type, eventName]) => [type, eventName])).toEqual([
      ['event', 'form_start'],
      ['event', 'pickup_selected'],
      ['event', 'dropoff_selected'],
      ['event', 'date_selected'],
    ]);
  });

  it('tracks a confirmed lead once with its booking value and transaction id', () => {
    expect(trackGenerateLead('booking-123456', 120.555)).toBe(true);
    expect(trackBookingConfirmed('booking-123456', 120.555)).toBe(true);
    expect(trackGenerateLead('booking-123456', 120.555)).toBe(false);
    expect(trackBookingConfirmed('booking-123456', 120.555)).toBe(false);

    expect(window.gtag).toHaveBeenNthCalledWith(1, 'event', 'generate_lead', {
      send_to: 'G-X58BT0BG10',
      event_category: 'booking',
      value: 120.56,
      currency: 'EUR',
      transaction_id: 'booking-123456',
    });
    expect(window.gtag).toHaveBeenNthCalledWith(2, 'event', 'booking_confirmed', {
      send_to: 'G-X58BT0BG10',
      event_category: 'booking',
      value: 120.56,
      currency: 'EUR',
      transaction_id: 'booking-123456',
    });
  });

  it('does not track confirmation events without a valid booking amount', () => {
    expect(trackGenerateLead('booking-1', 0)).toBe(false);
    expect(trackBookingConfirmed('', 120)).toBe(false);
    expect(window.gtag).not.toHaveBeenCalled();
  });

  it('distinguishes booking modes for landing form and price events', () => {
    expect(trackFormStart('trajet')).toBe(true);
    expect(trackFormStart('immediat')).toBe(true);
    expect(trackBookingClick('quote', 'mise_a_disposition')).toBe(true);
    expect(trackPriceShown({
      pickup: 'Paris',
      dropoff: 'Paris',
      transferType: 'disposition',
      vehicle: 'Van',
      price: 180,
      mode: 'mise_a_disposition',
    })).toBe(true);

    expect(window.gtag).toHaveBeenNthCalledWith(1, 'event', 'form_start', {
      send_to: 'G-X58BT0BG10',
      mode: 'trajet',
    });
    expect(window.gtag).toHaveBeenNthCalledWith(2, 'event', 'form_start', {
      send_to: 'G-X58BT0BG10',
      mode: 'immediat',
    });
    expect(window.gtag).toHaveBeenNthCalledWith(3, 'event', 'booking_click', {
      send_to: 'G-X58BT0BG10',
      event_category: 'booking',
      click_source: 'quote',
      event_label: 'quote',
      mode: 'mise_a_disposition',
    });
    expect(window.gtag).toHaveBeenNthCalledWith(4, 'event', 'price_shown', {
      send_to: 'G-X58BT0BG10',
      trip_type: 'other',
      transfer_type: 'disposition',
      vehicle_type: 'van',
      price: 180,
      currency: 'EUR',
      mode: 'mise_a_disposition',
    });
  });

  it('queues events when gtag has not initialized yet and tracks each click source', () => {
    window.gtag = undefined;
    window.dataLayer = [];

    expect(trackPickupSelected()).toBe(true);
    expect(trackBookingClick('hero')).toBe(true);
    expect(trackBookingClick('bottom_bar')).toBe(true);
    expect(window.dataLayer).toEqual([
      ['event', 'pickup_selected', { send_to: 'G-X58BT0BG10' }],
      ['event', 'booking_click', {
        send_to: 'G-X58BT0BG10',
        event_category: 'booking',
        click_source: 'hero',
        event_label: 'hero',
      }],
      ['event', 'booking_click', {
        send_to: 'G-X58BT0BG10',
        event_category: 'booking',
        click_source: 'bottom_bar',
        event_label: 'bottom_bar',
      }],
    ]);
  });

  it('tracks a new price when its amount or selection changes without sending addresses', () => {
    const pickup = '12 Rue Exemple, 75008 Paris';
    const dropoff = 'Aéroport Charles de Gaulle, Roissy';

    expect(trackPriceShown({
      pickup,
      dropoff,
      transferType: 'simple',
      vehicle: 'Berline',
      price: 82.456,
    })).toBe(true);
    expect(trackPriceShown({
      pickup,
      dropoff,
      transferType: 'simple',
      vehicle: 'Berline',
      price: 82.456,
    })).toBe(false);
    expect(trackPriceShown({
      pickup,
      dropoff,
      transferType: 'simple',
      vehicle: 'Berline',
      price: 92,
    })).toBe(true);

    expect(window.gtag).toHaveBeenNthCalledWith(1, 'event', 'price_shown', {
      send_to: 'G-X58BT0BG10',
      trip_type: 'cdg',
      transfer_type: 'simple',
      vehicle_type: 'berline',
      price: 82.46,
      currency: 'EUR',
    });
    expect(JSON.stringify(window.gtag.mock.calls)).not.toContain(pickup);
    expect(JSON.stringify(window.gtag.mock.calls)).not.toContain(dropoff);
  });

  it('deduplicates quote errors and replaces unknown reasons with a safe category', () => {
    expect(trackQuoteError('Server returned 1 Rue Confidentielle')).toBe(true);
    expect(trackQuoteError('no_rate')).toBe(false);
    expect(window.gtag).toHaveBeenCalledTimes(1);
    expect(window.gtag).toHaveBeenCalledWith('event', 'quote_error', {
      send_to: 'G-X58BT0BG10',
      error_reason: 'pricing_unavailable',
    });
  });

  it('classifies route and vehicle labels without returning the labels', () => {
    expect(classifyTripType('Paris', 'Disneyland Paris')).toBe('disney');
    expect(classifyTripType('BVA Aéroport', 'Paris')).toBe('beauvais');
    expect(classifyVehicleType('Van 7 places')).toBe('van');
    expect(classifyVehicleType('Berline premium')).toBe('berline');
  });
});

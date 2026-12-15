import { trackBookingConversion, trackCallConversion, trackQuoteConversion } from './googleAds';

describe('trackBookingConversion', () => {
  beforeEach(() => {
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

  describe('trackQuoteConversion', () => {
    beforeEach(() => {
      window.gtag = jest.fn();
    });

    it('tracks a quote request separately from booking conversions', () => {
      expect(trackQuoteConversion()).toBe(true);
      expect(window.gtag).toHaveBeenCalledWith('event', 'generate_lead', {
        lead_type: 'whatsapp_quote',
        value: 0,
        currency: 'EUR',
      });
    });

    it('does not fail when Google Ads is unavailable', () => {
      window.gtag = undefined;
      expect(trackQuoteConversion()).toBe(false);
    });
  });

  it('tracks phone calls as leads', () => {
    expect(trackCallConversion()).toBe(true);
    expect(window.gtag).toHaveBeenCalledWith('event', 'generate_lead', {
      lead_type: 'phone_call',
      value: 0,
      currency: 'EUR',
    });
  });

  it('does not mark the booking as tracked when gtag is unavailable', () => {
    window.gtag = undefined;

    expect(trackBookingConversion('booking-2')).toBe(false);
    expect(window.sessionStorage.getItem('booking_conversion_tracked_booking-2')).toBeNull();
  });
});

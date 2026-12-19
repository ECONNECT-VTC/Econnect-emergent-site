import { trackBookingConversion } from './googleAds';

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

  it('does not track interactions without a confirmed booking', () => {
    expect(trackBookingConversion()).toBe(false);
    expect(window.gtag).not.toHaveBeenCalled();
  });

  it('does not mark the booking as tracked when gtag is unavailable', () => {
    window.gtag = undefined;

    expect(trackBookingConversion('booking-2')).toBe(false);
    expect(window.sessionStorage.getItem('booking_conversion_tracked_booking-2')).toBeNull();
  });
});

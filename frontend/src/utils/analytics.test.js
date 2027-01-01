describe('public analytics routing', () => {
  let analytics;

  beforeEach(() => {
    jest.resetModules();
    window.history.replaceState({}, '', '/fr');
    window.gtag = undefined;
    window.dataLayer = [];
    document.querySelectorAll('script[data-google-analytics]').forEach((script) => script.remove());
    analytics = require('./analytics');
  });

  it.each([
    '/fr/admin',
    '/en/admin/bookings',
    '/fr/driver',
    '/de/driver/earnings',
    '/fr/client/bookings/booking-123',
    '/fr/login',
    '/fr/%61dmin',
    '/en/%64river/earnings',
    '/de/%63lient/bookings/booking-123',
    '/it/%6Cogin',
  ])('excludes internal route %s', (pathname) => {
    expect(analytics.isPublicAnalyticsPath(pathname)).toBe(false);
  });

  it.each([
    '/fr',
    '/en/vtc-paris',
    '/fr/booking/confirmation',
  ])('keeps public route %s measurable', (pathname) => {
    expect(analytics.isPublicAnalyticsPath(pathname)).toBe(true);
  });

  it('removes IDs and query-like data from outbound page URLs', () => {
    expect(analytics.sanitizeAnalyticsPath('/fr/client-booking/booking-123456')).toBe(
      '/fr/client-booking/:id',
    );
    expect(analytics.sanitizeAnalyticsPath('/fr/booking/550e8400-e29b-41d4-a716-446655440000')).toBe(
      '/fr/booking/:id',
    );
  });

  it('does not load or initialize GA4 on a direct internal visit', () => {
    expect(analytics.trackPublicPageView('/fr/admin')).toBe(false);
    expect(window.gtag).toBeUndefined();
    expect(window.dataLayer).toEqual([]);
    expect(document.querySelector('script[data-google-analytics]')).toBeNull();
  });

  it('tracks public SPA visits and suppresses the internal transition', () => {
    expect(analytics.trackPublicPageView('/fr')).toBe(true);
    expect(analytics.trackPublicPageView('/fr/driver')).toBe(false);
    expect(analytics.trackPublicPageView('/fr/booking/confirmation')).toBe(true);

    expect(document.querySelectorAll('script[data-google-analytics]')).toHaveLength(1);
    expect(window.gtag).toEqual(expect.any(Function));
    expect(window.dataLayer.filter(([type, name]) => type === 'event' && name === 'page_view')).toEqual([
      ['event', 'page_view', {
        send_to: 'G-X58BT0BG10',
        page_path: '/fr',
        page_location: `${window.location.origin}/fr`,
        page_title: document.title,
      }],
      ['event', 'page_view', {
        send_to: 'G-X58BT0BG10',
        page_path: '/fr/booking/confirmation',
        page_location: `${window.location.origin}/fr/booking/confirmation`,
        page_title: document.title,
      }],
    ]);
  });

  it('never includes an ID or query string in a public page_view', () => {
    window.history.replaceState({}, '', '/fr/booking/123456?booking_id=secret#payment');
    analytics.trackPublicPageView(window.location.pathname);

    const pageView = window.dataLayer.find(([type, name]) => type === 'event' && name === 'page_view');
    expect(pageView[2]).toEqual({
      send_to: 'G-X58BT0BG10',
      page_path: '/fr/booking/:id',
      page_location: `${window.location.origin}/fr/booking/:id`,
      page_title: document.title,
    });
    expect(JSON.stringify(pageView)).not.toContain('secret');
    expect(JSON.stringify(pageView)).not.toContain('123456');
  });

  it('preserves attribution parameters while removing sensitive query values', () => {
    analytics.trackPublicPageView(
      '/fr/booking/123456',
      '?utm_source=google&utm_medium=cpc&utm_campaign=paris&gclid=ads-click&booking_id=secret&token=private',
    );

    const pageView = window.dataLayer.find(([type, name]) => type === 'event' && name === 'page_view');
    expect(pageView[2].page_path).toBe('/fr/booking/:id');
    expect(pageView[2].page_location).toBe(
      `${window.location.origin}/fr/booking/:id?utm_source=google&utm_medium=cpc&utm_campaign=paris&gclid=ads-click`,
    );
    expect(JSON.stringify(pageView)).not.toContain('secret');
    expect(JSON.stringify(pageView)).not.toContain('private');
  });
});

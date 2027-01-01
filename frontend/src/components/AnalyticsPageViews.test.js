import { act, StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let mockPathname = '/fr';
let mockSearch = '?utm_source=google';
const mockTrackPublicPageView = jest.fn(() => true);

jest.mock('react-router-dom', () => ({
  useLocation: () => ({ pathname: mockPathname, search: mockSearch }),
}), { virtual: true });
jest.mock('@/utils/analytics', () => ({
  trackPublicPageView: (...args) => mockTrackPublicPageView(...args),
}), { virtual: true });

const AnalyticsPageViews = require('./AnalyticsPageViews').default;

describe('AnalyticsPageViews', () => {
  let container;
  let root;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    mockPathname = '/fr';
    mockSearch = '?utm_source=google';
    mockTrackPublicPageView.mockClear();
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  const render = async () => {
    await act(async () => {
      root.render(
        <StrictMode>
          <AnalyticsPageViews />
        </StrictMode>
      );
    });
  };

  it('tracks once on mount and suppresses duplicate renders', async () => {
    await render();
    await render();

    expect(mockTrackPublicPageView).toHaveBeenCalledTimes(1);
    expect(mockTrackPublicPageView).toHaveBeenCalledWith('/fr', '?utm_source=google');
  });

  it('observes internal navigation and measures the return to public', async () => {
    await render();

    mockPathname = '/fr/driver';
    mockSearch = '';
    await render();

    mockPathname = '/fr';
    await render();

    expect(mockTrackPublicPageView.mock.calls).toEqual([
      ['/fr', '?utm_source=google'],
      ['/fr/driver', ''],
      ['/fr', ''],
    ]);
  });
});

import { act } from 'react';
import { createRoot } from 'react-dom/client';
import axios from 'axios';
import { useDriverInvoices, useInvoices } from './useInvoices';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
jest.mock('axios');
jest.mock('@/config', () => 'http://api.test', { virtual: true });

describe('invoice summaries', () => {
  let container;
  let root;
  beforeEach(() => {
    jest.clearAllMocks();
    container = document.createElement('div');
    root = createRoot(container);
  });
  afterEach(async () => { await act(async () => root.unmount()); });

  it('uses the authoritative admin totals, not the paginated initial-invoice rows', async () => {
    axios.get.mockImplementation((url) => Promise.resolve({ data: url.endsWith('/stats')
      ? { total_revenue_ttc: 120, total_commission_ttc: 12, total_driver_earnings: 108, completed_bookings_count: 2 }
      : [{ id: 'one', price_ttc: 10, commission_ttc: 1, driver_earning: 9 }] }));
    function Summary() {
      const { stats, error } = useInvoices();
      return <p>{JSON.stringify({ stats, error })}</p>;
    }
    await act(async () => root.render(<Summary />));
    const result = JSON.parse(container.textContent);
    expect(result.stats).toEqual({ totalClient: 120, totalCommission: 12, totalDriver: 108, count: 2 });
    expect(result.error).toBe('');
  });

  it('accepts financial totals serialized as numbers in strings', async () => {
    axios.get.mockImplementation((url) => Promise.resolve({ data: url.endsWith('/stats')
      ? { total_revenue_ttc: '120.50', total_commission_ttc: '12.05', total_driver_earnings: '108.45', completed_bookings_count: '2' }
      : [{ id: 'one' }] }));
    function Summary() {
      const { stats, error } = useInvoices();
      return <p>{JSON.stringify({ stats, error })}</p>;
    }
    await act(async () => root.render(<Summary />));
    const result = JSON.parse(container.textContent);
    expect(result.stats).toEqual({ totalClient: 120.5, totalCommission: 12.05, totalDriver: 108.45, count: 2 });
    expect(result.error).toBe('');
  });

  it('keeps documents available when the financial summary endpoint fails', async () => {
    axios.get.mockImplementation((url) => url.endsWith('/stats')
      ? Promise.reject(new Error('stats unavailable'))
      : Promise.resolve({ data: [{ id: 'one', price_ttc: 10, commission_ttc: 1, driver_earning: 9 }] }));
    function Summary() {
      const { bookings, stats, error, loading } = useInvoices();
      return <p>{JSON.stringify({ bookings, stats, error, loading })}</p>;
    }
    await act(async () => root.render(<Summary />));
    const result = JSON.parse(container.textContent);
    expect(result.bookings).toHaveLength(1);
    expect(result.stats).toEqual({ totalClient: 10, totalCommission: 1, totalDriver: 9, count: 1 });
    expect(result.loading).toBe(false);
    expect(result.error).toContain('documents restent accessibles');
  });

  it('does not wait for a slow summary before exposing available documents', async () => {
    let resolveStats;
    axios.get.mockImplementation((url) => {
      if (!url.endsWith('/stats')) return Promise.resolve({ data: [{ id: 'one', price_ttc: 10 }] });
      return new Promise((resolve) => { resolveStats = resolve; });
    });
    function Summary() {
      const { bookings, loading } = useInvoices();
      return <p>{JSON.stringify({ bookings, loading })}</p>;
    }
    await act(async () => root.render(<Summary />));
    await act(async () => Promise.resolve());
    expect(JSON.parse(container.textContent)).toEqual({
      bookings: [{ id: 'one', price_ttc: 10 }],
      loading: false,
    });
    resolveStats({ data: {
      total_revenue_ttc: 10,
      total_commission_ttc: 0,
      total_driver_earnings: 0,
      completed_bookings_count: 1,
    } });
    await act(async () => Promise.resolve());
  });

  it('ignores stale document and summary results from an older refresh', async () => {
    let resolveOldBookings;
    let resolveOldStats;
    let requestCount = 0;
    axios.get.mockImplementation((url) => {
      if (url.endsWith('/completed-bookings')) {
        requestCount += 1;
        if (requestCount === 1) return new Promise((resolve) => { resolveOldBookings = resolve; });
        return Promise.resolve({ data: [{ id: 'new' }] });
      }
      if (!resolveOldStats) return new Promise((resolve) => { resolveOldStats = resolve; });
      return Promise.resolve({ data: {
        total_revenue_ttc: 20,
        total_commission_ttc: 2,
        total_driver_earnings: 18,
        completed_bookings_count: 1,
      } });
    });
    let refresh;
    function Summary() {
      const invoiceState = useInvoices();
      refresh = invoiceState.refetch;
      return <p>{JSON.stringify({ bookings: invoiceState.bookings, stats: invoiceState.stats })}</p>;
    }
    await act(async () => root.render(<Summary />));
    await act(async () => refresh());
    await act(async () => Promise.resolve());

    resolveOldBookings({ data: [{ id: 'old' }] });
    resolveOldStats({ data: {
      total_revenue_ttc: 10,
      total_commission_ttc: 1,
      total_driver_earnings: 9,
      completed_bookings_count: 1,
    } });
    await act(async () => Promise.resolve());

    const result = JSON.parse(container.textContent);
    expect(result.bookings).toEqual([{ id: 'new' }]);
    expect(result.stats).toEqual({ totalClient: 20, totalCommission: 2, totalDriver: 18, count: 1 });
  });

  it('keeps authoritative stats when the document list endpoint fails', async () => {
    axios.get.mockImplementation((url) => url.endsWith('/stats')
      ? Promise.resolve({ data: {
          total_revenue_ttc: 120,
          total_commission_ttc: 12,
          total_driver_earnings: 108,
          completed_bookings_count: 2,
        } })
      : Promise.reject(new Error('documents unavailable')));
    function Summary() {
      const { bookings, stats, error } = useInvoices();
      return <p>{JSON.stringify({ bookings, stats, error })}</p>;
    }
    await act(async () => root.render(<Summary />));
    await act(async () => Promise.resolve());
    const result = JSON.parse(container.textContent);
    expect(result.bookings).toEqual([]);
    expect(result.stats).toEqual({ totalClient: 120, totalCommission: 12, totalDriver: 108, count: 2 });
    expect(result.error).toBe('Erreur lors du chargement des factures');
  });

  it('does not let late stats hide a document loading failure', async () => {
    let resolveStats;
    axios.get.mockImplementation((url) => url.endsWith('/stats')
      ? new Promise((resolve) => { resolveStats = resolve; })
      : Promise.reject(new Error('documents unavailable')));
    function Summary() {
      const { stats, error } = useInvoices();
      return <p>{JSON.stringify({ stats, error })}</p>;
    }
    await act(async () => root.render(<Summary />));
    await act(async () => Promise.resolve());
    expect(JSON.parse(container.textContent).error).toBe('Erreur lors du chargement des factures');

    resolveStats({ data: {
      total_revenue_ttc: 120,
      total_commission_ttc: 12,
      total_driver_earnings: 108,
      completed_bookings_count: 2,
    } });
    await act(async () => Promise.resolve());
    const result = JSON.parse(container.textContent);
    expect(result.stats).toEqual({ totalClient: 120, totalCommission: 12, totalDriver: 108, count: 2 });
    expect(result.error).toBe('Erreur lors du chargement des factures');
  });

  it('rejects blank summary values and ignores invalid fallback amounts', async () => {
    axios.get.mockImplementation((url) => Promise.resolve({ data: url.endsWith('/stats')
      ? { total_revenue_ttc: '', total_commission_ttc: null, total_driver_earnings: ' ', completed_bookings_count: false }
      : [
          { id: 'one', price_ttc: 10, commission_ttc: 1, driver_earning: 9 },
          { id: 'two', price_ttc: 'N/A', commission_ttc: Infinity, driver_earning: null },
        ] }));
    function Summary() {
      const { stats, error } = useInvoices();
      return <p>{JSON.stringify({ stats, error })}</p>;
    }
    await act(async () => root.render(<Summary />));
    await act(async () => Promise.resolve());
    const result = JSON.parse(container.textContent);
    expect(result.stats).toEqual({ totalClient: 10, totalCommission: 1, totalDriver: 9, count: 2 });
    expect(result.error).toContain('documents restent accessibles');
  });

  it('adds only the net supplementary driver share to the initial course earnings', async () => {
    axios.get.mockImplementation((url) => Promise.resolve({ data: url.endsWith('/supplementary-invoices')
      ? { totals: { driver_cents: 1800 } } : [{ booking_id: 'one', driver_earning: 90 }] }));
    function Summary() {
      const { totalEarned, error } = useDriverInvoices();
      return <p>{JSON.stringify({ totalEarned, error })}</p>;
    }
    await act(async () => root.render(<Summary />));
    expect(JSON.parse(container.textContent)).toEqual({ totalEarned: 108, error: '' });
  });
});

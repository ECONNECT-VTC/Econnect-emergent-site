import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import API_URL from '@/config';

const finiteMetric = (value) => {
  if (typeof value !== 'number' && typeof value !== 'string') return NaN;
  if (value === null || value === undefined || typeof value === 'boolean') return NaN;
  if (typeof value === 'string' && value.trim() === '') return NaN;
  const number = Number(value);
  return Number.isFinite(number) ? number : NaN;
};

const summarizeBookings = (bookings) => bookings.reduce((result, booking) => ({
  totalClient: result.totalClient + (finiteMetric(booking.price_ttc) || 0),
  totalCommission: result.totalCommission + (finiteMetric(booking.commission_ttc) || 0),
  totalDriver: result.totalDriver + (finiteMetric(booking.driver_earning) || 0),
  count: result.count + 1,
}), { totalClient: 0, totalCommission: 0, totalDriver: 0, count: 0 });

/**
 * useInvoices – custom hook for admin invoice management.
 *
 * Returns all completed bookings with full financial breakdown
 * so the UI can derive client / driver / commission invoice views.
 */
export const useInvoices = () => {
  const [bookings, setBookings] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [summary, setSummary] = useState({ totalClient: 0, totalCommission: 0, totalDriver: 0, count: 0 });
  const requestGeneration = useRef(0);

  const fetchInvoices = useCallback(async () => {
    const generation = requestGeneration.current + 1;
    requestGeneration.current = generation;
    setLoading(true);
    setError('');
    let financialApplied = false;
    let documentsFailed = false;
    axios.get(
      `${API_URL}/api/admin/financial/stats`,
      { withCredentials: true },
    ).then(
      (financial) => {
        if (requestGeneration.current !== generation) return;
        const totals = financial?.data;
        const normalized = {
          total_revenue_ttc: finiteMetric(totals?.total_revenue_ttc),
          total_commission_ttc: finiteMetric(totals?.total_commission_ttc),
          total_driver_earnings: finiteMetric(totals?.total_driver_earnings),
          completed_bookings_count: finiteMetric(totals?.completed_bookings_count),
        };
        if (!Object.values(normalized).every(Number.isFinite)) {
          if (!documentsFailed) {
            setError('La synthèse financière est indisponible ; les documents restent accessibles.');
          }
          return;
        }
        financialApplied = true;
        setSummary({
          totalClient: normalized.total_revenue_ttc,
          totalCommission: normalized.total_commission_ttc,
          totalDriver: normalized.total_driver_earnings,
          count: normalized.completed_bookings_count,
        });
        if (!documentsFailed) setError('');
      },
      () => {
        if (requestGeneration.current !== generation) return;
        if (!documentsFailed) {
          setError('La synthèse financière est indisponible ; les documents restent accessibles.');
        }
      },
    );
    try {
      const response = await axios.get(
        `${API_URL}/api/admin/financial/completed-bookings`,
        { withCredentials: true },
      );
      if (requestGeneration.current !== generation) return;
      const nextBookings = Array.isArray(response.data) ? response.data : [];
      setBookings(nextBookings);
      if (!financialApplied) setSummary(summarizeBookings(nextBookings));
    } catch (err) {
      if (requestGeneration.current !== generation) return;
      documentsFailed = true;
      const detail = err?.response?.data?.detail;
      setBookings([]);
      setError(typeof detail === 'string' ? detail : 'Erreur lors du chargement des factures');
    } finally {
      if (requestGeneration.current === generation) setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchInvoices();
    return () => {
      requestGeneration.current += 1;
    };
  }, [fetchInvoices]);

  return { bookings, loading, error, stats: summary, refetch: fetchInvoices };
};

/**
 * useDriverInvoices – custom hook for driver invoice section.
 */
export const useDriverInvoices = () => {
  const [invoices, setInvoices] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [supplementaryEarned, setSupplementaryEarned] = useState(0);

  const fetchInvoices = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [res, additional] = await Promise.all([
        axios.get(`${API_URL}/api/driver/invoices`, { withCredentials: true }),
        axios.get(`${API_URL}/api/driver/supplementary-invoices`, { withCredentials: true }),
      ]);
      setInvoices(res.data || []);
      if (!Number.isInteger(additional.data?.totals?.driver_cents)) throw new Error('Total complémentaire invalide.');
      setSupplementaryEarned(additional.data.totals.driver_cents / 100);
    } catch (err) {
      const detail = err?.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : 'Erreur lors du chargement des factures');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchInvoices();
  }, [fetchInvoices]);

  const totalEarned = useMemo(
    () => invoices.reduce((s, inv) => s + (inv.driver_earning || 0), 0) + supplementaryEarned,
    [invoices, supplementaryEarned]
  );

  return { invoices, loading, error, totalEarned, refetch: fetchInvoices };
};

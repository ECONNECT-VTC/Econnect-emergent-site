import { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import API_URL from '@/config';
import BillingAccountPanel from '@/components/BillingAccountPanel';
import { useLanguage } from '@/contexts/LanguageContext';
import { translateDashboard } from '@/utils/dashboardTranslations';

const DriverEarnings = () => {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const { language } = useLanguage();
  const dt = (key) => translateDashboard(language, key);

  useEffect(() => {
    const fetchEarnings = async () => {
      try {
        const response = await axios.get(`${API_URL}/api/driver/earnings`, { withCredentials: true });
        setRows(response.data || []);
      } catch (error) {
        console.error('Failed to fetch driver earnings:', error);
      } finally {
        setLoading(false);
      }
    };

    fetchEarnings();
  }, []);

  const totals = useMemo(() => {
    const total = rows.reduce((sum, row) => sum + Number(row.driver_earning || 0), 0);
    const count = rows.filter((row) => !row.is_supplementary).length;
    const average = count > 0 ? total / count : 0;
    return { total, count, average };
  }, [rows]);

  const formatAmount = (value) => `${Number(value || 0).toFixed(2)}€`;

  return (
    <div className="bg-[#0A0A0A] text-white min-h-full">
      <BillingAccountPanel role="driver" />
      <div className="mb-6 grid grid-cols-1 gap-4 md:grid-cols-3">
        <div className="bg-[#141414] rounded-xl border border-white/10 p-5">
          <p className="text-[#A1A1AA] text-sm">{dt('totalEarned')}</p>
          <p className="text-2xl font-bold text-green-400 mt-2">{formatAmount(totals.total)}</p>
        </div>
        <div className="bg-[#141414] rounded-xl border border-white/10 p-5">
          <p className="text-[#A1A1AA] text-sm">{dt('courseCount')}</p>
          <p className="text-2xl font-bold mt-2">{totals.count}</p>
        </div>
        <div className="bg-[#141414] rounded-xl border border-white/10 p-5">
          <p className="text-[#A1A1AA] text-sm">{dt('average')}</p>
          <p className="text-2xl font-bold mt-2">{formatAmount(totals.average)}</p>
        </div>
      </div>

      <div className="space-y-4 md:hidden">
        {!loading && rows.map((row) => (
          <div key={row.entry_id || row.booking_id} className="rounded-xl border border-white/10 bg-[#141414] p-4">
            <p className="break-words font-medium">{row.pickup_address} → {row.dropoff_address}</p>
            <p className="mt-2 text-sm text-[#A1A1AA]">{row.pickup_date} {row.pickup_time}</p>
            <div className="mt-4 grid grid-cols-1 gap-2 text-sm">
              <p><span className="text-[#A1A1AA]">{dt('totalTtc')} :</span> {formatAmount(row.price_ttc)}</p>
              <p><span className="text-[#A1A1AA]">{dt('commission')} :</span> {formatAmount(row.commission_ttc)}</p>
              <p className="font-semibold text-green-400"><span className="text-[#A1A1AA]">{dt('gain')} :</span> {formatAmount(row.driver_earning)}</p>
            </div>
          </div>
        ))}
        {!loading && rows.length === 0 && (
          <div className="rounded-xl border border-white/10 bg-[#141414] px-4 py-8 text-center text-[#A1A1AA]">{dt('noEarnings')}</div>
        )}
        {loading && (
          <div className="rounded-xl border border-white/10 bg-[#141414] px-4 py-8 text-center text-[#A1A1AA]">{dt('loading')}</div>
        )}
      </div>

      <div className="hidden overflow-x-auto rounded-xl border border-white/10 bg-[#141414] p-5 md:block">
        <table className="w-full min-w-[860px] text-sm">
          <thead>
            <tr className="text-left text-[#A1A1AA] border-b border-white/10">
              <th className="py-3">{dt('trip')}</th>
              <th>{dt('date')}</th>
              <th>{dt('totalTtc')}</th>
              <th>{dt('commission')}</th>
              <th>{dt('gain')}</th>
            </tr>
          </thead>
          <tbody>
            {!loading && rows.map((row) => (
              <tr key={row.entry_id || row.booking_id} className="border-b border-white/5">
                <td className="py-3">{row.pickup_address} → {row.dropoff_address}</td>
                <td>{row.pickup_date} {row.pickup_time}</td>
                <td>{formatAmount(row.price_ttc)}</td>
                <td>{formatAmount(row.commission_ttc)}</td>
                <td className="text-green-400 font-semibold">{formatAmount(row.driver_earning)}</td>
              </tr>
            ))}
            {!loading && rows.length === 0 && (
              <tr>
                <td colSpan={5} className="py-8 text-center text-[#A1A1AA]">{dt('noEarnings')}</td>
              </tr>
            )}
            {loading && (
              <tr>
                <td colSpan={5} className="py-8 text-center text-[#A1A1AA]">{dt('loading')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default DriverEarnings;

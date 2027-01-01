import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { CarSimple, CheckCircle, Clock, MapPin, Phone, Play, DownloadSimple } from '@phosphor-icons/react';
import API_URL from '@/config';
import { ArriveButton } from '@/components/BookingOperations';
import { downloadDriverDocPdf } from '@/utils/invoiceGenerator';
import { COURSE_STATUS_STYLES, normalizeCourseStatus, statusEquals } from '../../utils/courseWorkflow';
import { useLanguage } from '@/contexts/LanguageContext';
import { translateCourseStatus, translateDashboard } from '@/utils/dashboardTranslations';

const parseError = (error) => {
  const detail = error?.response?.data?.detail;
  if (!detail) return 'Erreur inconnue';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map((e) => `${e.loc?.slice(-1)[0] || 'champ'}: ${e.msg}`).join(' | ');
  }
  return 'Erreur inconnue';
};

const cityFromAddress = (address) => {
  const value = String(address || '').trim();
  if (!value) return '—';
  const postal = value.match(/\b\d{5}\s+([^,]+)/);
  if (postal) return postal[1].trim();
  const parts = value.split(',').map((part) => part.trim()).filter(Boolean);
  return parts.reverse().find((part) => !/^(france|\d{5})$/i.test(part)) || parts[0] || value;
};

const money = (value) => {
  const amount = Number(value);
  return Number.isFinite(amount) ? `${amount.toFixed(2)} €` : '—';
};

const DriverBookingActions = ({
  booking,
  lang,
  dt,
  actionLoadingId,
  onStart,
  onComplete,
  onWithdraw,
  onChanged,
}) => (
  <div className="flex flex-wrap items-center gap-2">
    <ArriveButton booking={booking} onChanged={onChanged} />
    {statusEquals(booking.status, 'ASSIGNED') && (
      <Button
        onClick={() => onStart(booking)}
        disabled={actionLoadingId === booking.id}
        className="h-8 bg-purple-600 px-3 text-xs hover:bg-purple-700 disabled:opacity-60"
      >
        <Play size={14} className="mr-1" />
        {actionLoadingId === booking.id ? dt('starting') : dt('startTrip')}
      </Button>
    )}
    {statusEquals(booking.status, 'IN_PROGRESS') && (
      <Button
        onClick={() => onComplete(booking)}
        disabled={actionLoadingId === booking.id}
        className="h-8 bg-green-600 px-3 text-xs hover:bg-green-700 disabled:opacity-60"
      >
        <CheckCircle size={14} className="mr-1" />
        {actionLoadingId === booking.id ? dt('completing') : dt('completeTrip')}
      </Button>
    )}
    {statusEquals(booking.status, 'ASSIGNED') && !booking.waiting && (
      <Button
        onClick={() => onWithdraw(booking)}
        variant="outline"
        className="h-8 border-orange-500/50 px-3 text-xs text-orange-400 hover:bg-orange-500/10"
      >
        {dt('cannotDrive')}
      </Button>
    )}
    {statusEquals(booking.status, 'COMPLETED') && (
      <>
        <Button
          onClick={() => downloadDriverDocPdf(API_URL, booking.id, 'driver')}
          variant="outline"
          className="h-8 border-green-500/50 px-3 text-xs text-green-400 hover:bg-green-500/10"
        >
          <DownloadSimple size={14} className="mr-1" />{dt('invoice')}
        </Button>
        <Button
          onClick={() => downloadDriverDocPdf(API_URL, booking.id, 'activity')}
          variant="outline"
          className="h-8 border-blue-500/50 px-3 text-xs text-blue-400 hover:bg-blue-500/10"
        >
          <DownloadSimple size={14} className="mr-1" />{dt('activityStatement')}
        </Button>
      </>
    )}
    <Button
      onClick={() => window.open(`${API_URL}/api/driver/bookings/${booking.id}/order-pdf`, '_blank')}
      variant="outline"
      className="h-8 border-[#D4AF37] px-3 text-xs text-[#D4AF37] hover:bg-[#D4AF37]/10"
    >
      {dt('downloadOrderForm')}
    </Button>
    <Link
      to={`/${lang}/driver/bookings/${booking.id}`}
      className="inline-flex h-8 items-center rounded-md border border-white/15 px-3 text-xs text-[#CFCFCF] transition-colors hover:border-[#D4AF37]/50 hover:text-[#D4AF37]"
    >
      {dt('viewDetail')}
    </Link>
  </div>
);

const DriverDashboard = () => {
  const { lang = 'fr' } = useParams();
  const { language } = useLanguage();
  const dt = (key) => translateDashboard(language, key);
  const [bookings, setBookings] = useState([]);
  const [loading, setLoading] = useState(true);
  const [isAvailable, setIsAvailable] = useState(true);
  const [filter, setFilter] = useState('ASSIGNED');
  const [error, setError] = useState('');
  const [actionLoadingId, setActionLoadingId] = useState(null);
  const [withdrawDialogOpen, setWithdrawDialogOpen] = useState(false);
  const [withdrawReason, setWithdrawReason] = useState('');
  const [bookingToWithdraw, setBookingToWithdraw] = useState(null);

  useEffect(() => {
    fetchBookings();
    const timer = setInterval(fetchBookings, 15000);
    return () => clearInterval(timer);
  }, []);

  const fetchBookings = async () => {
    try {
      const response = await axios.get(`${API_URL}/api/driver/bookings`, { withCredentials: true });
      setBookings(response.data);
    } catch (err) {
      setError(parseError(err));
    } finally {
      setLoading(false);
    }
  };

  const updateAvailability = async (available) => {
    try {
      await axios.put(`${API_URL}/api/driver/availability?is_available=${available}`, {}, { withCredentials: true });
      setIsAvailable(available);
    } catch (err) {
      setError(parseError(err));
    }
  };

  const updateBookingStatus = async (bookingId, status) => {
    if (actionLoadingId) return;
    setActionLoadingId(bookingId);
    setError('');
    try {
      await axios.put(`${API_URL}/api/driver/bookings/${bookingId}/status`, { status }, { withCredentials: true });
      fetchBookings();
    } catch (err) {
      setError(parseError(err));
    } finally {
      setActionLoadingId(null);
    }
  };

  const openWithdrawDialog = (booking) => {
    setBookingToWithdraw(booking);
    setWithdrawReason('');
    setWithdrawDialogOpen(true);
  };

  const handleDriverWithdrawal = async () => {
    if (!bookingToWithdraw) return;
    setError('');
    try {
      await axios.put(
        `${API_URL}/api/driver/bookings/${bookingToWithdraw.id}/cancel`,
        { cancellation_reason: withdrawReason || null },
        { withCredentials: true }
      );
      setWithdrawDialogOpen(false);
      setBookingToWithdraw(null);
      setWithdrawReason('');
      fetchBookings();
    } catch (err) {
      setError(parseError(err));
    }
  };

  const filteredBookings = filter === 'all' ? bookings : bookings.filter((b) => normalizeCourseStatus(b.status) === filter);

  const getStatusBadge = (status) => {
    const normalized = normalizeCourseStatus(status);
    return (
      <span className={`px-3 py-1 rounded-full text-xs font-medium ${COURSE_STATUS_STYLES[normalized] || 'bg-gray-500/20'}`}>
        {translateCourseStatus(language, normalized)}
      </span>
    );
  };

  return (
    <div className="dashboard-bookings-page bg-[#0A0A0A] text-white min-h-full">
      {error && (
        <div className="mb-4 bg-red-500/10 border border-red-500/50 text-red-400 px-4 py-2 rounded-lg text-sm">
          {error}
        </div>
      )}

      <div
        className="dashboard-booking-card glass mb-6 flex flex-col gap-4 rounded-xl p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6"
        data-testid="availability-toggle"
      >
        <div className="flex items-center gap-3">
          <CarSimple size={24} className={isAvailable ? 'text-green-400' : 'text-red-400'} />
          <div>
            <p className="font-medium">{dt('availability')}</p>
            <p className="text-sm text-[#A1A1AA]">{isAvailable ? dt('available') : dt('unavailable')}</p>
          </div>
        </div>
        <Switch
          checked={isAvailable}
          onCheckedChange={updateAvailability}
          className="data-[state=checked]:bg-green-500"
        />
      </div>

      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <button type="button" className="dashboard-booking-card glass rounded-xl p-4 text-center hover:border-[#D4AF37]/50 transition-all" onClick={() => setFilter('ASSIGNED')}>
          <p className="text-2xl font-bold text-blue-400">
            {bookings.filter((b) => statusEquals(b.status, 'ASSIGNED')).length}
          </p>
          <p className="text-sm text-[#A1A1AA]">{dt('assigned')}</p>
        </button>
        <button type="button" className="dashboard-booking-card glass rounded-xl p-4 text-center hover:border-[#D4AF37]/50 transition-all" onClick={() => setFilter('IN_PROGRESS')}>
          <p className="text-2xl font-bold text-purple-400">
            {bookings.filter((b) => statusEquals(b.status, 'IN_PROGRESS')).length}
          </p>
          <p className="text-sm text-[#A1A1AA]">{dt('inProgress')}</p>
        </button>
        <button type="button" className="dashboard-booking-card glass rounded-xl p-4 text-center hover:border-[#D4AF37]/50 transition-all" onClick={() => setFilter('COMPLETED')}>
          <p className="text-2xl font-bold text-green-400">
            {bookings.filter((b) => statusEquals(b.status, 'COMPLETED')).length}
          </p>
          <p className="text-sm text-[#A1A1AA]">{dt('completed')}</p>
        </button>
      </div>

      <div className="dashboard-filter-panel flex flex-wrap gap-2 mb-6 rounded-xl border border-white/10 bg-[#111] p-4">
        {['ASSIGNED', 'IN_PROGRESS', 'COMPLETED', 'all'].map((s) => (
          <button
            key={s}
            onClick={() => setFilter(s)}
            aria-pressed={filter === s}
            className={`px-4 py-2 rounded-lg text-sm font-medium ${
              filter === s ? 'bg-[#D4AF37] text-[#0A0A0A]' : 'bg-[#1E1E1E] text-[#A1A1AA]'
            }`}
          >
            {s === 'all' ? dt('all') :
              s === 'ASSIGNED' ? dt('assigned') :
              s === 'IN_PROGRESS' ? dt('inProgress') : dt('completed')}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="text-center py-12 text-[#A1A1AA]">{dt('loading')}</div>
      ) : filteredBookings.length === 0 ? (
        <div className="glass rounded-xl p-12 text-center">
          <CarSimple size={48} className="text-[#A1A1AA] mx-auto mb-4" />
          <p className="text-[#A1A1AA]">{dt('noCourses')}</p>
        </div>
      ) : (
        <div className="dashboard-booking-card overflow-hidden rounded-xl border border-white/10 bg-[#111]" data-testid="driver-bookings">
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full border-collapse text-left text-xs">
              <thead className="bg-[#1A1A1A] text-[#A1A1AA]">
                <tr>
                  <th className="whitespace-nowrap px-3 py-3 font-medium">Date et heure</th>
                  <th className="px-3 py-3 font-medium">{dt('client')}</th>
                  <th className="px-3 py-3 font-medium">{dt('trip')}</th>
                  <th className="whitespace-nowrap px-3 py-3 font-medium">{dt('totalTtc')}</th>
                  <th className="px-3 py-3 font-medium">Statut</th>
                  <th className="px-3 py-3 font-medium">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredBookings.map((booking) => (
                  <tr key={booking.id} className="border-t border-white/5 transition hover:bg-white/[0.035]">
                    <td className="whitespace-nowrap px-3 py-4">
                      <p className="font-medium text-white">{booking.pickup_date || '—'}</p>
                      <p className="text-[#A1A1AA]">{booking.pickup_time || '—'}</p>
                    </td>
                    <td className="min-w-40 px-3 py-4">
                      <p className="font-medium text-white">{booking.client_name || '—'}</p>
                      {booking.client_phone && (
                        <a href={`tel:${booking.client_phone}`} className="text-[#D4AF37]">
                          {booking.client_phone}
                        </a>
                      )}
                    </td>
                    <td className="max-w-64 px-3 py-4 text-[#CFCFCF]">
                      <p title={`${booking.pickup_address || ''} → ${booking.dropoff_address || ''}`}>
                        {cityFromAddress(booking.pickup_address)} → {cityFromAddress(booking.dropoff_address)}
                      </p>
                      {booking.distance_km != null && !Number.isNaN(Number(booking.distance_km)) && (
                        <p className="mt-1 text-[#A1A1AA]">{Number(booking.distance_km).toFixed(1)} km</p>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-4 font-medium text-[#F3D67A]">
                      {booking.estimated_price != null ? money(booking.estimated_price) : '—'}
                    </td>
                    <td className="px-3 py-4">{getStatusBadge(booking.status)}</td>
                    <td className="min-w-56 px-3 py-4">
                      <DriverBookingActions
                        booking={booking}
                        lang={lang}
                        dt={dt}
                        actionLoadingId={actionLoadingId}
                        onStart={(selected) => updateBookingStatus(selected.id, 'IN_PROGRESS')}
                        onComplete={(selected) => updateBookingStatus(selected.id, 'COMPLETED')}
                        onWithdraw={openWithdrawDialog}
                        onChanged={fetchBookings}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="space-y-2 p-2 md:hidden">
            {filteredBookings.map((booking) => (
              <article key={booking.id} className="rounded-lg border border-white/10 bg-[#151515] p-3">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <p className="text-sm font-semibold text-white">{booking.client_name || '—'}</p>
                    <p className="mt-1 text-xs text-[#A1A1AA]">
                      <Clock size={13} className="mr-1 inline" />
                      {booking.pickup_date} · {booking.pickup_time}
                    </p>
                  </div>
                  {getStatusBadge(booking.status)}
                </div>
                <div className="mt-3 grid grid-cols-[1.1rem_1fr] gap-x-2 gap-y-1 text-xs text-[#CFCFCF]">
                  <MapPin size={15} className="text-green-400" />
                  <p>{booking.pickup_address || '—'}</p>
                  <MapPin size={15} className="text-red-400" />
                  <p>{booking.dropoff_address || '—'}</p>
                  {booking.client_phone && (
                    <>
                      <Phone size={15} className="text-[#D4AF37]" />
                      <a href={`tel:${booking.client_phone}`} className="text-[#D4AF37]">{booking.client_phone}</a>
                    </>
                  )}
                </div>
                <div className="mt-3 flex items-center justify-between gap-3 border-t border-white/10 pt-3">
                  <span className="text-sm font-semibold text-[#F3D67A]">
                    {booking.estimated_price != null ? money(booking.estimated_price) : '—'}
                  </span>
                  <span className="text-xs text-[#A1A1AA]">
                    {booking.distance_km != null && !Number.isNaN(Number(booking.distance_km))
                      ? `${Number(booking.distance_km).toFixed(1)} km`
                      : '—'}
                  </span>
                </div>
                <div className="mt-3">
                  <DriverBookingActions
                    booking={booking}
                    lang={lang}
                    dt={dt}
                    actionLoadingId={actionLoadingId}
                    onStart={(selected) => updateBookingStatus(selected.id, 'IN_PROGRESS')}
                    onComplete={(selected) => updateBookingStatus(selected.id, 'COMPLETED')}
                    onWithdraw={openWithdrawDialog}
                    onChanged={fetchBookings}
                  />
                </div>
              </article>
            ))}
          </div>
          <footer className="border-t border-white/10 bg-[#151515] px-3 py-3 text-xs text-[#A1A1AA]">
            {filteredBookings.length} course(s)
          </footer>
        </div>
      )}

      <Dialog open={withdrawDialogOpen} onOpenChange={setWithdrawDialogOpen}>
        <DialogContent className="dashboard-booking-dialog bg-[#141414] border-white/10">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">{dt('withdrawTitle')}</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <p className="text-sm text-[#FAFAFA]">
              {dt('withdrawDescription')}
            </p>
            <p className="text-sm text-[#A1A1AA]">
              {dt('trip')}: {bookingToWithdraw?.pickup_address} → {bookingToWithdraw?.dropoff_address}
            </p>
            <p className="text-sm text-[#A1A1AA]">
              {dt('date')}: {bookingToWithdraw?.pickup_date} à {bookingToWithdraw?.pickup_time}
            </p>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">{dt('reasonOptional')}</p>
              <Input
                value={withdrawReason}
                onChange={(e) => setWithdrawReason(e.target.value)}
                className="bg-[#1E1E1E] border-white/10"
                placeholder={dt('withdrawPlaceholder')}
              />
            </div>
            <Button
              onClick={handleDriverWithdrawal}
              className="w-full bg-orange-600 hover:bg-orange-700 text-white"
            >
              {dt('confirmWithdrawal')}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default DriverDashboard;

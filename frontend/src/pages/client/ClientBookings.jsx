import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import useBookingFormMap from '@/hooks/useBookingFormMap';
import ReservationLocationFields from '@/components/ReservationLocationFields';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { CalendarCheck, MapPin, DownloadSimple } from '@phosphor-icons/react';
import API_URL from '@/config';
import { downloadClientInvoicePdf } from '@/utils/invoiceGenerator';
import { getClientFacingDriverName } from '../../utils/driverDisplay';
import { COURSE_STATUS_STYLES, isStatusAtOrAfter, normalizeCourseStatus, statusEquals } from '../../utils/courseWorkflow';
import { useLanguage } from '@/contexts/LanguageContext';
import { translateCourseStatus, translateDashboard } from '@/utils/dashboardTranslations';
import { normalizePaymentMethod } from '@/utils/paymentUtils';
import { resumeBookingCheckout } from '@/utils/bookingCheckout';

const TABLE_LABELS = {
  fr: { dateTime: 'Date et heure', price: 'Prix', payment: 'Paiement', actions: 'Actions', bookings: 'réservation(s)' },
  en: { dateTime: 'Date and time', price: 'Price', payment: 'Payment', actions: 'Actions', bookings: 'booking(s)' },
  es: { dateTime: 'Fecha y hora', price: 'Precio', payment: 'Pago', actions: 'Acciones', bookings: 'reserva(s)' },
  de: { dateTime: 'Datum und Uhrzeit', price: 'Preis', payment: 'Zahlung', actions: 'Aktionen', bookings: 'Buchung(en)' },
  it: { dateTime: 'Data e ora', price: 'Prezzo', payment: 'Pagamento', actions: 'Azioni', bookings: 'prenotazioni' },
  pt: { dateTime: 'Data e hora', price: 'Preço', payment: 'Pagamento', actions: 'Ações', bookings: 'reserva(s)' },
  nl: { dateTime: 'Datum en tijd', price: 'Prijs', payment: 'Betaling', actions: 'Acties', bookings: 'boeking(en)' },
  ru: { dateTime: 'Дата и время', price: 'Цена', payment: 'Оплата', actions: 'Действия', bookings: 'бронирований' },
  pl: { dateTime: 'Data i godzina', price: 'Cena', payment: 'Płatność', actions: 'Działania', bookings: 'rezerwacji' },
  ja: { dateTime: '日時', price: '料金', payment: '支払い', actions: '操作', bookings: '件の予約' },
  ko: { dateTime: '날짜 및 시간', price: '금액', payment: '결제', actions: '작업', bookings: '개 예약' },
  zh: { dateTime: '日期和时间', price: '价格', payment: '付款', actions: '操作', bookings: '个预订' },
  ar: { dateTime: 'التاريخ والوقت', price: 'السعر', payment: 'الدفع', actions: 'الإجراءات', bookings: 'حجوزات' },
};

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

const ClientBookings = () => {
  const { lang = 'fr' } = useParams();
  const { language } = useLanguage();
  const dt = (key) => translateDashboard(language, key);
  const tableLabel = (key) => (TABLE_LABELS[language] || TABLE_LABELS.en)[key];
  const [searchParams] = useSearchParams();
  const [bookings, setBookings] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState(searchParams.get('status') || 'all');
  const [dialogOpen, setDialogOpen] = useState(false);
  const [selectedBooking, setSelectedBooking] = useState(null);
  const [cancellationReason, setCancellationReason] = useState('');
  const [error, setError] = useState('');
  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [editingBooking, setEditingBooking] = useState(null);
  const [editForm, setEditForm] = useState({});
  const editMap = useBookingFormMap(editForm, setEditForm);
  const [editSubmitting, setEditSubmitting] = useState(false);
  const [paymentSubmittingId, setPaymentSubmittingId] = useState('');

  const fetchBookings = async () => {
    try {
      const response = await axios.get(`${API_URL}/api/bookings/my`, { withCredentials: true });
      setBookings(response.data);
    } catch (err) {
      setError(parseError(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchBookings();
    const timer = setInterval(fetchBookings, 15000);
    return () => clearInterval(timer);
  }, []);

  const requestCancellation = async () => {
    if (!selectedBooking) return;
    setError('');
    try {
      await axios.post(
        `${API_URL}/api/bookings/${selectedBooking.id}/cancel-request`,
        { cancellation_reason: cancellationReason || null },
        { withCredentials: true }
      );
      setDialogOpen(false);
      setSelectedBooking(null);
      setCancellationReason('');
      fetchBookings();
    } catch (err) {
      setError(parseError(err));
    }
  };

  const openEditDialog = (booking) => {
    editMap.restoreBooking(booking);
    if (booking.status === 'IN_PROGRESS' || booking.waiting) editMap.setActiveField('dropoff');
    setEditingBooking(booking);
    setEditForm({
      pickup_address: booking.pickup_address || '',
      dropoff_address: booking.dropoff_address || '',
      pickup_date: booking.pickup_date || '',
      pickup_time: booking.pickup_time || '',
      notes: booking.notes || '',
    });
    setEditDialogOpen(true);
  };

  const handleEditSubmit = async () => {
    if (!editingBooking) return;
    if (!editMap.valid) {
      setError(dt('geocodeRequired'));
      return;
    }
    setEditSubmitting(true);
    setError('');
    try {
      await axios.put(`${API_URL}/api/bookings/${editingBooking.id}`, {
        ...editForm, ...editMap.coordinatePayload(),
        distance_km: editForm.distance_km ? Number(editForm.distance_km) : null,
        duration_minutes: editForm.duration_minutes ? Number(editForm.duration_minutes) : null,
      }, { withCredentials: true });
      setEditDialogOpen(false);
      setEditingBooking(null);
      fetchBookings();
    } catch (err) {
      setError(parseError(err));
    } finally {
      setEditSubmitting(false);
    }
  };

  const isInitialPaymentPending = (booking) => (
    booking?.payment_status === 'pending'
    && (
      statusEquals(booking?.status, 'DRAFT')
      || (
        statusEquals(booking?.status, 'QUOTE_ACCEPTED')
        && ['ads_landing', 'website_guest'].includes(booking?.source)
        && !['cash', 'invoice'].includes(normalizePaymentMethod(booking?.payment_method))
      )
    )
  );

  const isAwaitingPaymentBooking = (booking) => (
    isInitialPaymentPending(booking)
    || (
      booking?.payment_status === 'pending'
      && !statusEquals(booking?.status, 'DRAFT')
      && !statusEquals(booking?.status, 'QUOTE_SENT')
      && !statusEquals(booking?.status, 'cancelled')
    )
  );

  const finalizePayment = async (booking) => {
    setPaymentSubmittingId(booking.id);
    setError('');
    try {
      const checkout = await resumeBookingCheckout(booking.id, lang);
      const destination = new URL(checkout.checkout_url);
      if (
        destination.protocol !== 'https:'
        || !['checkout.stripe.com', 'buy.stripe.com'].includes(destination.hostname)
      ) {
        throw new Error('Lien de paiement Stripe invalide');
      }
      window.location.assign(destination.href);
    } catch (err) {
      setError(parseError(err));
      setPaymentSubmittingId('');
    }
  };

  const getInitialPaymentAmount = (booking) => {
    const total = Number(booking?.estimated_price);
    if (!Number.isFinite(total) || total <= 0) return null;
    const depositMethod = ['cash', 'virement'].includes(normalizePaymentMethod(booking?.payment_method));
    return Number((total * (depositMethod ? 0.2 : 1)).toFixed(2));
  };

  const filteredBookings = filter === 'all'
    ? bookings
    : filter === 'awaiting_payment'
      ? bookings.filter((b) => isAwaitingPaymentBooking(b))
      : bookings.filter((b) => normalizeCourseStatus(b.status) === filter);

  const getStatusBadge = (booking) => {
    if (isAwaitingPaymentBooking(booking)) {
      return <span className="px-3 py-1 rounded-full text-xs font-medium bg-amber-500/20 text-amber-300">{dt('awaitingPayment')}</span>;
    }
    const normalized = normalizeCourseStatus(booking?.status);
    return <span className={`px-3 py-1 rounded-full text-xs font-medium ${COURSE_STATUS_STYLES[normalized] || 'bg-zinc-500/20 text-zinc-300'}`}>{translateCourseStatus(language, normalized)}</span>;
  };

  const getPaymentBadge = (paymentStatus) => {
    const styles = {
      pending: 'bg-yellow-500/20 text-yellow-300',
      partially_paid: 'bg-blue-500/20 text-blue-300',
      paid: 'bg-green-500/20 text-green-300',
      failed: 'bg-red-500/20 text-red-300',
      not_required: 'bg-zinc-500/20 text-zinc-300',
    };
    const labels = {
      pending: dt('pendingPayment'),
      partially_paid: dt('partialPayment'),
      paid: dt('paid'),
      failed: dt('paymentFailed'),
      not_required: dt('noPayment'),
    };
    if (!paymentStatus) return null;
    return <span className={`px-3 py-1 rounded-full text-xs font-medium ${styles[paymentStatus] || 'bg-zinc-500/20 text-zinc-300'}`}>{labels[paymentStatus] || paymentStatus}</span>;
  };

  const renderBookingActions = (booking) => (
    <div className="space-y-2.5">
      {isInitialPaymentPending(booking) && (
        <div className="rounded-lg border border-[#D4AF37]/25 bg-[#D4AF37]/5 px-3 py-2 text-xs">
          <p className="font-medium text-[#F3D67A]">{dt('bookingAwaitingDeposit')}</p>
          <p className="mt-1 leading-5 text-[#C7B588]">
            {getInitialPaymentAmount(booking) != null
              ? `${getInitialPaymentAmount(booking).toFixed(2)} € ${dt('paymentDueNow')}`
              : dt('paymentDueNow')}
            {['cash', 'virement'].includes(normalizePaymentMethod(booking.payment_method))
              && Number.isFinite(Number(booking.estimated_price))
              && <span className="mt-1 block text-[#A1A1AA]">
                {(Number(booking.estimated_price) - getInitialPaymentAmount(booking)).toFixed(2)} € {dt('remainingAfterDeposit')}
              </span>}
          </p>
        </div>
      )}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {isInitialPaymentPending(booking) && (
          <Button
            onClick={() => finalizePayment(booking)}
            disabled={paymentSubmittingId === booking.id}
            className="h-auto min-h-9 w-full px-3 py-2 text-xs leading-tight [white-space:normal] bg-[#D4AF37] text-[#0A0A0A] hover:bg-[#F0C74A]"
          >
            {paymentSubmittingId === booking.id ? dt('openingPayment') : dt('finalizePayment')}
          </Button>
        )}
        {['DRAFT', 'QUOTE_SENT', 'QUOTE_ACCEPTED', 'ORDER_ISSUED', 'ASSIGNED', 'IN_PROGRESS']
          .some((status) => statusEquals(booking.status, status)) && (
            <Button
              onClick={() => openEditDialog(booking)}
              variant="outline"
              className="h-auto min-h-9 w-full border-[#D4AF37] px-3 py-2 text-xs leading-tight [white-space:normal] text-[#D4AF37] hover:bg-[#D4AF37]/10"
            >
              {dt('edit')}
            </Button>
          )}
        {(statusEquals(booking.status, 'DRAFT') || statusEquals(booking.status, 'ASSIGNED')) && (
          <Button
            onClick={() => {
              setSelectedBooking(booking);
              setCancellationReason(booking.cancellation_reason || '');
              setDialogOpen(true);
            }}
            variant="outline"
            className="h-auto min-h-9 w-full border-red-500/50 px-3 py-2 text-xs leading-tight [white-space:normal] text-red-400 hover:bg-red-500/10"
          >
            {dt('requestCancellation')}
          </Button>
        )}
        {(booking.has_issued_invoice || isStatusAtOrAfter(booking.status, 'COMPLETED')) && (
          <Button
            onClick={() => downloadClientInvoicePdf(
              API_URL,
              booking.id,
              booking.has_issued_invoice ? 'INVOICED' : booking.status,
            )}
            variant="outline"
            className="h-auto min-h-9 w-full border-green-500/50 px-3 py-2 text-xs leading-tight [white-space:normal] text-green-400 hover:bg-green-500/10"
          >
            <DownloadSimple size={14} className="mr-1" />{dt('downloadInvoice')}
          </Button>
        )}
        <Link
          to={`/${lang}/client/bookings/${booking.id}`}
          className="inline-flex min-h-9 w-full items-center justify-center rounded-md border border-white/15 px-3 py-2 text-center text-xs leading-tight text-[#CFCFCF] transition-colors hover:border-[#D4AF37]/50 hover:text-[#D4AF37]"
        >
          {dt('viewDetail')}
        </Link>
      </div>
    </div>
  );

  return (
    <div className="dashboard-bookings-page bg-[#0A0A0A] text-white min-h-full">
      {error && <div className="mb-4 bg-red-500/10 border border-red-500/50 text-red-400 px-4 py-2 rounded-lg text-sm">{error}</div>}

      <section className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label={dt('bookings')}>
        {[
          [dt('all'), bookings.length, 'text-[#D4AF37]'],
          [dt('pendingPayment'), bookings.filter(isAwaitingPaymentBooking).length, 'text-amber-400'],
          [dt('inProgress'), bookings.filter((booking) => statusEquals(booking.status, 'IN_PROGRESS')).length, 'text-purple-400'],
          [dt('completed'), bookings.filter((booking) => statusEquals(booking.status, 'COMPLETED')).length, 'text-green-400'],
        ].map(([label, count, color]) => (
          <div key={label} className="dashboard-booking-card rounded-xl border border-white/10 bg-[#151515] px-4 py-3">
            <p className="text-xs text-[#A1A1AA]">{label}</p>
            <p className={`mt-1 text-2xl font-semibold ${color}`}>{count}</p>
          </div>
        ))}
      </section>

      <div className="dashboard-filter-panel mb-6 flex flex-wrap gap-2 rounded-xl border border-white/10 bg-[#111] p-4">
        {['all', 'awaiting_payment', 'QUOTE_ACCEPTED', 'ASSIGNED', 'IN_PROGRESS', 'COMPLETED', 'cancellation_requested', 'cancelled'].map((s) => (
          <button key={s} onClick={() => setFilter(s)}
            aria-pressed={filter === s}
            className={`px-4 py-2 rounded-lg text-sm font-medium transition-all ${filter === s ? 'bg-[#D4AF37] text-[#0A0A0A]' : 'bg-[#1E1E1E] text-[#A1A1AA] hover:bg-white/10'}`}>
            {s === 'all' ? dt('all') :
              s === 'awaiting_payment' ? dt('pendingPayment') :
              s === 'QUOTE_ACCEPTED' ? dt('confirmedPlural') :
              s === 'ASSIGNED' ? dt('assigned') :
              s === 'IN_PROGRESS' ? dt('inProgress') :
              s === 'COMPLETED' ? dt('completed') :
              s === 'cancellation_requested' ? dt('cancellationRequested') : dt('cancelledPlural')}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="text-center py-12 text-[#A1A1AA]">{dt('loading')}</div>
      ) : filteredBookings.length === 0 ? (
        <div className="glass rounded-xl p-12 text-center">
          <CalendarCheck size={48} className="text-[#A1A1AA] mx-auto mb-4" />
          <p className="text-[#A1A1AA]">{dt('noBookings')}</p>
        </div>
      ) : (
        <div className="dashboard-booking-card overflow-hidden rounded-xl border border-white/10 bg-[#111]">
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[1080px] table-fixed border-collapse text-left text-xs">
              <thead className="bg-[#1A1A1A] text-[#A1A1AA]">
                <tr>
                  <th className="w-[10%] px-3 py-3 font-medium">{tableLabel('dateTime')}</th>
                  <th className="w-[17%] px-3 py-3 font-medium">{dt('trip')}</th>
                  <th className="w-[12%] px-3 py-3 font-medium">{dt('driver')}</th>
                  <th className="w-[8%] px-3 py-3 font-medium">{tableLabel('price')}</th>
                  <th className="w-[12%] px-3 py-3 font-medium">{dt('status')}</th>
                  <th className="w-[12%] px-3 py-3 font-medium">{tableLabel('payment')}</th>
                  <th className="w-[29%] px-3 py-3 font-medium">{tableLabel('actions')}</th>
                </tr>
              </thead>
              <tbody>
                {filteredBookings.map((booking) => (
                  <tr key={booking.id} className="border-t border-white/5 align-top transition hover:bg-white/[0.035]">
                    <td className="px-3 py-4">
                      <p className="font-medium text-white">{booking.pickup_date || '—'}</p>
                      <p className="text-[#A1A1AA]">{booking.pickup_time || '—'}</p>
                    </td>
                    <td className="px-3 py-4 text-[#CFCFCF]">
                      <p title={`${booking.pickup_address || ''} → ${booking.dropoff_address || ''}`}>
                        {cityFromAddress(booking.pickup_address)} → {cityFromAddress(booking.dropoff_address)}
                      </p>
                      {booking.distance_km != null && !Number.isNaN(Number(booking.distance_km))
                        && <p className="mt-1 text-[#A1A1AA]">{Number(booking.distance_km).toFixed(1)} km</p>}
                    </td>
                    <td className="break-words px-3 py-4 text-[#F3D67A]">
                      {getClientFacingDriverName(booking)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-4 font-medium text-[#F3D67A]">
                      {booking.estimated_price != null ? money(booking.estimated_price) : '—'}
                    </td>
                    <td className="px-3 py-4">{getStatusBadge(booking)}</td>
                    <td className="px-3 py-4">{getPaymentBadge(booking.payment_status) || '—'}</td>
                    <td className="px-3 py-4">{renderBookingActions(booking)}</td>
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
                    <p className="text-sm font-semibold text-white">{booking.pickup_date} · {booking.pickup_time}</p>
                    <p className="mt-1 text-xs text-[#A1A1AA]">{getClientFacingDriverName(booking)}</p>
                  </div>
                  <div className="flex flex-col items-end gap-2">
                    {getStatusBadge(booking)}
                    {getPaymentBadge(booking.payment_status)}
                  </div>
                </div>
                <div className="mt-3 grid grid-cols-[1.1rem_1fr] gap-x-2 gap-y-1 text-xs text-[#CFCFCF]">
                  <MapPin size={15} className="text-green-400" />
                  <p>{booking.pickup_address || '—'}</p>
                  <MapPin size={15} className="text-red-400" />
                  <p>{booking.dropoff_address || '—'}</p>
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
                <div className="mt-3">{renderBookingActions(booking)}</div>
              </article>
            ))}
          </div>
          <footer className="border-t border-white/10 bg-[#151515] px-3 py-3 text-xs text-[#A1A1AA]">
            {filteredBookings.length} {tableLabel('bookings')}
          </footer>
        </div>
      )}

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="dashboard-booking-dialog bg-[#141414] border-white/10">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">{dt('requestCancellation')}</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <p className="text-sm text-[#A1A1AA]">{dt('trip')}: {selectedBooking?.pickup_address} → {selectedBooking?.dropoff_address}</p>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">{dt('reasonOptional')}</p>
              <Input
                value={cancellationReason}
                onChange={(e) => setCancellationReason(e.target.value)}
                className="bg-[#1E1E1E] border-white/10"
                placeholder="Ex: changement de plan"
              />
            </div>
            <Button onClick={requestCancellation} className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]">{dt('sendRequest')}</Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={editDialogOpen} onOpenChange={setEditDialogOpen}>
        <DialogContent className="dashboard-booking-dialog bg-[#141414] border-white/10 max-w-lg max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">{dt('editBooking')}</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <p className="text-sm text-amber-200">Les adresses seront modifiées immédiatement et visibles au chauffeur. Le tarif initial reste inchangé ; l’administration étudiera tout supplément avant facturation. Prévenez aussi votre chauffeur pendant la course.</p>
            {(editingBooking?.status === 'IN_PROGRESS' || editingBooking?.waiting) && <p className="text-sm">Après l’arrivée du chauffeur, seuls la destination et les commentaires peuvent changer.</p>}
            <ReservationLocationFields form={editForm} map={editMap} idPrefix="client-edit"
              pickupReadOnly={editingBooking?.status === 'IN_PROGRESS' || Boolean(editingBooking?.waiting)} />
            <div className="grid grid-cols-2 gap-4">
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">{dt('date')}</p>
                <Input disabled={editingBooking?.status === 'IN_PROGRESS' || Boolean(editingBooking?.waiting)} value={editForm.pickup_date || ''} onChange={(e) => setEditForm({ ...editForm, pickup_date: e.target.value })} className="bg-[#1E1E1E] border-white/10" placeholder="dd/MM/yyyy" />
              </div>
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">{dt('time')}</p>
                <Input disabled={editingBooking?.status === 'IN_PROGRESS' || Boolean(editingBooking?.waiting)} value={editForm.pickup_time || ''} onChange={(e) => setEditForm({ ...editForm, pickup_time: e.target.value })} className="bg-[#1E1E1E] border-white/10" placeholder="HH:MM" />
              </div>
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">{dt('notes')}</p>
              <Input value={editForm.notes || ''} onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })} className="bg-[#1E1E1E] border-white/10" />
            </div>
            {error && <p className="text-sm text-red-400">{error}</p>}
            <Button onClick={handleEditSubmit} disabled={editSubmitting || !editMap.valid} className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]">
              {editSubmitting ? dt('saving') : dt('saveChanges')}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default ClientBookings;

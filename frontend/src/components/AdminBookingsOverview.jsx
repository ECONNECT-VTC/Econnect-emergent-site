import { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import API_URL from '@/config';
import { COURSE_STATUS_STYLES, normalizeCourseStatus } from '@/utils/courseWorkflow';
import { formatPaymentMethodLabel } from '@/utils/paymentUtils';
import { getCategoryDisplayName } from '@/utils/vehicleCategories';
import {
  AdminOperationReviews,
  ArriveButton,
  RouteChangeNotice,
  WaitingTimer,
} from '@/components/BookingOperations';
import ChargeDraftEditor from '@/components/ChargeDraftEditor';

const COURSE_FILTERS = [
  ['all', 'Toutes'],
  ['draft', 'Brouillons'],
  ['quote', 'Devis envoyés'],
  ['confirmed', 'Confirmées'],
  ['assigned', 'Assignées'],
  ['progress', 'En cours'],
  ['completed', 'Terminées'],
  ['cancelled', 'Annulées'],
];

const PAYMENT_FILTERS = [
  ['all', 'Tous'],
  ['pending', 'En attente de paiement'],
  ['partially_paid', 'Paiement partiel'],
  ['paid', 'Payées'],
  ['invoiced', 'Facturées'],
];

const DATE_FILTERS = [
  ['today', "Aujourd'hui"],
  ['tomorrow', 'Demain'],
  ['week', 'Cette semaine'],
  ['all', 'Toutes dates'],
];

const STATUS_LABELS = {
  DRAFT: 'Brouillon',
  QUOTE_SENT: 'Devis envoyé',
  QUOTE_ACCEPTED: 'Confirmée',
  ORDER_ISSUED: 'Confirmée',
  ASSIGNED: 'Assignée',
  IN_PROGRESS: 'En cours',
  COMPLETED: 'Terminée',
  INVOICED: 'Facturée',
  PAID: 'Payée',
  cancellation_requested: 'Annulation demandée',
  cancelled: 'Annulée',
};

const STATUS_OPTIONS = [
  'DRAFT',
  'QUOTE_SENT',
  'QUOTE_ACCEPTED',
  'ORDER_ISSUED',
  'ASSIGNED',
  'IN_PROGRESS',
  'COMPLETED',
  'INVOICED',
  'PAID',
];

const normalizedStatus = (booking) => normalizeCourseStatus(booking?.status) || 'DRAFT';

const courseFilterMatches = (booking, filter) => {
  const status = normalizedStatus(booking);
  if (filter === 'all') return true;
  if (filter === 'draft') return status === 'DRAFT';
  if (filter === 'quote') return status === 'QUOTE_SENT';
  if (filter === 'confirmed') return ['QUOTE_ACCEPTED', 'ORDER_ISSUED'].includes(status);
  if (filter === 'assigned') return status === 'ASSIGNED';
  if (filter === 'progress') return status === 'IN_PROGRESS';
  if (filter === 'completed') return ['COMPLETED', 'INVOICED', 'PAID'].includes(status);
  return ['cancellation_requested', 'cancelled'].includes(status);
};

const paymentFilterMatches = (booking, filter) => {
  if (filter === 'all') return true;
  if (filter === 'awaiting') return ['pending', 'partially_paid'].includes(
    booking?.payment_status || 'pending',
  );
  if (filter === 'invoiced') {
    return ['INVOICED', 'PAID'].includes(normalizedStatus(booking))
      || Boolean(booking?.has_issued_invoice);
  }
  if (filter === 'pending') return !booking?.payment_status || booking.payment_status === 'pending';
  return booking?.payment_status === filter;
};

const parsePickup = (booking) => {
  const raw = String(booking?.pickup_date || '');
  const french = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(raw);
  const iso = /^(\d{4})-(\d{2})-(\d{2})/.exec(raw);
  const date = french
    ? `${french[3]}-${french[2]}-${french[1]}`
    : iso
      ? `${iso[1]}-${iso[2]}-${iso[3]}`
      : '';
  const time = /^\d{2}:\d{2}/.test(String(booking?.pickup_time || ''))
    ? String(booking.pickup_time)
    : '00:00';
  const parsed = date ? new Date(`${date}T${time}:00`) : null;
  return parsed && !Number.isNaN(parsed.getTime()) ? parsed : null;
};

const sameDay = (left, right) => Boolean(left && right)
  && left.getFullYear() === right.getFullYear()
  && left.getMonth() === right.getMonth()
  && left.getDate() === right.getDate();

const dateMatches = (booking, filter, now = new Date()) => {
  const pickup = parsePickup(booking);
  if (filter === 'all') return true;
  if (!pickup) return false;
  if (filter === 'today') return sameDay(pickup, now);
  if (filter === 'tomorrow') {
    const tomorrow = new Date(now);
    tomorrow.setDate(tomorrow.getDate() + 1);
    return sameDay(pickup, tomorrow);
  }
  const start = new Date(now);
  const day = start.getDay();
  start.setDate(start.getDate() - (day === 0 ? 6 : day - 1));
  start.setHours(0, 0, 0, 0);
  const end = new Date(start);
  end.setDate(end.getDate() + 7);
  return pickup >= start && pickup < end;
};

const isFinished = (booking) => ['COMPLETED', 'INVOICED', 'PAID', 'cancelled']
  .includes(normalizedStatus(booking));

const sortBookings = (bookings) => [...bookings].sort((left, right) => {
  const leftDate = parsePickup(left);
  const rightDate = parsePickup(right);
  const now = Date.now();
  const leftFinished = isFinished(left);
  const rightFinished = isFinished(right);
  const leftFuture = !leftFinished && Boolean(leftDate) && leftDate.getTime() >= now;
  const rightFuture = !rightFinished && Boolean(rightDate) && rightDate.getTime() >= now;
  const leftRank = leftFuture ? 0 : leftFinished ? 2 : 1;
  const rightRank = rightFuture ? 0 : rightFinished ? 2 : 1;
  if (leftRank !== rightRank) return leftRank - rightRank;
  return (leftDate?.getTime() || 0) - (rightDate?.getTime() || 0);
});

const money = (value) => {
  const amount = Number(value);
  return Number.isFinite(amount) ? `${amount.toFixed(2)} €` : '—';
};

const cityFromAddress = (address) => {
  const value = String(address || '').trim();
  if (!value) return '—';
  const postal = value.match(/\b\d{5}\s+([^,]+)/);
  if (postal) return postal[1].trim();
  const parts = value.split(',').map((part) => part.trim()).filter(Boolean);
  return parts.reverse().find((part) => !/^(france|\d{5})$/i.test(part)) || parts[0] || value;
};

const reference = (id) => String(id || '').slice(0, 6).toUpperCase() || '—';

const phoneHref = (phone) => {
  const value = String(phone || '').replace(/[^\d+]/g, '');
  return value ? `tel:${value}` : null;
};

const whatsappHref = (booking) => {
  const digits = String(booking?.client_phone || '').replace(/\D/g, '');
  if (!digits) return null;
  const international = digits.startsWith('0') ? `33${digits.slice(1)}` : digits;
  const message = `Bonjour ${booking.client_name || ''}, réservation ${reference(booking.id)} du ${booking.pickup_date || ''} à ${booking.pickup_time || ''}.`;
  return `https://wa.me/${international}?text=${encodeURIComponent(message)}`;
};

const displaySource = (booking) => {
  if (booking?.gclid) return 'Google Ads';
  if (booking?.utm_source) return `UTM : ${booking.utm_source}`;
  if (booking?.source === 'ads_landing') return 'Landing page';
  if (booking?.source === 'website_guest') return 'Site web';
  return booking?.source || 'Non renseignée';
};

const displayDate = (value) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('fr-FR');
};

const courseBadge = (booking) => {
  const status = normalizedStatus(booking);
  return (
    <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-1 text-[11px] font-medium ${COURSE_STATUS_STYLES[status] || 'bg-zinc-500/20 text-zinc-300'}`}>
      {STATUS_LABELS[status] || status}
    </span>
  );
};

const paymentPresentation = (booking) => {
  const status = normalizedStatus(booking);
  const payment = booking?.payment_status;
  if (status === 'cancelled') {
    if (['refunded', 'partially_refunded'].includes(payment)) {
      return payment === 'refunded'
        ? ['Remboursée', 'bg-emerald-500/20 text-emerald-300']
        : ['Partiellement remboursée', 'bg-emerald-500/20 text-emerald-300'];
    }
    return ['Paiement à vérifier', 'bg-zinc-500/20 text-zinc-300'];
  }
  const values = {
    pending: ['À payer', 'bg-yellow-500/20 text-yellow-300'],
    partially_paid: ['Paiement partiel', 'bg-amber-500/20 text-amber-200'],
    paid: ['Payée', 'bg-green-500/20 text-green-300'],
    refunded: ['Remboursée', 'bg-emerald-500/20 text-emerald-300'],
    partially_refunded: ['Partiellement remboursée', 'bg-emerald-500/20 text-emerald-300'],
    failed: ['Échoué', 'bg-red-500/20 text-red-300'],
  };
  return values[payment] || ['À payer', 'bg-yellow-500/20 text-yellow-300'];
};

const paymentBadge = (booking) => {
  const [label, style] = paymentPresentation(booking);
  return <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-1 text-[11px] font-medium ${style}`}>{label}</span>;
};

const SummaryCard = ({ label, value, detail }) => (
  <div className="rounded-xl border border-white/10 bg-[#151515] px-4 py-3">
    <p className="text-xs uppercase tracking-wide text-[#A1A1AA]">{label}</p>
    <p className="mt-1 text-2xl font-semibold text-white">{value}</p>
    {detail && <p className="mt-1 text-xs text-[#C7B588]">{detail}</p>}
  </div>
);

const FilterGroup = ({ label, options, value, onChange, counts }) => (
  <div className="flex min-w-0 items-start gap-2">
    <span className="w-20 shrink-0 pt-2 text-xs font-medium uppercase tracking-wide text-[#A1A1AA]">{label}</span>
    <div className="flex min-w-0 flex-wrap gap-2">
      {options.map(([key, text]) => (
        <button
          key={key}
          type="button"
          onClick={() => onChange(key)}
          className={`rounded-lg px-3 py-2 text-xs font-medium transition ${
            value === key
              ? 'bg-[#D4AF37] text-[#0A0A0A]'
              : 'border border-white/10 bg-[#171717] text-[#CFCFCF] hover:border-[#D4AF37]/50'
          }`}
        >
          {text} {counts ? `(${counts[key] || 0})` : ''}
        </button>
      ))}
    </div>
  </div>
);

const DetailItem = ({ label, children, wide = false }) => {
  if (children === null || children === undefined || children === '' || children === 0) return null;
  return (
    <div className={wide ? 'sm:col-span-2' : ''}>
      <dt className="text-xs text-[#A1A1AA]">{label}</dt>
      <dd className="mt-1 break-words text-sm text-white">{children}</dd>
    </div>
  );
};

const BookingDetailDrawer = ({
  booking,
  onClose,
  onRefresh,
  onEdit,
  onCancel,
  onCancellationDecision,
  onSendQuote,
  onValidateQuote,
  onDownloadDocument,
  onStatusChange,
  onAssign,
  onAssignSelf,
  onPayment,
  onDelete,
}) => {
  const [detail, setDetail] = useState(booking);
  const [comments, setComments] = useState([]);
  const [history, setHistory] = useState([]);
  const [commentsOpen, setCommentsOpen] = useState(false);
  const [newComment, setNewComment] = useState('');
  const [savingComment, setSavingComment] = useState(false);
  const [actionError, setActionError] = useState('');

  useEffect(() => {
    let active = true;
    setDetail(booking);
    setCommentsOpen(false);
    setActionError('');
    Promise.allSettled([
      axios.get(`${API_URL}/api/admin/bookings/${booking.id}`, { withCredentials: true }),
      axios.get(`${API_URL}/api/admin/bookings/${booking.id}/status-history`, { withCredentials: true }),
      axios.get(`${API_URL}/api/bookings/${booking.id}/comments`, { withCredentials: true }),
    ]).then(([detailResult, historyResult, commentsResult]) => {
      if (!active) return;
      if (detailResult.status === 'fulfilled' && !Array.isArray(detailResult.value.data)) {
        const nextDetail = { ...booking, ...detailResult.value.data };
        setDetail(nextDetail);
      }
      if (historyResult.status === 'fulfilled' && Array.isArray(historyResult.value.data)) {
        setHistory(historyResult.value.data);
      }
      if (commentsResult.status === 'fulfilled' && Array.isArray(commentsResult.value.data)) {
        setComments(commentsResult.value.data);
      }
    });
    return () => { active = false; };
  }, [booking]);

  const sendComment = async (event) => {
    event.preventDefault();
    const value = newComment.trim();
    if (!value) return;
    setSavingComment(true);
    setActionError('');
    try {
      await axios.post(`${API_URL}/api/bookings/${booking.id}/comments`, { comment: value }, { withCredentials: true });
      const response = await axios.get(`${API_URL}/api/bookings/${booking.id}/comments`, { withCredentials: true });
      setComments(response.data);
      setNewComment('');
    } catch {
      setActionError('Impossible d’envoyer le commentaire.');
    } finally {
      setSavingComment(false);
    }
  };

  const updateStatus = async (nextStatus) => {
    setActionError('');
    try {
      await onStatusChange(booking.id, nextStatus);
      onRefresh();
    } catch (error) {
      setActionError(error?.response?.data?.detail || 'Impossible de modifier le statut.');
    }
  };

  const phone = phoneHref(detail.client_phone);
  const whatsapp = whatsappHref(detail);
  const statusCanCancel = ['DRAFT', 'QUOTE_SENT', 'QUOTE_ACCEPTED', 'ORDER_ISSUED', 'ASSIGNED']
    .includes(normalizedStatus(detail));
  const quoteCanBeSent = ['DRAFT', 'QUOTE_SENT'].includes(normalizedStatus(detail));
  const quoteCanBeValidated = normalizedStatus(detail) === 'QUOTE_SENT'
    && detail.payment_status !== 'pending';
  const quoteCanBeDownloaded = STATUS_OPTIONS.indexOf(normalizedStatus(detail))
    >= STATUS_OPTIONS.indexOf('QUOTE_SENT');
  const orderCanBeDownloaded = ['ORDER_ISSUED', 'ASSIGNED'].includes(normalizedStatus(detail));
  const invoiceCanBeDownloaded = ['COMPLETED', 'INVOICED', 'PAID'].includes(normalizedStatus(detail));
  const mapOrigin = encodeURIComponent(detail.pickup_address || '');
  const mapDestination = encodeURIComponent(detail.dropoff_address || '');
  const passengerValues = [
    !Number(detail.adult_count) && !Number(detail.child_count) && !Number(detail.infant_count)
      && Number(detail.passenger_count) > 0 ? `${detail.passenger_count} passager(s)` : null,
    Number(detail.adult_count) > 0 ? `${detail.adult_count} adulte(s)` : null,
    Number(detail.child_count) > 0 ? `${detail.child_count} enfant(s)` : null,
    Number(detail.infant_count) > 0 ? `${detail.infant_count} bébé(s)` : null,
    Number(detail.baby_seat_count) > 0 ? `${detail.baby_seat_count} siège(s) bébé` : null,
    Number(detail.booster_seat_count) > 0 ? `${detail.booster_seat_count} rehausseur(s)` : null,
    Number(detail.luggage_count) > 0 ? `${detail.luggage_count} bagage(s)` : null,
  ].filter(Boolean);

  return (
    <div className="fixed inset-0 z-50 bg-black/65" onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <aside
        className="ml-auto flex h-full w-full flex-col border-l border-white/10 bg-[#101010] shadow-2xl md:max-w-2xl"
        aria-label={`Détail de la réservation ${reference(detail.id)}`}
      >
        <header className="flex items-start justify-between border-b border-white/10 px-4 py-4 sm:px-6">
          <div>
            <p className="text-xs uppercase tracking-[0.2em] text-[#A1A1AA]">Réservation</p>
            <h2 className="mt-1 text-xl font-semibold text-white">#{reference(detail.id)}</h2>
            <div className="mt-2 flex flex-wrap gap-2">
              {courseBadge(detail)}
              {paymentBadge(detail)}
            </div>
          </div>
          <button type="button" onClick={onClose} className="rounded-lg border border-white/10 px-3 py-2 text-sm text-[#CFCFCF] hover:border-[#D4AF37]/50">
            Fermer
          </button>
        </header>

        <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-6">
          {actionError && <p role="alert" className="mb-4 rounded-lg bg-red-500/10 p-3 text-sm text-red-300">{actionError}</p>}

          <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <DetailItem label="Créée le">{displayDate(detail.created_at)}</DetailItem>
            <DetailItem label="Source">{displaySource(detail)}</DetailItem>
            <DetailItem label="Client">{detail.client_name}</DetailItem>
            <DetailItem label="Téléphone">
              {phone ? <a className="text-[#D4AF37] underline" href={phone}>{detail.client_phone}</a> : null}
            </DetailItem>
            <DetailItem label="Email" wide>{detail.client_email}</DetailItem>
            <DetailItem label="Date et heure">{detail.pickup_date} · {detail.pickup_time}</DetailItem>
            <DetailItem label="Distance">{Number(detail.distance_km) > 0 ? `${Number(detail.distance_km).toFixed(1)} km` : null}</DetailItem>
            <DetailItem label="Adresse de départ" wide>{detail.pickup_address}</DetailItem>
            <DetailItem label="Adresse d’arrivée" wide>{detail.dropoff_address}</DetailItem>
            <DetailItem label="Durée estimée">{Number(detail.duration_minutes) > 0 ? `${detail.duration_minutes} min` : null}</DetailItem>
            <DetailItem label="Vol / train">{[detail.flight_number, detail.train_number].filter(Boolean).join(' · ')}</DetailItem>
            <DetailItem label="Passagers">{passengerValues.join(' · ')}</DetailItem>
            <DetailItem label="Véhicule">{getCategoryDisplayName(detail.vehicle_category_name) || '—'}</DetailItem>
            <DetailItem label="Options">{detail.disposition_hours ? `Mise à disposition ${detail.disposition_hours} h` : detail.notes || null}</DetailItem>
            <DetailItem label="Chauffeur">{detail.driver_display_name || detail.driver_name}</DetailItem>
            <DetailItem label="Véhicule affecté">
              {[detail.admin_vehicle_brand, detail.admin_vehicle_model, detail.admin_vehicle_plate]
                .filter(Boolean).join(' · ')}
            </DetailItem>
            <DetailItem label="Réalisation">{detail.fulfilled_by_admin ? 'Effectuée par l’administration' : null}</DetailItem>
            <DetailItem label="Prix TTC">{Number(detail.estimated_price) > 0 ? money(detail.estimated_price) : null}</DetailItem>
            <DetailItem label="Paiement">{formatPaymentMethodLabel(detail.payment_method)}</DetailItem>
            <DetailItem label="Reçu">{Number(detail.paid_amount) > 0 ? money(detail.paid_amount) : null}</DetailItem>
            <DetailItem label="Reste à payer">{Number(detail.remaining_amount) > 0 ? money(detail.remaining_amount) : null}</DetailItem>
            <DetailItem label="Motif d’annulation" wide>{detail.cancellation_reason || detail.driver_cancellation_reason}</DetailItem>
            <DetailItem label="Remboursement">
              {Number(detail.refund_amount) > 0
                ? `${money(detail.refund_amount)} · ${detail.refund_status || 'statut non renseigné'}`
                : detail.refund_status}
            </DetailItem>
            <DetailItem label="ID remboursement" wide>{detail.stripe_refund_id}</DetailItem>
            <DetailItem label="Remboursé le">{detail.refunded_at ? displayDate(detail.refunded_at) : null}</DetailItem>
          </dl>

          <section className="mt-6">
            <h3 className="text-sm font-semibold text-[#F3D67A]">Historique des statuts</h3>
            {history.length ? (
              <ol className="mt-3 space-y-2">
                {history.map((entry) => (
                  <li key={entry.id} className="rounded-lg border border-white/10 bg-white/[0.025] p-3 text-sm">
                    <p className="text-white">
                      {STATUS_LABELS[normalizeCourseStatus(entry.from_status)] || entry.from_status || 'Création'}
                      {' → '}
                      {STATUS_LABELS[normalizeCourseStatus(entry.to_status)] || entry.to_status}
                    </p>
                    <p className="mt-1 text-xs text-[#A1A1AA]">{displayDate(entry.changed_at)}{entry.changed_by ? ` · ${entry.changed_by}` : ''}</p>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="mt-2 text-sm text-[#A1A1AA]">Historique non disponible pour cette réservation.</p>
            )}
          </section>

          <section className="mt-6 rounded-xl border border-white/10 bg-white/[0.02] p-4">
            <button type="button" onClick={() => setCommentsOpen((value) => !value)} className="flex w-full items-center justify-between text-sm font-semibold text-[#F3D67A]">
              <span>Commentaires ({comments.length})</span>
              <span>{commentsOpen ? '−' : '+'}</span>
            </button>
            {commentsOpen && (
              <div className="mt-3">
                <div className="max-h-64 space-y-2 overflow-y-auto">
                  {comments.map((comment) => (
                    <article key={comment.id} className="rounded-lg border border-white/10 bg-black/20 p-3">
                      <p className="text-xs text-[#A1A1AA]">{comment.author_name || comment.author_role} · {displayDate(comment.created_at)}</p>
                      <p className="mt-1 text-sm text-white">{comment.comment}</p>
                    </article>
                  ))}
                  {!comments.length && <p className="text-sm text-[#A1A1AA]">Aucun commentaire.</p>}
                </div>
                <form onSubmit={sendComment} className="mt-3 flex gap-2">
                  <input
                    aria-label="Ajouter un commentaire"
                    value={newComment}
                    onChange={(event) => setNewComment(event.target.value)}
                    className="min-w-0 flex-1 rounded-lg border border-white/10 bg-[#090909] px-3 py-2 text-sm"
                    placeholder="Ajouter un commentaire"
                  />
                  <button disabled={savingComment || !newComment.trim()} className="rounded-lg bg-[#D4AF37] px-3 py-2 text-sm font-semibold text-black disabled:opacity-50">
                    Envoyer
                  </button>
                </form>
              </div>
            )}
          </section>

          <section className="mt-6 space-y-3">
            <h3 className="text-sm font-semibold text-[#F3D67A]">Actions</h3>
            <div className="flex flex-wrap gap-2">
              {phone && <a href={phone} className="rounded-lg border border-emerald-500/40 px-3 py-2 text-sm text-emerald-300">Appeler</a>}
              {whatsapp && <a href={whatsapp} target="_blank" rel="noreferrer" className="rounded-lg border border-green-500/40 px-3 py-2 text-sm text-green-300">WhatsApp</a>}
              <a href={`https://www.google.com/maps/dir/?api=1&origin=${mapOrigin}&destination=${mapDestination}`} target="_blank" rel="noreferrer" className="rounded-lg border border-sky-500/40 px-3 py-2 text-sm text-sky-300">Google Maps</a>
              <a href={`https://waze.com/ul?q=${mapDestination}&navigate=yes`} target="_blank" rel="noreferrer" className="rounded-lg border border-cyan-500/40 px-3 py-2 text-sm text-cyan-300">Waze</a>
              <button type="button" onClick={() => onEdit(detail)} className="rounded-lg border border-[#D4AF37]/40 px-3 py-2 text-sm text-[#F3D67A]">Modifier / paiement</button>
              {quoteCanBeSent && <button type="button" onClick={() => onSendQuote(detail.id)} className="rounded-lg border border-blue-500/40 px-3 py-2 text-sm text-blue-300">Renvoyer le devis</button>}
              {quoteCanBeValidated && <button type="button" onClick={() => onValidateQuote(detail.id)} className="rounded-lg border border-sky-500/40 px-3 py-2 text-sm text-sky-300">Valider le devis</button>}
              {quoteCanBeDownloaded && <button type="button" onClick={() => onDownloadDocument(detail.id, 'quote')} className="rounded-lg border border-sky-500/30 px-3 py-2 text-sm text-sky-200">Télécharger le devis</button>}
              {orderCanBeDownloaded && <button type="button" onClick={() => onDownloadDocument(detail.id, 'order')} className="rounded-lg border border-purple-500/30 px-3 py-2 text-sm text-purple-200">Bon de commande</button>}
              {invoiceCanBeDownloaded && <button type="button" onClick={() => onDownloadDocument(detail.id, 'invoice')} className="rounded-lg border border-green-500/30 px-3 py-2 text-sm text-green-200">Facture</button>}
              {normalizedStatus(detail) === 'cancellation_requested' && (
                <>
                  <button type="button" onClick={() => onCancellationDecision(detail, 'approve')} className="rounded-lg border border-green-500/40 px-3 py-2 text-sm text-green-300">Approuver annulation</button>
                  <button type="button" onClick={() => onCancellationDecision(detail, 'reject')} className="rounded-lg border border-red-500/40 px-3 py-2 text-sm text-red-300">Refuser annulation</button>
                </>
              )}
              {statusCanCancel && <button type="button" onClick={() => onCancel(detail)} className="rounded-lg border border-red-500/40 px-3 py-2 text-sm text-red-300">Annuler</button>}
              <button type="button" onClick={() => onDelete(detail)} className="rounded-lg border border-red-500/20 px-3 py-2 text-sm text-red-400">Supprimer de la liste</button>
            </div>

            <div className="rounded-lg border border-white/10 p-3">
              <p className="text-xs text-[#A1A1AA]">Changer le statut de course</p>
              <div className="mt-2 flex flex-wrap gap-2">
                {normalizedStatus(detail) === 'ASSIGNED' && detail.fulfilled_by_admin && (
                  <button type="button" onClick={() => updateStatus('IN_PROGRESS')} className="rounded-lg bg-[#D4AF37] px-4 py-2 text-sm font-semibold text-black">Démarrer la course</button>
                )}
                {normalizedStatus(detail) === 'IN_PROGRESS' && detail.fulfilled_by_admin && (
                  <button type="button" onClick={() => updateStatus('COMPLETED')} className="rounded-lg bg-[#D4AF37] px-4 py-2 text-sm font-semibold text-black">Clôturer la course</button>
                )}
                {['DRAFT', 'QUOTE_SENT', 'QUOTE_ACCEPTED', 'ORDER_ISSUED'].includes(normalizedStatus(detail)) && (
                  <p className="text-sm text-[#A1A1AA]">
                    {normalizedStatus(detail) === 'DRAFT' && 'Envoyez le devis pour passer au statut suivant.'}
                    {normalizedStatus(detail) === 'QUOTE_SENT' && 'Validez le devis pour confirmer la course.'}
                    {['QUOTE_ACCEPTED', 'ORDER_ISSUED'].includes(normalizedStatus(detail)) && 'Affectez un chauffeur pour passer au statut assigné.'}
                  </p>
                )}
                {normalizedStatus(detail) === 'ASSIGNED' && !detail.fulfilled_by_admin && (
                  <p className="text-sm text-[#A1A1AA]">Le démarrage est déclaré par le chauffeur affecté.</p>
                )}
                {normalizedStatus(detail) === 'IN_PROGRESS' && !detail.fulfilled_by_admin && (
                  <p className="text-sm text-[#A1A1AA]">La clôture est déclarée par le chauffeur affecté.</p>
                )}
              </div>
            </div>

            <div className="flex flex-wrap gap-2 rounded-lg border border-white/10 p-3">
              {onAssign && ['QUOTE_ACCEPTED', 'ORDER_ISSUED', 'ASSIGNED'].includes(normalizedStatus(detail)) && (
                <button type="button" data-testid={`assign-btn-${detail.id}`} onClick={() => onAssign(detail)} className="rounded-lg border border-purple-500/40 px-3 py-2 text-sm text-purple-300">Affecter un chauffeur</button>
              )}
              {onAssignSelf && ['QUOTE_ACCEPTED', 'ORDER_ISSUED'].includes(normalizedStatus(detail)) && (
                <button type="button" onClick={() => onAssignSelf(detail)} className="rounded-lg border border-purple-500/40 px-3 py-2 text-sm text-purple-300">S’affecter</button>
              )}
              {onPayment
                && ['COMPLETED', 'INVOICED', 'PAID'].includes(normalizedStatus(detail))
                && ['pending', 'partially_paid'].includes(detail.payment_status) && (
                <button type="button" data-testid={`payment-received-btn-${detail.id}`} onClick={() => onPayment(detail)} className="rounded-lg border border-emerald-500/40 px-3 py-2 text-sm text-emerald-300">Enregistrer un paiement</button>
              )}
            </div>

            <WaitingTimer waiting={detail.waiting} />
            <RouteChangeNotice change={detail.route_change} />
            {detail.fulfilled_by_admin && <ArriveButton booking={detail} onChanged={onRefresh} />}
            <AdminOperationReviews booking={detail} onChanged={onRefresh} />
            <ChargeDraftEditor key={`${detail.id}-${detail.route_change?.review?.reviewed_at}-${detail.waiting?.review?.reviewed_at}`} bookingId={detail.id} />
          </section>
        </div>
      </aside>
    </div>
  );
};

const BookingActions = ({ booking, onOpen }) => {
  const phone = phoneHref(booking.client_phone);
  const whatsapp = whatsappHref(booking);
  return (
    <div className="flex items-center gap-2">
      <button type="button" onClick={(event) => { event.stopPropagation(); onOpen(); }} className="rounded-md border border-[#D4AF37]/40 px-2 py-1 text-xs text-[#F3D67A]">Détail</button>
      {phone && <a onClick={(event) => event.stopPropagation()} href={phone} className="text-xs text-emerald-300">Appeler</a>}
      {whatsapp && <a onClick={(event) => event.stopPropagation()} href={whatsapp} target="_blank" rel="noreferrer" className="text-xs text-green-300">WhatsApp</a>}
    </div>
  );
};

export default function AdminBookingsOverview({
  bookings,
  initialCourseFilter = 'all',
  initialPaymentFilter = 'all',
  onRefresh,
  onEdit,
  onCancel,
  onCancellationDecision,
  onSendQuote,
  onValidateQuote,
  onDownloadDocument,
  onStatusChange,
  onAssign,
  onAssignSelf,
  onPayment,
  onDelete,
}) {
  const [courseFilter, setCourseFilter] = useState(initialCourseFilter);
  const [paymentFilter, setPaymentFilter] = useState(initialPaymentFilter);
  const [dateFilter, setDateFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState(null);
  const pageSize = 15;

  useEffect(() => { setPage(1); }, [courseFilter, paymentFilter, dateFilter, search]);
  useEffect(() => {
    setSelected((current) => {
      if (!current) return current;
      return bookings.find((booking) => booking.id === current.id) || null;
    });
  }, [bookings]);

  const sorted = useMemo(() => sortBookings(bookings), [bookings]);
  const nextBookingId = sorted.find((booking) => {
    const pickup = parsePickup(booking);
    return !isFinished(booking) && pickup && pickup.getTime() >= Date.now();
  })?.id;

  const courseCounts = Object.fromEntries(COURSE_FILTERS.map(([key]) => [
    key,
    sorted.filter((booking) => courseFilterMatches(booking, key)).length,
  ]));
  const paymentCounts = Object.fromEntries(PAYMENT_FILTERS.map(([key]) => [
    key,
    sorted.filter((booking) => paymentFilterMatches(booking, key)).length,
  ]));

  const filtered = sorted.filter((booking) => {
    const query = search.trim().toLowerCase();
    const matchesSearch = !query || [booking.client_name, booking.client_email, booking.client_phone]
      .some((value) => String(value || '').toLowerCase().includes(query));
    return matchesSearch
      && courseFilterMatches(booking, courseFilter)
      && paymentFilterMatches(booking, paymentFilter)
      && dateMatches(booking, dateFilter);
  });
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, totalPages);
  const pageBookings = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  const now = new Date();
  const todayBookings = bookings.filter((booking) => dateMatches(booking, 'today', now));
  const tomorrowBookings = bookings.filter((booking) => dateMatches(booking, 'tomorrow', now));
  const todayTotal = todayBookings.reduce((sum, booking) => sum + Number(booking.estimated_price || 0), 0);
  const pendingCount = bookings.filter((booking) => {
    const status = normalizedStatus(booking);
    return ['DRAFT', 'QUOTE_SENT', 'cancellation_requested'].includes(status);
  }).length;
  const monthRevenue = bookings.reduce((sum, booking) => {
    const pickup = parsePickup(booking);
    if (!pickup || pickup.getMonth() !== now.getMonth() || pickup.getFullYear() !== now.getFullYear()) return sum;
    const amount = Number(booking.paid_amount);
    if (Number.isFinite(amount) && amount > 0) return sum + amount;
    if (booking.payment_status === 'paid') return sum + Number(booking.estimated_price || 0);
    return sum;
  }, 0);

  const reset = () => {
    setCourseFilter('all');
    setPaymentFilter('all');
    setDateFilter('all');
    setSearch('');
  };

  return (
    <>
      <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <SummaryCard label="Aujourd'hui" value={todayBookings.length} detail={money(todayTotal)} />
        <SummaryCard label="En attente" value={pendingCount} detail="Brouillons, devis, annulations" />
        <SummaryCard label="Demain" value={tomorrowBookings.length} detail={`${tomorrowBookings.length} course(s)`} />
        <SummaryCard label="CA du mois" value={money(monthRevenue)} detail="Encaissements enregistrés" />
      </section>

      <section className="mt-4 space-y-3 rounded-xl border border-white/10 bg-[#111] p-4">
        <FilterGroup label="Course" options={COURSE_FILTERS} value={courseFilter} onChange={setCourseFilter} counts={courseCounts} />
        <FilterGroup label="Paiement" options={PAYMENT_FILTERS} value={paymentFilter} onChange={setPaymentFilter} counts={paymentCounts} />
        <div className="grid gap-3 pt-1 lg:grid-cols-[minmax(260px,1fr)_auto_auto]">
          <label className="block">
            <span className="sr-only">Rechercher une réservation</span>
            <input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Rechercher nom, email ou téléphone"
              className="w-full rounded-lg border border-white/10 bg-[#090909] px-3 py-2.5 text-sm text-white outline-none focus:border-[#D4AF37]/60"
            />
          </label>
          <div className="flex flex-wrap gap-2">
            {DATE_FILTERS.map(([key, label]) => (
              <button key={key} type="button" onClick={() => setDateFilter(key)} className={`rounded-lg px-3 py-2 text-xs ${dateFilter === key ? 'bg-[#D4AF37] text-black' : 'border border-white/10 text-[#CFCFCF]'}`}>
                {label}
              </button>
            ))}
          </div>
          <button type="button" onClick={reset} className="rounded-lg border border-white/15 px-3 py-2 text-xs text-[#CFCFCF]">Réinitialiser</button>
        </div>
      </section>

      <div className="mt-4 overflow-hidden rounded-xl border border-white/10 bg-[#111]">
        <div className="hidden overflow-x-auto md:block">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="bg-[#1A1A1A] text-[#A1A1AA]">
              <tr>
                {['Date et heure', 'Client', 'Trajet', 'Véhicule', 'Prix', 'Course', 'Paiement', 'Actions'].map((title) => (
                  <th key={title} className="whitespace-nowrap px-3 py-3 font-medium">{title}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {pageBookings.map((booking) => {
                const pickup = parsePickup(booking);
                const soon = pickup && pickup.getTime() > Date.now() && pickup.getTime() - Date.now() < 2 * 60 * 60 * 1000
                  && ['DRAFT', 'QUOTE_SENT'].includes(normalizedStatus(booking));
                return (
                  <tr
                    key={booking.id}
                    data-testid={`booking-row-${booking.id}`}
                    onClick={() => setSelected(booking)}
                    className={`cursor-pointer border-t border-white/5 transition hover:bg-white/[0.035] ${
                      booking.id === nextBookingId ? 'bg-[#D4AF37]/10' : ''
                    } ${soon ? 'outline outline-1 -outline-offset-1 outline-red-500/60' : ''}`}
                  >
                    <td className="whitespace-nowrap px-3 py-3">
                      <p className="font-medium text-white">{booking.pickup_date || '—'}</p>
                      <p className="text-[#A1A1AA]">{booking.pickup_time || '—'}{booking.id === nextBookingId ? ' · Prochaine' : ''}</p>
                      {soon && <p className="text-red-300">Moins de 2 h</p>}
                    </td>
                    <td className="min-w-40 px-3 py-3">
                      <p className="font-medium text-white">{booking.client_name || '—'}</p>
                      {booking.client_phone && <a onClick={(event) => event.stopPropagation()} href={phoneHref(booking.client_phone)} className="text-[#D4AF37]">{booking.client_phone}</a>}
                    </td>
                    <td className="max-w-52 px-3 py-3 text-[#CFCFCF]">{cityFromAddress(booking.pickup_address)} → {cityFromAddress(booking.dropoff_address)}</td>
                    <td className="whitespace-nowrap px-3 py-3 text-[#CFCFCF]">{getCategoryDisplayName(booking.vehicle_category_name) || '—'}</td>
                    <td className="whitespace-nowrap px-3 py-3 font-medium text-[#F3D67A]">
                      {Number(booking.estimated_price) > 0 ? money(booking.estimated_price) : '—'}
                    </td>
                    <td className="px-3 py-3">{courseBadge(booking)}</td>
                    <td className="px-3 py-3">{paymentBadge(booking)}</td>
                    <td className="px-3 py-3"><BookingActions booking={booking} onOpen={() => setSelected(booking)} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="space-y-2 p-2 md:hidden">
          {pageBookings.map((booking) => (
            <article
              key={booking.id}
              onClick={() => setSelected(booking)}
              className={`rounded-lg border p-3 ${booking.id === nextBookingId ? 'border-[#D4AF37]/70 bg-[#D4AF37]/10' : 'border-white/10 bg-[#151515]'}`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-sm font-semibold text-white">{booking.client_name || '—'}</p>
                  <p className="text-xs text-[#A1A1AA]">{booking.pickup_date} · {booking.pickup_time}</p>
                  {parsePickup(booking)?.getTime() > Date.now()
                    && parsePickup(booking)?.getTime() - Date.now() < 2 * 60 * 60 * 1000
                    && ['DRAFT', 'QUOTE_SENT'].includes(normalizedStatus(booking))
                    && <p className="mt-1 text-xs text-red-300">Alerte : départ dans moins de 2 h</p>}
                </div>
                <p className="text-sm font-semibold text-[#F3D67A]">
                  {Number(booking.estimated_price) > 0 ? money(booking.estimated_price) : '—'}
                </p>
              </div>
              <p className="mt-2 text-xs text-[#CFCFCF]">{cityFromAddress(booking.pickup_address)} → {cityFromAddress(booking.dropoff_address)}</p>
              <div className="mt-2 flex flex-wrap gap-2">{courseBadge(booking)}{paymentBadge(booking)}</div>
              <div className="mt-3"><BookingActions booking={booking} onOpen={() => setSelected(booking)} /></div>
            </article>
          ))}
        </div>

        {!filtered.length && <p className="p-10 text-center text-sm text-[#A1A1AA]">Aucune réservation ne correspond aux filtres.</p>}
        <footer className="flex items-center justify-between border-t border-white/10 bg-[#151515] px-3 py-3 text-xs text-[#A1A1AA]">
          <span>{filtered.length} réservation(s) · page {currentPage}/{totalPages}</span>
          <div className="flex gap-2">
            <button type="button" disabled={currentPage <= 1} onClick={() => setPage(currentPage - 1)} className="rounded border border-white/10 px-3 py-1.5 disabled:opacity-40">Précédent</button>
            <button type="button" disabled={currentPage >= totalPages} onClick={() => setPage(currentPage + 1)} className="rounded border border-white/10 px-3 py-1.5 disabled:opacity-40">Suivant</button>
          </div>
        </footer>
      </div>

      {selected && (
        <BookingDetailDrawer
          booking={selected}
          onClose={() => setSelected(null)}
          onRefresh={onRefresh}
          onEdit={onEdit}
          onCancel={onCancel}
          onCancellationDecision={onCancellationDecision}
          onSendQuote={onSendQuote}
          onValidateQuote={onValidateQuote}
          onDownloadDocument={onDownloadDocument}
          onStatusChange={onStatusChange}
          onAssign={onAssign}
          onAssignSelf={onAssignSelf}
          onPayment={onPayment}
          onDelete={onDelete}
        />
      )}
    </>
  );
}

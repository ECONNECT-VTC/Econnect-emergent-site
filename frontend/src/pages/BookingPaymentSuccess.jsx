import { useCallback, useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  Calendar,
  CarSimple,
  CheckCircle,
  CircleNotch,
  CreditCard,
  EnvelopeSimple,
  MapPin,
  Receipt,
  Users,
  Wallet,
} from '@phosphor-icons/react';
import {
  clearBookingCheckoutDraft,
  confirmBookingPayment,
  createPublicBookingCheckout,
  getPublicBooking,
  selectPublicPaymentMethod,
} from '@/utils/bookingCheckout';
import {
  trackBookingConfirmed,
  trackBookingConversion,
  trackGenerateLead,
  trackPaymentStarted,
} from '@/utils/googleAds';
import { formatBookingReference } from '@/utils/bookingReference';

const BookingPaymentSuccess = () => {
  const { lang = 'fr' } = useParams();
  const [searchParams] = useSearchParams();
  const [booking, setBooking] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [actionLoading, setActionLoading] = useState('');
  const bookingId = searchParams.get('booking_id');
  const sessionId = searchParams.get('session_id');

  const loadPublicBooking = useCallback(async ({ verifyPayment = false } = {}) => {
    if (!bookingId) {
      throw new Error('Identifiant de réservation introuvable.');
    }
    if (verifyPayment && sessionId) {
      const response = await confirmBookingPayment(bookingId, sessionId);
      if (response.verified || ['paid', 'partially_paid'].includes(response.booking?.payment_status)) {
        trackBookingConversion(response.booking?.id || bookingId);
      }
      return response.booking;
    }
    const guestBooking = await getPublicBooking(bookingId);
    return guestBooking;
  }, [bookingId, sessionId]);

  useEffect(() => {
    clearBookingCheckoutDraft();
    const loadBooking = async () => {
      if (!bookingId) {
        setError('Identifiant de réservation introuvable.');
        setLoading(false);
        return;
      }
      try {
        try {
          setBooking(await loadPublicBooking({ verifyPayment: Boolean(sessionId) }));
        } catch (paymentError) {
          if (!sessionId) throw paymentError;
          setBooking(await getPublicBooking(bookingId));
          setError(
            paymentError?.response?.data?.detail
            || 'Le paiement est en cours de synchronisation. Vous pouvez vérifier à nouveau dans quelques instants.'
          );
        }
      } catch (err) {
        setError(err?.response?.data?.detail || 'Réservation introuvable.');
      } finally {
        setLoading(false);
      }
    };
    loadBooking();
  }, [bookingId, sessionId, loadPublicBooking]);

  useEffect(() => {
    if (!booking?.id) return;
    const paymentConfirmed = ['paid', 'partially_paid'].includes(booking.payment_status);
    const cancelledBooking = ['cancelled', 'cancellation_requested'].includes(
      String(booking.status || '').toLowerCase(),
    );
    const deferredBookingConfirmed = booking.payment_method === 'invoice' && !cancelledBooking;
    if (!paymentConfirmed && !deferredBookingConfirmed) return;

    trackGenerateLead(booking.id, booking.estimated_price);
    trackBookingConfirmed(booking.id, booking.estimated_price);
  }, [booking]);

  const payOnline = async () => {
    setError('');
    setActionLoading('card');
    try {
      trackPaymentStarted(bookingId);
      const checkout = await createPublicBookingCheckout(bookingId);
      if (!checkout.checkout_url) throw new Error('URL Stripe introuvable.');
      window.location.assign(checkout.checkout_url);
    } catch (err) {
      setError(err?.response?.data?.detail || 'Impossible de lancer le paiement en ligne.');
      setActionLoading('');
    }
  };

  const retryPaymentVerification = async () => {
    setError('');
    setActionLoading('verification');
    try {
      const response = await confirmBookingPayment(bookingId, sessionId || booking?.stripe_checkout_session_id);
      setBooking(response.booking);
      if (!(response.verified || ['paid', 'partially_paid'].includes(response.booking?.payment_status))) {
        setError('Le paiement Stripe n’est pas encore confirmé. Réessayez dans quelques instants.');
      }
    } catch (err) {
      setError(err?.response?.data?.detail || 'Impossible de vérifier le paiement Stripe.');
    } finally {
      setActionLoading('');
    }
  };

  const chooseDeferredPayment = async (paymentMethod) => {
    setError('');
    setActionLoading(paymentMethod);
    try {
      const updated = await selectPublicPaymentMethod(bookingId, paymentMethod);
      setBooking(updated);
      if (paymentMethod === 'cash' || paymentMethod === 'tpe') {
        trackPaymentStarted(bookingId);
        const checkout = await createPublicBookingCheckout(bookingId);
        if (!checkout.checkout_url) throw new Error('URL Stripe introuvable.');
        window.location.assign(checkout.checkout_url);
      }
    } catch (err) {
      setError(err?.response?.data?.detail || 'Impossible d’enregistrer ce mode de paiement.');
      setActionLoading('');
    }
  };

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#0A0A0A] text-[#D4AF37]">
        <CircleNotch size={36} className="animate-spin" />
      </div>
    );
  }

  const firstName = booking?.client_name?.trim().split(/\s+/)[0] || '';
  const amount = Number(booking?.estimated_price || 0);
  const paid = ['paid', 'partially_paid'].includes(booking?.payment_status);
  const invoiceMethod = booking?.payment_method === 'invoice';
  const depositMethod = ['cash', 'tpe'].includes(booking?.payment_method);
  const cardMethod = booking?.payment_method === 'cb';
  const depositAmount = amount * 0.2;

  return (
    <div className="min-h-screen bg-[#0A0A0A] px-4 py-16 text-white sm:px-6">
      <div className="mx-auto max-w-3xl rounded-2xl border border-[#D4AF37]/25 bg-[#111] p-6 shadow-2xl sm:p-10">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
          <Link to={`/${lang}`} className="inline-flex items-center gap-2 text-sm font-medium text-[#D4AF37] hover:text-[#F3D67A]">
            <ArrowLeft size={17} /> Retour à l’accueil
          </Link>
          <Link to="/vtc-paris" className="text-sm text-[#A1A1AA] underline decoration-white/20 underline-offset-4 hover:text-white">
            Nouvelle réservation
          </Link>
        </div>
        <div className="text-center">
          <CheckCircle size={52} weight="fill" className="mx-auto text-[#D4AF37]" />
          <h1 className="mt-5 text-3xl font-bold font-['Cormorant_Garamond'] sm:text-4xl">
            Merci {firstName}{firstName ? ' ' : ''}!
          </h1>
          <p className="mt-2 text-lg text-[#F3D67A]">
          Référence {formatBookingReference(booking?.id || bookingId)} — votre demande est enregistrée.
          </p>
        </div>

        {error && <p role="alert" className="mt-6 rounded-lg bg-red-500/10 p-3 text-sm text-red-300">{error}</p>}

        {booking && (
          <>
            <div className="mt-8 grid gap-3 rounded-xl border border-[#D4AF37]/20 bg-[#1E1E1E] p-5 text-sm text-[#C7B588] sm:grid-cols-2">
              <p className="flex items-center gap-2"><Calendar size={16} className="text-[#D4AF37]" /> {booking.pickup_date} à {booking.pickup_time}</p>
              <p className="flex items-center gap-2"><CarSimple size={16} className="text-[#D4AF37]" /> {booking.vehicle_category_name || 'Véhicule confirmé'}</p>
              <p className="flex min-w-0 items-start gap-2 sm:col-span-2">
                <MapPin size={16} className="mt-0.5 shrink-0 text-[#D4AF37]" />
                <span className="min-w-0 break-words">{booking.pickup_address} → {booking.dropoff_address}</span>
              </p>
              <p className="flex items-center gap-2"><Users size={16} className="text-[#D4AF37]" /> {booking.passenger_count} passager{booking.passenger_count > 1 ? 's' : ''}</p>
              <p className="text-right text-xl font-bold text-[#F3D67A]">{amount.toFixed(2)} € TTC</p>
              {booking.flight_number && <p className="sm:col-span-2">Vol : {booking.flight_number}</p>}
              {booking.train_number && <p className="sm:col-span-2">Train : {booking.train_number}</p>}
              <p className="sm:col-span-2">Valises : {booking.luggage_count || 0}</p>
            </div>

            {!paid && invoiceMethod && (
              <p className="mt-6 rounded-lg bg-[#D4AF37]/10 p-4 text-[#F3D67A]">
                Paiement sur facture sélectionné. Aucun acompte en ligne n’est demandé ; une facture sera préparée par notre équipe.
              </p>
            )}

            {!paid && (depositMethod || cardMethod) && (
              <div className="mt-6 rounded-xl border border-[#D4AF37]/25 bg-black/20 p-5">
                <h2 className="text-lg font-semibold">
                  {depositMethod ? 'Acompte de réservation requis' : 'Paiement par carte bancaire'}
                </h2>
                {depositMethod && (
                  <p className="mt-2 text-sm text-[#C7B588]">
                    Réglez un acompte de 20 % ({depositAmount.toFixed(2)} €). Le solde de {(amount - depositAmount).toFixed(2)} €
                    {' '}sera payé {booking.payment_method === 'cash' ? 'en espèces' : 'par TPE'} au chauffeur.
                  </p>
                )}
                <button
                  type="button"
                  onClick={payOnline}
                  disabled={Boolean(actionLoading)}
                  className="mt-4 inline-flex min-h-14 w-full items-center justify-center gap-2 rounded-lg bg-[#D4AF37] px-5 font-bold text-white hover:bg-[#B99136]"
                >
                  <CreditCard size={20} />
                  {actionLoading === 'card'
                    ? 'Ouverture du paiement…'
                    : depositMethod
                      ? `Payer l’acompte de ${depositAmount.toFixed(2)} €`
                      : `Payer ${amount.toFixed(2)} € en ligne`}
                </button>
                <p className="mt-2 text-center text-xs text-[#A1A1AA]">Carte, Apple Pay ou Google Pay via Stripe.</p>
                {(sessionId || booking.stripe_checkout_session_id) && (
                  <button
                    type="button"
                    onClick={retryPaymentVerification}
                    disabled={Boolean(actionLoading)}
                    className="mt-3 min-h-11 w-full rounded-lg border border-[#D4AF37]/40 px-4 text-sm font-semibold text-[#F3D67A] hover:bg-[#D4AF37]/10 disabled:opacity-60"
                  >
                    {actionLoading === 'verification' ? 'Vérification en cours…' : 'Vérifier le paiement Stripe'}
                  </button>
                )}
              </div>
            )}

            {!paid && !booking?.payment_method && (
              <div className="mt-6 rounded-xl border border-white/10 bg-black/20 p-5">
                <h2 className="text-lg font-semibold">Choisissez votre mode de paiement</h2>
                <button
                  type="button"
                  onClick={payOnline}
                  disabled={Boolean(actionLoading)}
                  className="mt-4 inline-flex min-h-14 w-full items-center justify-center gap-2 rounded-lg bg-[#D4AF37] px-5 font-bold text-[#0A0A0A] hover:bg-[#F0C74A]"
                >
                  <CreditCard size={20} />
                  {actionLoading === 'card' ? 'Ouverture de Stripe…' : `Payer ${amount.toFixed(2)} € en ligne`}
                </button>
                <p className="mt-2 text-center text-xs text-[#A1A1AA]">Carte, Apple Pay, Google Pay et moyens disponibles sur votre compte Stripe.</p>
                <div className="mt-3 grid gap-3 sm:grid-cols-3">
                  <button
                    type="button"
                    onClick={() => chooseDeferredPayment('cash')}
                    disabled={Boolean(actionLoading)}
                    className="inline-flex min-h-12 items-center justify-center gap-2 rounded-lg border border-[#D4AF37]/50 px-4 text-sm font-semibold text-[#F3D67A]"
                  >
                    <Wallet size={18} /> Espèces + acompte 20 %
                  </button>
                  <button
                    type="button"
                    onClick={() => chooseDeferredPayment('tpe')}
                    disabled={Boolean(actionLoading)}
                    className="inline-flex min-h-12 items-center justify-center gap-2 rounded-lg border border-[#D4AF37]/50 px-4 text-sm font-semibold text-[#F3D67A]"
                  >
                    <CreditCard size={18} /> TPE + acompte 20 %
                  </button>
                  <button
                    type="button"
                    onClick={() => chooseDeferredPayment('invoice')}
                    disabled={Boolean(actionLoading)}
                    className="inline-flex min-h-12 items-center justify-center gap-2 rounded-lg border border-white/20 px-4 text-sm font-semibold"
                  >
                    <Receipt size={18} /> Payer sur facture
                  </button>
                </div>
              </div>
            )}

            {paid && <p className="mt-6 rounded-lg bg-green-500/10 p-4 text-green-300">Paiement confirmé. Votre reçu et les documents seront accessibles dans votre espace.</p>}
            {booking.payment_status === 'partially_paid' && (
              <p className="mt-3 text-sm text-[#C7B588]">
                Acompte payé : {Number(booking.paid_amount || 0).toFixed(2)} € · Solde restant : {Number(booking.remaining_amount || 0).toFixed(2)} €
              </p>
            )}
            {!booking.client_id && (
              <div className="mt-7 rounded-xl border border-[#D4AF37]/30 bg-[#D4AF37]/10 p-5">
                <h2 className="font-semibold text-white">Créez votre compte en 30 secondes</h2>
                <p className="mt-2 text-sm text-[#A1A1AA]">Retrouvez vos courses, modifiez-les et consultez vos factures Stripe depuis votre espace client.</p>
                <Link
                  to={`/${lang}/register`}
                  state={{
                    guestBooking: {
                      id: booking.id,
                      name: booking.client_name,
                      email: booking.client_email,
                      phone: booking.client_phone,
                    },
                  }}
                  className="mt-4 inline-flex min-h-11 items-center rounded-lg bg-[#D4AF37] px-5 font-semibold text-black"
                >
                  Créer mon compte
                </Link>
              </div>
            )}

            <p className="mt-6 flex items-center gap-2 text-xs text-[#A1A1AA]"><EnvelopeSimple size={16} /> Une confirmation est envoyée à {booking.client_email}.</p>
          </>
        )}
        {!booking && (
          <div className="mt-7 text-center">
            <Link to={`/${lang}`} className="inline-flex min-h-11 items-center rounded-lg bg-[#D4AF37] px-5 font-semibold text-black">
              Retourner sur le site
            </Link>
          </div>
        )}
      </div>
    </div>
  );
};

export default BookingPaymentSuccess;

import { act } from 'react';
import { createRoot } from 'react-dom/client';
import BookingPaymentSuccess from './BookingPaymentSuccess';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const mockClearBookingCheckoutDraft = jest.fn();
const mockConfirmBookingPayment = jest.fn();
const mockGetPublicBooking = jest.fn();
const mockCreatePublicBookingCheckout = jest.fn();
const mockSelectPublicPaymentMethod = jest.fn();
const mockLink = jest.fn();
let mockSearchQuery = 'booking_id=booking_1&session_id=cs_test_1';

jest.mock('react-router-dom', () => {
  const React = require('react');
  return {
    Link: (props) => {
      mockLink(props);
      return React.createElement('a', props, props.children);
    },
    useParams: () => ({ lang: 'fr' }),
    useSearchParams: () => [new URLSearchParams(mockSearchQuery)],
  };
}, { virtual: true });

jest.mock('@/config', () => 'http://api.test', { virtual: true });
jest.mock('@/utils/bookingCheckout', () => ({
  clearBookingCheckoutDraft: (...args) => mockClearBookingCheckoutDraft(...args),
  confirmBookingPayment: (...args) => mockConfirmBookingPayment(...args),
  getPublicBooking: (...args) => mockGetPublicBooking(...args),
  createPublicBookingCheckout: (...args) => mockCreatePublicBookingCheckout(...args),
  selectPublicPaymentMethod: (...args) => mockSelectPublicPaymentMethod(...args),
}), { virtual: true });

describe('BookingPaymentSuccess', () => {
  let container;
  let root;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    mockClearBookingCheckoutDraft.mockReset();
    mockConfirmBookingPayment.mockReset();
    mockGetPublicBooking.mockReset();
    mockCreatePublicBookingCheckout.mockReset();
    mockSelectPublicPaymentMethod.mockReset();
    mockSearchQuery = 'booking_id=booking_1&session_id=cs_test_1';
    mockLink.mockReset();
    window.gtag = jest.fn();
    window.sessionStorage.clear();
    mockConfirmBookingPayment.mockResolvedValue({
      verified: true,
      booking: {
        id: 'booking_1',
        client_id: 'u1',
        client_name: 'Client Test',
        client_email: 'client@test.com',
        pickup_address: 'Paris',
        dropoff_address: 'CDG',
        pickup_date: '20/06/2026',
        pickup_time: '10:30',
        transfer_type: 'simple',
        status: 'received',
        payment_status: 'paid',
        estimated_price: 120,
        paid_amount: 120,
        created_at: '2026-06-04T20:00:00Z',
      },
    });
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  it('confirms payment and clears the draft on mount', async () => {
    await act(async () => {
      root.render(<BookingPaymentSuccess />);
    });

    await act(async () => {
      await Promise.resolve();
    });

    expect(mockClearBookingCheckoutDraft).toHaveBeenCalledTimes(1);
    expect(mockConfirmBookingPayment).toHaveBeenCalledWith('booking_1', 'cs_test_1');
    expect(container.textContent).toContain('Paiement confirmé');
    expect(window.gtag).toHaveBeenCalledWith('event', 'conversion', {
      send_to: 'AW-18623453589/lFqDCNnRgckdEJWzrbBF',
      value: 0,
      currency: 'EUR',
    });
    expect(window.gtag).toHaveBeenCalledWith('event', 'generate_lead', {
      send_to: 'G-X58BT0BG10',
      event_category: 'booking',
      value: 120,
      currency: 'EUR',
      transaction_id: 'booking_1',
    });
    expect(window.gtag).toHaveBeenCalledWith('event', 'booking_confirmed', {
      send_to: 'G-X58BT0BG10',
      event_category: 'booking',
      value: 120,
      currency: 'EUR',
      transaction_id: 'booking_1',
    });
    expect(container.textContent).toContain('Référence BOOKIN');
    expect(container.textContent).not.toContain('booking_1');
    expect(container.textContent).toContain('120.00 € TTC');
  });

  it('treats a paid deposit as a confirmed initial payment', async () => {
    mockConfirmBookingPayment.mockResolvedValueOnce({
      verified: false,
      payment_status: 'partially_paid',
      booking: {
        id: 'booking_1',
        client_id: 'u1',
        client_name: 'Client Test',
        client_email: 'client@test.com',
        pickup_address: 'Paris',
        dropoff_address: 'CDG',
        pickup_date: '20/06/2026',
        pickup_time: '10:30',
        transfer_type: 'simple',
        status: 'QUOTE_ACCEPTED',
        payment_status: 'partially_paid',
        estimated_price: 25.5,
        paid_amount: 5.1,
        remaining_amount: 20.4,
        created_at: '2026-06-04T20:00:00Z',
      },
    });

    await act(async () => {
      root.render(<BookingPaymentSuccess />);
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Paiement confirmé');
    expect(container.textContent).toContain('Acompte payé : 5.10 €');
    expect(container.textContent).toContain('Solde restant : 20.40 €');
    expect(window.gtag.mock.calls.map((call) => call[1])).toEqual([
      'conversion',
      'generate_lead',
      'booking_confirmed',
    ]);
  });

  it('offers payment after guest confirmation without a Stripe session', async () => {
    mockSearchQuery = 'booking_id=guest-1';
    mockGetPublicBooking.mockResolvedValue({
      id: 'guest-1',
      client_id: null,
      client_name: 'Mamadou Diop',
      client_email: 'mamadou@example.com',
      pickup_address: 'Beauvais',
      dropoff_address: 'Paris',
      pickup_date: '23/12/2026',
      pickup_time: '01:30',
      passenger_count: 2,
      estimated_price: 150,
      payment_status: 'pending',
      payment_method: null,
    });

    await act(async () => root.render(<BookingPaymentSuccess />));
    await act(async () => Promise.resolve());

    expect(mockConfirmBookingPayment).not.toHaveBeenCalled();
    expect(mockGetPublicBooking).toHaveBeenCalledWith('guest-1');
    expect(container.textContent).toContain('Merci Mamadou !');
    expect(container.textContent).toContain('Payer 150.00 € en ligne');
    expect(container.textContent).toContain('Espèces + acompte 20 %');
    expect(container.textContent).toContain('TPE + acompte 20 %');
    expect(container.textContent).toContain('Payer sur facture');
    expect(container.textContent).not.toContain('Suivre ma réservation');
    expect(window.gtag).not.toHaveBeenCalled();
  });

  it('tracks an invoice booking only once when the confirmation is refreshed', async () => {
    mockSearchQuery = 'booking_id=invoice-1';
    mockGetPublicBooking.mockResolvedValue({
      id: 'invoice-1',
      client_id: null,
      client_name: 'Client Facture',
      client_email: 'invoice@example.com',
      pickup_address: 'Paris',
      dropoff_address: 'CDG',
      pickup_date: '23/12/2026',
      pickup_time: '01:30',
      passenger_count: 1,
      estimated_price: 80,
      payment_status: 'pending',
      payment_method: 'invoice',
    });

    await act(async () => root.render(<BookingPaymentSuccess />));
    await act(async () => Promise.resolve());
    await act(async () => {
      root.unmount();
      root = createRoot(container);
      root.render(<BookingPaymentSuccess />);
    });
    await act(async () => Promise.resolve());

    expect(window.gtag.mock.calls.filter((call) => call[1] === 'booking_confirmed')).toHaveLength(1);
    expect(window.gtag.mock.calls.filter((call) => call[1] === 'generate_lead')).toHaveLength(1);
  });

  it('does not track a cancelled invoice booking as confirmed', async () => {
    mockSearchQuery = 'booking_id=cancelled-invoice';
    mockGetPublicBooking.mockResolvedValue({
      id: 'cancelled-invoice',
      client_id: null,
      client_name: 'Client Facture',
      client_email: 'invoice@example.com',
      pickup_address: 'Paris',
      dropoff_address: 'CDG',
      pickup_date: '23/12/2026',
      pickup_time: '01:30',
      passenger_count: 1,
      estimated_price: 80,
      payment_status: 'pending',
      payment_method: 'invoice',
      status: 'cancelled',
    });

    await act(async () => root.render(<BookingPaymentSuccess />));
    await act(async () => Promise.resolve());

    expect(window.gtag).not.toHaveBeenCalled();
  });

  it('shows and charges a 20% deposit for cash bookings', async () => {
    mockSearchQuery = 'booking_id=guest-cash';
    mockGetPublicBooking.mockResolvedValue({
      id: 'guest-cash',
      client_id: null,
      client_name: 'Mamadou Diop',
      client_email: 'mamadou@example.com',
      pickup_address: 'Paris',
      dropoff_address: 'CDG',
      pickup_date: '23/12/2026',
      pickup_time: '01:30',
      passenger_count: 2,
      estimated_price: 200,
      payment_status: 'pending',
      payment_method: 'cash',
    });

    await act(async () => root.render(<BookingPaymentSuccess />));
    await act(async () => Promise.resolve());

    expect(container.textContent).toContain('Acompte de réservation requis');
    expect(container.textContent).toContain('40.00 €');
    expect(container.textContent).toContain('160.00 €');
    expect(container.textContent).toContain('en espèces');
  });

  it('keeps booking details and retry actions visible when Stripe verification fails', async () => {
    mockConfirmBookingPayment.mockRejectedValueOnce({
      response: { data: { detail: 'Paiement Stripe en cours de traitement.' } },
    });
    mockGetPublicBooking.mockResolvedValue({
      id: 'booking_1',
      client_id: null,
      client_name: 'Client Test',
      client_email: 'client@test.com',
      pickup_address: '10 avenue très longue, 93220 Gagny',
      dropoff_address: 'Aéroport Paris-Charles de Gaulle, Terminal 2, Roissypôle',
      pickup_date: '20/06/2026',
      pickup_time: '10:30',
      passenger_count: 1,
      estimated_price: 40,
      payment_status: 'pending',
      payment_method: 'cb',
      stripe_checkout_session_id: 'cs_test_1',
    });

    await act(async () => root.render(<BookingPaymentSuccess />));
    await act(async () => Promise.resolve());

    expect(mockGetPublicBooking).toHaveBeenCalledWith('booking_1');
    expect(container.textContent).toContain('Paiement Stripe en cours de traitement.');
    expect(container.textContent).toContain('Payer 40.00 € en ligne');
    expect(container.textContent).toContain('Vérifier le paiement Stripe');
    expect(container.textContent).toContain('Retour à l’accueil');
    expect(container.textContent).toContain('Nouvelle réservation');
  });
});

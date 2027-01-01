import { act } from 'react';
import { createRoot } from 'react-dom/client';
import axios from 'axios';
import AdminBookingsOverview from './AdminBookingsOverview';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

jest.mock('axios');
jest.mock('@/config', () => 'http://api.test', { virtual: true });
jest.mock('@/components/BookingOperations', () => ({
  AdminOperationReviews: () => null,
  ArriveButton: () => null,
  RouteChangeNotice: () => null,
  WaitingTimer: () => null,
}), { virtual: true });
jest.mock('@/components/ChargeDraftEditor', () => () => null, { virtual: true });

const booking = (index, overrides = {}) => ({
  id: `booking-${index}`,
  client_name: `Client ${index}`,
  client_email: `client${index}@example.com`,
  client_phone: '+33600000000',
  pickup_date: `${String(10 + index).padStart(2, '0')}/01/2030`,
  pickup_time: '10:00',
  pickup_address: '10 rue Exemple, 75008 Paris, France',
  dropoff_address: 'Aéroport, 95700 Roissy-en-France, France',
  vehicle_category_name: 'Berline',
  estimated_price: 50 + index,
  status: 'DRAFT',
  payment_status: 'pending',
  created_at: '2029-12-31T10:00:00Z',
  ...overrides,
});

describe('AdminBookingsOverview', () => {
  let container;
  let root;
  const button = (text) => Array.from(container.querySelectorAll('button')).find((element) => element.textContent.includes(text));
  const props = {
    onRefresh: jest.fn(),
    onEdit: jest.fn(),
    onCancel: jest.fn(),
    onCancellationDecision: jest.fn(),
    onSendQuote: jest.fn(),
    onValidateQuote: jest.fn(),
    onDownloadDocument: jest.fn(),
    onStatusChange: jest.fn(),
    onAssign: jest.fn(),
    onAssignSelf: jest.fn(),
    onPayment: jest.fn(),
    onDelete: jest.fn(),
  };

  beforeEach(() => {
    Object.values(props).forEach((callback) => callback.mockReset());
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    axios.get.mockReset();
    axios.get.mockImplementation(async (url) => ({
      data: url.includes('/status-history')
        ? [{ id: 'history-1', from_status: 'DRAFT', to_status: 'QUOTE_SENT', changed_at: '2030-01-01T10:00:00Z' }]
        : url.includes('/comments')
          ? [{ id: 'comment-1', comment: 'Commentaire privé', author_name: 'Admin' }]
          : {},
    }));
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  it('paginates the compact table with 15 bookings per page', async () => {
    const bookings = Array.from({ length: 16 }, (_, index) => booking(index));

    await act(async () => root.render(<AdminBookingsOverview bookings={bookings} {...props} />));

    expect(container.querySelectorAll('[data-testid^="booking-row-"]')).toHaveLength(15);
    expect(container.textContent).toContain('16 réservation(s) · page 1/2');
    await act(async () => button('Suivant').click());
    expect(container.querySelectorAll('[data-testid^="booking-row-"]')).toHaveLength(1);
    expect(container.textContent).toContain('page 2/2');
  });

  it('combines course, payment and text filters without loading new data', async () => {
    const bookings = [
      booking(1, { status: 'QUOTE_ACCEPTED', payment_status: 'pending' }),
      booking(2, { status: 'QUOTE_ACCEPTED', payment_status: 'paid', client_name: 'Client Soldé' }),
      booking(3, { status: 'ASSIGNED', payment_status: 'pending' }),
    ];

    await act(async () => root.render(<AdminBookingsOverview bookings={bookings} {...props} />));
    await act(async () => button('Confirmées').click());
    await act(async () => button('En attente de paiement').click());

    expect(container.textContent).toContain('Client 1');
    expect(container.textContent).not.toContain('Client 2');
    expect(container.textContent).not.toContain('Client 3');

    const search = container.querySelector('input[placeholder="Rechercher nom, email ou téléphone"]');
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(search, 'absent');
      search.dispatchEvent(new Event('input', { bubbles: true }));
    });
    expect(container.textContent).toContain('Aucune réservation ne correspond aux filtres');
  });

  it('shows real detail fields, hides zero values, and keeps comments closed', async () => {
    const cancelled = booking(1, {
      status: 'cancelled',
      payment_status: 'partially_paid',
      gclid: 'ads-click-123',
      adult_count: 1,
      child_count: 0,
      infant_count: 0,
      baby_seat_count: 0,
      booster_seat_count: 0,
      luggage_count: 0,
      paid_amount: 20,
      remaining_amount: 30,
    });
    await act(async () => root.render(<AdminBookingsOverview bookings={[cancelled]} {...props} />));
    await act(async () => button('Détail').click());
    await act(async () => Promise.resolve());

    expect(container.textContent).toContain('Google Ads');
    expect(container.textContent).toContain('Paiement à vérifier');
    expect(container.textContent).not.toContain('0 enfant');
    expect(container.textContent).not.toContain('0 siège');
    expect(container.textContent).toContain('Commentaires (1)');
    expect(container.textContent).not.toContain('Commentaire privé');
    await act(async () => button('Commentaires (1)').click());
    expect(container.textContent).toContain('Commentaire privé');
  });

  it('restores approval actions for pending cancellation requests', async () => {
    const pendingCancellation = booking(1, { status: 'cancellation_requested' });

    await act(async () => root.render(<AdminBookingsOverview bookings={[pendingCancellation]} {...props} />));
    await act(async () => button('Détail').click());
    await act(async () => button('Approuver annulation').click());
    expect(props.onCancellationDecision).toHaveBeenCalledWith(pendingCancellation, 'approve');
  });

  it('does not treat an invoice payment method as an issued invoice', async () => {
    const bookings = [
      booking(1, { status: 'ASSIGNED', payment_method: 'invoice', payment_status: 'pending' }),
      booking(2, { status: 'INVOICED', payment_method: 'invoice', payment_status: 'pending' }),
    ];

    await act(async () => root.render(<AdminBookingsOverview bookings={bookings} {...props} />));
    await act(async () => button('Facturées').click());

    expect(container.querySelector('[data-testid="booking-row-booking-1"]')).toBeNull();
    expect(container.querySelector('[data-testid="booking-row-booking-2"]')).not.toBeNull();
  });
});

import { act } from 'react';
import { createRoot } from 'react-dom/client';
import axios from 'axios';
import { fetchDrivingRoute } from '@/utils/bookingMap';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let mockEditMap;
let mockPickupReadOnly;

jest.mock('axios');
jest.mock('@/contexts/LanguageContext', () => ({
  useLanguage: () => ({ language: 'fr' }),
}), { virtual: true });
jest.mock('@/components/InteractiveMap', () => () => <div />);
jest.mock('@/components/ReservationLocationFields', () => (props) => {
  mockEditMap = props.map;
  mockPickupReadOnly = props.pickupReadOnly;
  return <div data-testid="edit-locations" />;
});
jest.mock('@/utils/bookingMap', () => ({
  ...jest.requireActual('../../utils/bookingMap'),
  fetchDrivingRoute: jest.fn(),
}));

jest.mock('react-router-dom', () => {
  const React = require('react');
  return {
    Link: ({ children, ...props }) => React.createElement('a', props, children),
    useParams: () => ({ lang: 'fr' }),
    useSearchParams: () => [new URLSearchParams()],
  };
}, { virtual: true });

jest.mock('@/config', () => 'http://api.test', { virtual: true });
jest.mock('@/components/BookingComments', () => () => null, { virtual: true });
jest.mock('@/components/ui/button', () => ({
  Button: ({ children, ...props }) => <button {...props}>{children}</button>,
}), { virtual: true });
jest.mock('@/components/ui/dialog', () => ({
  Dialog: ({ children }) => <div>{children}</div>,
  DialogContent: ({ children }) => <div>{children}</div>,
  DialogHeader: ({ children }) => <div>{children}</div>,
  DialogTitle: ({ children }) => <div>{children}</div>,
}), { virtual: true });
jest.mock('@/components/ui/input', () => ({
  Input: (props) => <input {...props} />,
}), { virtual: true });

const mockDownloadClientInvoicePdf = jest.fn();
jest.mock('@/utils/invoiceGenerator', () => ({
  downloadClientInvoicePdf: (...args) => mockDownloadClientInvoicePdf(...args),
}), { virtual: true });

const ClientBookings = require('./ClientBookings').default;

describe('ClientBookings invoice visibility', () => {
  let container;
  let root;

  const renderWithBookings = async (bookings) => {
    axios.get.mockResolvedValueOnce({ data: bookings });

    await act(async () => {
      root.render(<ClientBookings />);
    });

    await act(async () => {
      await Promise.resolve();
    });
  };

  beforeEach(() => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    axios.put.mockReset();
    fetchDrivingRoute.mockReset();
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    axios.get.mockReset();
    mockDownloadClientInvoicePdf.mockReset();
  });

  it('updates client addresses with coordinates and route metrics, blocking unvalidated changes', async () => {
    const pickup = { label: 'Paris', position: [48.85, 2.35] };
    const dropoff = { label: 'CDG', position: [49.01, 2.55] };
    fetchDrivingRoute.mockResolvedValue({ positions: [pickup.position, dropoff.position], distanceKm: 28.5, durationMinutes: 36 });
    axios.put.mockResolvedValue({ data: {} });
    axios.get.mockResolvedValue({ data: [] });
    await renderWithBookings([{
      id: 'booking-edit', status: 'DRAFT', pickup_address: 'Paris', dropoff_address: 'CDG',
      pickup_date: '10/11/2026', pickup_time: '10:30',
      pickup_lat: 48.85, pickup_lng: 2.35, dropoff_lat: 49.01, dropoff_lng: 2.55,
    }]);
    const button = (text) => Array.from(container.querySelectorAll('button')).find((entry) => entry.textContent.includes(text));
    await act(async () => button('Modifier').click());
    expect(mockEditMap.valid).toBe(true);
    await act(async () => button('Enregistrer les modifications').click());
    expect(axios.put).toHaveBeenCalledWith('http://api.test/api/bookings/booking-edit', expect.objectContaining({
      pickup_lat: 48.85, pickup_lng: 2.35, dropoff_lat: 49.01, dropoff_lng: 2.55,
      distance_km: 28.5, duration_minutes: 36,
    }), expect.any(Object));
    await act(async () => mockEditMap.changeAddress('pickup', 'Orly'));
    expect(mockEditMap.valid).toBe(false);
    expect(button('Enregistrer les modifications').disabled).toBe(true);
  });

  it('allows destination edits during the trip while locking pickup and schedule', async () => {
    fetchDrivingRoute.mockResolvedValue({ positions: [[48.85, 2.35], [49.01, 2.55]], distanceKm: 28.5, durationMinutes: 36 });
    await renderWithBookings([{
      id: 'ongoing', status: 'IN_PROGRESS', pickup_address: 'Paris', dropoff_address: 'CDG',
      pickup_date: '10/11/2026', pickup_time: '10:30',
      pickup_lat: 48.85, pickup_lng: 2.35, dropoff_lat: 49.01, dropoff_lng: 2.55,
    }]);
    await act(async () => [...container.querySelectorAll('button')].find((button) => button.textContent.includes('Modifier')).click());
    expect(mockPickupReadOnly).toBe(true);
    expect(mockEditMap.activeField).toBe('dropoff');
    expect([...container.querySelectorAll('input')].find((input) => input.value === '10:30').disabled).toBe(true);
    expect(container.textContent).toContain('Le tarif initial reste inchangé');
  });

  it('does not render the invoice download button before completion', async () => {
    await renderWithBookings([{
      id: 'booking-1',
      pickup_date: '21/07/2026',
      pickup_time: '10:30',
      pickup_address: 'Paris',
      dropoff_address: 'Lyon',
      status: 'QUOTE_ACCEPTED',
      payment_status: 'pending',
      driver_name: 'Chauffeur Test',
    }]);

    expect(container.textContent).not.toContain('Télécharger ma facture');
  });

  it('renders bookings in a compact desktop table and responsive mobile cards', async () => {
    await renderWithBookings([{
      id: 'booking-table',
      pickup_date: '21/07/2026',
      pickup_time: '10:30',
      pickup_address: 'Palaiseau, 91120, France',
      dropoff_address: 'Massy, 91300, France',
      status: 'ASSIGNED',
      payment_status: 'paid',
      estimated_price: 25,
      driver_name: 'Chauffeur Test',
    }]);

    expect(container.querySelector('table')).not.toBeNull();
    expect(Array.from(container.querySelectorAll('th')).map((cell) => cell.textContent))
      .toEqual(['Date et heure', 'Trajet', 'Chauffeur', 'Prix', 'Statut', 'Paiement', 'Actions']);
    expect(container.querySelector('tbody').textContent).toContain('Palaiseau → Massy');
    expect(container.querySelector('tbody').textContent).toContain('25.00 €');
    expect(container.querySelectorAll('article')).toHaveLength(1);
  });

  it('renders the invoice download button after completion and passes the booking status to the helper', async () => {
    await renderWithBookings([{
      id: 'booking-2',
      pickup_date: '21/07/2026',
      pickup_time: '10:30',
      pickup_address: 'Paris',
      dropoff_address: 'Lyon',
      status: 'COMPLETED',
      payment_status: 'paid',
      driver_name: 'Chauffeur Test',
    }]);

    expect(container.textContent).toContain('Télécharger ma facture');

    const invoiceButton = Array.from(container.querySelectorAll('button'))
      .find((button) => button.textContent.includes('Télécharger ma facture'));

    expect(invoiceButton).toBeTruthy();

    await act(async () => {
      invoiceButton.click();
    });

    expect(mockDownloadClientInvoicePdf).toHaveBeenCalledWith('http://api.test', 'booking-2', 'COMPLETED');
  });

  it('shows an "En attente de paiement" status badge for unpaid validated bookings', async () => {
    await renderWithBookings([{
      id: 'booking-3',
      pickup_date: '22/07/2026',
      pickup_time: '14:00',
      pickup_address: 'Paris',
      dropoff_address: 'Orly',
      status: 'ASSIGNED',
      payment_status: 'pending',
      driver_name: 'Chauffeur Test',
    }]);

    expect(container.textContent).toContain('En attente de paiement');
  });

  it('shows draft checkout bookings as awaiting payment and offers to finish the deposit', async () => {
    await renderWithBookings([{
      id: 'booking-pending',
      pickup_date: '23/07/2026',
      pickup_time: '08:30',
      pickup_address: 'Bordeaux',
      dropoff_address: 'Mérignac',
      status: 'DRAFT',
      payment_status: 'pending',
      payment_method: 'cash',
      estimated_price: 25.5,
      remaining_amount: 25.5,
      stripe_checkout_session_id: 'cs_pending',
    }]);

    expect(container.textContent).toContain('En attente de paiement');
    expect(container.textContent).toContain('Réservation créée — acompte à finaliser');
    expect(container.textContent).toContain('5.10 € à payer maintenant par carte');
    expect(container.textContent).toContain('20.40 € resteront à régler');
    expect(container.textContent).toContain('Finaliser mon paiement');
  });

  it('includes an initially pending draft in the payment-pending filter', async () => {
    await renderWithBookings([{
      id: 'booking-filtered',
      pickup_date: '24/07/2026',
      pickup_time: '09:30',
      pickup_address: 'Paris',
      dropoff_address: 'Orly',
      status: 'DRAFT',
      payment_status: 'pending',
      estimated_price: 50,
      stripe_checkout_session_id: 'cs_pending_2',
    }]);

    const filterButton = [...container.querySelectorAll('button')]
      .find((button) => button.textContent === 'Paiement en attente');
    await act(async () => filterButton.click());

    expect(container.textContent).toContain('Finaliser mon paiement');
  });
});

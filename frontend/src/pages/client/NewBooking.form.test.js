import { act } from 'react';
import { createRoot } from 'react-dom/client';
import axios from 'axios';
import { fetchDrivingRoute, reverseAddress } from '@/utils/bookingMap';
import { createCheckoutSession, saveBookingCheckoutDraft } from '@/utils/bookingCheckout';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let lastCalendarProps = null;
let mockMapProps;

jest.mock('axios');
jest.mock('@/config', () => 'http://api.test', { virtual: true });
jest.mock('date-fns', () => ({ format: () => '10/11/2026' }));
jest.mock('date-fns/locale', () => ({ fr: {} }), { virtual: true });
jest.mock('react-router-dom', () => ({
  useParams: () => ({ lang: 'fr' }),
  useLocation: () => ({ state: null }),
}), { virtual: true });
jest.mock('@/components/ui/button', () => ({
  Button: ({ children, ...props }) => <button {...props}>{children}</button>,
}), { virtual: true });
jest.mock('@/components/ui/input', () => ({
  Input: (props) => <input {...props} />,
}), { virtual: true });
jest.mock('@/components/ui/label', () => ({
  Label: ({ children, ...props }) => <label {...props}>{children}</label>,
}), { virtual: true });
jest.mock('@/components/ui/textarea', () => ({
  Textarea: (props) => <textarea {...props} />,
}), { virtual: true });
jest.mock('@/components/ui/popover', () => ({
  Popover: ({ children }) => <div>{children}</div>,
  PopoverTrigger: ({ children }) => <div>{children}</div>,
  PopoverContent: ({ children }) => <div>{children}</div>,
}), { virtual: true });
jest.mock('@/components/ui/select', () => {
  const React = require('react');
  const SelectContext = React.createContext(null);
  return {
    Select: ({ children, onValueChange }) => <SelectContext.Provider value={onValueChange}>{children}</SelectContext.Provider>,
    SelectTrigger: ({ children, ...props }) => <div {...props}>{children}</div>,
    SelectContent: ({ children }) => <div>{children}</div>,
    SelectItem: ({ children, value }) => {
      const onValueChange = React.useContext(SelectContext);
      return <button type="button" data-value={value} onClick={() => onValueChange?.(value)}>{children}</button>;
    },
    SelectValue: ({ placeholder }) => <span>{placeholder}</span>,
  };
}, { virtual: true });
jest.mock('@/components/ui/calendar', () => ({
  Calendar: (props) => {
    lastCalendarProps = props;
    return <div data-testid="calendar-component" />;
  },
}), { virtual: true });
jest.mock('@/components/VehicleFeatureBadges', () => () => <div />, { virtual: true });
jest.mock('@/components/InteractiveMap', () => (props) => { mockMapProps = props; return <div />; }, { virtual: true });
jest.mock('@/utils/bookingMap', () => ({
  ...jest.requireActual('../../utils/bookingMap'),
  fetchDrivingRoute: jest.fn(),
  reverseAddress: jest.fn(),
}));
jest.mock('@/utils/vehicleCategories', () => {
  const actual = jest.requireActual('../../utils/vehicleCategories');
  return actual;
}, { virtual: true });
jest.mock('@/utils/bookingCheckout', () => ({
  createCheckoutSession: jest.fn(),
  saveBookingCheckoutDraft: jest.fn(),
  readBookingCheckoutDraft: () => null,
}), { virtual: true });
jest.mock('@phosphor-icons/react', () => ({
  ArrowRight: () => null,
  Calendar: () => null,
  Car: () => null,
  CircleNotch: () => null,
  Clock: () => null,
  CurrencyEur: () => null,
  MapPin: () => null,
}), { virtual: true });

const NewBooking = require('./NewBooking').default;

describe('NewBooking form rendering', () => {
  let container;
  let root;

  beforeEach(() => {
    lastCalendarProps = null;
    fetchDrivingRoute.mockReset();
    reverseAddress.mockReset();
    createCheckoutSession.mockReset();
    saveBookingCheckoutDraft.mockClear();
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    axios.get.mockReset();
    axios.post.mockReset();
    axios.get.mockImplementation((url) => Promise.resolve(url.endsWith('/api/booking-terms') ? {
      data: { enabled: false, version: '2026-11-04', title: 'CGV', sections: [] },
    } : {
      data: [
        { id: 'berline-id', name: 'Berline', min_fare: 30, max_passengers: 4, max_luggage: 4, has_wifi: true },
        { id: 'luxe-id', name: 'Luxe', min_fare: 90, max_passengers: 4, max_luggage: 4, has_wifi: true },
      ],
    }));
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    jest.useRealTimers();
  });

  it('renders the four commercial vehicle labels and blocks past dates', async () => {
    await act(async () => {
      root.render(<NewBooking />);
    });

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain('Comfort Classique');
    expect(container.textContent).toContain('Prestige');
    expect(container.querySelector('[data-testid="passenger-count-select"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="baby-seat-count-select"]')).not.toBeNull();
    const fields = [
      container.querySelector('[data-testid="passenger-count-select"]'),
      container.querySelector('#client-passengers-children'),
      container.querySelector('#client-passengers-infants'),
      container.querySelector('[data-testid="baby-seat-count-select"]'),
      container.querySelector('#client-passengers-boosters'),
    ];
    fields.forEach((field) => expect(field).not.toBeNull());
    fields.slice(1).forEach((field, index) => {
      expect(fields[index].compareDocumentPosition(field) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });
    expect(lastCalendarProps?.disabled?.before).toBeInstanceOf(Date);
  });

  it('uses route distance for disposition and supports bank/cash payment modes', async () => {
    jest.useFakeTimers();
    const pickup = { label: 'Gagny, France', position: [48.87, 2.55] };
    const dropoff = { label: 'Paris, France', position: [48.85, 2.35] };
    fetchDrivingRoute.mockResolvedValue({ distanceKm: 28.5, durationMinutes: 36, positions: [pickup.position, dropoff.position] });
    reverseAddress.mockResolvedValueOnce(pickup).mockResolvedValueOnce(dropoff);
    axios.post.mockResolvedValue({ data: [{
      category_id: 'berline-id', category_name: 'Berline', final_price: 175,
      distance_km: 28.5, duration_minutes: 300, pricing_basis: 'hourly',
      disposition_hours: 5, rate_label: '35.00€/h × 5h · 28.5 km',
    }] });
    await act(async () => root.render(<NewBooking />));
    await act(async () => {
      lastCalendarProps.onSelect(new Date('2026-11-10'));
      const timePicker = container.querySelector('[data-testid="time-select"]');
      timePicker.querySelector('[data-value="10"]').click();
      timePicker.querySelector('[data-value="30"]').click();
      container.querySelector('[data-value="disposition"]').click();
      mockMapProps.onSelectPosition(pickup.position);
      mockMapProps.onSelectPosition(dropoff.position);
    });
    await act(async () => {
      jest.advanceTimersByTime(500);
      await Promise.resolve();
      await Promise.resolve();
    });
    const hours = container.querySelector('[data-testid="disposition-hours-input"]');
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(hours, '5');
      hours.dispatchEvent(new Event('input', { bubbles: true }));
      jest.advanceTimersByTime(500);
      await Promise.resolve();
    });
    const dispositionCall = axios.post.mock.calls.find(([url]) => url.includes('transfer_type=disposition'));
    expect(dispositionCall).toBeDefined();
    const query = new URL(dispositionCall[0]).searchParams;
    expect(query.get('transfer_type')).toBe('disposition');
    expect(query.get('disposition_hours')).toBe('5');

    await act(async () => {
      const virement = [...container.querySelectorAll('[data-value="virement"]')].at(-1);
      virement.click();
    });
    expect(container.textContent).toContain('20 % du montant');
    jest.useRealTimers();
  });

  it('uses map-selected addresses, distance and duration for client estimates and checkout', async () => {
    const get = axios.get.getMockImplementation();
    axios.get.mockImplementation((url, options) => url.endsWith('/api/booking-terms')
      ? Promise.resolve({ data: { enabled: true, version: '2026-11-04', title: 'CGV', sections: [] } })
      : get(url, options));
    jest.useFakeTimers();
    const pickup = { label: 'Paris 75001, France', position: [48.85, 2.35], postcode: '75001' };
    const dropoff = { label: 'CDG Terminal 2F, 95700', position: [49.01, 2.55], postcode: '95700' };
    reverseAddress.mockResolvedValueOnce(pickup).mockResolvedValueOnce(dropoff);
    fetchDrivingRoute.mockResolvedValue({ distanceKm: 28.5, durationMinutes: 36, positions: [pickup.position, dropoff.position] });
    axios.post.mockResolvedValue({ data: [{ category_id: 'berline-id', final_price: 75, price_per_km: 2.5 }] });
    createCheckoutSession.mockRejectedValue(new Error('Payment not started in test'));
    await act(async () => root.render(<NewBooking />));
    await act(async () => {
      lastCalendarProps.onSelect(new Date('2026-11-10'));
      const timePicker = container.querySelector('[data-testid="time-select"]');
      timePicker.querySelector('[data-value="10"]').click();
      timePicker.querySelector('[data-value="30"]').click();
      container.querySelector('[data-value="simple"]').click();
    });
    await act(async () => mockMapProps.onSelectPosition(pickup.position));
    await act(async () => mockMapProps.onSelectPosition(dropoff.position));
    await act(async () => { jest.advanceTimersByTime(500); await Promise.resolve(); });
    expect(container.querySelector('[data-testid="pickup-input"]').value).toBe(pickup.label);
    expect(container.querySelector('[data-testid="dropoff-input"]').value).toBe(dropoff.label);
    expect(container.querySelector('[data-testid="distance-input"]').value).toBe('28.5');
    expect(container.querySelector('[data-testid="duration-input"]').value).toBe('36');
    const query = new URL(axios.post.mock.calls.at(-1)[0]).searchParams;
    expect(query.get('distance_km')).toBe('28.5');
    expect(query.get('duration_minutes')).toBe('36');
    expect(query.get('pickup_postcode')).toBe('75001');
    expect(query.get('dropoff_postcode')).toBe('95700');
    await act(async () => container.querySelector('[data-testid="vehicle-berline-id"]').click());
    await act(async () => {
      container.querySelector('[data-testid="passenger-count-select"]').parentElement.querySelector('[data-value="3"]').click();
      container.querySelector('[data-testid="baby-seat-count-select"]').parentElement.querySelector('[data-value="1"]').click();
      for (const id of ['client-passengers-children', 'client-passengers-infants', 'client-passengers-boosters']) {
        const input = container.querySelector(`#${id}`);
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, '1');
        input.dispatchEvent(new Event('input', { bubbles: true }));
      }
    });
    await act(async () => container.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
    expect(createCheckoutSession).not.toHaveBeenCalled();
    expect(container.querySelector('[data-testid="booking-terms-acceptance"]').checked).toBe(false);
    await act(async () => container.querySelector('[data-testid="booking-terms-acceptance"]').click());
    await act(async () => container.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
    expect(createCheckoutSession).toHaveBeenCalledWith(expect.objectContaining({
      terms_accepted: true, terms_version: '2026-11-04',
      pickup_lat: 48.85, pickup_lng: 2.35, dropoff_lat: 49.01, dropoff_lng: 2.55,
      pickup_postcode: '75001', dropoff_postcode: '95700',
      pickup_address: pickup.label, dropoff_address: dropoff.label,
      distance_km: 28.5, duration_minutes: 36, estimated_price: 75,
      passenger_count: 3, adult_count: 1, child_count: 1, infant_count: 1,
      baby_seat_count: 1, booster_seat_count: 1,
    }));
    expect(saveBookingCheckoutDraft).toHaveBeenCalledWith(expect.objectContaining({
      mapAddresses: { pickup, dropoff }, durationMinutes: '36',
      passengerCount: '3', childCount: '1', infantCount: '1', boosterCount: '1', babySeatCount: '1',
    }));
    jest.useRealTimers();
  });

  it('blocks typed addresses that have not been selected or geocoded', async () => {
    await act(async () => root.render(<NewBooking />));
    await act(async () => {
      lastCalendarProps.onSelect(new Date('2026-11-10'));
      const timePicker = container.querySelector('[data-testid="time-select"]');
      timePicker.querySelector('[data-value="10"]').click();
      timePicker.querySelector('[data-value="30"]').click();
      container.querySelector('[data-value="simple"]').click();
      container.querySelector('[data-testid="vehicle-berline-id"]').click();
      for (const name of ['pickup', 'dropoff']) {
        const input = container.querySelector(`[data-testid="${name}-input"]`);
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'Paris');
        input.dispatchEvent(new Event('input', { bubbles: true }));
      }
    });
    await act(async () => container.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
    expect(createCheckoutSession).not.toHaveBeenCalled();
    expect(container.textContent).toContain('Choisissez et géocodez');
  });
});

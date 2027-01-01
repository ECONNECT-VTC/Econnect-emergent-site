import { act } from 'react';
import { createRoot } from 'react-dom/client';
import axios from 'axios';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

jest.mock('axios');
jest.mock('react-router-dom', () => {
  const React = require('react');
  return {
    Link: ({ children, ...props }) => React.createElement('a', props, children),
    useParams: () => ({ lang: 'fr' }),
  };
}, { virtual: true });
jest.mock('@/config', () => 'http://api.test', { virtual: true });
jest.mock('@/contexts/LanguageContext', () => ({
  useLanguage: () => ({ language: 'fr' }),
}), { virtual: true });
jest.mock('@/components/ui/button', () => ({
  Button: ({ children, ...props }) => <button {...props}>{children}</button>,
}), { virtual: true });
jest.mock('@/components/ui/input', () => ({
  Input: (props) => <input {...props} />,
}), { virtual: true });
jest.mock('@/components/ui/switch', () => ({
  Switch: ({ checked, onCheckedChange }) => (
    <button role="switch" aria-checked={checked} onClick={() => onCheckedChange(!checked)}>Disponibilité</button>
  ),
}), { virtual: true });
jest.mock('@/components/ui/dialog', () => ({
  Dialog: ({ children }) => <div>{children}</div>,
  DialogContent: ({ children }) => <div>{children}</div>,
  DialogHeader: ({ children }) => <div>{children}</div>,
  DialogTitle: ({ children }) => <div>{children}</div>,
}), { virtual: true });
jest.mock('@phosphor-icons/react', () => {
  const React = require('react');
  const Icon = () => React.createElement('span');
  return {
    CarSimple: Icon,
    CheckCircle: Icon,
    Clock: Icon,
    MapPin: Icon,
    Phone: Icon,
    Play: Icon,
    DownloadSimple: Icon,
  };
}, { virtual: true });

const DriverDashboard = require('./DriverDashboard').default;

describe('DriverDashboard booking table', () => {
  let container;
  let root;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    axios.get.mockResolvedValue({
      data: [{
        id: 'booking-1',
        status: 'ASSIGNED',
        pickup_date: '02/12/2026',
        pickup_time: '03:00',
        client_name: 'Client Test',
        client_phone: '+33612345678',
        pickup_address: 'Palaiseau, 91120, France',
        dropoff_address: 'Massy, 91300, France',
        distance_km: 8,
        estimated_price: 25,
      }],
    });
    axios.put.mockResolvedValue({ data: {} });
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
    axios.get.mockReset();
    axios.put.mockReset();
  });

  it('renders assigned bookings in the compact desktop table and mobile cards', async () => {
    await act(async () => root.render(<DriverDashboard />));
    await act(async () => Promise.resolve());

    expect(container.querySelector('table')).not.toBeNull();
    expect(Array.from(container.querySelectorAll('th')).map((cell) => cell.textContent))
      .toEqual(['Date et heure', 'Client', 'Trajet', 'Prix TTC course', 'Statut', 'Actions']);
    expect(container.querySelector('tbody').textContent).toContain('Palaiseau → Massy');
    expect(container.querySelector('tbody').textContent).toContain('25.00 €');
    expect(container.querySelectorAll('article')).toHaveLength(1);
    expect(container.querySelector('a[href="tel:+33612345678"]')).not.toBeNull();
    expect(container.textContent).toContain('Arrivé / En attente');
  });

  it('starts a trip from the table action', async () => {
    await act(async () => root.render(<DriverDashboard />));
    await act(async () => Promise.resolve());

    const startButton = Array.from(container.querySelectorAll('button'))
      .find((button) => button.textContent.includes('Démarrer la course'));

    await act(async () => startButton.click());

    expect(axios.put).toHaveBeenCalledWith(
      'http://api.test/api/driver/bookings/booking-1/status',
      { status: 'IN_PROGRESS' },
      { withCredentials: true },
    );
  });
});

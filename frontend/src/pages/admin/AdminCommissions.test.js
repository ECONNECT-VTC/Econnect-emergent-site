import { act } from 'react';
import { createRoot } from 'react-dom/client';
import axios from 'axios';
import AdminCommissions from './AdminCommissions';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
jest.mock('axios');
jest.mock('@/config', () => 'http://api.test', { virtual: true });

describe('admin alert delivery test', () => {
  let container;
  let root;

  beforeEach(async () => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    axios.get.mockResolvedValue({ data: {
      commission_rate: 0.1, tva_client_rate: 0.1, tva_commission_rate: 0.2,
      booking_alert_email: 'admin@example.com',
    } });
    axios.post.mockResolvedValue({ data: { sent: true, recipient: 'admin@example.com' } });
    await act(async () => root.render(<AdminCommissions />));
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  it('sends and reports an alert test to the configured recipient', async () => {
    const button = [...container.querySelectorAll('button')]
      .find((item) => item.textContent === 'Envoyer un email de test');
    await act(async () => button.click());
    expect(axios.post).toHaveBeenCalledWith(
      'http://api.test/api/admin/financial/alert-test',
      {},
      { withCredentials: true },
    );
    expect(container.textContent).toContain('Email de test accepté pour admin@example.com');
  });
});

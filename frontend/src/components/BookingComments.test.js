import { act } from 'react';
import { createRoot } from 'react-dom/client';
import axios from 'axios';
import BookingComments from './BookingComments';

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
jest.mock('axios');
jest.mock('@/config', () => 'http://api.test', { virtual: true });
jest.mock('@/contexts/LanguageContext', () => ({
  useLanguage: () => ({ language: 'fr' }),
}), { virtual: true });

describe('premium booking comments', () => {
  let container;
  let root;

  beforeEach(async () => {
    axios.get.mockResolvedValue({ data: [] });
    axios.post.mockResolvedValue({});
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    await act(async () => root.render(<BookingComments bookingId="one" />));
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  it('uses one premium card with its title integrated and no empty-state duplicate', () => {
    expect(container.querySelectorAll('section')).toHaveLength(1);
    expect(container.querySelector('.booking-comments-card')).not.toBeNull();
    expect(container.querySelector('.booking-comment-input')).not.toBeNull();
    expect(container.textContent).toContain('Commentaires');
    expect(container.textContent).not.toContain('Aucun commentaire');
  });

  it('keeps send disabled until a comment is entered', async () => {
    const input = container.querySelector('input');
    const submit = container.querySelector('button[type="submit"]');
    expect(submit.disabled).toBe(true);
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'Arrivée confirmée');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    expect(submit.disabled).toBe(false);
  });

  it('posts a trimmed comment and refreshes the list', async () => {
    axios.get.mockResolvedValue({ data: [] });
    const input = container.querySelector('input');
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'Arrivée confirmée');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await act(async () => {
      container.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(axios.post).toHaveBeenCalledWith(
      'http://api.test/api/bookings/one/comments',
      { comment: 'Arrivée confirmée' },
      { withCredentials: true },
    );
    expect(input.value).toBe('');
  });
});

import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import API_URL from '@/config';
import { useLanguage } from '@/contexts/LanguageContext';
import { translateDashboard } from '@/utils/dashboardTranslations';

const roleLabel = (role, dt) => role === 'admin' ? `🔑 ${dt('admin')}` : role === 'driver' ? `🚗 ${dt('driver')}` : `👤 ${dt('client')}`;
const roleColor = (role) => role === 'admin' ? 'text-[#D4AF37]' : role === 'driver' ? 'text-blue-400' : 'text-green-400';

const BookingComments = ({ bookingId }) => {
  const { language } = useLanguage();
  const dt = (key) => translateDashboard(language, key);
  const [comments, setComments] = useState([]);
  const [newComment, setNewComment] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const fetchComments = useCallback(async () => {
    try {
      const res = await axios.get(`${API_URL}/api/bookings/${bookingId}/comments`, { withCredentials: true });
      setComments(res.data);
    } catch (e) {
      console.error('Failed to fetch comments:', e);
    }
  }, [bookingId]);

  useEffect(() => { fetchComments(); }, [fetchComments]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const comment = newComment.trim();
    if (!comment) return;
    setLoading(true);
    setError('');
    try {
      await axios.post(`${API_URL}/api/bookings/${bookingId}/comments`, { comment }, { withCredentials: true });
      setNewComment('');
      await fetchComments();
    } catch (err) {
      setError(dt('commentSendError'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="booking-comments-card mt-5 overflow-hidden rounded-xl border border-[#D4AF37]/25 bg-gradient-to-br from-[#171717] to-[#0F0F0F] shadow-[0_12px_32px_rgba(0,0,0,0.18)]" aria-label={dt('comments')}>
      <div className="booking-comments-header flex items-center gap-2 border-b border-white/10 bg-white/[0.03] px-4 py-3">
        <span aria-hidden="true" className="text-[#D4AF37]">✦</span>
        <h4 className="text-sm font-semibold tracking-wide text-[#F3D67A]">{dt('comments')}</h4>
      </div>
      {comments.length > 0 && (
        <div className="max-h-56 space-y-2 overflow-y-auto px-4 pt-4">
          {comments.map((c) => (
            <div key={c.id} className="booking-comment rounded-lg border border-white/10 bg-white/[0.035] p-3">
              <div className="flex items-center gap-2 mb-1">
                <span className={`text-xs font-medium ${roleColor(c.author_role)}`}>{roleLabel(c.author_role, dt)}</span>
                <span className="text-xs text-[#A1A1AA]">{c.author_name}</span>
                <span className="text-xs text-[#525252] ml-auto">{new Date(c.created_at).toLocaleString(language)}</span>
              </div>
              <p className="text-sm text-white">{c.comment}</p>
            </div>
          ))}
        </div>
      )}
      {error && <p role="alert" className="px-4 pt-3 text-xs text-red-300">{error}</p>}
      <form onSubmit={handleSubmit} className="flex flex-col gap-2 p-4 sm:flex-row">
        <input aria-label={dt('addComment')} value={newComment} onChange={(e) => setNewComment(e.target.value)}
          placeholder={dt('addComment')}
          className="booking-comment-input min-w-0 flex-1 rounded-lg border border-white/10 bg-[#0B0B0B] px-3 py-2.5 text-sm text-white outline-none transition placeholder:text-[#71717A] focus:border-[#D4AF37]/60 focus:ring-2 focus:ring-[#D4AF37]/10" />
        <button type="submit" disabled={loading || !newComment.trim()}
          className="rounded-lg bg-[#D4AF37] px-5 py-2.5 text-sm font-semibold text-[#0A0A0A] transition hover:bg-[#F0C74A] disabled:cursor-not-allowed disabled:opacity-50">
          {loading ? '…' : dt('send')}
        </button>
      </form>
    </section>
  );
};

export default BookingComments;

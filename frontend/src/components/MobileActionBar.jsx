import { useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowRight, Phone, WhatsappLogo } from '@phosphor-icons/react';
import { CONTACT_PHONE, WHATSAPP_PHONE } from '@/config';
import { trackBookingClick, trackPhoneClick, trackWhatsAppClick } from '@/utils/googleAds';

const PUBLIC_BOOKING_SELECTORS = [
  '#devis-vtc',
  '#reserver',
  '[data-testid="booking-section"]',
  '[data-testid="booking-form"]',
  '[data-testid="new-booking-form"]',
];

const getPreferredLanguage = (pathname) => {
  const firstSegment = pathname.split('/').filter(Boolean)[0];
  return firstSegment && firstSegment.length === 2 ? firstSegment : 'fr';
};

const scrollToBooking = () => {
  const target = PUBLIC_BOOKING_SELECTORS
    .map((selector) => document.querySelector(selector))
    .find(Boolean);

  target?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  return Boolean(target);
};

const MobileActionBar = () => {
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    if (location.hash !== '#reserver') return;

    const frame = window.requestAnimationFrame(() => scrollToBooking());
    return () => window.cancelAnimationFrame(frame);
  }, [location.hash, location.pathname]);

  const handleBooking = () => {
    trackBookingClick('bottom_bar');
    if (scrollToBooking()) return;
    const lang = getPreferredLanguage(location.pathname);
    navigate(`/${lang}#reserver`);
  };

  return (
    <nav className="mobile-action-bar" aria-label="Actions rapides">
      <a href={`tel:${CONTACT_PHONE}`} onClick={() => trackPhoneClick('bottom_bar')} className="mobile-action mobile-action-phone">
        <Phone size={18} weight="fill" />
        <span>Appeler</span>
      </a>
      <a
        href={`https://wa.me/${WHATSAPP_PHONE}`}
        target="_blank"
        rel="noopener noreferrer"
        onClick={() => trackWhatsAppClick('bottom_bar')}
        className="mobile-action mobile-action-whatsapp"
      >
        <WhatsappLogo size={19} weight="fill" />
        <span>WhatsApp</span>
      </a>
      <button type="button" onClick={handleBooking} className="mobile-action mobile-action-booking">
        <span>Réserver</span>
        <ArrowRight size={17} weight="bold" />
      </button>
    </nav>
  );
};

export default MobileActionBar;

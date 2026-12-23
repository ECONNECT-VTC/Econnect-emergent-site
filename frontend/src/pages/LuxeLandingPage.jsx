import { useEffect, useState } from 'react';
import axios from 'axios';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  Check,
  Clock,
  CreditCard,
  MapPin,
  ShieldCheck,
  Star,
  WhatsappLogo,
} from '@phosphor-icons/react';
import AdsLandingPage from '@/pages/AdsLandingPage';
import LogoDisplay from '@/components/LogoDisplay';
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from '@/components/ui/accordion';
import { API_URL, CONTACT_PHONE, CONTACT_PHONE_DISPLAY, WHATSAPP_PHONE } from '@/config';
import getPublicAssetUrl from '@/lib/publicAsset';
import { trackPhoneClick, trackWhatsAppClick } from '@/utils/googleAds';

const fleetDefaults = [
  {
    backendName: 'Green',
    name: 'Comfort Premium',
    details: '3 passagers · 3 bagages',
    description: 'Mercedes Classe E, confort premium et finitions haut de gamme.',
    price: 'À partir de 203,20 €',
    image: '/photo/classe_c.png',
  },
  {
    backendName: 'Luxe',
    name: 'Prestige',
    details: '3 passagers · 3 bagages',
    description: 'Mercedes Classe S pour vos arrivées et rendez-vous importants.',
    price: 'À partir de 260 €',
    image: '/photo/classe_s.webp',
  },
  {
    backendName: 'Berline',
    name: 'Prestige SUV',
    details: '4 passagers · 4 bagages',
    description: 'Range Rover, une présence premium avec espace et confort.',
    price: 'À partir de 260 €',
    image: '/photo/Range_rover.png',
  },
  {
    backendName: 'Van',
    name: 'Van',
    details: '7 passagers · 8 bagages',
    description: 'Van VIP, groupe ou famille : un salon roulant spacieux.',
    price: 'À partir de 235 €',
    image: '/photo/classe_v.png',
  },
];

const services = [
  ['Aéroport VIP', 'CDG, Orly, Le Bourget. Pancarte nominative, suivi de vol et 60 minutes d’attente incluses.'],
  ['Business / Roadshow', 'Une mobilité discrète, ponctuelle et entièrement coordonnée autour de vos rendez-vous.'],
  ['Mariage', 'Voiture préparée, ruban et chauffeur en costume avec un déroulé dédié.'],
  ['Soirée / Shopping', 'Votre chauffeur vous dépose, reste disponible et vous ramène en toute sérénité.'],
];

const reviews = [
  ['Un service vraiment premium, du premier contact à l’arrivée. La Classe S Prestige était impeccable.', 'Karim B.', 'Déplacement business'],
  ['Accueil aéroport parfait malgré le retard du vol. Chauffeur discret et très ponctuel.', 'Sophie M.', 'Transfert CDG'],
  ['La Classe V a rendu notre soirée de famille simple et confortable. Je recommande.', 'Nicolas R.', 'Événement privé'],
];

const faqs = [
  ['Où m’attend le chauffeur ?', 'À l’aéroport, votre chauffeur vous attend avec une pancarte nominative après récupération des bagages. Pour les autres lieux, il se présente au point de rendez-vous convenu.'],
  ['Vol en retard ?', 'Communiquez votre numéro de vol. Nous suivons son évolution et ajustons l’arrivée ; 60 minutes d’attente aéroport sont incluses.'],
  ['Chauffeur anglophone ?', 'Oui, indiquez cette demande lors de la prise de contact. Nous confirmons la disponibilité avec votre réservation.'],
  ['Paiement sur facture ?', 'Oui. Sélectionnez « Paiement sur facture » pendant la réservation. Notre équipe pourra préparer la facture de l’entreprise.'],
  ['Réservation mariage ?', 'Utilisez « Devis sur mesure » pour coordonner un mariage ou une organisation événementielle.'],
];

const fallbackPrices = [
  { route: 'Paris ↔ CDG', price: '260 €', detail: 'Prestige / Prestige SUV · Van dès 235 €' },
  { route: 'Paris ↔ Orly', price: '189 €', detail: 'Prix fixe · attente aéroport incluse' },
  { route: 'Paris ↔ Disneyland', price: '219 €', detail: 'Prix fixe aller simple' },
];

const LuxeLandingPage = () => {
  const [prices, setPrices] = useState(fallbackPrices);
  const [fleet, setFleet] = useState(fleetDefaults);

  useEffect(() => {
    const controller = new AbortController();
    axios.get(`${API_URL}/api/landing-pages/luxe`, { signal: controller.signal })
      .then(({ data }) => {
        if (Array.isArray(data.price_cards) && data.price_cards.length === 3) {
          setPrices(data.price_cards);
        }
        if (Array.isArray(data.fleet_cards) && data.fleet_cards.length === 4) {
          const defaultsByKey = Object.fromEntries(
            fleetDefaults.map((card) => [card.backendName, card]),
          );
          setFleet(data.fleet_cards.map((card) => ({
            ...defaultsByKey[card.key],
            backendName: card.key,
            name: card.name,
            details: card.details,
            description: card.description,
            price: card.price,
          })));
        }
      })
      .catch((error) => {
        if (error?.name !== 'CanceledError' && error?.code !== 'ERR_CANCELED') {
          console.error('Unable to load luxe landing pricing:', error);
        }
      });
    return () => controller.abort();
  }, []);

  const whatsappUrl = (message = 'Bonjour, je souhaite un devis chauffeur privé luxe.') => (
    `https://wa.me/${WHATSAPP_PHONE}?text=${encodeURIComponent(message)}`
  );

  const scrollToBooking = (category = 'Green') => {
    window.dispatchEvent(new CustomEvent('econnect:luxe-category', { detail: { category } }));
    document.getElementById('reservation-luxe')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <main className="luxe-landing min-h-screen overflow-hidden bg-[#080808] text-white">
      <header className="absolute inset-x-0 top-0 z-20 border-b border-white/10 bg-black/20 backdrop-blur-md">
        <div className="app-shell flex min-h-20 items-center justify-between gap-4 py-3">
          <Link to="/fr" aria-label="Econnect VTC" className="rounded-lg bg-black/25 px-3 py-2">
            <LogoDisplay className="h-10 w-40" priority />
          </Link>
          <div className="flex items-center gap-2">
            <a href={`tel:${CONTACT_PHONE}`} onClick={() => trackPhoneClick('luxe_header')} className="hidden rounded-full border border-white/25 px-5 py-3 text-sm font-semibold sm:inline-flex">
              {CONTACT_PHONE_DISPLAY}
            </a>
            <a href={whatsappUrl()} onClick={() => trackWhatsAppClick('luxe_header')} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-2 rounded-full bg-[#25D366] px-4 py-3 text-sm font-semibold">
              <WhatsappLogo size={18} weight="fill" /> WhatsApp
            </a>
          </div>
        </div>
      </header>

      <section className="relative isolate min-h-[72vh] overflow-hidden border-b border-[#D4AF37]/25">
        <img
          src={getPublicAssetUrl('/photo/page_accueil.png')}
          alt="Chauffeur privé prestige à Paris de nuit"
          className="absolute inset-0 -z-20 h-full w-full object-cover object-center"
        />
        <div className="absolute inset-0 -z-10 bg-[linear-gradient(180deg,rgba(0,0,0,0.35),rgba(8,8,8,0.94)),radial-gradient(circle_at_70%_25%,transparent,rgba(0,0,0,0.6))]" />
        <div className="app-shell flex min-h-[72vh] max-w-5xl flex-col items-center justify-center pb-16 pt-32 text-center">
          <p className="text-xs font-medium uppercase tracking-[0.35em] text-[#D4AF37] sm:text-sm">Paris · Île-de-France · International</p>
          <h1 className="mt-5 max-w-4xl font-serif text-4xl leading-[1.02] sm:text-6xl lg:text-7xl">Chauffeur Privé Luxe à Paris</h1>
          <p className="mt-6 max-w-3xl text-base font-light leading-relaxed text-[#E5E0D8] sm:text-xl">
            Comfort Premium · Prestige · Prestige SUV · Van. Discrétion, ponctualité, confort absolu.
          </p>
          <div className="mt-8 flex w-full flex-col justify-center gap-3 sm:w-auto sm:flex-row">
            <button type="button" onClick={() => scrollToBooking('Green')} className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full bg-gradient-to-r from-[#D4AF37] to-[#F3D67A] px-8 font-semibold text-[#0A0A0A] transition hover:brightness-110">
              Réserver en Prestige <ArrowRight size={19} />
            </button>
            <a href={whatsappUrl()} onClick={() => trackWhatsAppClick('luxe_hero')} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-14 items-center justify-center rounded-full border border-white/35 px-8 font-semibold text-white backdrop-blur">
              Devis sur mesure
            </a>
          </div>
          <div className="mt-8 flex flex-wrap justify-center gap-x-6 gap-y-3 text-sm text-[#D5D0C8]">
            {['Prix fixe', '60 min d’attente aéroport incluse', 'Annulation gratuite 24h avant'].map((item) => (
              <span key={item} className="inline-flex items-center gap-2"><Check size={16} className="text-[#D4AF37]" /> {item}</span>
            ))}
          </div>
        </div>
      </section>

      <section id="reservation-luxe" className="scroll-mt-4 border-b border-[#D4AF37]/20 bg-[#0A0A0A] py-12 md:py-16">
        <div className="app-shell mb-8 max-w-3xl text-center">
          <p className="text-xs uppercase tracking-[0.3em] text-[#D4AF37]">Votre trajet, votre gamme</p>
          <h2 className="mt-3 text-3xl sm:text-5xl">Réservez en moins de deux minutes</h2>
          <p className="mt-4 text-[#B8B5AF]">Un seul formulaire, un prix confirmé avant tout paiement.</p>
        </div>
        <AdsLandingPage variant="luxe" embedded />
      </section>

      <section className="py-20 md:py-28">
        <div className="app-shell">
          <div className="max-w-2xl">
            <p className="text-xs uppercase tracking-[0.3em] text-[#D4AF37]">La flotte</p>
            <h2 className="mt-3 text-4xl sm:text-5xl">Quatre façons d’arriver</h2>
          </div>
          <div className="mt-12 grid gap-x-6 gap-y-12 md:grid-cols-2 lg:grid-cols-4">
            {fleet.map((vehicle) => (
              <article key={vehicle.name} className="group">
                <div className="aspect-[4/3] overflow-hidden bg-[#111]">
                  <img
                    src={getPublicAssetUrl(vehicle.image)}
                    alt={vehicle.name}
                    className="h-full w-full object-contain transition duration-500 group-hover:scale-[1.03]"
                    loading="lazy"
                  />
                </div>
                <div className="border-l border-[#D4AF37]/45 pl-5 pt-5">
                  <h3 className="text-2xl">{vehicle.name}</h3>
                  <p className="mt-2 text-sm text-[#D4AF37]">{vehicle.details}</p>
                  <p className="mt-4 min-h-16 text-sm font-light leading-relaxed text-[#B8B5AF]">{vehicle.description}</p>
                  <p className="mt-4 text-lg font-medium">{vehicle.price}</p>
                  <button type="button" onClick={() => scrollToBooking(vehicle.backendName)} className="mt-5 inline-flex items-center gap-2 text-sm font-semibold text-[#F3D67A]">
                    Réserver cette voiture <ArrowRight size={16} />
                  </button>
                </div>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="border-y border-[#D4AF37]/15 bg-[#0D0D0D] py-20">
        <div className="app-shell grid gap-12 lg:grid-cols-[0.9fr_1.1fr]">
          <div>
            <p className="text-xs uppercase tracking-[0.3em] text-[#D4AF37]">Services sur mesure</p>
            <h2 className="mt-4 text-4xl sm:text-5xl">Chaque déplacement mérite une attention particulière</h2>
            <p className="mt-6 max-w-xl text-[#B8B5AF]">Notre équipe coordonne vos horaires, vos bagages, vos vols et vos attentes avec un interlocuteur unique.</p>
          </div>
          <div className="grid gap-x-8 gap-y-9 sm:grid-cols-2">
            {services.map(([title, text]) => (
              <article key={title} className="border-t border-[#D4AF37]/35 pt-5">
                <h3 className="text-2xl">{title}</h3>
                <p className="mt-3 text-sm font-light leading-relaxed text-[#B8B5AF]">{text}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="py-20 md:py-28">
        <div className="app-shell grid gap-12 lg:grid-cols-2">
          <div>
            <p className="text-xs uppercase tracking-[0.3em] text-[#D4AF37]">L’expérience</p>
            <h2 className="mt-3 text-4xl">Le détail fait la différence</h2>
            <div className="mt-8 grid gap-4 text-[#D5D0C8] sm:grid-cols-2">
              {['Chauffeur en costume', 'Bouteille d’eau', 'Wi-Fi à bord', 'Chargeur', 'Suivi de vol', 'Discrétion totale'].map((item) => (
                <p key={item} className="flex items-center gap-3"><Check size={17} className="text-[#D4AF37]" /> {item}</p>
              ))}
            </div>
          </div>
          <div className="border-y border-[#D4AF37]/30 py-7">
            {prices.map((price) => (
              <div key={price.route} className="grid grid-cols-[1fr_auto] gap-5 border-b border-white/10 py-5 last:border-0">
                <div>
                  <p className="font-medium">{price.route}</p>
                  <p className="mt-1 text-xs text-[#8F8B84]">{price.detail}</p>
                </div>
                <strong className="text-xl text-[#F3D67A]">{price.price}</strong>
              </div>
            ))}
            <div className="grid grid-cols-[1fr_auto] gap-5 pt-5">
              <span>Mise à disposition</span>
              <strong className="text-[#F3D67A]">À partir de 120 €/h · Sur devis</strong>
            </div>
          </div>
        </div>
      </section>

      <section className="border-y border-[#D4AF37]/15 bg-[#0D0D0D] py-20">
        <div className="app-shell">
          <div className="max-w-xl">
            <p className="text-xs uppercase tracking-[0.3em] text-[#D4AF37]">Ils ont voyagé avec nous</p>
            <h2 className="mt-3 text-4xl">La confiance en mouvement</h2>
          </div>
          <div className="mt-12 grid gap-6 md:grid-cols-3">
            {reviews.map(([quote, name, service]) => (
              <blockquote key={name} className="border-t border-[#D4AF37]/35 pt-6">
                <div className="flex gap-1 text-[#D4AF37]" aria-label="5 étoiles">{[1, 2, 3, 4, 5].map((star) => <Star key={star} size={14} weight="fill" />)}</div>
                <p className="mt-5 font-serif text-xl leading-relaxed text-[#E7E2DA]">“{quote}”</p>
                <footer className="mt-5 text-sm"><strong>{name}</strong><span className="ml-2 text-[#8F8B84]">· {service}</span></footer>
              </blockquote>
            ))}
          </div>
        </div>
      </section>

      <section className="py-20">
        <div className="app-shell max-w-3xl">
          <p className="text-center text-xs uppercase tracking-[0.3em] text-[#D4AF37]">Questions fréquentes</p>
          <h2 className="mt-3 text-center text-4xl">Avant votre départ</h2>
          <Accordion type="single" collapsible className="mt-9 border-y border-[#D4AF37]/25">
            {faqs.map(([question, answer], index) => (
              <AccordionItem key={question} value={`luxe-${index}`} className="border-white/10">
                <AccordionTrigger className="py-5 text-left text-white hover:no-underline">{question}</AccordionTrigger>
                <AccordionContent className="pb-5 text-[#B8B5AF]">{answer}</AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>
        </div>
      </section>

      <section className="relative overflow-hidden border-t border-[#D4AF37]/25 bg-[#0C0B09] py-24 text-center">
        <div className="app-shell max-w-3xl">
          <p className="text-xs uppercase tracking-[0.3em] text-[#D4AF37]">Votre prochain trajet</p>
          <h2 className="mt-4 text-4xl sm:text-6xl">Votre chauffeur vous attend.</h2>
          <p className="mt-5 text-[#B8B5AF]">Réservez votre gamme, confirmez votre prix et choisissez votre moyen de paiement.</p>
          <div className="mt-9 flex flex-col justify-center gap-3 sm:flex-row">
            <button type="button" onClick={() => scrollToBooking()} className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full bg-gradient-to-r from-[#D4AF37] to-[#F3D67A] px-8 font-semibold text-[#0A0A0A]">
              Réserver <ArrowRight size={18} />
            </button>
            <a href={whatsappUrl()} onClick={() => trackWhatsAppClick('luxe_bottom')} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full border border-white/25 px-8 font-semibold">
              <WhatsappLogo size={19} /> WhatsApp
            </a>
          </div>
          <div className="mt-8 flex flex-wrap justify-center gap-5 text-xs uppercase tracking-widest text-[#8F8B84]">
            <span className="inline-flex items-center gap-2"><ShieldCheck size={16} /> Paiement sécurisé</span>
            <span className="inline-flex items-center gap-2"><Clock size={16} /> Disponible 24/7</span>
            <span className="inline-flex items-center gap-2"><CreditCard size={16} /> Carte · Espèces · TPE · Facture</span>
          </div>
        </div>
      </section>

      <footer className="border-t border-white/10 py-8 text-center text-sm text-[#8F8B84]">
        <div className="app-shell flex flex-col items-center justify-between gap-4 sm:flex-row">
          <p>Econnect VTC · Chauffeur privé luxe à Paris</p>
          <a href={`tel:${CONTACT_PHONE}`} onClick={() => trackPhoneClick('luxe_footer')} className="inline-flex items-center gap-2"><MapPin size={15} /> Paris & Île-de-France</a>
        </div>
      </footer>
    </main>
  );
};

export default LuxeLandingPage;

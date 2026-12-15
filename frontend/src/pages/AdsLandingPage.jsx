import { useEffect, useMemo, useState } from 'react';
import {
  AirplaneTilt,
  ArrowRight,
  CalendarBlank,
  Car,
  Check,
  Clock,
  CreditCard,
  MapPin,
  Phone,
  ShieldCheck,
  Star,
  Users,
  WhatsappLogo,
} from '@phosphor-icons/react';
import { Link } from 'react-router-dom';
import LogoDisplay from '@/components/LogoDisplay';
import getPublicAssetUrl from '@/lib/publicAsset';
import {
  CONTACT_PHONE,
  CONTACT_PHONE_DISPLAY,
  WHATSAPP_PHONE,
} from '@/config';
import { trackCallConversion, trackQuoteConversion } from '@/utils/googleAds';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion';

const pages = {
  paris: {
    path: '/vtc-paris',
    eyebrow: 'Chauffeur privé à Paris',
    title: 'VTC à Paris',
    highlightedTitle: 'Prix fixe & chauffeur en 10 min',
    description: 'Prix fixe annoncé avant de réserver. Pas de surprise, pas de compteur.',
    priceCards: [
      { route: 'Paris → Orly', price: '59 €', detail: 'Transfert avec prise en charge à Paris' },
      { route: 'Paris → CDG', price: '69 €', detail: 'Trajet direct, prix annoncé à l’avance' },
      { route: 'Paris intra-muros', price: 'dès 19 €', detail: 'Déplacement avec chauffeur professionnel' },
    ],
    seoTitle: 'VTC Paris : prix fixe et chauffeur privé | Econnect VTC',
    seoDescription: 'Réservez votre VTC à Paris avec un prix fixe annoncé à l’avance. Transferts Orly et CDG, paiement CB et chauffeur professionnel.',
  },
  airport: {
    path: '/vtc-aeroport-paris',
    eyebrow: 'Transfert aéroport Paris',
    title: 'VTC Aéroport CDG / Orly',
    highlightedTitle: 'Prix fixe dès 59 €',
    description: 'Votre chauffeur vous attend à la sortie avec pancarte. Suivi de vol inclus, 60 min d’attente offerte.',
    priceCards: [
      { route: 'Paris → Orly', price: '59 €', detail: 'Accueil et suivi de votre vol' },
      { route: 'Paris → CDG', price: '69 €', detail: 'Prise en charge à l’adresse de votre choix' },
      { route: 'Paris → Beauvais', price: '139 €', detail: 'Transfert longue distance à prix fixe' },
    ],
    seoTitle: 'VTC aéroport Paris : CDG, Orly, Beauvais | Econnect VTC',
    seoDescription: 'Transfert VTC aéroport depuis Paris vers Orly, CDG et Beauvais. Accueil avec pancarte, suivi de vol et prix fixe.',
  },
};

const proofItems = [
  { icon: Check, label: 'Prix fixe' },
  { icon: ShieldCheck, label: 'Chauffeur pro VTC' },
  { icon: CreditCard, label: 'Paiement CB' },
  { icon: Clock, label: 'Disponible 24/7' },
];

const reviews = [
  {
    quote: 'Chauffeur ponctuel, véhicule impeccable et prix annoncé avant la course. Très bonne expérience.',
    name: 'Marie D.',
    detail: 'Déplacement professionnel',
  },
  {
    quote: 'Transfert aéroport simple à organiser. Le chauffeur suivait mon vol et m’attendait à l’arrivée.',
    name: 'Thomas B.',
    detail: 'Transfert aéroport',
  },
  {
    quote: 'Réservation rapide et trajet confortable. Je reprendrai Econnect VTC pour mes prochains déplacements.',
    name: 'Sophie L.',
    detail: 'Trajet à Paris',
  },
];

const faqItems = [
  {
    question: 'Le prix est-il vraiment fixe ?',
    answer: 'Oui. Le prix est confirmé avant la réservation selon l’adresse, la date, la distance et le véhicule choisi. Aucune hausse liée aux embouteillages.',
  },
  {
    question: 'Que se passe-t-il si mon vol est en retard ?',
    answer: 'Communiquez-nous votre numéro de vol. Votre chauffeur adapte son arrivée au suivi du vol et 60 minutes d’attente sont offertes pour les prises en charge aéroport.',
  },
  {
    question: 'Comment payer ?',
    answer: 'Vous pouvez régler par carte bancaire lors de la réservation. Les informations de paiement sont transmises de manière sécurisée.',
  },
];

const updateMetadata = (config) => {
  const previousTitle = document.title;
  const previousMetadata = [];
  const metadataSelectors = [];

  const setMeta = (name, content) => {
    const attribute = name.startsWith('og:') ? 'property' : 'name';
    const selector = `meta[${attribute}="${name}"]`;
    let element = document.querySelector(selector);
    if (!element) {
      element = document.createElement('meta');
      element.setAttribute(attribute, name);
      document.head.appendChild(element);
    }
    if (!metadataSelectors.includes(selector)) {
      previousMetadata.push({ selector, content: element.getAttribute('content') });
      metadataSelectors.push(selector);
    }
    element.setAttribute('content', content);
  };

  document.title = config.seoTitle;
  setMeta('description', config.seoDescription);
  setMeta('og:title', config.seoTitle);
  setMeta('og:description', config.seoDescription);

  let canonical = document.querySelector('link[rel="canonical"]');
  const previousCanonical = canonical?.getAttribute('href') ?? null;
  const canonicalWasCreated = !canonical;
  if (!canonical) {
    canonical = document.createElement('link');
    canonical.setAttribute('rel', 'canonical');
    document.head.appendChild(canonical);
  }
  canonical.setAttribute('href', `${window.location.origin}${config.path}`);

  return () => {
    document.title = previousTitle;
    previousMetadata.forEach(({ selector, content }) => {
      const element = document.querySelector(selector);
      if (!element) return;
      if (content === null) element.remove();
      else element.setAttribute('content', content);
    });
    if (canonicalWasCreated) canonical.remove();
    else if (previousCanonical === null) canonical.removeAttribute('href');
    else canonical.setAttribute('href', previousCanonical);
  };
};

const AdsLandingPage = ({ variant = 'paris' }) => {
  const config = pages[variant] || pages.paris;
  const [form, setForm] = useState({
    pickup: '',
    dropoff: '',
    date: '',
    time: '',
    passengers: '1',
    name: '',
    phone: '',
  });

  useEffect(() => {
    return updateMetadata(config);
  }, [config]);

  const whatsappMessage = useMemo(() => (
    `Bonjour, je souhaite obtenir mon prix fixe Econnect VTC.\n`
    + `Départ : ${form.pickup}\n`
    + `Arrivée : ${form.dropoff}\n`
    + `Date : ${form.date}\n`
    + `Heure : ${form.time}\n`
    + `Passagers : ${form.passengers}\n`
    + `Nom : ${form.name}\n`
    + `Téléphone : ${form.phone}`
  ), [form]);

  const submitQuote = (event) => {
    event.preventDefault();
    trackQuoteConversion();
    window.open(
      `https://wa.me/${WHATSAPP_PHONE}?text=${encodeURIComponent(whatsappMessage)}`,
      '_blank',
      'noopener,noreferrer',
    );
  };

  const updateField = (event) => {
    setForm((current) => ({
      ...current,
      [event.target.name]: event.target.value,
    }));
  };

  const scrollToQuote = () => {
    document.getElementById('devis-vtc')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <main className="ads-landing min-h-screen overflow-x-hidden bg-[#080808] text-white">
      <header className="border-b border-white/10 bg-[#080808]/95">
        <div className="app-shell flex min-h-20 items-center justify-between gap-3 py-3 sm:min-h-24">
          <Link to="/fr" className="shrink-0 rounded-xl border border-[#D4AF37]/20 bg-[#111] px-3 py-2">
            <LogoDisplay className="h-9 w-32 sm:h-10 sm:w-40" priority />
          </Link>
          <div className="flex items-center gap-2">
            <a
              href={`tel:${CONTACT_PHONE}`}
              onClick={trackCallConversion}
              className="inline-flex min-h-11 items-center gap-2 rounded-full border border-white/15 px-3 text-sm font-semibold text-white transition hover:border-[#D4AF37] hover:text-[#F3D67A] sm:px-5"
              aria-label={`Appeler Econnect VTC au ${CONTACT_PHONE_DISPLAY}`}
            >
              <Phone size={18} weight="fill" className="text-[#D4AF37]" />
              <span className="hidden sm:inline">Appeler</span>
            </a>
            <a
              href={`https://wa.me/${WHATSAPP_PHONE}`}
              onClick={trackQuoteConversion}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-11 items-center gap-2 rounded-full bg-[#25D366] px-3 text-sm font-semibold text-white transition hover:bg-[#20bc5a] sm:px-5"
            >
              <WhatsappLogo size={19} weight="fill" />
              <span className="hidden sm:inline">WhatsApp</span>
            </a>
          </div>
        </div>
      </header>

      <section className="relative isolate overflow-hidden border-b border-white/5">
        <div className="absolute inset-0 -z-20 bg-[radial-gradient(circle_at_15%_20%,rgba(212,175,55,0.16),transparent_35%),linear-gradient(135deg,#080808_0%,#15120b_52%,#080808_100%)]" />
        <div
          className="absolute inset-y-0 right-0 -z-10 hidden w-1/2 bg-cover bg-center opacity-20 lg:block"
          style={{ backgroundImage: `url("${getPublicAssetUrl('/photo/transfert_aeroport.png')}")` }}
        />
        <div className="app-shell grid gap-10 py-12 md:py-16 lg:grid-cols-[minmax(0,1.05fr)_minmax(22rem,0.78fr)] lg:items-start lg:gap-12 lg:py-20">
          <div className="self-center lg:pb-10">
            <p className="mb-5 text-xs font-semibold uppercase tracking-[0.28em] text-[#D4AF37] sm:text-sm">{config.eyebrow}</p>
            <h1 className="max-w-3xl text-4xl font-bold leading-[1.02] tracking-tight sm:text-5xl lg:text-6xl">
              {config.title}
              <span className="gold-text mt-2 block">{config.highlightedTitle}</span>
            </h1>
            <p className="mt-6 max-w-2xl text-lg leading-relaxed text-[#CFCFCF] sm:text-xl">{config.description}</p>

            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <button
                type="button"
                onClick={scrollToQuote}
                className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full bg-gradient-to-r from-[#D4AF37] to-[#F3D67A] px-7 font-semibold text-[#0A0A0A] shadow-[0_16px_42px_rgba(212,175,55,0.24)] transition hover:brightness-110"
              >
                Réserver maintenant
                <ArrowRight size={20} weight="bold" />
              </button>
              <a
                href={`https://wa.me/${WHATSAPP_PHONE}`}
                onClick={trackQuoteConversion}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full border border-white/15 bg-white/5 px-7 font-semibold transition hover:border-[#25D366]/60 hover:bg-[#25D366]/10"
              >
                <WhatsappLogo size={21} weight="fill" className="text-[#25D366]" />
                Discuter sur WhatsApp
              </a>
            </div>

            <div className="mt-8 flex flex-wrap gap-x-5 gap-y-3 text-sm text-[#B8B8B8]">
              <span className="inline-flex items-center gap-2"><Check size={17} weight="bold" className="text-[#D4AF37]" /> Sans frais cachés</span>
              <span className="inline-flex items-center gap-2"><Check size={17} weight="bold" className="text-[#D4AF37]" /> Confirmation rapide</span>
            </div>
          </div>

          <form
            id="devis-vtc"
            onSubmit={submitQuote}
            className="scroll-mt-6 rounded-3xl border border-[#D4AF37]/25 bg-[#111]/95 p-5 shadow-[0_28px_80px_rgba(0,0,0,0.45)] sm:p-7"
          >
            <div className="mb-5">
              <p className="text-sm font-semibold uppercase tracking-[0.2em] text-[#D4AF37]">Votre trajet</p>
              <h2 className="mt-2 text-3xl font-semibold">Obtenez votre prix fixe</h2>
              <p className="mt-2 text-sm text-[#AFAFAF]">Réponse immédiate sur WhatsApp, sans engagement.</p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="sm:col-span-2">
                <span className="mb-2 flex items-center gap-2 text-sm text-[#CFCFCF]"><MapPin size={16} className="text-[#D4AF37]" /> Départ</span>
                <input required name="pickup" value={form.pickup} onChange={updateField} autoComplete="street-address" placeholder="Adresse de départ" className="ads-input" />
              </label>
              <label className="sm:col-span-2">
                <span className="mb-2 flex items-center gap-2 text-sm text-[#CFCFCF]"><MapPin size={16} className="text-[#D4AF37]" /> Arrivée</span>
                <input required name="dropoff" value={form.dropoff} onChange={updateField} placeholder="Aéroport ou destination" className="ads-input" />
              </label>
              <label>
                <span className="mb-2 flex items-center gap-2 text-sm text-[#CFCFCF]"><CalendarBlank size={16} className="text-[#D4AF37]" /> Date</span>
                <input required type="date" name="date" value={form.date} onChange={updateField} min={new Date().toISOString().slice(0, 10)} className="ads-input" />
              </label>
              <label>
                <span className="mb-2 flex items-center gap-2 text-sm text-[#CFCFCF]"><Clock size={16} className="text-[#D4AF37]" /> Heure</span>
                <input required type="time" name="time" value={form.time} onChange={updateField} className="ads-input" />
              </label>
              <label>
                <span className="mb-2 flex items-center gap-2 text-sm text-[#CFCFCF]"><Users size={16} className="text-[#D4AF37]" /> Passagers</span>
                <select name="passengers" value={form.passengers} onChange={updateField} className="ads-input">
                  {[1, 2, 3, 4, 5, 6, 7].map((count) => <option key={count} value={count}>{count}</option>)}
                </select>
              </label>
              <label>
                <span className="mb-2 block text-sm text-[#CFCFCF]">Nom</span>
                <input required name="name" value={form.name} onChange={updateField} autoComplete="name" placeholder="Votre nom" className="ads-input" />
              </label>
              <label className="sm:col-span-2">
                <span className="mb-2 block text-sm text-[#CFCFCF]">Téléphone</span>
                <input required type="tel" name="phone" value={form.phone} onChange={updateField} autoComplete="tel" inputMode="tel" placeholder="06 00 00 00 00" className="ads-input" />
              </label>
            </div>
            <button type="submit" className="mt-5 inline-flex min-h-14 w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#D4AF37] to-[#F3D67A] px-5 font-bold text-[#080808] transition hover:brightness-110">
              Voir mon prix fixe
              <ArrowRight size={20} weight="bold" />
            </button>
            <p className="mt-3 text-center text-xs text-[#8F8F8F]">En continuant, vous ouvrez WhatsApp pour finaliser votre demande.</p>
          </form>
        </div>
      </section>

      <section className="border-b border-white/5 bg-[#111]">
        <div className="app-shell grid grid-cols-2 divide-x divide-y divide-white/10 sm:grid-cols-4 sm:divide-y-0">
          {proofItems.map(({ icon: Icon, label }) => (
            <div key={label} className="flex items-center justify-center gap-2 px-3 py-6 text-center text-sm font-medium sm:text-base">
              <Icon size={20} weight="fill" className="shrink-0 text-[#D4AF37]" />
              {label}
            </div>
          ))}
        </div>
      </section>

      <section className="bg-[#0B0B0B] py-16 md:py-24">
        <div className="app-shell">
          <div className="mx-auto max-w-2xl text-center">
            <p className="text-sm uppercase tracking-[0.25em] text-[#D4AF37]">Tarifs annoncés</p>
            <h2 className="mt-3 text-3xl font-bold sm:text-4xl md:text-5xl">Des prix clairs avant de réserver</h2>
            <p className="mt-4 text-[#AFAFAF]">Votre prix définitif est confirmé selon les adresses exactes et le véhicule choisi.</p>
          </div>
          <div className="mt-10 grid gap-5 md:grid-cols-3">
            {config.priceCards.map((card, index) => (
              <article key={card.route} className={`relative rounded-2xl border p-6 ${index === 1 ? 'border-[#D4AF37]/60 bg-[#18150d]' : 'border-white/10 bg-[#121212]'}`}>
                {index === 1 && <span className="absolute right-4 top-4 rounded-full bg-[#D4AF37] px-3 py-1 text-[0.65rem] font-bold uppercase tracking-wider text-black">Très demandé</span>}
                <div className="flex h-11 w-11 items-center justify-center rounded-full bg-[#D4AF37]/10">
                  {variant === 'airport' ? <AirplaneTilt size={24} className="text-[#D4AF37]" /> : <Car size={24} className="text-[#D4AF37]" />}
                </div>
                <h3 className="mt-6 text-2xl font-semibold">{card.route}</h3>
                <p className="mt-2 text-3xl font-bold text-[#F3D67A]">{card.price}</p>
                <p className="mt-4 min-h-12 text-sm leading-relaxed text-[#AFAFAF]">{card.detail}</p>
                <button type="button" onClick={scrollToQuote} className="mt-6 inline-flex items-center gap-2 text-sm font-semibold text-[#D4AF37]">
                  Demander ce trajet <ArrowRight size={16} />
                </button>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="border-y border-white/5 bg-[#111] py-16 md:py-20">
        <div className="app-shell">
          <div className="mx-auto max-w-2xl text-center">
            <p className="text-sm uppercase tracking-[0.25em] text-[#D4AF37]">Simple et rapide</p>
            <h2 className="mt-3 text-3xl font-bold sm:text-4xl">Comment ça marche ?</h2>
          </div>
          <div className="mt-10 grid gap-5 md:grid-cols-3">
            {[
              ['1', 'Réservez en 30 s', 'Indiquez votre trajet, la date et vos coordonnées.'],
              ['2', 'Recevez confirmation + prix fixe', 'Nous validons rapidement votre prix et votre prise en charge.'],
              ['3', 'Votre chauffeur arrive', 'Un chauffeur professionnel se présente avec un véhicule propre.'],
            ].map(([number, title, text]) => (
              <article key={number} className="rounded-2xl border border-white/10 bg-[#151515] p-6">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-[#D4AF37] font-bold text-black">{number}</span>
                <h3 className="mt-5 text-xl font-semibold">{title}</h3>
                <p className="mt-3 text-sm leading-relaxed text-[#AFAFAF]">{text}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="bg-[#0B0B0B] py-16 md:py-24">
        <div className="app-shell">
          <div className="mx-auto max-w-2xl text-center">
            <p className="text-sm uppercase tracking-[0.25em] text-[#D4AF37]">Avis clients</p>
            <h2 className="mt-3 text-3xl font-bold sm:text-4xl">Ils ont choisi Econnect VTC</h2>
          </div>
          <div className="mt-10 grid gap-5 md:grid-cols-3">
            {reviews.map((review) => (
              <article key={review.name} className="rounded-2xl border border-white/10 bg-[#141414] p-6">
                <div className="flex gap-1 text-[#D4AF37]" aria-label="5 étoiles">
                  {[1, 2, 3, 4, 5].map((star) => <Star key={star} size={17} weight="fill" />)}
                </div>
                <p className="mt-5 leading-relaxed text-[#E5E5E5]">“{review.quote}”</p>
                <p className="mt-5 font-semibold">{review.name}</p>
                <p className="mt-1 text-sm text-[#8F8F8F]">{review.detail}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="border-y border-white/5 bg-[#111] py-16 md:py-20">
        <div className="app-shell max-w-3xl">
          <div className="text-center">
            <p className="text-sm uppercase tracking-[0.25em] text-[#D4AF37]">Questions fréquentes</p>
            <h2 className="mt-3 text-3xl font-bold sm:text-4xl">Tout savoir avant de réserver</h2>
          </div>
          <Accordion type="single" collapsible className="mt-8 rounded-2xl border border-white/10 bg-[#151515] px-5 sm:px-7">
            {faqItems.map((item, index) => (
              <AccordionItem key={item.question} value={`item-${index}`} className="border-white/10 last:border-0">
                <AccordionTrigger className="py-5 text-base text-white hover:no-underline sm:text-lg">{item.question}</AccordionTrigger>
                <AccordionContent className="pb-5 text-sm leading-relaxed text-[#B8B8B8] sm:text-base">{item.answer}</AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>
        </div>
      </section>

      <footer className="bg-[#080808] py-8">
        <div className="app-shell flex flex-col items-center justify-between gap-4 text-center text-sm text-[#929292] sm:flex-row sm:text-left">
          <p>© Econnect VTC — Service chauffeur privé à Paris</p>
          <div className="flex flex-wrap justify-center gap-5">
            <Link to="/fr/mentions-legales" className="transition hover:text-[#D4AF37]">Mentions légales</Link>
            <a href={`tel:${CONTACT_PHONE}`} onClick={trackCallConversion} className="transition hover:text-[#D4AF37]">{CONTACT_PHONE_DISPLAY}</a>
          </div>
        </div>
      </footer>

      <div className="fixed inset-x-0 bottom-0 z-50 border-t border-white/10 bg-[#080808]/95 p-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))] backdrop-blur-xl sm:hidden">
        <button type="button" onClick={scrollToQuote} className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#D4AF37] to-[#F3D67A] font-bold text-black">
          Réserver mon VTC <ArrowRight size={19} weight="bold" />
        </button>
      </div>
    </main>
  );
};

export default AdsLandingPage;

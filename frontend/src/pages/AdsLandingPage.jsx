import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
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
  Receipt,
  ShieldCheck,
  Star,
  Timer,
  Users,
  WhatsappLogo,
} from '@phosphor-icons/react';
import { Link, useNavigate } from 'react-router-dom';
import LogoDisplay from '@/components/LogoDisplay';
import getPublicAssetUrl from '@/lib/publicAsset';
import AddressAutocomplete from '@/components/AddressAutocomplete';
import BookingTermsAcceptance from '@/components/BookingTermsAcceptance';
import { BookingDatePicker, BookingTimePicker } from '@/components/BookingDateTimePicker';
import useBookingRoute from '@/hooks/useBookingRoute';
import useBookingTerms from '@/hooks/useBookingTerms';
import { bookingCoordinates, getAddressTransportKind, isAddress } from '@/utils/bookingMap';
import { nextParisQuarterHour } from '@/utils/bookingSchedule';
import { getVehicleCategoryPresentation } from '@/utils/vehicleCategories';
import { createPublicBookingCheckout } from '@/utils/bookingCheckout';
import {
  API_URL,
  CONTACT_PHONE,
  CONTACT_PHONE_DISPLAY,
  WHATSAPP_PHONE,
} from '@/config';
import {
  trackBookingClick,
  trackBookingConversion,
  trackDateSelected,
  trackDropoffSelected,
  trackFormStart,
  trackPhoneClick,
  trackPaymentStarted,
  trackPickupSelected,
  trackPriceShown,
  trackQuoteError,
  trackWhatsAppClick,
} from '@/utils/googleAds';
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
    highlightedTitle: 'Prix fixe garanti',
    description: 'Chauffeur privé à Paris, réservation en ligne sans compte. Calculez votre prix avant de réserver.',
    priceCards: [],
    seoTitle: 'VTC Paris : prix fixe et chauffeur privé | Econnect VTC',
    seoDescription: 'Réservez votre VTC à Paris avec un prix fixe annoncé à l’avance. Transferts Orly et CDG, paiement CB et chauffeur professionnel.',
  },
  airport: {
    path: '/vtc-aeroport-paris',
    eyebrow: 'Transfert aéroport Paris',
    title: 'Transfert aéroport Paris',
    highlightedTitle: 'Prix fixe dès 45 €',
    description: 'CDG 70 €, Orly 45 €, Beauvais 150 €. Pancarte, suivi de vol et 60 minutes d’attente offertes.',
    priceCards: [],
    seoTitle: 'VTC aéroport Paris : CDG, Orly, Beauvais | Econnect VTC',
    seoDescription: 'Transfert VTC aéroport depuis Paris vers Orly, CDG et Beauvais. Accueil avec pancarte, suivi de vol et prix fixe.',
  },
  disneyland: {
    path: '/vtc-disneyland-paris',
    eyebrow: 'Transfert Disney',
    title: 'Transfert Disneyland Paris',
    highlightedTitle: 'Prix fixe dès 70 €',
    description: 'Paris, CDG ou Orly ↔ Disneyland : 70 € en berline, 110 € en Van 7 places, dans les deux sens.',
    priceCards: [],
    seoTitle: 'Transfert Disneyland Paris : prix fixe 70 € | Econnect VTC',
    seoDescription: 'Transfert VTC Disneyland Paris vers Paris, CDG ou Orly. Prix fixe de 70 € en berline et 110 € en Van 7 places.',
  },
  luxe: {
    path: '/chauffeur-prive-luxe',
    eyebrow: 'Service chauffeur privé luxe',
    title: 'Chauffeur privé luxe à Paris',
    highlightedTitle: 'L’excellence du trajet sur mesure',
    description: 'Comfort Premium, Prestige, Prestige SUV et Van. Discrétion, ponctualité et confort absolu.',
    priceCards: [],
    seoTitle: 'Chauffeur Privé Luxe Paris | Comfort, Prestige et Van - Econnect VTC',
    seoDescription: 'Chauffeur privé luxe à Paris avec les gammes Comfort Premium, Prestige, Prestige SUV et Van. Transfert aéroport VIP, business, mariage et mise à disposition.',
  },
};

const LUXE_CATEGORY_NAMES = ['Green', 'Luxe', 'Berline', 'Van'];
const LUXE_CATEGORY_LABELS = {
  Green: 'Comfort Premium',
  Luxe: 'Prestige',
  Berline: 'Prestige SUV',
  Van: 'Van',
};
const LUXE_CATEGORY_IMAGES = {
  Green: '/photo/classe_c.png',
  Luxe: '/photo/classe_s.webp',
  Berline: '/photo/Range_rover.png',
  Van: '/photo/classe_v.png',
};
const LUXE_CATEGORY_CAPACITY = {
  Green: 3,
  Luxe: 3,
  Berline: 4,
  Van: 7,
};
const LUXE_CATEGORY_LUGGAGE_CAPACITY = {
  Berline: 4,
  Green: 3,
  Luxe: 3,
  Van: 8,
};

const estimateCapacity = (estimate) => {
  return getVehicleCategoryPresentation(estimate?.category_name)?.passengers || 1;
};

const estimateLuggageCapacity = (estimate) => {
  return getVehicleCategoryPresentation(estimate?.category_name)?.luggage || 0;
};

const PAYMENT_OPTIONS = [
  {
    value: 'cash',
    label: 'Espèces',
    description: 'Acompte de 20 % puis solde au chauffeur',
  },
  {
    value: 'tpe',
    label: 'TPE au chauffeur',
    description: 'Acompte de 20 % puis solde par terminal',
  },
  {
    value: 'cb',
    label: 'Carte bancaire',
    description: 'Paiement intégral en ligne',
  },
  {
    value: 'invoice',
    label: 'Sur facture',
    description: 'Paiement différé sans acompte',
  },
];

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
    answer: 'Vous pouvez régler par carte bancaire lors de la réservation ou choisir le paiement en espèces au chauffeur. Aucun compte client n’est obligatoire.',
  },
];

const isAirportAddress = (address) => getAddressTransportKind(address) === 'airport';
const isStationAddress = (address) => getAddressTransportKind(address) === 'station';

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

const AdsLandingPage = ({ variant = 'paris', embedded = false }) => {
  const navigate = useNavigate();
  const [config, setConfig] = useState(pages[variant] || pages.paris);
  const [form, setForm] = useState({
    pickup: '',
    dropoff: '',
    date: '',
    time: '',
    passengers: '1',
    name: '',
    phone: '',
    email: '',
    paymentMethod: 'cb',
    flightNumber: '',
    trainNumber: '',
    luggageCount: '0',
  });
  const [routeSummary, setRouteSummary] = useState(null);
  const [estimates, setEstimates] = useState([]);
  const [selectedCategory, setSelectedCategory] = useState('');
  const [preferredLuxeCategory, setPreferredLuxeCategory] = useState('Green');
  const [bookingMode, setBookingMode] = useState('trajet');
  const [immediateTrip, setImmediateTrip] = useState(false);
  const [dispositionHours, setDispositionHours] = useState('');
  const [quoteLoading, setQuoteLoading] = useState(false);
  const [bookingLoading, setBookingLoading] = useState(false);
  const [error, setError] = useState('');
  const [confirmation, setConfirmation] = useState(null);
  const submitQuoteRef = useRef(null);
  const consent = useBookingTerms();
  const isParisBooking = variant === 'paris' && !embedded;
  const isDisposition = isParisBooking && bookingMode === 'mise_a_disposition';
  const analyticsMode = isDisposition ? 'mise_a_disposition' : immediateTrip ? 'immediat' : 'trajet';

  useEffect(() => {
    if (variant !== 'luxe') return undefined;
    const selectCategory = (event) => {
      const nextCategory = event?.detail?.category;
      if (LUXE_CATEGORY_NAMES.includes(nextCategory)) {
        setPreferredLuxeCategory(nextCategory);
        setConfirmation(null);
        setError('');
        document.getElementById('devis-vtc')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    };
    window.addEventListener('econnect:luxe-category', selectCategory);
    return () => window.removeEventListener('econnect:luxe-category', selectCategory);
  }, [variant]);

  useEffect(() => {
    const fallback = pages[variant] || pages.paris;
    setConfig(fallback);
    const controller = new AbortController();

    axios.get(`${API_URL}/api/landing-pages/${variant}`, { signal: controller.signal })
      .then(({ data }) => {
        setConfig({
          ...fallback,
          highlightedTitle: data.highlighted_title,
          description: data.description,
          seoTitle: data.seo_title,
          seoDescription: data.seo_description,
          priceCards: data.price_cards,
        });
      })
      .catch((error) => {
        if (error?.name !== 'CanceledError' && error?.code !== 'ERR_CANCELED') {
          console.error('Unable to load landing page pricing:', error);
        }
      });

    return () => controller.abort();
  }, [variant]);

  const setPickup = useCallback((pickup) => {
    setForm((current) => ({ ...current, pickup }));
  }, []);
  const setDropoff = useCallback((dropoff) => {
    setForm((current) => ({ ...current, dropoff }));
  }, []);
  const onRouteChange = useCallback((route) => {
    setRouteSummary(route);
    setEstimates([]);
    setSelectedCategory('');
    setConfirmation(null);
    setError('');
  }, []);
  const bookingRoute = useBookingRoute({
    pickup: form.pickup,
    dropoff: isDisposition ? '' : form.dropoff,
    setPickup,
    setDropoff,
    onRouteChange,
  });

  useEffect(() => {
    if (bookingRoute.error) trackQuoteError('route_unavailable');
  }, [bookingRoute.error]);

  useEffect(() => {
    return updateMetadata(config);
  }, [config]);

  const whatsappMessage = useMemo(() => (
    `Bonjour, je souhaite obtenir mon prix fixe Econnect VTC.\n`
    + `Départ : ${form.pickup}\n`
    + (isDisposition ? `Durée : ${dispositionHours} h\n` : `Arrivée : ${form.dropoff}\n`)
    + `Date : ${form.date}\n`
    + `Heure : ${form.time}\n`
    + `Passagers : ${form.passengers}\n`
    + `Nom : ${form.name}\n`
    + `Téléphone : ${form.phone}\n`
    + `Email : ${form.email}`
  ), [dispositionHours, form, isDisposition]);

  const selectedEstimate = estimates.find((estimate) => estimate.category_id === selectedCategory) || null;
  const displayedEstimates = variant === 'luxe' && selectedEstimate
    ? [selectedEstimate]
    : estimates;

  useEffect(() => {
    if (variant !== 'luxe' || !estimates.length) return;
    const preferredEstimate = estimates.find((estimate) => (
      getVehicleCategoryPresentation(estimate.category_name)?.backendName === preferredLuxeCategory
      && Number(form.passengers) <= estimateCapacity(estimate)
      && Number(form.luggageCount) <= estimateLuggageCapacity(estimate)
    ));
    const fallbackEstimate = estimates.find((estimate) => (
      Number(form.passengers) <= estimateCapacity(estimate)
      && Number(form.luggageCount) <= estimateLuggageCapacity(estimate)
    ));
    setSelectedCategory(
      preferredEstimate?.category_id
      || (variant !== 'luxe' ? fallbackEstimate?.category_id : '')
      || ''
    );
  }, [estimates, form.luggageCount, form.passengers, preferredLuxeCategory, variant]);

  useEffect(() => {
    if (!selectedEstimate) return;
    trackPriceShown({
      pickup: form.pickup,
      dropoff: isDisposition ? form.pickup : form.dropoff,
      transferType: isDisposition ? 'disposition' : 'simple',
      vehicle: selectedEstimate.category_name,
      price: selectedEstimate.final_price,
      mode: isParisBooking ? analyticsMode : undefined,
    });
  }, [analyticsMode, form.dropoff, form.pickup, isDisposition, isParisBooking, selectedEstimate]);

  const quoteError = (err, fallback) => err?.response?.data?.detail
    || err?.message
    || fallback;

  const submitQuote = async (event, { scrollToResult = true } = {}) => {
    event?.preventDefault();
    setError('');
    setConfirmation(null);
    const pickupAddress = bookingRoute.addresses.pickup;
    const pickupReady = isAddress(pickupAddress) && pickupAddress.label === form.pickup;
    if (isDisposition && (!pickupReady || !(Number(dispositionHours) > 0))) {
      trackQuoteError('addresses_required');
      setError('Choisissez l’adresse de départ et indiquez la durée de mise à disposition.');
      return;
    }
    if (!isDisposition && (!bookingRoute.geocoded || !routeSummary)) {
      trackQuoteError('addresses_required');
      setError('Choisissez les adresses proposées et attendez le calcul du trajet.');
      return;
    }
    const coordinates = bookingCoordinates(
      isDisposition
        ? { pickup: pickupAddress, dropoff: pickupAddress }
        : bookingRoute.addresses
    );
    const params = new URLSearchParams({
      transfer_type: isDisposition ? 'disposition' : 'simple',
      distance_km: isDisposition ? '0' : String(routeSummary.distanceKm),
      duration_minutes: isDisposition ? String(Number(dispositionHours) * 60) : String(routeSummary.durationMinutes),
      pickup_address: form.pickup,
      dropoff_address: isDisposition ? form.pickup : form.dropoff,
      pickup_lat: String(coordinates.pickup_lat),
      pickup_lng: String(coordinates.pickup_lng),
      dropoff_lat: String(coordinates.dropoff_lat),
      dropoff_lng: String(coordinates.dropoff_lng),
      landing_page: variant,
    });
    if (isDisposition) params.set('disposition_hours', String(dispositionHours));
    if (coordinates.pickup_postcode) params.set('pickup_postcode', coordinates.pickup_postcode);
    if (coordinates.dropoff_postcode) params.set('dropoff_postcode', coordinates.dropoff_postcode);
    setQuoteLoading(true);
    try {
      const { data } = await axios.post(`${API_URL}/api/estimate-price?${params.toString()}`, {}, {
        withCredentials: true,
      });
      const allowedCategories = variant === 'luxe'
        ? LUXE_CATEGORY_NAMES
        : isDisposition
          ? ['Berline', 'Green', 'Luxe', 'Van']
          : ['Berline', 'Van'];
      const available = (Array.isArray(data) ? data : [])
        .filter((estimate) => (
          allowedCategories.includes(
            getVehicleCategoryPresentation(estimate.category_name)?.backendName
          )
          && Number.isFinite(estimate.final_price)
        ))
        .sort((left, right) => (
          allowedCategories.indexOf(getVehicleCategoryPresentation(left.category_name)?.backendName)
          - allowedCategories.indexOf(getVehicleCategoryPresentation(right.category_name)?.backendName)
        ));
      if (!available.length) {
        trackQuoteError('no_rate');
        throw new Error('Aucun tarif public n’est disponible pour ce trajet.');
      }
      setEstimates(available);
      const preferredBackendName = variant === 'luxe'
        ? preferredLuxeCategory
        : Number(form.passengers) > 4 ? 'Van' : 'Berline';
      const passengerCount = Number(form.passengers);
      const eligible = available.filter((estimate) => (
        passengerCount <= estimateCapacity(estimate)
        && Number(form.luggageCount) <= estimateLuggageCapacity(estimate)
      ));
      const preferred = eligible.find((estimate) => (
        getVehicleCategoryPresentation(estimate.category_name)?.backendName === preferredBackendName
      ));
      if (variant === 'luxe' && !preferred) {
        throw new Error(`La gamme ${LUXE_CATEGORY_LABELS[preferredBackendName]} ne permet pas ${passengerCount} passager${passengerCount > 1 ? 's' : ''} et ${form.luggageCount} valise${Number(form.luggageCount) > 1 ? 's' : ''}.`);
      }
      setSelectedCategory((preferred || eligible[0])?.category_id || '');
      if (scrollToResult) {
        document.getElementById('prix-vtc')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    } catch (err) {
      trackQuoteError('pricing_unavailable');
      setError(quoteError(err, 'Impossible de calculer le prix pour ce trajet.'));
    } finally {
      setQuoteLoading(false);
    }
  };
  submitQuoteRef.current = submitQuote;

  useEffect(() => {
    if (
      variant !== 'luxe'
      || !bookingRoute.geocoded
      || !routeSummary
      || bookingRoute.loading
      || !preferredLuxeCategory
    ) {
      return undefined;
    }

    const timer = window.setTimeout(() => {
      submitQuoteRef.current?.(null, { scrollToResult: false });
    }, 350);
    return () => window.clearTimeout(timer);
  }, [
    bookingRoute.geocoded,
    bookingRoute.loading,
    form.luggageCount,
    form.passengers,
    preferredLuxeCategory,
    routeSummary,
    variant,
  ]);

  const updateField = (event) => {
    const { name, value } = event.target;
    const nextDate = name === 'date' ? value : form.date;
    const nextTime = name === 'time' ? value : form.time;
    if (nextDate && nextTime) trackDateSelected();

    if (name === 'passengers') {
      setEstimates([]);
      setSelectedCategory('');
      setConfirmation(null);
    }
    setForm((current) => ({
      ...current,
      [name]: value,
    }));
  };

  const updateBookingMode = (mode) => {
    setBookingMode(mode);
    if (mode === 'mise_a_disposition') setImmediateTrip(false);
    setEstimates([]);
    setSelectedCategory('');
    setConfirmation(null);
    setError('');
  };

  const updateImmediateTrip = (enabled) => {
    setImmediateTrip(enabled);
    setEstimates([]);
    setSelectedCategory('');
    setConfirmation(null);
    if (enabled) {
      const current = nextParisQuarterHour();
      setForm((value) => ({ ...value, ...current }));
    }
  };

  const updateLuxeCategory = (category) => {
    setPreferredLuxeCategory(category);
    setSelectedCategory('');
    setConfirmation(null);
    setError('');
  };

  const updatePaymentMethod = (paymentMethod) => {
    setForm((current) => ({
      ...current,
      paymentMethod,
    }));
  };

  const bookOnline = async () => {
    trackBookingClick('quote', isParisBooking ? analyticsMode : undefined);
    setError('');
    setConfirmation(null);
    const consentError = consent.validate(consent.payload);
    if (consentError) {
      setError(consentError);
      return;
    }
    const pickupAddress = bookingRoute.addresses.pickup;
    const pickupReady = isAddress(pickupAddress) && pickupAddress.label === form.pickup;
    if (!selectedEstimate || (!isDisposition && (!routeSummary || !bookingRoute.geocoded)) || (isDisposition && !pickupReady)) {
      setError('Calculez le prix et sélectionnez votre véhicule avant de réserver.');
      return;
    }
    if (Number(form.passengers) > estimateCapacity(selectedEstimate)) {
      setError('Cette gamme ne peut pas accueillir le nombre de passagers indiqué.');
      return;
    }
    if (Number(form.luggageCount) > estimateLuggageCapacity(selectedEstimate)) {
      setError('Cette gamme ne peut pas accueillir le nombre de valises indiqué.');
      return;
    }
    const bookingSchedule = immediateTrip ? nextParisQuarterHour() : {
      date: form.date,
      time: form.time,
    };
    if (!form.name.trim() || !form.phone.trim() || !form.email.trim() || !bookingSchedule.date || !bookingSchedule.time) {
      setError('Renseignez votre nom, téléphone, email, date et heure.');
      return;
    }

    if (immediateTrip) {
      setForm((value) => ({ ...value, ...bookingSchedule }));
    }
    const [year, month, day] = bookingSchedule.date.split('-');
    const payload = {
      ...bookingCoordinates(
        isDisposition
          ? { pickup: pickupAddress, dropoff: pickupAddress }
          : bookingRoute.addresses
      ),
      ...consent.payload,
      client_name: form.name.trim(),
      client_email: form.email.trim(),
      client_phone: form.phone.trim(),
      pickup_address: form.pickup,
      dropoff_address: isDisposition ? form.pickup : form.dropoff,
      pickup_date: `${day}/${month}/${year}`,
      pickup_time: bookingSchedule.time,
      transfer_type: isDisposition ? 'disposition' : 'simple',
      vehicle_category_id: selectedEstimate.category_id,
      passenger_count: Number(form.passengers),
      adult_count: Number(form.passengers),
      child_count: 0,
      infant_count: 0,
      baby_seat_count: 0,
      booster_seat_count: 0,
      luggage_count: Number(form.luggageCount),
      flight_number: form.flightNumber.trim() || null,
      train_number: form.trainNumber.trim() || null,
      distance_km: isDisposition ? null : routeSummary.distanceKm,
      duration_minutes: isDisposition ? null : routeSummary.durationMinutes,
      disposition_hours: isDisposition ? Number(dispositionHours) : null,
      estimated_price: selectedEstimate.final_price,
      payment_method: form.paymentMethod,
      success_path: '/fr/booking/confirmation',
      cancel_path: config.path,
      landing_page: variant,
      landing_page_path: window.location.pathname,
      booking_request_type: isDisposition
        ? 'mise_a_disposition'
        : immediateTrip ? 'immediat' : 'trajet',
      utm_source: new URLSearchParams(window.location.search).get('utm_source'),
      utm_campaign: new URLSearchParams(window.location.search).get('utm_campaign'),
      gclid: new URLSearchParams(window.location.search).get('gclid'),
    };

    setBookingLoading(true);
    try {
      const { data } = await axios.post(`${API_URL}/api/public/bookings`, payload, {
        withCredentials: true,
      });
      setConfirmation(data.booking);
      trackBookingConversion(data.booking_id);
      if (['cb', 'cash', 'tpe'].includes(form.paymentMethod)) {
        trackPaymentStarted(data.booking_id);
        const checkout = await createPublicBookingCheckout(data.booking_id);
        if (!checkout?.checkout_url) throw new Error('Stripe n’a pas retourné de lien de paiement.');
        window.location.assign(checkout.checkout_url);
        return;
      }
      navigate(`/fr/booking/confirmation?booking_id=${encodeURIComponent(data.booking_id)}`);
    } catch (err) {
      consent.refreshAfterError(err);
      setError(quoteError(err, 'Impossible d’enregistrer la réservation. Réessayez ou contactez-nous.'));
    } finally {
      setBookingLoading(false);
    }
  };

  const scrollToQuote = () => {
    trackBookingClick('hero', isParisBooking ? analyticsMode : undefined);
    document.getElementById('devis-vtc')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  const Root = embedded ? 'div' : 'main';

  return (
    <Root className={`ads-landing ${embedded ? 'ads-landing-embedded' : 'min-h-screen'} overflow-x-hidden bg-[#080808] text-white`}>
      <header className="ads-landing-header border-b border-white/10 bg-[#080808]/95">
        <div className="app-shell flex min-h-20 items-center justify-between gap-3 py-3 sm:min-h-24">
          <Link to="/fr" className="shrink-0 rounded-xl border border-[#D4AF37]/20 bg-[#111] px-3 py-2">
            <LogoDisplay className="h-9 w-32 sm:h-10 sm:w-40" priority />
          </Link>
          <div className="flex items-center gap-2">
            <a
              href={`tel:${CONTACT_PHONE}`}
              onClick={() => trackPhoneClick('header')}
              className="inline-flex min-h-11 items-center gap-2 rounded-full border border-white/15 px-3 text-sm font-semibold text-white transition hover:border-[#D4AF37] hover:text-[#F3D67A] sm:px-5"
              aria-label={`Appeler Econnect VTC au ${CONTACT_PHONE_DISPLAY}`}
            >
              <Phone size={18} weight="fill" className="text-[#D4AF37]" />
              <span className="hidden sm:inline">Appeler</span>
            </a>
            <a
              href={`https://wa.me/${WHATSAPP_PHONE}`}
              onClick={() => trackWhatsAppClick('header')}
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

      <section className="ads-landing-quote-section relative isolate overflow-hidden border-b border-white/5">
        <div className="absolute inset-0 -z-20 bg-[radial-gradient(circle_at_15%_20%,rgba(212,175,55,0.16),transparent_35%),linear-gradient(135deg,#080808_0%,#15120b_52%,#080808_100%)]" />
        <div
          className="absolute inset-y-0 right-0 -z-10 hidden w-1/2 bg-cover bg-center opacity-20 lg:block"
          style={{ backgroundImage: `url("${getPublicAssetUrl('/photo/transfert_aeroport.png')}")` }}
        />
        <div className="ads-landing-booking-grid app-shell grid gap-10 py-12 md:py-16 lg:grid-cols-[minmax(0,1.05fr)_minmax(22rem,0.78fr)] lg:items-start lg:gap-12 lg:py-20">
          <div className="ads-landing-hero-copy self-start lg:pb-10">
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
                onClick={() => trackWhatsAppClick('hero')}
                target="_blank"
                rel="noopener noreferrer"
                className="hidden min-h-14 items-center justify-center gap-2 rounded-full border border-white/15 bg-white/5 px-7 font-semibold transition hover:border-[#25D366]/60 hover:bg-[#25D366]/10 min-[769px]:inline-flex"
              >
                <WhatsappLogo size={21} weight="fill" className="text-[#25D366]" />
                Discuter sur WhatsApp
              </a>
            </div>

            <div className="mt-8 flex flex-wrap gap-x-5 gap-y-3 text-sm text-[#B8B8B8]">
              <span className="inline-flex items-center gap-2"><Check size={17} weight="bold" className="text-[#D4AF37]" /> Sans frais cachés</span>
              <span className="inline-flex items-center gap-2"><Check size={17} weight="bold" className="text-[#D4AF37]" /> Confirmation rapide</span>
            </div>
            {isParisBooking && (
              <div className="mt-8 flex items-center gap-4 sm:gap-6">
                <div className="min-w-0 rounded-2xl border border-l-[3px] border-white/10 border-l-[#D4AF37] bg-white/[0.04] px-5 py-3 text-sm leading-6 text-[#CFCFCF] backdrop-blur-sm">
                  <p className="text-[#F5E5A9]">Réservation chauffeur privé VTC Paris et Île-de-France</p>
                  <p>Votre chauffeur VTC en immédiat · Mise à disposition</p>
                </div>
                <button
                  type="button"
                  onClick={scrollToQuote}
                  className="hidden shrink-0 items-center gap-2 rounded-full border border-[#D4AF37]/30 bg-[#D4AF37]/10 px-4 py-3 text-[#F3D67A] transition hover:border-[#D4AF37] hover:bg-[#D4AF37]/20 lg:inline-flex"
                  aria-label="Aller au formulaire de réservation"
                >
                  <span className="text-xs font-semibold uppercase tracking-[0.16em]">Réserver</span>
                  <ArrowRight size={30} weight="bold" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>

          <form
            id="devis-vtc"
            onSubmit={submitQuote}
            onPointerDownCapture={() => trackFormStart(isParisBooking ? analyticsMode : undefined)}
            onFocusCapture={() => trackFormStart(isParisBooking ? analyticsMode : undefined)}
            className="scroll-mt-6 rounded-3xl border border-[#D4AF37]/25 bg-[#111]/95 p-4 shadow-[0_28px_80px_rgba(0,0,0,0.45)] sm:p-5"
          >
            <div className="mb-3">
              <p className="text-sm font-semibold uppercase tracking-[0.2em] text-[#D4AF37]">Votre trajet</p>
              <h2 className="mt-1 text-2xl font-semibold">Obtenez votre prix fixe</h2>
              <p className="mt-1 text-sm text-[#AFAFAF]">Calcul immédiat sur cette page, sans engagement.</p>
            </div>
            {isParisBooking && (
              <div className="mb-3 grid grid-cols-2 rounded-xl border border-white/10 bg-black/30 p-1" role="tablist" aria-label="Mode de réservation">
                <button
                  type="button"
                  role="tab"
                  aria-selected={bookingMode === 'trajet'}
                  onClick={() => updateBookingMode('trajet')}
                  className={`min-h-10 rounded-lg px-2 text-sm font-semibold transition sm:text-base ${
                    bookingMode === 'trajet'
                      ? 'bg-[#D4AF37] text-[#080808] shadow-sm'
                      : 'text-[#CFCFCF] hover:text-white'
                  }`}
                >
                  Trajet
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={bookingMode === 'mise_a_disposition'}
                  onClick={() => updateBookingMode('mise_a_disposition')}
                  className={`min-h-10 rounded-lg px-2 text-sm font-semibold transition sm:text-base ${
                    bookingMode === 'mise_a_disposition'
                      ? 'bg-[#D4AF37] text-[#080808] shadow-sm'
                      : 'text-[#CFCFCF] hover:text-white'
                  }`}
                >
                  Mise à disposition
                </button>
              </div>
            )}
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <span className="mb-1 flex items-center gap-2 text-sm text-[#CFCFCF]"><MapPin size={16} className="text-[#D4AF37]" /> Départ</span>
                <AddressAutocomplete
                  required
                  id="landing-pickup"
                  value={form.pickup}
                  onChange={(value) => bookingRoute.changeAddress('pickup', value)}
                  onSelect={(address) => {
                    bookingRoute.selectAddress('pickup', address);
                    trackPickupSelected();
                  }}
                  onFocus={() => bookingRoute.setActiveField('pickup')}
                  onSearchError={() => trackQuoteError('address_search_unavailable')}
                  selectedAddress={bookingRoute.addresses.pickup}
                  placeholder="Adresse de départ"
                  className="ads-input"
                />
              </div>
              {isDisposition ? (
                <label className="sm:col-span-2">
                  <span className="mb-1 flex items-center gap-2 text-sm text-[#CFCFCF]"><Timer size={16} className="text-[#D4AF37]" /> Durée</span>
                  <input
                    required
                    type="number"
                    min="1"
                    step="0.5"
                    inputMode="decimal"
                    value={dispositionHours}
                    onChange={(event) => {
                      setDispositionHours(event.target.value);
                      setEstimates([]);
                      setSelectedCategory('');
                      setConfirmation(null);
                    }}
                    placeholder="Nombre d’heures, ex. 4"
                    className="ads-input"
                  />
                </label>
              ) : (
                <div className="sm:col-span-2">
                  <span className="mb-1 flex items-center gap-2 text-sm text-[#CFCFCF]"><MapPin size={16} className="text-[#D4AF37]" /> Arrivée</span>
                  <AddressAutocomplete
                    required
                    id="landing-dropoff"
                    value={form.dropoff}
                    onChange={(value) => bookingRoute.changeAddress('dropoff', value)}
                    onSelect={(address) => {
                      bookingRoute.selectAddress('dropoff', address);
                      trackDropoffSelected();
                    }}
                    onFocus={() => bookingRoute.setActiveField('dropoff')}
                    onSearchError={() => trackQuoteError('address_search_unavailable')}
                    selectedAddress={bookingRoute.addresses.dropoff}
                    placeholder="Aéroport ou destination"
                    className="ads-input"
                  />
                </div>
              )}
              <label>
                <span className="mb-1 flex items-center gap-2 text-sm text-[#CFCFCF]"><CalendarBlank size={16} className="text-[#D4AF37]" /> Date</span>
                <BookingDatePicker
                  value={form.date ? new Date(`${form.date}T12:00:00`) : null}
                  onChange={(date) => {
                    const year = date.getFullYear();
                    const month = String(date.getMonth() + 1).padStart(2, '0');
                    const day = String(date.getDate()).padStart(2, '0');
                    updateField({ target: { name: 'date', value: `${year}-${month}-${day}` } });
                  }}
                  className="ads-picker"
                  disabled={isParisBooking && immediateTrip}
                />
              </label>
              <label>
                <span className="mb-1 flex items-center gap-2 text-sm text-[#CFCFCF]"><Clock size={16} className="text-[#D4AF37]" /> Heure</span>
                <BookingTimePicker
                  value={form.time}
                  onChange={(time) => updateField({ target: { name: 'time', value: time } })}
                  className="ads-time-picker"
                  disabled={isParisBooking && immediateTrip}
                />
              </label>
              {isParisBooking && !isDisposition && (
                <button
                  type="button"
                  role="switch"
                  aria-checked={immediateTrip}
                  onClick={() => updateImmediateTrip(!immediateTrip)}
                  className="flex min-h-12 items-center justify-between gap-4 rounded-xl border border-white/10 bg-black/20 px-3 text-left sm:col-span-2"
                >
                  <span>
                    <span className="block font-semibold text-white">Trajet immédiat ?</span>
                    <span className="mt-0.5 block text-xs text-[#AFAFAF]">
                      {immediateTrip ? 'Départ fixé au prochain quart d’heure' : 'Choisir la date et l’heure'}
                    </span>
                  </span>
                  <span className={`relative h-7 w-12 shrink-0 rounded-full transition ${immediateTrip ? 'bg-[#D4AF37]' : 'bg-white/20'}`}>
                    <span className={`absolute top-1 h-5 w-5 rounded-full bg-white shadow transition ${immediateTrip ? 'left-6' : 'left-1'}`} />
                  </span>
                </button>
              )}
              <label>
                <span className="mb-1 flex items-center gap-2 text-sm text-[#CFCFCF]"><Users size={16} className="text-[#D4AF37]" /> Passagers</span>
                <select name="passengers" value={form.passengers} onChange={updateField} className="ads-input">
                  {[1, 2, 3, 4, 5, 6, 7].map((count) => <option key={count} value={count}>{count}</option>)}
                </select>
              </label>
              {(isAirportAddress(bookingRoute.addresses.pickup) || (!isDisposition && isAirportAddress(bookingRoute.addresses.dropoff))) && (
                <label>
                  <span className="mb-1 block text-sm text-[#CFCFCF]">Numéro de vol</span>
                  <input name="flightNumber" value={form.flightNumber} onChange={updateField} placeholder="Ex : AF1234 (optionnel)" className="ads-input" />
                </label>
              )}
              {(isStationAddress(bookingRoute.addresses.pickup) || (!isDisposition && isStationAddress(bookingRoute.addresses.dropoff))) && (
                <label>
                  <span className="mb-1 block text-sm text-[#CFCFCF]">Numéro de train</span>
                  <input name="trainNumber" value={form.trainNumber} onChange={updateField} placeholder="Ex : TGV 6612 (optionnel)" className="ads-input" />
                </label>
              )}
              <label>
                <span className="mb-1 block text-sm text-[#CFCFCF]">Nombre de valises</span>
                <input type="number" min="0" max="20" name="luggageCount" value={form.luggageCount} onChange={updateField} className="ads-input" />
              </label>
              {variant === 'luxe' && (
                <fieldset className="sm:col-span-2">
                  <span className="mb-2 flex items-center gap-2 text-sm text-[#CFCFCF]">
                    <Car size={16} className="text-[#D4AF37]" /> Gamme *
                  </span>
                  <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                    {LUXE_CATEGORY_NAMES.map((category) => {
                      const estimate = estimates.find((item) => (
                        getVehicleCategoryPresentation(item.category_name)?.backendName === category
                      ));
                      const selected = preferredLuxeCategory === category;
                      const unavailable = (
                        Number(form.passengers) > LUXE_CATEGORY_CAPACITY[category]
                        || Number(form.luggageCount) > LUXE_CATEGORY_LUGGAGE_CAPACITY[category]
                      );
                      return (
                        <button
                          key={category}
                          type="button"
                          disabled={unavailable}
                          aria-pressed={selected}
                          onClick={() => updateLuxeCategory(category)}
                          className={`overflow-hidden rounded-2xl border text-left transition ${
                            selected
                              ? 'border-[#D4AF37] bg-[#D4AF37]/10 shadow-[0_10px_30px_rgba(212,175,55,0.12)]'
                              : 'border-white/10 bg-black/20 hover:border-[#D4AF37]/45'
                          } disabled:cursor-not-allowed disabled:opacity-40`}
                        >
                          <div className="aspect-[16/10] overflow-hidden bg-white/[0.04]">
                            <img
                              src={getPublicAssetUrl(LUXE_CATEGORY_IMAGES[category])}
                              alt={LUXE_CATEGORY_LABELS[category]}
                              className="h-full w-full scale-[0.94] object-contain"
                            />
                          </div>
                          <div className="p-3">
                            <span className="block text-sm font-semibold text-white">{LUXE_CATEGORY_LABELS[category]}</span>
                            <span className="mt-1 block text-xs text-[#AFAFAF]">
                              {LUXE_CATEGORY_CAPACITY[category]} pass. · {LUXE_CATEGORY_LUGGAGE_CAPACITY[category]} bag.
                            </span>
                            <strong className="mt-3 block text-lg text-[#F3D67A]">
                              {estimate ? `${Number(estimate.final_price).toFixed(2).replace('.', ',')} €` : 'Prix à calculer'}
                            </strong>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                  <input type="hidden" name="luxeCategory" value={preferredLuxeCategory} required />
                </fieldset>
              )}
            </div>
            {!isDisposition && bookingRoute.loading && <p role="status" className="mt-4 text-sm text-[#C7B588]">Calcul du trajet…</p>}
            {!isDisposition && bookingRoute.error && <p role="alert" className="mt-4 text-sm text-red-300">{bookingRoute.error}</p>}
            {error && <p role="alert" className="mt-4 rounded-lg border border-red-400/30 bg-red-950/30 p-3 text-sm text-red-200">{error}</p>}
            <button type="submit" disabled={quoteLoading || (!isDisposition && bookingRoute.loading)} className="mt-4 inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#D4AF37] to-[#F3D67A] px-5 font-bold text-[#080808] transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60">
              {quoteLoading ? 'Calcul automatique…' : variant === 'luxe' ? 'Recalculer le prix' : 'Voir mon prix fixe'}
              <ArrowRight size={20} weight="bold" />
            </button>
            <p className="mt-3 text-center text-xs text-[#8F8F8F]">Le prix est calculé ici avant tout contact.</p>

            {estimates.length > 0 && (routeSummary || isDisposition) && (
              <div id="prix-vtc" className="mt-6 border-t border-white/10 pt-6">
                <p className="text-sm uppercase tracking-[0.2em] text-[#D4AF37]">Votre prix fixe</p>
                {!isDisposition && (
                  <p className="mt-2 text-sm text-[#AFAFAF]">
                    {routeSummary.distanceKm.toFixed(1)} km · environ {routeSummary.durationMinutes} min
                  </p>
                )}
                <div className="mt-4 grid gap-3">
                  {displayedEstimates.map((estimate) => {
                    const selected = estimate.category_id === selectedCategory;
                    const presentation = getVehicleCategoryPresentation(estimate.category_name);
                    const displayName = variant === 'luxe'
                      ? (LUXE_CATEGORY_LABELS[presentation?.backendName] || presentation?.displayName || estimate.category_name)
                      : (presentation?.displayName || estimate.category_name);
                    const unavailable = (
                      Number(form.passengers) > estimateCapacity(estimate)
                      || Number(form.luggageCount) > estimateLuggageCapacity(estimate)
                    );
                    return (
                      <button
                        key={estimate.category_id}
                        type="button"
                        disabled={unavailable}
                        onClick={() => setSelectedCategory(estimate.category_id)}
                        className={`flex items-center justify-between rounded-xl border p-4 text-left transition ${
                          selected ? 'border-[#D4AF37] bg-[#D4AF37]/10' : 'border-white/10 bg-black/20'
                        } disabled:cursor-not-allowed disabled:opacity-40`}
                      >
                        <span>
                          <span className="block font-semibold">{displayName}</span>
                          {unavailable && (
                            <span className="text-xs text-[#AFAFAF]">
                              Passagers ou bagages incompatibles avec cette gamme
                            </span>
                          )}
                        </span>
                        <span className="text-2xl font-bold text-[#F3D67A]">
                          {`${Number(estimate.final_price).toFixed(2).replace('.', ',')} €`}
                        </span>
                      </button>
                    );
                  })}
                </div>

                <div className="mt-5 grid gap-3">
                  <input required name="name" value={form.name} onChange={updateField} autoComplete="name" placeholder="Nom complet" className="ads-input" />
                  <input required type="email" name="email" value={form.email} onChange={updateField} autoComplete="email" placeholder="Email" className="ads-input" />
                  <input required type="tel" name="phone" value={form.phone} onChange={updateField} autoComplete="tel" inputMode="tel" placeholder="Téléphone" className="ads-input" />
                  <fieldset className="mt-1">
                    <legend className="mb-2 text-sm text-[#CFCFCF]">Mode de paiement *</legend>
                    <div className="grid gap-3 sm:grid-cols-2">
                      {PAYMENT_OPTIONS.map((option) => {
                        const selected = form.paymentMethod === option.value;
                        return (
                          <button
                            key={option.value}
                            type="button"
                            aria-pressed={selected}
                            onClick={() => updatePaymentMethod(option.value)}
                            className={`rounded-xl border p-4 text-left transition ${
                              selected
                                ? 'border-[#D4AF37] bg-[#D4AF37]/10'
                                : 'border-white/10 bg-black/20 hover:border-[#D4AF37]/45'
                            }`}
                          >
                            <span className="flex items-center gap-2 font-semibold text-white">
                              {option.value === 'invoice'
                                ? <Receipt size={18} className="text-[#D4AF37]" />
                                : <CreditCard size={18} className="text-[#D4AF37]" />}
                              {option.label}
                            </span>
                            <span className="mt-2 block text-xs leading-relaxed text-[#AFAFAF]">
                              {option.description}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                    <input type="hidden" name="paymentMethod" value={form.paymentMethod} required />
                  </fieldset>
                  <BookingTermsAcceptance consent={consent} />
                </div>

                {confirmation ? (
                  <div role="status" className="mt-4 rounded-xl border border-green-400/30 bg-green-950/30 p-4 text-green-100">
                    Réservation enregistrée sous la référence <strong>#{confirmation.id.slice(0, 6).toUpperCase()}</strong>. Une confirmation est envoyée par email.
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={bookOnline}
                    disabled={
                      bookingLoading
                      || !selectedEstimate
                      || !consent.ready
                      || Number(form.passengers) > estimateCapacity(selectedEstimate)
                      || Number(form.luggageCount) > estimateLuggageCapacity(selectedEstimate)
                    }
                    className="mt-4 inline-flex min-h-14 w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-[#B99136] to-[#E5C86A] px-5 font-bold text-white transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {bookingLoading
                      ? 'Réservation en cours…'
                      : variant === 'luxe'
                        ? `Réserver en Prestige · ${selectedEstimate ? Number(selectedEstimate.final_price).toFixed(2).replace('.', ',') : ''} €`
                        : `Réserver en ligne · ${selectedEstimate ? Number(selectedEstimate.final_price).toFixed(0) : ''} €`}
                  </button>
                )}
                <div className="mt-3 grid grid-cols-2 gap-3">
                  <a
                    href={`https://wa.me/${WHATSAPP_PHONE}?text=${encodeURIComponent(whatsappMessage)}`}
                    onClick={() => trackWhatsAppClick('quote')}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-[#25D366]/40 text-sm font-semibold text-[#62df91]"
                  >
                    <WhatsappLogo size={18} weight="fill" /> WhatsApp
                  </a>
                  <a href={`tel:${CONTACT_PHONE}`} onClick={() => trackPhoneClick('quote')} className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-white/15 text-sm font-semibold">
                    <Phone size={17} weight="fill" /> Appeler
                  </a>
                </div>
              </div>
            )}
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
              ['1', 'Indiquez votre trajet', 'Sélectionnez les adresses proposées et vos horaires.'],
              ['2', 'Choisissez votre prix fixe', 'Comparez immédiatement la Berline et le Van 7 places.'],
              ['3', 'Réservez sans compte', 'Payez en ligne ou choisissez les espèces au chauffeur.'],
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
            <a href={`tel:${CONTACT_PHONE}`} onClick={() => trackPhoneClick('footer')} className="transition hover:text-[#D4AF37]">{CONTACT_PHONE_DISPLAY}</a>
          </div>
        </div>
      </footer>

    </Root>
  );
};

export default AdsLandingPage;

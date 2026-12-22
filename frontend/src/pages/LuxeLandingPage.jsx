import { useEffect } from 'react';
import { Link } from 'react-router-dom';
import {
  AirplaneTilt,
  ArrowRight,
  Briefcase,
  Check,
  Crown,
  ShoppingBag,
  Sparkle,
  WhatsappLogo,
} from '@phosphor-icons/react';
import LogoDisplay from '@/components/LogoDisplay';
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from '@/components/ui/accordion';
import { CONTACT_PHONE, WHATSAPP_PHONE } from '@/config';
import getPublicAssetUrl from '@/lib/publicAsset';
import { trackPhoneClick, trackWhatsAppClick } from '@/utils/googleAds';

const fleet = [
  {
    name: 'Mercedes Classe S',
    eyebrow: 'Prestige · La référence',
    description: 'Cuir, silence et confort absolu. 3 passagers, 3 bagages, pour vos rendez-vous importants et vos arrivées remarquées.',
    image: '/photo/Range_rover.png',
  },
  {
    name: 'Mercedes E électrique',
    eyebrow: 'Prestige · Le luxe silencieux',
    description: 'Technologie de pointe, zéro émission et 3 places bagages. Pour arriver sereinement, sans bruit.',
    image: '/photo/classe_c.png',
  },
  {
    name: 'Mercedes V-Class',
    eyebrow: 'Van VIP · Le salon roulant',
    description: 'Jusqu’à 7 passagers et 8 bagages, 6 fauteuils capitaine et l’espace nécessaire pour travailler ou se détendre.',
    image: '/photo/classe_v.png',
  },
];

const services = [
  [AirplaneTilt, 'Transfert Aéroport VIP', 'CDG, Orly et Le Bourget. Pancarte nominative, suivi de vol et 60 minutes d’attente incluses.'],
  [Briefcase, 'Business & Roadshow', 'Mise à disposition à la journée ou à la demi-journée, avec Wi‑Fi, chargeur et facture HT/TTC.'],
  [Sparkle, 'Mariage', 'Voiture décorée, ruban et chauffeur en costume. Déroulé coordonné sur devis.'],
  [ShoppingBag, 'Shopping, Soirée, Événement', 'Votre chauffeur vous dépose, vous attend et vous ramène. Aucun parking, aucune attente.'],
];

const faqs = [
  ['Où m’attend le chauffeur à l’aéroport ?', 'Dans le terminal, avec une pancarte à votre nom.'],
  ['Que se passe-t-il si mon vol a du retard ?', 'Nous suivons votre vol et adaptons l’arrivée. 60 minutes d’attente sont incluses.'],
  ['Puis-je demander un chauffeur anglophone ?', 'Oui, précisez-le dans les notes de votre réservation.'],
  ['Puis-je payer sur facture ?', 'Oui, pour les entreprises. Une facture HT/TTC est disponible dans votre espace client.'],
  ['Puis-je réserver pour un mariage ?', 'Oui. Utilisez « Demander un devis sur mesure » pour recevoir une réponse dédiée.'],
];

const LuxeLandingPage = () => {
  useEffect(() => {
    const previousTitle = document.title;
    const description = document.querySelector('meta[name="description"]');
    const previousDescription = description?.getAttribute('content');
    document.title = 'Chauffeur privé luxe à Paris : Prestige et Van VIP | Econnect VTC';
    const meta = description || document.createElement('meta');
    meta.setAttribute('name', 'description');
    meta.setAttribute('content', 'Réservez votre chauffeur privé luxe à Paris : Mercedes Classe S, E électrique et Van VIP. Prix fixes, suivi de vol et devis sur mesure.');
    if (!description) document.head.appendChild(meta);
    return () => {
      document.title = previousTitle;
      if (description && previousDescription !== null) meta.setAttribute('content', previousDescription);
      else meta.remove();
    };
  }, []);

  const whatsappUrl = `https://wa.me/${WHATSAPP_PHONE}?text=${encodeURIComponent('Bonjour, je souhaite un devis chauffeur privé luxe.')}`;

  return (
    <main className="min-h-screen bg-[#080808] text-white">
      <header className="border-b border-white/10 bg-[#080808]/95">
        <div className="app-shell flex min-h-20 items-center justify-between gap-4 py-3">
          <Link to="/fr" className="rounded-xl border border-[#D4AF37]/20 bg-[#111] px-3 py-2"><LogoDisplay className="h-10 w-40" priority /></Link>
          <a href={whatsappUrl} onClick={() => trackWhatsAppClick('header')} className="inline-flex items-center gap-2 rounded-full bg-[#25D366] px-4 py-3 text-sm font-semibold">
            <WhatsappLogo size={18} weight="fill" /> WhatsApp
          </a>
        </div>
      </header>

      <section className="relative overflow-hidden border-b border-white/10 py-16 md:py-24">
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_75%_20%,rgba(212,175,55,0.18),transparent_35%),linear-gradient(135deg,#080808,#17130a)]" />
        <div className="app-shell relative max-w-5xl text-center">
          <p className="text-sm uppercase tracking-[0.3em] text-[#D4AF37]">Service chauffeur privé premium</p>
          <h1 className="mt-5 text-4xl font-bold sm:text-6xl">Chauffeur Privé Luxe à Paris</h1>
          <p className="mx-auto mt-6 max-w-3xl text-lg leading-relaxed text-[#CFCFCF] sm:text-xl">
            Berline Prestige, Mercedes Classe S, E électrique et Van VIP. Pour ceux qui ne veulent pas juste un trajet, mais une expérience.
          </p>
          <div className="mt-8 flex flex-col justify-center gap-3 sm:flex-row">
            <Link to={{ pathname: '/fr', hash: '#reserver' }} className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full bg-[#D4AF37] px-7 font-bold text-black">Réserver en Prestige <ArrowRight size={20} /></Link>
            <a href={whatsappUrl} className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full border border-white/20 px-7 font-semibold">Demander un devis sur mesure</a>
          </div>
          <p className="mt-5 text-sm text-[#B8B8B8]">Prix fixe. Sans supplément de nuit. Annulation gratuite jusqu’à 24h avant.</p>
        </div>
      </section>

      <section className="py-16 md:py-24">
        <div className="app-shell">
          <p className="text-center text-sm uppercase tracking-[0.25em] text-[#D4AF37]">Nos gammes luxe</p>
          <h2 className="mt-3 text-center text-3xl font-bold sm:text-4xl">Une arrivée à votre hauteur</h2>
          <div className="mt-10 grid gap-6 md:grid-cols-3">
            {fleet.map((vehicle) => (
              <article key={vehicle.name} className="overflow-hidden rounded-2xl border border-white/10 bg-[#121212]">
                <img src={getPublicAssetUrl(vehicle.image)} alt={vehicle.name} className="aspect-[4/3] w-full object-cover" />
                <div className="p-6">
                  <p className="text-xs uppercase tracking-widest text-[#D4AF37]">{vehicle.eyebrow}</p>
                  <h3 className="mt-2 text-2xl font-semibold">{vehicle.name}</h3>
                  <p className="mt-4 leading-relaxed text-[#B8B8B8]">{vehicle.description}</p>
                </div>
              </article>
            ))}
          </div>
          <p className="mt-6 text-center text-sm text-[#CFCFCF]">Maybach ou autre configuration Prestige disponible sur devis par email ou WhatsApp.</p>
        </div>
      </section>

      <section className="border-y border-white/10 bg-[#111] py-16 md:py-20">
        <div className="app-shell grid gap-6 md:grid-cols-2">
          {services.map(([Icon, title, text]) => (
            <article key={title} className="rounded-2xl border border-white/10 bg-[#151515] p-6">
              <Icon size={30} className="text-[#D4AF37]" />
              <h3 className="mt-4 text-xl font-semibold">{title}</h3>
              <p className="mt-3 leading-relaxed text-[#B8B8B8]">{text}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="py-16 md:py-24">
        <div className="app-shell grid gap-10 lg:grid-cols-2 lg:items-center">
          <div>
            <p className="text-sm uppercase tracking-[0.25em] text-[#D4AF37]">L’expérience Econnect Luxe</p>
            <h2 className="mt-3 text-3xl font-bold sm:text-4xl">Le détail fait la différence</h2>
            <div className="mt-6 grid gap-4 text-[#CFCFCF]">
              {[
                'Chauffeur professionnel en costume, discret et ponctuel',
                'Bouteille d’eau, chargeur et Wi‑Fi à bord',
                'Suivi de vol et adaptation automatique à votre retard',
                'Prix fixe annoncé avant, sans supplément de nuit',
                'Paiement Stripe, au chauffeur ou sur facture entreprise',
                'Facture et historique dans votre espace client',
              ].map((item) => <p key={item} className="flex items-start gap-3"><Check size={18} weight="bold" className="mt-0.5 shrink-0 text-[#D4AF37]" /> {item}</p>)}
            </div>
          </div>
          <div className="rounded-3xl border border-[#D4AF37]/30 bg-[#15120b] p-7">
            <Crown size={36} className="text-[#D4AF37]" />
            <h2 className="mt-4 text-2xl font-bold">Nos prix Prestige</h2>
            <div className="mt-6 space-y-4 text-[#D8D8D8]">
              <p className="flex justify-between gap-4"><span>Paris → CDG</span><strong className="text-[#F3D67A]">à partir de 203,20 €</strong></p>
              <p className="flex justify-between gap-4"><span>Paris → Orly</span><strong className="text-[#F3D67A]">à partir de 189 €</strong></p>
              <p className="flex justify-between gap-4"><span>Paris → Disneyland</span><strong className="text-[#F3D67A]">à partir de 219 €</strong></p>
              <p className="flex justify-between gap-4"><span>Mise à disposition</span><strong className="text-[#F3D67A]">dès 120 € / heure</strong></p>
            </div>
            <p className="mt-6 text-sm text-[#A1A1AA]">Prix TTC fixes, sans supplément de nuit ni supplément bagage.</p>
          </div>
        </div>
      </section>

      <section className="border-y border-white/10 bg-[#111] py-16">
        <div className="app-shell max-w-3xl">
          <h2 className="text-center text-3xl font-bold">FAQ Luxe</h2>
          <Accordion type="single" collapsible className="mt-8 rounded-2xl border border-white/10 bg-[#151515] px-5 sm:px-7">
            {faqs.map(([question, answer], index) => (
              <AccordionItem key={question} value={`luxe-${index}`} className="border-white/10 last:border-0">
                <AccordionTrigger className="py-5 text-white hover:no-underline">{question}</AccordionTrigger>
                <AccordionContent className="pb-5 text-[#B8B8B8]">{answer}</AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>
        </div>
      </section>

      <section className="py-20 text-center">
        <div className="app-shell max-w-3xl">
          <h2 className="text-3xl font-bold sm:text-5xl">Votre chauffeur vous attend.</h2>
          <p className="mt-5 text-lg text-[#B8B8B8]">Réservez en 2 minutes. Confirmation immédiate avec référence. Les détails de votre chauffeur seront envoyés par SMS ou email.</p>
          <div className="mt-8 flex flex-col justify-center gap-3 sm:flex-row">
            <Link to={{ pathname: '/fr', hash: '#reserver' }} className="inline-flex min-h-14 items-center justify-center rounded-full bg-[#D4AF37] px-7 font-bold text-black">Réserver en Prestige</Link>
            <a href={whatsappUrl} onClick={() => trackWhatsAppClick('bottom_bar')} className="inline-flex min-h-14 items-center justify-center gap-2 rounded-full bg-[#25D366] px-7 font-bold"><WhatsappLogo size={20} /> WhatsApp</a>
          </div>
        </div>
      </section>
      <footer className="border-t border-white/10 py-7 text-center text-sm text-[#929292]">
        Econnect VTC · Chauffeur privé luxe à Paris · <a href={`tel:${CONTACT_PHONE}`} onClick={() => trackPhoneClick('footer')}>Nous appeler</a>
      </footer>
    </main>
  );
};

export default LuxeLandingPage;

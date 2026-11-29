import { startPageTranslation } from './autoTranslate';

describe('automatic page translation', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <main>
        <h1>Mes Gains</h1>
        <button aria-label="Modifier">Modifier</button>
        <input placeholder="Rechercher par numéro, client, adresse…" />
      </main>`;
  });

  it('translates rendered text and attributes immediately and on language change', () => {
    let stop = startPageTranslation('en');
    expect(document.querySelector('h1').textContent).toBe('My earnings');
    expect(document.querySelector('button').textContent).toBe('Edit');
    expect(document.querySelector('button').getAttribute('aria-label')).toBe('Edit');
    expect(document.querySelector('input').getAttribute('placeholder')).toBe('Search by number, client, address…');
    stop();
    stop = startPageTranslation('es');
    expect(document.querySelector('h1').textContent).toBe('Mis ganancias');
    stop();
  });

  it('translates newly rendered portal content', async () => {
    const stop = startPageTranslation('en');
    const dialog = document.createElement('div');
    dialog.textContent = 'Annuler la course';
    document.body.appendChild(dialog);
    await Promise.resolve();
    expect(dialog.textContent).toBe('Cancel trip');
    stop();
  });

  it('translates phrases inside mixed dynamic text', () => {
    document.body.innerHTML = '<p>Passagers : 3 · Mode de paiement : virement</p>';
    const stop = startPageTranslation('en');
    expect(document.body.textContent).toContain('Passengers : 3 · Payment method : virement');
    stop();
  });

  it('translates the full admin booking card and fee actions into Italian', () => {
    document.body.innerHTML = `<section>
      <h1>Réservations</h1><button>Actualiser les courses</button>
      <span>Départ</span><span>Arrivee</span><span>Passagers : 1</span>
      <span>Adultes : 1 · Enfants : 0 · Bébés : 0 · Rehausseurs : 0</span>
      <span>Distance : 48.0 km · Prix estimé : 240,00 €</span>
      <span>Reçu client: 35,00 €</span><span>Reste à payer: 240,00 €</span>
      <button>Remplacer le chauffeur</button><button>Préparer des frais</button>
      <button>Voir détail</button><button>Modifier</button>
    </section>`;
    const stop = startPageTranslation('it');
    const text = document.body.textContent;
    expect(text).toContain('Prenotazioni');
    expect(text).toContain('Aggiorna le corse');
    expect(text).toContain('Partenza');
    expect(text).toContain('Passeggeri : 1');
    expect(text).toContain('Prezzo stimato');
    expect(text).toContain('Ricevuto dal cliente');
    expect(text).toContain('Saldo da pagare');
    expect(text).toContain('Sostituisci autista');
    expect(text).toContain('Prepara costi aggiuntivi');
    expect(text).not.toMatch(/Actualiser les courses|Reçu client|Reste à payer|Voir détail/);
    stop();
  });

  it.each([
    ['es', 'Reservas recientes', 'Ver todo', 'Viajes totales'],
    ['de', 'Letzte Buchungen', 'Alle anzeigen', 'Fahrten insgesamt'],
    ['ar', 'الحجوزات الأخيرة', 'عرض الكل', 'إجمالي الرحلات'],
  ])('does not leave mixed French dashboard labels in %s', (language, recent, all, total) => {
    document.body.innerHTML = '<div><h2>Dernières réservations</h2><a>Voir tout</a><span>Total courses</span></div>';
    const stop = startPageTranslation(language);
    expect(document.querySelector('h2').textContent).toBe(recent);
    expect(document.querySelector('a').textContent).toBe(all);
    expect(document.querySelector('span').textContent).toBe(total);
    stop();
  });
});

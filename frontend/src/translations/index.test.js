import translations from './index';

describe('translations Comfort wording', () => {
  it('uses Comfort labels for fleet categories in French', () => {
    expect(translations.fr.comfortClassique).toBe('Comfort Classique');
    expect(translations.fr.comfortPremium).toBe('Comfort Premium');
  });

  it('provides the requested footer and special-request translations in every language', () => {
    Object.values(translations).forEach((localeTranslations) => {
      expect(localeTranslations.conditionsGenerales).toBeTruthy();
      expect(localeTranslations.footerServiceArea).toBeTruthy();
      expect(localeTranslations.specialRideRequest).toBeTruthy();
    });
  });
});

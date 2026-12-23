import translations from './index';

describe('translations vehicle names', () => {
  it('uses the four canonical fleet labels', () => {
    expect(translations.fr.comfortClassique).toBe('Comfort Classique');
    expect(translations.fr.comfortPremium).toBe('Comfort Premium');
    expect(translations.fr.prestige).toBe('Prestige');
    expect(translations.fr.van).toBe('Van');
  });

  it('provides the requested footer and special-request translations in every language', () => {
    Object.values(translations).forEach((localeTranslations) => {
      expect(localeTranslations.conditionsGenerales).toBeTruthy();
      expect(localeTranslations.footerServiceArea).toBeTruthy();
      expect(localeTranslations.specialRideRequest).toBeTruthy();
    });
  });
});

import {
  CATEGORY_DISPLAY_NAMES,
  DISPOSITION_SERVICE_CATEGORY_KEYS,
  VEHICLE_CATEGORY_CONFIG,
  findDispositionEstimateForCategory,
  findPriceEstimateForCategory,
  findVehicleCategoryForPresentation,
  findVehicleCategoryByName,
  getCategoryDisplayName,
  getOrderedDispositionCategoryNames,
  getVehicleCategoryDisplayName,
  getVehicleCategoryImageUrl,
  getVehicleCategoryPresentation,
} from './vehicleCategories';

describe('vehicleCategories utils', () => {
  it('exposes the same disposition gammes as the public-facing frontend', () => {
    expect(DISPOSITION_SERVICE_CATEGORY_KEYS).toEqual([
      'comfortClassique',
      'comfortPremium',
      'prestige',
      'van',
    ]);
  });

  it('maps admin category names to the expected public labels', () => {
    expect(getCategoryDisplayName('Berline')).toBe('Comfort Classique');
    expect(CATEGORY_DISPLAY_NAMES.Green).toBe('Comfort Premium');
    expect(getCategoryDisplayName('Luxe')).toBe('Prestige');
    expect(getCategoryDisplayName('Van')).toBe('Van');
    expect(getCategoryDisplayName('Unknown')).toBe('Unknown');
  });

  it('keeps the canonical public display name even when the admin saved a legacy label', () => {
    expect(getVehicleCategoryDisplayName({
      name: 'Berline',
      display_name: 'Comfort Business',
    })).toBe('Comfort Classique');
  });

  it('keeps disposition categories ordered consistently with the client frontend', () => {
    expect(
      getOrderedDispositionCategoryNames([
        { name: 'Van' },
        { name: 'Green' },
        { name: 'Berline' },
      ])
    ).toEqual(['Berline', 'Green', 'Van']);

    expect(getOrderedDispositionCategoryNames()).toEqual(['Berline', 'Green', 'Luxe', 'Van']);
  });

  it('exposes the corrected premium presentation metadata used in booking forms', () => {
    expect(getVehicleCategoryPresentation('Berline')).toMatchObject({
      displayName: 'Comfort Classique',
      passengers: 4,
      luggage: 4,
      hasWifi: true,
    });
    expect(getVehicleCategoryPresentation('Luxe')).toMatchObject({
      displayName: 'Prestige',
      image: '/photo/Range_rover.png',
      passengers: 3,
      luggage: 3,
      hasWifi: true,
    });
    expect(getVehicleCategoryPresentation('Van')).toMatchObject({
      passengers: 7,
      luggage: 8,
      hasWifi: true,
    });
    expect(getVehicleCategoryPresentation('Comfort Premium')).toMatchObject({
      backendName: 'Green',
      passengers: 3,
      luggage: 3,
    });
  });

  it('keeps the four booking gammes illustrated and equipped with wifi metadata', () => {
    expect(VEHICLE_CATEGORY_CONFIG).toHaveLength(4);
    expect(
      VEHICLE_CATEGORY_CONFIG.every((category) => Boolean(category.image) && category.hasWifi === true)
    ).toBe(true);
  });

  it('matches disposition estimates to the correct gamme names used on the public frontend', () => {
    const estimates = [
      { category_name: 'Berline', final_price: 180 },
      { category_name: 'Green', final_price: 240 },
      { category_name: 'Luxe', final_price: 320 },
      { category_name: 'Van', final_price: 280 },
    ];

    expect(findDispositionEstimateForCategory(estimates, 'Confort Classique')).toMatchObject({
      category_name: 'Berline',
      final_price: 180,
    });
    expect(findDispositionEstimateForCategory(estimates, 'Green')).toMatchObject({
      category_name: 'Green',
      final_price: 240,
    });
    expect(findDispositionEstimateForCategory(estimates, 'Prestige')).toMatchObject({
      category_name: 'Luxe',
      final_price: 320,
    });
    expect(findDispositionEstimateForCategory(estimates, 'Van')).toMatchObject({
      category_name: 'Van',
      final_price: 280,
    });
  });

  it('matches admin categories by backend or display names for price syncing', () => {
    const categories = [
      { name: 'Berline', min_fare: 25 },
      { name: 'Green', min_fare: 35 },
      { name: 'Luxe', min_fare: 50 },
      { name: 'Van', min_fare: 30 },
    ];

    expect(findVehicleCategoryByName(categories, 'Confort Classique')).toMatchObject({
      name: 'Berline',
      min_fare: 25,
    });
    expect(findVehicleCategoryByName(categories, 'Prestige')).toMatchObject({
      name: 'Luxe',
      min_fare: 50,
    });
    expect(findVehicleCategoryByName(categories, 'Van')).toMatchObject({
      name: 'Van',
      min_fare: 30,
    });
    expect(findVehicleCategoryByName(categories, 'Inconnue')).toBeNull();
  });

  it('falls back to the stable display order when an old internal name was edited', () => {
    const category = findVehicleCategoryForPresentation(
      [{ name: 'Gamme renommée', display_name: 'Comfort Business', order: 1 }],
      VEHICLE_CATEGORY_CONFIG[0]
    );

    expect(category).toMatchObject({
      name: 'Gamme renommée',
      display_name: 'Comfort Business',
    });
  });

  it('matches the selected estimate by category id before falling back to display names', () => {
    const estimates = [
      { category_id: 'green-id', category_name: 'Green', final_price: 55 },
      { category_id: 'berline-id', category_name: 'Berline', final_price: 30 },
    ];

    expect(findPriceEstimateForCategory(estimates, 'berline-id', 'Confort Classique')).toMatchObject({
      category_id: 'berline-id',
      final_price: 30,
    });
    expect(findPriceEstimateForCategory(estimates, 'unknown-id', 'Confort Premium')).toMatchObject({
      category_id: 'green-id',
      final_price: 55,
    });
  });

  it('returns the public image urls for known admin/public categories', () => {
    expect(getVehicleCategoryImageUrl('Berline')).toBe('/photo/lexus_es.webp');
    expect(getVehicleCategoryImageUrl(
      'Berline',
      'https://images.unsplash.com/photo-1555215695-3004980ad54e?w=400'
    )).toBe('/photo/lexus_es.webp');
    expect(getVehicleCategoryImageUrl('Green')).toBe('/photo/classe_c.png');
    expect(getVehicleCategoryImageUrl('Luxe', 'https://cdn.example.test/luxe.png')).toBe('/photo/Range_rover.png');
    expect(getVehicleCategoryImageUrl(
      'Luxe',
      'https://api.econnect-vtc.com/uploads/vehicle-categories/0123456789abcdef0123456789abcdef.webp'
    )).toBe('https://api.econnect-vtc.com/uploads/vehicle-categories/0123456789abcdef0123456789abcdef.webp');
    expect(getVehicleCategoryImageUrl(
      'Luxe',
      'https://cdn.example.test/luxe.webp?next=/uploads/vehicle-categories/0123456789abcdef0123456789abcdef.webp'
    )).toBe('/photo/Range_rover.png');
    expect(getVehicleCategoryImageUrl('Autre', 'https://cdn.example.test/custom.png')).toBe('https://cdn.example.test/custom.png');
  });
});

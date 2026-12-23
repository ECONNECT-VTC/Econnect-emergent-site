import getPublicAssetUrl from '../lib/publicAsset';

export const VEHICLE_CATEGORY_CONFIG = [
  {
    backendName: 'Berline',
    displayName: 'Comfort Classique',
    translationKey: 'comfortClassique',
    image: '/photo/lexus_es.webp',
    passengers: 4,
    luggage: 4,
    hasWifi: true,
    order: 1,
    startingPrice: '55€',
  },
  {
    backendName: 'Green',
    displayName: 'Comfort Premium',
    translationKey: 'comfortPremium',
    image: '/photo/classe_c.png',
    passengers: 3,
    luggage: 3,
    hasWifi: true,
    order: 2,
    startingPrice: '90€',
  },
  {
    backendName: 'Luxe',
    displayName: 'Prestige',
    translationKey: 'prestige',
    image: '/photo/Range_rover.png',
    passengers: 3,
    luggage: 3,
    hasWifi: true,
    order: 3,
    startingPrice: '70€',
  },
  {
    backendName: 'Van',
    displayName: 'Van',
    translationKey: 'van',
    image: '/photo/classe_v.png',
    passengers: 7,
    luggage: 8,
    hasWifi: true,
    order: 4,
    startingPrice: '260€',
  },
];

export const CATEGORY_IMAGES = Object.fromEntries(
  VEHICLE_CATEGORY_CONFIG.map(({ backendName, image }) => [backendName, image])
);

const LEGACY_DEFAULT_IMAGE_URLS = new Set([
  'https://images.unsplash.com/photo-1555215695-3004980ad54e',
  'https://images.unsplash.com/photo-1559416523-140ddc3d238c',
  'https://images.unsplash.com/photo-1563720360172-67b8f3dce741',
  'https://images.unsplash.com/photo-1560958089-b8a1929cea89',
]);

export const CATEGORY_DISPLAY_NAMES = Object.fromEntries(
  VEHICLE_CATEGORY_CONFIG.map(({ backendName, displayName }) => [backendName, displayName])
);

export const CATEGORY_PRESENTATION = Object.fromEntries(
  VEHICLE_CATEGORY_CONFIG.map((category) => [category.backendName, category])
);

export const DISPOSITION_SERVICE_CATEGORY_KEYS = VEHICLE_CATEGORY_CONFIG.map(
  ({ translationKey }) => translationKey
);

const CATEGORY_ORDER = VEHICLE_CATEGORY_CONFIG.map(({ backendName }) => backendName);
const CATEGORY_ORDER_SET = new Set(CATEGORY_ORDER);
const LEGACY_CATEGORY_ALIASES = {
  Berline: ['Comfort Classique', 'Confort Classique'],
  Green: ['Comfort Premium', 'Confort Premium'],
  Luxe: ['Prestige'],
  Van: ['Van'],
};
const CATEGORY_ALIAS_MAP = Object.fromEntries(
  VEHICLE_CATEGORY_CONFIG.flatMap((category) => [
    [category.backendName.toLowerCase(), category.backendName],
    [category.displayName.toLowerCase(), category.backendName],
    ...(LEGACY_CATEGORY_ALIASES[category.backendName] || []).map((alias) => [
      alias.toLowerCase(),
      category.backendName,
    ]),
  ])
);

export const getCategoryDisplayName = (categoryName) =>
  CATEGORY_DISPLAY_NAMES[categoryName] || categoryName;

export const getVehicleCategoryDisplayName = (category) => {
  const canonicalName = getCategoryDisplayName(category?.name);
  if (canonicalName && canonicalName !== category?.name) {
    return canonicalName;
  }
  const displayName = String(category?.display_name || '').trim();
  return displayName || getCategoryDisplayName(category?.name);
};

export const getVehicleCategoryPresentation = (categoryName) => {
  const normalizedName = (categoryName || '').trim().toLowerCase();
  const backendName = CATEGORY_ALIAS_MAP[normalizedName] || categoryName;
  return CATEGORY_PRESENTATION[backendName] || null;
};

export const findDispositionEstimateForCategory = (estimates = [], categoryName) => {
  const normalizedName = (categoryName || '').trim().toLowerCase();
  const backendName = CATEGORY_ALIAS_MAP[normalizedName] || categoryName;

  if (!backendName) {
    return null;
  }

  return estimates.find((estimate) => {
    const estimateName = (estimate?.category_name || '').trim().toLowerCase();
    return CATEGORY_ALIAS_MAP[estimateName] === backendName || estimate?.category_name === backendName;
  }) || null;
};

export const findPriceEstimateForCategory = (estimates = [], categoryId, categoryName = '') => {
  if (categoryId) {
    const matchedById = estimates.find((estimate) => estimate?.category_id === categoryId);
    if (matchedById) {
      return matchedById;
    }
  }

  return findDispositionEstimateForCategory(estimates, categoryName || categoryId);
};

export const findVehicleCategoryByName = (categories = [], categoryName) => {
  const rawCategoryName = (categoryName || '').trim();
  if (!rawCategoryName) {
    return null;
  }

  const normalizedName = rawCategoryName.toLowerCase();
  const backendName = (CATEGORY_ALIAS_MAP[normalizedName] || normalizedName).toLowerCase();

  return categories.find((category) => {
    const categoryNameValue = (category?.name || '').trim().toLowerCase();
    const categoryBackendName = (CATEGORY_ALIAS_MAP[categoryNameValue] || categoryNameValue).toLowerCase();
    return categoryBackendName === backendName;
  }) || null;
};

export const findVehicleCategoryForPresentation = (categories = [], presentation) => {
  const matchedByName = findVehicleCategoryByName(categories, presentation?.backendName || '');
  if (matchedByName) {
    return matchedByName;
  }

  const expectedOrder = Number(presentation?.order);
  return categories.find((category) => Number(category?.order) === expectedOrder) || null;
};

export const getOrderedDispositionCategoryNames = (categories = []) => {
  const categoryNames = [
    ...new Set(categories.map((category) => category?.name).filter(Boolean)),
  ];

  if (categoryNames.length === 0) {
    return CATEGORY_ORDER;
  }

  const categoryNameSet = new Set(categoryNames);
  const knownCategories = CATEGORY_ORDER.filter((categoryName) => categoryNameSet.has(categoryName));
  const remainingCategories = categoryNames.filter((categoryName) => !CATEGORY_ORDER_SET.has(categoryName));

  return [...knownCategories, ...remainingCategories];
};

export const getVehicleCategoryImageUrl = (categoryName, fallbackImageUrl = '') => {
  const presentation = getVehicleCategoryPresentation(categoryName);
  const normalizedFallback = fallbackImageUrl.split('?')[0];
  const isLegacyDefault = LEGACY_DEFAULT_IMAGE_URLS.has(normalizedFallback);
  let imagePathname = '';
  try {
    imagePathname = new URL(fallbackImageUrl, 'https://econnect-vtc.local').pathname;
  } catch {
    imagePathname = '';
  }
  const isUploadedImage = /^\/uploads\/vehicle-categories\/[0-9a-f]{32}\.(?:jpg|png|webp)$/.test(imagePathname);
  if (fallbackImageUrl && !isLegacyDefault && (!presentation || isUploadedImage)) {
    return getPublicAssetUrl(fallbackImageUrl);
  }

  const presetImage = presentation?.image;
  if (presetImage) {
    return getPublicAssetUrl(presetImage);
  }

  return getPublicAssetUrl('/photo/lexus_es.webp');
};

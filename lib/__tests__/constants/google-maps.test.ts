import { ESSENTIALS_FIELD_MASK, ENRICHMENT_FIELD_MASK } from '../../constants/google-maps';

describe('Google Maps Constants', () => {
  it('should have the correct ESSENTIALS_FIELD_MASK', () => {
    const expected = [
      'places.id',
      'places.displayName',
      'places.location',
      'places.viewport',
      'places.types',
      'places.formattedAddress',
      'places.photos',
      'places.rating',
      'places.userRatingCount',
    ];
    expect(ESSENTIALS_FIELD_MASK).toHaveLength(expected.length);
    expect(new Set(ESSENTIALS_FIELD_MASK).size).toBe(expected.length);
    expect(ESSENTIALS_FIELD_MASK).toEqual(expect.arrayContaining(expected));
  });

  it('should have the correct ENRICHMENT_FIELD_MASK', () => {
    const expected = [
      'places.generativeSummary',
      'places.neighborhoodSummary',
      'places.editorialSummary',
      'places.servesWine',
      'places.allowsDogs',
      'places.goodForChildren',
      'places.outdoorSeating',
      'places.reviews',
      'places.parkingOptions',
      'places.accessibilityOptions',
      'places.evChargeOptions',
      'places.regularOpeningHours',
      'places.websiteUri',
      'places.internationalPhoneNumber',
    ];
    expect(ENRICHMENT_FIELD_MASK).toHaveLength(expected.length);
    expect(new Set(ENRICHMENT_FIELD_MASK).size).toBe(expected.length);
    expect(ENRICHMENT_FIELD_MASK).toEqual(expect.arrayContaining(expected));
  });
});

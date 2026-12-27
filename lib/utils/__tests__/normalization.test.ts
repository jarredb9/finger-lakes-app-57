import { normalizeGooglePlaceV1, GooglePlaceInput } from '@/supabase/functions/_shared/normalization';

describe('normalizeGooglePlaceV1 - Tri-State Amenity Normalization', () => {
  const basePlace: GooglePlaceInput = {
    id: 'ChIJ_toast_winery',
    displayName: { text: 'Toast Winery' },
    formattedAddress: '4714 NY-14, Rock Stream, NY 14878',
    location: { latitude: 42.4952, longitude: -76.9061 },
  };

  it('normalizes omitted amenity fields strictly to null instead of undefined or false', () => {
    const result = normalizeGooglePlaceV1(basePlace, 'enriched');

    expect(result.allows_dogs).toBeNull();
    expect(result.has_ev_charging).toBeNull();
    expect(result.serves_wine).toBeNull();
    expect(result.good_for_children).toBeNull();
    expect(result.outdoor_seating).toBeNull();
  });

  it('preserves explicit true and false values on all five amenity fields', () => {
    const allTrue = normalizeGooglePlaceV1(
      {
        ...basePlace,
        allowsDogs: true,
        evChargeOptions: { connectorCount: 2 },
        servesWine: true,
        goodForChildren: true,
        outdoorSeating: true,
      },
      'enriched'
    );

    expect(allTrue.allows_dogs).toBe(true);
    expect(allTrue.has_ev_charging).toBe(true);
    expect(allTrue.serves_wine).toBe(true);
    expect(allTrue.good_for_children).toBe(true);
    expect(allTrue.outdoor_seating).toBe(true);

    const allFalse = normalizeGooglePlaceV1(
      {
        ...basePlace,
        allowsDogs: false,
        evChargeOptions: { connectorCount: 0 },
        servesWine: false,
        goodForChildren: false,
        outdoorSeating: false,
      },
      'enriched'
    );

    expect(allFalse.allows_dogs).toBe(false);
    expect(allFalse.has_ev_charging).toBe(false);
    expect(allFalse.serves_wine).toBe(false);
    expect(allFalse.good_for_children).toBe(false);
    expect(allFalse.outdoor_seating).toBe(false);
  });

  it('evaluates evChargeOptions.connectorCount and presence correctly for has_ev_charging', () => {
    expect(
      normalizeGooglePlaceV1({ ...basePlace, evChargeOptions: { connectorCount: 4 } }, 'enriched')
        .has_ev_charging
    ).toBe(true);

    expect(
      normalizeGooglePlaceV1({ ...basePlace, evChargeOptions: { connectorCount: 0 } }, 'enriched')
        .has_ev_charging
    ).toBe(false);

    expect(
      normalizeGooglePlaceV1({ ...basePlace, evChargeOptions: {} }, 'enriched').has_ev_charging
    ).toBe(true);
  });

  it('falls back to parkingOptions.hasEvChargingStations and defaults to null when omitted', () => {
    expect(
      normalizeGooglePlaceV1(
        { ...basePlace, parkingOptions: { hasEvChargingStations: true } },
        'enriched'
      ).has_ev_charging
    ).toBe(true);

    expect(
      normalizeGooglePlaceV1(
        { ...basePlace, parkingOptions: { hasEvChargingStations: false } },
        'enriched'
      ).has_ev_charging
    ).toBe(false);

    expect(
      normalizeGooglePlaceV1({ ...basePlace, parkingOptions: {} }, 'enriched').has_ev_charging
    ).toBeNull();
  });
});

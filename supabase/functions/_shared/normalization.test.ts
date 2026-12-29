import { assertEquals } from "std/testing/asserts.ts";
import { normalizeGooglePlaceV1, type GooglePlaceInput } from "./normalization.ts";

const basePlace: GooglePlaceInput = {
  id: "ChIJ_toast_winery",
  displayName: { text: "Toast Winery" },
  formattedAddress: "4714 NY-14, Rock Stream, NY 14878",
  location: { latitude: 42.4952, longitude: -76.9061 },
};

Deno.test("normalization - omitted amenity fields normalize strictly to null", () => {
  const result = normalizeGooglePlaceV1(basePlace, "enriched");

  assertEquals(result.allows_dogs, null);
  assertEquals(result.has_ev_charging, null);
  assertEquals(result.serves_wine, null);
  assertEquals(result.good_for_children, null);
  assertEquals(result.outdoor_seating, null);
});

Deno.test("normalization - explicit true and false amenity values are preserved", () => {
  const allTrue = normalizeGooglePlaceV1(
    {
      ...basePlace,
      allowsDogs: true,
      evChargeOptions: { connectorCount: 2 },
      servesWine: true,
      goodForChildren: true,
      outdoorSeating: true,
    },
    "enriched",
  );

  assertEquals(allTrue.allows_dogs, true);
  assertEquals(allTrue.has_ev_charging, true);
  assertEquals(allTrue.serves_wine, true);
  assertEquals(allTrue.good_for_children, true);
  assertEquals(allTrue.outdoor_seating, true);

  const allFalse = normalizeGooglePlaceV1(
    {
      ...basePlace,
      allowsDogs: false,
      evChargeOptions: { connectorCount: 0 },
      servesWine: false,
      goodForChildren: false,
      outdoorSeating: false,
    },
    "enriched",
  );

  assertEquals(allFalse.allows_dogs, false);
  assertEquals(allFalse.has_ev_charging, false);
  assertEquals(allFalse.serves_wine, false);
  assertEquals(allFalse.good_for_children, false);
  assertEquals(allFalse.outdoor_seating, false);
});

Deno.test("normalization - evChargeOptions connectorCount and empty object handling", () => {
  const positiveConnectors = normalizeGooglePlaceV1(
    { ...basePlace, evChargeOptions: { connectorCount: 4 } },
    "enriched",
  );
  assertEquals(positiveConnectors.has_ev_charging, true);

  const zeroConnectors = normalizeGooglePlaceV1(
    { ...basePlace, evChargeOptions: { connectorCount: 0 } },
    "enriched",
  );
  assertEquals(zeroConnectors.has_ev_charging, false);

  const emptyEvChargeOptions = normalizeGooglePlaceV1(
    { ...basePlace, evChargeOptions: {} },
    "enriched",
  );
  assertEquals(emptyEvChargeOptions.has_ev_charging, true);
});

Deno.test("normalization - parkingOptions.hasEvChargingStations fallback when evChargeOptions is omitted", () => {
  const parkingTrue = normalizeGooglePlaceV1(
    { ...basePlace, parkingOptions: { hasEvChargingStations: true } },
    "enriched",
  );
  assertEquals(parkingTrue.has_ev_charging, true);

  const parkingFalse = normalizeGooglePlaceV1(
    { ...basePlace, parkingOptions: { hasEvChargingStations: false } },
    "enriched",
  );
  assertEquals(parkingFalse.has_ev_charging, false);

  const parkingOmitted = normalizeGooglePlaceV1(
    { ...basePlace, parkingOptions: {} },
    "enriched",
  );
  assertEquals(parkingOmitted.has_ev_charging, null);
});

function hasOwnKey(record: object, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(record, key);
}

function readOwnField(record: object, key: string): unknown {
  const entry = Object.entries(record).find(([entryKey]) => entryKey === key);
  return entry ? entry[1] : undefined;
}

Deno.test('normalization - enriched tier emits opening_hours_status available for valid periods, weekdayDescriptions, or weekday_text', () => {
  const validSchedules: unknown[] = [
    {
      periods: [
        {
          open: { day: 5, hour: 11, minute: 0 },
          close: { day: 5, hour: 18, minute: 0 },
        },
      ],
    },
    {
      weekdayDescriptions: ['Friday: 11:00 AM – 6:00 PM'],
    },
    {
      weekday_text: ['Friday: 11:00 AM – 6:00 PM'],
    },
  ];

  for (const regularOpeningHours of validSchedules) {
    const result = normalizeGooglePlaceV1(
      { ...basePlace, regularOpeningHours },
      'enriched',
    );
    assertEquals(result.opening_hours, regularOpeningHours);
    assertEquals(hasOwnKey(result, 'opening_hours_status'), true);
    assertEquals(readOwnField(result, 'opening_hours_status'), 'available');
  }
});

Deno.test('normalization - enriched tier emits opening_hours null, opening_hours_status unlisted, and reviews [] when hours and reviews are absent or invalid', () => {
  const absentOrInvalidSchedules: unknown[] = [
    undefined,
    null,
    {},
    { open_now: true },
    { open_now: true, periods: [], weekdayDescriptions: [] },
  ];

  for (const regularOpeningHours of absentOrInvalidSchedules) {
    const place: GooglePlaceInput = regularOpeningHours === undefined
      ? { ...basePlace }
      : { ...basePlace, regularOpeningHours };
    const result = normalizeGooglePlaceV1(place, 'enriched');

    assertEquals(result.opening_hours, null);
    assertEquals(hasOwnKey(result, 'opening_hours_status'), true);
    assertEquals(readOwnField(result, 'opening_hours_status'), 'unlisted');
    assertEquals(result.reviews, []);
  }
});

Deno.test('normalization - basic tier emits opening_hours null, opening_hours_status null, and reviews null when unrequested or invalid, and available when valid', () => {
  const explicitBasic = normalizeGooglePlaceV1({ ...basePlace }, 'basic');
  const defaultBasic = normalizeGooglePlaceV1({ ...basePlace });

  for (const result of [explicitBasic, defaultBasic]) {
    assertEquals(result.enrichment_tier, 'basic');
    assertEquals(result.opening_hours, null);
    assertEquals(hasOwnKey(result, 'opening_hours_status'), true);
    assertEquals(readOwnField(result, 'opening_hours_status'), null);
    assertEquals(result.reviews, null);
  }

  for (const invalidHours of [{}, { open_now: true }]) {
    const result = normalizeGooglePlaceV1(
      { ...basePlace, regularOpeningHours: invalidHours },
      'basic',
    );
    assertEquals(result.opening_hours, null);
    assertEquals(hasOwnKey(result, 'opening_hours_status'), true);
    assertEquals(readOwnField(result, 'opening_hours_status'), null);
    assertEquals(result.reviews, null);
  }

  const validHours = {
    weekdayDescriptions: ['Monday: 10:00 AM – 5:00 PM'],
  };
  const basicWithValidHours = normalizeGooglePlaceV1(
    { ...basePlace, regularOpeningHours: validHours },
    'basic',
  );
  assertEquals(basicWithValidHours.opening_hours, validHours);
  assertEquals(hasOwnKey(basicWithValidHours, 'opening_hours_status'), true);
  assertEquals(readOwnField(basicWithValidHours, 'opening_hours_status'), 'available');
});

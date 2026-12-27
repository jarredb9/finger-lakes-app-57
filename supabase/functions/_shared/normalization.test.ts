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

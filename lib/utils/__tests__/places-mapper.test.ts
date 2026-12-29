import {
  extractLatitude,
  extractLongitude,
  mapSdkPlaceToV1Place,
} from "../places-mapper";
import { standardizeWineryData } from "../winery";

describe("places-mapper", () => {
  describe("extractLatitude & extractLongitude", () => {
    it("extracts coordinates from SDK LatLng functions", () => {
      const place = {
        location: {
          lat: () => 42.8765,
          lng: () => -76.9876,
        },
      };

      expect(extractLatitude(place)).toBe(42.8765);
      expect(extractLongitude(place)).toBe(-76.9876);
    });

    it("extracts coordinates from object properties (latitude/longitude)", () => {
      const place = {
        location: {
          latitude: 42.1234,
          longitude: -77.5678,
        },
      };

      expect(extractLatitude(place)).toBe(42.1234);
      expect(extractLongitude(place)).toBe(-77.5678);
    });

    it("extracts coordinates from object properties (lat/lng numbers)", () => {
      const place = {
        location: {
          lat: 42.4321,
          lng: -76.1234,
        },
      };

      expect(extractLatitude(place)).toBe(42.4321);
      expect(extractLongitude(place)).toBe(-76.1234);
    });

    it("extracts coordinates from legacy geometry.location (functions and properties)", () => {
      const placeFn = {
        geometry: {
          location: {
            lat: () => 42.5555,
            lng: () => -76.4444,
          },
        },
      };

      expect(extractLatitude(placeFn)).toBe(42.5555);
      expect(extractLongitude(placeFn)).toBe(-76.4444);

      const placeProp = {
        geometry: {
          location: {
            lat: 42.6666,
            lng: -76.3333,
          },
        },
      };

      expect(extractLatitude(placeProp)).toBe(42.6666);
      expect(extractLongitude(placeProp)).toBe(-76.3333);
    });

    it("extracts flat coordinates from top-level properties", () => {
      const place = {
        latitude: 42.7777,
        longitude: -76.2222,
      };

      expect(extractLatitude(place)).toBe(42.7777);
      expect(extractLongitude(place)).toBe(-76.2222);
    });

    it("returns 0 safely when location is missing or undefined", () => {
      expect(extractLatitude(null)).toBe(0);
      expect(extractLongitude(null)).toBe(0);
      expect(extractLatitude({})).toBe(0);
      expect(extractLongitude({})).toBe(0);
    });
  });

  describe("mapSdkPlaceToV1Place", () => {
    it("maps basic SDK place properties to V1 intermediate representation", () => {
      const mockSdkPlace = {
        id: "ChIJ1234567890",
        displayName: "Boundary Breaks Vineyard",
        formattedAddress: "1568 Porter Covert Rd, Lodi, NY 14860",
        location: {
          lat: () => 42.6105,
          lng: () => -76.8456,
        },
        nationalPhoneNumber: "(607) 532-4211",
        websiteUri: "https://boundarybreaks.com",
        rating: 4.8,
        userRatingCount: 250,
        allowsDogs: true,
        servesWine: true,
        isGoodForChildren: false,
        hasOutdoorSeating: true,
      };

      const result = mapSdkPlaceToV1Place(mockSdkPlace, 'Fallback Name');

      expect(result).toEqual(
        expect.objectContaining({
          google_place_id: "ChIJ1234567890",
          name: "Boundary Breaks Vineyard",
          address: "1568 Porter Covert Rd, Lodi, NY 14860",
          latitude: 42.6105,
          longitude: -76.8456,
          phone: "(607) 532-4211",
          website: "https://boundarybreaks.com",
          google_rating: 4.8,
          user_rating_count: 250,
          allows_dogs: true,
          serves_wine: true,
          good_for_children: false,
          outdoor_seating: true,
          enrichment_tier: "enriched",
          last_enriched_at: null,
        })
      );
    });

    it("handles displayName as an object with text property", () => {
      const mockSdkPlace = {
        id: "ChIJ_TEST",
        displayName: { text: "Lamoreaux Landing Wine Cellars" },
      };

      const result = mapSdkPlaceToV1Place(mockSdkPlace);
      expect(result.name).toBe("Lamoreaux Landing Wine Cellars");
    });

    it("falls back to fallbackText when displayName is missing", () => {
      const mockSdkPlace = {
        id: "ChIJ_TEST",
      };

      const result = mapSdkPlaceToV1Place(mockSdkPlace, "Dr. Konstantin Frank Winery");
      expect(result.name).toBe("Dr. Konstantin Frank Winery");
    });

    it("normalizes photos into primary_photo_reference and photo_references", () => {
      const mockSdkPlace = {
        id: "ChIJ_TEST",
        photos: [
          { name: "places/ChIJ_TEST/photos/photo1" },
          { name: "places/ChIJ_TEST/photos/photo2" },
        ],
      };

      const result = mapSdkPlaceToV1Place(mockSdkPlace);
      expect(result.primary_photo_reference).toBe("places/ChIJ_TEST/photos/photo1");
      expect(result.photo_references).toEqual([
        "places/ChIJ_TEST/photos/photo1",
        "places/ChIJ_TEST/photos/photo2",
      ]);
    });

    it("normalizes generative, neighborhood, and editorial summaries", () => {
      const mockSdkPlace = {
        id: "ChIJ_TEST",
        generativeSummary: { overview: { text: "Scenic Seneca Lake winery with Rieslings." } },
        neighborhoodSummary: "Lodi wine trail area",
        editorialSummary: { text: "Established producer with lake views." },
      };

      const result = mapSdkPlaceToV1Place(mockSdkPlace);
      expect(result.generative_summary).toEqual({
        overview: { text: "Scenic Seneca Lake winery with Rieslings." },
      });
      expect(result.neighborhood_summary).toEqual({
        overview: { text: "Lodi wine trail area" },
      });
      expect(result.editorial_summary).toEqual({
        overview: { text: "Established producer with lake views." },
      });
    });

    it("normalizes accessibility options from JS SDK boolean properties", () => {
      const mockSdkPlace = {
        id: "ChIJ_TEST",
        accessibilityOptions: {
          hasWheelchairAccessibleEntrance: true,
          hasWheelchairAccessibleParking: true,
          hasWheelchairAccessibleRestroom: false,
          hasWheelchairAccessibleSeating: true,
        },
      };

      const result = mapSdkPlaceToV1Place(mockSdkPlace);
      expect(result.accessibility_options).toEqual({
        wheelchairAccessibleEntrance: true,
        wheelchairAccessibleParking: true,
        wheelchairAccessibleRestroom: false,
        wheelchairAccessibleSeating: true,
      });
      expect(result.accessibility_flags).toEqual(result.accessibility_options);
    });

    it("correctly determines EV charging from connectorCount or parkingOptions", () => {
      const placeWithEv = {
        id: "ChIJ_EV_1",
        evChargeOptions: { connectorCount: 4 },
      };
      expect(mapSdkPlaceToV1Place(placeWithEv).has_ev_charging).toBe(true);

      const placeWithNoEv = {
        id: "ChIJ_EV_2",
        evChargeOptions: { connectorCount: 0 },
      };
      expect(mapSdkPlaceToV1Place(placeWithNoEv).has_ev_charging).toBe(false);

      const placeWithParkingEv = {
        id: "ChIJ_EV_3",
        parkingOptions: { hasEvChargingStations: true },
      };
      expect(mapSdkPlaceToV1Place(placeWithParkingEv).has_ev_charging).toBe(true);
    });

    it("integrates cleanly with standardizeWineryData to yield a valid Winery domain object", () => {
      const mockSdkPlace = {
        id: "ChIJ_FULL_TEST",
        displayName: "Hermann J. Wiemer Vineyard",
        formattedAddress: "3962 NY-14, Dundee, NY 14837",
        location: {
          lat: () => 42.5367,
          lng: () => -76.9248,
        },
        rating: 4.9,
        userRatingCount: 320,
        allowsDogs: true,
        servesWine: true,
        isGoodForChildren: false,
        hasOutdoorSeating: true,
      };

      const v1Place = mapSdkPlaceToV1Place(mockSdkPlace);
      const winery = standardizeWineryData(v1Place);

      expect(winery).not.toBeNull();
      expect(winery?.id).toBe("ChIJ_FULL_TEST");
      expect(winery?.name).toBe("Hermann J. Wiemer Vineyard");
      expect(winery?.latitude).toBe(42.5367);
      expect(winery?.longitude).toBe(-76.9248);
      expect(winery?.allows_dogs).toBe(true);
      expect(winery?.serves_wine).toBe(true);
      expect((winery as any).lat).toBeUndefined();
      expect((winery as any).lng).toBeUndefined();
    });

    it('extracts uppercase SDK websiteURI (prioritizing websiteURI > websiteUri > website) and internationalPhoneNumber', () => {
      const primaryResult = mapSdkPlaceToV1Place({
        id: 'ChIJ_URI_1',
        displayName: 'Apple Barrel Orchards',
        websiteURI: 'https://applebarrelorchards.com',
        internationalPhoneNumber: '+1 315-536-2000',
      });

      expect(primaryResult.website).toBe('https://applebarrelorchards.com');
      expect(primaryResult.phone).toBe('+1 315-536-2000');
      expect(primaryResult.last_enriched_at).toBeNull();

      const priorityResult = mapSdkPlaceToV1Place({
        id: 'ChIJ_URI_2',
        displayName: 'Priority Winery',
        websiteURI: 'https://sdk-primary.example',
        websiteUri: 'https://rest-secondary.example',
        website: 'https://legacy.example',
      });

      expect(priorityResult.website).toBe('https://sdk-primary.example');
    });

    it('serializes prototype-getter SDK regularOpeningHours into plain JSON and emits opening_hours_status available', () => {
      function isPlainRecord(value: unknown): value is Record<string, unknown> {
        return typeof value === 'object' && value !== null && !Array.isArray(value);
      }

      class SdkOpeningHoursPointProto {
        private readonly dayValue: number;
        private readonly hourValue: number;
        private readonly minuteValue: number;

        constructor(dayValue: number, hourValue: number, minuteValue: number) {
          this.dayValue = dayValue;
          this.hourValue = hourValue;
          this.minuteValue = minuteValue;
        }

        get day(): number {
          return this.dayValue;
        }

        get hour(): number {
          return this.hourValue;
        }

        get minute(): number {
          return this.minuteValue;
        }
      }

      class SdkOpeningHoursPeriodProto {
        private readonly openPoint: SdkOpeningHoursPointProto;
        private readonly closePoint: SdkOpeningHoursPointProto;

        constructor(openPoint: SdkOpeningHoursPointProto, closePoint: SdkOpeningHoursPointProto) {
          this.openPoint = openPoint;
          this.closePoint = closePoint;
        }

        get open(): SdkOpeningHoursPointProto {
          return this.openPoint;
        }

        get close(): SdkOpeningHoursPointProto {
          return this.closePoint;
        }
      }

      class SdkOpeningHoursProto {
        get periods(): SdkOpeningHoursPeriodProto[] {
          return [
            new SdkOpeningHoursPeriodProto(
              new SdkOpeningHoursPointProto(1, 10, 0),
              new SdkOpeningHoursPointProto(1, 17, 0)
            ),
          ];
        }

        get weekdayDescriptions(): string[] {
          return ['Monday: 10:00 AM – 5:00 PM'];
        }
      }

      const protoHours = new SdkOpeningHoursProto();
      expect(Object.keys(protoHours)).toEqual([]);

      const result = mapSdkPlaceToV1Place({
        id: 'ChIJ_SDK_PROTO',
        displayName: 'Proto Hours Winery',
        location: { lat: () => 42.6, lng: () => -76.9 },
        regularOpeningHours: protoHours,
      });

      expect(result.opening_hours_status).toBe('available');
      expect(result.last_enriched_at).toBeNull();
      expect(isPlainRecord(result.opening_hours)).toBe(true);
      expect(Object.getPrototypeOf(result.opening_hours)).toBe(Object.prototype);

      const roundTripped: unknown = JSON.parse(JSON.stringify(result.opening_hours));
      expect(isPlainRecord(roundTripped)).toBe(true);
      if (isPlainRecord(roundTripped)) {
        expect(roundTripped.periods).toEqual([
          {
            open: { day: 1, hour: 10, minute: 0 },
            close: { day: 1, hour: 17, minute: 0 },
          },
        ]);
        expect(roundTripped.weekday_text ?? roundTripped.weekdayDescriptions).toEqual([
          'Monday: 10:00 AM – 5:00 PM',
        ]);
      }

      const winery = standardizeWineryData(result);
      expect(winery?.openingHours?.weekday_text).toEqual(['Monday: 10:00 AM – 5:00 PM']);
      expect(winery?.openingHours?.periods).toHaveLength(1);
    });

    it('serializes class-based SDK regularOpeningHours via toJSON when available', () => {
      function isPlainRecord(value: unknown): value is Record<string, unknown> {
        return typeof value === 'object' && value !== null && !Array.isArray(value);
      }

      class SdkOpeningHoursWithToJson {
        toJsonCalls = 0;

        toJSON(): Record<string, unknown> {
          this.toJsonCalls += 1;
          return {
            periods: [{ open: { day: 0, hour: 0, minute: 0 } }],
            weekdayDescriptions: ['Open 24 hours'],
          };
        }
      }

      const toJsonHours = new SdkOpeningHoursWithToJson();
      const result = mapSdkPlaceToV1Place({
        id: 'ChIJ_SDK_TOJSON',
        displayName: 'ToJSON Hours Winery',
        location: { lat: () => 42.6, lng: () => -76.9 },
        regularOpeningHours: toJsonHours,
      });

      expect(toJsonHours.toJsonCalls).toBeGreaterThanOrEqual(1);
      expect(Object.getPrototypeOf(result.opening_hours)).toBe(Object.prototype);

      const roundTripped: unknown = JSON.parse(JSON.stringify(result.opening_hours));
      expect(isPlainRecord(roundTripped)).toBe(true);
      if (isPlainRecord(roundTripped)) {
        expect(roundTripped.periods).toEqual([{ open: { day: 0, hour: 0, minute: 0 } }]);
        expect(roundTripped.weekday_text ?? roundTripped.weekdayDescriptions).toEqual([
          'Open 24 hours',
        ]);
      }

      expect(result.opening_hours_status).toBe('available');
      expect(result.last_enriched_at).toBeNull();
    });

    it('emits opening_hours null and opening_hours_status unlisted when hours are requested but absent or empty', () => {
      const cases: Array<Record<string, unknown>> = [
        { id: 'ChIJ_EMPTY_1', displayName: 'Omitted Hours' },
        { id: 'ChIJ_EMPTY_2', displayName: 'Null Hours', regularOpeningHours: null },
        { id: 'ChIJ_EMPTY_3', displayName: 'Empty Object Hours', regularOpeningHours: {} },
        { id: 'ChIJ_EMPTY_4', displayName: 'OpenNow Only Hours', regularOpeningHours: { open_now: true } },
        {
          id: 'ChIJ_EMPTY_5',
          displayName: 'Empty Arrays Hours',
          regularOpeningHours: { periods: [], weekdayDescriptions: [] },
        },
      ];

      for (const sdkPlace of cases) {
        const result = mapSdkPlaceToV1Place(sdkPlace);
        expect(result.opening_hours).toBeNull();
        expect(result.opening_hours_status).toBe('unlisted');
        expect(result.last_enriched_at).toBeNull();
      }
    });

    it('emits opening_hours_status null when hoursRequested is false unless valid hours are still present', () => {
      interface MapSdkPlaceOptionsInput {
        hoursRequested?: boolean;
      }

      function isPlainRecord(value: unknown): value is Record<string, unknown> {
        return typeof value === 'object' && value !== null && !Array.isArray(value);
      }

      function callMapSdkPlace(
        place: unknown,
        fallbackText: string,
        options: MapSdkPlaceOptionsInput
      ): Record<string, unknown> {
        const raw: unknown = Reflect.apply(mapSdkPlaceToV1Place, undefined, [place, fallbackText, options]);
        if (!isPlainRecord(raw)) {
          throw new Error('Expected mapSdkPlaceToV1Place to return a plain object');
        }
        return raw;
      }

      const absentResult = callMapSdkPlace(
        { id: 'ChIJ_NO_REQ_1', displayName: 'Unrequested Absent' },
        '',
        { hoursRequested: false }
      );
      expect(absentResult.opening_hours).toBeNull();
      expect(absentResult.opening_hours_status).toBeNull();
      expect(absentResult.last_enriched_at).toBeNull();

      const emptyResult = callMapSdkPlace(
        { id: 'ChIJ_NO_REQ_2', displayName: 'Unrequested Empty', regularOpeningHours: { open_now: false } },
        '',
        { hoursRequested: false }
      );
      expect(emptyResult.opening_hours).toBeNull();
      expect(emptyResult.opening_hours_status).toBeNull();

      const validResult = callMapSdkPlace(
        {
          id: 'ChIJ_NO_REQ_3',
          displayName: 'Unrequested With Valid Hours',
          regularOpeningHours: { weekdayDescriptions: ['Fri: 11:00 AM – 6:00 PM'] },
        },
        '',
        { hoursRequested: false }
      );
      expect(validResult.opening_hours_status).toBe('available');
      expect(isPlainRecord(validResult.opening_hours)).toBe(true);
    });
  });
});

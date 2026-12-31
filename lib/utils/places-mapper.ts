import type {
  OpeningHours,
  OpeningHoursPeriod,
  OpeningHoursPoint,
  OpeningHoursStatus,
} from '@/lib/types';

export interface MapSdkPlaceOptions {
  hoursRequested?: boolean;
}

function isObjectLike(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function readStringProp(obj: Record<string, unknown>, key: string): string | null {
  const value = obj[key];
  return typeof value === 'string' && value.trim().length > 0 ? value : null;
}

function extractCoordinate(container: unknown, fnKey: string, numKeys: readonly string[]): number | null {
  if (!isObjectLike(container)) {
    return null;
  }
  const fnValue = container[fnKey];
  if (typeof fnValue === 'function') {
    const result: unknown = Reflect.apply(fnValue, container, []);
    if (typeof result === 'number' && Number.isFinite(result)) {
      return result;
    }
  }
  for (const key of numKeys) {
    const raw = container[key];
    if (typeof raw === 'number' && Number.isFinite(raw)) {
      return raw;
    }
  }
  return null;
}

/**
 * Defensively extracts latitude from various Google Place / SDK object shapes.
 */
export function extractLatitude(place: unknown): number {
  if (!isObjectLike(place)) {
    return 0;
  }
  const fromLocation = extractCoordinate(place['location'], 'lat', ['latitude', 'lat']);
  if (fromLocation !== null) {
    return fromLocation;
  }
  const geometry = place['geometry'];
  if (isObjectLike(geometry)) {
    const fromGeometry = extractCoordinate(geometry['location'], 'lat', ['latitude', 'lat']);
    if (fromGeometry !== null) {
      return fromGeometry;
    }
  }
  if (place['latitude'] !== undefined && place['latitude'] !== null) {
    return Number(place['latitude']);
  }
  if (place['lat'] !== undefined && place['lat'] !== null) {
    return Number(place['lat']);
  }
  return 0;
}

/**
 * Defensively extracts longitude from various Google Place / SDK object shapes.
 */
export function extractLongitude(place: unknown): number {
  if (!isObjectLike(place)) {
    return 0;
  }
  const fromLocation = extractCoordinate(place['location'], 'lng', ['longitude', 'lng']);
  if (fromLocation !== null) {
    return fromLocation;
  }
  const geometry = place['geometry'];
  if (isObjectLike(geometry)) {
    const fromGeometry = extractCoordinate(geometry['location'], 'lng', ['longitude', 'lng']);
    if (fromGeometry !== null) {
      return fromGeometry;
    }
  }
  if (place['longitude'] !== undefined && place['longitude'] !== null) {
    return Number(place['longitude']);
  }
  if (place['lng'] !== undefined && place['lng'] !== null) {
    return Number(place['lng']);
  }
  if (place['long'] !== undefined && place['long'] !== null) {
    return Number(place['long']);
  }
  return 0;
}

/**
 * Normalizes summary objects (generative, neighborhood, editorial) into { overview: { text: string } }.
 */
function extractSummary(summary: unknown): { overview: { text: string } } | null {
  if (!summary) {
    return null;
  }
  if (typeof summary === 'string') {
    return { overview: { text: summary } };
  }
  if (!isObjectLike(summary)) {
    return null;
  }
  const overview = summary['overview'];
  if (isObjectLike(overview) && typeof overview['text'] === 'string' && overview['text'].length > 0) {
    return { overview: { text: overview['text'] } };
  }
  if (typeof summary['text'] === 'string' && summary['text'].length > 0) {
    return { overview: { text: summary['text'] } };
  }
  return null;
}

function serializeSdkOpeningHoursPoint(rawPoint: unknown): OpeningHoursPoint | null {
  if (!isObjectLike(rawPoint)) {
    return null;
  }
  const day = rawPoint['day'];
  if (typeof day !== 'number' || !Number.isInteger(day) || day < 0 || day > 6) {
    return null;
  }
  const point: OpeningHoursPoint = { day };
  const hour = rawPoint['hour'];
  if (typeof hour === 'number' && Number.isFinite(hour)) {
    point.hour = hour;
  }
  const minute = rawPoint['minute'];
  if (typeof minute === 'number' && Number.isFinite(minute)) {
    point.minute = minute;
  }
  const time = rawPoint['time'];
  if (typeof time === 'string') {
    point.time = time;
  }
  return point;
}

function serializeSdkOpeningHours(rawHours: unknown): OpeningHours | null {
  if (!isObjectLike(rawHours)) {
    return null;
  }

  let candidate: Record<string, unknown> = rawHours;
  const toJson = rawHours['toJSON'];
  if (typeof toJson === 'function') {
    try {
      const serialized: unknown = Reflect.apply(toJson, rawHours, []);
      if (isObjectLike(serialized)) {
        candidate = serialized;
      }
    } catch {}
  }

  const periods: OpeningHoursPeriod[] = [];
  const rawPeriods = candidate['periods'];
  if (Array.isArray(rawPeriods)) {
    for (const rawPeriod of rawPeriods) {
      if (!isObjectLike(rawPeriod)) {
        continue;
      }
      const openPoint = serializeSdkOpeningHoursPoint(rawPeriod['open']);
      if (!openPoint) {
        continue;
      }

      const period: OpeningHoursPeriod = { open: openPoint };
      const rawClose = rawPeriod['close'];
      if (rawClose === null) {
        period.close = null;
      } else if (rawClose !== undefined) {
        const closePoint = serializeSdkOpeningHoursPoint(rawClose);
        if (!closePoint) {
          continue;
        }
        period.close = closePoint;
      }
      periods.push(period);
    }
  }

  const weekdayLines: string[] = [];
  const rawWeekday =
    candidate['weekdayDescriptions'] ??
    candidate['weekday_text'] ??
    candidate['weekday_descriptions'];
  if (Array.isArray(rawWeekday)) {
    for (const line of rawWeekday) {
      if (typeof line === 'string' && line.trim().length > 0) {
        weekdayLines.push(line);
      }
    }
  }

  let openNow: boolean | undefined;
  if (typeof candidate['open_now'] === 'boolean') {
    openNow = candidate['open_now'];
  } else if (typeof candidate['openNow'] === 'boolean') {
    openNow = candidate['openNow'];
  }

  if (periods.length === 0 && weekdayLines.length === 0) {
    return null;
  }

  const result: OpeningHours = {};
  if (periods.length > 0) {
    result.periods = periods;
  }
  if (weekdayLines.length > 0) {
    result.weekday_text = weekdayLines;
  }
  if (openNow !== undefined) {
    result.open_now = openNow;
  }
  return result;
}

function readPositiveNumber(obj: Record<string, unknown>, primaryKey: string, fallbackKey: string): number | null {
  const primary = obj[primaryKey];
  if (typeof primary === 'number' && primary > 0) {
    return primary;
  }
  const fallback = obj[fallbackKey];
  if (typeof fallback === 'number' && fallback > 0) {
    return fallback;
  }
  return null;
}

/**
 * Pure function mapping Google Places SDK Place object to an intermediate
 * V1 place representation compatible with `standardizeWineryData`.
 */
export function mapSdkPlaceToV1Place(
  place: unknown,
  fallbackText = '',
  options?: MapSdkPlaceOptions
): Record<string, unknown> {
  if (!isObjectLike(place)) {
    return {};
  }

  const displayName = place['displayName'];
  let displayNameText = '';
  if (typeof displayName === 'string') {
    displayNameText = displayName;
  } else if (isObjectLike(displayName) && typeof displayName['text'] === 'string') {
    displayNameText = displayName['text'];
  }

  const name = displayNameText || readStringProp(place, 'name') || fallbackText || '';

  const phone =
    readStringProp(place, 'nationalPhoneNumber') ??
    readStringProp(place, 'internationalPhoneNumber') ??
    readStringProp(place, 'international_phone_number') ??
    readStringProp(place, 'phone');

  const website =
    readStringProp(place, 'websiteURI') ??
    readStringProp(place, 'websiteUri') ??
    readStringProp(place, 'website');

  const hoursRequested = options?.hoursRequested ?? true;
  const rawHours = place['regularOpeningHours'] ?? place['opening_hours'];
  const openingHours = serializeSdkOpeningHours(rawHours);
  let openingHoursStatus: OpeningHoursStatus | null = null;
  if (openingHours !== null) {
    openingHoursStatus = 'available';
  } else if (hoursRequested) {
    openingHoursStatus = 'unlisted';
  }

  const v1Place: Record<string, unknown> = {
    google_place_id: place['id'] ?? place['place_id'],
    name,
    address:
      readStringProp(place, 'formattedAddress') ??
      readStringProp(place, 'formatted_address') ??
      readStringProp(place, 'address') ??
      '',
    latitude: extractLatitude(place),
    longitude: extractLongitude(place),
    phone,
    website,
    google_rating: readPositiveNumber(place, 'rating', 'google_rating'),
    user_rating_count: readPositiveNumber(place, 'userRatingCount', 'user_rating_count'),
    allows_dogs: place['allowsDogs'] ?? place['allows_dogs'] ?? null,
    serves_wine: place['servesWine'] ?? place['serves_wine'] ?? null,
    good_for_children:
      place['isGoodForChildren'] ??
      place['goodForChildren'] ??
      place['good_for_children'] ??
      null,
    outdoor_seating:
      place['hasOutdoorSeating'] ??
      place['outdoorSeating'] ??
      place['outdoor_seating'] ??
      null,
    enrichment_tier: 'enriched',
    last_enriched_at: null,
    opening_hours: openingHours,
    opening_hours_status: openingHoursStatus,
  };

  // Photo references
  const photos = place['photos'];
  if (Array.isArray(photos) && photos.length > 0) {
    const photoNames: string[] = [];
    for (const photo of photos) {
      if (isObjectLike(photo) && typeof photo['name'] === 'string') {
        photoNames.push(photo['name']);
      }
    }
    if (photoNames.length > 0) {
      v1Place['primary_photo_reference'] = photoNames[0];
      v1Place['photo_references'] = photoNames;
    }
  }

  // Summaries
  const genSummary = extractSummary(place['generativeSummary'] ?? place['generative_summary']);
  if (genSummary) {
    v1Place['generative_summary'] = genSummary;
  }

  const neighSummary = extractSummary(place['neighborhoodSummary'] ?? place['neighborhood_summary']);
  if (neighSummary) {
    v1Place['neighborhood_summary'] = neighSummary;
  }

  const editSummary = extractSummary(place['editorialSummary'] ?? place['editorial_summary']);
  if (editSummary) {
    v1Place['editorial_summary'] = editSummary;
  }

  // Parking & EV charging
  const parkingOptions = place['parkingOptions'] ?? place['parking_options'];
  if (parkingOptions) {
    v1Place['parking_options'] = parkingOptions;
  }

  const evChargeOptions = place['evChargeOptions'] ?? place['ev_charge_options'];
  if (isObjectLike(evChargeOptions)) {
    v1Place['ev_charge_options'] = evChargeOptions;
    const connectorCount = typeof evChargeOptions['connectorCount'] === 'number'
      ? evChargeOptions['connectorCount']
      : 0;
    v1Place['has_ev_charging'] = connectorCount > 0;
  } else if (
    isObjectLike(place['parkingOptions']) &&
    place['parkingOptions']['hasEvChargingStations'] !== undefined
  ) {
    v1Place['has_ev_charging'] = place['parkingOptions']['hasEvChargingStations'];
  } else if (place['has_ev_charging'] !== undefined) {
    v1Place['has_ev_charging'] = place['has_ev_charging'];
  }

  // Accessibility (map JS SDK `has*` to REST/standard `wheelchairAccessible*`)
  const acc = place['accessibilityOptions'] ?? place['accessibility_options'];
  if (isObjectLike(acc)) {
    const accessibilityOptions = {
      wheelchairAccessibleEntrance:
        acc['hasWheelchairAccessibleEntrance'] ?? acc['wheelchairAccessibleEntrance'] ?? null,
      wheelchairAccessibleParking:
        acc['hasWheelchairAccessibleParking'] ?? acc['wheelchairAccessibleParking'] ?? null,
      wheelchairAccessibleRestroom:
        acc['hasWheelchairAccessibleRestroom'] ?? acc['wheelchairAccessibleRestroom'] ?? null,
      wheelchairAccessibleSeating:
        acc['hasWheelchairAccessibleSeating'] ?? acc['wheelchairAccessibleSeating'] ?? null,
    };
    v1Place['accessibility_options'] = accessibilityOptions;
    v1Place['accessibility_flags'] = accessibilityOptions;
  }

  // Reviews
  if (place['reviews']) {
    v1Place['reviews'] = place['reviews'];
  }

  return v1Place;
}

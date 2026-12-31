import type { Request } from '@playwright/test';
import { test, expect } from './utils';
import {
  login,
  clearServiceWorkers,
  openWineryModalState,
  closeWineryModal,
} from './helpers';
import { GooglePlaceId, toGooglePlaceId } from '@/lib/types';

function requirePlaceId(raw: string): GooglePlaceId {
  const id = toGooglePlaceId(raw);
  if (!id) {
    throw new Error(`Invalid test placeId: ${raw}`);
  }
  return id;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function extractPlaceIdFromBody(rawBody: string | null): string | null {
  if (!rawBody) {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(rawBody);
    if (isRecord(parsed) && typeof parsed['placeId'] === 'string') {
      return parsed['placeId'];
    }
  } catch {}
  return null;
}

test.describe('Winery Operational Hours Resilience & PWA Hydration Suite', () => {
  test.beforeEach(async ({ page, user, mockMaps }) => {
    await clearServiceWorkers(page);
    await page.addInitScript(() => {
      window._E2E_SKIP_DETAILS_MOCK = true;
    });
    await mockMaps.initDefaultMocks({ currentUserId: user.id });
    await login(page, user.email, user.password, { skipMapReady: true });
  });

  test.describe('Desktop Modal Tri-State Operational Hours & Fallbacks', () => {
    test('renders "Hours Unavailable" without defaulting to "Closed" when opening_hours is null', async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 900 });

      const wineryWithoutHours = {
        id: 2988,
        google_place_id: 'place_2988_resilience',
        name: "Anyela's Vineyards (Resilience Test)",
        address: '2433 W Lake Rd, Skaneateles, NY',
        latitude: 42.89,
        longitude: -76.41,
        rating: 4.6,
        user_rating_count: 85,
        website: null,
        opening_hours: null,
        enrichment_tier: 'basic',
      };

      await openWineryModalState(page, wineryWithoutHours);

      const dialog = page.getByTestId('winery-modal-dialog');
      await expect(dialog).toBeVisible();

      // Invariant: Missing hours must render "Hours Unavailable" and NEVER "Closed" or "Open Now"
      await expect(dialog.getByText('Hours Unavailable')).toBeVisible();
      await expect(dialog.getByText('Open Now')).not.toBeVisible();
      await expect(dialog.getByText('Closed', { exact: true })).not.toBeVisible();

      // No broken toggle or website fallback link when website is null
      await expect(dialog.getByTestId('hours-toggle')).not.toBeVisible();
      await expect(dialog.getByTestId('schedule-fallback-website')).not.toBeVisible();
    });

    test('renders direct website link fallback when opening_hours is null and website is present', async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 900 });

      const wineryWithWebsiteFallback = {
        id: 2989,
        google_place_id: 'place_2989_website_fallback',
        name: 'Six Eighty Cellars (Fallback Test)',
        address: '3050 Swick Rd, Ovid, NY',
        latitude: 42.66,
        longitude: -76.82,
        rating: 4.7,
        website: 'https://sixeightycellars.com',
        opening_hours: null,
        enrichment_tier: 'basic',
      };

      await openWineryModalState(page, wineryWithWebsiteFallback);

      const dialog = page.getByTestId('winery-modal-dialog');
      await expect(dialog).toBeVisible();

      await expect(dialog.getByText('Hours Unavailable')).toBeVisible();
      const websiteLink = dialog.getByTestId('schedule-fallback-website');
      await expect(websiteLink).toBeVisible();
      await expect(websiteLink).toHaveAttribute('href', 'https://sixeightycellars.com');
    });

    test('renders "Open Now" and "Open 24 hours" for 24/7 periods-only schedule without contradictory website fallback', async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 900 });

      const periodsOnlyWinery = {
        id: 2995,
        google_place_id: 'place_2995_247_periods',
        name: 'Always Open Vineyard',
        address: '2400 Lakeside Dr, Geneva, NY',
        latitude: 42.85,
        longitude: -76.96,
        website: 'https://alwaysopenwinery.com',
        opening_hours: {
          periods: [{ open: { day: 0, hour: 0, minute: 0 } }],
        },
        opening_hours_status: 'available',
        enrichment_tier: 'enriched',
      };

      await openWineryModalState(page, periodsOnlyWinery);

      const dialog = page.getByTestId('winery-modal-dialog');
      await expect(dialog).toBeVisible();
      await expect(dialog.getByText('Open Now')).toBeVisible();
      await expect(dialog.getByText('Open 24 hours')).toBeVisible();
      await expect(dialog.getByTestId('schedule-fallback-website')).not.toBeVisible();
      await expect(dialog.getByTestId('hours-toggle')).not.toBeVisible();
    });
  });

  test.describe('Mobile Drawer Tri-State Operational Hours & Peek Badge', () => {
    test.use({ viewport: { width: 375, height: 812 } });

    test('renders peek status badge as "⚪ HOURS UNAVAILABLE" and not "🔴 CLOSED" when hours are null', async ({ page }) => {
      await expect(page.getByTestId('mobile-nav-bar')).toBeVisible();

      const mobileWinery = {
        id: 2990,
        google_place_id: 'place_2990_mobile_null',
        name: 'Silent Valley Cellars (Mobile Test)',
        address: '1000 Secret Hollow Rd, Hammondsport, NY',
        latitude: 42.45,
        longitude: -77.2,
        opening_hours: null,
        enrichment_tier: 'basic',
      };

      await openWineryModalState(page, mobileWinery);

      const drawer = page.getByTestId('winery-modal-drawer');
      await expect(drawer).toBeVisible({ timeout: 15000 });

      // Invariant: Mobile peek status tag must show "⚪ HOURS UNAVAILABLE"
      const peekBadge = page.getByTestId('peek-open-status-tag');
      await expect(peekBadge).toBeVisible();
      await expect(peekBadge).toHaveText('⚪ HOURS UNAVAILABLE');
      await expect(peekBadge).not.toHaveText(/🔴 CLOSED/);
      await expect(peekBadge).not.toHaveText(/🟢 OPEN NOW/);
    });

    test('renders animated skeleton pill in mobile peek badge when loading state is active', async ({ page }) => {
      await expect(page.getByTestId('mobile-nav-bar')).toBeVisible();

      const loadingWinery = {
        id: 2991,
        google_place_id: 'place_2991_loading',
        name: 'Loading Vineyard',
        address: '500 Scenic Trail, Geneva, NY',
        latitude: 42.87,
        longitude: -76.98,
        opening_hours: null,
      };

      // Set loading state in UI/winery store before opening
      await page.evaluate((winery) => {
        window.useWineryDataStore?.getState().upsertWinery(winery as any);
        window.useWineryDataStore?.setState({ loadingWineryId: String(winery.id) });
        window.useUIStore?.getState().openWineryModal(String(winery.id));
      }, loadingWinery);

      const drawer = page.getByTestId('winery-modal-drawer');
      await expect(drawer).toBeVisible({ timeout: 15000 });

      // Invariant: When loading, drawer peek badge displays skeleton
      const skeletonPill = page.getByTestId('peek-status-skeleton');
      await expect(skeletonPill).toBeVisible();
    });
  });

  test.describe('Decoupled Hydration & Dynamic Operational Hours Arrival', () => {
    test('renders cached content immediately and dynamically transitions from "Hours Unavailable" to "Open Now" with weekly hours on enrichment', async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 900 });

      const initialWinery = {
        id: 2992,
        google_place_id: 'place_2992_transition',
        name: 'Transition Test Cellars',
        address: '100 Riesling Way, Dundee, NY',
        latitude: 42.52,
        longitude: -76.95,
        rating: 4.8,
        opening_hours: null,
        enrichment_tier: 'basic',
      };

      await openWineryModalState(page, initialWinery);

      const dialog = page.getByTestId('winery-modal-dialog');
      await expect(dialog).toBeVisible();
      await expect(dialog.getByText('Hours Unavailable')).toBeVisible();

      // Simulate background enrichment arrival
      await page.evaluate(() => {
        window.useWineryDataStore?.getState().upsertWinery({
          id: 'place_2992_transition',
          google_place_id: 'place_2992_transition',
          name: 'Transition Test Cellars',
          address: '100 Riesling Way, Dundee, NY',
          latitude: 42.52,
          longitude: -76.95,
          rating: 4.8,
          enrichment_tier: 'enriched',
          opening_hours: {
            open_now: true,
            periods: [
              {
                open: { day: 0, hour: 0, minute: 0 },
              },
            ],
            weekday_text: [
              'Monday: 10:00 AM – 5:00 PM',
              'Tuesday: 10:00 AM – 5:00 PM',
              'Wednesday: 10:00 AM – 5:00 PM',
              'Thursday: 10:00 AM – 5:00 PM',
              'Friday: 10:00 AM – 5:00 PM',
              'Saturday: 10:00 AM – 6:00 PM',
              'Sunday: 11:00 AM – 5:00 PM',
            ],
          },
        } as any);
      });

      // Assert dynamic UI transition to "Open Now" and hours toggle becoming visible
      await expect(dialog.getByText('Open Now')).toBeVisible();
      await expect(dialog.getByTestId('hours-toggle')).toBeVisible();
    });
  });

  test.describe('Tri-State Unlisted Caching & Deadlocked Auto-Heal Transitions (Issue #75)', () => {
    const rpcCorsHeaders = {
      'Cache-Control': 'no-store, no-cache, must-revalidate',
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'POST, GET, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type, Authorization, x-client-info, apikey, x-total-count, x-skip-sw-interception',
      'Access-Control-Max-Age': '86400',
    };

    test('displays "Hours Unavailable" and website fallback for confirmed unlisted enriched winery without redundant get-winery-details calls', async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 900 });

      const huntPlaceId = requirePlaceId('ChIJ6YT9okj90IkRkH1JaQGwtzw');
      const lastEnrichedAt = new Date().toISOString();
      const huntCountryWinery = {
        id: 2993,
        google_place_id: huntPlaceId,
        name: 'Hunt Country Vineyards',
        address: '4021 Italy Hill Rd, Branchport, NY 14418',
        latitude: 42.6088,
        longitude: -77.1526,
        rating: 4.7,
        user_rating_count: 340,
        website: 'https://huntcountryvineyards.com',
        opening_hours: null,
        opening_hours_status: 'unlisted',
        enrichment_tier: 'enriched',
        last_enriched_at: lastEnrichedAt,
        generative_summary: 'Historic family-owned Finger Lakes winery known for ice wine and sustainability.',
        vibe_tags: ['Family-Owned', 'Sustainable'],
        reviews: [],
      };

      // Isolate get_winery_details_by_id so FavoritesHandler's default MOCK_MARKERS[0]
      // fallback does not strip opening_hours_status: 'unlisted' on DB check
      // (parseReviewsJson([]) returns null on client cache, so ensureWineryDetails checks the DB RPC).
      await page.route(/rpc\/get_winery_details_by_id/, async (route) => {
        const req = route.request();
        if (req.method() === 'OPTIONS') {
          await route.fallback();
          return;
        }
        let targetWineryId: unknown = null;
        const rawBody = req.postData();
        if (rawBody) {
          try {
            const parsed: unknown = JSON.parse(rawBody);
            if (isRecord(parsed)) {
              targetWineryId = parsed['p_winery_id'];
            }
          } catch {}
        }
        if (targetWineryId === 2993) {
          await route.fulfill({
            status: 200,
            contentType: 'application/json',
            headers: rpcCorsHeaders,
            body: JSON.stringify([
              {
                id: 2993,
                google_place_id: huntPlaceId,
                name: 'Hunt Country Vineyards',
                address: '4021 Italy Hill Rd, Branchport, NY 14418',
                latitude: 42.6088,
                longitude: -77.1526,
                google_rating: 4.7,
                user_rating_count: 340,
                website: 'https://huntcountryvineyards.com',
                opening_hours: null,
                opening_hours_status: 'unlisted',
                enrichment_tier: 'enriched',
                last_enriched_at: lastEnrichedAt,
                generative_summary: 'Historic family-owned Finger Lakes winery known for ice wine and sustainability.',
                vibe_tags: ['Family-Owned', 'Sustainable'],
                reviews: [],
                visits: [],
                trip_info: [],
                is_favorite: false,
                on_wishlist: false,
                user_visited: false,
              },
            ]),
          });
          return;
        }
        await route.fallback();
      });

      const detailsRequests: string[] = [];
      const onRequest = (req: Request) => {
        if (req.method() === 'POST' && req.url().includes('/functions/v1/get-winery-details')) {
          const requestedPlaceId = extractPlaceIdFromBody(req.postData());
          if (requestedPlaceId) {
            detailsRequests.push(requestedPlaceId);
          }
        }
      };

      page.on('request', onRequest);
      try {
        await openWineryModalState(page, huntCountryWinery);
        await page.evaluate(async (placeId) => {
          await window.useWineryDataStore?.getState().ensureWineryDetails(placeId);
        }, huntPlaceId);

        const dialog = page.getByTestId('winery-modal-dialog');
        await expect(dialog).toBeVisible();
        await expect(dialog.getByText('Hours Unavailable')).toBeVisible();
        await expect(dialog.getByText('Closed', { exact: true })).not.toBeVisible();
        await expect(dialog.getByText('Open Now')).not.toBeVisible();
        await expect(dialog.getByTestId('schedule-fallback-website')).toBeVisible();
        await expect(dialog.getByTestId('schedule-fallback-website')).toHaveAttribute(
          'href',
          'https://huntcountryvineyards.com'
        );
        await expect(dialog.getByTestId('hours-toggle')).not.toBeVisible();
        expect(detailsRequests).toHaveLength(0);

        await closeWineryModal(page);

        await openWineryModalState(page, huntPlaceId);
        await page.evaluate(async (placeId) => {
          await window.useWineryDataStore?.getState().ensureWineryDetails(placeId);
        }, huntPlaceId);

        await expect(dialog).toBeVisible();
        await expect(dialog.getByText('Hours Unavailable')).toBeVisible();
        await expect(dialog.getByTestId('schedule-fallback-website')).toBeVisible();
        expect(detailsRequests).toHaveLength(0);
      } finally {
        page.off('request', onRequest);
        await page.unroute(/rpc\/get_winery_details_by_id/);
      }
    });

    test('auto-heals legacy deadlocked enriched winery via get-winery-details and transitions to "Open Now" with weekly hours', async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 900 });

      const deadlockedPlaceId = requirePlaceId('ChIJQ_IxOxTk0IkRWI6QW8-DdF0');
      const lastEnrichedAt = new Date().toISOString();
      const deadlockedWinery = {
        id: 2994,
        google_place_id: deadlockedPlaceId,
        name: 'Apple Barrel Orchards and Cidery',
        address: '2673 NY-14, Penn Yan, NY 14527',
        latitude: 42.6606,
        longitude: -76.9689,
        rating: 4.8,
        user_rating_count: 145,
        website: 'https://applebarrelorchards.com',
        opening_hours: null,
        opening_hours_status: null,
        enrichment_tier: 'enriched',
        last_enriched_at: lastEnrichedAt,
        generative_summary: 'Scenic orchard cidery overlooking Seneca Lake.',
        vibe_tags: ['Scenic', 'Cider'],
        reviews: [],
      };

      await page.route(/rpc\/get_winery_details_by_id/, async (route) => {
        const req = route.request();
        if (req.method() === 'OPTIONS') {
          await route.fallback();
          return;
        }
        let targetWineryId: unknown = null;
        const rawBody = req.postData();
        if (rawBody) {
          try {
            const parsed: unknown = JSON.parse(rawBody);
            if (isRecord(parsed)) {
              targetWineryId = parsed['p_winery_id'];
            }
          } catch {}
        }
        if (targetWineryId === 2994) {
          await route.fulfill({
            status: 200,
            contentType: 'application/json',
            headers: rpcCorsHeaders,
            body: JSON.stringify([
              {
                id: 2994,
                google_place_id: deadlockedPlaceId,
                name: 'Apple Barrel Orchards and Cidery',
                address: '2673 NY-14, Penn Yan, NY 14527',
                latitude: 42.6606,
                longitude: -76.9689,
                google_rating: 4.8,
                user_rating_count: 145,
                website: 'https://applebarrelorchards.com',
                opening_hours: null,
                opening_hours_status: null,
                enrichment_tier: 'enriched',
                last_enriched_at: lastEnrichedAt,
                generative_summary: 'Scenic orchard cidery overlooking Seneca Lake.',
                vibe_tags: ['Scenic', 'Cider'],
                reviews: [],
                visits: [],
                trip_info: [],
                is_favorite: false,
                on_wishlist: false,
                user_visited: false,
              },
            ]),
          });
          return;
        }
        await route.fallback();
      });

      const detailsRequests: string[] = [];
      const onRequest = (req: Request) => {
        if (req.method() === 'POST' && req.url().includes('/functions/v1/get-winery-details')) {
          const requestedPlaceId = extractPlaceIdFromBody(req.postData());
          if (requestedPlaceId) {
            detailsRequests.push(requestedPlaceId);
          }
        }
      };

      page.on('request', onRequest);
      try {
        await openWineryModalState(page, deadlockedWinery);

        const dialog = page.getByTestId('winery-modal-dialog');
        await expect(dialog).toBeVisible();
        await expect(dialog.getByText('Hours Unavailable')).toBeVisible();

        await page.evaluate(async (placeId) => {
          await window.useWineryDataStore?.getState().ensureWineryDetails(placeId);
        }, deadlockedPlaceId);

        expect(detailsRequests).toContain('ChIJQ_IxOxTk0IkRWI6QW8-DdF0');
        await expect(dialog.getByText('Open Now')).toBeVisible();
        await expect(dialog.getByTestId('hours-toggle')).toBeVisible();
        await expect(dialog.getByTestId('schedule-fallback-website')).not.toBeVisible();

        await dialog.getByTestId('hours-toggle').click();
        await expect(dialog.getByText('Weekly Hours')).toBeVisible();
      } finally {
        page.off('request', onRequest);
        await page.unroute(/rpc\/get_winery_details_by_id/);
      }
    });
  });
});

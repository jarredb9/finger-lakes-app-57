/** @jest-environment jsdom */
import { createClient, SupabaseClient } from '@supabase/supabase-js';
import * as dotenv from 'dotenv';
import path from 'path';
import { createMockWinery, createMockVisit } from '@/lib/test-utils/fixtures';
import { getTodayLocal } from '@/lib/utils';
import { TripService } from '@/lib/services/tripService';
import { createClient as createBrowserClient } from '@/utils/supabase/client';

jest.mock('@/utils/supabase/client', () => ({
  createClient: jest.fn(),
}));

// Load env vars immediately at the top of the file
// In CI, .env.local won't exist, so we use the provided process.env
const envPath = path.resolve(process.cwd(), '.env.local');
dotenv.config({ path: envPath });

// Increase timeout for remote integration tests
jest.setTimeout(15000);

// Integration test for Supabase RPCs
// These tests run against the live Supabase instance.
// They use authenticated clients to properly test logic that relies on auth.uid().

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
const serviceRoleKey = process.env.SUPABASE_SERVICE_ROLE_KEY;

if (!supabaseUrl || !anonKey || !serviceRoleKey) {
    throw new Error('Supabase RPC Integration tests failed to start: Missing credentials in process.env');
}

// Admin client for setup/teardown
const adminClient = createClient(supabaseUrl, serviceRoleKey);

describe('Supabase RPC Integration Tests', () => {
    let user1: { id: string; email: string; client: SupabaseClient };
    let user2: { id: string; email: string; client: SupabaseClient };
    let user3: { id: string; email: string; client: SupabaseClient };
    const createdWineryIds: string[] = [];

    const createAuthenticatedUser = async () => {
      const email = `rpc-test-${crypto.randomUUID()}@example.com`;
      const password = crypto.randomUUID();
      
      // 1. Create user via admin
      const { data: { user }, error: createError } = await adminClient.auth.admin.createUser({
        email,
        password,
        email_confirm: true
      });
      if (createError || !user) throw createError;

      // 2. Create client and sign in with persistence disabled to avoid sharing state
      const client = createClient(supabaseUrl!, anonKey!, {
        auth: { persistSession: false }
      });
      const { error: signInError } = await client.auth.signInWithPassword({ email, password });
      if (signInError) throw signInError;

      // Verify identity
      const { data: { user: identifiedUser } } = await client.auth.getUser();
      if (identifiedUser?.id !== user.id) throw new Error("Identity mismatch after sign-in");

      return { id: user.id, email, client };
    };

    beforeAll(async () => {
      user1 = await createAuthenticatedUser();
      user2 = await createAuthenticatedUser();
      user3 = await createAuthenticatedUser();
    });

    afterAll(async () => {
      if (user1) await adminClient.auth.admin.deleteUser(user1.id);
      if (user2) await adminClient.auth.admin.deleteUser(user2.id);
      if (user3) await adminClient.auth.admin.deleteUser(user3.id);
      
      if (createdWineryIds.length > 0) {
        await adminClient.from('wineries').delete().in('google_place_id', createdWineryIds);
      }
    });

    describe('Trip Management RPCs', () => {
      it('should create a trip with a winery atomically using create_trip_with_winery', async () => {
        const { data: tripData, error: tripError } = await user1.client.rpc('create_trip_with_winery', {
          p_trip_name: 'Solo Trip',
          p_trip_date: new Date().toISOString().split('T')[0],
          p_winery_data: {
            id: `mock-winery-${crypto.randomUUID()}`,
            name: 'Solo Winery',
            address: '456 Solo St',
            lat: 43.0,
            lng: -77.5,
            rating: 4.0
          }
        });
        expect(tripError).toBeNull();
        expect(tripData).toHaveProperty('trip_id');
      });

      it('should allow trip members from trip_members table to fetch details via get_trip_details', async () => {
        // Ensure user1 and user2 are accepted mutual friends for the shared trip
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        await adminClient.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'accepted'
        });

        // 1. User 1 creates a trip and includes User 2 as a member atomically
        const { data: tripData, error: tripError } = await user1.client.rpc('create_trip_with_winery', {
          p_trip_name: 'Shared Trip',
          p_trip_date: new Date().toISOString().split('T')[0],
          p_winery_data: {
            id: `mock-winery-${crypto.randomUUID()}`,
            name: 'Test Winery',
            address: '123 Test St',
            lat: 42.5,
            lng: -77.0,
            rating: 4.5
          },
          p_members: [user1.id, user2.id] // Atomic addition of member
        });
        expect(tripError).toBeNull();
        const tripId = tripData.trip_id;

        // 2. User 2 attempts to fetch trip details
        const { data: details, error: detailsError } = await user2.client.rpc('get_trip_details', {
          p_trip_id: tripId
        });

        expect(detailsError).toBeNull();
        expect(details).not.toBeNull();
        expect(details.id).toBe(tripId);

        // Teardown friendship and trip
        await adminClient.from('trips').delete().eq('id', tripId);
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
      });

      it('should persist numeric coordinates when add_winery_to_trip is called with latitude and longitude keys (without lat/lng)', async () => {
        // 1. Create a base trip with user1 and register base winery for teardown
        const basePlaceId = `mock-winery-base-${crypto.randomUUID()}`;
        createdWineryIds.push(basePlaceId);
        const { data: tripData, error: tripError } = await user1.client.rpc('create_trip_with_winery', {
          p_trip_name: 'Coord Test Trip',
          p_trip_date: getTodayLocal(),
          p_winery_data: {
            id: basePlaceId,
            name: 'Base Winery',
            address: '100 Base Way',
            lat: 42.5,
            lng: -76.9,
            rating: 4.5
          }
        });
        expect(tripError).toBeNull();
        const tripId = tripData.trip_id;

        // 2. Call add_winery_to_trip using standardized latitude / longitude keys (NO lat/lng keys)
        const wineryPlaceId = `mock-winery-coord-${crypto.randomUUID()}`;
        createdWineryIds.push(wineryPlaceId);
        const wineryData = {
          id: wineryPlaceId,
          name: 'Standardized Coord Winery',
          address: '200 Finger Lakes Rd',
          latitude: 42.7485,
          longitude: -76.8921,
          phone: '555-123-4567',
          website: 'https://example.com',
          rating: 4.8
        };

        const { data: addData, error: addError } = await user1.client.rpc('add_winery_to_trip', {
          p_trip_id: tripId,
          p_winery_data: wineryData,
          p_notes: 'Stop 2 via standardized coordinates'
        });

        expect(addError).toBeNull();
        expect(addData).toHaveProperty('success', true);
        expect(addData).toHaveProperty('winery_id');
        const wineryId = addData.winery_id;

        // 3. Inspect public.wineries - must persist numeric coordinates rather than NULL
        const { data: wineryRecord, error: wineryError } = await adminClient
          .from('wineries')
          .select('id, google_place_id, name, latitude, longitude')
          .eq('id', wineryId)
          .single();

        expect(wineryError).toBeNull();
        expect(wineryRecord).not.toBeNull();
        expect(wineryRecord!.latitude).toBe(42.7485);
        expect(wineryRecord!.longitude).toBe(-76.8921);

        // 4. Verify stop association in public.trip_wineries
        const { data: twRecord, error: twError } = await adminClient
          .from('trip_wineries')
          .select('trip_id, winery_id, notes, visit_order')
          .eq('trip_id', tripId)
          .eq('winery_id', wineryId)
          .single();

        expect(twError).toBeNull();
        expect(twRecord!.notes).toBe('Stop 2 via standardized coordinates');
      });

      it('should maintain backward compatibility and persist numeric coordinates when add_winery_to_trip is called with legacy lat and lng keys', async () => {
        // 1. Create a base trip with user1 and register legacy base winery for teardown
        const legacyBasePlaceId = `mock-winery-legacy-base-${crypto.randomUUID()}`;
        createdWineryIds.push(legacyBasePlaceId);
        const { data: tripData, error: tripError } = await user1.client.rpc('create_trip_with_winery', {
          p_trip_name: 'Legacy Coord Trip',
          p_trip_date: getTodayLocal(),
          p_winery_data: {
            id: legacyBasePlaceId,
            name: 'Legacy Base Winery',
            address: '100 Base Way',
            lat: 42.5,
            lng: -76.9
          }
        });
        expect(tripError).toBeNull();
        const tripId = tripData.trip_id;

        // 2. Call add_winery_to_trip using legacy lat / lng keys
        const wineryPlaceId = `mock-winery-legacy-${crypto.randomUUID()}`;
        createdWineryIds.push(wineryPlaceId);
        const wineryData = {
          id: wineryPlaceId,
          name: 'Legacy Coord Winery',
          address: '300 Legacy Rd',
          lat: 42.6123,
          lng: -76.7456
        };

        const { data: addData, error: addError } = await user1.client.rpc('add_winery_to_trip', {
          p_trip_id: tripId,
          p_winery_data: wineryData,
          p_notes: 'Stop 2 via legacy coordinates'
        });

        expect(addError).toBeNull();
        expect(addData).toHaveProperty('success', true);
        const wineryId = addData.winery_id;

        // 3. Inspect public.wineries - legacy keys must persist
        const { data: wineryRecord, error: wineryError } = await adminClient
          .from('wineries')
          .select('id, latitude, longitude')
          .eq('id', wineryId)
          .single();

        expect(wineryError).toBeNull();
        expect(wineryRecord).not.toBeNull();
        expect(wineryRecord!.latitude).toBe(42.6123);
        expect(wineryRecord!.longitude).toBe(-76.7456);
      });
    });

    describe('Visit Logging RPCs', () => {
      it('should log a visit atomically using log_visit', async () => {
        const mockWinery = createMockWinery();
        const wineryData = {
          id: `mock-winery-visit-${crypto.randomUUID()}`,
          name: mockWinery.name,
          address: mockWinery.address,
          latitude: mockWinery.latitude,
          longitude: mockWinery.longitude,
          rating: mockWinery.rating
        };
        createdWineryIds.push(wineryData.id);

        const mockVisit = createMockVisit();
        const visitData = {
          visit_date: mockVisit.visit_date,
          rating: mockVisit.rating,
          user_review: mockVisit.user_review
        };

        const { data, error } = await user1.client.rpc('log_visit', {
          p_winery_data: wineryData,
          p_visit_data: visitData
        });

        expect(error).toBeNull();
        expect(data).toHaveProperty('visit_id');

        // Verify visit exists and belongs to user1
        const { data: visit } = await adminClient.from('visits').select('*').eq('id', data.visit_id).single();
        expect(visit.user_id).toBe(user1.id);
        expect(visit.rating).toBe(mockVisit.rating);
      });

      it('should automatically delete existing wishlist entry when log_visit is called for a winery', async () => {
        const mockWinery = createMockWinery();
        const wineryPlaceId = `mock-winery-autoclear-${crypto.randomUUID()}`;
        const wineryData = {
          id: wineryPlaceId,
          name: mockWinery.name,
          address: mockWinery.address,
          latitude: mockWinery.latitude,
          longitude: mockWinery.longitude,
          rating: mockWinery.rating
        };
        createdWineryIds.push(wineryPlaceId);

        // 1. Add winery to user1 wishlist via toggle_wishlist RPC
        const { data: wishData, error: wishError } = await user1.client.rpc('toggle_wishlist', {
          p_winery_data: wineryData
        });
        expect(wishError).toBeNull();
        expect(wishData).toHaveProperty('winery_id');
        expect(wishData.on_wishlist).toBe(true);
        const wineryDbId = wishData.winery_id;

        // 2. Verify wishlist entry exists in public.wishlist
        const { data: wishlistBefore, error: checkBeforeError } = await adminClient
          .from('wishlist')
          .select('*')
          .eq('user_id', user1.id)
          .eq('winery_id', wineryDbId);
        expect(checkBeforeError).toBeNull();
        expect(wishlistBefore).toHaveLength(1);

        // 3. Log a visit for the wishlisted winery
        const mockVisit = createMockVisit();
        const visitData = {
          visit_date: mockVisit.visit_date,
          rating: mockVisit.rating,
          user_review: mockVisit.user_review
        };

        const { data: logVisitData, error: logVisitError } = await user1.client.rpc('log_visit', {
          p_winery_data: wineryData,
          p_visit_data: visitData
        });
        expect(logVisitError).toBeNull();
        expect(logVisitData).toHaveProperty('visit_id');

        // 4. Assert wishlist record was deleted
        const { data: wishlistAfter, error: checkAfterError } = await adminClient
          .from('wishlist')
          .select('*')
          .eq('user_id', user1.id)
          .eq('winery_id', wineryDbId);
        expect(checkAfterError).toBeNull();
        expect(wishlistAfter).toHaveLength(0);
      });

      it('should succeed safely when logging a second visit to an already cleared winery', async () => {
        const mockWinery = createMockWinery();
        const wineryPlaceId = `mock-winery-second-visit-${crypto.randomUUID()}`;
        const wineryData = {
          id: wineryPlaceId,
          name: mockWinery.name,
          address: mockWinery.address,
          latitude: mockWinery.latitude,
          longitude: mockWinery.longitude,
          rating: mockWinery.rating
        };
        createdWineryIds.push(wineryPlaceId);

        // 1. Add winery to user1 wishlist
        const { data: wishData, error: wishError } = await user1.client.rpc('toggle_wishlist', {
          p_winery_data: wineryData
        });
        expect(wishError).toBeNull();
        expect(wishData).toHaveProperty('winery_id');
        expect(wishData.on_wishlist).toBe(true);
        const wineryDbId = wishData.winery_id;

        // 2. Log first visit
        const mockVisit1 = createMockVisit();
        const { data: firstVisitData, error: firstVisitError } = await user1.client.rpc('log_visit', {
          p_winery_data: wineryData,
          p_visit_data: {
            visit_date: mockVisit1.visit_date,
            rating: mockVisit1.rating,
            user_review: 'First visit'
          }
        });
        expect(firstVisitError).toBeNull();
        expect(firstVisitData).toHaveProperty('visit_id');

        // 3. Log a second visit to the same winery
        const mockVisit2 = createMockVisit();
        const { data: secondVisitData, error: secondVisitError } = await user1.client.rpc('log_visit', {
          p_winery_data: wineryData,
          p_visit_data: {
            visit_date: mockVisit2.visit_date,
            rating: mockVisit2.rating,
            user_review: 'Second visit'
          }
        });
        expect(secondVisitError).toBeNull();
        expect(secondVisitData).toHaveProperty('visit_id');
        expect(secondVisitData.visit_id).not.toBe(firstVisitData.visit_id);

        // 4. Assert wishlist remains cleared
        const { data: wishlistAfter, error: checkAfterError } = await adminClient
          .from('wishlist')
          .select('*')
          .eq('user_id', user1.id)
          .eq('winery_id', wineryDbId);
        expect(checkAfterError).toBeNull();
        expect(wishlistAfter).toHaveLength(0);
      });

      it('should not restore a winery to public.wishlist when a visit is deleted', async () => {
        const mockWinery = createMockWinery();
        const wineryPlaceId = `mock-winery-delete-visit-${crypto.randomUUID()}`;
        const wineryData = {
          id: wineryPlaceId,
          name: mockWinery.name,
          address: mockWinery.address,
          latitude: mockWinery.latitude,
          longitude: mockWinery.longitude,
          rating: mockWinery.rating
        };
        createdWineryIds.push(wineryPlaceId);

        // 1. Add winery to wishlist
        const { data: wishData, error: wishError } = await user1.client.rpc('toggle_wishlist', {
          p_winery_data: wineryData
        });
        expect(wishError).toBeNull();
        expect(wishData).toHaveProperty('winery_id');
        expect(wishData.on_wishlist).toBe(true);
        const wineryDbId = wishData.winery_id;

        // 2. Log visit
        const mockVisit = createMockVisit();
        const { data: visitData, error: visitError } = await user1.client.rpc('log_visit', {
          p_winery_data: wineryData,
          p_visit_data: {
            visit_date: mockVisit.visit_date,
            rating: mockVisit.rating,
            user_review: 'Visit before deletion'
          }
        });
        expect(visitError).toBeNull();
        const visitId = visitData.visit_id;

        // 3. Delete visit via delete_visit RPC
        const { data: deleteData, error: deleteError } = await user1.client.rpc('delete_visit', {
          p_visit_id: visitId
        });
        expect(deleteError).toBeNull();
        expect(deleteData).toEqual({ success: true });

        // 4. Verify visit is deleted from public.visits
        const { data: visitInDb } = await adminClient
          .from('visits')
          .select('id')
          .eq('id', visitId)
          .maybeSingle();
        expect(visitInDb).toBeNull();

        // 5. Invariant check: public.wishlist must NOT restore the cleared winery
        const { data: wishlistAfter, error: checkAfterError } = await adminClient
          .from('wishlist')
          .select('*')
          .eq('user_id', user1.id)
          .eq('winery_id', wineryDbId);
        expect(checkAfterError).toBeNull();
        expect(wishlistAfter).toHaveLength(0);
      });
    });

    describe('Social RPCs', () => {
      it('should handle friend request lifecycle', async () => {
        // 1. User 1 sends friend request to User 2 using email
        const { error } = await user1.client.rpc('send_friend_request', {
          p_target_email: user2.email
        });
        expect(error).toBeNull();

        // 2. User 2 accepts using user1's id as p_requester_id
        const { error: acceptError } = await user2.client.rpc('respond_to_friend_request', {
          p_requester_id: user1.id,
          p_accept: true
        });
        expect(acceptError).toBeNull();

        // 3. Verify friendship
        const { data: friend } = await adminClient
          .from('friends')
          .select('*')
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`)
          .single();
        expect(friend).not.toBeNull();
      });

      it('should allow friends to view content based on updated is_visible_to_viewer', async () => {
        // 0. Ensure no existing follow/friendship
        await adminClient.from('follows').delete().eq('follower_id', user1.id).eq('following_id', user2.id);
        await adminClient.from('friends').delete().or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);

        // 1. Set user2 to 'friends_only'
        await adminClient.from('profiles').update({ privacy_level: 'friends_only' }).eq('id', user2.id);

        // 2. user1 is NOT a friend
        const { data: visibleBefore } = await user1.client.rpc('is_visible_to_viewer', {
          p_target_user_id: user2.id,
          p_is_item_private: false
        });
        expect(visibleBefore).toBe(false);

        // 3. user1 and user2 become mutual friends
        await adminClient.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'accepted'
        });

        // 4. Verify user1 can now see user2's content
        const { data: visibleAfter } = await user1.client.rpc('is_visible_to_viewer', {
          p_target_user_id: user2.id,
          p_is_item_private: false
        });
        expect(visibleAfter).toBe(true);

        // 5. Cleanup friendship
        await adminClient.from('friends').delete().or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
      });
    });

    describe('Security & Privilege Hardening', () => {
      const anonClient = createClient(supabaseUrl!, anonKey!, {
        auth: { persistSession: false }
      });

      it('should reject direct updates to public.wineries by authenticated non-service-role clients', async () => {
        const testPlaceId = `test-winery-${crypto.randomUUID()}`;
        createdWineryIds.push(testPlaceId);

        // 1. Insert via adminClient
        const { error: insertError } = await adminClient.from('wineries').insert({
          google_place_id: testPlaceId,
          name: 'Original Secure Winery',
          address: '123 Safe Path',
          latitude: 42.5,
          longitude: -77.0
        });
        expect(insertError).toBeNull();

        // 2. Authenticated user1 attempts direct update
        const { error: updateError } = await user1.client
          .from('wineries')
          .update({ name: 'Tampered By Authenticated User' })
          .eq('google_place_id', testPlaceId);

        // Expect rejection via 42501 permission denied
        expect(updateError).not.toBeNull();
        expect(updateError?.code).toBe('42501');

        // 3. Verify winery name was not modified
        const { data: winery } = await adminClient
          .from('wineries')
          .select('name')
          .eq('google_place_id', testPlaceId)
          .single();
        expect(winery?.name).toBe('Original Secure Winery');
      });

      it('should deny execution of bulk_upsert_wineries RPC to anonymous and non-service-role clients', async () => {
        const payload = [{
          google_place_id: `test-bulk-${crypto.randomUUID()}`,
          name: 'Malicious Bulk Winery',
          address: '404 Danger Rd',
          latitude: 42.0,
          longitude: -77.0
        }];

        // 1. Anonymous client attempt
        const { error: anonError } = await anonClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: payload
        });
        expect(anonError).not.toBeNull();
        expect(anonError?.code).toBe('42501');

        // 2. Authenticated user attempt
        const { error: authError } = await user1.client.rpc('bulk_upsert_wineries', {
          p_wineries_data: payload
        });
        expect(authError).not.toBeNull();
        expect(authError?.code).toBe('42501');

        // 3. Service role client execution should succeed
        const { error: serviceError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: payload
        });
        expect(serviceError).toBeNull();

        // Cleanup
        createdWineryIds.push(payload[0].google_place_id);
      });

      it('should deny unauthenticated (anon) read access to profiles, wineries, visits, and collections', async () => {
        // Fixture setup: Ensure user1 has data across core tables
        const wineryPlaceId = `test-anon-fixture-${crypto.randomUUID()}`;
        createdWineryIds.push(wineryPlaceId);
        const { data: winery } = await adminClient.from('wineries').insert({
          google_place_id: wineryPlaceId,
          name: 'Fixture Winery for Anon Check',
          address: '100 Anon Rd',
          latitude: 42.5,
          longitude: -77.0
        }).select('id').single();

        await adminClient.from('profiles').upsert({
          id: user1.id,
          email: user1.email,
          name: 'User One',
          privacy_level: 'public'
        });

        if (winery) {
          await adminClient.from('visits').insert({
            user_id: user1.id,
            winery_id: winery.id,
            visit_date: getTodayLocal(),
            rating: 5,
            user_review: 'Great public visit',
            is_private: false
          });

          await adminClient.from('favorites').upsert({
            user_id: user1.id,
            winery_id: winery.id
          });

          await adminClient.from('wishlist').upsert({
            user_id: user1.id,
            winery_id: winery.id
          });
        }

        // 1. Unauthenticated read on profiles
        const { data: profiles, error: profilesError } = await anonClient.from('profiles').select('id, name, email');
        if (profilesError) {
          expect(profilesError.code).toBe('42501');
        } else {
          expect(profiles).toEqual([]);
        }

        // 2. Unauthenticated read on wineries
        const { data: wineries, error: wineriesError } = await anonClient.from('wineries').select('id, name');
        if (wineriesError) {
          expect(wineriesError.code).toBe('42501');
        } else {
          expect(wineries).toEqual([]);
        }

        // 3. Unauthenticated read on visits
        const { data: visits, error: visitsError } = await anonClient.from('visits').select('id, user_review');
        if (visitsError) {
          expect(visitsError.code).toBe('42501');
        } else {
          expect(visits).toEqual([]);
        }

        // 4. Unauthenticated read on favorites
        const { data: favorites, error: favoritesError } = await anonClient.from('favorites').select('*');
        if (favoritesError) {
          expect(favoritesError.code).toBe('42501');
        } else {
          expect(favorites).toEqual([]);
        }

        // 5. Unauthenticated read on wishlist
        const { data: wishlist, error: wishlistError } = await anonClient.from('wishlist').select('*');
        if (wishlistError) {
          expect(wishlistError.code).toBe('42501');
        } else {
          expect(wishlist).toEqual([]);
        }
      });

      it('should reject direct table INSERT on public.wineries by authenticated non-service-role clients', async () => {
        const testPlaceId = `test-direct-insert-${crypto.randomUUID()}`;
        createdWineryIds.push(testPlaceId);

        // Authenticated user1 attempts direct insert
        const { error: insertError } = await user1.client.from('wineries').insert({
          google_place_id: testPlaceId,
          name: 'Direct Malicious Winery',
          address: '123 Fake Rd',
          latitude: 42.5,
          longitude: -77.0
        });

        expect(insertError).not.toBeNull();
        expect(insertError?.code).toBe('42501');

        // Verify record was not inserted
        const { data: winery } = await adminClient
          .from('wineries')
          .select('id')
          .eq('google_place_id', testPlaceId)
          .maybeSingle();
        expect(winery).toBeNull();
      });

      it('should preserve catalog immutability, backfill nulls, and enforce auth in ensure_winery', async () => {
        const placeId = `test-ensure-immutability-${crypto.randomUUID()}`;
        createdWineryIds.push(placeId);

        // 1. Seed canonical winery via adminClient
        const { error: seedError } = await adminClient.from('wineries').insert({
          google_place_id: placeId,
          name: 'Canonical Finger Lakes Winery',
          address: '100 Classic Trail',
          latitude: 42.5000,
          longitude: -76.8000,
          phone: '607-555-0199',
          website: null,
          google_rating: 4.9
        });
        expect(seedError).toBeNull();

        // 2. Tampering attempt via authenticated user
        const { error: tamperError } = await user1.client.rpc('ensure_winery', {
          p_winery_data: {
            google_place_id: placeId,
            name: 'Hacked Winery Name',
            address: '999 Overwrite St',
            latitude: 0.0,
            longitude: 0.0,
            phone: '000-000-0000',
            website: 'https://canonical-flx.example.com',
            rating: 1.0
          }
        });
        expect(tamperError).toBeNull();

        // Inspect record via adminClient
        const { data: wineryAfter } = await adminClient
          .from('wineries')
          .select('name, address, latitude, longitude, phone, website, google_rating')
          .eq('google_place_id', placeId)
          .single();

        expect(wineryAfter?.name).toBe('Canonical Finger Lakes Winery');
        expect(wineryAfter?.address).toBe('100 Classic Trail');
        expect(wineryAfter?.latitude).toBe(42.5000);
        expect(wineryAfter?.longitude).toBe(-76.8000);
        expect(wineryAfter?.phone).toBe('607-555-0199');
        expect(wineryAfter?.website).toBe('https://canonical-flx.example.com');
        expect(wineryAfter?.google_rating).toBe(4.9);

        // 3. Place ID Aliasing (id vs google_place_id)
        const { error: aliasError } = await user1.client.rpc('ensure_winery', {
          p_winery_data: {
            id: placeId,
            name: 'Aliased Name Attempt'
          }
        });
        expect(aliasError).toBeNull();
        const { data: aliasCount } = await adminClient
          .from('wineries')
          .select('id')
          .eq('google_place_id', placeId);
        expect(aliasCount?.length).toBe(1);

        // 4. Unauthenticated access denial
        const { error: anonError } = await anonClient.rpc('ensure_winery', {
          p_winery_data: {
            id: `test-anon-${crypto.randomUUID()}`,
            name: 'Anon Winery'
          }
        });
        expect(anonError).not.toBeNull();
      });

      it('should isolate composite idempotency keys per user and reject unauthenticated execution in log_visit', async () => {
        const sharedKey = crypto.randomUUID();
        const placeIdA = `test-idem-a-${crypto.randomUUID()}`;
        const placeIdB = `test-idem-b-${crypto.randomUUID()}`;
        createdWineryIds.push(placeIdA, placeIdB);

        const wineryA = {
          id: placeIdA,
          google_place_id: placeIdA,
          name: 'Idempotency Winery A',
          address: '1 A Rd',
          latitude: 42.5,
          longitude: -77.0
        };
        const wineryB = {
          id: placeIdB,
          google_place_id: placeIdB,
          name: 'Idempotency Winery B',
          address: '2 B Rd',
          latitude: 42.6,
          longitude: -77.1
        };
        const visitPayload = {
          visit_date: getTodayLocal(),
          rating: 4,
          user_review: 'Great tasting room experience'
        };

        // 1. Unauthenticated Auth Guard
        const { error: anonLogError } = await anonClient.rpc('log_visit', {
          p_winery_data: wineryA,
          p_visit_data: visitPayload,
          p_idempotency_key: sharedKey
        });
        expect(anonLogError).not.toBeNull();

        // 2. User 1 First Write with sharedKey
        const { data: user1Visit, error: user1Error } = await user1.client.rpc('log_visit', {
          p_winery_data: wineryA,
          p_visit_data: visitPayload,
          p_idempotency_key: sharedKey
        });
        expect(user1Error).toBeNull();
        expect(user1Visit).toHaveProperty('visit_id');
        const user1VisitId = (user1Visit as { visit_id: number }).visit_id;

        // 3. User 2 Cross-User Write with Same sharedKey
        const { data: user2Visit, error: user2Error } = await user2.client.rpc('log_visit', {
          p_winery_data: wineryB,
          p_visit_data: visitPayload,
          p_idempotency_key: sharedKey
        });
        expect(user2Error).toBeNull();
        expect(user2Visit).toHaveProperty('visit_id');
        const user2VisitId = (user2Visit as { visit_id: number }).visit_id;
        expect(user2VisitId).not.toBe(user1VisitId);

        // 4. Database State Verification via adminClient
        const { data: dbVisits } = await adminClient
          .from('visits')
          .select('id, user_id, idempotency_key')
          .eq('idempotency_key', sharedKey);
        expect(dbVisits?.length).toBe(2);
        const userIds = dbVisits?.map(v => v.user_id);
        expect(userIds).toContain(user1.id);
        expect(userIds).toContain(user2.id);

        // 5. Intra-User Replay (True Idempotency)
        const { data: user2Replay, error: replayError } = await user2.client.rpc('log_visit', {
          p_winery_data: wineryB,
          p_visit_data: visitPayload,
          p_idempotency_key: sharedKey
        });
        expect(replayError).toBeNull();
        expect((user2Replay as { visit_id?: number })?.visit_id).toBe(user2VisitId);
      });

      it('should redact email address in get_friend_profile_with_visits for non-friends and unauthenticated callers', async () => {
        type ProfileResponse = {
          profile?: {
            id: string;
            name?: string;
            email: string | null;
            privacy_level?: string;
          } | null;
        };

        // Ensure user1 profile exists with user1.email and public privacy
        await adminClient.from('profiles').upsert({
          id: user1.id,
          email: user1.email,
          name: 'User One',
          privacy_level: 'public'
        });

        // Ensure user3 is NOT a friend of user1
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user3.id}),and(user1_id.eq.${user3.id},user2_id.eq.${user1.id})`);

        // 1. Non-Friend Query
        const { data: nonFriendData, error: nonFriendError } = await user3.client.rpc('get_friend_profile_with_visits', {
          p_friend_id: user1.id
        });
        expect(nonFriendError).toBeNull();
        expect((nonFriendData as ProfileResponse)?.profile?.id).toBe(user1.id);
        expect((nonFriendData as ProfileResponse)?.profile?.email).toBeNull();

        // 2. Unauthenticated Query
        const { data: anonData, error: anonError } = await anonClient.rpc('get_friend_profile_with_visits', {
          p_friend_id: user1.id
        });
        if (anonError) {
          expect(anonError).not.toBeNull();
        } else {
          expect((anonData as ProfileResponse)?.profile).toBeFalsy();
        }

        // 3. Self Query (Owner Visibility)
        const { data: selfData, error: selfError } = await user1.client.rpc('get_friend_profile_with_visits', {
          p_friend_id: user1.id
        });
        expect(selfError).toBeNull();
        expect((selfData as ProfileResponse)?.profile?.email).toBe(user1.email);
      });

      it('should reject direct INSERT on public.friends with status accepted by authenticated clients', async () => {
        // Clear any existing friendship between user1 and user2
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);

        // Authenticated user1 attempts direct insert with accepted status
        const { error } = await user1.client.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'accepted'
        }).select();

        expect(error).not.toBeNull();
        expect(error?.code).toBe('42501');

        // Verify no friendship record was created
        const { data: friendRows } = await adminClient
          .from('friends')
          .select('*')
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        expect(friendRows).toEqual([]);
      });

      it('should reject UPDATE on public.friends by requester and reject modifications to non-pending records', async () => {
        // Clean up existing friendships
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);

        // Seed a pending friend request from user1 to user2
        const { data: pendingRow, error: seedError } = await adminClient
          .from('friends')
          .insert({
            user1_id: user1.id,
            user2_id: user2.id,
            status: 'pending'
          })
          .select()
          .single();
        expect(seedError).toBeNull();
        expect(pendingRow).not.toBeNull();

        // 1. Requester Self-Acceptance Attempt (user1 attempts to update)
        const { data: user1Update, error: user1Error } = await user1.client
          .from('friends')
          .update({ status: 'accepted' })
          .eq('id', pendingRow.id)
          .select();
        // Either RLS throws 42501 or 0 rows modified
        if (user1Error) {
          expect(user1Error.code).toBe('42501');
        } else {
          expect(user1Update).toEqual([]);
        }

        // 2. Transition row to settled 'accepted' state via adminClient
        const { error: transitionError } = await adminClient
          .from('friends')
          .update({ status: 'accepted' })
          .eq('id', pendingRow.id);
        expect(transitionError).toBeNull();

        // 3. Settled Record Tampering Attempt (user2 attempts to modify already accepted row)
        const { data: user2Update, error: user2Error } = await user2.client
          .from('friends')
          .update({ status: 'declined' })
          .eq('id', pendingRow.id)
          .select();
        if (user2Error) {
          expect(user2Error.code).toBe('42501');
        } else {
          expect(user2Update).toEqual([]);
        }

        // Verify status remains accepted
        const { data: verifiedRow } = await adminClient
          .from('friends')
          .select('status')
          .eq('id', pendingRow.id)
          .single();
        expect(verifiedRow?.status).toBe('accepted');

        // Cleanup
        await adminClient.from('friends').delete().eq('id', pendingRow.id);
      });

      it('should enforce symmetric uniqueness on friends pair via idx_friends_unique_pair', async () => {
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);

        const { error: insert1Error } = await adminClient.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'pending'
        });
        expect(insert1Error).toBeNull();

        // Attempt reciprocal insert (user2 -> user1)
        const { error: insert2Error } = await adminClient.from('friends').insert({
          user1_id: user2.id,
          user2_id: user1.id,
          status: 'pending'
        });
        expect(insert2Error).not.toBeNull();
        expect(insert2Error?.code).toBe('23505'); // unique_violation

        // Cleanup
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
      });

      it('should deny direct UPDATE on profiles.email and profiles.id for authenticated role', async () => {
        // Ensure user1 profile exists with canonical email
        await adminClient.from('profiles').upsert({
          id: user1.id,
          email: user1.email,
          name: 'User One',
          privacy_level: 'public'
        });

        // 1. Direct Email Mutation Attempt
        const { error: updateEmailError } = await user1.client
          .from('profiles')
          .update({ email: 'squatted-address@example.com' })
          .eq('id', user1.id);

        expect(updateEmailError).not.toBeNull();
        expect(updateEmailError?.code).toBe('42501');

        // 2. Direct ID Mutation Attempt
        const { error: updateIdError } = await user1.client
          .from('profiles')
          .update({ id: crypto.randomUUID() })
          .eq('id', user1.id);

        expect(updateIdError).not.toBeNull();
        expect(updateIdError?.code).toBe('42501');

        // 3. Database State Verification
        const { data: profile } = await adminClient
          .from('profiles')
          .select('id, email')
          .eq('id', user1.id)
          .single();
        expect(profile?.id).toBe(user1.id);
        expect(profile?.email).toBe(user1.email);
      });

      it('should deny direct SELECT on profiles.email for authenticated clients while allowing public metadata', async () => {
        // Ensure user1 has a profile with email and public privacy
        await adminClient.from('profiles').upsert({
          id: user1.id,
          email: user1.email,
          name: 'User One',
          privacy_level: 'public'
        });

        // 1. Other User Email Query Attempt
        const { error: otherError } = await user2.client
          .from('profiles')
          .select('id, email')
          .eq('id', user1.id);

        expect(otherError).not.toBeNull();
        expect(otherError?.code).toBe('42501');

        // 2. Own Email Query Attempt
        const { error: ownError } = await user1.client
          .from('profiles')
          .select('id, email')
          .eq('id', user1.id);

        expect(ownError).not.toBeNull();
        expect(ownError?.code).toBe('42501');

        // 3. Non-Sensitive Field Query Success
        const { data: publicProfile, error: publicError } = await user2.client
          .from('profiles')
          .select('id, name, privacy_level')
          .eq('id', user1.id)
          .single();

        expect(publicError).toBeNull();
        expect(publicProfile?.id).toBe(user1.id);
      });

      it('should reject wildcard patterns in send_friend_request and match exact lower-case email', async () => {
        // Clean up existing friendships
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);

        // Ensure user2 profile exists with canonical email
        await adminClient.from('profiles').upsert({
          id: user2.id,
          email: user2.email,
          name: 'User Two',
          privacy_level: 'public'
        });

        // 1. Wildcard Probing Attempt
        // Construct wildcard e.g. "rpc-test-%@example.com"
        const emailParts = user2.email.split('@');
        const wildcardEmail = emailParts[0].slice(0, 4) + '%@' + emailParts[1];

        const { error: wildcardError } = await user1.client.rpc('send_friend_request', {
          p_target_email: wildcardEmail
        });

        expect(wildcardError).not.toBeNull();

        // Verify zero friend rows exist
        const { data: friendRows } = await adminClient
          .from('friends')
          .select('*')
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        expect(friendRows).toEqual([]);

        // 2. Exact Lower-Case Matching Attempt with Upper/Mixed Case Input
        const upperEmail = user2.email.toUpperCase();
        const { error: matchError } = await user1.client.rpc('send_friend_request', {
          p_target_email: upperEmail
        });

        expect(matchError).toBeNull();

        // Verify a pending friend request exists
        const { data: createdReq } = await adminClient
          .from('friends')
          .select('*')
          .eq('user1_id', user1.id)
          .eq('user2_id', user2.id)
          .single();

        expect(createdReq).not.toBeNull();
        expect(createdReq?.status).toBe('pending');

        // Cleanup
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
      });

      it('should deny direct table INSERT on trip_members for non-mutual friends', async () => {
        // Setup trip owned by user1
        const { data: trip, error: tripCreateError } = await adminClient
          .from('trips')
          .insert({ user_id: user1.id, name: 'Security Direct Insert Test Trip', trip_date: getTodayLocal() })
          .select()
          .single();
        expect(tripCreateError).toBeNull();

        // Ensure user1 and user3 have NO friendship record
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user3.id}),and(user1_id.eq.${user3.id},user2_id.eq.${user1.id})`);

        // Authenticated user1 attempts direct insert adding non-friend user3
        const { error } = await user1.client.from('trip_members').insert({
          trip_id: trip.id,
          user_id: user3.id,
          role: 'member',
          status: 'joined'
        }).select();

        expect(error).not.toBeNull();
        expect(error?.code).toBe('42501');

        const { data: memberRows } = await adminClient
          .from('trip_members')
          .select('*')
          .eq('trip_id', trip.id)
          .eq('user_id', user3.id);
        expect(memberRows).toEqual([]);

        // Cleanup
        await adminClient.from('trips').delete().eq('id', trip.id);
      });

      it('should raise an exception in create_trip_with_winery when non-mutual-friend UUIDs are passed in p_members', async () => {
        // Ensure user1 and user3 have NO friendship record
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user3.id}),and(user1_id.eq.${user3.id},user2_id.eq.${user1.id})`);

        const placeId = `sec-winery-${crypto.randomUUID()}`;
        createdWineryIds.push(placeId);

        const { error } = await user1.client.rpc('create_trip_with_winery', {
          p_trip_name: 'Trip With Non-Friend Member',
          p_trip_date: getTodayLocal(),
          p_winery_data: {
            id: placeId,
            name: 'TDD Red Winery',
            address: '123 Test Trail',
            lat: 42.5,
            lng: -76.9
          },
          p_members: [user1.id, user3.id]
        });

        expect(error).not.toBeNull();
        expect(error?.message).toContain('Trip members must be accepted mutual friends');

        const { data: persistedTrips } = await adminClient
          .from('trips')
          .select('id')
          .eq('name', 'Trip With Non-Friend Member')
          .eq('user_id', user1.id);
        expect(persistedTrips?.length ?? 0).toBe(0);

        if (persistedTrips && persistedTrips.length > 0) {
          for (const t of persistedTrips) {
            await adminClient.from('trips').delete().eq('id', t.id);
          }
        }
      });

      it('should raise an exception in add_trip_member_by_email for non-mutual friends and reject wildcards', async () => {
        // Create base trip owned by user1
        const { data: trip, error: tripError } = await adminClient
          .from('trips')
          .insert({ user_id: user1.id, name: 'Security Add Member By Email Trip', trip_date: getTodayLocal() })
          .select()
          .single();
        expect(tripError).toBeNull();

        // Ensure user2 and user3 profiles exist with canonical emails
        await adminClient.from('profiles').upsert([
          { id: user2.id, email: user2.email, name: 'User Two', privacy_level: 'public' },
          { id: user3.id, email: user3.email, name: 'User Three', privacy_level: 'public' }
        ]);

        // Ensure user1 and user3 are NOT friends
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user3.id}),and(user1_id.eq.${user3.id},user2_id.eq.${user1.id})`);

        // Ensure user1 and user2 are NOT friends initially
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);

        // 1. Non-Friend Addition Attempt
        const { error: nonFriendError } = await user1.client.rpc('add_trip_member_by_email', {
          p_trip_id: trip.id,
          p_email: user3.email
        });
        expect(nonFriendError).not.toBeNull();
        expect(nonFriendError?.message).toContain('Trip members must be accepted mutual friends');

        const { data: nonFriendRows } = await adminClient
          .from('trip_members')
          .select('*')
          .eq('trip_id', trip.id)
          .eq('user_id', user3.id);
        expect(nonFriendRows).toEqual([]);

        // 2. Wildcard Probing Attempt
        const emailParts = user2.email.split('@');
        const wildcardEmail = emailParts[0].slice(0, 4) + '%@' + emailParts[1];
        const { error: wildcardError } = await user1.client.rpc('add_trip_member_by_email', {
          p_trip_id: trip.id,
          p_email: wildcardEmail
        });
        expect(wildcardError).not.toBeNull();

        const { data: wildcardRows } = await adminClient
          .from('trip_members')
          .select('*')
          .eq('trip_id', trip.id)
          .eq('user_id', user2.id);
        expect(wildcardRows).toEqual([]);

        // 3. Exact Lower-Case Matching Attempt (Accepted Mutual Friend with Uppercase Input)
        await adminClient.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'accepted'
        });

        const { error: validError } = await user1.client.rpc('add_trip_member_by_email', {
          p_trip_id: trip.id,
          p_email: user2.email.toUpperCase()
        });
        expect(validError).toBeNull();

        // Cleanup
        await adminClient.from('trips').delete().eq('id', trip.id);
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
      });

      it('should allow non-owner trip members to delete their own row from trip_members', async () => {
        // Create trip owned by user1
        const { data: trip, error: tripError } = await adminClient
          .from('trips')
          .insert({ user_id: user1.id, name: 'Security Leave Trip Test', trip_date: getTodayLocal() })
          .select()
          .single();
        expect(tripError).toBeNull();

        // Add user2 as a member
        const { error: memberInsertError } = await adminClient
          .from('trip_members')
          .insert({
            trip_id: trip.id,
            user_id: user2.id,
            role: 'member',
            status: 'joined'
          });
        expect(memberInsertError).toBeNull();

        // Execution: Authenticated user2 attempts to delete their own membership row
        const { data, error } = await user2.client
          .from('trip_members')
          .delete()
          .eq('trip_id', trip.id)
          .eq('user_id', user2.id)
          .select();

        expect(error).toBeNull();
        expect(data?.length).toBe(1);

        // Verify with adminClient
        const { data: memberRows } = await adminClient
          .from('trip_members')
          .select('*')
          .eq('trip_id', trip.id)
          .eq('user_id', user2.id);
        expect(memberRows).toEqual([]);

        // Cleanup
        await adminClient.from('trips').delete().eq('id', trip.id);
      });

      it('should reject invalid coordinates, ratings, and URLs in ensure_winery', async () => {
        const id1 = `bad-lat-${crypto.randomUUID()}`;
        const id2 = `bad-lng-${crypto.randomUUID()}`;
        const id3 = `bad-rating-${crypto.randomUUID()}`;
        const id4 = `bad-proto-${crypto.randomUUID()}`;
        const id5 = `bad-ftp-${crypto.randomUUID()}`;
        createdWineryIds.push(id1, id2, id3, id4, id5);

        // 1. Out-of-Bounds Latitude (> 90 or < -90)
        const { error: badLatError } = await user1.client.rpc('ensure_winery', {
          p_winery_data: { id: id1, name: 'Bad Lat Winery', latitude: 95.0, longitude: -76.9 }
        });
        expect(badLatError).not.toBeNull();
        expect(badLatError?.message).toContain('Latitude must be between -90 and 90');

        // 2. Out-of-Bounds Longitude (> 180 or < -180)
        const { error: badLngError } = await user1.client.rpc('ensure_winery', {
          p_winery_data: { id: id2, name: 'Bad Lng Winery', latitude: 42.5, longitude: 195.0 }
        });
        expect(badLngError).not.toBeNull();
        expect(badLngError?.message).toContain('Longitude must be between -180 and 180');

        // 3. Out-of-Bounds Rating (< 0 or > 5)
        const { error: badRatingError } = await user1.client.rpc('ensure_winery', {
          p_winery_data: { id: id3, name: 'Bad Rating Winery', latitude: 42.5, longitude: -76.9, rating: 6.5 }
        });
        expect(badRatingError).not.toBeNull();
        expect(badRatingError?.message).toContain('Rating must be between 0 and 5');

        // 4. Non-HTTP(S) Website Protocol (javascript:)
        const { error: badProtoError } = await user1.client.rpc('ensure_winery', {
          p_winery_data: { id: id4, name: 'Bad Proto Winery', latitude: 42.5, longitude: -76.9, website: 'javascript:alert(1)' }
        });
        expect(badProtoError).not.toBeNull();
        expect(badProtoError?.message).toContain('Website must be a valid HTTP or HTTPS URL');

        // 5. FTP Protocol Rejection
        const { error: badFtpError } = await user1.client.rpc('ensure_winery', {
          p_winery_data: { id: id5, name: 'Bad FTP Winery', latitude: 42.5, longitude: -76.9, website: 'ftp://files.example.com' }
        });
        expect(badFtpError).not.toBeNull();
        expect(badFtpError?.message).toContain('Website must be a valid HTTP or HTTPS URL');

        // Cleanup
        await adminClient.from('wineries').delete().in('google_place_id', [id1, id2, id3, id4, id5]);
      });

      it('should enforce private storage bucket and reject unauthorized access to private visit photos in visit-photos', async () => {
        // 1. Inspect bucket privacy
        const { data: bucket, error: bucketError } = await adminClient.storage.getBucket('visit-photos');
        expect(bucketError).toBeNull();
        expect(bucket?.public).toBe(false);

        // 2. Prepare test photos
        const privatePhotoPath = `${user1.id}/private-test-${crypto.randomUUID()}.jpg`;
        const publicPhotoPath = `${user1.id}/public-test-${crypto.randomUUID()}.jpg`;
        const fakeImageBytes = Buffer.from('fake-jpeg-binary-content');

        const { error: uploadPrivateError } = await user1.client.storage
          .from('visit-photos')
          .upload(privatePhotoPath, fakeImageBytes, { contentType: 'image/jpeg' });
        expect(uploadPrivateError).toBeNull();

        const { error: uploadPublicError } = await user1.client.storage
          .from('visit-photos')
          .upload(publicPhotoPath, fakeImageBytes, { contentType: 'image/jpeg' });
        expect(uploadPublicError).toBeNull();

        // 3. Ensure user1 and user2 are accepted mutual friends; user1 and user3 are NOT friends
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        await adminClient.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'accepted'
        });

        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user3.id}),and(user1_id.eq.${user3.id},user2_id.eq.${user1.id})`);

        // 4. Create winery
        const wineryPlaceId = `mock-winery-photo-${crypto.randomUUID()}`;
        createdWineryIds.push(wineryPlaceId);
        const { data: wineryRes } = await user1.client.rpc('ensure_winery', {
          p_winery_data: {
            id: wineryPlaceId,
            name: 'Photo Privacy Winery',
            latitude: 42.5,
            longitude: -76.9
          }
        });
        const wineryId = typeof wineryRes === 'number' ? wineryRes : (wineryRes as any)?.id;

        let privateVisitId: number | null = null;
        let publicVisitId: number | null = null;

        try {
          // 5. Seed private visit and public visit
          const { data: privateVisit, error: privateVisitError } = await adminClient
            .from('visits')
            .insert({
              user_id: user1.id,
              winery_id: wineryId,
              visit_date: getTodayLocal(),
              rating: 5,
              is_private: true,
              photos: [privatePhotoPath]
            })
            .select('id')
            .single();
          expect(privateVisitError).toBeNull();
          privateVisitId = privateVisit!.id;

          const { data: publicVisit, error: publicVisitError } = await adminClient
            .from('visits')
            .insert({
              user_id: user1.id,
              winery_id: wineryId,
              visit_date: getTodayLocal(),
              rating: 5,
              is_private: false,
              photos: [publicPhotoPath]
            })
            .select('id')
            .single();
          expect(publicVisitError).toBeNull();
          publicVisitId = publicVisit!.id;

          // 6. Assert unauthenticated download fails
          const { error: anonError } = await anonClient.storage
            .from('visit-photos')
            .download(privatePhotoPath);
          expect(anonError).not.toBeNull();

          // 7. Assert friend access to private visit photo is denied
          const { error: friendPrivateError } = await user2.client.storage
            .from('visit-photos')
            .download(privatePhotoPath);
          expect(friendPrivateError).not.toBeNull();

          // 8. Assert non-friend access is denied
          const { error: nonFriendError } = await user3.client.storage
            .from('visit-photos')
            .download(privatePhotoPath);
          expect(nonFriendError).not.toBeNull();

          // 9. Assert owner access is permitted
          const { data: ownerData, error: ownerError } = await user1.client.storage
            .from('visit-photos')
            .download(privatePhotoPath);
          expect(ownerError).toBeNull();
          expect(ownerData).not.toBeNull();

          // 10. Assert friend access to public visit photo is permitted
          const { data: friendPublicData, error: friendPublicError } = await user2.client.storage
            .from('visit-photos')
            .download(publicPhotoPath);
          expect(friendPublicError).toBeNull();
          expect(friendPublicData).not.toBeNull();
        } finally {
          await adminClient.storage.from('visit-photos').remove([privatePhotoPath, publicPhotoPath]);
          if (privateVisitId) await adminClient.from('visits').delete().eq('id', privateVisitId);
          if (publicVisitId) await adminClient.from('visits').delete().eq('id', publicVisitId);
          await adminClient.from('friends').delete()
            .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        }
      });

      it('should inherit privacy_level = "private" in handle_activity_ledger_entry when user profile is private', async () => {
        // 1. Set user1 profile to private
        const { error: profileUpdateError } = await adminClient
          .from('profiles')
          .update({ privacy_level: 'private' })
          .eq('id', user1.id);
        expect(profileUpdateError).toBeNull();

        const wineryPlaceId = `mock-winery-ledger-${crypto.randomUUID()}`;
        createdWineryIds.push(wineryPlaceId);
        const { data: wineryRes } = await user1.client.rpc('ensure_winery', {
          p_winery_data: {
            id: wineryPlaceId,
            name: 'Ledger Privacy Winery',
            latitude: 42.5,
            longitude: -76.9
          }
        });
        const wineryId = typeof wineryRes === 'number' ? wineryRes : (wineryRes as any)?.id;

        let visitId: number | null = null;
        try {
          // 2. Insert visit for user1 with is_private = false
          const { data: visit, error: visitError } = await adminClient
            .from('visits')
            .insert({
              user_id: user1.id,
              winery_id: wineryId,
              visit_date: getTodayLocal(),
              rating: 4,
              is_private: false
            })
            .select('id')
            .single();
          expect(visitError).toBeNull();
          expect(visit).not.toBeNull();
          visitId = visit!.id;

          // 3. Query activity_ledger for this visit
          const { data: ledgerRow, error: ledgerError } = await adminClient
            .from('activity_ledger')
            .select('id, privacy_level, object_id')
            .eq('object_id', visitId!.toString())
            .single();

          expect(ledgerError).toBeNull();
          expect(ledgerRow).not.toBeNull();
          // Invariant: privacy_level must inherit user's private profile setting
          expect(ledgerRow!.privacy_level).toBe('private');
        } finally {
          if (visitId) {
            await adminClient.from('activity_ledger').delete().eq('object_id', visitId.toString());
            await adminClient.from('visits').delete().eq('id', visitId);
          }
          await adminClient.from('profiles').update({ privacy_level: 'public' }).eq('id', user1.id);
        }
      });

      it('should execute TripService.getTrips without 42501 permission denied on profiles.email', async () => {
        // 1. Mutual friends
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        await adminClient.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'accepted'
        });

        // 2. Create trip owned by user1
        const { data: trip, error: tripError } = await adminClient
          .from('trips')
          .insert({
            user_id: user1.id,
            name: 'Email Decoupling Trip',
            trip_date: getTodayLocal()
          })
          .select('id')
          .single();
        expect(tripError).toBeNull();
        const tripId = trip!.id;

        // Add user1 and user2 to trip_members
        await adminClient.from('trip_members').insert([
          { trip_id: tripId, user_id: user1.id, role: 'owner', status: 'accepted' },
          { trip_id: tripId, user_id: user2.id, role: 'editor', status: 'accepted' }
        ]);

        (createBrowserClient as jest.Mock).mockReturnValue(user1.client);

        try {
          const result = await TripService.getTrips(1, 'upcoming');
          expect(result).toBeDefined();
          expect(result.trips).toEqual(
            expect.arrayContaining([
              expect.objectContaining({
                id: tripId,
                members: expect.arrayContaining([
                  expect.objectContaining({
                    id: user1.id,
                    email: ''
                  })
                ])
              })
            ])
          );
        } finally {
          (createBrowserClient as jest.Mock).mockReset();
          await adminClient.from('trip_members').delete().eq('trip_id', tripId);
          await adminClient.from('trips').delete().eq('id', tripId);
          await adminClient.from('friends').delete()
            .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        }
      });

      it('should execute SECURITY INVOKER activity RPCs without 42501 column privilege denials on profiles.email', async () => {
        // 1. Ensure user1 and user2 are accepted mutual friends
        await adminClient.from('friends').delete()
          .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        await adminClient.from('friends').insert({
          user1_id: user1.id,
          user2_id: user2.id,
          status: 'accepted'
        });

        const wineryPlaceId = `mock-winery-activity-${crypto.randomUUID()}`;
        createdWineryIds.push(wineryPlaceId);
        const { data: wineryRes } = await user1.client.rpc('ensure_winery', {
          p_winery_data: {
            id: wineryPlaceId,
            name: 'Activity Decoupling Winery',
            latitude: 42.5,
            longitude: -76.9
          }
        });
        const wineryId = typeof wineryRes === 'number' ? wineryRes : (wineryRes as any)?.id;

        const visitUuid = crypto.randomUUID();
        const favoriteUuid = crypto.randomUUID();

        try {
          // Insert activity ledger records for user2
          await adminClient.from('activity_ledger').insert([
            {
              user_id: user2.id,
              activity_type: 'visit',
              object_id: visitUuid,
              privacy_level: 'public',
              metadata: {
                winery_id: wineryId,
                winery_name: 'Activity Decoupling Winery',
                rating: 5,
                user_review: 'Exceptional Riesling',
                photos: []
              }
            },
            {
              user_id: user2.id,
              activity_type: 'favorite',
              object_id: favoriteUuid,
              privacy_level: 'public',
              metadata: {
                winery_id: wineryId,
                winery_name: 'Activity Decoupling Winery'
              }
            }
          ]);

          // 1. Friend Activity Feed
          const { data: feed, error: feedError } = await user1.client.rpc('get_friend_activity_feed', { p_limit: 10 });
          expect(feedError).toBeNull();
          expect(feed).not.toBeNull();
          const feedItem = (feed as any[])?.find((item: any) => item.activity_user_id === user2.id);
          expect(feedItem).toBeDefined();
          expect(feedItem.user_email).toBeNull();

          // 2. Friends Activity for Winery
          const { data: activity, error: activityError } = await user1.client.rpc('get_friends_activity_for_winery', { p_winery_id: wineryId });
          expect(activityError).toBeNull();
          expect(activity).not.toBeNull();
          const favItem = (activity as any)?.favoritedBy?.find((item: any) => item.id === user2.id);
          expect(favItem).toBeDefined();
          expect(favItem.email).toBeNull();

          // 3. Friends Ratings for Winery
          const { data: ratings, error: ratingsError } = await user1.client.rpc('get_friends_ratings_for_winery', { p_winery_id: wineryId });
          expect(ratingsError).toBeNull();
          expect(ratings).not.toBeNull();
          const ratingItem = (ratings as any[])?.find((item: any) => item.user_id === user2.id);
          expect(ratingItem).toBeDefined();
          expect(ratingItem.email).toBe('hidden');
        } finally {
          await adminClient.from('activity_ledger').delete().in('object_id', [visitUuid, favoriteUuid]);
          await adminClient.from('friends').delete()
            .or(`and(user1_id.eq.${user1.id},user2_id.eq.${user2.id}),and(user1_id.eq.${user2.id},user2_id.eq.${user1.id})`);
        }
      });
    });

    describe('Operational Hours Status & JSONB Non-Clobbering RPCs', () => {
      const anonClient = createClient(supabaseUrl, anonKey, {
        auth: { persistSession: false },
      });

      type TriStateHoursStatus = 'available' | 'unlisted' | null;

      interface BulkUpsertWineryPayload {
        google_place_id: string;
        name: string;
        address: string;
        latitude: number;
        longitude: number;
        enrichment_tier: 'basic' | 'enriched';
        last_enriched_at?: string | null;
        opening_hours?: Record<string, unknown> | null;
        opening_hours_status?: string | null;
        reviews?: Array<Record<string, unknown>> | Record<string, unknown> | string | null;
        generative_summary?: Record<string, unknown> | null;
        neighborhood_summary?: Record<string, unknown> | null;
        editorial_summary?: Record<string, unknown> | null;
        photo_references?: string[] | null;
        parking_options?: Record<string, unknown> | null;
        accessibility_flags?: Record<string, unknown> | null;
        varietals?: Array<Record<string, unknown>> | null;
      }

      interface PersistedWineryHoursRow {
        id: number;
        google_place_id: string;
        enrichment_tier: string | null;
        opening_hours: unknown;
        opening_hours_status: string | null;
        reviews?: unknown;
        generative_summary?: unknown;
        neighborhood_summary?: unknown;
        editorial_summary?: unknown;
        photo_references?: unknown;
        parking_options?: unknown;
        accessibility_flags?: unknown;
        varietals?: unknown;
      }

      interface WineryDetailsByIdRow {
        id: number;
        google_place_id: string;
        opening_hours: unknown;
        opening_hours_status: string | null;
        is_favorite: boolean;
        on_wishlist: boolean;
        user_visited: boolean;
        visits: unknown;
      }

      function isRecord(value: unknown): value is Record<string, unknown> {
        return typeof value === 'object' && value !== null && !Array.isArray(value);
      }

      function isPersistedWineryHoursRow(value: unknown): value is PersistedWineryHoursRow {
        if (!isRecord(value)) {
          return false;
        }
        return (
          typeof value.id === 'number' &&
          typeof value.google_place_id === 'string' &&
          (value.enrichment_tier === null || typeof value.enrichment_tier === 'string') &&
          'opening_hours' in value &&
          (value.opening_hours_status === null || typeof value.opening_hours_status === 'string')
        );
      }

      function isWineryDetailsByIdRow(value: unknown): value is WineryDetailsByIdRow {
        if (!isRecord(value)) {
          return false;
        }
        return (
          typeof value.id === 'number' &&
          typeof value.google_place_id === 'string' &&
          'opening_hours' in value &&
          'opening_hours_status' in value &&
          (value.opening_hours_status === null || typeof value.opening_hours_status === 'string') &&
          typeof value.is_favorite === 'boolean' &&
          typeof value.on_wishlist === 'boolean' &&
          typeof value.user_visited === 'boolean' &&
          'visits' in value
        );
      }

      function registerPlaceId(prefix: string): string {
        const placeId = `${prefix}-${crypto.randomUUID()}`;
        createdWineryIds.push(placeId);
        return placeId;
      }

      function buildBaseWineryPayload(
        placeId: string,
        overrides?: Partial<BulkUpsertWineryPayload>
      ): BulkUpsertWineryPayload {
        return {
          google_place_id: placeId,
          name: 'Operational Hours Test Winery',
          address: '100 Seneca Lake Rd',
          latitude: 42.68,
          longitude: -76.89,
          enrichment_tier: 'basic',
          ...overrides,
        };
      }

      it('stores opening_hours_status = available for all valid opening_hours structures', async () => {
        const idPeriods = registerPlaceId('hours-periods');
        const idWeekdayText = registerPlaceId('hours-weekday-text');
        const idWeekdayDescriptions = registerPlaceId('hours-weekday-desc');

        const periodsSchedule: Record<string, unknown> = {
          periods: [{ open: { day: 0, hour: 0, minute: 0 } }],
        };
        const weekdayTextSchedule: Record<string, unknown> = {
          weekday_text: ['Monday: 10:00 AM – 5:00 PM'],
        };
        const weekdayDescriptionsSchedule: Record<string, unknown> = {
          weekdayDescriptions: ['Monday: 10:00 AM – 5:00 PM'],
        };

        const payload: BulkUpsertWineryPayload[] = [
          buildBaseWineryPayload(idPeriods, {
            enrichment_tier: 'enriched',
            opening_hours: periodsSchedule,
            opening_hours_status: 'available',
          }),
          buildBaseWineryPayload(idWeekdayText, {
            enrichment_tier: 'enriched',
            opening_hours: weekdayTextSchedule,
            opening_hours_status: null,
          }),
          buildBaseWineryPayload(idWeekdayDescriptions, {
            enrichment_tier: 'enriched',
            opening_hours: weekdayDescriptionsSchedule,
            opening_hours_status: 'available',
          }),
        ];

        const { error: upsertError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: payload,
        });
        expect(upsertError).toBeNull();

        const { data, error } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status')
          .in('google_place_id', [idPeriods, idWeekdayText, idWeekdayDescriptions]);

        expect(error).toBeNull();
        expect(Array.isArray(data)).toBe(true);
        const rows = Array.isArray(data) ? data : [];
        expect(rows).toHaveLength(3);

        const byPlaceId = new Map<string, PersistedWineryHoursRow>();
        for (const rawRow of rows) {
          expect(isPersistedWineryHoursRow(rawRow)).toBe(true);
          if (isPersistedWineryHoursRow(rawRow)) {
            byPlaceId.set(rawRow.google_place_id, rawRow);
          }
        }

        expect(byPlaceId.get(idPeriods)?.opening_hours_status).toBe('available');
        expect(byPlaceId.get(idPeriods)?.opening_hours).toEqual(periodsSchedule);

        expect(byPlaceId.get(idWeekdayText)?.opening_hours_status).toBe('available');
        expect(byPlaceId.get(idWeekdayText)?.opening_hours).toEqual(weekdayTextSchedule);

        expect(byPlaceId.get(idWeekdayDescriptions)?.opening_hours_status).toBe('available');
        expect(byPlaceId.get(idWeekdayDescriptions)?.opening_hours).toEqual(weekdayDescriptionsSchedule);
      });

      it('stores opening_hours_status = unlisted and SQL NULL opening_hours for authoritative enriched unlisted payloads', async () => {
        const placeId = registerPlaceId('hours-unlisted');

        const { error: upsertError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(placeId, {
              enrichment_tier: 'enriched',
              last_enriched_at: new Date().toISOString(),
              opening_hours: null,
              opening_hours_status: 'unlisted',
            }),
          ],
        });
        expect(upsertError).toBeNull();

        const { data, error } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status')
          .eq('google_place_id', placeId)
          .is('opening_hours', null)
          .maybeSingle();

        expect(error).toBeNull();
        expect(data).not.toBeNull();
        expect(isPersistedWineryHoursRow(data)).toBe(true);
        if (isPersistedWineryHoursRow(data)) {
          expect(data.opening_hours).toBeNull();
          expect(data.opening_hours_status).toBe('unlisted');
        }
      });

      it('transitions opening_hours_status bidirectionally between unlisted and available while clearing stale hours to SQL NULL', async () => {
        const placeId = registerPlaceId('hours-bidirectional');
        const validSchedule: Record<string, unknown> = {
          periods: [
            {
              open: { day: 5, hour: 11, minute: 0 },
              close: { day: 5, hour: 18, minute: 0 },
            },
          ],
          weekdayDescriptions: ['Friday: 11:00 AM – 6:00 PM'],
        };

        // Step 1: Seed 'unlisted'
        const { error: seedError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(placeId, {
              enrichment_tier: 'enriched',
              last_enriched_at: new Date().toISOString(),
              opening_hours: null,
              opening_hours_status: 'unlisted',
            }),
          ],
        });
        expect(seedError).toBeNull();

        const { data: step1Row, error: step1Error } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status')
          .eq('google_place_id', placeId)
          .is('opening_hours', null)
          .maybeSingle();
        expect(step1Error).toBeNull();
        expect(isPersistedWineryHoursRow(step1Row)).toBe(true);
        if (isPersistedWineryHoursRow(step1Row)) {
          expect(step1Row.opening_hours).toBeNull();
          expect(step1Row.opening_hours_status).toBe('unlisted');
        }

        // Step 2: Transition 'unlisted' -> 'available'
        const { error: availableError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(placeId, {
              enrichment_tier: 'enriched',
              opening_hours: validSchedule,
              opening_hours_status: 'available',
            }),
          ],
        });
        expect(availableError).toBeNull();

        const { data: step2Row, error: step2Error } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status')
          .eq('google_place_id', placeId)
          .maybeSingle();
        expect(step2Error).toBeNull();
        expect(isPersistedWineryHoursRow(step2Row)).toBe(true);
        if (isPersistedWineryHoursRow(step2Row)) {
          expect(step2Row.opening_hours_status).toBe('available');
          expect(step2Row.opening_hours).toEqual(validSchedule);
        }

        // Step 3: Transition 'available' -> 'unlisted' (actively clearing stale hours to SQL NULL)
        const { error: unlistedError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(placeId, {
              enrichment_tier: 'enriched',
              opening_hours: null,
              opening_hours_status: 'unlisted',
            }),
          ],
        });
        expect(unlistedError).toBeNull();

        const { data: step3Row, error: step3Error } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status')
          .eq('google_place_id', placeId)
          .is('opening_hours', null)
          .maybeSingle();
        expect(step3Error).toBeNull();
        expect(step3Row).not.toBeNull();
        expect(isPersistedWineryHoursRow(step3Row)).toBe(true);
        if (isPersistedWineryHoursRow(step3Row)) {
          expect(step3Row.opening_hours).toBeNull();
          expect(step3Row.opening_hours_status).toBe('unlisted');
        }
      });

      it('does not clobber enriched JSONB fields on basic upserts and persists enriched zero-review arrays', async () => {
        // Sub-scenario 4A: Enriched 'available' winery vs basic clobber payloads
        const enrichedPlaceId = registerPlaceId('hours-nonclobber-enriched');
        const openingHours: Record<string, unknown> = {
          periods: [
            {
              open: { day: 6, hour: 10, minute: 0 },
              close: { day: 6, hour: 17, minute: 0 },
            },
          ],
          weekdayDescriptions: ['Saturday: 10:00 AM – 5:00 PM'],
        };
        const reviews: Array<Record<string, unknown>> = [
          {
            author_name: 'Alice',
            rating: 5,
            text: 'Great dry Riesling',
            time: 1700000000,
          },
        ];
        const generativeSummary: Record<string, unknown> = {
          overview: { text: 'Lakeside estate.' },
        };
        const neighborhoodSummary: Record<string, unknown> = {
          overview: { text: 'Seneca Lake.' },
        };
        const editorialSummary: Record<string, unknown> = {
          overview: { text: 'Historic tasting room.' },
        };
        const photoReferences: string[] = ['places/test/photos/1'];
        const parkingOptions: Record<string, unknown> = { freeParkingLot: true };
        const accessibilityFlags: Record<string, unknown> = {
          wheelchairAccessibleEntrance: true,
        };
        const varietals: Array<Record<string, unknown>> = [{ name: 'Riesling' }];

        const { error: seedError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(enrichedPlaceId, {
              enrichment_tier: 'enriched',
              last_enriched_at: new Date().toISOString(),
              opening_hours: openingHours,
              opening_hours_status: 'available',
              reviews,
              generative_summary: generativeSummary,
              neighborhood_summary: neighborhoodSummary,
              editorial_summary: editorialSummary,
              photo_references: photoReferences,
              parking_options: parkingOptions,
              accessibility_flags: accessibilityFlags,
              varietals,
            }),
          ],
        });
        expect(seedError).toBeNull();

        // Basic upsert #1 sending nulls and empty reviews array
        const { error: basic1Error } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(enrichedPlaceId, {
              enrichment_tier: 'basic',
              opening_hours: null,
              opening_hours_status: null,
              reviews: [],
              generative_summary: null,
              neighborhood_summary: null,
              editorial_summary: null,
              photo_references: null,
              parking_options: null,
              accessibility_flags: null,
              varietals: null,
            }),
          ],
        });
        expect(basic1Error).toBeNull();

        const { data: afterBasic1, error: afterBasic1Error } = await adminClient
          .from('wineries')
          .select(
            'id, google_place_id, enrichment_tier, opening_hours, opening_hours_status, reviews, generative_summary, neighborhood_summary, editorial_summary, photo_references, parking_options, accessibility_flags, varietals'
          )
          .eq('google_place_id', enrichedPlaceId)
          .maybeSingle();

        expect(afterBasic1Error).toBeNull();
        expect(isPersistedWineryHoursRow(afterBasic1)).toBe(true);
        if (isPersistedWineryHoursRow(afterBasic1)) {
          expect(afterBasic1.enrichment_tier).toBe('enriched');
          expect(afterBasic1.opening_hours).toEqual(openingHours);
          expect(afterBasic1.opening_hours_status).toBe('available');
          expect(afterBasic1.reviews).toEqual(reviews);
          expect(afterBasic1.generative_summary).toEqual(generativeSummary);
          expect(afterBasic1.neighborhood_summary).toEqual(neighborhoodSummary);
          expect(afterBasic1.editorial_summary).toEqual(editorialSummary);
          expect(afterBasic1.photo_references).toEqual(photoReferences);
          expect(afterBasic1.parking_options).toEqual(parkingOptions);
          expect(afterBasic1.accessibility_flags).toEqual(accessibilityFlags);
          expect(afterBasic1.varietals).toEqual(varietals);
        }

        // Basic upsert #2 sending empty object opening_hours and empty reviews array
        const { error: basic2Error } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(enrichedPlaceId, {
              enrichment_tier: 'basic',
              opening_hours: {},
              opening_hours_status: null,
              reviews: [],
            }),
          ],
        });
        expect(basic2Error).toBeNull();

        const { data: afterBasic2, error: afterBasic2Error } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status, reviews')
          .eq('google_place_id', enrichedPlaceId)
          .maybeSingle();

        expect(afterBasic2Error).toBeNull();
        expect(isPersistedWineryHoursRow(afterBasic2)).toBe(true);
        if (isPersistedWineryHoursRow(afterBasic2)) {
          expect(afterBasic2.opening_hours).toEqual(openingHours);
          expect(afterBasic2.opening_hours_status).toBe('available');
          expect(afterBasic2.reviews).toEqual(reviews);
        }

        // Sub-scenario 4B: Enriched 'unlisted' + zero-review winery vs basic upsert
        const unlistedPlaceId = registerPlaceId('hours-nonclobber-unlisted');
        const { error: seedUnlistedError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(unlistedPlaceId, {
              enrichment_tier: 'enriched',
              opening_hours: null,
              opening_hours_status: 'unlisted',
              reviews: [],
            }),
          ],
        });
        expect(seedUnlistedError).toBeNull();

        const { data: unlistedSeeded, error: unlistedSeededError } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status, reviews')
          .eq('google_place_id', unlistedPlaceId)
          .is('opening_hours', null)
          .maybeSingle();

        expect(unlistedSeededError).toBeNull();
        expect(isPersistedWineryHoursRow(unlistedSeeded)).toBe(true);
        if (isPersistedWineryHoursRow(unlistedSeeded)) {
          expect(unlistedSeeded.opening_hours).toBeNull();
          expect(unlistedSeeded.opening_hours_status).toBe('unlisted');
          expect(unlistedSeeded.reviews).toEqual([]);
        }

        const { error: basicUnlistedError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(unlistedPlaceId, {
              enrichment_tier: 'basic',
              opening_hours: null,
              opening_hours_status: null,
              reviews: [],
            }),
          ],
        });
        expect(basicUnlistedError).toBeNull();

        const { data: unlistedAfterBasic, error: unlistedAfterBasicError } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status, reviews')
          .eq('google_place_id', unlistedPlaceId)
          .is('opening_hours', null)
          .maybeSingle();

        expect(unlistedAfterBasicError).toBeNull();
        expect(isPersistedWineryHoursRow(unlistedAfterBasic)).toBe(true);
        if (isPersistedWineryHoursRow(unlistedAfterBasic)) {
          expect(unlistedAfterBasic.opening_hours).toBeNull();
          expect(unlistedAfterBasic.opening_hours_status).toBe('unlisted');
          expect(unlistedAfterBasic.reviews).toEqual([]);
        }

        // Sub-scenario 4C: Enriched non-array reviews payloads normalize to SQL NULL and never clobber existing reviews
        const malformedReviewsInsertId = registerPlaceId('reviews-non-array-insert');
        const { error: malformedInsertError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(malformedReviewsInsertId, {
              enrichment_tier: 'enriched',
              reviews: {},
            }),
          ],
        });
        expect(malformedInsertError).toBeNull();

        const { data: malformedInsertRow, error: malformedInsertSelectError } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status, reviews')
          .eq('google_place_id', malformedReviewsInsertId)
          .is('reviews', null)
          .maybeSingle();

        expect(malformedInsertSelectError).toBeNull();
        expect(malformedInsertRow).not.toBeNull();
        expect(isPersistedWineryHoursRow(malformedInsertRow)).toBe(true);
        if (isPersistedWineryHoursRow(malformedInsertRow)) {
          expect(malformedInsertRow.reviews).toBeNull();
        }

        const { error: malformedUpdateError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(enrichedPlaceId, {
              enrichment_tier: 'enriched',
              reviews: {},
            }),
          ],
        });
        expect(malformedUpdateError).toBeNull();

        const { data: afterMalformedUpdate, error: afterMalformedUpdateError } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status, reviews')
          .eq('google_place_id', enrichedPlaceId)
          .maybeSingle();

        expect(afterMalformedUpdateError).toBeNull();
        expect(isPersistedWineryHoursRow(afterMalformedUpdate)).toBe(true);
        if (isPersistedWineryHoursRow(afterMalformedUpdate)) {
          expect(afterMalformedUpdate.reviews).toEqual(reviews);
        }
      });

      it('normalizes invalid or empty opening_hours payloads to SQL NULL without stamping available', async () => {
        const idNull = registerPlaceId('hours-invalid-null');
        const idEmptyObj = registerPlaceId('hours-invalid-empty');
        const idOpenNowOnly = registerPlaceId('hours-invalid-open-now');
        const idAdversarial = registerPlaceId('hours-invalid-adversarial');

        const { error: upsertError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(idNull, {
              enrichment_tier: 'basic',
              opening_hours: null,
              opening_hours_status: null,
            }),
            buildBaseWineryPayload(idEmptyObj, {
              enrichment_tier: 'basic',
              opening_hours: {},
              opening_hours_status: null,
            }),
            buildBaseWineryPayload(idOpenNowOnly, {
              enrichment_tier: 'basic',
              opening_hours: { open_now: true },
              opening_hours_status: null,
            }),
            buildBaseWineryPayload(idAdversarial, {
              enrichment_tier: 'enriched',
              opening_hours: {
                open_now: true,
                periods: [],
                weekday_text: [],
                weekdayDescriptions: [],
              },
              opening_hours_status: 'available',
            }),
          ],
        });
        expect(upsertError).toBeNull();

        for (const placeId of [idNull, idEmptyObj, idOpenNowOnly, idAdversarial]) {
          const { data, error } = await adminClient
            .from('wineries')
            .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status')
            .eq('google_place_id', placeId)
            .is('opening_hours', null)
            .maybeSingle();

          expect(error).toBeNull();
          expect(data).not.toBeNull();
          expect(isPersistedWineryHoursRow(data)).toBe(true);
          if (isPersistedWineryHoursRow(data)) {
            expect(data.opening_hours).toBeNull();
            expect(data.opening_hours_status).toBeNull();
          }
        }
      });

      it('rejects invalid opening_hours_status values via CHECK constraint (23514)', async () => {
        // Sub-check 6A: Direct INSERT
        const badInsertId = registerPlaceId('hours-bad-insert');
        const { error: badInsertError } = await adminClient.from('wineries').insert({
          google_place_id: badInsertId,
          name: 'Bad Status Insert',
          address: '1 Bad Way',
          latitude: 42.5,
          longitude: -76.9,
          opening_hours_status: 'unknown',
        });
        expect(badInsertError).not.toBeNull();
        expect(badInsertError?.code).toBe('23514');

        const { data: badInsertRow } = await adminClient
          .from('wineries')
          .select('id')
          .eq('google_place_id', badInsertId)
          .maybeSingle();
        expect(badInsertRow).toBeNull();

        // Sub-check 6B: Direct UPDATE
        const validUpdateId = registerPlaceId('hours-bad-update');
        const { error: validInsertError } = await adminClient.from('wineries').insert({
          google_place_id: validUpdateId,
          name: 'Valid Status Winery',
          address: '2 Valid Way',
          latitude: 42.5,
          longitude: -76.9,
        });
        expect(validInsertError).toBeNull();

        const { error: badUpdateError } = await adminClient
          .from('wineries')
          .update({ opening_hours_status: 'broken' })
          .eq('google_place_id', validUpdateId);
        expect(badUpdateError).not.toBeNull();
        expect(badUpdateError?.code).toBe('23514');

        // Sub-check 6C: bulk_upsert_wineries RPC
        const badRpcId = registerPlaceId('hours-bad-rpc');
        const { error: badRpcError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(badRpcId, {
              enrichment_tier: 'enriched',
              opening_hours: null,
              opening_hours_status: 'invalid_state',
            }),
          ],
        });
        expect(badRpcError).not.toBeNull();
        expect(badRpcError?.code).toBe('23514');

        const { data: badRpcRow } = await adminClient
          .from('wineries')
          .select('id')
          .eq('google_place_id', badRpcId)
          .maybeSingle();
        expect(badRpcRow).toBeNull();
      });

      it('returns opening_hours_status from get_winery_details_by_id while preserving SECURITY INVOKER isolation and service_role-only bulk_upsert_wineries', async () => {
        const availPlaceId = registerPlaceId('details-avail');
        const unlistedPlaceId = registerPlaceId('details-unlisted');
        const basicPlaceId = registerPlaceId('details-basic');
        const availSchedule: Record<string, unknown> = {
          periods: [
            {
              open: { day: 3, hour: 10, minute: 0 },
              close: { day: 3, hour: 17, minute: 0 },
            },
          ],
          weekdayDescriptions: ['Wednesday: 10:00 AM – 5:00 PM'],
        };

        const { error: seedError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: [
            buildBaseWineryPayload(availPlaceId, {
              enrichment_tier: 'enriched',
              opening_hours: availSchedule,
              opening_hours_status: 'available',
            }),
            buildBaseWineryPayload(unlistedPlaceId, {
              enrichment_tier: 'enriched',
              opening_hours: null,
              opening_hours_status: 'unlisted',
            }),
            buildBaseWineryPayload(basicPlaceId, {
              enrichment_tier: 'basic',
              opening_hours: null,
              opening_hours_status: null,
            }),
          ],
        });
        expect(seedError).toBeNull();

        const { data: seededRows, error: fetchIdsError } = await adminClient
          .from('wineries')
          .select('id, google_place_id, enrichment_tier, opening_hours, opening_hours_status')
          .in('google_place_id', [availPlaceId, unlistedPlaceId, basicPlaceId]);
        expect(fetchIdsError).toBeNull();

        const idByPlace = new Map<string, number>();
        for (const rawRow of Array.isArray(seededRows) ? seededRows : []) {
          expect(isPersistedWineryHoursRow(rawRow)).toBe(true);
          if (isPersistedWineryHoursRow(rawRow)) {
            idByPlace.set(rawRow.google_place_id, rawRow.id);
          }
        }

        const availWineryId = idByPlace.get(availPlaceId);
        const unlistedWineryId = idByPlace.get(unlistedPlaceId);
        const basicWineryId = idByPlace.get(basicPlaceId);
        expect(typeof availWineryId).toBe('number');
        expect(typeof unlistedWineryId).toBe('number');
        expect(typeof basicWineryId).toBe('number');
        if (
          availWineryId === undefined ||
          unlistedWineryId === undefined ||
          basicWineryId === undefined
        ) {
          return;
        }

        // Sub-check 7A: Authenticated tri-state projection
        const projectionCases: Array<{
          wineryId: number;
          expectedStatus: TriStateHoursStatus;
          expectedHours: Record<string, unknown> | null;
        }> = [
          {
            wineryId: availWineryId,
            expectedStatus: 'available',
            expectedHours: availSchedule,
          },
          {
            wineryId: unlistedWineryId,
            expectedStatus: 'unlisted',
            expectedHours: null,
          },
          {
            wineryId: basicWineryId,
            expectedStatus: null,
            expectedHours: null,
          },
        ];

        for (const testCase of projectionCases) {
          const { data: detailData, error: detailError } = await user1.client.rpc(
            'get_winery_details_by_id',
            { p_winery_id: testCase.wineryId }
          );
          expect(detailError).toBeNull();
          expect(Array.isArray(detailData)).toBe(true);
          const rows = Array.isArray(detailData) ? detailData : [];
          expect(rows).toHaveLength(1);
          expect(isWineryDetailsByIdRow(rows[0])).toBe(true);
          if (isWineryDetailsByIdRow(rows[0])) {
            expect(rows[0].opening_hours_status).toBe(testCase.expectedStatus);
            expect(rows[0].opening_hours).toEqual(testCase.expectedHours);
          }
        }

        // Sub-check 7B: SECURITY INVOKER isolation & anon denial on get_winery_details_by_id
        const { error: anonDetailsError } = await anonClient.rpc('get_winery_details_by_id', {
          p_winery_id: availWineryId,
        });
        expect(anonDetailsError).not.toBeNull();
        expect(anonDetailsError?.code).toBe('42501');

        let seededVisitId: number | null = null;
        try {
          const { data: seededVisit, error: visitSeedError } = await adminClient
            .from('visits')
            .insert({
              user_id: user2.id,
              winery_id: availWineryId,
              visit_date: getTodayLocal(),
              rating: 5,
              user_review: 'Private note',
              is_private: true,
            })
            .select('id')
            .single();
          expect(visitSeedError).toBeNull();
          if (isRecord(seededVisit) && typeof seededVisit.id === 'number') {
            seededVisitId = seededVisit.id;
          }

          const { error: favSeedError } = await adminClient.from('favorites').insert({
            user_id: user2.id,
            winery_id: availWineryId,
          });
          expect(favSeedError).toBeNull();

          const { error: wishSeedError } = await adminClient.from('wishlist').insert({
            user_id: user2.id,
            winery_id: availWineryId,
          });
          expect(wishSeedError).toBeNull();

          const { data: user1Details, error: user1DetailsError } = await user1.client.rpc(
            'get_winery_details_by_id',
            { p_winery_id: availWineryId }
          );
          expect(user1DetailsError).toBeNull();
          const user1Rows = Array.isArray(user1Details) ? user1Details : [];
          expect(user1Rows).toHaveLength(1);
          expect(isWineryDetailsByIdRow(user1Rows[0])).toBe(true);
          if (isWineryDetailsByIdRow(user1Rows[0])) {
            expect(user1Rows[0].opening_hours_status).toBe('available');
            expect(user1Rows[0].is_favorite).toBe(false);
            expect(user1Rows[0].on_wishlist).toBe(false);
            expect(user1Rows[0].user_visited).toBe(false);
            expect(user1Rows[0].visits).toEqual([]);
          }

          const { data: user2Details, error: user2DetailsError } = await user2.client.rpc(
            'get_winery_details_by_id',
            { p_winery_id: availWineryId }
          );
          expect(user2DetailsError).toBeNull();
          const user2Rows = Array.isArray(user2Details) ? user2Details : [];
          expect(user2Rows).toHaveLength(1);
          expect(isWineryDetailsByIdRow(user2Rows[0])).toBe(true);
          if (isWineryDetailsByIdRow(user2Rows[0])) {
            expect(user2Rows[0].opening_hours_status).toBe('available');
            expect(user2Rows[0].is_favorite).toBe(true);
            expect(user2Rows[0].on_wishlist).toBe(true);
            expect(user2Rows[0].user_visited).toBe(true);
            expect(Array.isArray(user2Rows[0].visits)).toBe(true);
            expect(user2Rows[0].visits).toHaveLength(1);
          }
        } finally {
          if (seededVisitId !== null) {
            await adminClient
              .from('activity_ledger')
              .delete()
              .eq('object_id', String(seededVisitId));
            await adminClient.from('visits').delete().eq('id', seededVisitId);
          }
          await adminClient
            .from('favorites')
            .delete()
            .eq('user_id', user2.id)
            .eq('winery_id', availWineryId);
          await adminClient
            .from('wishlist')
            .delete()
            .eq('user_id', user2.id)
            .eq('winery_id', availWineryId);
        }

        // Sub-check 7C: service_role-only execution guard on bulk_upsert_wineries
        const privPlaceId = registerPlaceId('hours-priv-check');
        const privPayload: BulkUpsertWineryPayload[] = [
          buildBaseWineryPayload(privPlaceId, {
            enrichment_tier: 'enriched',
            opening_hours: availSchedule,
            opening_hours_status: 'available',
          }),
        ];

        const { error: anonBulkError } = await anonClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: privPayload,
        });
        expect(anonBulkError).not.toBeNull();
        expect(anonBulkError?.code).toBe('42501');

        const { error: authBulkError } = await user1.client.rpc('bulk_upsert_wineries', {
          p_wineries_data: privPayload,
        });
        expect(authBulkError).not.toBeNull();
        expect(authBulkError?.code).toBe('42501');

        const { error: serviceBulkError } = await adminClient.rpc('bulk_upsert_wineries', {
          p_wineries_data: privPayload,
        });
        expect(serviceBulkError).toBeNull();
      });
    });
});

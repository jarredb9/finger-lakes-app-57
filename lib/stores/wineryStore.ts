import { createWithEqualityFn } from 'zustand/traditional';
import { persist, createJSONStorage } from 'zustand/middleware';
import {
  Winery,
  Visit,
  GooglePlaceId,
  WineryDbId,
  MapMarkerRpc,
  OpeningHoursStatus,
  toGooglePlaceId,
  toWineryDbId,
} from '@/lib/types';
import { createClient } from '@/utils/supabase/client';
import { invokeFunction } from '@/lib/utils';
import {
  standardizeWineryData,
  GoogleWinery,
  isRecord,
  hasValidOpeningHours,
  parseOpeningHoursStatus,
} from '@/lib/utils/winery';
import { WineryService } from '@/lib/services/wineryService';
import { enqueueIfOffline, handleSyncError } from './sync-utils';
import { idbStorage } from './idb-persist-storage';
import { isE2E, shouldMockWineries } from './e2e-utils';
import { useMapStore } from './mapStore';

export interface WineryState {
  // Master Cache
  persistentWineries: Winery[];
  isLoading: boolean;
  error: string | null;

  // UI State
  loadingWineryId: string | null;
  pendingAiEnrichment: Record<string, number>;

  // Cache & Query operations
  getWinery: (id: string) => Winery | undefined;
  upsertWinery: (winery: Winery) => void;
  bulkUpsertWineries: (wineries: Winery[]) => void;
  hydrateWineries: (markers: (GoogleWinery | MapMarkerRpc)[]) => void;
  ensureInDb: (wineryId: string) => Promise<WineryDbId | null>;
  upsertEnrichedWinery: (winery: Winery) => Promise<WineryDbId | null>;

  // Remote Actions
  fetchWineryData: (userId: string) => Promise<void>;
  ensureWineryDetails: (placeId: GooglePlaceId) => Promise<Winery | null>;
  toggleFavorite: (target: string | Winery) => Promise<void>;
  toggleWishlist: (target: string | Winery) => Promise<void>;
  toggleFavoritePrivacy: (wineryId: GooglePlaceId | string) => Promise<void>;
  toggleWishlistPrivacy: (wineryId: GooglePlaceId | string) => Promise<void>;
  updateWinery: (id: GooglePlaceId, updates: Partial<Winery>) => void;

  // Visit Compatibility Operations (ST-03: visits stored in visitStore)
  addVisitToWinery: (wineryId: GooglePlaceId | string, visit?: Visit) => void;
  optimisticallyUpdateVisit: (visitId: string, visitData: Partial<Visit>) => void;
  optimisticallyDeleteVisit: (visitId: string, wineryId?: GooglePlaceId | string) => void;
  replaceVisit: (wineryId: GooglePlaceId, tempId: string, finalVisit: Visit) => void;
  confirmOptimisticUpdate: (updatedVisit?: Visit) => void;
  revertOptimisticUpdate: () => void;

  // Reactive Selectors / Getters
  getWineries: () => Winery[];
  getVisited: () => Winery[];
  getWishlist: () => Winery[];
  getFavorites: () => Winery[];

  reset: () => void;
}

const PENDING_AI_COOLDOWN_MS = 60_000;
const PENDING_AI_POLL_DELAYS_MS: readonly number[] = [4_000, 10_000, 20_000];
const inFlightRevalidations = new Set<string>();
const inFlightForegroundDetails = new Map<string, Promise<Winery | null>>();
const pendingAiPollTimers = new Map<string, ReturnType<typeof setTimeout>>();
const pendingAiExpiryTimers = new Map<string, ReturnType<typeof setTimeout>>();
let storeResetEpoch = 0;

function hasResolvedOpeningHours(
  openingHours: unknown,
  status?: OpeningHoursStatus | null
): boolean {
  return hasValidOpeningHours(openingHours) || status === 'unlisted';
}

function extractSummaryText(summary: unknown): string | null {
  if (typeof summary === 'string') {
    const trimmed = summary.trim();
    return trimmed.length > 0 ? trimmed : null;
  }
  if (!isRecord(summary)) {
    return null;
  }
  const overview = summary['overview'];
  if (isRecord(overview) && typeof overview['text'] === 'string') {
    const trimmed = overview['text'].trim();
    if (trimmed.length > 0) {
      return trimmed;
    }
  }
  if (typeof summary['text'] === 'string') {
    const trimmed = summary['text'].trim();
    if (trimmed.length > 0) {
      return trimmed;
    }
  }
  return null;
}

function hasValidGenerativeSummary(summary: unknown): boolean {
  return extractSummaryText(summary) !== null;
}

function isAiEnrichmentPending(payload: unknown): boolean {
  return isRecord(payload) && payload['ai_enrichment_pending'] === true;
}

function isPendingAiCooldownActive(
  placeId: string,
  pendingMap: Record<string, number>
): boolean {
  const expiry = pendingMap[placeId];
  return typeof expiry === 'number' && expiry > Date.now();
}

function clearPendingAiPollTimer(placeId: string): void {
  const timerId = pendingAiPollTimers.get(placeId);
  if (timerId !== undefined) {
    clearTimeout(timerId);
    pendingAiPollTimers.delete(placeId);
  }
}

function clearPendingAiExpiryTimer(placeId: string): void {
  const timerId = pendingAiExpiryTimers.get(placeId);
  if (timerId !== undefined) {
    clearTimeout(timerId);
    pendingAiExpiryTimers.delete(placeId);
  }
}

function clearAllPendingAiTimers(): void {
  for (const timerId of pendingAiPollTimers.values()) {
    clearTimeout(timerId);
  }
  pendingAiPollTimers.clear();
  for (const timerId of pendingAiExpiryTimers.values()) {
    clearTimeout(timerId);
  }
  pendingAiExpiryTimers.clear();
}

const sanitizeWineryForCache = (winery: Winery): Winery => {
  // ST-03: Strip duplicated visit array from winery cache; visitStore is single source of truth
  return {
    ...winery,
    visits: [],
    userVisited: winery.userVisited ?? (Array.isArray(winery.visits) && winery.visits.length > 0),
  };
};

export const useWineryStore = createWithEqualityFn<WineryState>()(
  persist(
    (set, get) => ({
      persistentWineries: [],
      isLoading: false,
      error: null,
      loadingWineryId: null,
      pendingAiEnrichment: {},

      getWinery: (id) => get().persistentWineries.find(w =>
        w.id === id ||
        (w.dbId && String(w.dbId) === String(id)) ||
        (w as any).googleId === id
      ),

      upsertWinery: (winery) => {
        set(state => {
          const rawWinery = winery as any;
          const exists = state.persistentWineries.find(w =>
            w.id === winery.id ||
            (rawWinery.google_place_id && w.id === rawWinery.google_place_id) ||
            (winery.id && w.id === String(winery.id)) ||
            (w.dbId && (w.dbId === winery.dbId || Number(w.dbId) === Number(winery.id)))
          );
          const standardized = standardizeWineryData(winery, exists, { preserveUserFlags: true });
          if (!standardized) return {};
          const sanitized = sanitizeWineryForCache(standardized);
          if (exists) {
            return {
              persistentWineries: state.persistentWineries.map(w =>
                w.id === exists.id ? sanitized : w
              ),
            };
          }
          return { persistentWineries: [...state.persistentWineries, sanitized] };
        });
      },

      bulkUpsertWineries: (wineries) => {
        set(state => {
          const current = [...state.persistentWineries];
          wineries.forEach(w => {
            const rawW = w as any;
            const idx = current.findIndex(existing =>
              existing.id === w.id ||
              (rawW.google_place_id && existing.id === rawW.google_place_id) ||
              (w.id && existing.id === String(w.id)) ||
              (existing.dbId && (existing.dbId === w.dbId || Number(existing.dbId) === Number(w.id)))
            );
            const exists = idx !== -1 ? current[idx] : undefined;
            const standardized = standardizeWineryData(w, exists, { preserveUserFlags: true });
            if (standardized) {
              const sanitized = sanitizeWineryForCache(standardized);
              if (idx !== -1) {
                current[idx] = sanitized;
              } else {
                current.push(sanitized);
              }
            }
          });
          return { persistentWineries: current };
        });
      },

      hydrateWineries: (markers) => {
        set(state => {
          const currentWineries = state.persistentWineries;
          const hydrated = markers.map(m => {
            const placeId = 'place_id' in m ? m.place_id : undefined;
            const mId = m.google_place_id || placeId || (typeof m.id === 'string' ? m.id : undefined);
            const existing = currentWineries.find(w => w.id === mId);
            const standardized = standardizeWineryData(m, existing);
            return standardized ? sanitizeWineryForCache(standardized) : null;
          }).filter((w): w is Winery => w !== null);

          const markerIds = new Set(markers.map(m => {
            const placeId = 'place_id' in m ? m.place_id : undefined;
            return m.google_place_id || placeId || (typeof m.id === 'string' ? m.id : undefined);
          }));
          const extras = currentWineries.filter(w => !markerIds.has(w.id));

          return { persistentWineries: [...hydrated, ...extras] };
        });
      },

      ensureInDb: async (wineryId) => {
        const winery = get().getWinery(wineryId);
        if (!winery) return null;

        const dbId = await WineryService.ensureInDb(winery);
        if (dbId && dbId !== winery.dbId) {
          get().upsertWinery({ ...winery, dbId });
        }
        return dbId;
      },

      upsertEnrichedWinery: async (winery) => {
        get().upsertWinery(winery);
        const dbId = await WineryService.upsertEnrichedWinery(winery);
        if (dbId) {
          get().upsertWinery({ ...winery, dbId });
        }
        return dbId;
      },

      fetchWineryData: async (userId: string) => {
        try {
          const supabase = createClient();
          const { data, error } = await supabase.rpc('get_map_markers', { p_user_id: userId });
          if (error) {
            console.error('Failed to fetch map markers:', error);
            return;
          }
          if (data) {
            get().hydrateWineries(data as unknown as MapMarkerRpc[]);
          }
        } catch (err) {
          console.error('Error in fetchWineryData:', err);
        }
      },

      ensureWineryDetails: async (placeId: GooglePlaceId) => {
        const existing = get().getWinery(placeId);

        if (isE2E() && shouldMockWineries()) {
          // @ts-ignore
          const skipDetailsMock = typeof window !== 'undefined' && window._E2E_SKIP_DETAILS_MOCK;
          if (!skipDetailsMock) {
            return existing || null;
          }
        }

        const canonicalId =
          existing?.id && !/^\d+$/.test(existing.id) ? existing.id : String(placeId);

        const clearPendingAiEnrichment = (targetId: string): void => {
          clearPendingAiPollTimer(targetId);
          clearPendingAiExpiryTimer(targetId);
          set((state) => {
            if (!(targetId in state.pendingAiEnrichment)) {
              return {};
            }
            const nextEntries = Object.entries(state.pendingAiEnrichment).filter(
              ([key]) => key !== targetId
            );
            return {
              pendingAiEnrichment: Object.fromEntries(nextEntries),
            };
          });
        };

        const setPendingAiEnrichment = (targetId: string): void => {
          clearPendingAiExpiryTimer(targetId);
          const expiryEpoch = storeResetEpoch;
          set((state) => ({
            pendingAiEnrichment: {
              ...state.pendingAiEnrichment,
              [targetId]: Date.now() + PENDING_AI_COOLDOWN_MS,
            },
          }));
          const expiryTimerId = setTimeout(() => {
            pendingAiExpiryTimers.delete(targetId);
            if (expiryEpoch === storeResetEpoch) {
              clearPendingAiEnrichment(targetId);
            }
          }, PENDING_AI_COOLDOWN_MS);
          pendingAiExpiryTimers.set(targetId, expiryTimerId);
        };

        const schedulePendingAiPolls = (
          targetId: string,
          dbId: WineryDbId,
          initialSummaryText: string | null
        ): void => {
          clearPendingAiPollTimer(targetId);
          const pollEpoch = storeResetEpoch;

          const runPoll = (attemptIndex: number): void => {
            pendingAiPollTimers.delete(targetId);
            if (pollEpoch !== storeResetEpoch) {
              return;
            }

            void (async () => {
              try {
                const supabase = createClient();
                const { data, error } = await supabase.rpc('get_winery_details_by_id', {
                  p_winery_id: dbId,
                });
                if (pollEpoch !== storeResetEpoch) {
                  return;
                }
                if (!error && Array.isArray(data) && data.length > 0) {
                  const existingEntry = get().getWinery(targetId);
                  const standardized = standardizeWineryData(data[0], existingEntry, {
                    preserveUserFlags: true,
                  });
                  if (standardized) {
                    get().upsertWinery(standardized);
                    const polledSummaryText = extractSummaryText(standardized.generative_summary);
                    const finished =
                      initialSummaryText === null
                        ? polledSummaryText !== null
                        : polledSummaryText !== null && polledSummaryText !== initialSummaryText;
                    if (finished) {
                      clearPendingAiEnrichment(targetId);
                      return;
                    }
                  }
                }
              } catch {}

              if (
                pollEpoch === storeResetEpoch &&
                attemptIndex + 1 < PENDING_AI_POLL_DELAYS_MS.length
              ) {
                const nextDelay =
                  PENDING_AI_POLL_DELAYS_MS[attemptIndex + 1] -
                  PENDING_AI_POLL_DELAYS_MS[attemptIndex];
                const nextTimerId = setTimeout(() => runPoll(attemptIndex + 1), nextDelay);
                pendingAiPollTimers.set(targetId, nextTimerId);
              }
            })();
          };

          const firstTimerId = setTimeout(() => runPoll(0), PENDING_AI_POLL_DELAYS_MS[0]);
          pendingAiPollTimers.set(targetId, firstTimerId);
        };

        const isStaleRecord = (lastEnrichedAt?: string | null): boolean => {
          if (!lastEnrichedAt) return true;
          const lastDate = new Date(lastEnrichedAt);
          if (isNaN(lastDate.getTime())) return true;
          const diffDays = Math.ceil(Math.abs(Date.now() - lastDate.getTime()) / (1000 * 60 * 60 * 24));
          return diffDays > 30;
        };

        const revalidateInBackground = (targetPlaceId: GooglePlaceId): void => {
          let resolvedPlaceId: GooglePlaceId = targetPlaceId;
          if (/^\d+$/.test(targetPlaceId)) {
            const cached = get().getWinery(targetPlaceId);
            if (cached?.id && !/^\d+$/.test(cached.id)) {
              resolvedPlaceId = cached.id;
            } else {
              return;
            }
          }
          if (
            resolvedPlaceId.startsWith('test-') ||
            resolvedPlaceId.startsWith('mock-') ||
            inFlightRevalidations.has(resolvedPlaceId) ||
            isPendingAiCooldownActive(resolvedPlaceId, get().pendingAiEnrichment)
          ) {
            return;
          }
          // @ts-ignore
          const skipDetailsMock = typeof window !== 'undefined' && window._E2E_SKIP_DETAILS_MOCK;
          if (process.env.NEXT_PUBLIC_IS_E2E === 'true' && shouldMockWineries() && !skipDetailsMock) return;

          inFlightRevalidations.add(resolvedPlaceId);
          invokeFunction('get-winery-details', { body: { placeId: resolvedPlaceId } })
            .then(({ data: googleData, error: functionError }) => {
              if (!functionError && googleData) {
                const currentExisting = get().getWinery(resolvedPlaceId);
                const initialSummaryText = extractSummaryText(currentExisting?.generative_summary);
                const standardized = standardizeWineryData(googleData, currentExisting || undefined, { preserveUserFlags: true });
                if (standardized) {
                  get().upsertWinery(standardized);
                  if (isAiEnrichmentPending(googleData)) {
                    setPendingAiEnrichment(standardized.id);
                    const pollDbId = standardized.dbId ?? currentExisting?.dbId;
                    if (pollDbId) {
                      schedulePendingAiPolls(
                        standardized.id,
                        pollDbId,
                        initialSummaryText ?? extractSummaryText(standardized.generative_summary)
                      );
                    }
                  } else {
                    clearPendingAiEnrichment(standardized.id);
                    if (resolvedPlaceId !== standardized.id) {
                      clearPendingAiEnrichment(resolvedPlaceId);
                    }
                  }
                }
              }
            })
            .catch((err) => console.error('[ensureWineryDetails] Background revalidation failed:', err))
            .finally(() => {
              inFlightRevalidations.delete(resolvedPlaceId);
            });
        };

        const isAiCooldownActive =
          isPendingAiCooldownActive(canonicalId, get().pendingAiEnrichment) ||
          isPendingAiCooldownActive(String(placeId), get().pendingAiEnrichment);

        const isTierEnriched =
          existing?.enrichment_tier === 'enriched' || existing?.enrichment_tier === 'full';
        const hasHoursResolved = hasResolvedOpeningHours(
          existing?.openingHours,
          existing?.opening_hours_status
        );
        const hasZeroRating = existing?.rating === 0;
        const hasReviews = Array.isArray(existing?.reviews);
        const hasSummary = hasValidGenerativeSummary(existing?.generative_summary);
        const hasVibeTags = Array.isArray(existing?.vibe_tags) && existing.vibe_tags.length > 0;

        if (existing && isTierEnriched && hasHoursResolved && !hasZeroRating) {
          if (isAiCooldownActive) {
            return existing;
          }
          if (hasReviews && existing.userRatingCount !== undefined && hasSummary && hasVibeTags) {
            if (isStaleRecord(existing.last_enriched_at)) {
              revalidateInBackground(placeId);
            }
            return existing;
          }
        }

        const existingInFlight = inFlightForegroundDetails.get(canonicalId);
        if (existingInFlight) {
          return existingInFlight;
        }

        const workRef: { current: Promise<Winery | null> | null } = { current: null };
        let isSettled = false;

        const clearLoadingIfCurrent = (): void => {
          set((state) => (state.loadingWineryId === placeId ? { loadingWineryId: null } : {}));
        };

        const workPromise = (async (): Promise<Winery | null> => {
          set({ loadingWineryId: placeId });

          let standardizedDb: Winery | null = null;

          try {
            const supabase = createClient();
            let dbData = null;

            let targetDbId: WineryDbId | null | undefined = existing?.dbId;
            if (!targetDbId && placeId) {
              if (/^\d+$/.test(placeId)) {
                targetDbId = toWineryDbId(Number(placeId));
              } else {
                const { data: idRow } = await supabase
                  .from('wineries')
                  .select('id')
                  .eq('google_place_id', placeId)
                  .maybeSingle();
                if (idRow?.id) {
                  targetDbId = toWineryDbId(Number(idRow.id));
                }
              }
            }

            if (targetDbId) {
              const { data } = await supabase.rpc('get_winery_details_by_id', { p_winery_id: targetDbId });
              if (data && data.length > 0) dbData = data[0];
            }

            if (dbData) {
              const standardized = standardizeWineryData(dbData, existing || undefined);
              if (standardized) {
                standardizedDb = standardized;
                get().upsertWinery(standardized);

                if (Array.isArray(dbData.visits) && dbData.visits.length > 0) {
                  try {
                    const { useVisitStore } = await import('./visitStore');
                    useVisitStore.getState().hydrateVisits?.(dbData.visits, dbData);
                  } catch {}
                }

                const dbIsTierEnriched =
                  dbData.enrichment_tier === 'enriched' || dbData.enrichment_tier === 'full';
                const dbHasHoursResolved = hasResolvedOpeningHours(
                  dbData.opening_hours,
                  parseOpeningHoursStatus(dbData.opening_hours_status)
                );
                const dbHasSummary = hasValidGenerativeSummary(dbData.generative_summary);
                const dbHasVibeTags = Array.isArray(dbData.vibe_tags) && dbData.vibe_tags.length > 0;
                const dbHasReviews = Array.isArray(dbData.reviews);
                const dbHasZeroRating = dbData.google_rating === 0;

                if (dbHasSummary && isAiCooldownActive) {
                  clearPendingAiEnrichment(standardized.id);
                }

                if (dbIsTierEnriched && dbHasHoursResolved && !dbHasZeroRating) {
                  if (
                    dbHasReviews &&
                    dbData.user_rating_count !== undefined &&
                    dbHasSummary &&
                    dbHasVibeTags
                  ) {
                    if (
                      isStaleRecord(dbData.last_enriched_at) &&
                      !isPendingAiCooldownActive(standardized.id, get().pendingAiEnrichment)
                    ) {
                      revalidateInBackground(placeId);
                    }
                    return standardized;
                  }
                  if (isPendingAiCooldownActive(standardized.id, get().pendingAiEnrichment)) {
                    return standardized;
                  }
                }
              }
            }

            // Determine effective Google Place ID for enrichment
            let effectivePlaceId: GooglePlaceId | null = null;
            if (!/^\d+$/.test(placeId) && !placeId.startsWith('test-') && !placeId.startsWith('mock-')) {
              effectivePlaceId = placeId;
            } else if (dbData?.google_place_id && !/^\d+$/.test(dbData.google_place_id)) {
              effectivePlaceId = toGooglePlaceId(dbData.google_place_id) ?? null;
            } else if (existing?.id && !/^\d+$/.test(existing.id)) {
              effectivePlaceId = existing.id;
            }

            if (effectivePlaceId) {
              // @ts-ignore
              const skipDetailsMock = typeof window !== 'undefined' && window._E2E_SKIP_DETAILS_MOCK;
              if (process.env.NEXT_PUBLIC_IS_E2E === 'true' && shouldMockWineries() && !skipDetailsMock) {
                return standardizedDb || existing || null;
              }

              try {
                const { data: googleData, error: functionError } = await invokeFunction('get-winery-details', {
                  body: { placeId: effectivePlaceId },
                });

                if (!functionError && googleData) {
                  const currentExisting = get().getWinery(effectivePlaceId) || get().getWinery(placeId);
                  const standardized = standardizeWineryData(
                    googleData,
                    currentExisting || existing || standardizedDb || undefined,
                    { preserveUserFlags: true }
                  );
                  if (standardized) {
                    get().upsertWinery(standardized);
                    if (isAiEnrichmentPending(googleData)) {
                      setPendingAiEnrichment(standardized.id);
                      const pollDbId =
                        standardized.dbId ??
                        existing?.dbId ??
                        standardizedDb?.dbId ??
                        targetDbId ??
                        undefined;
                      if (pollDbId) {
                        schedulePendingAiPolls(
                          standardized.id,
                          pollDbId,
                          extractSummaryText(standardized.generative_summary)
                        );
                      }
                    } else {
                      clearPendingAiEnrichment(standardized.id);
                      if (effectivePlaceId !== standardized.id) {
                        clearPendingAiEnrichment(effectivePlaceId);
                      }
                    }
                    return standardized;
                  }
                } else if (functionError) {
                  console.error('[ensureWineryDetails] Edge Function failed:', functionError);
                }
              } catch (invokeErr) {
                console.error('[ensureWineryDetails] Edge Function invocation exception:', invokeErr);
              }
            } else if (dbData && !dbData.google_place_id) {
              console.warn(`[ensureWineryDetails] Winery ${placeId} has no google_place_id; skipping Places enrichment`);
            }
          } catch (error) {
            console.error('Details fetch failed:', error);
          } finally {
            isSettled = true;
            clearLoadingIfCurrent();
            if (workRef.current !== null && inFlightForegroundDetails.get(canonicalId) === workRef.current) {
              inFlightForegroundDetails.delete(canonicalId);
            }
          }

          return standardizedDb || existing || null;
        })();

        if (!isSettled) {
          workRef.current = workPromise;
          inFlightForegroundDetails.set(canonicalId, workPromise);
        }
        return workPromise;
      },

      toggleFavorite: async (target) => {
        const wineryId = typeof target === 'string' ? target : target.id;
        const original = get().persistentWineries;
        const originalSearchResults = useMapStore.getState().searchResults;
        let winery = original.find(w => w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId)));
        if (!winery) {
          if (typeof target !== 'string') {
            winery = target;
          } else {
            winery = originalSearchResults.find(w => w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId)));
          }
        }
        if (!winery) {
          return;
        }

        const nextState = !winery.isFavorite;

        const existsInCache = original.some(w => w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId));
        if (existsInCache) {
          set({
            persistentWineries: original.map(w =>
              w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
                ? { ...w, isFavorite: nextState }
                : w
            ),
          });
        } else {
          const standardized = standardizeWineryData(
            { ...winery, isFavorite: nextState },
            undefined,
            { preserveUserFlags: true }
          );
          const sanitized = sanitizeWineryForCache(standardized || { ...winery, isFavorite: nextState });
          set({
            persistentWineries: [...original, sanitized],
          });
        }

        useMapStore.setState(state => ({
          searchResults: state.searchResults.map(w =>
            w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
              ? { ...w, isFavorite: nextState }
              : w
          ),
        }));

        const supabase = createClient();
        const { data: { session } } = await supabase.auth.getSession();
        const user = session?.user;
        const syncPayload = {
          action: 'toggle_favorite',
          wineryId: winery.id,
          wineryDbId: winery.dbId,
          wineryName: winery.name,
          wineryAddress: winery.address,
          latitude: winery.latitude,
          longitude: winery.longitude,
        };

        if (await enqueueIfOffline('winery_action', user?.id, syncPayload)) {
          return;
        }

        try {
          const result = await WineryService.toggleFavorite(winery);
          set(state => ({
            persistentWineries: state.persistentWineries.map(w =>
              w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
                ? { ...w, isFavorite: result.isFavorite, dbId: (result.dbId || w.dbId) as WineryDbId }
                : w
            ),
          }));
          useMapStore.setState(state => ({
            searchResults: state.searchResults.map(w =>
              w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
                ? { ...w, isFavorite: result.isFavorite, dbId: (result.dbId || w.dbId) as WineryDbId }
                : w
            ),
          }));
        } catch (err: any) {
          if (await handleSyncError(err, 'winery_action', user?.id, syncPayload)) {
            return;
          }
          console.error('[wineryStore] Fav toggle failed:', err);
          set({ persistentWineries: original, error: err.message });
          useMapStore.setState({ searchResults: originalSearchResults });
        }
      },

      toggleWishlist: async (target) => {
        const wineryId = typeof target === 'string' ? target : target.id;
        const original = get().persistentWineries;
        const originalSearchResults = useMapStore.getState().searchResults;
        let winery = original.find(w => w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId)));
        if (!winery) {
          if (typeof target !== 'string') {
            winery = target;
          } else {
            winery = originalSearchResults.find(w => w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId)));
          }
        }
        if (!winery) {
          return;
        }

        const nextState = !winery.onWishlist;

        const existsInCache = original.some(w => w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId));
        if (existsInCache) {
          set({
            persistentWineries: original.map(w =>
              w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
                ? { ...w, onWishlist: nextState }
                : w
            ),
          });
        } else {
          const standardized = standardizeWineryData(
            { ...winery, onWishlist: nextState },
            undefined,
            { preserveUserFlags: true }
          );
          const sanitized = sanitizeWineryForCache(standardized || { ...winery, onWishlist: nextState });
          set({
            persistentWineries: [...original, sanitized],
          });
        }

        useMapStore.setState(state => ({
          searchResults: state.searchResults.map(w =>
            w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
              ? { ...w, onWishlist: nextState }
              : w
          ),
        }));

        const supabase = createClient();
        const { data: { session } } = await supabase.auth.getSession();
        const user = session?.user;
        const syncPayload = {
          action: 'toggle_wishlist',
          wineryId: winery.id,
          wineryDbId: winery.dbId,
          wineryName: winery.name,
          wineryAddress: winery.address,
          latitude: winery.latitude,
          longitude: winery.longitude,
        };

        if (await enqueueIfOffline('winery_action', user?.id, syncPayload)) {
          return;
        }

        try {
          const result = await WineryService.toggleWishlist(winery);
          set(state => ({
            persistentWineries: state.persistentWineries.map(w =>
              w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
                ? { ...w, onWishlist: result.onWishlist, dbId: (result.dbId || w.dbId) as WineryDbId }
                : w
            ),
          }));
          useMapStore.setState(state => ({
            searchResults: state.searchResults.map(w =>
              w.id === wineryId || (winery?.dbId && w.dbId === winery.dbId)
                ? { ...w, onWishlist: result.onWishlist, dbId: (result.dbId || w.dbId) as WineryDbId }
                : w
            ),
          }));
        } catch (err: any) {
          if (await handleSyncError(err, 'winery_action', user?.id, syncPayload)) {
            return;
          }
          console.error('[wineryStore] Wishlist toggle failed:', err);
          set({ persistentWineries: original, error: err.message });
          useMapStore.setState({ searchResults: originalSearchResults });
        }
      },

      toggleFavoritePrivacy: async (wineryId) => {
        const original = get().persistentWineries;
        const originalSearchResults = useMapStore.getState().searchResults;
        const winery = original.find(w => w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId)));
        if (!winery) {
          return;
        }

        const nextPrivacy = !winery.favoriteIsPrivate;
        set({
          persistentWineries: original.map(w => (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, favoriteIsPrivate: nextPrivacy } : w),
        });
        useMapStore.setState(state => ({
          searchResults: state.searchResults.map(w => (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, favoriteIsPrivate: nextPrivacy } : w),
        }));

        const supabase = createClient();
        const { data: { session } } = await supabase.auth.getSession();
        const user = session?.user;
        const syncPayload = {
          action: 'toggle_favorite_privacy',
          wineryDbId: winery.dbId,
        };

        if (await enqueueIfOffline('winery_action', user?.id, syncPayload)) {
          return;
        }

        try {
          const result = await WineryService.toggleFavoritePrivacy(winery);
          set(state => ({
            persistentWineries: state.persistentWineries.map(w =>
              (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, favoriteIsPrivate: result.isPrivate, dbId: result.dbId as WineryDbId } : w
            ),
          }));
          useMapStore.setState(state => ({
            searchResults: state.searchResults.map(w =>
              (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, favoriteIsPrivate: result.isPrivate, dbId: (result.dbId || w.dbId) as WineryDbId } : w
            ),
          }));
        } catch (err: any) {
          if (await handleSyncError(err, 'winery_action', user?.id, syncPayload)) {
            return;
          }
          set({ persistentWineries: original, error: err.message });
          useMapStore.setState({ searchResults: originalSearchResults });
          throw err;
        }
      },

      toggleWishlistPrivacy: async (wineryId) => {
        const original = get().persistentWineries;
        const originalSearchResults = useMapStore.getState().searchResults;
        const winery = original.find(w => w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId)));
        if (!winery) {
          return;
        }

        const nextPrivacy = !winery.wishlistIsPrivate;
        set({
          persistentWineries: original.map(w => (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, wishlistIsPrivate: nextPrivacy } : w),
        });
        useMapStore.setState(state => ({
          searchResults: state.searchResults.map(w => (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, wishlistIsPrivate: nextPrivacy } : w),
        }));

        const supabase = createClient();
        const { data: { session } } = await supabase.auth.getSession();
        const user = session?.user;
        const syncPayload = {
          action: 'toggle_wishlist_privacy',
          wineryDbId: winery.dbId,
        };

        if (await enqueueIfOffline('winery_action', user?.id, syncPayload)) {
          return;
        }

        try {
          const result = await WineryService.toggleWishlistPrivacy(winery);
          set(state => ({
            persistentWineries: state.persistentWineries.map(w =>
              (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, wishlistIsPrivate: result.isPrivate, dbId: result.dbId as WineryDbId } : w
            ),
          }));
          useMapStore.setState(state => ({
            searchResults: state.searchResults.map(w =>
              (w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))) ? { ...w, wishlistIsPrivate: result.isPrivate, dbId: (result.dbId || w.dbId) as WineryDbId } : w
            ),
          }));
        } catch (err: any) {
          if (await handleSyncError(err, 'winery_action', user?.id, syncPayload)) {
            return;
          }
          console.error('[wineryStore] Wishlist privacy toggle failed:', err);
          set({ persistentWineries: original, error: err.message });
          useMapStore.setState({ searchResults: originalSearchResults });
          throw err;
        }
      },

      updateWinery: (id, updates) => {
        const existing = get().getWinery(id);
        if (existing) {
          get().upsertWinery({ ...existing, ...updates });
        }
        useMapStore.setState(state => ({
          searchResults: state.searchResults.map(w =>
            w.id === id || (w.dbId && existing?.dbId && w.dbId === existing.dbId)
              ? { ...w, ...updates }
              : w
          ),
        }));
      },

      // ST-03: Compatibility stubs for visits (visitStore owns visits directly)
      addVisitToWinery: (wineryId, visit) => {
        set(state => {
          const exists = state.persistentWineries.some(w =>
            w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))
          );
          if (exists) {
            return {
              persistentWineries: state.persistentWineries.map(w =>
                w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))
                  ? {
                      ...w,
                      userVisited: true,
                      onWishlist: false,
                      wishlistIsPrivate: false,
                    }
                  : w
              ),
            };
          }

          const searchCandidate = useMapStore.getState().searchResults.find(w =>
            w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))
          );
          if (searchCandidate) {
            const standardized = standardizeWineryData(
              {
                ...searchCandidate,
                userVisited: true,
                onWishlist: false,
                wishlistIsPrivate: false,
              },
              undefined,
              { preserveUserFlags: true }
            );
            if (standardized) {
              return {
                persistentWineries: [...state.persistentWineries, sanitizeWineryForCache(standardized)],
              };
            }
          }

          if (visit?.wineries) {
            const fallback: Winery = {
              id: (visit.wineries.google_place_id || wineryId) as GooglePlaceId,
              dbId: visit.wineries.id,
              name: visit.wineries.name || '',
              address: visit.wineries.address || '',
              latitude: visit.wineries.latitude,
              longitude: visit.wineries.longitude,
              userVisited: true,
              onWishlist: false,
              wishlistIsPrivate: false,
              isFavorite: false,
              visits: [],
            };
            return {
              persistentWineries: [...state.persistentWineries, fallback],
            };
          }

          return {};
        });

        useMapStore.setState(state => ({
          searchResults: state.searchResults.map(w =>
            w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))
              ? {
                  ...w,
                  userVisited: true,
                  onWishlist: false,
                  wishlistIsPrivate: false,
                }
              : w
          ),
        }));
      },
      optimisticallyUpdateVisit: () => {},
      optimisticallyDeleteVisit: (_visitId, wineryId) => {
        if (!wineryId) return;
        set(state => ({
          persistentWineries: state.persistentWineries.map(w =>
            w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))
              ? { ...w, userVisited: false, visits: [] }
              : w
          ),
        }));
        useMapStore.setState(state => ({
          searchResults: state.searchResults.map(w =>
            w.id === wineryId || (w.dbId && String(w.dbId) === String(wineryId))
              ? { ...w, userVisited: false }
              : w
          ),
        }));
      },
      replaceVisit: () => {},
      confirmOptimisticUpdate: () => {},
      revertOptimisticUpdate: () => {},

      // Reactive Selectors
      getWineries: () => get().persistentWineries,
      getVisited: () => get().persistentWineries.filter(w => w.userVisited),
      getWishlist: () => get().persistentWineries.filter(w => w.onWishlist),
      getFavorites: () => get().persistentWineries.filter(w => w.isFavorite),

      reset: () => {
        storeResetEpoch += 1;
        clearAllPendingAiTimers();
        inFlightForegroundDetails.clear();
        inFlightRevalidations.clear();
        set({
          persistentWineries: [],
          isLoading: false,
          error: null,
          loadingWineryId: null,
          pendingAiEnrichment: {},
        });
      },
    }),
    {
      name: process.env.NEXT_PUBLIC_IS_E2E === 'true' ? 'winery-data-storage-e2e' : 'winery-data-storage',
      version: 3,
      storage: createJSONStorage(() => idbStorage),
      migrate: (persistedState: any, version: number) => {
        if (version >= 3) {
          return persistedState;
        }

        const state = persistedState as Partial<WineryState>;
        if (!state || !Array.isArray(state.persistentWineries)) {
          return persistedState;
        }

        let currentWineries: Winery[] = state.persistentWineries as Winery[];

        if (version < 2) {
          currentWineries = currentWineries.filter((w: any) => {
            if (!w || typeof w !== 'object') return false;
            if (!w.id || typeof w.id !== 'string' || w.id.trim().length === 0) return false;
            if (typeof w.name !== 'string' || w.name.trim().length === 0) return false;
            if (
              typeof w.latitude !== 'number' ||
              isNaN(w.latitude) ||
              typeof w.longitude !== 'number' ||
              isNaN(w.longitude)
            ) {
              return false;
            }

            // If record claims to be enriched or full, it MUST have valid openingHours or confirmed 'unlisted' status
            if (w['enrichment_tier'] === 'enriched' || w['enrichment_tier'] === 'full') {
              const hasResolved =
                hasValidOpeningHours(w['openingHours']) || w['opening_hours_status'] === 'unlisted';
              if (!hasResolved) return false;
            }

            return true;
          });
        }

        if (version < 3) {
          currentWineries = currentWineries.map((w: any) => {
            if (!w || typeof w !== 'object') return w;
            return {
              ...w,
              allows_dogs: w.allows_dogs === false ? null : (w.allows_dogs ?? null),
              has_ev_charging: w.has_ev_charging === false ? null : (w.has_ev_charging ?? null),
              serves_wine: w.serves_wine === false ? null : (w.serves_wine ?? null),
              good_for_children: w.good_for_children === false ? null : (w.good_for_children ?? null),
              outdoor_seating: w.outdoor_seating === false ? null : (w.outdoor_seating ?? null),
            };
          });
        }

        return {
          ...state,
          persistentWineries: currentWineries,
        };
      },
      partialize: (state): Partial<WineryState> => {
        if (process.env.NEXT_PUBLIC_IS_E2E === 'true') return {};
        return {
          persistentWineries: state.persistentWineries.slice(0, 50),
        };
      },
    }
  )
);

// Expose stores for E2E testing
if (typeof window !== 'undefined' && process.env.NEXT_PUBLIC_IS_E2E === 'true') {
  window.useWineryStore = useWineryStore;
  window.useWineryDataStore = useWineryStore;
}

// Backward compatibility helper
export const findWineryByDbId = (dbId: number) => {
  return useWineryStore.getState().persistentWineries.find(w => Number(w.dbId) === Number(dbId));
};

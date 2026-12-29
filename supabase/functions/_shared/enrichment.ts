/**
 * Shared logic for enrichment and data freshness.
 */

import { hasValidOpeningHours } from './normalization.ts';

export { hasValidOpeningHours, type OpeningHoursStatus } from './normalization.ts';

export const STALE_THRESHOLD_DAYS = 30;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Checks whether a generative summary contains non-empty text (string or structured overview).
 */
export function hasValidGenerativeSummary(summary: unknown): boolean {
  if (typeof summary === 'string') {
    return summary.trim().length > 0;
  }
  if (!isRecord(summary)) {
    return false;
  }
  if (isRecord(summary.overview) && typeof summary.overview.text === 'string') {
    return summary.overview.text.trim().length > 0;
  }
  if (typeof summary.text === 'string') {
    return summary.text.trim().length > 0;
  }
  return false;
}

/**
 * Checks if a record is stale based on its last enrichment timestamp.
 */
export function isStale(lastEnrichedAt?: string | null): boolean {
  if (!lastEnrichedAt) return true;
  
  const lastDate = new Date(lastEnrichedAt);
  if (isNaN(lastDate.getTime())) return true;
  
  const diffTime = Math.abs(new Date().getTime() - lastDate.getTime());
  const diffDays = Math.ceil(diffTime / (1000 * 60 * 60 * 24));
  
  return diffDays > STALE_THRESHOLD_DAYS;
}

/**
 * Determines if a winery record should be enriched based on its tier and staleness.
 */
export function shouldEnrich(winery: unknown): boolean {
  if (!isRecord(winery)) return true;
  if (winery.enrichment_tier !== 'enriched') return true;

  // Auto-heal if reviews are missing or in the old unnormalized V1 format (object text)
  if (winery.reviews === null || winery.reviews === undefined) return true;
  if (Array.isArray(winery.reviews) && winery.reviews.length > 0) {
    const firstReview = winery.reviews[0];
    if (isRecord(firstReview)) {
      // If the review text is an object, it's the old unnormalized V1 format
      if (typeof firstReview.text === 'object' && firstReview.text !== null) return true;
      // If it's missing the author_name field (Legacy format)
      if (!firstReview.author_name && Boolean(firstReview.authorAttribution)) return true;
    }
  }

  // Auto-heal if user_rating_count is missing (undefined)
  if (winery.user_rating_count === undefined) return true;

  // Auto-heal if critical enrichment data is missing despite being in 'enriched' tier
  if (!hasValidGenerativeSummary(winery.generative_summary) || !winery.primary_photo_reference) return true;

  // Auto-heal if google_rating was corrupted to 0 by legacy normalization
  if (winery.google_rating === 0) return true;

  // Auto-heal deadlocked enriched rows lacking valid opening_hours unless confirmed unlisted
  if (!hasValidOpeningHours(winery.opening_hours) && winery.opening_hours_status !== 'unlisted') return true;

  const lastEnrichedAt = typeof winery.last_enriched_at === 'string' ? winery.last_enriched_at : null;
  return isStale(lastEnrichedAt);
}

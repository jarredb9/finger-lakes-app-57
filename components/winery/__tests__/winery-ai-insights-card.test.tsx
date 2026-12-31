import { render, screen } from '@testing-library/react';
import { WineryAIInsightsCard } from '../winery-ai-insights-card';
import { createMockWinery } from '@/lib/test-utils/fixtures';
import { useWineryStore } from '@/lib/stores/wineryStore';
import { GooglePlaceId, toGooglePlaceId } from '@/lib/types';

function requirePlaceId(raw: string): GooglePlaceId {
  const id = toGooglePlaceId(raw);
  if (!id) {
    throw new Error(`Invalid test placeId: ${raw}`);
  }
  return id;
}

describe('WineryAIInsightsCard', () => {
  it('renders Gemini summary and area details when provided', () => {
    const winery = createMockWinery({
      generative_summary: 'A charming winery with panoramic lake views and world-class Riesling.',
      neighborhood_summary: 'Located on the scenic east side of Seneca Lake.',
      enrichment_tier: 'enriched',
    });

    render(<WineryAIInsightsCard winery={winery} />);

    expect(screen.getByTestId('gemini-summary')).toBeInTheDocument();
    expect(screen.getByText('Gemini Insight')).toBeInTheDocument();
    expect(screen.getByText('A charming winery with panoramic lake views and world-class Riesling.')).toBeInTheDocument();
    expect(screen.getByText('About the Area')).toBeInTheDocument();
    expect(screen.getByText('Located on the scenic east side of Seneca Lake.')).toBeInTheDocument();
  });

  it('renders loading skeleton when enrichment is pending or isLoading is true', () => {
    const winery = createMockWinery({
      id: 'loading-id' as any,
      enrichment_tier: undefined,
      generative_summary: null,
    });

    const { container } = render(<WineryAIInsightsCard winery={winery} loadingWineryId={'loading-id' as any} />);

    const stableContainer = container.querySelector('.stable-gemini-container');
    expect(stableContainer).toHaveAttribute('data-state', 'loading');
    expect(container.querySelector('.animate-pulse')).toBeInTheDocument();
  });

  it('renders Service Limited banner when enriched but summary and photos are missing', () => {
    const winery = createMockWinery({
      enrichment_tier: 'enriched',
      generative_summary: null,
      primary_photo_reference: null,
    });

    render(<WineryAIInsightsCard winery={winery} />);

    expect(screen.getByText('Service Limited: Rich details and AI summaries are currently unavailable.')).toBeInTheDocument();
  });

  it('renders empty fallback when no AI summary is available', () => {
    const winery = createMockWinery({
      enrichment_tier: 'basic',
      generative_summary: null,
      primary_photo_reference: 'places/photo/123',
    });

    render(<WineryAIInsightsCard winery={winery} />);

    expect(screen.getByText('No AI summaries generated yet.')).toBeInTheDocument();
  });

  describe('Pending Background AI Enrichment Skeleton (Issue #75 / ADR-0015)', () => {
    afterEach(() => {
      useWineryStore.setState({ pendingAiEnrichment: {} });
    });

    it('renders loading skeleton instead of Service Limited when pendingAiEnrichment is active and photo is missing', () => {
      const wineryId = requirePlaceId('ChIJ_pending_ai_no_photo');
      const winery = createMockWinery({
        id: wineryId,
        enrichment_tier: 'enriched',
        generative_summary: null,
        primary_photo_reference: null,
      });
      useWineryStore.setState({
        pendingAiEnrichment: { [wineryId]: Date.now() + 60_000 },
      });

      const { container } = render(
        <WineryAIInsightsCard winery={winery} loadingWineryId={null} />
      );

      expect(container.querySelector('.stable-gemini-container')).toHaveAttribute('data-state', 'loading');
      expect(container.querySelector('.animate-pulse')).toBeInTheDocument();
      expect(
        screen.queryByText('Service Limited: Rich details and AI summaries are currently unavailable.')
      ).not.toBeInTheDocument();
      expect(screen.queryByText('No AI summaries generated yet.')).not.toBeInTheDocument();
    });

    it('renders loading skeleton instead of empty fallback when pendingAiEnrichment is active and photo is present', () => {
      const wineryId = requirePlaceId('ChIJ_pending_ai_with_photo');
      const winery = createMockWinery({
        id: wineryId,
        enrichment_tier: 'enriched',
        generative_summary: null,
        primary_photo_reference: 'places/photo/123',
      });
      useWineryStore.setState({
        pendingAiEnrichment: { [wineryId]: Date.now() + 60_000 },
      });

      const { container } = render(
        <WineryAIInsightsCard winery={winery} loadingWineryId={null} />
      );

      expect(container.querySelector('.stable-gemini-container')).toHaveAttribute('data-state', 'loading');
      expect(container.querySelector('.animate-pulse')).toBeInTheDocument();
      expect(screen.queryByText('No AI summaries generated yet.')).not.toBeInTheDocument();
    });

    it('does not trap the card in loading state when pendingAiEnrichment entry has expired', () => {
      const wineryId = requirePlaceId('ChIJ_pending_ai_expired');
      useWineryStore.setState({
        pendingAiEnrichment: { [wineryId]: Date.now() - 1_000 },
      });

      const wineryWithPhoto = createMockWinery({
        id: wineryId,
        enrichment_tier: 'enriched',
        generative_summary: null,
        primary_photo_reference: 'places/photo/123',
      });

      const { container, rerender } = render(
        <WineryAIInsightsCard winery={wineryWithPhoto} loadingWineryId={null} />
      );

      expect(container.querySelector('.stable-gemini-container')).toHaveAttribute('data-state', 'ready');
      expect(screen.getByText('No AI summaries generated yet.')).toBeInTheDocument();

      const wineryWithoutPhoto = createMockWinery({
        id: wineryId,
        enrichment_tier: 'enriched',
        generative_summary: null,
        primary_photo_reference: null,
      });

      rerender(<WineryAIInsightsCard winery={wineryWithoutPhoto} loadingWineryId={null} />);

      expect(container.querySelector('.stable-gemini-container')).toHaveAttribute('data-state', 'error');
      expect(
        screen.getByText('Service Limited: Rich details and AI summaries are currently unavailable.')
      ).toBeInTheDocument();
    });

    it('preserves an existing valid generative_summary while pendingAiEnrichment is active', () => {
      const wineryId = requirePlaceId('ChIJ_stale_refresh_ai');
      const winery = createMockWinery({
        id: wineryId,
        enrichment_tier: 'enriched',
        generative_summary: 'Existing summary preserved during refresh.',
      });
      useWineryStore.setState({
        pendingAiEnrichment: { [wineryId]: Date.now() + 60_000 },
      });

      const { container } = render(
        <WineryAIInsightsCard winery={winery} loadingWineryId={null} />
      );

      expect(container.querySelector('.stable-gemini-container')).toHaveAttribute('data-state', 'ready');
      expect(screen.getByTestId('gemini-summary')).toBeInTheDocument();
      expect(screen.getByText('Existing summary preserved during refresh.')).toBeInTheDocument();
    });

    it('treats whitespace-only generative_summary as empty so pendingAiEnrichment still renders loading skeleton', () => {
      const wineryId = requirePlaceId('ChIJ_whitespace_summary_pending');
      useWineryStore.setState({
        pendingAiEnrichment: { [wineryId]: Date.now() + 60_000 },
      });

      const winery = createMockWinery({
        id: wineryId,
        enrichment_tier: 'enriched',
        generative_summary: '   ',
        primary_photo_reference: 'places/photo/123',
      });

      const { container } = render(
        <WineryAIInsightsCard winery={winery} loadingWineryId={null} />
      );

      expect(container.querySelector('.stable-gemini-container')).toHaveAttribute('data-state', 'loading');
      expect(screen.queryByTestId('gemini-summary')).not.toBeInTheDocument();
    });

    it('isolates pendingAiEnrichment entries to matching winery IDs only', () => {
      const otherId = requirePlaceId('ChIJ_other_winery_pending');
      const unrelatedId = requirePlaceId('ChIJ_unrelated_winery');
      useWineryStore.setState({
        pendingAiEnrichment: { [otherId]: Date.now() + 60_000 },
      });

      const winery = createMockWinery({
        id: unrelatedId,
        enrichment_tier: 'enriched',
        generative_summary: null,
        primary_photo_reference: 'places/photo/123',
      });

      const { container } = render(
        <WineryAIInsightsCard winery={winery} loadingWineryId={null} />
      );

      expect(container.querySelector('.stable-gemini-container')).toHaveAttribute('data-state', 'ready');
      expect(screen.getByText('No AI summaries generated yet.')).toBeInTheDocument();
    });
  });
});

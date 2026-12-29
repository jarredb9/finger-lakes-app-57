import { renderHook, act, waitFor } from "@testing-library/react";
import { usePlacesAutocompleteSession } from "../use-places-autocomplete-session";
import { getGoogleLibrary } from "@/lib/utils/google-maps-loader";

// Mock google-maps-loader
jest.mock("@/lib/utils/google-maps-loader", () => ({
  getGoogleLibrary: jest.fn(),
}));

describe("usePlacesAutocompleteSession", () => {
  let mockPlaces: any;
  let mockTokenInstance: any;
  let mockFetchSuggestions: jest.Mock;
  let mockPlaceInstance: any;

  beforeEach(() => {
    jest.clearAllMocks();

    mockTokenInstance = { id: "mock-token-1" };
    mockFetchSuggestions = jest.fn();

    mockPlaceInstance = {
      id: "mock-place-id",
      fetchFields: jest.fn().mockResolvedValue({}),
      displayName: "Mocked Place",
      formattedAddress: "123 Mock Rd",
      location: {
        lat: () => 42.5,
        lng: () => -76.8,
      },
    };

    mockPlaces = {
      AutocompleteSessionToken: jest.fn().mockImplementation(() => mockTokenInstance),
      AutocompleteSuggestion: {
        fetchAutocompleteSuggestions: mockFetchSuggestions,
      },
      Place: jest.fn().mockImplementation(() => mockPlaceInstance),
    };

    (getGoogleLibrary as jest.Mock).mockResolvedValue(mockPlaces);
  });

  it("should initialize a session token when the places library is loaded", async () => {
    const { result } = renderHook(() => usePlacesAutocompleteSession());
    await waitFor(() => {
      expect(mockPlaces.AutocompleteSessionToken).toHaveBeenCalled();
      expect(result.current.sessionToken).toBe(mockTokenInstance);
    });
  });

  it("should fetch suggestions successfully", async () => {
    const mockSuggestions = [
      {
        placePrediction: {
          text: { text: "Mock Place" },
          mainText: { text: "Mock" },
          secondaryText: { text: "Place" },
          toPlace: () => mockPlaceInstance,
        },
      },
    ];

    mockFetchSuggestions.mockResolvedValue({ suggestions: mockSuggestions });

    const { result } = renderHook(() => usePlacesAutocompleteSession());

    await waitFor(() => {
      expect(result.current.sessionToken).toBe(mockTokenInstance);
    });

    await act(async () => {
      await result.current.fetchSuggestions("wine");
    });

    expect(mockFetchSuggestions).toHaveBeenCalledWith({
      input: "wine",
      sessionToken: mockTokenInstance,
    });
    expect(result.current.suggestions).toEqual(mockSuggestions);
    expect(result.current.isLoading).toBe(false);
  });

  it("should fetch place details, complete session, and refresh token", async () => {
    const mockSuggestion = {
      placePrediction: {
        text: { text: "Mock Place" },
        toPlace: jest.fn().mockReturnValue(mockPlaceInstance),
      },
    } as any;

    const { result } = renderHook(() => usePlacesAutocompleteSession());

    await waitFor(() => {
      expect(result.current.sessionToken).toBe(mockTokenInstance);
    });

    // Clear initial mock calls to track refresh
    mockPlaces.AutocompleteSessionToken.mockClear();

    let detailsResult;
    await act(async () => {
      detailsResult = await result.current.fetchPlaceDetails(mockSuggestion);
    });

    expect(mockSuggestion.placePrediction.toPlace).toHaveBeenCalled();
    expect(mockPlaceInstance.fetchFields).toHaveBeenCalled();
    expect(mockPlaces.AutocompleteSessionToken).toHaveBeenCalled(); // verified refresh token gets called
    expect(detailsResult).toBe(mockPlaceInstance);
  });

  it("should prepend synthetic test wineries in development/E2E mode", async () => {
    const originalEnv = process.env.NODE_ENV;
    (process.env as any).NODE_ENV = "development";

    const { useWineryStore } = await import("@/lib/stores/wineryStore");
    useWineryStore.setState({
      persistentWineries: [
        {
          id: "test-winery-silent-valley",
          name: "Silent Valley Cellars (Test Winery)",
          address: "1000 Secret Hollow Rd, Hammondsport, NY",
          latitude: 42.45,
          longitude: -77.2,
          isFavorite: false,
          userVisited: false,
        } as any,
      ],
    });

    mockFetchSuggestions.mockResolvedValue({ suggestions: [] });

    const { result } = renderHook(() => usePlacesAutocompleteSession());

    await waitFor(() => {
      expect(result.current.sessionToken).toBe(mockTokenInstance);
    });

    await act(async () => {
      await result.current.fetchSuggestions("Silent");
    });

    expect(result.current.suggestions).toHaveLength(1);
    const suggestion = result.current.suggestions[0];
    expect(suggestion.placePrediction?.mainText?.text).toBe("Silent Valley Cellars (Test Winery)");
    expect(suggestion.placePrediction?.secondaryText?.text).toContain("1000 Secret Hollow Rd");
    expect(suggestion.placePrediction?.toPlace().id).toBe("test-winery-silent-valley");

    (process.env as any).NODE_ENV = originalEnv;
  });

  it('should request ratings, regularOpeningHours, uppercase websiteURI, and internationalPhoneNumber in fetchPlaceDetails', async () => {
    function hasStringFieldsArray(value: unknown): value is { fields: string[] } {
      if (typeof value !== 'object' || value === null || Array.isArray(value)) {
        return false;
      }
      if (!('fields' in value)) {
        return false;
      }
      return Array.isArray(value.fields) && value.fields.every((item) => typeof item === 'string');
    }

    mockFetchSuggestions.mockResolvedValueOnce({
      suggestions: [
        {
          placePrediction: {
            text: { text: 'Apple Barrel Orchards' },
            mainText: { text: 'Apple Barrel Orchards' },
            secondaryText: { text: 'Penn Yan, NY' },
            toPlace: jest.fn().mockReturnValue(mockPlaceInstance),
          },
        },
      ],
    });

    const { result } = renderHook(() => usePlacesAutocompleteSession());

    await waitFor(() => {
      expect(result.current.sessionToken).toBe(mockTokenInstance);
    });

    await act(async () => {
      await result.current.fetchSuggestions('Apple Barrel');
    });

    expect(result.current.suggestions.length).toBeGreaterThanOrEqual(1);
    const firstSuggestion = result.current.suggestions[0];

    await act(async () => {
      await result.current.fetchPlaceDetails(firstSuggestion);
    });

    expect(mockPlaceInstance.fetchFields).toHaveBeenCalledTimes(1);
    const fetchArg: unknown = mockPlaceInstance.fetchFields.mock.calls[0]?.[0];
    expect(hasStringFieldsArray(fetchArg)).toBe(true);
    if (hasStringFieldsArray(fetchArg)) {
      expect(fetchArg.fields).toEqual(
        expect.arrayContaining([
          'rating',
          'userRatingCount',
          'regularOpeningHours',
          'websiteURI',
          'internationalPhoneNumber',
          'isGoodForChildren',
          'hasOutdoorSeating',
        ])
      );
      expect(fetchArg.fields).not.toContain('websiteUri');
    }
  });
});

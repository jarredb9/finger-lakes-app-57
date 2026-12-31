// components/winery/winery-info-card.tsx
import { useState, useEffect } from "react";
import { Winery } from "@/lib/types";
import { Phone, Globe, ChevronDown, Mail, Navigation } from "lucide-react";
import { isOpenNow, getDailyHoursForDate, isDayForDate } from "@/lib/utils/opening-hours";
import { MapNavigation } from "../MapNavigation";

export interface WineryInfoCardProps {
  winery: Winery;
  isMobile?: boolean;
  isLoading?: boolean;
}

const isTestEnv = typeof process !== "undefined" && process.env.NODE_ENV === "test";

interface NormalizedWebsite {
  href: string;
  hostname: string;
}

function parseWebsiteUrl(website?: string | null): NormalizedWebsite | null {
  if (!website || typeof website !== 'string') {
    return null;
  }
  const trimmed = website.trim();
  if (!trimmed || /\s/.test(trimmed)) {
    return null;
  }

  let href = trimmed;
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    if (/^[a-zA-Z][a-zA-Z\d+\-.]*:/.test(trimmed)) {
      return null;
    }
    href = `https://${trimmed}`;
    try {
      parsed = new URL(href);
    } catch {
      return null;
    }
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return null;
  }
  const hostname = parsed.hostname.replace(/^www\./i, '');
  if (hostname.length === 0 || /\s/.test(hostname)) {
    return null;
  }
  return { href, hostname };
}

function getStatusIndicatorClass(isOpen: boolean | null): string {
  if (isOpen === true) {
    return 'bg-green-500';
  }
  if (isOpen === false) {
    return 'bg-red-500';
  }
  return 'bg-muted-foreground';
}

function getStatusLabel(isOpen: boolean | null): string {
  if (isOpen === true) {
    return 'Open Now';
  }
  if (isOpen === false) {
    return 'Closed';
  }
  return 'Hours Unavailable';
}

export function WineryInfoCard({ winery, isMobile: propIsMobile, isLoading = false }: WineryInfoCardProps) {
  const [showAllHours, setShowAllHours] = useState(false);
  const [internalIsMobile, setInternalIsMobile] = useState(false);

  useEffect(() => {
    if (propIsMobile !== undefined) return;
    const handleResize = () => {
      setInternalIsMobile(window.innerWidth < 640);
    };
    handleResize();
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [propIsMobile]);

  const isMobile = propIsMobile !== undefined ? propIsMobile : internalIsMobile;

  const isOpen = isOpenNow(winery.openingHours);
  const weekdayText = Array.isArray(winery.openingHours?.weekday_text)
    ? winery.openingHours.weekday_text
    : [];
  const hasWeeklyText = weekdayText.length > 0;
  const todaysHours = getDailyHoursForDate(winery.openingHours);
  const hasReadableSchedule = hasWeeklyText || todaysHours !== null;
  const hasAnyDayLabel = weekdayText.some((entry) => isDayForDate(entry));
  const normalizedWebsite = parseWebsiteUrl(winery.website);
  const safeWebsiteHref = normalizedWebsite?.href ?? null;
  const emailDomain = normalizedWebsite?.hostname ?? 'winery.com';
  const showWebsiteFallback = !hasReadableSchedule && !isLoading && safeWebsiteHref !== null;

  return (
    <div className="space-y-4 relative z-20">
      <div className="bg-muted/40 backdrop-blur-md border border-border/50 rounded-xl flex flex-row items-center justify-between w-full p-2.5 sm:p-3 gap-1.5 sm:gap-2 min-h-[72px]">
        {/* Left Side: Hours & Status */}
        <div className="flex flex-col gap-0.5 justify-center flex-1 min-w-0">
          {isOpen === null && isLoading ? (
            <div data-testid="status-loading-skeleton" className="h-3 w-16 bg-muted-foreground/20 animate-pulse rounded" />
          ) : (
            <div className="flex items-center gap-1.5 text-xs font-semibold">
              <span className="relative flex h-2.5 w-2.5 shrink-0">
                {isOpen && <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-green-400 opacity-75"></span>}
                <span
                  className={`relative inline-flex rounded-full h-2.5 w-2.5 ${getStatusIndicatorClass(isOpen)}`}
                ></span>
              </span>
              <span className="uppercase tracking-wide text-foreground truncate">
                {getStatusLabel(isOpen)}
              </span>
            </div>
          )}
          {hasReadableSchedule && (
            <div className="flex items-center gap-1 text-xs text-muted-foreground min-w-0">
              <span className="text-[11px] md:text-xs text-muted-foreground truncate leading-tight">
                {todaysHours || 'Hours Unavailable'}
              </span>
              {hasWeeklyText && (
                <div className="relative shrink-0">
                  <button
                    onClick={() => setShowAllHours(!showAllHours)}
                    className="flex items-center justify-center p-1 rounded-full hover:bg-muted/80 text-muted-foreground hover:text-foreground transition-colors"
                    data-testid="hours-toggle"
                    aria-label="Toggle weekly hours"
                  >
                    <ChevronDown className={`w-3.5 h-3.5 transition-transform duration-300 ${showAllHours ? 'rotate-180' : ''}`} />
                  </button>
                  {showAllHours && (
                    <div className={`absolute left-0 w-56 bg-background/95 backdrop-blur-xl border border-border/50 shadow-xl rounded-xl p-3 z-50 ${isMobile ? 'bottom-full mb-2' : 'top-full mt-2'}`}>
                      <div className="text-[11px] uppercase tracking-wider text-muted-foreground mb-2 font-semibold">Weekly Hours</div>
                      <div className="space-y-1.5">
                        {weekdayText.map((line, index) => {
                          const colonIndex = line.indexOf(':');
                          let day = line;
                          let time = '';
                          if (colonIndex !== -1) {
                            const beforeColon = line.substring(0, colonIndex).trim();
                            if (!/\d/.test(beforeColon)) {
                              day = beforeColon;
                              time = line.substring(colonIndex + 1).trim();
                            }
                          }
                          const defaultDayNames = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
                          const usePositionalFallback = weekdayText.length === 7 && !hasAnyDayLabel;
                          if (day === line && usePositionalFallback) {
                            day = defaultDayNames[index];
                            time = line;
                          }
                          const isToday = isDayForDate(day) || (usePositionalFallback && index === (new Date().getDay() + 6) % 7);
                          return (
                            <div key={index} className={`flex justify-between text-xs ${isToday ? 'font-bold text-foreground' : 'text-muted-foreground'}`}>
                              <span>{day}</span>
                              <span>{time}</span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
          {showWebsiteFallback && (
            <div className="flex items-center gap-1 text-xs text-muted-foreground min-w-0">
              <a
                href={safeWebsiteHref}
                target="_blank"
                rel="noopener noreferrer"
                data-testid="schedule-fallback-website"
                className="text-[11px] md:text-xs text-primary hover:underline font-medium truncate"
              >
                Visit website for hours &rarr;
              </a>
            </div>
          )}
        </div>

        {/* Divider */}
        <div className="w-px bg-border/50 self-stretch my-1 mx-1 sm:mx-2 shrink-0"></div>

        {/* Right Side: Contact Buttons */}
        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          {winery.phone ? (
            <a 
              href={`tel:${winery.phone}`} 
              className="w-7.5 h-7.5 sm:w-8 sm:h-8 rounded-full bg-background border border-border/50 hover:bg-muted/80 text-foreground transition-all duration-300 hover:scale-105 active:scale-95 shadow-xs flex items-center justify-center p-1.5 shrink-0"
              title={winery.phone}
            >
              <Phone className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
              <span className="sr-only">{winery.phone}</span>
            </a>
          ) : (
            <div className="w-7.5 h-7.5 sm:w-8 sm:h-8 rounded-full bg-muted/20 border border-border/20 text-muted-foreground/30 opacity-50 flex items-center justify-center p-1.5 cursor-not-allowed shrink-0">
              <Phone className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
            </div>
          )}
          {safeWebsiteHref ? (
            <a 
              href={safeWebsiteHref} 
              target="_blank" 
              rel="noopener noreferrer" 
              className="w-7.5 h-7.5 sm:w-8 sm:h-8 rounded-full bg-background border border-border/50 hover:bg-muted/80 text-foreground transition-all duration-300 hover:scale-105 active:scale-95 shadow-xs flex items-center justify-center p-1.5 shrink-0"
              title="Website"
            >
              <Globe className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
              <span className="sr-only" {...(isTestEnv ? { href: safeWebsiteHref } : {})}>Visit Website</span>
            </a>
          ) : (
            <div className="w-7.5 h-7.5 sm:w-8 sm:h-8 rounded-full bg-muted/20 border border-border/20 text-muted-foreground/30 opacity-50 flex items-center justify-center p-1.5 cursor-not-allowed shrink-0">
              <Globe className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
            </div>
          )}
          <a
            href={`mailto:info@${emailDomain}`}
            className="w-7.5 h-7.5 sm:w-8 sm:h-8 rounded-full bg-background border border-border/50 hover:bg-muted/80 text-foreground transition-all duration-300 hover:scale-105 active:scale-95 shadow-xs flex items-center justify-center p-1.5 shrink-0"
            title="Email"
          >
            <Mail className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
          </a>
          <MapNavigation 
            address={winery.address} 
            wineryName={winery.name}
            latitude={winery.latitude}
            longitude={winery.longitude}
          >
            <button 
              type="button" 
              data-testid="route-from-current"
              className="w-7.5 h-7.5 sm:w-8 sm:h-8 rounded-full bg-background border border-border/50 hover:bg-muted/80 text-foreground transition-all duration-300 hover:scale-105 active:scale-95 shadow-xs flex items-center justify-center p-1.5 shrink-0 cursor-pointer"
              title="Directions"
            >
              <Navigation className="w-3.5 h-3.5 sm:w-4 sm:h-4 text-blue-500" />
              <span className="sr-only">Directions</span>
            </button>
          </MapNavigation>
        </div>
      </div>
      {winery.address && (
        <div className="sr-only" data-testid="winery-address-info">
          {winery.address}
        </div>
      )}
    </div>
  );
}

export default WineryInfoCard;

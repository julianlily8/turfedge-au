import type { WeatherInfo } from '../lib/types';
import { Wind } from 'lucide-react';

export function WindCompass({ weather }: { weather?: WeatherInfo | null }) {
  if (!weather) return null;
  const windSpeed = weather.wind_speed_kmh ?? weather.wind_kph;
  const effectTone = weather.effect?.includes('Headwind')
    ? 'border-[#E05A2B]/40 bg-[var(--value-tint)] text-[var(--brand-coral-text)]'
    : weather.effect?.includes('Tailwind')
    ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
    : 'border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]';

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--ink-muted)] tabular-nums">
      <span className="inline-flex items-center gap-1 font-medium text-[var(--ink)]">
        <Wind className="h-3.5 w-3.5 text-[var(--rated-text)]" />
        {windSpeed !== null && windSpeed !== undefined ? `${Math.round(windSpeed)} km/h` : 'Wind N/A'}{' '}
        {weather.wind_compass || ''}
      </span>
      {weather.effect && (
        <span className={`rounded border px-1.5 py-0.5 text-[11px] font-semibold ${effectTone}`}>
          {weather.effect}
        </span>
      )}
      {weather.temperature_c !== null && weather.temperature_c !== undefined && (
        <span>{Math.round(weather.temperature_c)}°C</span>
      )}
      {weather.rain_chance_pct > 0 && <span>Rain {weather.rain_chance_pct}%</span>}
    </div>
  );
}

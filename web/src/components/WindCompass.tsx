import type { WeatherInfo } from '../lib/types';
import { Wind } from 'lucide-react';

export function WindCompass({ weather }: { weather?: WeatherInfo | null }) {
  if (!weather) return null;
  const windSpeed = weather.wind_speed_kmh ?? weather.wind_kph;
  const effectTone = weather.effect?.includes('Headwind')
    ? 'border-[#E05A2B]/35 bg-[#FFF2EC] text-[#C2461B]'
    : weather.effect?.includes('Tailwind')
    ? 'border-[#147D55]/30 bg-[#ECFDF5] text-[#147D55]'
    : 'border-[#DDE4E9] bg-[#EEF2F4] text-[#52646D]';

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-[#52646D] tabular-nums">
      <span className="inline-flex items-center gap-1 font-medium text-[#112027]">
        <Wind className="h-3.5 w-3.5 text-[#0D3B4C]" />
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

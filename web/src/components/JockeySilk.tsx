import { useEffect, useId, useState } from 'react';
import { normalizeApostropheCasing } from '../lib/plainLabels';

export type SilkPattern =
  | 'solid'
  | 'sash'
  | 'stripes'
  | 'hoops'
  | 'spots'
  | 'stars'
  | 'chevron'
  | 'halves'
  | 'diamonds';

export interface DeterministicSilkSpec {
  body: string;
  accent: string;
  sleeves: string;
  cap: string;
  pattern: SilkPattern;
}

const SILK_PATTERNS: SilkPattern[] = [
  'sash',
  'stripes',
  'hoops',
  'spots',
  'stars',
  'chevron',
  'halves',
  'diamonds',
  'solid',
];

const TURF_PALETTES: { body: string; accent: string; sleeves: string; cap: string }[] = [
  { body: '#133C55', accent: '#F4C430', sleeves: '#133C55', cap: '#F4C430' },
  { body: '#FFFFFF', accent: '#C62828', sleeves: '#C62828', cap: '#FFFFFF' },
  { body: '#1B5E20', accent: '#FFFFFF', sleeves: '#1B5E20', cap: '#F4C430' },
  { body: '#1565C0', accent: '#FFFFFF', sleeves: '#F4C430', cap: '#1565C0' },
  { body: '#1E293B', accent: '#F59E0B', sleeves: '#1E293B', cap: '#F59E0B' },
  { body: '#B91C1C', accent: '#FFFFFF', sleeves: '#112027', cap: '#B91C1C' },
  { body: '#6D28D9', accent: '#FDE047', sleeves: '#FFFFFF', cap: '#6D28D9' },
  { body: '#D81B60', accent: '#FFFFFF', sleeves: '#D81B60', cap: '#112027' },
  { body: '#0284C7', accent: '#0D3B4C', sleeves: '#FFFFFF', cap: '#0284C7' },
  { body: '#E05A2B', accent: '#FFFFFF', sleeves: '#0D3B4C', cap: '#E05A2B' },
  { body: '#7F1D1D', accent: '#FBBF24', sleeves: '#7F1D1D', cap: '#FBBF24' },
  { body: '#FACC15', accent: '#112027', sleeves: '#112027', cap: '#FACC15' },
  { body: '#FFFFFF', accent: '#0D3B4C', sleeves: '#0D3B4C', cap: '#E05A2B' },
  { body: '#0F766E', accent: '#FFFFFF', sleeves: '#FACC15', cap: '#0F766E' },
];

function hashString(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i++) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h >>> 0);
}

export function getDeterministicSilkSpec(
  runnerName: string,
  runnerNumber?: number,
  silkMeta?: string
): DeterministicSilkSpec {
  const seed = `${(runnerName || '').trim().toLowerCase()}|${(silkMeta || '').trim().toLowerCase()}|${runnerNumber ?? 0}`;
  const h = hashString(seed);
  const palette = TURF_PALETTES[h % TURF_PALETTES.length];
  const pattern = SILK_PATTERNS[(h >>> 5) % SILK_PATTERNS.length];
  const flipSleeves = ((h >>> 11) & 1) === 1;
  return {
    body: palette.body,
    accent: palette.accent,
    sleeves: flipSleeves ? palette.accent : palette.sleeves,
    cap: palette.cap,
    pattern,
  };
}

interface JockeySilkProps {
  runnerName: string;
  runnerNumber?: number;
  silkUrl?: string;
  silkMeta?: string;
  size?: number;
  className?: string;
  /** When true: renders real silk dimmed/desaturated, or neutral muted blank silhouette if silkUrl is absent (never hashed colours). */
  scratched?: boolean;
  /** Forces neutral blank silhouette when silkUrl is absent instead of hashed fallback colours. */
  neutralFallback?: boolean;
}

export function JockeySilk({
  runnerName,
  runnerNumber,
  silkUrl,
  silkMeta,
  size = 30,
  className = '',
  scratched = false,
  neutralFallback = false,
}: JockeySilkProps) {
  const [imgFailed, setImgFailed] = useState(false);
  const rawId = useId();
  const clipId = `silk-body-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`;

  useEffect(() => {
    setImgFailed(false);
  }, [silkUrl]);

  const displayName = normalizeApostropheCasing(runnerName);
  const trimmedUrl = (silkUrl || '').trim();
  const showRemoteImage = Boolean(trimmedUrl && !imgFailed);

  if (showRemoteImage) {
    return (
      <span
        style={{ width: size, height: size }}
        className={`inline-flex shrink-0 items-center justify-center overflow-hidden rounded-md border border-[var(--silk-border)] bg-[var(--silk-bg)] p-0.5 ${className}`}
        title={displayName}
        data-silk-mode={scratched ? 'image-scratched' : 'image'}
      >
        <img
          src={trimmedUrl}
          alt={`${displayName} silks`}
          width={size - 4}
          height={size - 4}
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setImgFailed(true)}
          className={`h-full w-full object-contain ${scratched ? 'opacity-45 grayscale-[35%]' : ''}`}
        />
      </span>
    );
  }

  if (scratched || neutralFallback) {
    return (
      <span
        style={{ width: size, height: size }}
        className={`inline-flex shrink-0 items-center justify-center rounded-md border border-[var(--silk-border)] bg-[var(--surface-band)] p-0.5 ${className}`}
        title={displayName}
        aria-label={`${displayName} silk unavailable`}
        data-silk-mode="neutral-outline"
      >
        <svg
          viewBox="0 0 36 36"
          width={size - 2}
          height={size - 2}
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
          role="img"
        >
          <path
            d="M12.5 7.5C12.5 4.3 15 2.5 18 2.5C21 2.5 23.5 4.3 23.5 7.5H12.5Z"
            fill="var(--surface)"
            stroke="var(--ink-muted)"
            strokeOpacity="0.45"
            strokeWidth="1.1"
            strokeLinejoin="round"
          />
          <path
            d="M11 11.5L4.5 17L7.4 21.8L10.7 18.6L11 11.5Z"
            fill="var(--surface)"
            stroke="var(--ink-muted)"
            strokeOpacity="0.45"
            strokeWidth="1.1"
            strokeLinejoin="round"
          />
          <path
            d="M25 11.5L31.5 17L28.6 21.8L25.3 18.6L25 11.5Z"
            fill="var(--surface)"
            stroke="var(--ink-muted)"
            strokeOpacity="0.45"
            strokeWidth="1.1"
            strokeLinejoin="round"
          />
          <path
            d="M11 11.5L14.8 10.5L18 12.6L21.2 10.5L25 11.5L26 32.5H10L11 11.5Z"
            fill="var(--surface)"
            stroke="var(--ink-muted)"
            strokeOpacity="0.45"
            strokeWidth="1.15"
            strokeLinejoin="round"
          />
        </svg>
      </span>
    );
  }

  const spec = getDeterministicSilkSpec(runnerName, runnerNumber, silkMeta);

  return (
    <span
      style={{ width: size, height: size }}
      className={`inline-flex shrink-0 items-center justify-center rounded-md border border-[var(--silk-border)] bg-[var(--silk-bg)] p-0.5 ${className}`}
      title={displayName}
      aria-label={`${displayName} racing silks`}
      data-silk-mode="svg"
    >
      <svg
        viewBox="0 0 36 36"
        width={size - 2}
        height={size - 2}
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        role="img"
      >
        <defs>
          <clipPath id={clipId}>
            <path d="M11 11.5L14.8 10.5L18 12.6L21.2 10.5L25 11.5L26 32.5H10L11 11.5Z" />
          </clipPath>
        </defs>

        <path
          d="M12.5 7.5C12.5 4.3 15 2.5 18 2.5C21 2.5 23.5 4.3 23.5 7.5H12.5Z"
          fill={spec.cap}
          stroke="#CBD5DC"
          strokeWidth="0.9"
          strokeLinejoin="round"
        />
        <path
          d="M12 7.5H25.2C25.6 7.5 25.8 8 25.4 8.3C24.2 9 22.8 8.6 22 8.4H12V7.5Z"
          fill={spec.accent}
          stroke="#CBD5DC"
          strokeWidth="0.6"
        />

        <path
          d="M11 11.5L4.5 17L7.4 21.8L10.7 18.6L11 11.5Z"
          fill={spec.sleeves}
          stroke="#CBD5DC"
          strokeWidth="0.9"
          strokeLinejoin="round"
        />
        <path
          d="M25 11.5L31.5 17L28.6 21.8L25.3 18.6L25 11.5Z"
          fill={spec.sleeves}
          stroke="#CBD5DC"
          strokeWidth="0.9"
          strokeLinejoin="round"
        />

        <path
          d="M11 11.5L14.8 10.5L18 12.6L21.2 10.5L25 11.5L26 32.5H10L11 11.5Z"
          fill={spec.body}
        />

        <g clipPath={`url(#${clipId})`}>
          {spec.pattern === 'sash' && (
            <polygon points="8,12 13.5,10 28,31 22.5,33" fill={spec.accent} />
          )}
          {spec.pattern === 'stripes' && (
            <>
              <rect x="12.2" y="10" width="2.4" height="23" fill={spec.accent} />
              <rect x="16.8" y="10" width="2.4" height="23" fill={spec.accent} />
              <rect x="21.4" y="10" width="2.4" height="23" fill={spec.accent} />
            </>
          )}
          {spec.pattern === 'hoops' && (
            <>
              <rect x="9" y="15.2" width="18" height="3.2" fill={spec.accent} />
              <rect x="9" y="21.2" width="18" height="3.2" fill={spec.accent} />
              <rect x="9" y="27.2" width="18" height="3.2" fill={spec.accent} />
            </>
          )}
          {spec.pattern === 'spots' && (
            <>
              <circle cx="14.2" cy="16.5" r="2" fill={spec.accent} />
              <circle cx="21.8" cy="16.5" r="2" fill={spec.accent} />
              <circle cx="18" cy="22" r="2" fill={spec.accent} />
              <circle cx="14.2" cy="27.5" r="2" fill={spec.accent} />
              <circle cx="21.8" cy="27.5" r="2" fill={spec.accent} />
            </>
          )}
          {spec.pattern === 'stars' && (
            <polygon
              points="18,15.2 19.4,19.2 23.6,19.2 20.2,21.6 21.5,25.6 18,23.2 14.5,25.6 15.8,21.6 12.4,19.2 16.6,19.2"
              fill={spec.accent}
            />
          )}
          {spec.pattern === 'chevron' && (
            <polygon points="9,15.5 18,22.5 27,15.5 27,20.2 18,27.2 9,20.2" fill={spec.accent} />
          )}
          {spec.pattern === 'halves' && <rect x="18" y="10" width="9" height="23" fill={spec.accent} />}
          {spec.pattern === 'diamonds' && (
            <>
              <polygon points="18,14 21.5,18.5 18,23 14.5,18.5" fill={spec.accent} />
              <polygon points="18,23.5 21.5,28 18,32.5 14.5,28" fill={spec.accent} />
            </>
          )}
        </g>

        <path
          d="M11 11.5L14.8 10.5L18 12.6L21.2 10.5L25 11.5L26 32.5H10L11 11.5Z"
          fill="none"
          stroke="#CBD5DC"
          strokeWidth="0.95"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}

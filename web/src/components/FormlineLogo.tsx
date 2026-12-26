interface FormlineLogoProps {
  variant?: 'onPetrol' | 'onSurface';
}

/**
 * Option B — Minimal Split Wordmark:
 * Crisp heavy italic Barlow Condensed FORM (white) + LINE (coral #F06E3E), no underlines or tails.
 * Tight symmetric viewBox around ALL-CAPS glyph ink bounds so vertical center matches header nav & icons.
 */
export function FormlineLogo({ variant = 'onPetrol' }: FormlineLogoProps) {
  const isOnPetrol = variant === 'onPetrol';
  const formFill = isOnPetrol ? '#FFFFFF' : 'var(--ink)';
  const lineFill = isOnPetrol ? '#F06E3E' : '#E05A2B';

  return (
    <span className="inline-flex items-center select-none" aria-label="Formline">
      <svg
        viewBox="0 0 112 22"
        width="112"
        height="22"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="block h-[20px] w-auto shrink-0 sm:h-[22px]"
        role="img"
        aria-label="FORMLINE"
      >
        <text
          x="1"
          y="20.2"
          fontFamily="'Barlow Condensed', 'DM Sans', ui-sans-serif, sans-serif"
          fontSize="26"
          fontWeight="800"
          fontStyle="italic"
          letterSpacing="0.6"
        >
          <tspan fill={formFill}>FORM</tspan>
          <tspan fill={lineFill}>LINE</tspan>
        </text>
      </svg>
    </span>
  );
}

interface FormlineLogoProps {
  variant?: 'onPetrol' | 'onSurface';
}

/**
 * Option B — Minimal Split Wordmark:
 * Crisp heavy italic Barlow Condensed FORM (white) + LINE (coral #F06E3E), no underlines or tails.
 */
export function FormlineLogo({ variant = 'onPetrol' }: FormlineLogoProps) {
  const isOnPetrol = variant === 'onPetrol';
  const formFill = isOnPetrol ? '#FFFFFF' : 'var(--ink)';
  const lineFill = isOnPetrol ? '#F06E3E' : '#E05A2B';

  return (
    <span className="inline-flex items-center select-none" aria-label="Formline">
      <svg
        viewBox="0 0 116 30"
        width="116"
        height="30"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="block h-[26px] w-auto shrink-0 sm:h-[30px]"
        role="img"
        aria-label="FORMLINE"
      >
        <text
          x="2"
          y="23.5"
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

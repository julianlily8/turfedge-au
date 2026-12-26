interface FormlineLogoProps {
  variant?: 'onPetrol' | 'onSurface';
}

/**
 * Unified inline FORMLINE wordmark (no detached icon):
 * bold italic condensed FORM + Coral LINE with integrated finishing-line rail stroke.
 */
export function FormlineLogo({ variant = 'onPetrol' }: FormlineLogoProps) {
  const isOnPetrol = variant === 'onPetrol';
  const formFill = isOnPetrol ? '#FFFFFF' : 'var(--ink)';
  const lineFill = isOnPetrol ? '#F06E3E' : '#E05A2B';
  const railStroke = isOnPetrol ? '#F06E3E' : '#E05A2B';

  return (
    <span className="inline-flex items-center select-none" aria-label="Formline">
      <svg
        viewBox="0 0 156 32"
        width="136"
        height="28"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="block h-7 w-auto shrink-0"
        role="img"
        aria-label="FORMLINE"
      >
        <text
          x="1"
          y="22"
          fontFamily="'Barlow Condensed', 'DM Sans', ui-sans-serif, sans-serif"
          fontSize="26"
          fontWeight="800"
          fontStyle="italic"
          letterSpacing="1.2"
          fill={formFill}
        >
          FORM
          <tspan fill={lineFill}>LINE</tspan>
        </text>
        {/* Integrated finishing-line rail accent */}
        <path
          d="M2 28.5 H114 L120 26.2 H152"
          stroke={railStroke}
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}

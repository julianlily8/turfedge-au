interface FormlineLogoProps {
  variant?: 'onPetrol' | 'onSurface';
}

export function FormlineLogo({ variant = 'onPetrol' }: FormlineLogoProps) {
  const isLightText = variant === 'onPetrol';
  return (
    <div className="inline-flex items-center gap-2.5 select-none">
      {/* Minimal geometric Track Coral running-rail mark */}
      <svg
        width="30"
        height="26"
        viewBox="0 0 30 26"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
        className="shrink-0"
      >
        <path d="M3 7.5H27" stroke="#E05A2B" strokeWidth="2.8" strokeLinecap="round" />
        <path
          d="M3 16.5H22.5"
          stroke={isLightText ? '#FFFFFF' : 'currentColor'}
          strokeWidth="2.4"
          strokeLinecap="round"
          className={isLightText ? '' : 'text-[var(--ink)]'}
        />
        <path
          d="M8.5 7.5V22.5M18.5 7.5V22.5"
          stroke={isLightText ? 'rgba(255,255,255,0.55)' : 'currentColor'}
          strokeOpacity={isLightText ? undefined : 0.45}
          strokeWidth="2"
          strokeLinecap="round"
          className={isLightText ? '' : 'text-[var(--ink-muted)]'}
        />
        <circle cx="25.5" cy="16.5" r="2.2" fill="#E05A2B" />
      </svg>
      <div className="flex flex-col leading-none">
        <span
          className={`font-display text-[23px] font-extrabold uppercase tracking-[0.06em] ${
            isLightText ? 'text-white' : 'text-[var(--ink)]'
          }`}
        >
          FORMLINE
        </span>
      </div>
    </div>
  );
}

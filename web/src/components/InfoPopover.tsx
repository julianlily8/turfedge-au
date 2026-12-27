import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { HelpCircle } from 'lucide-react';

interface InfoPopoverProps {
  label: string;
  content: string;
  iconClassName?: string;
}

export function InfoPopover({ label, content, iconClassName = 'h-3.5 w-3.5' }: InfoPopoverProps) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<{ top: number; left: number; width: number }>({
    top: 0,
    left: 12,
    width: 260,
  });
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);

  const updatePosition = () => {
    const btn = btnRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(268, Math.max(200, vw - 24));
    const margin = 12;

    let left = rect.left + rect.width / 2 - width / 2;
    left = Math.max(margin, Math.min(left, vw - width - margin));

    const panelHeight = panelRef.current?.offsetHeight || 96;
    const spaceBelow = vh - rect.bottom;
    const top =
      spaceBelow >= panelHeight + 14 || rect.top < panelHeight + 14
        ? Math.min(vh - panelHeight - margin, rect.bottom + 8)
        : Math.max(margin, rect.top - panelHeight - 8);

    setCoords({ top, left, width });
  };

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
  }, [open]);

  useEffect(() => {
    if (!open) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        btnRef.current?.focus();
      }
    };

    const handlePointerDown = (e: MouseEvent | TouchEvent) => {
      const target = e.target as Node | null;
      if (
        target &&
        !btnRef.current?.contains(target) &&
        !panelRef.current?.contains(target)
      ) {
        setOpen(false);
      }
    };

    const handleReposition = () => updatePosition();

    document.addEventListener('keydown', handleKeyDown);
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('touchstart', handlePointerDown, { passive: true });
    window.addEventListener('resize', handleReposition);
    window.addEventListener('scroll', handleReposition, true);

    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('touchstart', handlePointerDown);
      window.removeEventListener('resize', handleReposition);
      window.removeEventListener('scroll', handleReposition, true);
    };
  }, [open]);

  return (
    <span className="relative inline-flex items-center">
      <button
        ref={btnRef}
        type="button"
        aria-label={label}
        aria-expanded={open}
        data-testid="info-popover-btn"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
        className={`-m-1.5 inline-flex min-h-[32px] min-w-[32px] cursor-pointer items-center justify-center rounded-full p-1.5 transition focus:outline-none focus:ring-2 focus:ring-[#0D3B4C]/40 ${
          open
            ? 'text-[var(--rated-text)]'
            : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
        }`}
      >
        <HelpCircle className={iconClassName} />
      </button>

      {open && (
        <div
          ref={panelRef}
          role="tooltip"
          data-testid="info-popover-panel"
          style={{
            position: 'fixed',
            top: `${coords.top}px`,
            left: `${coords.left}px`,
            width: `${coords.width}px`,
          }}
          className="z-[80] rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2.5 text-left text-[11.5px] font-normal normal-case leading-relaxed tracking-normal text-[var(--ink)] shadow-xl"
        >
          {content}
        </div>
      )}
    </span>
  );
}

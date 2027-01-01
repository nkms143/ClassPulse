import { useEffect, useRef, useState } from 'react';
import { MoreHorizontal } from 'lucide-react';

interface RowActionsMenuProps {
  label: string;
  onSelect: () => void;
  disabled?: boolean;
  ariaLabel?: string;
}

/**
 * Compact "more" (⋯) button opening a single secondary row action (e.g. "Send manually")
 * with zero horizontal overflow at 360px viewports.
 */
export function RowActionsMenu({
  label,
  onSelect,
  disabled = false,
  ariaLabel = 'More actions',
}: RowActionsMenuProps) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [open]);

  return (
    <div ref={containerRef} className="relative inline-block">
      <button
        type="button"
        aria-label={ariaLabel}
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((prev) => !prev)}
        className="inline-flex items-center justify-center rounded-lg border border-slate-300 bg-white h-9 w-9 text-slate-600 hover:bg-slate-100 disabled:opacity-50"
      >
        <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 mt-1 z-30 min-w-[148px] rounded-xl border border-slate-200 bg-white py-1 shadow-lg"
        >
          <button
            type="button"
            role="menuitem"
            disabled={disabled}
            onClick={() => {
              setOpen(false);
              onSelect();
            }}
            className="w-full text-left px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 whitespace-nowrap"
          >
            {label}
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * Compact "more" (⋯) button opening a single secondary row action (e.g. "Send manually")
 * rendered via portal so `overflow-x-auto` table wrappers never clip it.
 */
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { MoreHorizontal } from 'lucide-react';

interface RowActionsMenuProps {
  label: string;
  onSelect: () => void;
  disabled?: boolean;
  ariaLabel?: string;
}

const VIEWPORT_MARGIN_PX = 8;
const MENU_GAP_PX = 4;

/**
 * Renders a row-level secondary action menu portaled to `document.body` with
 * viewport-clamped `position: fixed` coordinates.
 * Owns open state and menu coordinates; parent handles the `onSelect` action.
 */
export function RowActionsMenu({
  label,
  onSelect,
  disabled = false,
  ariaLabel = 'More actions',
}: RowActionsMenuProps) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<{ top: number; left: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current || !menuRef.current) return;

    const triggerRect = triggerRef.current.getBoundingClientRect();
    const menuRect = menuRef.current.getBoundingClientRect();
    const menuWidth = menuRect.width || 148;
    const menuHeight = menuRect.height || 40;
    const vpWidth = window.visualViewport?.width ?? window.innerWidth;
    const vpHeight = window.visualViewport?.height ?? window.innerHeight;
    const vpOffsetTop = window.visualViewport?.offsetTop ?? 0;
    const vpOffsetLeft = window.visualViewport?.offsetLeft ?? 0;

    // Flip upward when opening downward would clip past the bottom viewport edge.
    const spaceBelow = vpOffsetTop + vpHeight - triggerRect.bottom - VIEWPORT_MARGIN_PX;
    const spaceAbove = triggerRect.top - vpOffsetTop - VIEWPORT_MARGIN_PX;
    const openUpward = spaceBelow < menuHeight + MENU_GAP_PX && spaceAbove > spaceBelow;
    const rawTop = openUpward
      ? triggerRect.top - MENU_GAP_PX - menuHeight
      : triggerRect.bottom + MENU_GAP_PX;
    const top = Math.max(
      vpOffsetTop + VIEWPORT_MARGIN_PX,
      Math.min(rawTop, vpOffsetTop + vpHeight - menuHeight - VIEWPORT_MARGIN_PX),
    );

    // Right-align to trigger and clamp inside viewport so 360px screens never overflow.
    const rawLeft = triggerRect.right - menuWidth;
    const maxLeft = Math.max(
      vpOffsetLeft + VIEWPORT_MARGIN_PX,
      vpOffsetLeft + vpWidth - menuWidth - VIEWPORT_MARGIN_PX,
    );
    const left = Math.max(vpOffsetLeft + VIEWPORT_MARGIN_PX, Math.min(rawLeft, maxLeft));

    setCoords({ top, left });
  }, [open]);

  useEffect(() => {
    if (!open) return;

    const handleClickOutside = (event: PointerEvent) => {
      const target = event.target as Node;
      // Check both trigger and portaled menu refs so touch taps on the menu item fire before closing.
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) {
        return;
      }
      setOpen(false);
    };
    const handleClose = () => setOpen(false);
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
      }
    };

    document.addEventListener('pointerdown', handleClickOutside);
    // Capture-phase scroll listener catches inner `overflow-x-auto` table scrolls.
    window.addEventListener('scroll', handleClose, true);
    window.addEventListener('resize', handleClose);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('pointerdown', handleClickOutside);
      window.removeEventListener('scroll', handleClose, true);
      window.removeEventListener('resize', handleClose);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  const handleToggle = () => {
    setCoords(null);
    setOpen((prev) => !prev);
  };

  return (
    <div className="relative inline-block">
      <button
        ref={triggerRef}
        type="button"
        aria-label={ariaLabel}
        aria-expanded={open}
        disabled={disabled}
        onClick={handleToggle}
        className="inline-flex items-center justify-center rounded-lg border border-slate-300 bg-white h-9 w-9 text-slate-600 hover:bg-slate-100 disabled:opacity-50"
      >
        <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
      </button>
      {open &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            style={{
              position: 'fixed',
              top: coords ? `${coords.top}px` : '-9999px',
              left: coords ? `${coords.left}px` : '-9999px',
              visibility: coords ? 'visible' : 'hidden',
            }}
            className="z-[60] min-w-[148px] rounded-xl border border-slate-200 bg-white py-1 shadow-lg"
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
          </div>,
          document.body,
        )}
    </div>
  );
}

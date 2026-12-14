import { useId } from 'react'
import { useTheme } from '../lib/useTheme'

/** The two looks of the mark „Übergabe“ (form 3, Messing): the tile with its fine border, the
 * open drawer in a gradient, and the two arrows, in and out, cut free in the tile's colour. */
// eslint-disable-next-line react-refresh/only-export-components
export const LOGO_COLORS = {
  light: { tile: '#ffffff', border: '#736d12', borderOpacity: 0.35, from: '#d4cd7a', mid: '#8f8818', to: '#4a4609', arrows: '#5f5a0d' },
  dark: { tile: '#14130a', border: '#d6cd5c', borderOpacity: 0.45, from: '#f1ecb8', mid: '#d6cd5c', to: '#9a9230', arrows: '#e6df8f' },
} as const

const ARROWS = 'M23 11v21M17 26l6 6 6-6M41 33V12M35 18l6-6 6 6'

/** An open drawer with an arrow in and an arrow out: the mark of nextrans, in the look of the app (light or dark).
 * From 24 px the whole mark; the handle only where it is large enough to see (not in the sidebar's 28 px). */
export function LogoMark({ size = 32, title }: { size?: number; title?: string }) {
  const theme = useTheme()
  const look = LOGO_COLORS[theme]
  const gradient = 'tr-drawer-' + useId().replace(/:/g, '')
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" role={title ? 'img' : undefined} aria-label={title} aria-hidden={title ? undefined : true} data-testid="logo-mark" data-look={theme}>
      <defs>
        <linearGradient id={gradient} x1="10" y1="10" x2="54" y2="54" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor={look.from} />
          <stop offset="0.5" stopColor={look.mid} />
          <stop offset="1" stopColor={look.to} />
        </linearGradient>
      </defs>
      <rect x="2" y="2" width="60" height="60" rx="16" fill={look.tile} />
      <rect x="2.75" y="2.75" width="58.5" height="58.5" rx="15.3" fill="none" stroke={look.border} strokeOpacity={look.borderOpacity} strokeWidth="1.5" />
      <path d="M14 31h36M14 31l-4 8M50 31l4 8" fill="none" stroke={`url(#${gradient})`} strokeWidth="3.2" strokeLinecap="round" strokeOpacity="0.6" />
      <rect x="10" y="39" width="44" height="14" rx="4" fill="none" stroke={`url(#${gradient})`} strokeWidth="4.2" />
      {size > 28 && <path d="M27 46h10" stroke={`url(#${gradient})`} strokeWidth="3.2" strokeLinecap="round" strokeOpacity="0.6" />}
      <path d={ARROWS} fill="none" stroke={look.tile} strokeWidth="10" strokeLinecap="round" strokeLinejoin="round" />
      <path d={ARROWS} fill="none" stroke={look.arrows} strokeWidth="4.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/** The mark with the name, written as the family writes it: NEX in the text's color, TRANS in the accent as text. */
export function Logo({ size = 32, withWordmark = false }: { size?: number; withWordmark?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2.5">
      <LogoMark size={size} title={withWordmark ? undefined : 'nextrans'} />
      {withWordmark && <Wordmark />}
    </span>
  )
}

export function Wordmark({ className = 'text-base' }: { className?: string }) {
  return (
    <span className={className + ' font-extrabold tracking-[-0.01em] text-mist-100'} data-testid="wordmark" aria-label="nextrans">
      <span aria-hidden>NEX</span>
      <span aria-hidden className="nn-wordmark-accent">
        TRANS
      </span>
    </span>
  )
}

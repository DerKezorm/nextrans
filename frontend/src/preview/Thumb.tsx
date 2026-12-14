/**
 * The small picture of a picture file on a tile and in the strip of the viewer (TRANS-5 AC-6, EC-2). The browser
 * asks for it only when it scrolls into view (`loading="lazy"`), so 2,000 photos are not 2,000 requests at once
 * (EC-8); the server makes one after another. Not a picture after all, broken, or the server busy: the badge with the
 * file's ending, after one more try.
 */
import { useEffect, useState, type ReactNode } from 'react'

import type { EntryRow } from '../drawers/api'
import { mayHaveThumb, thumbUrl } from './api'

const RETRY_MS = 4000

export function Thumb({ entry, fallback, className = '' }: { entry: EntryRow; fallback: ReactNode; className?: string }) {
  const [tries, setTries] = useState(0)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (tries !== 1) return
    const timer = window.setTimeout(() => setTries(2), RETRY_MS)
    return () => window.clearTimeout(timer)
  }, [tries])
  if (!mayHaveThumb(entry.name) || failed) return <>{fallback}</>
  if (tries === 1) return <>{fallback}</>
  return (
    <img
      src={tries === 0 ? thumbUrl(entry) : `${thumbUrl(entry)}&again=1`}
      alt=""
      loading="lazy"
      decoding="async"
      draggable={false}
      className={'object-cover ' + className}
      onError={() => (tries === 0 ? setTries(1) : setFailed(true))}
      data-testid="entry-thumb"
    />
  )
}

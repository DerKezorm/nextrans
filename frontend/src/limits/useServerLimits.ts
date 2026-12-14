import { useEffect, useState } from 'react'

import { limitsApi, type ServerLimits } from './api'

/** The server's limits as the page shows them; `null` while loading. */
export function useServerLimits() {
  const [found, setFound] = useState<ServerLimits | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    limitsApi
      .get()
      .then((answer) => live && setFound(answer))
      .catch(() => live && setFailed(true))
    return () => {
      live = false
    }
  }, [])
  return { found, setFound, failed }
}

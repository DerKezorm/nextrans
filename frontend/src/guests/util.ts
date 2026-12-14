/** What the parts of TRANS-10 and TRANS-11 share: sentences of errors, the moment a drawer runs out, the language. */
import { useEffect } from 'react'

import { ApiError } from '../api/client'
import { clock, shortDay } from '../drawers/time'
import { browserLanguage, changeLanguage } from '../i18n'
import { errorText } from '../lib/errors'

export function problemOf(error: unknown): string {
  return error instanceof ApiError ? errorText(error.code, error.values) : errorText('internal_error')
}

/** "Fr, 11.12., 20:30" in the page's clock. */
export function untilText(expiresAt: string, language: string): string {
  const moment = new Date(expiresAt)
  return `${shortDay(moment, language)}, ${clock(moment, language)}`
}

/** A guest page speaks the browser's language (TRANS-10 AC-10), not one an account chose on this browser before. */
export function useBrowserLanguage(): void {
  useEffect(() => {
    void changeLanguage(browserLanguage(), false)
  }, [])
}


export const GB = 1024 ** 3

/** "1,5" or "1.5" in GB as bytes, or null for anything but a number above 0. */
export function gigabytes(text: string): number | null {
  const value = text.trim().replace(',', '.')
  if (!/^\d+(\.\d+)?$/.test(value)) return null
  const amount = Math.round(Number(value) * GB)
  return amount > 0 && amount <= 1024 * 1024 * GB ? amount : null
}

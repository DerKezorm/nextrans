/**
 * The frame of every guest page (drawings G-Abholen, G-Passwort, G-Einwerfen, H-Gast): the word mark NEX/TRANS above
 * a card of 640 px on the page's ground, on a phone the whole width. No sidebar, no account, no way into the app
 * (TRANS-10 AC-7). The page speaks the browser's language (AC-10), not one an account chose on this browser before.
 */
import type { ReactNode } from 'react'

import { Logo } from '../components/Logo'
import { usePhone } from '../lib/phone'
import { useBrowserLanguage } from './util'

export function GuestShell({ children, testId }: { children: ReactNode; testId: string }) {
  const phone = usePhone()
  useBrowserLanguage()
  return (
    <div className="min-h-dvh overflow-x-hidden bg-ink-950 text-mist-100" data-testid={testId}>
      <div className={'mx-auto flex w-full flex-col items-center ' + (phone ? 'gap-3 px-4 pt-3 pb-8' : 'max-w-[672px] gap-5 px-4 pt-12 pb-12')}>
        <div className="flex h-11 items-center justify-center" data-testid="guest-logo">
          <Logo size={phone ? 24 : 28} withWordmark />
        </div>
        <main className={phone ? 'flex w-full min-w-0 flex-col gap-3.5' : 'flex w-full min-w-0 flex-col gap-4 rounded-[16px] border border-ink-700 bg-ink-900 p-7'}>{children}</main>
      </div>
    </div>
  )
}

/** A page that says one thing only: no name, no content, no way on (TRANS-10 EC-2, EC-5). */
export function GuestNotice({ title, text, testId }: { title?: string; text: string; testId: string }) {
  return (
    <GuestShell testId={testId}>
      {title && <h1 className="m-0 text-[22px] font-bold break-words">{title}</h1>}
      <p className="m-0 text-[15px] leading-6 text-mist-300" data-testid={`${testId}-text`}>
        {text}
      </p>
    </GuestShell>
  )
}

/**
 * The page with a stand-in server, for the tests of the drawers (`trans2.test.tsx` to `trans4.test.tsx`): the whole
 * app as the browser gets it, with the drawers docked on, at a given address. Only for tests.
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'

import App from '../App'
import { accountChanged } from '../state/account'
import { AuthProvider } from '../state/auth'
import i18n from '../i18n'
import { FakeServer } from './fakeServer'
import './register'
import '../expiry/register'
import '../limits/register'
import '../sharing/register'
import '../news/register'
import '../preview/register'
import '../pickups/register'
import '../recent/register'

// eslint-disable-next-line react-refresh/only-export-components -- a file of tests, never refreshed
function Where() {
  const location = useLocation()
  return <output data-testid="where">{location.pathname + location.search}</output>
}

export type Page = {
  server: FakeServer
  box: HTMLDivElement
  open: (at: string) => Promise<void>
  close: () => void
  $: (testId: string) => HTMLElement | null
  $$: (testId: string) => HTMLElement[]
  where: () => string
  settle: () => Promise<void>
  click: (element: Element | null) => Promise<void>
  type: (element: Element | null, value: string) => Promise<void>
}

export async function settle(): Promise<void> {
  for (let i = 0; i < 30; i++) await act(async () => await Promise.resolve())
}

/** A narrow window (a phone) or a wide one, as `matchMedia` answers it. */
export function windowWidth(phone: boolean): void {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: (query: string) => ({
      matches: query.includes('max-width') ? phone : false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      onchange: null,
      dispatchEvent: () => false,
    }),
  })
}

export async function makePage(): Promise<Page> {
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  const server = new FakeServer()
  vi.stubGlobal('fetch', vi.fn(server.fetch))
  accountChanged()
  const box = document.createElement('div')
  document.body.append(box)
  let root: Root | null = null
  await i18n.changeLanguage('de')
  const $ = (testId: string) => document.querySelector<HTMLElement>(`[data-testid="${testId}"]`)
  const $$ = (testId: string) => [...document.querySelectorAll<HTMLElement>(`[data-testid="${testId}"]`)]
  return {
    server,
    box,
    $,
    $$,
    settle,
    where: () => $('where')?.textContent ?? '',
    open: async (at: string) => {
      root = createRoot(box)
      await act(async () =>
        root!.render(
          <MemoryRouter initialEntries={[at]}>
            <AuthProvider>
              <App />
              <Where />
            </AuthProvider>
          </MemoryRouter>,
        ),
      )
      await settle()
    },
    close: () => {
      if (root) act(() => root!.unmount())
      box.remove()
      accountChanged()
      vi.unstubAllGlobals()
    },
    click: async (element: Element | null) => {
      if (!element) throw new Error('nothing to click')
      await act(async () => (element as HTMLElement).click())
      await settle()
    },
    type: async (element: Element | null, value: string) => {
      if (!element) throw new Error('nothing to type into')
      const input = element as HTMLInputElement
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      await act(async () => {
        setter.call(input, value)
        input.dispatchEvent(new Event('input', { bubbles: true }))
      })
      await settle()
    },
  }
}

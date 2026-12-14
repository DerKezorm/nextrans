// @vitest-environment jsdom
/**
 * The menu of a drawer in the sidebar, as nexnotes has it for its folders: "…" on the row, a right click, the menu key
 * and Shift+F10 open it. It holds what the "…" in the drawer's head holds, with the same rights (TRANS-2 EC-3, EC-7;
 * TRANS-6 AC-6; TRANS-7 AC-6), plus "Teilen …" for the owner (the head has a button for it). An action on a drawer
 * other than the open one leaves the page where it is.
 */
import { act } from 'react'

import { ANNA, ME, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'

let page: Page

beforeEach(async () => {
  windowWidth(false)
  page = await makePage()
})

afterEach(() => page.close())

const OWN = ['Ablauf …', 'Teilen …', 'Umbenennen …', 'Symbol und Farbe …', 'Schublade löschen …']

const row = (name: string): HTMLElement => {
  const found = page.$$('sidebar-drawer-row').find((each) => each.querySelector('[data-testid="sidebar-drawer-name"]')?.textContent === name)
  if (!found) throw new Error(`no row ${name}`)
  return found
}
const link = (name: string) => row(name).querySelector<HTMLElement>('[data-testid="sidebar-drawer"]')!
const more = (name: string) => row(name).querySelector<HTMLElement>('[data-testid="sidebar-drawer-more"]')!
const entries = (testId: string) => [...(page.$(testId)?.querySelectorAll('[role="menuitem"]') ?? [])].map((item) => item.textContent)
const entry = (label: string) => [...page.$('sidebar-drawer-menu')!.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((item) => item.textContent === label)!
const button = (testId: string, text: string) => [...page.$(testId)!.querySelectorAll('button')].find((each) => each.textContent === text)!

async function menuOf(name: string): Promise<void> {
  await page.click(more(name))
}

async function press(element: HTMLElement, key: string, shiftKey = false): Promise<boolean> {
  let kept = true
  await act(async () => {
    kept = element.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey, bubbles: true, cancelable: true }))
  })
  await page.settle()
  return kept
}

function shared(level: 'read' | 'edit', name = 'Urlaub Kroatien'): FakeDrawer {
  return page.server.addDrawer({ name, level, owner: ANNA, days: 5 })
}

describe('the menu of a drawer in the sidebar', () => {
  it('"…" stands on every row, named after the drawer, and is shown on pointing, focus and touch screens', async () => {
    page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    shared('read')
    await page.open('/')
    for (const name of ['Steuer 2026', 'Urlaub Kroatien']) {
      expect(more(name).getAttribute('aria-label')).toBe(`Aktionen für „${name}“`)
      expect(more(name).getAttribute('aria-haspopup')).toBe('menu')
      expect(more(name).className).toContain('group-hover:flex')
      expect(more(name).className).toContain('group-focus-within:flex')
      expect(more(name).className).toContain('pointer-coarse:flex')
      expect(link(name).getAttribute('aria-keyshortcuts')).toBe('Shift+F10')
    }
  })

  it('TRANS-2 AC-4, AC-5; TRANS-6 AC-2: an own drawer has what its head has, and "Teilen …"', async () => {
    const drawer = page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    await page.open(`/d/${drawer.id}`)
    expect(row('Steuer 2026').className).toContain('nn-chosen')
    await menuOf('Steuer 2026')
    expect(entries('sidebar-drawer-menu')).toEqual(OWN)
    expect(page.$('sidebar-drawer-menu')!.getAttribute('aria-label')).toBe('Aktionen für „Steuer 2026“')
    expect(entry('Schublade löschen …').className).toContain('text-bad-500')
    await page.click(more('Steuer 2026'))
    expect(page.$('sidebar-drawer-menu')).toBeNull()
    // The head: the same entries, "Teilen" is its own button there.
    await page.click(page.$('drawer-more'))
    expect(entries('drawer-menu')).toEqual(OWN.filter((label) => label !== 'Teilen …'))
    expect(page.$('drawer-share')).not.toBeNull()
  })

  for (const level of ['read', 'edit'] as const) {
    it(`TRANS-2 EC-3, EC-7; TRANS-6 AC-6; TRANS-7 AC-6: shared as "${level}", only "Verlassen …", as in its head`, async () => {
      const drawer = shared(level)
      await page.open(`/d/${drawer.id}`)
      await menuOf('Urlaub Kroatien')
      expect(entries('sidebar-drawer-menu')).toEqual(['Verlassen …'])
      await page.click(more('Urlaub Kroatien'))
      await page.click(page.$('drawer-more'))
      expect(entries('drawer-menu')).toEqual(['Verlassen …'])
    })
  }

  it('a right click on the row opens the same menu, beside the row, and not the browser\'s', async () => {
    page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    shared('edit')
    await page.open('/')
    let kept = true
    await act(async () => {
      kept = link('Steuer 2026').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 40, clientY: 200 }))
    })
    await page.settle()
    expect(kept).toBe(false)
    expect(entries('sidebar-drawer-menu')).toEqual(OWN)
    expect(more('Steuer 2026').getAttribute('aria-expanded')).toBe('true')
    // Escape closes it and gives the focus back to the row.
    await press(document.activeElement as HTMLElement, 'Escape')
    expect(page.$('sidebar-drawer-menu')).toBeNull()
    expect(document.activeElement).toBe(link('Steuer 2026'))
    await act(async () => {
      link('Urlaub Kroatien').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))
    })
    await page.settle()
    expect(entries('sidebar-drawer-menu')).toEqual(['Verlassen …'])
  })

  it('Shift+F10 and the menu key on the focused row open it, the first entry focused; F10 alone does not', async () => {
    page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    await page.open('/')
    const at = link('Steuer 2026')
    act(() => at.focus())
    expect(await press(at, 'F10')).toBe(true)
    expect(page.$('sidebar-drawer-menu')).toBeNull()
    expect(await press(at, 'F10', true)).toBe(false)
    expect(entries('sidebar-drawer-menu')).toEqual(OWN)
    expect(document.activeElement).toBe(entry('Ablauf …'))
    await press(document.activeElement as HTMLElement, 'ArrowDown')
    expect(document.activeElement).toBe(entry('Teilen …'))
    await press(document.activeElement as HTMLElement, 'Escape')
    expect(page.$('sidebar-drawer-menu')).toBeNull()
    expect(await press(at, 'ContextMenu')).toBe(false)
    expect(entries('sidebar-drawer-menu')).toEqual(OWN)
  })
})

describe('an action from the sidebar on another drawer than the open one', () => {
  async function onOther(): Promise<{ open: FakeDrawer; other: FakeDrawer }> {
    const open = page.server.addDrawer({ name: 'Offen', days: 3 })
    const other = page.server.addDrawer({ name: 'Steuer 2026', days: 6 })
    await page.open(`/d/${open.id}`)
    return { open, other }
  }

  it('TRANS-2 AC-4: renaming it keeps the page, the sidebar shows the new name', async () => {
    const { open, other } = await onOther()
    await menuOf('Steuer 2026')
    await page.click(entry('Umbenennen …'))
    expect((page.$('rename-drawer-name') as HTMLInputElement).value).toBe('Steuer 2026')
    await page.type(page.$('rename-drawer-name'), 'Steuer 2027')
    await page.click(page.$('rename-drawer-save'))
    expect(page.server.calls.find((call) => call.method === 'PATCH')).toMatchObject({ path: `/api/drawers/${other.id}`, body: { name: 'Steuer 2027' } })
    expect(page.where()).toBe(`/d/${open.id}`)
    expect(page.$('drawer-name')!.textContent).toBe('Offen')
    expect(page.$$('sidebar-drawer-name').map((name) => name.textContent)).toContain('Steuer 2027')
  })

  it('TRANS-2 AC-4, AC-7: symbol and colour change it, not the open one', async () => {
    const { open, other } = await onOther()
    await menuOf('Steuer 2026')
    await page.click(entry('Symbol und Farbe …'))
    await page.click(page.$('drawer-style')!.querySelector('[data-color="berry"]'))
    await page.click(button('drawer-style', 'Speichern'))
    expect(page.server.calls.find((call) => call.method === 'PATCH')).toMatchObject({ path: `/api/drawers/${other.id}`, body: { icon: '', color: 'berry' } })
    expect(page.where()).toBe(`/d/${open.id}`)
  })

  it('TRANS-6 AC-2: "Verlängern …" opens its dialog over the open page and extends it', async () => {
    const { open, other } = await onOther()
    await menuOf('Steuer 2026')
    await page.click(entry('Ablauf …'))
    expect(page.$('extend')!.textContent).toContain('Ablauf von „Steuer 2026“')
    await page.click(page.$('extend-confirm'))
    expect(page.server.calls.filter((call) => call.method === 'POST' && call.path.endsWith('/expiry')).map((call) => call.path)).toEqual([`/api/drawers/${other.id}/expiry`])
    expect(page.$('extend')).toBeNull()
    expect(page.where()).toBe(`/d/${open.id}`)
    expect(page.$('drawer-name')!.textContent).toBe('Offen')
  })

  it('TRANS-7 AC-1: "Teilen …" opens the module\'s dialog for it over the open page', async () => {
    const { open } = await onOther()
    await menuOf('Steuer 2026')
    await page.click(entry('Teilen …'))
    expect(page.$('share-dialog')!.textContent).toContain('„Steuer 2026“ teilen')
    expect(page.$('share-mail-new-host')).not.toBeNull()
    await page.click(page.$('share-done'))
    expect(page.$('share-dialog')).toBeNull()
    expect(page.where()).toBe(`/d/${open.id}`)
  })

  it('TRANS-2 AC-5: deleting it keeps the page; deleting the open one goes to the start', async () => {
    const { open, other } = await onOther()
    await menuOf('Steuer 2026')
    await page.click(entry('Schublade löschen …'))
    expect(page.$('delete-drawer')!.textContent).toContain('„Steuer 2026“ löschen?')
    await page.click(button('delete-drawer', 'Endgültig löschen'))
    expect(page.server.count('DELETE', `/api/drawers/${other.id}`)).toBe(1)
    expect(page.where()).toBe(`/d/${open.id}`)
    expect(page.$$('sidebar-drawer-name').map((name) => name.textContent)).toEqual(['Offen'])
    await menuOf('Offen')
    await page.click(entry('Schublade löschen …'))
    await page.click(button('delete-drawer', 'Endgültig löschen'))
    expect(page.where()).toBe('/')
  })

  it('TRANS-7 AC-6: leaving a shared one keeps the page; leaving the open one goes to the start', async () => {
    const open = page.server.addDrawer({ name: 'Offen', days: 3 })
    const left = shared('edit')
    const second = shared('read', 'Hochzeit Ida')
    await page.open(`/d/${open.id}`)
    await menuOf('Urlaub Kroatien')
    await page.click(entry('Verlassen …'))
    expect(page.$('leave-dialog')!.textContent).toContain('„Urlaub Kroatien“ verlassen?')
    await page.click(button('leave-dialog', 'Verlassen'))
    expect(page.server.calls.filter((call) => call.method === 'DELETE').map((call) => call.path)).toEqual([`/api/sharing/drawer/${left.id}/people/${ME.id}`])
    expect(page.where()).toBe(`/d/${open.id}`)
    expect(page.$$('sidebar-drawer-name').map((name) => name.textContent)).not.toContain('Urlaub Kroatien')
    await page.click(link('Hochzeit Ida'))
    expect(page.where()).toBe(`/d/${second.id}`)
    await menuOf('Hochzeit Ida')
    await page.click(entry('Verlassen …'))
    await page.click(button('leave-dialog', 'Verlassen'))
    expect(page.where()).toBe('/')
  })
})

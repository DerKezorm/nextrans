// @vitest-environment jsdom
/**
 * TRANS-7, sharing a drawer with accounts as the page shows it: "Teilen" in the head and the module's dialog with the
 * app's tick "Neuen Personen eine Mail schicken" (AC-1, AC-2, AC-3, EC-7, EC-8), who has access in the head (AC-8,
 * AC-9), "Lesen" (AC-7), "Verlassen …" (AC-6, EC-3), a drawer that goes away while open (EC-1), a server without other
 * accounts (EC-6), names as plain text (EC-10) and the person's own tick (AC-10). The server's side is
 * `backend/tests/test_trans7.py`, the module's contract `nexteilen.test.tsx` and `backend/tests/nexteilen`.
 */
import { act } from 'react'

import { ANNA, BEN, ME, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'

let page: Page

beforeEach(async () => {
  windowWidth(false)
  page = await makePage()
})

afterEach(() => page.close())

const input = (testId: string) => page.$(testId)!.querySelector('input') ?? (page.$(testId) as HTMLInputElement)
const puts = () => page.server.calls.filter((call) => call.method === 'PUT' && call.path.startsWith('/api/sharing/drawer/'))
const tile = (name: string) => page.$$('share-person').find((button) => button.textContent?.includes(name)) ?? null

function shared(level: 'read' | 'edit', partial: Partial<FakeDrawer> = {}): FakeDrawer {
  return page.server.addDrawer({ name: 'Urlaub Kroatien', level, owner: ANNA, ...partial })
}

async function openDialog(drawer: FakeDrawer): Promise<void> {
  await page.open(`/d/${drawer.id}`)
  await page.click(page.$('drawer-share'))
}

describe('Teilen', () => {
  it('AC-1, EC-7: the owner opens the module\'s dialog in one piece, the tick under "Hat Zugriff", no link for guests yet', async () => {
    const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien' })
    await openDialog(drawer)
    const dialog = page.$('share-dialog')!
    expect(dialog.textContent).toContain('„Urlaub Kroatien“ teilen')
    expect(dialog.textContent).toContain('Personen suchen')
    expect((page.$('share-search') as HTMLInputElement).placeholder).toBe('Name oder Adresse')
    expect(page.$$('share-person').map((button) => button.querySelector('[data-part="name"]')?.textContent)).toEqual(['Anna', 'Ben'])
    expect(page.$('share-level')!.textContent).toContain('Lesen')
    expect(page.$('share-level')!.textContent).toContain('Bearbeiten')
    expect(page.$('share-owner')!.textContent).toContain('Eigentümer')
    // The order of AC-1: "Hat Zugriff", then the tick (on from the start), then the sentence about new accounts.
    const tick = page.$('share-mail-new-host')!
    expect(tick.textContent).toContain('Neuen Personen eine Mail schicken')
    expect(input('share-mail-new').checked).toBe(true)
    const order = [page.$('share-access')!, tick, page.$('share-invite')!]
    expect(order.every((element, index) => index === 0 || order[index - 1].compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
    expect(page.$('share-guest')).toBeNull()
    await page.click(page.$('share-done'))
    expect(page.$('share-dialog')).toBeNull()
  })

  it('AC-2, AC-3: a tap shares with the level chosen above, "Hat Zugriff" changes it; the tick off sends no mail', async () => {
    const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien' })
    await openDialog(drawer)
    await page.click(tile('Anna'))
    await page.click(page.$('share-level-edit'))
    await page.click(input('share-mail-new'))
    expect(input('share-mail-new').checked).toBe(false)
    await page.click(tile('Ben'))
    expect(puts().map((call) => [call.path, call.body, call.headers['x-nextrans-share-mail'] ?? 'mail'])).toEqual([
      [`/api/sharing/drawer/${drawer.id}/people/${ANNA.id}`, { level: 'read' }, 'mail'],
      [`/api/sharing/drawer/${drawer.id}/people/${BEN.id}`, { level: 'edit' }, 'off'],
    ])
    expect(drawer.shares.map((share) => [share.person.name, share.level])).toEqual([['Anna', 'read'], ['Ben', 'edit']])
    // A person tapped again shows as having access; the level is changed in the row.
    expect(tile('Anna')!.hasAttribute('disabled')).toBe(true)
    const annaRow = page.$$('share-row').find((row) => row.textContent?.includes('Anna'))!
    const select = annaRow.querySelector('select')!
    await act(async () => {
      select.value = 'edit'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await page.settle()
    expect(drawer.shares[0].level).toBe('edit')
    // Opened again, the tick is on again.
    await page.click(page.$('share-done'))
    await page.click(page.$('drawer-share'))
    expect(input('share-mail-new').checked).toBe(true)
  })

  it('EC-8: a double tap on a person makes one share', async () => {
    const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien' })
    await openDialog(drawer)
    const anna = tile('Anna')!
    await act(async () => {
      anna.click()
      anna.click()
    })
    await page.settle()
    expect(puts()).toHaveLength(1)
    expect(drawer.shares).toHaveLength(1)
  })

  it('EC-6: alone on the server the dialog says so, the link to the accounts only for the operator', async () => {
    page.server.accounts = []
    const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien' })
    await openDialog(drawer)
    expect(page.$('share-alone')!.textContent).toBe('Auf diesem Server gibt es noch keine anderen Konten.')
    expect(page.$('share-invite')!.textContent).toContain('Neue Personen lädt der Betreiber')
    expect(page.$('share-invite-link')).toBeNull()
  })
})

describe('Kopf der Schublade', () => {
  it('AC-8: the owner sees who has access with which level; on a phone "mit Anna", and the button "Teilen" there too', async () => {
    const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien', shares: [{ person: ANNA, level: 'edit' }, { person: BEN, level: 'read' }] })
    await page.open(`/d/${drawer.id}`)
    const parts = page.$$('drawer-access-person').map((part) => part.textContent ?? '')
    expect(parts).toHaveLength(2)
    expect(parts[0]).toContain('Anna kann bearbeiten')
    expect(parts[1]).toContain('Ben kann lesen')
    expect(page.$('drawer-share')!.textContent).toBe('Teilen')
    page.close()

    windowWidth(true)
    page = await makePage()
    const one = page.server.addDrawer({ name: 'Eins', shares: [{ person: ANNA, level: 'edit' }] })
    const two = page.server.addDrawer({ name: 'Zwei', shares: [{ person: ANNA, level: 'edit' }, { person: BEN, level: 'read' }] })
    const three = page.server.addDrawer({ name: 'Drei', shares: [{ person: ANNA, level: 'edit' }, { person: BEN, level: 'read' }, { person: { ...ME, id: 9, name: 'Cem' }, level: 'read' }] })
    const texts: string[] = []
    for (const drawer of [one, two, three]) {
      await page.open(`/d/${drawer.id}`)
      texts.push(page.$('drawer-access')!.textContent ?? '')
      expect(page.$('drawer-share')!.getAttribute('aria-label')).toBe('Teilen')
      page.close()
      page = await makePage()
      page.server.drawers = [one, two, three]
    }
    expect(texts).toEqual(['mit Anna', 'mit Anna und Ben', 'mit 3 Personen'])
  })

  it('AC-4, AC-9: an editor sees the owner and its own level, nobody else, and has no "Teilen"', async () => {
    const drawer = shared('edit')
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-owner')!.textContent).toContain('Von Anna · du kannst bearbeiten')
    expect(page.$('drawer-share')).toBeNull()
    expect(page.$('drawer-access')).toBeNull()
    expect(page.$('read-hint')).toBeNull()
    expect(page.server.calls.some((call) => call.path.startsWith('/api/sharing/drawer/'))).toBe(false)
  })

  it('AC-7: "Lesen" says what it may once, under the head, and puts nothing in', async () => {
    const drawer = shared('read')
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-owner')!.textContent).toContain('Von Anna · du kannst lesen')
    expect(page.$$('read-hint').length).toBe(1)
    expect(page.$('read-hint')!.textContent).toBe(
      'Mit „Lesen“ siehst und lädst du alles, legst aber nichts ab und löschst nichts. Unter „…“: Schublade verlassen.',
    )
    expect(page.$('drawer-share')).toBeNull()
    expect(page.$('put-button')).toBeNull()
  })

  it('EC-10: names with markup and emoji stay plain text in the head, the sidebar and the dialog', async () => {
    const odd = '<img src=x onerror=alert(1)> 🎉'
    page.server.accounts = [{ ...ANNA, name: odd }]
    const drawer = page.server.addDrawer({ name: odd, shares: [{ person: { ...ANNA, name: odd }, level: 'read' }] })
    shared('read', { name: odd, owner: { ...BEN, name: odd } })
    await openDialog(drawer)
    expect(page.$('drawer-name')!.textContent).toBe(odd)
    expect(page.$('drawer-access')!.textContent).toContain(`${odd} kann lesen`)
    expect(page.$('share-dialog')!.textContent).toContain(`„${odd}“ teilen`)
    expect(page.$$('sidebar-drawer-name').map((name) => name.textContent)).toEqual([odd, odd])
    expect(document.querySelector('img[src="x"]')).toBeNull()
  })
})

describe('Verlassen', () => {
  for (const level of ['read', 'edit'] as const) {
    it(`AC-6, EC-3: as "${level}", "Verlassen …" under "…" asks with the module's words, then the drawer is gone here`, async () => {
      const drawer = shared(level)
      const own = page.server.addDrawer({ name: 'Meine' })
      await page.open(`/d/${drawer.id}`)
      await page.click(page.$('drawer-more'))
      const item = [...page.$('drawer-menu')!.querySelectorAll('[role="menuitem"]')].find((entry) => entry.textContent === 'Verlassen …')!
      await page.click(item)
      expect(page.$('leave-dialog')!.textContent).toContain('„Urlaub Kroatien“ verlassen?')
      expect(page.$('leave-dialog')!.textContent).toContain('Du hast danach keinen Zugriff mehr.')
      const confirm = [...page.$('leave-dialog')!.querySelectorAll('button')].find((button) => button.textContent === 'Verlassen')!
      await page.click(confirm)
      expect(page.server.calls.filter((call) => call.method === 'DELETE').map((call) => call.path)).toEqual([`/api/sharing/drawer/${drawer.id}/people/${ME.id}`])
      expect(page.where()).toBe('/')
      expect(page.$$('sidebar-drawer-name').map((name) => name.textContent)).toEqual([own.name])
      expect(page.$('drawer-lost')).toBeNull()
    })
  }

  it('AC-6: the owner has no "Verlassen" in its own drawer', async () => {
    const drawer = page.server.addDrawer({ name: 'Meine' })
    await page.open(`/d/${drawer.id}`)
    await page.click(page.$('drawer-more'))
    expect(page.$('drawer-menu')!.textContent).not.toContain('Verlassen')
  })

  it('EC-1: the share taken back while the drawer is open: a notice, and back to the start', async () => {
    const drawer = shared('edit')
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-name')!.textContent).toBe('Urlaub Kroatien')
    page.server.drawers = page.server.drawers.filter((row) => row !== drawer)
    await act(async () => document.dispatchEvent(new Event('visibilitychange')))
    await page.settle()
    expect(page.where()).toBe('/')
    expect(page.$('drawer-lost')!.textContent).toContain('Du hast keinen Zugriff mehr auf „Urlaub Kroatien“.')
    expect(page.$$('sidebar-drawer-name')).toHaveLength(0)
    await page.click(page.$('drawer-lost-close'))
    expect(page.$('drawer-lost')).toBeNull()
  })
})

describe('Hinweise', () => {
  it('AC-10: the fifth tick is the module\'s, with its words, on from the start and off for the account', async () => {
    await page.open('/settings/notices')
    const row = page.$('notices-card')!
    expect(row.textContent).toContain('Wenn jemand etwas mit dir teilt')
    expect(row.textContent).toContain('Eine Mail mit dem Namen, deinem Recht und einem Knopf dorthin.')
    expect(input('notice-shared').checked).toBe(true)
    await page.click(input('notice-shared'))
    expect(page.server.calls.find((call) => call.method === 'PUT' && call.path === '/api/me/notices')!.body).toEqual({ shared: false })
    expect(page.server.notices.shared).toBe(false)
  })
})

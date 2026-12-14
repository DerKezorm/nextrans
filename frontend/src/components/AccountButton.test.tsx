/**
 * The account pages' buttons take kind, symbol and size from the module's table (`BUTTONS`): a small one there
 * ("Erneut senden" of an unconfirmed address, "Abmelden" of a session) is small on the page too, as in nexnotes.
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

import '../i18n'
import { BUTTONS, type ButtonName } from '../vendor/nexkonten/konten'
import { AccountButton } from './AccountButton'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let box: HTMLDivElement
let root: Root

beforeEach(() => {
  box = document.createElement('div')
  document.body.append(box)
  root = createRoot(box)
})

afterEach(() => {
  act(() => root.unmount())
  box.remove()
})

function shown(name: ButtonName): HTMLButtonElement {
  act(() => root.render(<AccountButton name={name} />))
  return box.querySelector('button')!
}

const small = (Object.keys(BUTTONS) as ButtonName[]).filter((name) => (BUTTONS[name] as { size?: string }).size === 'sm')

describe('a button of the account pages', () => {
  it('has small buttons in the table to check', () => {
    expect(small).toEqual(expect.arrayContaining(['account.emailResend', 'account.sessionSignOut']))
  })

  it.each(small)('%s is small as the table says', (name) => {
    expect(shown(name).dataset.size).toBe('sm')
  })

  it('keeps the middle size where the table names none', () => {
    const middle = (Object.keys(BUTTONS) as ButtonName[]).find((name) => !(BUTTONS[name] as { size?: string }).size)!
    expect(shown(middle).dataset.size).toBe('md')
  })
})

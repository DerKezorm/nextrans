/**
 * The dialogs of a drawer (TRANS-2): "Neue Schublade" (drawing S-Neu, AC-1, AC-6, AC-7), its name, its symbol and
 * colour (owner only, AC-4, AC-7), and "Schublade löschen" (drawing S-Loeschen, AC-5). Also the name dialog the
 * contents use ("Neuer Ordner", "Umbenennen").
 *
 * Every dialog sends once: a second click while the first is under way does nothing, and "Anlegen" carries a key, so
 * a form sent twice still makes one drawer (EC-12).
 */
import { useState, useSyncExternalStore, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'

import { ApiError } from '../api/client'
import { bytes } from '../lib/format'
import { problemText } from '../lib/errors'
import { useAccountId } from '../state/auth'
import { Button, ConfirmDialog, Dialog, Field, SymbolColorDialog, SymbolMark } from '../vendor/nexui'
import { drawersApi, type Drawer } from './api'
import { DRAWER_SYMBOL, colorChoices, colorOf, recentColorsKey } from './palette'
import { closeNewDrawer, newDrawerOpen, watchNewDrawer } from './newDrawer'
import { forgetDrawer, keepDetail, refreshDrawers, useDrawers } from './store'
import { closeDrawerAction, useAskedDrawer, useShownDrawer } from './drawerActions'
import { DaysPicker, DurationPicker, KindPicker } from './duration'
import { useDays, useDuration, type Kind } from './durationState'
import { clock, dayMonth, longDay } from './time'

// ---- "Neue Schublade": opened from the sidebar and the empty start ----------------------------------------------------

/** Where the dialog lives: over every page of the app (`SHELL_PARTS`), so both ways in open the same one. */
export function NewDrawerHost() {
  const open = useSyncExternalStore(watchNewDrawer, newDrawerOpen)
  return open ? <NewDrawerDialog onClose={closeNewDrawer} /> : null
}

function newKey(): string {
  try {
    return crypto.randomUUID()
  } catch {
    return `${Date.now()}-${Math.random()}`
  }
}

export function NewDrawerDialog({ onClose }: { onClose: () => void }) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const account = useAccountId()
  const { listing } = useDrawers()
  const longest = listing?.limits.longest_days ?? 90
  const lang = i18n.language
  // The moment the dialog opened: the name, the chips and the sentence count from it.
  const [opened] = useState(() => new Date())
  const [name, setName] = useState(() => t('drawers.dialog.defaultName', { date: dayMonth(opened, lang) }))
  const duration = useDuration(longest, opened)
  const { choice, expiry, dayProblem } = duration
  // Ab Werk a drawer that runs out after 7 days; or one that stays, its files 7 days each (TRANS-14 AC-1, AC-2).
  const [kind, setKind] = useState<Kind>('drawer')
  const contentDays = useDays(longest, 7)
  const staying = kind === 'content'
  const blocked = staying ? contentDays.days === null : Boolean(dayProblem) || !expiry
  const [look, setLook] = useState({ symbol: DRAWER_SYMBOL, color: '' })
  const [styling, setStyling] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const [key] = useState(newKey)

  const emptyName = name.trim() === ''

  const create = async (event: FormEvent) => {
    event.preventDefault()
    if (busy || emptyName || blocked) return
    setBusy(true)
    setProblem('')
    try {
      const icon = look.symbol === DRAWER_SYMBOL ? '' : look.symbol
      const when = staying ? { content_days: contentDays.days ?? undefined } : { expires_at: expiry?.toISOString() }
      const made = await drawersApi.create({ name, ...when, color: look.color, icon, key })
      keepDetail(made)
      void refreshDrawers()
      onClose()
      navigate(`/d/${made.id}`)
    } catch (error) {
      setProblem(problemText(error))
      setBusy(false)
    }
  }

  if (styling) {
    return (
      <SymbolColorDialog
        value={look}
        colors={colorChoices(t)}
        none
        recentKey={recentColorsKey(account)}
        name={name.trim() || undefined}
        fallback={DRAWER_SYMBOL}
        onSave={(chosen) => {
          setLook(chosen)
          setStyling(false)
        }}
        onClose={() => setStyling(false)}
        testId="new-drawer-style"
      />
    )
  }

  const sentence = staying
    ? contentDays.days !== null
      ? t('drawers.dialog.contentSentence', { count: contentDays.days })
      : ''
    : expiry && !dayProblem
      ? t(choice === '1' ? 'drawers.dialog.sentenceOneDay' : 'drawers.dialog.sentence', { day: longDay(expiry, lang), time: clock(expiry, lang) })
      : ''
  return (
    <Dialog title={t('drawers.dialog.title')} onClose={onClose} closeLabel={t('common.close')} testId="new-drawer">
      <form className="flex flex-col gap-4" onSubmit={(event) => void create(event)}>
        <div className="flex items-end gap-2">
          <button
            type="button"
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[9px] border border-edge hover:bg-ink-800"
            onClick={() => setStyling(true)}
            aria-label={t('drawers.style.open')}
            title={t('drawers.style.open')}
            data-testid="new-drawer-look"
          >
            <SymbolMark name={look.symbol} color={look.color ? colorOf(look.color) : 'var(--color-accent-400)'} size={20} fallback={DRAWER_SYMBOL} />
          </button>
          <div className="min-w-0 flex-1">
            <Field
              label={t('drawers.dialog.name')}
              value={name}
              maxLength={200}
              onChange={(event) => setName(event.target.value)}
              onFocus={(event) => event.target.select()}
              data-testid="new-drawer-name"
            />
          </div>
        </div>
        <KindPicker kind={kind} onChange={setKind} testId="new-drawer" />
        {staying ? (
          <DaysPicker days={contentDays} label={t('drawers.dialog.contentAfter')} testId="new-drawer" />
        ) : (
          <DurationPicker duration={duration} label={t('drawers.dialog.expiresAfter')} testId="new-drawer" />
        )}
        {sentence && (
          <p className="m-0 text-sm leading-5 text-mist-400" data-testid="new-drawer-sentence">
            {sentence}
          </p>
        )}
        {problem && (
          <p role="alert" className="m-0 text-sm text-bad-500">
            {problem}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button kind="secondary" icon="X" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button type="submit" kind="primary" icon="Plus" busy={busy} disabled={emptyName || blocked} testId="new-drawer-create">
            {t('drawers.dialog.create')}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

// ---- A name: the drawer's (owner), a new folder, an entry renamed -----------------------------------------------------

export function NameDialog({
  title,
  label,
  initial,
  confirm,
  onSave,
  onClose,
  testId,
}: {
  title: string
  label: string
  initial: string
  confirm: string
  /** Stores the name; throws with the server's problem. */
  onSave: (name: string) => Promise<void>
  onClose: () => void
  testId?: string
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (busy || name.trim() === '') return
    if (name.trim() === initial) return onClose()
    setBusy(true)
    setProblem('')
    try {
      await onSave(name)
      onClose()
    } catch (error) {
      setProblem(problemText(error))
      setBusy(false)
    }
  }
  return (
    <Dialog title={title} onClose={onClose} closeLabel={t('common.close')} testId={testId}>
      <form className="flex flex-col gap-4" onSubmit={(event) => void save(event)}>
        <Field
          label={label}
          value={name}
          maxLength={255}
          onChange={(event) => setName(event.target.value)}
          onFocus={(event) => event.target.select()}
          error={problem || undefined}
          data-testid={testId ? `${testId}-name` : undefined}
        />
        <div className="flex flex-wrap justify-end gap-2">
          <Button kind="secondary" icon="X" onClick={onClose}>
            {t('common.cancel')}
          </Button>
          <Button type="submit" kind="primary" icon="Check" busy={busy} disabled={name.trim() === ''} testId={testId ? `${testId}-save` : undefined}>
            {confirm}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

export function RenameDrawerDialog({ drawer, onClose }: { drawer: Drawer; onClose: () => void }) {
  const { t } = useTranslation()
  return (
    <NameDialog
      title={t('drawers.rename.title')}
      label={t('drawers.dialog.name')}
      initial={drawer.name}
      confirm={t('drawers.rename.save')}
      onSave={async (name) => {
        keepDetail(await drawersApi.change(drawer.id, { name }))
        void refreshDrawers()
      }}
      onClose={onClose}
      testId="rename-drawer"
    />
  )
}

export function StyleDrawerDialog({ drawer, onClose }: { drawer: Drawer; onClose: () => void }) {
  const { t } = useTranslation()
  const account = useAccountId()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  return (
    <SymbolColorDialog
      value={{ symbol: drawer.icon || DRAWER_SYMBOL, color: drawer.color }}
      colors={colorChoices(t)}
      none
      recentKey={recentColorsKey(account)}
      name={drawer.name}
      fallback={DRAWER_SYMBOL}
      busy={busy}
      error={problem || undefined}
      onSave={(chosen) => {
        setBusy(true)
        setProblem('')
        drawersApi
          .change(drawer.id, { icon: chosen.symbol === DRAWER_SYMBOL ? '' : chosen.symbol, color: chosen.color })
          .then((changed) => {
            keepDetail(changed)
            void refreshDrawers()
            onClose()
          })
          .catch((error) => {
            setProblem(problemText(error))
            setBusy(false)
          })
      }}
      onClose={onClose}
      testId="drawer-style"
    />
  )
}

export function DeleteDrawerDialog({ drawer, onClose }: { drawer: Drawer; onClose: () => void }) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const shown = useShownDrawer()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const remove = async () => {
    if (busy) return
    setBusy(true)
    try {
      await drawersApi.remove(drawer.id)
    } catch (error) {
      // Deleted already (a second click, another window): gone is what was asked for.
      if (!(error instanceof ApiError && error.status === 404)) {
        setProblem(problemText(error))
        setBusy(false)
        return
      }
    }
    forgetDrawer(drawer.id)
    void refreshDrawers()
    onClose()
    // Back to the start only from the drawer deleted; one deleted from the sidebar leaves the page open as it is.
    if (shown === drawer.id) navigate('/')
  }
  const text =
    drawer.files === 0
      ? t('drawers.remove.textEmpty')
      : t('drawers.remove.text', { count: drawer.files, size: bytes(drawer.bytes, i18n.language) })
  return (
    <ConfirmDialog
      title={t('drawers.remove.title', { name: drawer.name })}
      text={text}
      confirm={{ label: t('drawers.remove.confirm'), kind: 'danger', icon: 'Trash2' }}
      cancel={t('common.cancel')}
      closeLabel={t('common.close')}
      onConfirm={() => void remove()}
      onCancel={onClose}
      busy={busy}
      error={problem || undefined}
      testId="delete-drawer"
    />
  )
}

// ---- Over every page: the dialog asked for from a drawer's menu (head or sidebar) -------------------------------------

export function DrawerActionHost() {
  const asked = useAskedDrawer()
  if (!asked) return null
  const { action, drawer } = asked
  if (action === 'rename') return <RenameDrawerDialog drawer={drawer} onClose={closeDrawerAction} />
  if (action === 'style') return <StyleDrawerDialog drawer={drawer} onClose={closeDrawerAction} />
  return <DeleteDrawerDialog drawer={drawer} onClose={closeDrawerAction} />
}

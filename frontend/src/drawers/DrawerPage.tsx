/**
 * One drawer (`/d/:drawerId`, a folder of it `/d/:drawerId/f/:folderId`): its head and what lies in it. A drawer nobody reaches any more (deleted by its owner,
 * the share taken back) says so instead of showing an error; one that ran out shows the page "abgelaufen" to whoever
 * had it (TRANS-6 AC-7). A day before its moment the band "Läuft morgen ab" stands under the head (TRANS-6 AC-1), and
 * `?extend=1` (the link of the mail) opens "Verlängern" for its owner.
 */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { ExpiredPage } from '../expiry/ExpiredPage'
import { ExpiryBand } from '../expiry/ExpiryBand'
import { closeExtend, openExtend } from '../expiry/extendState'
import { NewBand } from '../news/News'
import { showLost } from '../sharing/state'

import { usePhone } from '../lib/phone'
import { useTitle } from '../lib/title'
import { DropZone, NewFolderDialog, PutBar, PutButton } from '../uploads/PutIn'
import { DrawerHead, type MenuItem } from './DrawerHead'
import { EntryList } from './EntryList'
import { forgetDrawer, useDrawer } from './store'

export function DrawerPage() {
  const { t } = useTranslation()
  const params = useParams()
  const id = Number(params.drawerId)
  const folderId = params.folderId ? Number(params.folderId) : null
  const { detail, gone, failed, expired, lost } = useDrawer(id)
  const phone = usePhone()
  const [naming, setNaming] = useState(false)
  const [search] = useSearchParams()
  const navigate = useNavigate()
  const askedToExtend = search.get('extend') === '1'
  useEffect(() => {
    if (!askedToExtend || !detail) return
    if (detail.level === 'owner') openExtend(detail.id)
    navigate({ search: '' }, { replace: true })
  }, [askedToExtend, detail, navigate])
  // Open here and gone since (TRANS-7 EC-1): a notice, and back to the start.
  useEffect(() => {
    if (lost === undefined) return
    showLost(lost)
    forgetDrawer(id)
    navigate('/', { replace: true })
  }, [id, lost, navigate])
  // Another drawer, or this one gone: the dialog does not stay behind.
  useEffect(() => () => closeExtend(), [id])
  useTitle(expired ? expired.name : (detail?.name ?? null))
  if (expired) return <ExpiredPage expired={expired} />
  if (gone || !Number.isFinite(id)) {
    return (
      <div className="flex min-h-full flex-col items-center justify-center gap-3 p-8 text-center" data-testid="drawer-gone">
        <p className="m-0 text-base font-semibold text-mist-100">{t('drawer.gone')}</p>
        <Link to="/" className="text-sm text-accent-400 hover:underline">
          {t('drawer.toDrawers')}
        </Link>
      </div>
    )
  }
  if (!detail) {
    return failed ? (
      <p className="m-0 p-8 text-sm text-bad-500" role="alert">
        {t('errors.network')}
      </p>
    ) : null
  }
  // "Lesen" puts nothing in: no button, no drop area, no "Neuer Ordner" (TRANS-3 AC-6).
  const may = detail.level !== 'read'
  const menu: MenuItem[] = may && phone ? [{ key: 'new-folder', label: t('uploads.newFolder.menu'), run: () => setNaming(true), testId: 'drawer-new-folder' }] : []
  const body = (
    <>
      <DrawerHead drawer={detail} put={may && !phone ? <PutButton drawer={detail} folderId={folderId} /> : undefined} menu={menu} />
      <ExpiryBand drawer={detail} />
      <NewBand drawer={detail} />
      <EntryList
        drawer={detail}
        folderId={folderId}
        empty={
          <p className="m-0 text-sm text-mist-400" data-testid="empty-hint">
            {t(phone ? 'entries.emptyHintPhone' : 'entries.emptyHint')}
          </p>
        }
      />
      <div className="flex-1" />
      {may && !phone && detail.entries.length > 0 && (
        <p className="m-0 px-6 pt-2 pb-6 text-center text-xs text-mist-500" data-testid="drop-hint">
          {t('uploads.dragHint')}
        </p>
      )}
      {may && phone && <PutBar drawer={detail} folderId={folderId} />}
    </>
  )
  return (
    <div className="flex min-h-full flex-col" data-testid="drawer-page">
      {may ? (
        <DropZone drawer={detail} folderId={folderId}>
          {body}
        </DropZone>
      ) : (
        body
      )}
      {naming && <NewFolderDialog drawer={detail} folderId={folderId} onClose={() => setNaming(false)} />}
    </div>
  )
}

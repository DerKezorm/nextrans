/**
 * A PDF in the preview (TRANS-5 AC-3): its pages drawn by pdf.js onto canvases, one below the other, each drawn when
 * it comes near the view, so a PDF of 300 pages opens as fast as one of three. A PDF pdf.js cannot read shows the view
 * "nicht darstellbar" (EC-4). Nothing of the PDF runs: no links, no forms, no scripts (EC-7).
 */
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { drawPage, openPdf, type PdfDocument } from './pdf'

const WIDEST = 900

function Page({ doc, number, width }: { doc: PdfDocument; number: number; width: number }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const [near, setNear] = useState(number <= 2)
  useEffect(() => {
    if (near || !box.current || typeof IntersectionObserver === 'undefined') return
    const watcher = new IntersectionObserver((seen) => seen.some((item) => item.isIntersecting) && setNear(true), { rootMargin: '600px 0px' })
    watcher.observe(box.current)
    return () => watcher.disconnect()
  }, [near])
  useEffect(() => {
    if (!near || !canvas.current) return
    void drawPage(doc, number, canvas.current, width).catch(() => undefined)
  }, [near, doc, number, width])
  return (
    <div ref={box} className="flex justify-center" style={{ minHeight: near ? undefined : Math.round(width * 1.41) }}>
      <canvas ref={canvas} className="rounded-[4px] bg-white shadow-lg shadow-black/40" aria-label={`${number}`} data-testid="pdf-page" />
    </div>
  )
}

export default function PdfPages({ url, onBroken }: { url: string; onBroken: () => void }) {
  const { t } = useTranslation()
  const [doc, setDoc] = useState<PdfDocument | null>(null)
  const holder = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(WIDEST)
  useEffect(() => {
    const opened = openPdf(url)
    let alive = true
    opened.doc.then((found) => alive && setDoc(found)).catch(() => alive && onBroken())
    return () => {
      alive = false
      opened.close()
    }
  }, [url, onBroken])
  useEffect(() => {
    const measure = () => setWidth(Math.max(200, Math.min(WIDEST, (holder.current?.clientWidth ?? WIDEST) - 32)))
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [])
  return (
    <div ref={holder} className="nn-scroll h-full w-full overflow-y-auto px-4 py-4" data-testid="preview-pdf">
      {doc ? (
        <div className="flex flex-col gap-4" aria-label={t('preview.pages', { count: doc.numPages })}>
          {Array.from({ length: doc.numPages }, (_, index) => (
            <Page key={index} doc={doc} number={index + 1} width={width} />
          ))}
        </div>
      ) : (
        <p className="m-0 text-center text-sm text-[#9a9aa8]">{t('preview.loading')}</p>
      )}
    </div>
  )
}

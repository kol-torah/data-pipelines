import { useEffect, useState } from 'react'
import type { ReferenceRead } from '../api/comparison'
import { versions } from '../lib/disagreements'
import type { Disagreement } from '../lib/disagreements'
import { isTyping } from '../lib/keyboard'

/** One disagreement to decide: pick the version that was said, or write it. Mounted anew
 *  per disagreement (key), so the text field starts from what is saved. */
export function PassageJudge({
  place,
  names,
  saved,
  busy,
  onSave,
  onDelete,
}: {
  place: Disagreement
  /** Per run. */
  names: string[]
  saved: ReferenceRead | undefined
  busy: boolean
  onSave: (text: string | null) => void
  onDelete: () => void
}) {
  const options = versions(place.texts)
  const [written, setWritten] = useState(saved?.text ?? '')

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (busy || isTyping(event) || event.ctrlKey || event.metaKey || event.altKey) return
      // By code, not by key, so it works on the numeric pad as well.
      const digit = /^(?:Digit|Numpad)([0-9])$/.exec(event.code)?.[1]
      if (digit === undefined) return
      if (digit === '0') onSave(null)
      else if (options[Number(digit) - 1]) onSave(options[Number(digit) - 1].text)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const picked = saved?.text
  return (
    <div className="kt-judge">
      <p>
        <span className="kt-meta">…{place.before} </span>
        <strong>[ ? ]</strong>
        <span className="kt-meta"> {place.after}…</span>
      </p>
      <div className="kt-judge-options">
        {options.map((option, i) => (
          <button
            key={i}
            type="button"
            disabled={busy}
            className={`kt-btn ${picked === option.text ? '' : 'kt-btn--secondary'}`}
            onClick={() => onSave(option.text)}
          >
            <span className="kt-time">{i + 1}</span> · {option.text || '(לא נאמר כלום)'}{' '}
            <bdi className="kt-judge-runs">({option.runs.map((run) => names[run]).join(', ')})</bdi>
          </button>
        ))}
      </div>
      <form
        className="kt-search"
        onSubmit={(event) => {
          event.preventDefault()
          if (written.trim() !== '') onSave(written.trim())
        }}
      >
        <input
          dir="rtl"
          aria-label="הנוסח הנכון"
          placeholder="אף אחד לא נכון? כתבו מה נאמר במקום הסוגריים"
          value={written}
          onChange={(event) => setWritten(event.target.value)}
        />
        <button type="submit" className="kt-btn" disabled={busy || written.trim() === ''}>
          שמירה
        </button>
        {place.texts.every((text) => text !== '') && (
          <button type="button" className="kt-btn kt-btn--secondary" disabled={busy} onClick={() => onSave('')}>
            לא נאמר כלום
          </button>
        )}
        <button type="button" className="kt-btn kt-btn--secondary" disabled={busy} onClick={() => onSave(null)}>
          <span className="kt-time">0</span> · לא ברור
        </button>
      </form>
      {saved && (
        <p className="kt-meta">
          נשמר: {saved.text === null ? 'לא ברור' : saved.text === '' ? 'לא נאמר כלום' : `"${saved.text}"`}{' '}
          <button type="button" className="kt-pill" disabled={busy} onClick={onDelete}>
            מחיקה
          </button>
        </p>
      )}
    </div>
  )
}

import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { ErrorNote, UttText } from '../ui.tsx'
import { clock, useAction } from '../util.ts'
import { useCall } from './context.tsx'
import { useCallChannel } from './transport.ts'
import { VoicePanel } from './VoicePanel.tsx'

export function CallPane() {
  const { session, live, transcript, source, setSource, onHold, toggleHold, endCall } = useCall()
  const [draft, setDraft] = useState('')
  const [now, setNow] = useState(() => Date.now())
  const control = useAction()
  const bottom = useRef<HTMLLIElement>(null)
  const customer = session.crm_seed.customer_name.split(' ')[0] ?? 'Customer'
  const channel = useCallChannel(customer)
  const turn = channel.kind === 'text' ? channel.turn : null
  const busy = turn?.busy ?? false

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [transcript.length, busy])

  function submit(e?: FormEvent): void {
    e?.preventDefault()
    const text = draft.trim()
    if (!text || !turn || turn.busy) return
    setDraft('')
    turn.send(text)
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>): void {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  const started = session.started_at ? Date.parse(session.started_at) : now
  return (
    <section className="pane call-pane" aria-label="Call">
      <div className="pane-head">
        <h2>Call</h2>
        <span className="timer" aria-label="Call time">
          {clock(now - started)}
        </span>
      </div>
      <ol className="transcript">
        {transcript.length === 0 && (
          <li className="muted hint">
            {channel.kind === 'voice' ? 'The caller is on the line. Join the call and say hello.' : 'The caller is on the line. Greet them to begin.'}
          </li>
        )}
        {transcript.map((u) => {
          const picked = source?.utt_id === u.utt_id
          return (
            <li key={u.utt_id} className={`utt ${u.speaker}${picked ? ' picked' : ''}`}>
              <div className="utt-meta">
                <span>{u.speaker === 'learner' ? 'You' : customer}</span>
                <span className="muted">
                  {u.utt_id} · {clock(u.t_ms)}
                </span>
              </div>
              <UttText u={u} customer={customer} />
              {u.speaker === 'customer' && live && (
                <button
                  type="button"
                  className="small link"
                  onClick={() => setSource(picked ? null : u)}
                  title="Cite this line when you save a record field or mark consent"
                >
                  {picked ? 'Selected as source' : 'Use as source'}
                </button>
              )}
            </li>
          )
        })}
        {busy && <li className="muted hint">{customer} is answering…</li>}
        {turn?.state.kind === 'dropped' && (
          <li className="muted hint">{customer} was cut off before answering that line.</li>
        )}
        <li ref={bottom} aria-hidden="true" />
      </ol>
      {turn?.state.kind === 'idle' && <ErrorNote error={turn.state.note} />}
      {turn?.state.kind === 'failed' && (
        <div className="error" role="alert">
          {turn.state.error}{' '}
          <button
            type="button"
            className="small"
            onClick={turn.retry}
            disabled={busy || !live || onHold}
            title={onHold ? `Take ${customer} off hold first` : undefined}
          >
            Retry
          </button>
        </div>
      )}
      {channel.kind === 'voice' ? (
        <VoicePanel voice={channel.voice} customer={customer} live={live} onHold={onHold} />
      ) : (
        <form className="composer" onSubmit={submit}>
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKey}
            placeholder={onHold ? `${customer} is on hold` : `Say something to ${customer}… (Enter to send)`}
            disabled={!live || busy || onHold}
            rows={3}
            maxLength={4000}
            aria-label="Your line"
          />
          <button type="submit" className="primary" disabled={!live || busy || onHold || !draft.trim()}>
            Send
          </button>
        </form>
      )}
      <div className="row controls">
        <button
          type="button"
          disabled={!live || control.busy}
          onClick={() => void control.run(toggleHold)}
        >
          {onHold ? 'Take off hold' : 'Hold'}
        </button>
        <button
          type="button"
          className="danger"
          disabled={!live || control.busy}
          onClick={() => {
            if (!window.confirm('End the call? The debrief opens and the call cannot resume.')) return
            void control.run(endCall)
          }}
        >
          End call
        </button>
      </div>
      <ErrorNote error={control.error} />
    </section>
  )
}

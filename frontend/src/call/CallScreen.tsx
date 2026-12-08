import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type {
  ApplicationView,
  CustomerRecord,
  LogEvent,
  Session,
  Utterance,
} from '../api.ts'
import { useAppClient } from '../ClientContext.tsx'
import { ErrorNote } from '../ui.tsx'
import { errorText } from '../util.ts'
import { CallContext, mergeSeen, type CallContextValue, type Seen } from './context.tsx'
import { CallPane } from './CallPane.tsx'
import { RecordPane } from './RecordPane.tsx'
import { ReferenceButton } from './ReferenceDrawer.tsx'
import { ResearchPane } from './ResearchPane.tsx'
import { Review } from './Review.tsx'
import { mergeTranscriptFor, type CallTransport } from './transport.ts'
import { useLatest } from './useLatest.ts'

const EMPTY_SEEN: Seen = { plans: [], providers: [], drugs: [], pharmacies: [] }

export function CallScreen({
  initial,
  actor,
  onExit,
  onRetry,
}: {
  initial: Session
  actor: string
  onExit: () => void
  /** Opens a targeted retry of this call once it has ended. */
  onRetry?: (s: Session) => void
}) {
  const [session, setSession] = useState(initial)
  const [transcript, setTranscriptState] = useState<Utterance[]>([])
  const [source, setSource] = useState<Utterance | null>(null)
  const [seen, setSeen] = useState<Seen>(EMPTY_SEEN)
  const [toast, setToast] = useState<string | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const base = `/sessions/${session.session_id}`
  const appClient = useAppClient()
  const client = useMemo(() => appClient.session(session.session_id), [appClient, session.session_id])
  const live = session.status === 'active'
  const [onHold, setOnHold] = useState(initial.on_hold)
  const transport = useRef<CallTransport | null>(null)
  const attachTransport = useCallback((t: CallTransport | null) => {
    transport.current = t
  }, [])
  const syncTranscript = useCallback(
    (lines: Utterance[]) => setTranscriptState((prev) => mergeTranscriptFor(session.channel)(prev, lines)),
    [session.channel],
  )
  const toggleHold = useCallback(async () => {
    const next = !onHold
    await client.call.hold(next)
    setOnHold(next)
    await transport.current?.holdChanged(next)
  }, [client, onHold])
  const endCall = useCallback(async () => {
    await transport.current?.aboutToEnd()
    setSession(await client.call.end())
    transport.current?.ended()
  }, [client])

  // Each resource keeps only its newest response, so the initial load below can't overwrite
  // what a save fetched while it was still in flight.
  const [record, refreshRecord] = useLatest(
    useCallback(() => client.record.get(), [client]),
    null as CustomerRecord | null,
  )
  const [applications, refreshApplications] = useLatest(
    useCallback(() => client.applications.list(), [client]),
    [] as ApplicationView[],
  )
  const [evidence, refreshEvidence] = useLatest(
    useCallback(() => client.record.evidence.list(), [client]),
    [] as LogEvent[],
  )

  useEffect(() => {
    const failed = (err: unknown) => setLoadError(`Couldn't load this call: ${errorText(err)}. Reload the page to try again.`)
    // Merge, don't replace: a turn sent while this load was in flight must survive it.
    void client.call
      .transcript()
      .then(syncTranscript)
      .catch(failed)
    // After a reload, offer again what earlier searches found, so record pickers still work.
    void client.record
      .found()
      .then((f) => setSeen((prev) => mergeSeen(prev, f)))
      .catch(failed)
    void Promise.resolve()
      .then(() => Promise.all([refreshRecord(), refreshApplications(), refreshEvidence()]))
      .catch(failed)
  }, [client, syncTranscript, refreshRecord, refreshApplications, refreshEvidence])

  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(null), 2500)
    return () => clearTimeout(t)
  }, [toast])

  const value = useMemo<CallContextValue>(
    () => ({
      session,
      base,
      client,
      live,
      transcript,
      syncTranscript,
      onHold,
      toggleHold,
      endCall,
      attachTransport,
      record,
      refreshRecord,
      applications,
      refreshApplications,
      evidence,
      pin: async (seq) => {
        await client.record.evidence.pin(seq)
        await refreshEvidence()
        setToast('Pinned to the record')
      },
      pinned: new Set(evidence.map((e) => Number(e.payload['source_seq']))),
      source,
      setSource,
      seen,
      remember: (found) => setSeen((prev) => mergeSeen(prev, found)),
      notify: setToast,
    }),
    [session, base, client, live, transcript, syncTranscript, onHold, toggleHold, endCall, attachTransport, record, refreshRecord, applications, refreshApplications, evidence, refreshEvidence, source, seen],
  )

  return (
    <CallContext.Provider value={value}>
      <div className="call">
        <header className="call-header">
          <div>
            <strong>{session.learner_title}</strong>
            <span className="muted">
              {' '}
              · {session.frame.agency_name} · {session.frame.call_date} · Plan year {session.frame.plan_year}
            </span>
          </div>
          <div className="row">
            {actor && <span className={`badge ${actor === 'scripted' ? 'warn' : 'info'}`}>Customer: {actor}</span>}
            <ReferenceButton />
            <button type="button" className="small" onClick={onExit}>
              Leave
            </button>
          </div>
        </header>
        <ErrorNote error={loadError} />
        {session.focus.length > 0 && session.status !== 'ended' && (
          <p className="notice focus-note">
            Retry. Work on: {session.focus.map((f) => f.title).join('; ')}
          </p>
        )}
        {session.status === 'ended' ? (
          <Review onRetry={onRetry} />
        ) : (
          <div className="panes">
            <CallPane />
            <ResearchPane />
            <RecordPane />
          </div>
        )}
        {toast && (
          <div className="toast" role="status">
            {toast}
          </div>
        )}
      </div>
    </CallContext.Provider>
  )
}

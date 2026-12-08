import { useEffect, useState } from 'react'
import type { Health, ScenarioCard, Session } from './api.ts'
import { useAppClient } from './ClientContext.tsx'
import { CallScreen } from './call/CallScreen.tsx'
import { ErrorNote } from './ui.tsx'
import { errorText, useAction } from './util.ts'

const SESSION_PARAM = 'session'

/** The open call lives in the URL, so a reload rejoins it instead of dropping the learner back
 * at the case picker. */
function sessionInUrl(): string | null {
  return new URLSearchParams(window.location.search).get(SESSION_PARAM) || null
}

/** Session ids are short tokens. Anything else in the URL is not a call and must not reach an
 * API path. */
const SESSION_ID = /^[A-Za-z0-9_-]{1,64}$/

function callInUrl(): string | null {
  const id = sessionInUrl()
  return id !== null && SESSION_ID.test(id) ? id : null
}

const NOT_A_CALL = "Couldn't reopen that call: the link is not a call link."

function putSessionInUrl(sessionId: string | null): void {
  const url = new URL(window.location.href)
  if (sessionId) url.searchParams.set(SESSION_PARAM, sessionId)
  else url.searchParams.delete(SESSION_PARAM)
  window.history.replaceState(null, '', url)
}

export function App() {
  const client = useAppClient()
  const [health, setHealth] = useState<Health | null | 'down'>(null)
  const [session, setSessionState] = useState<Session | null>(null)
  const [incoming, setIncoming] = useState<Session | null>(null)
  const [rejoining, setRejoining] = useState(() => callInUrl() !== null)
  const [rejoinError, setRejoinError] = useState<string | null>(() =>
    sessionInUrl() !== null && callInUrl() === null ? NOT_A_CALL : null,
  )
  const [canRetry, setCanRetry] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    client.health().then(setHealth, () => setHealth('down'))
  }, [client])

  useEffect(() => {
    const id = callInUrl()
    if (!id) {
      if (sessionInUrl() !== null) putSessionInUrl(null)
      return
    }
    client
      .getSession(id)
      .then(
        (found) => {
          if (found.kind === 'found') {
            const s = found.session
            return s.status === 'created' ? setIncoming(s) : setSessionState(s)
          }
          // Only a call the server says is gone leaves the URL. Anything else may pass, and
          // the link is the only way back into the call.
          putSessionInUrl(null)
          setCanRetry(false)
          setRejoinError(`Couldn't reopen that call: ${found.message}`)
        },
        (err: unknown) => {
          setCanRetry(true)
          setRejoinError(`Couldn't reopen that call: ${errorText(err)}`)
        },
      )
      .finally(() => setRejoining(false))
  }, [client, attempt])

  function retryRejoin(): void {
    setRejoinError(null)
    setCanRetry(false)
    setRejoining(true)
    setAttempt((n) => n + 1)
  }

  /** A call starting or being left. What the rejoin left behind is stale from here on: the
   * incoming card is for a call already answered, and the error is about an older link. */
  function setSession(s: Session | null): void {
    putSessionInUrl(s?.session_id ?? null)
    setIncoming(null)
    setRejoinError(null)
    setCanRetry(false)
    setSessionState(s)
  }

  /** A targeted retry: the new call waits on the incoming card, like any other. */
  function openRetry(s: Session): void {
    putSessionInUrl(s.session_id)
    setRejoinError(null)
    setCanRetry(false)
    setSessionState(null)
    setIncoming(s)
  }

  if (rejoining) {
    return <main className="home muted">Rejoining the call…</main>
  }
  if (session) {
    return (
      <CallScreen
        initial={session}
        actor={health && health !== 'down' ? health.actor : ''}
        onExit={() => setSession(null)}
        onRetry={openRetry}
      />
    )
  }
  return (
    <main className="home">
      <h1>Sales Call Simulator</h1>
      <p className="muted">
        Take an inbound Annual Election Period call from a synthetic Medicare beneficiary. Research
        fictional 2027 plans while you talk, record what you learn, and reach the right outcome.
      </p>
      {health === 'down' && <p className="error">The API is unreachable. Start the backend on port 8000.</p>}
      {health && health !== 'down' && health.actor === 'scripted' && (
        <p className="notice">
          Offline customer: no <code>GEMINI_API_KEY</code> is set, so a scripted stand-in answers from the
          case's facts by topic. It is not a realistic caller.
        </p>
      )}
      {rejoinError && canRetry ? (
        <div className="error" role="alert">
          {rejoinError} The call may still be open.{' '}
          <button type="button" className="small" onClick={retryRejoin}>
            Try again
          </button>
        </div>
      ) : (
        <ErrorNote error={rejoinError} />
      )}
      <CasePicker initial={incoming} onReady={setSession} voice={health !== null && health !== 'down' && health.voice !== 'off'} />
    </main>
  )
}

function CasePicker({
  initial,
  onReady,
  voice,
}: {
  initial: Session | null
  onReady: (s: Session) => void
  /** Voice calls are available, so each case offers a typed or a voice call. */
  voice: boolean
}) {
  const [cases, setCases] = useState<ScenarioCard[]>([])
  const [pending, setPendingState] = useState<Session | null>(initial)
  const [loadError, setLoadError] = useState<string | null>(null)
  const { busy, error, run } = useAction()
  const client = useAppClient()

  useEffect(() => {
    client.scenarios().then(setCases, (err: unknown) => setLoadError(errorText(err)))
  }, [client])

  function setPending(s: Session | null): void {
    putSessionInUrl(s?.session_id ?? null)
    setPendingState(s)
  }

  function startCall(c: ScenarioCard, channel: Session['channel']): void {
    void run(async () =>
      setPending(await client.createSession(voice ? { scenario_id: c.scenario_id, channel } : { scenario_id: c.scenario_id })),
    )
  }

  if (pending) {
    const crm = pending.crm_seed
    return (
      <section className="incoming">
        <h2>Incoming call</h2>
        {pending.focus.length > 0 && (
          <div className="notice">
            <p>This is a retry of your last call with this customer. Work on:</p>
            <ol>
              {pending.focus.map((f) => (
                <li key={f.criterion_id}>{f.title}</li>
              ))}
            </ol>
          </div>
        )}
        <dl>
          <dt>Caller</dt>
          <dd>{crm.customer_name}</dd>
          <dt>Phone</dt>
          <dd>{crm.phone}</dd>
          <dt>ZIP</dt>
          <dd>{crm.zip}</dd>
          <dt>Lead source</dt>
          <dd>{crm.lead_source}</dd>
          {crm.notes && (
            <>
              <dt>CRM note</dt>
              <dd>{crm.notes}</dd>
            </>
          )}
        </dl>
        <p className="muted">
          You are a licensed agent at {pending.frame.agency_name}, representing {pending.frame.carriers_represented}{' '}
          organizations with {pending.frame.products_offered} products in {pending.frame.county_name}. Today is{' '}
          {pending.frame.call_date}.
        </p>
        <div className="row">
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() =>
              void run(async () => onReady(await client.session(pending.session_id).call.start()))
            }
          >
            Answer the call
          </button>
          <button type="button" onClick={() => setPending(null)} disabled={busy}>
            Back
          </button>
        </div>
        <ErrorNote error={error} />
      </section>
    )
  }

  return (
    <section>
      <h2>Choose a call</h2>
      <ul className="cases">
        {cases.map((c) => (
          <li key={c.scenario_id}>
            {voice ? (
              <>
                {(['text', 'voice'] as const).map((channel) => (
                  <button key={channel} type="button" disabled={busy} onClick={() => startCall(c, channel)}>
                    {c.learner_title} ({channel === 'voice' ? 'voice call' : 'typed call'})
                  </button>
                ))}
              </>
            ) : (
              <button type="button" disabled={busy} onClick={() => startCall(c, 'text')}>
                {c.learner_title}
              </button>
            )}
          </li>
        ))}
      </ul>
      <ErrorNote error={error ?? loadError} />
    </section>
  )
}

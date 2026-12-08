import { useCallback, useEffect, useState } from 'react'
import { clientId, type Utterance } from '../api.ts'
import type { SessionClient } from '../client.ts'
import { errorText } from '../util.ts'

const REJOIN_POLL_MS = 1000
const REJOIN_POLL_MAX_MS = 8000
/** Failed checks in a row before the Rejoin poll gives up and hands the call back. */
const REJOIN_POLL_FAILURES = 5

/** Where a typed Turn stands. `idle` carries what went wrong picking the call back up after a
 * Rejoin mid-turn, if anything. `failed` carries the line and its id so Retry sends the same Turn. */
export type TextTurnState =
  | { kind: 'idle'; note: string | null }
  | { kind: 'sending' }
  | { kind: 'rejoining' }
  | { kind: 'failed'; id: string; text: string; error: string }
  | { kind: 'dropped' }

export interface TextTurn {
  state: TextTurnState
  /** A reply is on its way (sent here, or still being generated when the learner rejoined). */
  busy: boolean
  send: (text: string) => void
  /** Sends the failed line again under its original id. Does nothing unless the Turn failed. */
  retry: () => void
}

interface SentTurn {
  id: string
  text: string
}

/** The line being answered is kept for this tab, so a reload mid-turn can retry it under the
 * same id instead of storing the learner's line twice. */
const sentKey = (sessionId: string): string => `sent-turn:${sessionId}`

function rememberSent(sessionId: string, turn: SentTurn | null): void {
  try {
    if (turn) window.sessionStorage.setItem(sentKey(sessionId), JSON.stringify(turn))
    else window.sessionStorage.removeItem(sentKey(sessionId))
  } catch {
    // No storage: a reload mid-turn just can't offer Retry.
  }
}

function recallSent(sessionId: string): SentTurn | null {
  try {
    const turn = JSON.parse(window.sessionStorage.getItem(sentKey(sessionId)) ?? 'null') as Partial<SentTurn> | null
    return turn && typeof turn.id === 'string' && typeof turn.text === 'string' ? { id: turn.id, text: turn.text } : null
  } catch {
    return null
  }
}

/** Sends typed Turns and gets the learner back to a usable composer whatever happens to them:
 * a reply, a Dropped reply, a failure, or a reload while the reply was still being generated. */
export function useTextTurn({
  client,
  sessionId,
  customer,
  turnPending,
  sync,
}: {
  client: SessionClient
  sessionId: string
  customer: string
  /** The server's `turn_pending` when the call opened. */
  turnPending: boolean
  sync: (lines: Utterance[]) => void
}): TextTurn {
  // Starts from the server, so a reload mid-call shows the call as it really is.
  const [state, setState] = useState<TextTurnState>(
    turnPending ? { kind: 'rejoining' } : { kind: 'idle', note: null },
  )
  const [rejoined] = useState(turnPending)
  const busy = state.kind === 'sending' || state.kind === 'rejoining'

  useEffect(() => {
    // Reloaded while the customer was answering: the reply is still being generated on the
    // server. Wait for it to finish (or be cut off), then pick it up from the transcript.
    if (!rejoined) return
    let stopped = false
    void (async () => {
      let delay = REJOIN_POLL_MS
      let failures = 0
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, delay))
        if (stopped) return
        try {
          const s = await client.call.session()
          if (stopped) return
          if (!s.turn_pending) break
          failures = 0
          delay = REJOIN_POLL_MS
        } catch (err) {
          if (stopped) return
          failures += 1
          if (failures >= REJOIN_POLL_FAILURES) {
            // Stop asking and hand the call back rather than lock the composer for good.
            setState({
              kind: 'idle',
              note: `Couldn't check on ${customer}'s reply: ${errorText(err)}. Reload to look again, or carry on.`,
            })
            return
          }
          delay = Math.min(delay * 2, REJOIN_POLL_MAX_MS)
        }
      }
      const saved = await client.call.transcript().catch(() => null)
      if (stopped) return
      if (saved) sync(saved)
      const last = saved?.at(-1)
      if (!saved) {
        setState({ kind: 'idle', note: `Couldn't load ${customer}'s reply. Reload to look again, or carry on.` })
      } else if (last?.speaker === 'learner') {
        // The turn ended with no reply: it failed, or a hold cut it off.
        const sent = recallSent(sessionId)
        if (sent && sent.text === last.text) {
          setState({ kind: 'failed', ...sent, error: `${customer} didn't answer your last line.` })
        } else {
          setState({
            kind: 'idle',
            note: `${customer} didn't answer your last line. It was saved; say it again or carry on.`,
          })
        }
      } else {
        setState({ kind: 'idle', note: null })
      }
    })()
    return () => {
      stopped = true
    }
  }, [rejoined, client, sync, customer, sessionId])

  const sendAs = useCallback(
    async (id: string, text: string): Promise<void> => {
      setState({ kind: 'sending' })
      rememberSent(sessionId, { id, text })
      try {
        const out = await client.call.turn(id, text)
        if (out.kind === 'saved-no-reply') {
          // The learner's line was saved even though the reply failed; show it.
          const saved = await client.call.transcript().catch(() => null)
          if (saved) sync(saved)
          setState({ kind: 'failed', id, text, error: out.error })
          return
        }
        rememberSent(sessionId, null)
        sync(out.kind === 'answered' ? [out.learner, out.customer] : [out.learner])
        // The server drops a reply overtaken by a hold, the end of the call or a newer line.
        setState(out.kind === 'dropped' ? { kind: 'dropped' } : { kind: 'idle', note: null })
      } catch (err) {
        setState({ kind: 'failed', id, text, error: errorText(err) })
      }
    },
    [client, sessionId, sync],
  )

  const send = useCallback(
    (text: string): void => {
      if (busy) return
      void sendAs(clientId('turn'), text)
    },
    [busy, sendAs],
  )

  const retry = useCallback((): void => {
    if (state.kind === 'failed') void sendAs(state.id, state.text)
  }, [state, sendAs])

  return { state, busy, send, retry }
}

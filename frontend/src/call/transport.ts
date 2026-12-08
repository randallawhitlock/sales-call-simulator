import { useEffect, useMemo } from 'react'
import type { Session, Utterance } from '../api.ts'
import { mergeById, useCall } from './context.tsx'
import { useTextTurn, type TextTurn } from './useTextTurn.ts'
import { useVoiceCall, type VoiceCall } from './useVoiceCall.ts'

/** What the call screen needs from the way the learner talks to the customer. Text and voice
 * each have one; the screen never asks which it is holding. */
export interface CallTransport {
  /** The Hold changed (already saved on the server). */
  holdChanged: (onHold: boolean) => Promise<void>
  /** The learner chose to end the call; the server hasn't ended it yet. Never throws. */
  aboutToEnd: () => Promise<void>
  /** The server ended the call. */
  ended: () => void
}

export function mergeTranscript(prev: Utterance[], next: Utterance[]): Utterance[] {
  return mergeById(prev, next, (u) => u.utt_id).sort((a, b) => a.utt_id.localeCompare(b.utt_id))
}

/** Voice lines land seconds after they're spoken and can be saved out of order, so spoken time
 * leads and the id only breaks ties. */
export function mergeVoiceTranscript(prev: Utterance[], next: Utterance[]): Utterance[] {
  return mergeById(prev, next, (u) => u.utt_id).sort((a, b) => a.t_ms - b.t_ms || a.utt_id.localeCompare(b.utt_id))
}

/** Each channel's own merge. Picked by channel, not from the transport, because the Review
 * still syncs the transcript after the call's transport has gone. */
export const mergeTranscriptFor = (channel: Session['channel']): typeof mergeTranscript =>
  channel === 'voice' ? mergeVoiceTranscript : mergeTranscript

/** Typed lines are sent and answered in one request, so there is nothing to tell the server's
 * other side about a hold or an end. */
export const textTransport: CallTransport = {
  holdChanged: async () => {},
  aboutToEnd: async () => {},
  ended: () => {},
}

/** Voice is the LiveKit side of a call: a hold mutes the mic, ending asks the customer to save
 * what it is still transcribing, and the room is left once the call has ended. */
function voiceTransport({ setMic, wrapUp, leave }: Pick<VoiceCall, 'setMic' | 'wrapUp' | 'leave'>): CallTransport {
  return {
    holdChanged: (onHold) => setMic(!onHold),
    aboutToEnd: wrapUp,
    ended: leave,
  }
}

/** The input surface for the call's channel: a typed Turn or a voice room. */
export type CallChannel = { kind: 'text'; turn: TextTurn } | { kind: 'voice'; voice: VoiceCall }

/** The one place a call's channel picks its transport and input surface. The transport is
 * registered with the call so hold, end and transcript sync reach it without knowing which it is. */
export function useCallChannel(customer: string): CallChannel {
  const { session, client, live, onHold, syncTranscript, attachTransport } = useCall()
  const isVoice = session.channel === 'voice'
  const voice = useVoiceCall({
    client,
    sessionId: session.session_id,
    customer,
    live,
    onHold,
    sync: isVoice ? syncTranscript : null,
  })
  const turn = useTextTurn({
    client,
    sessionId: session.session_id,
    customer,
    turnPending: session.turn_pending,
    sync: syncTranscript,
  })
  const { setMic, wrapUp, leave } = voice
  const transport = useMemo(
    () => (isVoice ? voiceTransport({ setMic, wrapUp, leave }) : textTransport),
    [isVoice, setMic, wrapUp, leave],
  )
  useEffect(() => {
    attachTransport(transport)
    return () => attachTransport(null)
  }, [transport, attachTransport])
  return isVoice ? { kind: 'voice', voice } : { kind: 'text', turn }
}

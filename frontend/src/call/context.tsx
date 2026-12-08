import { createContext, useContext } from 'react'
import type {
  ApplicationView,
  CustomerRecord,
  Drug,
  LogEvent,
  Pharmacy,
  PlanSummary,
  Practice,
  ProviderResult,
  Session,
  Utterance,
} from '../api.ts'
import type { SessionClient } from '../client.ts'
import type { CallTransport } from './transport.ts'

/** Catalog items the learner has found through research. Record and application pickers offer
 * only these, so identifying a doctor or drug still takes a search. */
export interface Seen {
  plans: PlanSummary[]
  providers: ProviderResult[]
  drugs: Drug[]
  pharmacies: Pharmacy[]
}

export interface CallContextValue {
  session: Session
  base: string
  client: SessionClient
  live: boolean
  transcript: Utterance[]
  /** Folds lines the server has saved into the transcript, in the order this call's channel keeps them. */
  syncTranscript: (lines: Utterance[]) => void
  /** Whether the customer is on Hold. Starts from the server and follows every toggle. */
  onHold: boolean
  toggleHold: () => Promise<void>
  /** Ends the call: the transport wraps up, the server ends it, then the transport lets go. */
  endCall: () => Promise<void>
  /** The channel's transport says it is here (and, with null, gone). */
  attachTransport: (transport: CallTransport | null) => void
  record: CustomerRecord | null
  refreshRecord: () => Promise<void>
  applications: ApplicationView[]
  refreshApplications: () => Promise<void>
  evidence: LogEvent[]
  pin: (seq: number) => Promise<void>
  pinned: Set<number>
  /** A customer line picked with "Use as source"; record saves and consent cite it. */
  source: Utterance | null
  setSource: (utt: Utterance | null) => void
  seen: Seen
  remember: (found: Partial<Seen>) => void
  notify: (message: string) => void
}

export const CallContext = createContext<CallContextValue | null>(null)

export function useCall(): CallContextValue {
  const value = useContext(CallContext)
  if (value === null) throw new Error('useCall outside CallScreen')
  return value
}

export function practices(seen: Seen): (Practice & { provider: ProviderResult })[] {
  return seen.providers.flatMap((p) => p.practices.map((pr) => ({ ...pr, provider: p })))
}

export function practiceLabel(seen: Seen, practiceId: string): string {
  const found = practices(seen).find((p) => p.practice_id === practiceId)
  return found ? `${found.provider.name}, ${found.location.name}` : practiceId
}

export function planName(seen: Seen, planId: string | null): string {
  if (planId === null) return 'none'
  return seen.plans.find((p) => p.plan_id === planId)?.name ?? planId
}

export function mergeSeen(prev: Seen, found: Partial<Seen>): Seen {
  return {
    plans: mergeById(prev.plans, found.plans ?? [], (p) => p.plan_id),
    providers: mergeById(prev.providers, found.providers ?? [], (p) => p.provider_id),
    drugs: mergeById(prev.drugs, found.drugs ?? [], (d) => d.drug_id),
    pharmacies: mergeById(prev.pharmacies, found.pharmacies ?? [], (p) => p.pharmacy_id),
  }
}

export function mergeById<T>(prev: T[], next: T[], id: (item: T) => string): T[] {
  const out = [...prev]
  for (const item of next) {
    const i = out.findIndex((x) => id(x) === id(item))
    if (i === -1) out.push(item)
    else out[i] = item
  }
  return out
}

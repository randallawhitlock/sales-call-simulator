import type { CallContextValue } from '../call/context.tsx'
import { fakeSessionClient, SESSION } from './fakeClient.ts'

/** A call context for a component under test: a live call with nothing loaded, a fake client,
 * and no-op setters. Pass only what the test cares about. */
export function callContext(over: Partial<CallContextValue> = {}): CallContextValue {
  return {
    session: SESSION,
    base: `/sessions/${SESSION.session_id}`,
    client: fakeSessionClient(),
    live: true,
    transcript: [],
    syncTranscript: () => {},
    onHold: false,
    toggleHold: async () => {},
    endCall: async () => {},
    attachTransport: () => {},
    record: null,
    refreshRecord: async () => {},
    applications: [],
    refreshApplications: async () => {},
    evidence: [],
    pin: async () => {},
    pinned: new Set(),
    source: null,
    setSource: () => {},
    seen: { plans: [], providers: [], drugs: [], pharmacies: [] },
    remember: () => {},
    notify: () => {},
    ...over,
  }
}

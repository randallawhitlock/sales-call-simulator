import type { CustomerRecord, Session } from '../api.ts'
import type { AppClient, SessionClient } from '../client.ts'

/** The call most tests are about: a typed call, active, with nothing said yet. */
export const SESSION: Session = {
  session_id: 's-1',
  scenario_id: 'scenario-101',
  learner_title: 'Inbound call',
  status: 'active',
  frame: {
    call_date: '2026-11-12',
    plan_year: 2027,
    coverage_effective: '2027-01-01',
    agency_name: 'Larkspur Benefits Group',
    learner_role: 'agent',
    county_name: 'Test County',
    carriers_represented: 3,
    products_offered: 6,
  },
  crm_seed: { customer_name: 'Ada Lane', phone: '555-0100', zip: '00042', lead_source: 'Inbound', notes: null },
  created_at: '2026-11-12T15:00:00Z',
  started_at: '2026-11-12T15:00:00Z',
  ended_at: null,
  on_hold: false,
  turn_pending: false,
  retry_of: null,
  focus: [],
  channel: 'text',
}

export const EMPTY_RECORD: CustomerRecord = {
  doctors: null,
  drugs: null,
  pharmacy: null,
  coverage: null,
  contact: null,
  notes: null,
  disposition: null,
  saved_seq: {},
}

/** Overrides replace operations by name, one group at a time: `{ review: { debrief: async () => d } }`. */
export type SessionOverrides = {
  [G in keyof SessionClient]?: Partial<SessionClient[G]>
}

const unstubbed =
  (name: string) =>
  (): Promise<never> =>
    Promise.reject(new Error(`fakeClient: ${name} was not stubbed`))

/** An in-memory session client. Reads that have an obvious empty answer return it; anything
 * else rejects until a test stubs it, so a call the test didn't expect fails loudly. */
export function fakeSessionClient(over: SessionOverrides = {}): SessionClient {
  const base: SessionClient = {
    call: {
      start: unstubbed('call.start'),
      session: async () => SESSION,
      turn: unstubbed('call.turn'),
      hold: unstubbed('call.hold'),
      end: unstubbed('call.end'),
      transcript: async () => [],
      voiceJoin: unstubbed('call.voiceJoin'),
    },
    research: {
      plans: unstubbed('research.plans'),
      plan: unstubbed('research.plan'),
      providers: unstubbed('research.providers'),
      providerNetwork: unstubbed('research.providerNetwork'),
      drugs: unstubbed('research.drugs'),
      formulary: unstubbed('research.formulary'),
      pharmacies: unstubbed('research.pharmacies'),
      pharmacyNetwork: unstubbed('research.pharmacyNetwork'),
      compare: unstubbed('research.compare'),
      documents: async () => [],
      document: unstubbed('research.document'),
    },
    record: {
      get: async () => EMPTY_RECORD,
      saveSection: async () => {},
      scope: unstubbed('record.scope'),
      evidence: { list: async () => [], pin: async () => {} },
      followups: unstubbed('record.followups'),
      found: async () => ({ plans: [], providers: [], drugs: [], pharmacies: [] }),
    },
    applications: {
      list: async () => [],
      create: async () => {},
      pecl: async () => {},
      consent: async () => {},
      submit: async () => {},
      withdraw: async () => {},
    },
    review: {
      debrief: unstubbed('review.debrief'),
      actorQa: async () => ({ session_id: SESSION.session_id, actor: 'scripted', prompt_version: 'v', flags: [] }),
      voiceStats: unstubbed('review.voiceStats'),
      grade: unstubbed('review.grade'),
    },
  }
  return {
    call: { ...base.call, ...over.call },
    research: { ...base.research, ...over.research },
    record: { ...base.record, ...over.record },
    applications: { ...base.applications, ...over.applications },
    review: { ...base.review, ...over.review },
  }
}

/** An in-memory app client. `session` hands every id the same session client. */
export function fakeClient(over: Partial<Omit<AppClient, 'session'>> & { session?: SessionClient } = {}): AppClient {
  const { session = fakeSessionClient(), ...app } = over
  return {
    health: unstubbed('health'),
    scenarios: async () => [],
    reference: unstubbed('reference'),
    createSession: unstubbed('createSession'),
    getSession: async () => ({ kind: 'found', session: SESSION }),
    session: () => session,
    ...app,
  }
}

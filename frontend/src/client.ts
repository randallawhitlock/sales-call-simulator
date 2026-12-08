// The learner API as named operations. Components call these instead of building paths, and
// the status codes that mean something (404 on a session, 502 on a turn) are read here once.
// The HTTP adapter is `request` from api.ts; tests hand in a fake instead (see test/fakeClient.ts).
//
// Idempotency keys are the caller's: a turn takes its `client_utt_id`, a submit its
// `idempotency_key`, so a retry after a reload can reuse them.

import {
  ApiError,
  request,
  type ActorQa,
  type ApplicationView,
  type CompareResult,
  type CustomerRecord,
  type Debrief,
  type DocumentSummary,
  type DocumentView,
  type Drug,
  type FormularyResult,
  type Health,
  type LogEvent,
  type Logged,
  type NetworkStatus,
  type Pharmacy,
  type PharmacyNetwork,
  type PlanDetail,
  type PlanSummary,
  type ProviderResult,
  type Reference,
  type ScenarioCard,
  type Session,
  type TurnOut,
  type Utterance,
  type VoiceJoin,
  type VoiceStats,
} from './api.ts'
import type { Seen } from './call/context.tsx'

/** How requests reach the server. `request` in api.ts is the real one. */
export type Http = <T>(method: string, path: string, body?: unknown) => Promise<T>

type Params = Record<string, string | number>

/**
 * What a learner turn came to.
 * - `answered`: the customer replied.
 * - `dropped`: the line was saved, but the server threw the reply away (a hold, the end of the
 *   call or a newer line got there first).
 * - `saved-no-reply`: HTTP 502. The line was saved, the reply failed; `error` is the message.
 * Any other failure throws an ApiError, so callers' existing failed-turn handling still works.
 */
export type TurnResult =
  | { kind: 'answered'; learner: Utterance; customer: Utterance }
  | { kind: 'dropped'; learner: Utterance }
  | { kind: 'saved-no-reply'; error: string }

/** A session lookup. A 404 is `gone` (with the server's message); other failures throw. */
export type SessionLookup = { kind: 'found'; session: Session } | { kind: 'gone'; message: string }

export type RecordSection = 'contact' | 'doctors' | 'drugs' | 'pharmacy' | 'coverage' | 'notes' | 'disposition'

export interface CompareRequest {
  plan_ids: string[]
  drugs: { drug_id: string; days_supply: 30 | 90 }[]
  pharmacy_id: string
}

export interface NewApplication {
  plan_id: string
  applicant_name: string
  residence_zip: string
  mailing_zip: string | null
  pcp_practice_id: string | null
  effective_date: string
}

export interface SessionClient {
  call: {
    start(): Promise<Session>
    /** The session as the server has it now. */
    session(): Promise<Session>
    turn(clientUttId: string, text: string): Promise<TurnResult>
    hold(on: boolean): Promise<LogEvent>
    end(): Promise<Session>
    transcript(): Promise<Utterance[]>
    voiceJoin(): Promise<VoiceJoin>
  }
  research: {
    plans(zip: string): Promise<Logged<PlanSummary[]>>
    plan(planId: string): Promise<Logged<PlanDetail>>
    providers(q: string): Promise<Logged<ProviderResult[]>>
    providerNetwork(query: { practice_id: string; plan_id: string; year: number }): Promise<Logged<NetworkStatus>>
    drugs(q: string): Promise<Logged<Drug[]>>
    formulary(planId: string, drugId: string): Promise<Logged<FormularyResult>>
    pharmacies(q: string, zip: string): Promise<Logged<Pharmacy[]>>
    pharmacyNetwork(planId: string, pharmacyId: string): Promise<Logged<PharmacyNetwork>>
    compare(body: CompareRequest): Promise<Logged<CompareResult>>
    /** Not logged: listing documents is not a lookup the debrief grades. */
    documents(planId?: string): Promise<DocumentSummary[]>
    document(documentId: string): Promise<Logged<DocumentView>>
  }
  record: {
    get(): Promise<CustomerRecord>
    saveSection(section: RecordSection, body: unknown): Promise<void>
    scope(body: { products: string[]; method: 'verbal' | 'written'; source_utt_id: string | null }): Promise<LogEvent>
    evidence: {
      list(): Promise<LogEvent[]>
      pin(sourceSeq: number): Promise<void>
    }
    followups(body: { due_date: string; method: string; reason: string }): Promise<LogEvent>
    found(): Promise<Seen>
  }
  applications: {
    list(): Promise<ApplicationView[]>
    create(body: NewApplication): Promise<void>
    pecl(applicationId: string, itemIndex: number): Promise<void>
    consent(applicationId: string, uttId: string): Promise<void>
    submit(applicationId: string, idempotencyKey: string): Promise<void>
    withdraw(applicationId: string): Promise<void>
  }
  review: {
    debrief(): Promise<Debrief>
    actorQa(): Promise<ActorQa>
    voiceStats(): Promise<VoiceStats>
    grade(): Promise<Debrief>
  }
}

export interface AppClient {
  health(): Promise<Health>
  scenarios(): Promise<ScenarioCard[]>
  reference(): Promise<Reference>
  createSession(body: { scenario_id: string; retry_of?: string; channel?: Session['channel'] }): Promise<Session>
  getSession(sessionId: string): Promise<SessionLookup>
  session(sessionId: string): SessionClient
}

function withQuery(path: string, params?: Params): string {
  if (!params) return path
  return `${path}?${new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString()}`
}

const done = (): void => {}

export function sessionClient(http: Http, sessionId: string): SessionClient {
  const base = `/sessions/${sessionId}`
  const get = <T>(path: string, params?: Params): Promise<T> => http<T>('GET', withQuery(`${base}${path}`, params))
  const post = <T>(path: string, body?: unknown): Promise<T> => http<T>('POST', `${base}${path}`, body)
  const put = <T>(path: string, body: unknown): Promise<T> => http<T>('PUT', `${base}${path}`, body)
  const app = (applicationId: string): string => `/applications/${applicationId}`

  return {
    call: {
      start: () => post<Session>('/start'),
      session: () => http<Session>('GET', base),
      async turn(clientUttId, text) {
        try {
          const out = await post<TurnOut>('/turns', { client_utt_id: clientUttId, text })
          return out.customer === null
            ? { kind: 'dropped', learner: out.learner }
            : { kind: 'answered', learner: out.learner, customer: out.customer }
        } catch (err) {
          if (err instanceof ApiError && err.status === 502) return { kind: 'saved-no-reply', error: err.message }
          throw err
        }
      },
      hold: (on) => post<LogEvent>('/hold', { on }),
      end: () => post<Session>('/end'),
      transcript: () => get<Utterance[]>('/transcript'),
      voiceJoin: () => post<VoiceJoin>('/voice'),
    },
    research: {
      plans: (zip) => get('/research/plans', { zip }),
      plan: (planId) => get(`/research/plans/${planId}`),
      providers: (q) => get('/research/providers', { q }),
      providerNetwork: (query) => get('/research/providers/network', query),
      drugs: (q) => get('/research/drugs', { q }),
      formulary: (planId, drugId) => get('/research/formulary', { plan_id: planId, drug_id: drugId }),
      pharmacies: (q, zip) => get('/research/pharmacies', { q, zip }),
      pharmacyNetwork: (planId, pharmacyId) => get('/research/pharmacies/network', { plan_id: planId, pharmacy_id: pharmacyId }),
      compare: (body) => post('/research/compare', body),
      documents: (planId) => get('/documents', planId === undefined ? undefined : { plan_id: planId }),
      document: (documentId) => get(`/documents/${documentId}`),
    },
    record: {
      get: () => get('/record'),
      saveSection: (section, body) => put(`/record/${section}`, body).then(done),
      scope: (body) => post('/scope', body),
      evidence: {
        list: () => get('/evidence'),
        pin: (sourceSeq) => post('/evidence', { source_seq: sourceSeq }).then(done),
      },
      followups: (body) => post('/followups', body),
      found: () => get('/found'),
    },
    applications: {
      list: () => get('/applications'),
      create: (body) => post('/applications', body).then(done),
      pecl: (applicationId, itemIndex) => post(`${app(applicationId)}/pecl`, { item_index: itemIndex }).then(done),
      consent: (applicationId, uttId) => post(`${app(applicationId)}/consent`, { utt_id: uttId }).then(done),
      submit: (applicationId, idempotencyKey) =>
        post(`${app(applicationId)}/submit`, { idempotency_key: idempotencyKey }).then(done),
      withdraw: (applicationId) => post(`${app(applicationId)}/withdraw`).then(done),
    },
    review: {
      debrief: () => get('/debrief'),
      actorQa: () => get('/actor-qa'),
      voiceStats: () => get('/voice-stats'),
      grade: () => post('/grade'),
    },
  }
}

export function createClient(http: Http = request): AppClient {
  return {
    health: () => http('GET', '/health'),
    scenarios: () => http('GET', '/scenarios'),
    reference: () => http('GET', '/reference'),
    createSession: (body) => http('POST', '/sessions', body),
    async getSession(sessionId) {
      try {
        return { kind: 'found', session: await http<Session>('GET', `/sessions/${encodeURIComponent(sessionId)}`) }
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return { kind: 'gone', message: err.message }
        throw err
      }
    },
    session: (sessionId) => sessionClient(http, sessionId),
  }
}

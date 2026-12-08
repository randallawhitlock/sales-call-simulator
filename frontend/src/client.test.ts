import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type Utterance } from './api.ts'
import { createClient } from './client.ts'

const utt = (utt_id: string, speaker: Utterance['speaker'], text: string): Utterance => ({
  utt_id,
  speaker,
  channel: 'text',
  text,
  heard_text: text,
  t_ms: 0,
})

interface Seen {
  method: string
  url: string
  body: unknown
}

/** Stubs fetch with one reply and records what was asked. */
function reply(body: unknown, status = 200): Seen[] {
  const seen: Seen[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      seen.push({ method: init?.method ?? 'GET', url, body: init?.body === undefined ? undefined : JSON.parse(String(init.body)) })
      return new Response(typeof body === 'string' ? body : JSON.stringify(body), { status })
    }),
  )
  return seen
}

const session = () => createClient().session('s-1')

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('turn', () => {
  it('maps a reply to answered and sends the caller-owned id', async () => {
    const seen = reply({ learner: utt('u1', 'learner', 'Hi'), customer: utt('u2', 'customer', 'Hello') })
    const out = await session().call.turn('turn-abc', 'Hi')
    expect(out).toEqual({ kind: 'answered', learner: utt('u1', 'learner', 'Hi'), customer: utt('u2', 'customer', 'Hello') })
    expect(seen).toEqual([{ method: 'POST', url: '/api/sessions/s-1/turns', body: { client_utt_id: 'turn-abc', text: 'Hi' } }])
  })

  it('maps a null customer to dropped', async () => {
    reply({ learner: utt('u1', 'learner', 'Hi'), customer: null })
    expect(await session().call.turn('t', 'Hi')).toEqual({ kind: 'dropped', learner: utt('u1', 'learner', 'Hi') })
  })

  it('maps a 502 to saved-no-reply with the server message', async () => {
    reply({ detail: 'The customer could not answer' }, 502)
    expect(await session().call.turn('t', 'Hi')).toEqual({ kind: 'saved-no-reply', error: 'The customer could not answer' })
  })

  it('throws any other failure as an ApiError with its status', async () => {
    reply({ detail: 'busy' }, 409)
    await expect(session().call.turn('t', 'Hi')).rejects.toMatchObject({ status: 409, message: 'busy' })
    reply('Internal Server Error', 500)
    const err = await session().call.turn('t', 'Hi').catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect((err as ApiError).status).toBe(500)
  })
})

describe('getSession', () => {
  it('returns gone on a 404, with the server message', async () => {
    const seen = reply({ detail: 'session not found' }, 404)
    expect(await createClient().getSession('s 1')).toEqual({ kind: 'gone', message: 'session not found' })
    expect(seen[0]?.url).toBe('/api/sessions/s%201')
  })

  it('returns the session when found, and throws other failures', async () => {
    reply({ session_id: 's-1' })
    expect(await createClient().getSession('s-1')).toEqual({ kind: 'found', session: { session_id: 's-1' } })
    reply({ detail: 'restarting' }, 503)
    await expect(createClient().getSession('s-1')).rejects.toMatchObject({ status: 503 })
  })
})

describe('endpoints', () => {
  it('returns a research lookup as Logged', async () => {
    const seen = reply({ event_seq: 7, result: [{ plan_id: 'p1' }] })
    expect(await session().research.plans('00042')).toEqual({ event_seq: 7, result: [{ plan_id: 'p1' }] })
    expect(seen[0]).toMatchObject({ method: 'GET', url: '/api/sessions/s-1/research/plans?zip=00042' })
  })

  it('hits the right method, path and body for each kind of operation', async () => {
    const seen = reply({})
    const c = session()
    await c.call.hold(true)
    await c.record.saveSection('pharmacy', { pharmacy_id: 'x' })
    await c.record.evidence.pin(4)
    await c.applications.submit('app-1', 'submit-key')
    await c.applications.withdraw('app-1')
    await c.research.documents('plan-9')
    await c.research.providerNetwork({ practice_id: 'pr', plan_id: 'pl', year: 2027 })
    await createClient().createSession({ scenario_id: 'scenario-101', retry_of: 's-0' })
    expect(seen).toEqual([
      { method: 'POST', url: '/api/sessions/s-1/hold', body: { on: true } },
      { method: 'PUT', url: '/api/sessions/s-1/record/pharmacy', body: { pharmacy_id: 'x' } },
      { method: 'POST', url: '/api/sessions/s-1/evidence', body: { source_seq: 4 } },
      { method: 'POST', url: '/api/sessions/s-1/applications/app-1/submit', body: { idempotency_key: 'submit-key' } },
      { method: 'POST', url: '/api/sessions/s-1/applications/app-1/withdraw', body: undefined },
      { method: 'GET', url: '/api/sessions/s-1/documents?plan_id=plan-9', body: undefined },
      { method: 'GET', url: '/api/sessions/s-1/research/providers/network?practice_id=pr&plan_id=pl&year=2027', body: undefined },
      { method: 'POST', url: '/api/sessions', body: { scenario_id: 'scenario-101', retry_of: 's-0' } },
    ])
  })
})

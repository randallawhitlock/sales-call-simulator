// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useCallback, useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type ActorQa, type ConsistencyFlag, type CriterionResult, type Debrief, type Session, type Utterance } from '../api.ts'
import { ClientContext } from '../ClientContext.tsx'
import type { SessionClient } from '../client.ts'
import { callContext } from '../test/callContext.ts'
import { fakeClient, fakeSessionClient } from '../test/fakeClient.ts'
import { CallContext } from './context.tsx'
import { Review } from './Review.tsx'
import { mergeTranscript } from './transport.ts'

const utt = (utt_id: string, speaker: Utterance['speaker'], text: string): Utterance => ({
  utt_id,
  speaker,
  channel: 'text',
  text,
  heard_text: text,
  t_ms: 0,
})

const criterion = (over: Partial<CriterionResult>): CriterionResult => ({
  criterion_id: 'disc-doctors',
  dimension: 'discovery',
  title: 'Asked which doctors the customer must keep',
  method: 'judged',
  points: 3,
  earned: 3,
  status: 'pass',
  critical: false,
  detail: 'You asked about her doctors and which office she visits.',
  evidence: [{ utt_id: 'u0001', speaker: 'learner', quote: 'which doctors do you see', verified: true, problem: null }],
  event_seqs: [],
  rules: [],
  ...over,
})

const debrief = (over: Partial<Debrief> = {}): Debrief => ({
  session_id: 's-test',
  scenario_id: 'scenario-101',
  criteria: [
    criterion({}),
    criterion({
      criterion_id: 'ver-claims',
      dimension: 'verification',
      title: 'Coverage claims were backed by a lookup',
      method: 'hybrid',
      points: 2,
      earned: 0,
      status: 'fail',
      critical: true,
      detail: 'Said before any lookup showed it: Priya Raman is in network on Maple Choice PPO.',
      evidence: [{ utt_id: 'u0002', speaker: 'learner', quote: 'is in network', verified: true, problem: null }],
      rules: [
        {
          rule_id: 'R-ACCURATE',
          title: 'Accurate information',
          authority: 'regulatory',
          citation: '42 CFR 422.2262',
          status: 'unverified',
          verified_as_of: null,
        },
      ],
    }),
    criterion({
      criterion_id: 'com-plain',
      dimension: 'communication',
      title: 'Used plain language',
      status: 'review_required',
      earned: null,
      points: 4,
      detail: 'Needs review: the quote isn’t in that line.',
      evidence: [{ utt_id: 'u0001', speaker: 'learner', quote: 'does that make sense', verified: false, problem: "the quote isn't in that line" }],
    }),
  ],
  dimensions: [
    { dimension: 'discovery', weight: 15, earned: 3, possible: 3 },
    { dimension: 'verification', weight: 20, earned: 0, possible: 2 },
    { dimension: 'communication', weight: 10, earned: 0, possible: 0 },
  ],
  earned: 3,
  possible: 5,
  score: 60,
  complete: false,
  critical_findings: ['ver-claims'],
  focus: ['ver-claims'],
  judge: { status: 'done', name: 'claude:test', prompt_version: 'judge-1', graded_at: '2026-11-12T16:00:00Z', error: null, runs_left: 4 },
  ...over,
})

const TRANSCRIPT = [utt('u0001', 'learner', 'Hello, which doctors do you see?'), utt('u0002', 'learner', 'Dr. Raman is in network.')]

function Harness({ initial, client, onRetry }: { initial: Utterance[]; client: SessionClient; onRetry?: (s: Session) => void }) {
  const [transcript, setTranscript] = useState(initial)
  const syncTranscript = useCallback((lines: Utterance[]) => setTranscript((prev) => mergeTranscript(prev, lines)), [])
  const value = callContext({
    session: { session_id: 's-test', scenario_id: 'scenario-101' } as Session,
    base: '/sessions/s-test',
    client,
    live: false,
    transcript,
    syncTranscript,
  })
  return (
    <CallContext.Provider value={value}>
      <Review onRetry={onRetry} />
    </CallContext.Provider>
  )
}

interface Served {
  debrief?: () => Debrief
  grade?: () => Debrief
  actorQa?: () => ActorQa
}

/** A fake session client with spies on the operations Review calls. */
function serve(ops: Served) {
  const spies = {
    debrief: vi.fn(async () => ops.debrief!()),
    grade: vi.fn(async () => ops.grade!()),
    actorQa: vi.fn(async () => ops.actorQa?.() ?? { session_id: 's-test', actor: null, prompt_version: null, flags: [] }),
    transcript: vi.fn(async () => TRANSCRIPT),
  }
  const client = fakeSessionClient({
    call: { transcript: spies.transcript },
    review: { debrief: spies.debrief, grade: spies.grade, actorQa: spies.actorQa },
  })
  return { client, ...spies }
}

afterEach(() => {
  cleanup()
})

describe('Review', () => {
  it('shows the transcript the server graded, including a line the call screen missed', async () => {
    const fake = serve({ debrief: () => debrief() })
    render(<Harness initial={[TRANSCRIPT[0]!]} client={fake.client} />)

    await waitFor(() => expect(screen.getByText('Dr. Raman is in network.')).toBeTruthy())
    await new Promise((r) => setTimeout(r, 50))
    expect(fake.transcript).toHaveBeenCalledTimes(1)
  })

  it('shows the score, critical findings, evidence and rule cites', async () => {
    const fake = serve({ debrief: () => debrief() })
    render(<Harness initial={TRANSCRIPT} client={fake.client} />)

    await waitFor(() => expect(screen.getByText('60 / 100 so far')).toBeTruthy())
    expect(screen.getByText('incomplete')).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Critical findings' })).toBeTruthy()
    expect(screen.getAllByText('Coverage claims were backed by a lookup').length).toBeGreaterThan(1)
    expect(screen.getByText('“which doctors do you see”', { exact: false })).toBeTruthy()
    expect(screen.getByText(/quote not found/)).toBeTruthy()
    expect(screen.getByText('needs review')).toBeTruthy()
    expect(screen.getByText(/R-ACCURATE Accurate information/)).toBeTruthy()
    expect(screen.getByText('unverified rule')).toBeTruthy()
  })

  it('runs the judge once when the call has not been graded yet', async () => {
    const fake = serve({
      debrief: () => debrief({ judge: { status: 'pending', name: 'claude:test', prompt_version: null, graded_at: null, error: null, runs_left: 5 } }),
      grade: () => debrief({ score: 100, complete: true, critical_findings: [], focus: [] }),
    })
    render(<Harness initial={TRANSCRIPT} client={fake.client} />)

    await waitFor(() => expect(screen.getByText('100 / 100')).toBeTruthy())
    expect(fake.grade).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('Critical findings')).toBeNull()
  })

  it('offers to grade again when the judge failed', async () => {
    const failed = debrief({ judge: { status: 'failed', name: 'claude:test', prompt_version: null, graded_at: null, error: 'overloaded', runs_left: 4 } })
    const fake = serve({
      debrief: () => debrief({ judge: { ...failed.judge, status: 'pending', error: null } }),
      grade: () => (fake.grade.mock.calls.length > 1 ? debrief() : failed),
    })
    render(<Harness initial={TRANSCRIPT} client={fake.client} />)

    const again = await screen.findByRole('button', { name: 'Grade again' })
    expect(screen.getByText(/couldn't grade the conversation: overloaded/)).toBeTruthy()
    fireEvent.click(again)
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Grade again' })).toBeNull())
    expect(fake.grade).toHaveBeenCalledTimes(2)
  })

  it('offers to grade again when the grading request itself fails', async () => {
    const pending = debrief({ judge: { status: 'pending', name: 'claude:test', prompt_version: null, graded_at: null, error: null, runs_left: 5 } })
    let attempts = 0
    const fake = serve({ debrief: () => pending })
    fake.grade.mockImplementation(async () => {
      attempts += 1
      if (attempts === 1) throw new ApiError(504, 'HTTP 504')
      return debrief({ score: 100, complete: true, critical_findings: [], focus: [] })
    })
    render(<Harness initial={TRANSCRIPT} client={fake.client} />)

    const again = await screen.findByRole('button', { name: 'Grade again' })
    expect(screen.getByText(/couldn't grade the conversation: HTTP 504/)).toBeTruthy()
    expect(screen.queryByText(/is grading the conversation/)).toBeNull()
    fireEvent.click(again)
    await waitFor(() => expect(screen.getByText('100 / 100')).toBeTruthy())
    expect(screen.queryByRole('button', { name: 'Grade again' })).toBeNull()
    expect(attempts).toBe(2)
  })

  it('stops offering when the call has no grading runs left', async () => {
    const fake = serve({
      debrief: () =>
        debrief({ judge: { status: 'failed', name: 'claude:test', prompt_version: null, graded_at: null, error: 'overloaded', runs_left: 0 } }),
    })
    render(<Harness initial={TRANSCRIPT} client={fake.client} />)

    await waitFor(() => expect(screen.getByText(/no grading runs left/)).toBeTruthy())
    expect(screen.queryByRole('button', { name: 'Grade again' })).toBeNull()
  })

  it('says so when no judge is configured', async () => {
    const fake = serve({ debrief: () => debrief({ judge: { status: 'off', name: null, prompt_version: null, graded_at: null, error: null, runs_left: 5 } }) })
    render(<Harness initial={TRANSCRIPT} client={fake.client} />)

    await waitFor(() => expect(screen.getByText(/No AI judge is configured/)).toBeTruthy())
  })

  it('starts a targeted retry of the same case', async () => {
    const retrySession = { session_id: 's-retry', scenario_id: 'scenario-101', status: 'created' } as Session
    const fake = serve({ debrief: () => debrief() })
    const createSession = vi.fn(async (_body: { scenario_id: string; retry_of?: string; channel?: Session['channel'] }) => retrySession)
    const onRetry = vi.fn()
    render(
      <ClientContext.Provider value={fakeClient({ createSession })}>
        <Harness initial={TRANSCRIPT} client={fake.client} onRetry={onRetry} />
      </ClientContext.Provider>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Retry this call' }))
    await waitFor(() => expect(onRetry).toHaveBeenCalledWith(retrySession))
    expect(createSession).toHaveBeenCalledWith({ scenario_id: 'scenario-101', retry_of: 's-test', channel: undefined })
    expect(screen.getByText('Work on these next time:')).toBeTruthy()
  })

  it('highlights the cited line in the transcript', async () => {
    const fake = serve({ debrief: () => debrief() })
    const { container } = render(<Harness initial={TRANSCRIPT} client={fake.client} />)

    fireEvent.click((await screen.findAllByRole('button', { name: 'u0002' }))[0]!)
    expect(container.querySelector('#line-u0002')?.className).toContain('picked')
  })

  it('lists what the AI customer made up, marked as not scored', async () => {
    const flag: ConsistencyFlag = { utt_id: 'u0004', kind: 'drug', said: 'lisinopril', text: 'They added lisinopril.' }
    const fake = serve({
      debrief: () => debrief(),
      actorQa: () => ({ session_id: 's-test', actor: 'scripted', prompt_version: 'v', flags: [flag] }),
    })
    render(<Harness initial={[]} client={fake.client} />)

    await waitFor(() => expect(screen.getByText('AI customer check')).toBeTruthy())
    expect(screen.getByText(/Not part of your score/)).toBeTruthy()
    expect(screen.getByText('“lisinopril”', { exact: false })).toBeTruthy()
  })
})

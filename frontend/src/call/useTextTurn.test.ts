// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Utterance } from '../api.ts'
import { fakeSessionClient } from '../test/fakeClient.ts'
import type { TurnResult } from '../client.ts'
import { useTextTurn } from './useTextTurn.ts'

const line = (utt_id: string, speaker: Utterance['speaker'], text: string): Utterance => ({
  utt_id,
  speaker,
  channel: 'text',
  text,
  heard_text: text,
  interrupted: false,
  t_ms: 0,
})

const LEARNER = line('u0001', 'learner', 'Hello')
const CUSTOMER = line('u0002', 'customer', 'Hi there')

function setup(turn: (id: string, text: string) => Promise<TurnResult>, transcript: Utterance[] = []) {
  const sync = vi.fn<(lines: Utterance[]) => void>()
  const turnMock = vi.fn(turn)
  const client = fakeSessionClient({ call: { turn: turnMock, transcript: async () => transcript } })
  const hook = renderHook(() => useTextTurn({ client, sessionId: 's-1', customer: 'Ada', turnPending: false, sync }))
  return { ...hook, sync, turnMock }
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
})

describe('useTextTurn', () => {
  it('sends a line, syncs both sides and forgets the sent turn', async () => {
    const { result, sync, turnMock } = setup(async () => ({ kind: 'answered', learner: LEARNER, customer: CUSTOMER }))
    act(() => result.current.send('Hello'))
    expect(result.current.state).toEqual({ kind: 'sending' })
    expect(result.current.busy).toBe(true)
    await waitFor(() => expect(result.current.state).toEqual({ kind: 'idle', note: null }))
    expect(sync).toHaveBeenCalledWith([LEARNER, CUSTOMER])
    expect(turnMock.mock.calls[0]![1]).toBe('Hello')
    expect(window.sessionStorage.getItem('sent-turn:s-1')).toBeNull()
  })

  it('keeps the saved line and offers Retry when the reply failed (502)', async () => {
    const { result, sync } = setup(async () => ({ kind: 'saved-no-reply', error: 'Ada went quiet' }), [LEARNER])
    act(() => result.current.send('Hello'))
    await waitFor(() => expect(result.current.state.kind).toBe('failed'))
    expect(result.current.state).toMatchObject({ error: 'Ada went quiet', text: 'Hello' })
    expect(result.current.busy).toBe(false)
    expect(sync).toHaveBeenCalledWith([LEARNER])
    const kept = JSON.parse(window.sessionStorage.getItem('sent-turn:s-1') ?? 'null') as { text: string }
    expect(kept.text).toBe('Hello')
  })

  it('reports a dropped reply', async () => {
    const { result, sync } = setup(async () => ({ kind: 'dropped', learner: LEARNER }))
    act(() => result.current.send('Hello'))
    await waitFor(() => expect(result.current.state).toEqual({ kind: 'dropped' }))
    expect(sync).toHaveBeenCalledWith([LEARNER])
    expect(window.sessionStorage.getItem('sent-turn:s-1')).toBeNull()
  })

  it('retries a failed line under the same id', async () => {
    let calls = 0
    const { result, turnMock } = setup(async () => {
      calls += 1
      if (calls === 1) throw new Error('network down')
      return { kind: 'answered', learner: LEARNER, customer: CUSTOMER }
    })
    act(() => result.current.send('Hello'))
    await waitFor(() => expect(result.current.state.kind).toBe('failed'))
    act(() => result.current.retry())
    await waitFor(() => expect(result.current.state).toEqual({ kind: 'idle', note: null }))
    expect(turnMock).toHaveBeenCalledTimes(2)
    expect(turnMock.mock.calls[1]).toEqual(turnMock.mock.calls[0])
  })
})

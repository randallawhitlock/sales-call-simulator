// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApplicationView, DocumentSummary, DocumentView, Utterance } from '../api.ts'
import { callContext } from '../test/callContext.ts'
import { fakeSessionClient, type SessionOverrides } from '../test/fakeClient.ts'
import { ApplicationTab } from './ApplicationTab.tsx'
import { CallContext, type CallContextValue } from './context.tsx'

const view = (marks: Record<string, number> = {}, consent: string | null = null): ApplicationView => ({
  application: {
    application_id: 'app-1',
    fields: {
      plan_id: 'plan-1',
      applicant_name: 'Ada Lane',
      residence_zip: '00042',
      mailing_zip: null,
      pcp_practice_id: null,
      effective_date: '2027-01-01',
    },
    status: 'draft',
    submitted_seq: null,
    pecl_marks: marks,
    consent_utt_id: consent,
  },
  warnings: [],
})

const PECL_SUMMARY: DocumentSummary = {
  document_id: 'doc-pecl',
  kind: 'pre_enrollment_checklist',
  title: 'Pre-Enrollment Checklist',
  plan_id: 'plan-1',
  plan_year: 2027,
}

const PECL_DOC: DocumentView = {
  ...PECL_SUMMARY,
  watermark: 'Training',
  body_markdown: '',
  checklist_items: ['Premium explained', 'Network explained'],
}

const YES: Utterance = { utt_id: 'u0007', speaker: 'customer', channel: 'text', text: 'Yes', heard_text: 'Yes', t_ms: 0 }

function setup(applications: ApplicationView[], over: SessionOverrides = {}, ctx: Partial<CallContextValue> = {}) {
  const client = fakeSessionClient({
    research: { documents: async () => [PECL_SUMMARY], document: async () => ({ event_seq: 5, result: PECL_DOC }) },
    ...over,
  })
  const ui = () => (
    <CallContext.Provider value={callContext({ client, applications, ...ctx })}>
      <ApplicationTab />
    </CallContext.Provider>
  )
  return { client, ui }
}

beforeEach(() => {
  window.sessionStorage.clear()
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('Application card', () => {
  it('opens the checklist and marks an item', async () => {
    const pecl = vi.fn(async () => {})
    const refreshApplications = vi.fn(async () => {})
    const { ui } = setup([view()], { applications: { pecl } }, { refreshApplications })
    render(ui())
    fireEvent.click(screen.getByRole('button', { name: 'Open checklist' }))
    fireEvent.click(await screen.findByLabelText('Network explained'))
    await waitFor(() => expect(pecl).toHaveBeenCalledWith('app-1', 1))
    await waitFor(() => expect(refreshApplications).toHaveBeenCalled())
  })

  it('cites the picked line as Consent', async () => {
    const consent = vi.fn(async () => {})
    const { ui } = setup([view()], { applications: { consent } }, { source: YES })
    render(ui())
    fireEvent.click(screen.getByRole('button', { name: 'Use u0007 as consent' }))
    await waitFor(() => expect(consent).toHaveBeenCalledWith('app-1', 'u0007'))
  })

  it('sends one idempotency key on every submit, including after a reload', async () => {
    const submit = vi.fn(async () => {})
    const { ui } = setup([view()], { applications: { submit } })
    const first = render(ui())
    const button = screen.getByRole('button', { name: 'Submit application' })
    fireEvent.click(button)
    await waitFor(() => expect(submit).toHaveBeenCalledTimes(1))
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(button)
    await waitFor(() => expect(submit).toHaveBeenCalledTimes(2))

    first.unmount()
    render(ui())
    fireEvent.click(screen.getByRole('button', { name: 'Submit application' }))
    await waitFor(() => expect(submit).toHaveBeenCalledTimes(3))

    const keys = submit.mock.calls.map((call) => (call as unknown as [string, string])[1])
    expect(new Set(keys).size).toBe(1)
    expect(keys[0]).toMatch(/^[A-Za-z0-9_-]{8,64}$/)
    expect(window.sessionStorage.getItem('submit-key:s-1:app-1')).toBe(keys[0])
  })

  it('still submits, and retries with the same key, when the browser refuses storage', async () => {
    const refused = (): never => {
      throw new DOMException('storage is disabled', 'SecurityError')
    }
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(refused)
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(refused)
    const submit = vi.fn().mockRejectedValueOnce(new Error('network down')).mockResolvedValue(undefined)
    const { ui } = setup([view()], { applications: { submit } })
    render(ui())
    const button = screen.getByRole('button', { name: 'Submit application' })
    fireEvent.click(button)
    await waitFor(() => expect(submit).toHaveBeenCalledTimes(1))
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(button)
    await waitFor(() => expect(submit).toHaveBeenCalledTimes(2))

    const keys = submit.mock.calls.map((call) => (call as unknown as [string, string])[1])
    expect(keys[1]).toBe(keys[0])
    expect(keys[0]).toMatch(/^[A-Za-z0-9_-]{8,64}$/)
  })

  it('withdraws', async () => {
    const withdraw = vi.fn(async () => {})
    const { ui } = setup([view()], { applications: { withdraw } })
    render(ui())
    fireEvent.click(screen.getByRole('button', { name: 'Withdraw' }))
    await waitFor(() => expect(withdraw).toHaveBeenCalledWith('app-1'))
  })

  it('after a reload shows saved marks and waits for the learner to reopen the checklist', async () => {
    const documents = vi.fn(async () => [PECL_SUMMARY])
    const document = vi.fn(async () => ({ event_seq: 5, result: PECL_DOC }))
    const { ui } = setup([view({ '0': 3 })], { research: { documents, document } })
    render(ui())
    expect(screen.getByText('1 checklist item reviewed.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Open checklist' })).toBeNull()
    expect(documents).not.toHaveBeenCalled()
    expect(document).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Reopen checklist' }))
    const first = await screen.findByLabelText('Premium explained')
    expect((first as HTMLInputElement).checked).toBe(true)
    expect(document).toHaveBeenCalledTimes(1)
  })
})

import { useState } from 'react'
import { clientId, type Application } from '../api.ts'
import { useAction } from '../util.ts'
import { useCall } from './context.tsx'

export interface ApplicationFlow {
  /** The checklist text, once the learner opens it in this page load. Null after a reload. */
  items: string[] | null
  busy: boolean
  error: string | null
  openChecklist(): void
  mark(itemIndex: number): void
  citeConsent(): void
  submit(): void
  withdraw(): void
}

const submitKeyName = (sessionId: string, applicationId: string): string => `submit-key:${sessionId}:${applicationId}`

/** One key per application, kept across reloads so a retried submit is the same submit. */
function submitKey(sessionId: string, applicationId: string): string {
  const name = submitKeyName(sessionId, applicationId)
  const saved = window.sessionStorage.getItem(name)
  if (saved) return saved
  const key = clientId('submit')
  window.sessionStorage.setItem(name, key)
  return key
}

/**
 * The learner's actions on one Application: open the checklist, mark an item, cite consent,
 * submit, withdraw. Opening the checklist logs a document event the PECL check grades, so it
 * only happens on the learner's click, never to restore the screen after a reload.
 */
export function useApplication(app: Application): ApplicationFlow {
  const { client, session, source, refreshApplications, notify } = useCall()
  const [items, setItems] = useState<string[] | null>(null)
  const { busy, error, run } = useAction()
  const id = app.application_id

  const act = (fn: () => Promise<unknown>, message: string): void =>
    void run(async () => {
      await fn()
      await refreshApplications()
      notify(message)
    })

  return {
    items,
    busy,
    error,
    openChecklist: () =>
      void run(async () => {
        const docs = await client.research.documents(app.fields.plan_id)
        const pecl = docs.find((d) => d.kind === 'pre_enrollment_checklist')
        if (!pecl) throw new Error('No checklist for this plan')
        setItems((await client.research.document(pecl.document_id)).result.checklist_items)
      }),
    mark: (itemIndex) => act(() => client.applications.pecl(id, itemIndex), `Checklist item ${itemIndex + 1} reviewed`),
    citeConsent: () => {
      if (source) act(() => client.applications.consent(id, source.utt_id), `Consent cites ${source.utt_id}`)
    },
    submit: () => act(() => client.applications.submit(id, submitKey(session.session_id, id)), 'Application submitted'),
    withdraw: () => act(() => client.applications.withdraw(id), 'Application withdrawn'),
  }
}

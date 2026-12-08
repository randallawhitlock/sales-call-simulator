// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CustomerRecord } from '../api.ts'
import type { RecordSection } from '../client.ts'
import { callContext } from '../test/callContext.ts'
import { fakeSessionClient } from '../test/fakeClient.ts'
import { CallContext, type CallContextValue } from './context.tsx'
import { PharmacySection } from './RecordPane.tsx'

const RECORD: CustomerRecord = {
  doctors: null,
  drugs: null,
  pharmacy: { pharmacy_id: 'alder-family-rx', name_reported: 'Alder Family', source_utt_id: 'u0004' },
  coverage: null,
  contact: null,
  notes: null,
  disposition: null,
  saved_seq: { pharmacy: 12 },
}

const SEEN: CallContextValue['seen'] = {
  plans: [],
  providers: [],
  drugs: [],
  pharmacies: [
    {
      pharmacy_id: 'alder-family-rx',
      name: 'Alder Family Pharmacy',
      mail_order: false,
      location: { location_id: 'x', name: 'Northside Plaza', address: '402 Birch Avenue', city: 'Northside', zip: '00041' },
    },
  ],
}

afterEach(() => {
  cleanup()
})

describe('PharmacySection', () => {
  it('keeps the saved citation when the section is edited and saved again', async () => {
    const saveSection = vi.fn(async (_section: RecordSection, _body: unknown) => {})
    const client = fakeSessionClient({ record: { saveSection } })
    render(
      <CallContext.Provider value={callContext({ client, record: RECORD, seen: SEEN })}>
        <PharmacySection />
      </CallContext.Provider>,
    )

    expect(screen.getByRole('button', { name: /Cited u0004/ })).toBeTruthy()
    fireEvent.change(screen.getByLabelText('As the customer said it'), { target: { value: 'Alder Family Rx' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(saveSection).toHaveBeenCalledTimes(1))
    expect(saveSection).toHaveBeenCalledWith('pharmacy', {
      pharmacy_id: 'alder-family-rx',
      name_reported: 'Alder Family Rx',
      source_utt_id: 'u0004',
    })
  })
})

import { ErrorNote, Field } from '../ui.tsx'
import { useAction } from '../util.ts'
import { useCall } from './context.tsx'

/** Plans the learner has found. Offers the ZIP search when none are loaded yet. */
export function PlanSelect({ value, onChange, label = 'Plan' }: { value: string; onChange: (id: string) => void; label?: string }) {
  const { seen } = useCall()
  if (seen.plans.length === 0) return <LoadPlans />
  return (
    <Field label={label}>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose a plan</option>
        {seen.plans.map((p) => (
          <option key={p.plan_id} value={p.plan_id}>
            {p.name}
          </option>
        ))}
      </select>
    </Field>
  )
}

function LoadPlans() {
  const { client, session, live, remember } = useCall()
  const { busy, error, run } = useAction()
  return (
    <div className="field">
      <button
        type="button"
        className="small"
        disabled={!live || busy}
        onClick={() =>
          void run(async () => {
            const res = await client.research.plans(session.crm_seed.zip)
            remember({ plans: res.result })
          })
        }
      >
        Load plans for ZIP {session.crm_seed.zip}
      </button>
      <ErrorNote error={error} />
    </div>
  )
}

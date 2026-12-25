import { useNavigate } from 'react-router-dom'
import { RunStatusCard } from '../components/RunStatus'

export function HomePage() {
  const navigate = useNavigate()
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--kt-space-5)' }}>
      <RunStatusCard />
      <form
        className="kt-card kt-form"
        onSubmit={(event) => {
          event.preventDefault()
          navigate(`/pipeline/lessons/${new FormData(event.currentTarget).get('lesson')}`)
        }}
      >
        <div className="kt-field" style={{ maxWidth: '16rem' }}>
          <label htmlFor="lesson">שיעור לפי מספר</label>
          <input id="lesson" name="lesson" type="number" min={1} required />
        </div>
        <div className="kt-form-actions">
          <button type="submit" className="kt-btn">
            פתיחה
          </button>
        </div>
      </form>
    </div>
  )
}

import { useEffect, useState } from 'react'
import { fetchChatSummary, fetchReps } from '../api'
import { Button } from './ui/Button'
import { EmptyState } from './ui/EmptyState'

const DEFAULT_QUESTION = "Summarize what needs the manager's attention this week, in plain language."

const PLANNING_WINDOW_OPTIONS = [
  { label: 'Next 7 days', value: 7 },
  { label: 'Next 14 days', value: 14 },
]

const TIME_WINDOW_OPTIONS = [
  { label: 'Last 30 days', value: 30 },
  { label: 'Last 90 days', value: 90 },
  { label: 'Last 180 days', value: 180 },
]

export function ChatSummary() {
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [repNames, setRepNames] = useState<string[]>([])
  const [rep, setRep] = useState<string>('all')
  const [planningDays, setPlanningDays] = useState(7)
  const [lookbackDays, setLookbackDays] = useState(90)

  useEffect(() => {
    fetchReps()
      .then((reps) => setRepNames(reps.map((r) => r.name)))
      .catch(() => setRepNames([]))
  }, [])

  function ask() {
    setLoading(true)
    setError(null)
    fetchChatSummary({
      question: question || undefined,
      rep: rep === 'all' ? undefined : rep,
      planningDays,
      lookbackDays,
    })
      .then((result) => setAnswer(result.answer))
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false))
  }

  return (
    <div className="dashboard chat-summary">
      <p className="dashboard-hint">
        Runs on a local model (Ollama) -- no account data leaves this machine.
      </p>

      <div className="sort-controls">
        <div className="sort-row">
          <label htmlFor="assistant-rep">Scope to rep</label>
          <select id="assistant-rep" value={rep} onChange={(e) => setRep(e.target.value)}>
            <option value="all">All Reps</option>
            {repNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>
        <div className="sort-row">
          <label htmlFor="assistant-planning">Planning window</label>
          <select
            id="assistant-planning"
            value={planningDays}
            onChange={(e) => setPlanningDays(Number(e.target.value))}
          >
            {PLANNING_WINDOW_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <label htmlFor="assistant-lookback">Performance window</label>
          <select
            id="assistant-lookback"
            value={lookbackDays}
            onChange={(e) => setLookbackDays(Number(e.target.value))}
          >
            {TIME_WINDOW_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="filters">
        <input
          type="text"
          placeholder={DEFAULT_QUESTION}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && ask()}
        />
        <Button variant="primary" onClick={ask} disabled={loading}>
          {loading ? 'Thinking...' : 'Ask'}
        </Button>
      </div>

      {error && <EmptyState tone="error" title={error} />}

      {/* Always on the page, so a screen reader reads each new answer (and
          only the answer) when it arrives. */}
      <div role="status" aria-live="polite">
        {answer && !error && <div className="chat-answer">{answer}</div>}
      </div>
    </div>
  )
}

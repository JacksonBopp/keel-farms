import { useState } from 'react'
import { fetchChatSummary } from '../api'

const DEFAULT_QUESTION = "Summarize what needs the manager's attention this week, in plain language."

export function ChatSummary() {
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  function ask(q?: string) {
    setLoading(true)
    setError(null)
    fetchChatSummary(q)
      .then((result) => setAnswer(result.answer))
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false))
  }

  return (
    <div className="dashboard chat-summary">
      <p className="dashboard-hint">
        Runs on a local model (Ollama) -- no account data leaves this machine.
      </p>

      <div className="filters">
        <input
          type="text"
          placeholder={DEFAULT_QUESTION}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && ask(question || undefined)}
        />
        <button className="ask-button" onClick={() => ask(question || undefined)} disabled={loading}>
          {loading ? 'Thinking...' : 'Ask'}
        </button>
      </div>

      {error && (
        <div className="dashboard-empty">
          <p>{error}</p>
        </div>
      )}

      {answer && !error && <div className="chat-answer">{answer}</div>}
    </div>
  )
}

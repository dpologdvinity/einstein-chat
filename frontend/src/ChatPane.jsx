import { useEffect, useRef, useState } from 'react'
import { BIRTH_YEAR } from './avatars.js'
import { PHOTOS, placement } from './photos.js'

const THOUGHTS = ['chalk squeaking…', 'consulting a thought experiment…', 'riding a beam of light…',
  'relighting the pipe…', 'checking the equations…', 'humming a little Mozart…']

function Thinking() {
  const [i, setI] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setI((n) => (n + 1) % THOUGHTS.length), 1800)
    return () => clearInterval(id)
  }, [])
  return <div className="bubble thinking">{THOUGHTS[i]}</div>
}

function KeyBanner() {
  return (
    <div className="key-banner" role="status">
      This demo runs on your own Gemini API key. Add it under “Gemini API key” in the sidebar
      (<a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer">get a free key</a>).
    </div>
  )
}

export default function ChatPane({ avatar, conversation, thinking, busy, error, onSend, initialDraft = '', onRewind, onEdit, onBranch,
  editTurn = null, onCancelEdit, keyMissing = false }) {
  const [draft, setDraft] = useState(initialDraft)
  // A send that failed after the user left and came back: put the text back in this (already mounted) composer.
  const [seed, setSeed] = useState(initialDraft)
  if (initialDraft !== seed) {
    setSeed(initialDraft)
    if (initialDraft) setDraft(initialDraft)
  }
  // Edit and Branch replace the composer's text, so ask before discarding what the user has typed.
  const keepsDraft = () => !draft.trim() || window.confirm('Discard what you have typed?')
  const bottomRef = useRef(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [conversation?.turns?.length, thinking])

  if (!conversation) {
    return (
      <main className="chat placeholder">
        <div className="photo-wall" aria-hidden="true">
          {PHOTOS.filter((ph) => ph.place).map((ph) => (
            <figure key={ph.src} className="polaroid" style={{ ...placement(ph.place), '--tilt': `${ph.r}deg` }}>
              <img src={ph.src} alt="" />
              <figcaption>{ph.caption}</figcaption>
            </figure>
          ))}
        </div>
        <div className="placeholder-card">
          {keyMissing && <KeyBanner />}
          <div className="big-eq">E = mc²</div>
          <h2>Guten Tag!</h2>
          <blockquote>“Imagination is more important than knowledge.”<cite>— A. Einstein, 1929</cite></blockquote>
          <p>Start a new conversation, or pick one from the shelf.</p>
        </div>
      </main>
    )
  }

  const disabled = conversation.ended || busy
  const setting = [conversation.year ? `${conversation.year}, age ${conversation.year - BIRTH_YEAR}` : 'Early 1955',
    conversation.role && `you are his ${conversation.role}`].filter(Boolean).join(' · ')

  function submit(e) {
    e.preventDefault()
    const text = draft.trim()
    if (!text || disabled) return
    setDraft('')
    onSend(text).then((ok) => {
      if (!ok) setDraft(text) // keep what the user typed if sending failed
    })
  }

  function onKeyDown(e) {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) submit(e) // 229: IME (Safari)
  }

  return (
    <main className="chat">
      <div className="setting-bar">{setting}</div>
      <div className="messages">
        {conversation.turns.length === 0 && (
          <p className="hint">Ask Einstein anything — about physics, music, politics, or life.</p>
        )}
        {conversation.turns.map((t, i) => (
          <div key={i} className={`msg ${t.role === 'user' ? 'user' : 'einstein'} ${editTurn !== null && i >= editTurn && !thinking ? 'replaced' : ''}`}>
            <div className="who">
              {t.role !== 'user' && <img className="avatar" src={avatar.src} style={{ objectPosition: avatar.pos }} alt="" />}
              {t.role === 'user' ? (conversation.role ? `You (${conversation.role})` : 'You') : 'Einstein'}
            </div>
            <div className="bubble">{t.content}</div>
            {t.role === 'user' && !busy && i < conversation.turns.length - (thinking ? 1 : 0) && (
              <div className="msg-actions">
                {!conversation.ended && (  /* ended conversations are read-only: they can only be branched */
                  <>
                    <button onClick={() => keepsDraft() && onEdit(i)} title="Edit this message: change it and resend; what follows is replaced when you send">Edit</button>
                    <button onClick={() => window.confirm('Remove this message and everything after it?') && onRewind(i)}
                      title="Rewind: remove this message and everything after it">Rewind</button>
                  </>
                )}
                <button onClick={() => keepsDraft() && onBranch(i)} title="Branch: a new conversation from just before this message">Branch</button>
              </div>
            )}
          </div>
        ))}
        {thinking && (
          <div className="msg einstein">
            <div className="who"><img className="avatar" src={avatar.src} style={{ objectPosition: avatar.pos }} alt="" />Einstein</div>
            <Thinking />
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {keyMissing && <KeyBanner />}
      {error && <div className="error" role="alert">{error}</div>}

      {conversation.ended ? (
        <div className="ended-banner">Einstein has ended this conversation. It is now read-only.</div>
      ) : null}

      {editTurn !== null && !busy && (
        <div className="edit-bar">
          Editing an earlier message: sending replaces it and everything after it.
          <button type="button" onClick={onCancelEdit}>Cancel</button>
        </div>
      )}
      <form className="composer" onSubmit={submit}>
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={conversation.ended ? 'This conversation has ended.' : 'Write to Einstein…'}
          disabled={disabled}
          rows={2}
          aria-label="Message to Einstein"
          maxLength={4000}
        />
        <button type="submit" disabled={disabled || !draft.trim()}>
          Send
        </button>
      </form>
    </main>
  )
}

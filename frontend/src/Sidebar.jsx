import { useEffect, useState } from 'react'
import * as api from './api.js'
import { AVATARS, BIRTH_YEAR } from './avatars.js'
import { PHOTOS } from './photos.js'

function formatDate(iso) {
  const d = new Date(iso)
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    // the year only when it isn't this year, so the hover actions fit beside the "ended" badge
    year: d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}


// A framed photograph on the shelf that changes every few seconds.
function ShelfFrame() {
  const [i, setI] = useState(0)
  useEffect(() => {
    const t = setInterval(() => setI((n) => (n + 1) % PHOTOS.length), 6000)
    return () => clearInterval(t)
  }, [])
  return (
    <figure className="shelf-frame" onClick={() => setI((n) => (n + 1) % PHOTOS.length)} title="Next photograph">
      <div className="frame-photo">
        {PHOTOS.map((ph, n) => <img key={ph.src} src={ph.src} alt={ph.caption} className={n === i ? 'shown' : ''} />)}
      </div>
      <figcaption>{PHOTOS[i].caption}</figcaption>
    </figure>
  )
}

// The same role always gets the same tint, so chats with your "student" self stand out from "journalist" ones.
function roleHue(role) {
  let h = 0
  for (const ch of role.toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) % 360
  return h
}

function ConvRow({ c, activeId, onSelect, onFavorite, onArchive, onDelete, onRename, onFolder, folders }) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(c.title)
  const setting = [c.year, c.role].filter(Boolean).join(' · ')
  const tint = c.role ? { '--tint': `hsla(${roleHue(c.role)}, 55%, 55%, 0.16)`, '--tint-solid': `hsl(${roleHue(c.role)}, 55%, 68%)` } : undefined
  function save(e) {
    e.preventDefault()
    const title = name.trim()
    if (title && title !== c.title) onRename(c, title)
    setEditing(false)
  }
  return (
    <li className="conv-row" style={tint}>
      {editing ? (
        <form className="conv-item rename-form" onSubmit={save}>
          <input autoFocus value={name} maxLength={80} aria-label="Conversation name" onChange={(e) => setName(e.target.value)}
            onBlur={save} onKeyDown={(e) => { if (e.key === 'Escape') { setName(c.title); setEditing(false) } }} />
        </form>
      ) : (
        <button className={`conv-item ${c.conversation_id === activeId ? 'active' : ''} ${c.role ? 'has-role' : ''}`}
          onClick={() => onSelect(c.conversation_id)}>
          <span className="conv-title">{c.title}</span>
          {setting && <span className="conv-setting">{setting}</span>}
          <span className="conv-meta">
            {formatDate(c.created_at)}
            {c.ended && <span className="badge">ended</span>}
          </span>
        </button>
      )}
      {!editing && (
        <span className="conv-actions">
          <button className={`act fav ${c.favorite ? 'on' : ''}`} onClick={() => onFavorite(c)}
            title={c.favorite ? 'Remove from favorites' : 'Add to favorites'}
            aria-label={c.favorite ? 'Remove from favorites' : 'Add to favorites'} aria-pressed={c.favorite}>
            {c.favorite ? '★' : '☆'}
          </button>
          <button className="act" onClick={() => { setName(c.title); setEditing(true) }} title="Rename" aria-label="Rename">✎</button>
          <button className="act" title={c.folder ? `In folder "${c.folder}": move` : 'Move to folder'} aria-label="Move to folder"
            onClick={() => {
              const hint = folders.length ? ` Existing: ${folders.join(', ')}.` : ''
              const folder = window.prompt(`Folder name (leave empty to take it out of a folder).${hint}`, c.folder)
              if (folder === null) return
              const name = folder.trim().slice(0, 40)  // the server's limit
              // "physics" goes into an existing "Physics" folder rather than making a second one
              onFolder(c, folders.find((f) => f.toLowerCase() === name.toLowerCase()) || name)
            }}>▤</button>
          <button className="act" onClick={() => onArchive(c)} title={c.archived ? 'Restore from archive' : 'Archive'}
            aria-label={c.archived ? 'Restore from archive' : 'Archive'}>{c.archived ? '⤒' : '⤓'}</button>
          <button className="act del" onClick={() => onDelete(c)} title="Delete" aria-label="Delete">✕</button>
        </span>
      )}
    </li>
  )
}

function ConvSection({ title, items, collapsible = false, ...rowProps }) {
  const [open, setOpen] = useState(true)
  if (items.length === 0) return null
  return (
    <section>
      {title && (collapsible
        ? <button className="conv-section folder-toggle" onClick={() => setOpen((v) => !v)} aria-expanded={open}>{open ? '▾' : '▸'} {title} ({items.length})</button>
        : <h3 className="conv-section">{title}</h3>)}
      {open && (
        <ul>
          {items.map((c) => <ConvRow key={c.conversation_id} c={c} {...rowProps} />)}
        </ul>
      )}
    </section>
  )
}

// 1955 itself is the default (early 1955, before his death on 18 April), so the list starts at 1954.
const YEARS = Array.from({ length: 1954 - 1895 + 1 }, (_, i) => 1954 - i)
const ROLES = ['student', 'friend', 'fellow physicist', 'journalist', 'neighbor in Princeton', 'child', 'colleague']

// Optional setting for a new conversation: the year it takes place in and who the user is to him.
function NewConversationForm({ onStart }) {
  const [year, setYear] = useState('')
  const [role, setRole] = useState('')
  return (
    <form className="new-form" onSubmit={(e) => { e.preventDefault(); onStart({ year: year ? Number(year) : null, role }) }}>
      <label>Year
        <select value={year} onChange={(e) => setYear(e.target.value)}>
          <option value="">1955 (default)</option>
          {YEARS.map((y) => <option key={y} value={y}>{y} (age {y - BIRTH_YEAR})</option>)}
        </select>
      </label>
      <label>You are his
        <input list="roles" value={role} maxLength={80} placeholder="optional, e.g. student" onChange={(e) => setRole(e.target.value)} />
        <datalist id="roles">{ROLES.map((r) => <option key={r} value={r} />)}</datalist>
      </label>
      <button type="submit" className="new-btn">Start</button>
    </form>
  )
}

// What the user has told Einstein about themselves; saved on the server and used in every conversation.
function NotesEditor({ onClose }) {
  const [notes, setNotes] = useState(null)
  const [status, setStatus] = useState('')
  // If loading fails, show the error rather than an empty box whose Save would overwrite the stored notes.
  useEffect(() => { api.getNotes().then((d) => setNotes(d.notes)).catch((e) => setStatus(`Could not load notes: ${e.message}`)) }, [])
  if (notes === null) return status ? <p className="notes-form" role="alert">{status}</p> : null
  return (
    <form className="notes-form" onSubmit={(e) => {
      e.preventDefault()
      api.saveNotes(notes).then(() => { setStatus('Saved'); setTimeout(onClose, 600) }).catch((err) => setStatus(err.message))
    }}>
      <textarea rows={5} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} aria-label="What Einstein knows about you"
        placeholder="e.g. My name is Sam. I study physics in Zurich." />
      <div className="notes-actions"><button type="submit">Save</button><span aria-live="polite">{status}</span></div>
    </form>
  )
}

// The visitor's own Gemini key for the public demo: kept in this browser only and sent with each message.
function KeyEditor({ onSaved }) {
  const [key, setKey] = useState(api.getGeminiKey())
  const [status, setStatus] = useState('')
  function store(value) {
    api.setGeminiKey(value.trim())
    setKey(value.trim())
    setStatus(value.trim() ? 'Saved' : 'Cleared')
    onSaved(Boolean(value.trim()))
  }
  return (
    <form className="notes-form key-form" onSubmit={(e) => { e.preventDefault(); store(key) }}>
      <input type="password" autoComplete="off" spellCheck={false} maxLength={200} value={key}
        onChange={(e) => setKey(e.target.value)} aria-label="Gemini API key" placeholder="Paste your Gemini API key" />
      <p className="key-note">
        Stored only in this browser and sent only with your messages; the server never saves it.{' '}
        <a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer">Get a free key</a>
      </p>
      <div className="notes-actions">
        <button type="submit">Save</button>
        <button type="button" onClick={() => store('')}>Clear</button>
        <span aria-live="polite">{status}</span>
      </div>
    </form>
  )
}

export default function Sidebar({ conversations, activeId, onSelect, onNew, avatar, onChooseAvatar,
  onFavorite, onArchive, onDelete, onRename, onFolder, needsKey = false, hasKey = false, onKeyChange }) {
  const [picking, setPicking] = useState(false)
  const [showArchive, setShowArchive] = useState(false)
  const [starting, setStarting] = useState(false)
  const [editingNotes, setEditingNotes] = useState(false)
  const [editingKey, setEditingKey] = useState(false)
  const archived = conversations.filter((c) => c.archived)
  const favorites = conversations.filter((c) => c.favorite && !c.archived)
  const folders = [...new Set(conversations.filter((c) => c.folder && !c.archived).map((c) => c.folder))].sort()
  const recent = conversations.filter((c) => !c.favorite && !c.archived && !c.folder)
  const rowProps = { activeId, onSelect, onFavorite, onArchive, onDelete, onRename, onFolder, folders }
  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <div className="profile">
          <button className="portrait-btn" onClick={() => setPicking((p) => !p)} title="Change Einstein's picture">
            <img className="portrait" src={avatar.src} style={{ objectPosition: avatar.pos }} alt="Albert Einstein" />
          </button>
          <div>
            <h1>Chat with Albert Einstein</h1>
          </div>
        </div>
        {picking && (
          <div className="avatar-picker">
            {AVATARS.map((a) => (
              <button
                key={a.id}
                className={`avatar-option ${a.id === avatar.id ? 'chosen' : ''}`}
                onClick={() => { onChooseAvatar(a.id); setPicking(false) }}
                title={a.label}
              >
                <img src={a.src} style={{ objectPosition: a.pos }} alt={a.label} />
              </button>
            ))}
          </div>
        )}
        <button className="new-btn" onClick={() => setStarting((v) => !v)}>
          {starting ? 'Cancel' : '+ New conversation'}
        </button>
        {starting && <NewConversationForm onStart={(settings) => { setStarting(false); onNew(settings) }} />}
        <button className="notes-btn" onClick={() => setEditingNotes((v) => !v)}>
          {editingNotes ? 'Close' : 'What he knows about you'}
        </button>
        {editingNotes && <NotesEditor onClose={() => setEditingNotes(false)} />}
        {needsKey && (
          <button className="notes-btn" onClick={() => setEditingKey((v) => !v)}>
            {editingKey ? 'Close' : `Gemini API key ${hasKey ? '✓' : '(needed)'}`}
          </button>
        )}
        {needsKey && editingKey && <KeyEditor onSaved={onKeyChange} />}
      </div>
      <div className="conv-list">
        {conversations.length === 0 && <p className="empty">No conversations yet.</p>}
        <ConvSection title="★ Favorites" items={favorites} {...rowProps} />
        {folders.map((f) => (
          <ConvSection key={f} title={`▤ ${f}`} collapsible
            items={conversations.filter((c) => c.folder === f && !c.favorite && !c.archived)} {...rowProps} />
        ))}
        <ConvSection title={favorites.length || folders.length ? 'Conversations' : null} items={recent} {...rowProps} />
        {archived.length > 0 && (
          <>
            <button className="archive-toggle" onClick={() => setShowArchive((v) => !v)}>
              {showArchive ? '▾' : '▸'} Archive ({archived.length})
            </button>
            {showArchive && <ConvSection items={archived} {...rowProps} />}
          </>
        )}
      </div>
      <ShelfFrame />
    </aside>
  )
}

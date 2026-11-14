import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from './api.js'
import Sidebar from './Sidebar.jsx'
import ChatPane from './ChatPane.jsx'
import { DEFAULT_AVATAR, avatarById } from './avatars.js'

export default function App() {
  const [conversations, setConversations] = useState([])
  const [active, setActive] = useState(null)
  const [pending, setPending] = useState(null) // { id, text } of the message awaiting a reply
  const [error, setError] = useState('')
  const [needsKey, setNeedsKey] = useState(false) // the public demo: visitors bring their own Gemini key
  const [hasKey, setHasKey] = useState(() => Boolean(api.getGeminiKey()))
  const [avatarId, setAvatarId] = useState(() => api.storage.get('einstein-avatar') || DEFAULT_AVATAR)
  const avatar = avatarById(avatarId)
  function chooseAvatar(id) {
    setAvatarId(id)
    api.storage.set('einstein-avatar', id)
  }

  const refreshList = useCallback(async () => {
    try {
      setConversations(await api.listConversations())
    } catch (e) {
      setError(`Could not load conversations: ${e.message}`)
    }
  }, [])

  useEffect(() => {
    api.getConfig().then((c) => setNeedsKey(c.needs_key)).catch(() => {}) // an older server has no config: no key
    api.listConversations()
      .then(setConversations)
      .catch((e) => setError(`Could not load conversations: ${e.message}`))
  }, [])

  const opening = useRef(null) // the chat clicked last, so a slower earlier load can't replace it
  async function openConversation(id) {
    setError('')
    opening.current = id
    try {
      const conv = await api.getConversation(id)
      if (opening.current !== id) return
      setDraftSeed((s) => (s?.failed ? s : null)) // a message that failed to send waits in its own chat
      // ...and if it was an edit, it is still one when the user comes back
      setEditFrom(draftSeed?.failed && draftSeed.id === id && draftSeed.from != null ? { id, turn: draftSeed.from } : null)
      setActive(conv)
    } catch (e) {
      if (opening.current === id) setError(`Could not open conversation: ${e.message}`)
    }
  }

  async function newConversation(settings) {
    setError('')
    try {
      const conv = await api.createConversation(settings)
      opening.current = conv.conversation_id
      setDraftSeed((s) => (s?.failed ? s : null))
      setEditFrom(null)
      setActive(conv)
      refreshList()
    } catch (e) {
      setError(`Could not create conversation: ${e.message}`)
    }
  }

  // { id, text, failed? }: text to put in that chat's composer after an edit, a branch, or a failed send
  const [draftSeed, setDraftSeed] = useState(null)

  // Rewind: remove one of the user's messages and everything after it. Edit: put a message back in the composer;
  // nothing is removed until the edited text is sent (then it is rewind + send). Branch: a new conversation with
  // everything before that message, the original untouched.
  const [editFrom, setEditFrom] = useState(null) // { id, turn } of the message being edited

  async function rewindTo(turn) {
    if (!active || pending) return
    setError('')
    try {
      const id = active.conversation_id
      const updated = await api.rewind(id, turn)
      setEditFrom(null)
      setDraftSeed((s) => (s?.id === id ? null : s)) // another chat's unsent message stays
      setActive((c) => (c && c.conversation_id === id ? updated : c)) // the user may have opened another chat meanwhile
      refreshList()
    } catch (e) {
      setError(`Could not rewind: ${e.message}`)
    }
  }

  function startEdit(turn) {
    if (!active || pending) return
    setEditFrom({ id: active.conversation_id, turn })
    setDraftSeed({ id: active.conversation_id, text: active.turns[turn].content })
    setActive({ ...active, seed: Date.now() }) // seed remounts the chat pane so the composer picks up the text
  }

  async function branchAt(turn) {
    if (!active || pending) return
    setError('')
    try {
      const text = active.turns[turn].content
      const from = active.conversation_id
      const branch = await api.branch(from, turn)
      setEditFrom(null)
      setDraftSeed({ id: branch.conversation_id, text })
      setActive((c) => (c && c.conversation_id === from ? branch : c)) // unless the user moved to another chat
      refreshList()
    } catch (e) {
      setError(`Could not branch: ${e.message}`)
    }
  }

  async function updateConversation(c, changes) {
    setError('')
    try {
      await api.updateConversation(c.conversation_id, changes)
      setActive((a) => (a && a.conversation_id === c.conversation_id ? { ...a, ...changes } : a))
      refreshList()
    } catch (e) {
      setError(`Could not update conversation: ${e.message}`)
    }
  }

  async function deleteConversation(c) {
    if (pending?.id === c.conversation_id) {
      setError('Wait for Einstein to finish replying before deleting this conversation.')
      return
    }
    if (!window.confirm(`Delete "${c.title}"? This cannot be undone.`)) return
    setError('')
    try {
      await api.deleteConversation(c.conversation_id)
      setActive((a) => (a && a.conversation_id === c.conversation_id ? null : a))
      refreshList()
    } catch (e) {
      setError(`Could not delete conversation: ${e.message}`)
    }
  }

  // Returns true if the message was delivered (so the composer can restore the draft on failure).
  async function send(text) {
    if (!active || pending) return false
    const id = active.conversation_id
    const from = editFrom && editFrom.id === id ? editFrom.turn : null // an edit is one request; see api.sendMessage
    const title = active.title
    setError('')
    setDraftSeed((s) => (s?.id === id ? null : s)) // another chat's unsent message stays
    setPending({ id, text, from })
    try {
      const updated = await api.sendMessage(id, text, from)
      if (from !== null) setEditFrom((e) => (e && e.id === id ? null : e))
      setActive((c) => (c && c.conversation_id === id ? updated : c))
      return true
    } catch (e) {
      // The user may have moved to another chat: name this one, and keep the text for when they come back.
      const why = e.status === 401 ? `${e.message}. Open "Gemini API key" in the sidebar to add or fix it.`
        : e.status === 429 ? `${e.message}. Your text is kept; send it again later.` : e.message
      setError(`Your message to "${title}" was not sent: ${why}`)
      setDraftSeed({ id, text, failed: true, from })
      return false
    } finally {
      setPending(null)
      refreshList()
    }
  }

  // Show the in-flight message (and "thinking…") only in the conversation it was sent to.
  const thinking = Boolean(pending && active && pending.id === active.conversation_id)
  // While an edit is pending, show the history as it will be: up to the edited message, then the new text.
  const shown = thinking
    ? { ...active, turns: [...active.turns.slice(0, pending.from ?? active.turns.length), { role: 'user', content: pending.text }] }
    : active

  return (
    <div className="app">
      <Sidebar
        conversations={conversations}
        activeId={active?.conversation_id}
        onSelect={openConversation}
        onNew={newConversation}
        onFavorite={(c) => updateConversation(c, { favorite: !c.favorite })}
        onArchive={(c) => updateConversation(c, { archived: !c.archived })}
        onDelete={deleteConversation}
        onRename={(c, title) => updateConversation(c, { title })}
        onFolder={(c, folder) => updateConversation(c, { folder })}
        avatar={avatar}
        onChooseAvatar={chooseAvatar}
        needsKey={needsKey}
        hasKey={hasKey}
        onKeyChange={setHasKey}
      />
      <ChatPane key={`${shown?.conversation_id}-${shown?.seed || ''}`} avatar={avatar} conversation={shown} thinking={thinking}
        busy={Boolean(pending)} error={error} onSend={send} keyMissing={needsKey && !hasKey}
        initialDraft={draftSeed && draftSeed.id === shown?.conversation_id ? draftSeed.text : ''}
        onRewind={rewindTo} onEdit={startEdit} onBranch={branchAt}
        editTurn={editFrom && editFrom.id === shown?.conversation_id ? editFrom.turn : null} onCancelEdit={() => setEditFrom(null)} />
    </div>
  )
}

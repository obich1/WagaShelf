// Settings: the connections to other services. For now that is AniList (#37, ADR 008).
//
// Connecting works like this: this page asks the API for AniList's "Allow WagaShelf?" page and
// sends the browser there. When the person answers, AniList sends the browser to the API, which
// stores the connection and then redirects back here with ?anilist=connected, denied or error.
import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import { useApi } from '../api/client'
import { useSession } from '../auth'
import { ErrorMessage, Loading, SignInPrompt } from '../components/common'
import { useToast } from '../components/Toast'

// What the page says when the browser comes back from AniList.
const RETURN_MESSAGES = {
  connected: { kind: 'success', text: 'AniList is connected.' },
  denied: { kind: 'notice', text: 'You cancelled on AniList, so nothing was connected.' },
  error: {
    kind: 'error',
    text: "Connecting AniList didn't work. It can happen if you took more than 10 minutes on AniList's page. Please try again.",
  },
}

const formatDate = (iso) =>
  new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' })

function AniListSection() {
  const api = useApi()
  const { showToast } = useToast()
  const [params, setParams] = useSearchParams()
  // Read the result once, then take it out of the address so a refresh doesn't show it again.
  const [returned] = useState(() => RETURN_MESSAGES[params.get('anilist')] ?? null)
  const [connection, setConnection] = useState(null)
  const [state, setState] = useState('loading') // loading | ready | error
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState('')

  useEffect(() => {
    if (!params.has('anilist')) return
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous)
        next.delete('anilist')
        return next
      },
      { replace: true },
    )
  }, [params, setParams])

  const load = useCallback(async () => {
    setState('loading')
    try {
      setConnection(await api('/anilist/connection'))
      setState('ready')
    } catch (problem) {
      setError(problem.message)
      setState('error')
    }
  }, [api])

  useEffect(() => {
    load()
  }, [load])

  async function connect() {
    setBusy(true)
    setActionError('')
    try {
      const { url } = await api('/anilist/connect', { method: 'POST' })
      window.location.assign(url) // AniList's page; the person comes back to this page afterwards
    } catch (problem) {
      setActionError(problem.message)
      setBusy(false)
    }
  }

  async function disconnect() {
    setBusy(true)
    setActionError('')
    try {
      await api('/anilist/connection', { method: 'DELETE' })
      setConnection({ connected: false })
      showToast('AniList disconnected')
    } catch (problem) {
      setActionError(problem.message)
    }
    setBusy(false)
  }

  return (
    <section className="panel settings-section" aria-labelledby="anilist-heading">
      <h2 id="anilist-heading">AniList</h2>

      {returned && (
        <div className={`notice ${returned.kind === 'error' ? 'notice-error' : ''}`} role={returned.kind === 'error' ? 'alert' : 'status'}>
          <p>{returned.text}</p>
        </div>
      )}

      {state === 'loading' && <Loading label="Checking your AniList connection…" />}
      {state === 'error' && <ErrorMessage message={error} onRetry={load} />}

      {state === 'ready' && !connection.connected && (
        <>
          <p>
            Connect your AniList account so WagaShelf can work with your anime and manga lists. In this first version
            nothing on your shelves changes yet.
          </p>
          <p className="muted">
            AniList has no smaller permissions to choose from, so connecting gives WagaShelf full access to your AniList
            account. The access key is stored encrypted on WagaShelf's server and is never sent to your browser. You can
            disconnect at any time.
          </p>
          <button className="button" onClick={connect} disabled={busy}>
            {busy ? 'Opening AniList…' : 'Connect AniList'}
          </button>
        </>
      )}

      {state === 'ready' && connection.connected && (
        <>
          <p>
            Connected as{' '}
            <a href={`https://anilist.co/user/${encodeURIComponent(connection.anilist_name)}`} target="_blank" rel="noreferrer">
              {connection.anilist_name}
            </a>
            .
          </p>
          <dl className="settings-details">
            <dt>Connected on</dt>
            <dd>{formatDate(connection.connected_at)}</dd>
            <dt>Access expires</dt>
            <dd>{connection.expires_at ? formatDate(connection.expires_at) : "AniList didn't say when"}</dd>
          </dl>
          {connection.expired && (
            <div className="notice notice-error" role="alert">
              <p>
                Your AniList connection has expired. AniList access can't be renewed, so connect again to keep using
                your AniList lists.
              </p>
              <button className="button button-small" onClick={connect} disabled={busy}>
                {busy ? 'Opening AniList…' : 'Reconnect AniList'}
              </button>
            </div>
          )}
          <button className="button button-ghost" onClick={disconnect} disabled={busy}>
            Disconnect
          </button>
          <p className="muted">
            Disconnecting deletes WagaShelf's copy of the access key. AniList can't be told to cancel it, so you can
            also remove WagaShelf under AniList → Settings → Apps.
          </p>
        </>
      )}

      {actionError && <ErrorMessage message={actionError} />}
    </section>
  )
}

export default function Settings() {
  const { isLoaded, isSignedIn } = useSession()

  if (!isLoaded) return <div className="page"><Loading /></div>
  if (!isSignedIn) return <div className="page"><SignInPrompt message="Sign in to manage your connections." /></div>

  return (
    <div className="page">
      <header className="page-header">
        <h1>Connections</h1>
        <p className="lede">Link WagaShelf to other services.</p>
      </header>
      <AniListSection />
    </div>
  )
}

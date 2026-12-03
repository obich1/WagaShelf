// Tests for the Settings page, where AniList is connected and disconnected (#37).
// Sign-in and the API are replaced with stand-ins, so only the page itself is tested.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let signedIn = true
const showToast = vi.fn()
const api = vi.fn()

vi.mock('../auth', () => ({
  useSession: () => ({ isLoaded: true, isSignedIn: signedIn }),
  SignInLink: ({ children }) => <button>{children}</button>,
}))
vi.mock('../api/client', () => ({ useApi: () => api }))
vi.mock('../components/Toast', () => ({ useToast: () => ({ showToast }) }))

import Settings from './Settings'

function Where() {
  const { pathname, search } = useLocation()
  return <p data-testid="where">{pathname + search}</p>
}

function renderAt(path = '/settings') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/settings" element={<Settings />} />
      </Routes>
      <Where />
    </MemoryRouter>,
  )
}

const notConnected = { connected: false }
const connected = {
  connected: true,
  anilist_id: 987654,
  anilist_name: 'obi',
  connected_at: '2026-12-03T10:00:00Z',
  expires_at: '2027-12-03T10:00:00Z',
  expired: false,
}

// api('/anilist/connection') answers with `connection`; other calls answer with `others`.
function apiAnswers(connection, others = {}) {
  api.mockImplementation(async (path, options = {}) => {
    const key = `${options.method || 'GET'} ${path}`
    if (key === 'GET /anilist/connection') {
      if (connection instanceof Error) throw connection
      return connection
    }
    const answer = others[key]
    if (answer instanceof Error) throw answer
    return answer ?? null
  })
}

const assign = vi.fn()

beforeEach(() => {
  signedIn = true
  vi.stubGlobal('location', { ...window.location, assign })
})

afterEach(() => {
  cleanup()
  api.mockReset()
  assign.mockReset()
  showToast.mockReset()
  vi.unstubAllGlobals()
})

describe('Settings when AniList is not connected', () => {
  it('explains what connecting means, including the full access', async () => {
    apiAnswers(notConnected)
    renderAt()

    expect(await screen.findByRole('button', { name: 'Connect AniList' })).toBeTruthy()
    expect(screen.getByText(/full access to your AniList account/)).toBeTruthy()
  })

  it('opens the AniList page it was given when Connect is pressed', async () => {
    apiAnswers(notConnected, { 'POST /anilist/connect': { url: 'https://anilist.co/api/v2/oauth/authorize?x=1' } })
    renderAt()

    fireEvent.click(await screen.findByRole('button', { name: 'Connect AniList' }))

    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://anilist.co/api/v2/oauth/authorize?x=1'))
  })

  it('shows the problem and lets you try again when the server cannot connect', async () => {
    apiAnswers(notConnected, { 'POST /anilist/connect': new Error("Connecting AniList isn't set up on the server") })
    renderAt()

    fireEvent.click(await screen.findByRole('button', { name: 'Connect AniList' }))

    expect(await screen.findByText("Connecting AniList isn't set up on the server")).toBeTruthy()
    expect(assign).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Connect AniList' }).disabled).toBe(false)
  })
})

describe('Settings when AniList is connected', () => {
  it('shows who, when, and when it expires', async () => {
    apiAnswers(connected)
    renderAt()

    const link = await screen.findByRole('link', { name: 'obi' })
    expect(link.getAttribute('href')).toBe('https://anilist.co/user/obi')
    expect(screen.getByText('Connected on')).toBeTruthy()
    expect(screen.getByText('Access expires')).toBeTruthy()
    expect(screen.queryByText("AniList didn't say when")).toBeNull()
    expect(screen.queryByText(/has expired/)).toBeNull()
  })

  it('says so when AniList did not give an expiry date', async () => {
    apiAnswers({ ...connected, expires_at: null })
    renderAt()

    expect(await screen.findByText("AniList didn't say when")).toBeTruthy()
  })

  it('offers to reconnect when the connection has expired', async () => {
    apiAnswers({ ...connected, expired: true }, { 'POST /anilist/connect': { url: 'https://anilist.co/x' } })
    renderAt()

    expect(await screen.findByText(/Your AniList connection has expired/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect AniList' }))

    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://anilist.co/x'))
  })

  it('disconnects, and then offers to connect again', async () => {
    apiAnswers(connected, { 'DELETE /anilist/connection': null })
    renderAt()

    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect' }))

    expect(await screen.findByRole('button', { name: 'Connect AniList' })).toBeTruthy()
    expect(api).toHaveBeenCalledWith('/anilist/connection', { method: 'DELETE' })
    expect(showToast).toHaveBeenCalledWith('AniList disconnected')
  })

  it('stays connected and says why when disconnecting fails', async () => {
    apiAnswers(connected, { 'DELETE /anilist/connection': new Error("Can't reach WagaShelf right now.") })
    renderAt()

    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect' }))

    expect(await screen.findByText("Can't reach WagaShelf right now.")).toBeTruthy()
    expect(screen.getByRole('link', { name: 'obi' })).toBeTruthy()
  })

  it('reminds you that AniList itself has to be told to forget WagaShelf', async () => {
    apiAnswers(connected)
    renderAt()

    expect(await screen.findByText(/AniList → Settings → Apps/)).toBeTruthy()
  })
})

describe('coming back from AniList', () => {
  it('says it worked, and takes the result out of the address', async () => {
    apiAnswers(connected)
    renderAt('/settings?anilist=connected')

    expect(await screen.findByText('AniList is connected.')).toBeTruthy()
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/settings'))
    expect(screen.getByText('AniList is connected.')).toBeTruthy() // the message stays after the address is cleaned
  })

  it('says nothing was connected after cancelling', async () => {
    apiAnswers(notConnected)
    renderAt('/settings?anilist=denied')

    expect(await screen.findByText('You cancelled on AniList, so nothing was connected.')).toBeTruthy()
  })

  it('says it did not work, and mentions the 10 minutes', async () => {
    apiAnswers(notConnected)
    renderAt('/settings?anilist=error')

    const message = await screen.findByText(/Connecting AniList didn't work/)
    expect(message.textContent).toMatch(/10 minutes/)
  })

  it('ignores a result it does not know', async () => {
    apiAnswers(notConnected)
    renderAt('/settings?anilist=whatever')

    await screen.findByRole('button', { name: 'Connect AniList' })
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('Settings in other situations', () => {
  it('asks you to sign in when you are signed out', () => {
    signedIn = false
    apiAnswers(notConnected)
    renderAt()

    expect(screen.getByRole('button', { name: 'Sign in' })).toBeTruthy()
    expect(api).not.toHaveBeenCalled()
  })

  it('shows an error with a retry when the connection cannot be checked', async () => {
    apiAnswers(new Error("Can't reach WagaShelf right now."))
    renderAt()

    expect(await screen.findByText("Can't reach WagaShelf right now.")).toBeTruthy()
    apiAnswers(notConnected)
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('button', { name: 'Connect AniList' })).toBeTruthy()
  })
})

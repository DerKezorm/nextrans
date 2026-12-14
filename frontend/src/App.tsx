import { Fragment, type ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'

import { AppShell } from './components/AppShell'
import { NotFoundPage } from './components/NotFound'
import { EmailPage, ForgotPage, InvitePage, LoginPage, ResetPage, SetupPage } from './pages/AuthPages'
import { DrawersHome } from './pages/DrawersHome'
import { AppConnectRoute } from './pages/settings/DeviceParts'
import { FormerAboutAddress, SettingsPage } from './pages/SettingsPage'
import { FEATURE_ROUTES, GUEST_ROUTES, type FeatureRoute } from './extensions'
import { useAuth } from './state/auth'

/**
 * Everything behind the sign-in: without an account the page goes to the sign-in, and comes back after. An account
 * that still has to set up its second factor (the operator requires one) reaches the settings only, at Security.
 *
 * The drawer features add their pages as routes inside the shell (`FEATURE_ROUTES` in `extensions.ts`); until one
 * takes the index, `/` is the empty start `DrawersHome` ("Noch keine Schublade", TRANS-1 AC-4). Another account in the
 * same tab gets the shell drawn anew; the stores outside the tree forget the account before through `state/account.ts`.
 * Every other page sends a visitor without a session to the sign-in (TRANS-1 AC-6); only the guest pages of a link
 * (`GUEST_ROUTES`, TRANS-10 and TRANS-11) stand outside it.
 */
function SignedIn({ children }: { children: ReactNode }) {
  const { status, me, ended } = useAuth()
  const location = useLocation()
  if (status === 'loading') return null
  if (status === 'setup') return <Navigate to="/setup" replace />
  if (status === 'signedOut') return <Navigate to={`/login?${ended ? 'ended=1&' : ''}next=${encodeURIComponent(location.pathname + location.search)}`} replace />
  if (me?.second_factor_setup_required && !location.pathname.startsWith('/settings')) return <Navigate to="/settings/security" replace />
  // Drawn anew for every account: nothing of the account before stays in the tab.
  return <Fragment key={me?.id ?? 'nobody'}>{children}</Fragment>
}

function featureRoute(route: FeatureRoute) {
  return route.path === '' ? <Route key="index" index element={route.element} /> : <Route key={route.path} path={route.path} element={route.element} />
}

export default function App() {
  const ownIndex = FEATURE_ROUTES.some((route) => route.path === '')
  return (
    <Routes>
      <Route path="setup" element={<SetupPage />} />
      <Route path="login" element={<LoginPage />} />
      <Route path="invite/:token" element={<InvitePage />} />
      <Route path="reset/:token" element={<ResetPage />} />
      <Route path="forgot" element={<ForgotPage />} />
      <Route path="email/:token" element={<EmailPage />} />
      {GUEST_ROUTES.map(featureRoute)}
      {/* The iPhone and iPad app's sign-in sheet (the shared module geraete): signs in, then hands the app a code. */}
      <Route
        path="app-connect"
        element={
          <SignedIn>
            <AppConnectRoute />
          </SignedIn>
        }
      />
      <Route
        element={
          <SignedIn>
            <AppShell />
          </SignedIn>
        }
      >
        {!ownIndex && <Route index element={<DrawersHome />} />}
        {FEATURE_ROUTES.map(featureRoute)}
        <Route path="settings" element={<SettingsPage />} />
        <Route path="settings/:tab" element={<SettingsPage />} />
        {/* "Über nextrans" is an area of the settings; `/about` leads there. */}
        <Route path="about" element={<FormerAboutAddress />} />
        {/* An address no page answers to says so, instead of silently showing the start. */}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}

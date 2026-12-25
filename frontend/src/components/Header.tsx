import { NavLink } from 'react-router-dom'
import markUrl from '../assets/logo/mark.svg'
import { RunIndicator } from './RunStatus'

// .kt-header/.kt-logo/.kt-wordmark, vendored from ../documentation/design/ui
// (admin-lab-plan.md §0.1) — drops .kt-searchbar, not used by this app.
export function Header() {
  return (
    <header className="kt-header">
      <a className="kt-logo" href="/" aria-label="קול תורה — לדף הבית">
        <img src={markUrl} alt="" width={21} height={28} />
        <span className="kt-wordmark">קול תורה</span>
      </a>
      <span className="kt-meta" style={{ flex: 1 }}>
        עיבוד שיעורים
      </span>
      <RunIndicator />
      <nav className="kt-admin-nav">
        <NavLink to="/speakers" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          דוברים
        </NavLink>
        <NavLink to="/series" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          סדרות
        </NavLink>
        <NavLink to="/" end className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          תמלול
        </NavLink>
        <NavLink to="/pipeline/split" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          חלוקה לשאלות
        </NavLink>
      </nav>
    </header>
  )
}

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
        מעבדה — עיבוד שיעורים
      </span>
      <RunIndicator />
      <nav className="kt-admin-nav">
        <NavLink to="/speakers" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          דוברים
        </NavLink>
        <NavLink to="/series" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          סדרות
        </NavLink>
        <NavLink to="/pipeline/manifests/pilot" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          פיילוט
        </NavLink>
        <NavLink to="/pipeline/compare" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          השוואת מודלים
        </NavLink>
        <NavLink to="/pipeline/split" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          חלוקה לשאלות
        </NavLink>
        <NavLink to="/lab" className={({ isActive }) => (isActive ? 'is-active' : undefined)}>
          מעבדה
        </NavLink>
      </nav>
    </header>
  )
}

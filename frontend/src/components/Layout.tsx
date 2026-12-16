import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth";

export function Layout() {
  const { user, logout } = useAuth();
  const link = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : "");
  return (
    <>
      <header className="topbar">
        <div className="brand">✈ Route Planner</div>
        <nav>
          <NavLink to="/" end className={link}>Planner</NavLink>
          <NavLink to="/insights" className={link}>Insights</NavLink>
          {user?.role === "admin" && (
            <>
              <span className="nav-sep">Admin</span>
              <NavLink to="/admin/etl" className={link}>ETL</NavLink>
              <NavLink to="/admin/monitor" className={link}>Monitor</NavLink>
              <NavLink to="/admin/users" className={link}>Users</NavLink>
              <NavLink to="/admin/data" className={link}>Raw data</NavLink>
            </>
          )}
        </nav>
        <div className="who">
          <span title={user?.email}>{user?.name}</span>
          {user?.role === "admin" && <span className="badge level-unknown">admin</span>}
          <button className="secondary small" onClick={() => void logout()}>Log out</button>
        </div>
      </header>
      <main className="page">
        <Outlet />
      </main>
      <footer className="footer muted">
        Airports and routes: AirportMiles (passengers: Eurostat). Weather: NOAA Aviation Weather Center.
        Risk levels are a planning aid, not operational guidance.
      </footer>
    </>
  );
}

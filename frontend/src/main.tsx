import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, RequireAuth } from "./auth";
import { Layout } from "./components/Layout";
import { EtlPage } from "./pages/admin/Etl";
import { MonitorPage } from "./pages/admin/Monitor";
import { RawDataPage } from "./pages/admin/RawData";
import { UsersPage } from "./pages/admin/Users";
import { InsightsPage } from "./pages/Insights";
import { LoginPage } from "./pages/Login";
import { PlannerPage } from "./pages/Planner";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage mode="login" />} />
          <Route path="/register" element={<LoginPage mode="register" />} />
          <Route element={<RequireAuth><Layout /></RequireAuth>}>
            <Route index element={<PlannerPage />} />
            <Route path="insights" element={<InsightsPage />} />
            <Route path="admin/etl" element={<RequireAuth admin><EtlPage /></RequireAuth>} />
            <Route path="admin/monitor" element={<RequireAuth admin><MonitorPage /></RequireAuth>} />
            <Route path="admin/users" element={<RequireAuth admin><UsersPage /></RequireAuth>} />
            <Route path="admin/data" element={<RequireAuth admin><RawDataPage /></RequireAuth>} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);

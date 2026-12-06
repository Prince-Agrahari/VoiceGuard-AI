import { useCallback, useEffect, useState } from "react";
import { Layout } from "./components/Layout.jsx";
import { CallDetailPage } from "./pages/CallDetailPage.jsx";
import { CallsPage } from "./pages/CallsPage.jsx";
import { OverviewPage } from "./pages/OverviewPage.jsx";
import { PoliciesPage } from "./pages/PoliciesPage.jsx";
import { ViolationsPage } from "./pages/ViolationsPage.jsx";

function parseHashRoute(hash) {
  const cleaned = (hash || "#/overview").replace(/^#/, "");
  if (cleaned === "" || cleaned === "/" || cleaned === "/overview") {
    return { route: "overview", callId: null };
  }
  if (cleaned === "/calls") {
    return { route: "calls", callId: null };
  }
  if (cleaned.startsWith("/calls/")) {
    const callId = decodeURIComponent(cleaned.slice("/calls/".length));
    if (callId) {
      return { route: "call-detail", callId };
    }
  }
  if (cleaned === "/violations") {
    return { route: "violations", callId: null };
  }
  if (cleaned === "/policies") {
    return { route: "policies", callId: null };
  }
  return { route: "overview", callId: null };
}

export default function App() {
  const [hash, setHash] = useState(() => window.location.hash || "#/overview");

  useEffect(() => {
    if (!window.location.hash) {
      window.history.replaceState(null, "", "#/overview");
    }
    const handleHashChange = () => {
      setHash(window.location.hash || "#/overview");
    };
    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, []);

  const navigate = useCallback((nextHash) => {
    if (window.location.hash !== nextHash) {
      window.location.hash = nextHash;
    } else {
      setHash(nextHash);
    }
  }, []);

  const { route, callId } = parseHashRoute(hash);

  return (
    <Layout activeRoute={route} onNavigate={navigate}>
      {route === "overview" ? <OverviewPage onNavigate={navigate} /> : null}
      {route === "calls" ? <CallsPage onNavigate={navigate} /> : null}
      {route === "call-detail" && callId ? (
        <CallDetailPage callId={callId} onNavigate={navigate} />
      ) : null}
      {route === "violations" ? <ViolationsPage onNavigate={navigate} /> : null}
      {route === "policies" ? <PoliciesPage /> : null}
    </Layout>
  );
}

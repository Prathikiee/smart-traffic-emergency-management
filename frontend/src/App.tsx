import { useEffect, useState } from "react";
import { fetchHealth } from "./services/api";
import type { HealthStatus } from "./types/contracts";

export function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealth()
      .then(setHealth)
      .catch((err: Error) => setError(err.message));
  }, []);

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", padding: "2rem" }}>
      <h1>AI Adaptive Traffic &amp; Emergency Priority System</h1>
      <p>Frontend scaffold ready (Manvitha).</p>
      {health && (
        <pre>{JSON.stringify(health, null, 2)}</pre>
      )}
      {error && <p style={{ color: "crimson" }}>Backend unavailable: {error}</p>}
    </main>
  );
}

export default App;

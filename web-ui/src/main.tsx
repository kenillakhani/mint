import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes, useNavigate } from "react-router-dom";
import { Shell } from "./components/Shell";
import { UniverseProvider } from "./lib/universe";
import "./styles.css";
import { Company } from "./views/Company";
import { GraphView } from "./views/GraphView";
import { Ideas } from "./views/Ideas";
import { Markets } from "./views/Markets";
import { News } from "./views/News";
import { Screener } from "./views/Screener";
import { Watchlist } from "./views/Watchlist";

function NotFound() {
  const nav = useNavigate();
  return <main className="page"><div className="card empty"><h3>Page not found</h3><button className="btn sm" onClick={() => nav("/")}>Back to markets</button></div></main>;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <UniverseProvider>
        <Shell>
          <Routes>
            <Route path="/" element={<Markets />} />
            <Route path="/ideas" element={<Ideas />} />
            <Route path="/screener" element={<Screener />} />
            <Route path="/c/:symbol" element={<Company />} />
            <Route path="/graph" element={<GraphView />} />
            <Route path="/graph/:id" element={<GraphView />} />
            <Route path="/news" element={<News />} />
            <Route path="/watchlist" element={<Watchlist />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </Shell>
      </UniverseProvider>
    </BrowserRouter>
  </StrictMode>,
);

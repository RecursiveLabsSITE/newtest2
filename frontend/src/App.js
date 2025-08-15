import React, { useEffect, useMemo, useRef, useState } from "react";
import "./App.css";
import axios from "axios";
import { Calendar } from "./components/ui/calendar";
import { ChevronRight, Download, Loader2, Play, RefreshCw, Zap } from "lucide-react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./components/ui/select";
import { Label } from "./components/ui/label";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const API = `${BACKEND_URL}/api`;

// Subject → Subcategories (physics archives)
const SUBJECTS = {
  Physics: [
    "astro-ph",
    "cond-mat",
    "gr-qc",
    "hep-ex",
    "hep-lat",
    "hep-ph",
    "hep-th",
    "math-ph",
    "nlin",
    "nucl-ex",
    "nucl-th",
    "physics",
    "quant-ph",
  ],
};

function TopBar() {
  return (
    <div className="header">
      <div className="mx-auto max-w-6xl px-4 py-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="brand text-xl">Endorser Finder</span>
          <span className="hidden md:inline text-sm text-gray-500 ml-3">Endorser-only scrape (ALL), progress, batch CSV, enrich later</span>
        </div>
        <a className="btn alt" href="https://arxiv.org" target="_blank" rel="noreferrer">arXiv</a>
      </div>
    </div>
  );
}

function ProgressBar({ percent }) {
  return (
    <div className="w-full h-3 bg-gray-200 rounded-full overflow-hidden">
      <div className="h-full bg-blue-600" style={{ width: `${percent}%`, transition: "width 400ms ease" }} />
    </div>
  );
}

function Controls({ subject, setSubject, category, setCategory, fromDate, toDate, setFromDate, setToDate, batchSize, setBatchSize, onStart, running }) {
  const subjectsKeys = React.useMemo(() => (SUBJECTS && typeof SUBJECTS === 'object' ? Object.keys(SUBJECTS) : []), []);
  const subcats = React.useMemo(() => (SUBJECTS && subject && SUBJECTS[subject] ? SUBJECTS[subject] : []), [subject]);
  return (
    <div className="card fade-in">
      <div className="text-xl font-semibold mb-2">Build qualified {category} endorser list (ALL results)</div>
      <div className="text-gray-500 text-sm mb-4">We iterate all pages, keep only authors whose arXiv endorsers page shows they can endorse for the selected category, and emit batch CSVs. Dates default to eligibility window (5 years ago → 3 months ago).</div>
      <div className="grid md:grid-cols-12 grid-cols-12 gap-4">
        <div className="md:col-span-3 col-span-12">
          <div className="mb-2 font-semibold">Subject</div>
          <Select value={subject} onValueChange={(v)=>{setSubject(v); const subs=SUBJECTS[v]||[]; if(subs.length&&!subs.includes(category)) setCategory(subs[0]);}}>
            <SelectTrigger className="input"><SelectValue placeholder="Physics" /></SelectTrigger>
            <SelectContent>
              {Object.keys(SUBJECTS).map(s=> <SelectItem key={s} value={s}>{s}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div className="md:col-span-3 col-span-12">
          <div className="mb-2 font-semibold">Subcategory</div>
          <Select value={category} onValueChange={setCategory}>
            <SelectTrigger className="input">
              <SelectValue placeholder="Select subcategory" />
            </SelectTrigger>
            <SelectContent>
              {(SUBJECTS[subject] || []).map((c) => (
                <SelectItem key={c} value={c}>{c}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="md:col-span-4 col-span-12">
          <div className="mb-2 font-semibold">From date (auto)</div>
          <Calendar mode="single" selected={fromDate} onSelect={setFromDate} className="rounded-md border" />
        </div>
        <div className="md:col-span-4 col-span-12">
          <div className="mb-2 font-semibold">To date (auto)</div>
          <Calendar mode="single" selected={toDate} onSelect={setToDate} className="rounded-md border" />
        </div>
        <div className="md:col-span-1 col-span-12">
          <div className="mb-2 font-semibold">Batch</div>
          <input className="input" type="number" min={200} max={5000} step={100} value={batchSize} onChange={e => setBatchSize(parseInt(e.target.value || 1000))} />
        </div>
      </div>
      <div className="mt-4 flex items-center gap-3">
        <button className="btn" onClick={onStart} disabled={running}>
          {running ? <Loader2 size={16} className="inline mr-2 animate-spin"/> : <Play size={16} className="inline mr-2"/>}
          Start full scrape (endorser-only)
        </button>
        <span className="text-gray-500 text-sm flex items-center"><ChevronRight className="mr-1" size={16}/>Batched CSVs appear as we go</span>
      </div>
    </div>
  );
}

function Jobs({ jobs, onRefresh, onExport, onEnrich }) {
  return (
    <div className="card fade-in">
      <div className="flex items-center justify-between mb-2">
        <div className="font-semibold">Recent jobs</div>
        <button className="btn alt" onClick={onRefresh}><RefreshCw size={16} className="inline mr-1"/>Refresh</button>
      </div>
      <div className="overflow-auto" style={{maxHeight: 420}}>
        <table className="table">
          <thead>
            <tr>
              <th>Job ID</th>
              <th>Status</th>
              <th>Progress</th>
              <th>Endorsers</th>
              <th>Batches</th>
              <th>Export</th>
              <th>Enrich</th>
            </tr>
          </thead>
          <tbody>
            {jobs.map(j => {
              const percent = j.percent_complete || 0;
              const batches = j.batches_ready || 0;
              const batchSize = j.batch_size || 1000;
              const exportBtns = new Array(batches).fill(0).map((_, idx) => (
                <button key={idx} className="btn alt mr-2" onClick={() => onExport(j.id, idx*batchSize, batchSize)}>
                  <Download size={14} className="inline mr-1"/>Batch {idx+1}
                </button>
              ));
              return (
                <tr key={j.id}>
                  <td className="font-mono text-xs">{j.id.slice(0,8)}…</td>
                  <td>{j.status}</td>
                  <td style={{minWidth: 180}}>
                    <div className="text-xs text-gray-500 mb-1">{percent}%</div>
                    <ProgressBar percent={percent} />
                  </td>
                  <td>{j.endorsers_found || 0}</td>
                  <td>{batches}</td>
                  <td>{exportBtns}</td>
                  <td>
                    <button className="btn alt" onClick={() => onEnrich(j.id)}><Zap size={14} className="inline mr-1"/>Enrich</button>
                  </td>
                </tr>
              )})}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Home() {
  const [subject, setSubject] = useState("Physics");
  const [category, setCategory] = useState("quant-ph");
  const [fromDate, setFromDate] = useState(new Date());
  const [toDate, setToDate] = useState(new Date());
  const [batchSize, setBatchSize] = useState(1000);
  const [loading, setLoading] = useState(false);
  const [jobs, setJobs] = useState([]);
  const [activeJobId, setActiveJobId] = useState(null);
  const toastShownRef = useRef(false);

  // auto window: 5 years ago to 3 months ago
  useEffect(() => {
    const now = new Date();
    const to = new Date(now.getTime() - 90*24*60*60*1000); // ~3 months
    const from = new Date(now.getTime() - 1825*24*60*60*1000); // ~5 years
    setFromDate(from);
    setToDate(to);
  }, []);

  const fromStr = useMemo(() => fromDate.toISOString().slice(0,10), [fromDate]);
  const toStr = useMemo(() => toDate.toISOString().slice(0,10), [toDate]);

  const refresh = async () => {
    try {
      const r = await axios.get(`${API}/scrape/jobs`);
      setJobs(r.data || []);
      if (r.data && r.data.length) setActiveJobId(r.data[0].id);
    } catch (e) {}
  };

  useEffect(() => { refresh(); }, []);

  const onStart = async () => {
    setLoading(true);
    try {
      const r = await axios.post(`${API}/scrape/start`, {
        auto_window: true,
        from_date: fromStr,
        to_date: toStr,
        run_all: true,
        size: 200,
        batch_size: batchSize,
        endorser_only: true,
        category
      });
      setActiveJobId(r.data.id);
      await refresh();
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  // Polling for progress
  useEffect(() => {
    if (!activeJobId) return;
    const timer = setInterval(async () => {
      try {
        const res = await axios.get(`${API}/scrape/job/${activeJobId}`);
        const job = res.data;
        await refresh();
        if (job.status === "done" && !toastShownRef.current) {
          alert(`Job ${activeJobId.slice(0,8)} completed. Batches ready: ${job.batches_ready}`);
          toastShownRef.current = true;
        }
      } catch (e) {}
    }, 4000);
    return () => clearInterval(timer);
  }, [activeJobId]);

  const exportCSV = (jobId, offset, limit) => {
    // ensure download triggers
    window.location.assign(`${API}/scrape/export/${jobId}?offset=${offset}&limit=${limit}`);
  };

  const startEnrich = async (jobId) => {
    try {
      await axios.post(`${API}/enrich/start`, null, { params: { job_id: jobId }});
      alert("Enrichment placeholder queued. We will wire this once you provide a search API key.");
    } catch (e) { console.error(e); }
  };

  return (
    <div className="app-shell">
      <TopBar />
      <main className="mx-auto max-w-6xl px-4 py-8">
        <Controls
          subject={subject} setSubject={setSubject}
          category={category} setCategory={setCategory}
          fromDate={fromDate} toDate={toDate}
          setFromDate={setFromDate} setToDate={setToDate}
          batchSize={batchSize} setBatchSize={setBatchSize}
          onStart={onStart} running={loading}
        />
        <Jobs jobs={jobs} onRefresh={refresh} onExport={exportCSV} onEnrich={startEnrich} />
        <div className="footer mt-10">Timing window auto-sets to the endorsement eligibility window (5 years ago to 3 months ago). Choose your category, run, watch the percentage progress, and download batches as they appear.</div>
      </main>
    </div>
  );
}

export default function App() { return <Home />; }
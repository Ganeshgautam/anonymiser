import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { getDocument, GlobalWorkerOptions } from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import './style.css';
GlobalWorkerOptions.workerSrc = workerUrl;
type Mode = 'redact' | 'label' | 'synthetic' | 'mask' | 'remove' | 'custom';
type Item = {
    id: string;
    page: number;
    box: number[];
    category: string;
    text: string;
    confidence: number;
    selected: boolean;
    mode: Mode | null;
    replacement: string | null;
    retain: number;
};
type Doc = {
    id: string;
    name: string;
    pages: {
        width: number;
        height: number;
        source: string;
    }[];
    selections: Item[];
    warnings: string[];
    expires_in: number;
    review?: { mode: Mode; colour: string; output: string; pdf_mode: string; searchable: boolean } | null;
};
type Job = { id: string; name: string; status: 'queued' | 'processing' | 'ready' | 'failed'; error: string | null; expires_in: number | null };
const modes: Record<Mode, string> = { redact: 'Solid redaction', label: 'Anonymised label', synthetic: 'Synthetic sample', mask: 'Partial masking', remove: 'Remove to blank', custom: 'Custom replacement' };
async function api(path: string, init: RequestInit = {}) {
    const response = await fetch('/api' + path, { ...init, headers: { 'X-Anonymiser': '1', ...init.headers } });
    if (!response.ok) {
        let message = 'Request failed';
        try {
            message = (await response.json()).detail || message;
        }
        catch { }
        throw new Error(typeof message === 'string' ? message : 'Check your selections and try again');
    }
    return response;
}
function ModeSelect({ value, onChange, label = 'Redaction mode' }: {
    value: Mode | '';
    onChange: (v: Mode | '') => void;
    label?: string;
}) {
    return <label className="field">{label}<select value={value} onChange={e => onChange(e.target.value as Mode | '')}>{value === '' && <option value="">Document default</option>}{Object.entries(modes).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>;
}
function PdfPreview({ blob }: {
    blob: Blob;
}) {
    const ref = useRef<HTMLCanvasElement>(null);
    const [page, setPage] = useState(1);
    const [count, setCount] = useState(1);
    const [error, setError] = useState('');
    useEffect(() => {
        let stopped = false;
        let task: ReturnType<typeof getDocument> | undefined;
        (async () => { try {
            task = getDocument({ data: new Uint8Array(await blob.arrayBuffer()) });
            const pdf = await task.promise;
            setCount(pdf.numPages);
            const p = await pdf.getPage(Math.min(page, pdf.numPages));
            if (stopped || !ref.current)
                return;
            const viewport = p.getViewport({ scale: 1.25 });
            const canvas = ref.current;
            canvas.width = viewport.width;
            canvas.height = viewport.height;
            await p.render({ canvasContext: canvas.getContext('2d')!, viewport }).promise;
        }
        catch {
            if (!stopped)
                setError('Could not render preview.');
        } })();
        return () => { stopped = true; void task?.destroy(); };
    }, [blob, page]);
    return <><div className="pager"><button disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</button><span>{page} / {count}</span><button disabled={page === count} onClick={() => setPage(page + 1)}>Next</button></div>{error && <p role="alert">{error}</p>}<canvas ref={ref} className="pdf-preview"/></>;
}
function App() {
    const [signed, setSigned] = useState(false), [ready, setReady] = useState(false), [username, setUsername] = useState('admin'), [password, setPassword] = useState('');
    const [error, setError] = useState(''), [busy, setBusy] = useState(''), [docs, setDocs] = useState<Doc[]>([]), [active, setActive] = useState(''), [page, setPage] = useState(0);
    const [saving, setSaving] = useState(0);
    const [jobs, setJobs] = useState<Job[]>([]), [jobsError, setJobsError] = useState(''), [refresh, setRefresh] = useState(0);
    const docsRef = useRef(docs); docsRef.current = docs;
    const reviewSaves = useRef<Record<string, Promise<unknown>>>({});
    const processing = jobs.some(j => j.status === 'processing' || j.status === 'queued');
    type Settings = {
        mode: Mode;
        colour: string;
        output: string;
        quality: string;
        searchable: boolean;
    };
    const defaults: Settings = { mode: 'redact', colour: 'black', output: 'pdf', quality: 'secure', searchable: false };
    const [settings, setSettings] = useState<Record<string, Settings>>({});
    const { mode, colour, output, quality, searchable } = settings[active] || defaults;
    function setting<K extends keyof Settings>(key: K, value: Settings[K]) { setSettings(old => ({ ...old, [active]: { ...defaults, ...old[active], [key]: value } })); }
    const setMode = (v: Mode) => setting('mode', v), setColour = (v: string) => setting('colour', v), setOutput = (v: string) => setting('output', v), setQuality = (v: string) => setting('quality', v), setSearchable = (v: boolean) => setting('searchable', v);
    const [custom, setCustom] = useState(''), [pdfPassword, setPdfPassword] = useState(''), [zoom, setZoom] = useState(100), [manual, setManual] = useState(false), [focus, setFocus] = useState('');
    const [undo, setUndo] = useState<Item[][]>([]), [preview, setPreview] = useState<Blob | null>(null), [confirmed, setConfirmed] = useState(false), [config, setConfig] = useState<{
        nlp: boolean;
        ocr: string;
        retention_seconds: number;
    } | null>(null);
    const start = useRef<number[] | null>(null), stage = useRef<HTMLDivElement>(null), [draft, setDraft] = useState<number[] | null>(null), fileInput = useRef<HTMLInputElement>(null);
    const doc = docs.find(d => d.id === active), items = doc?.selections || [], selected = items.filter(i => i.selected), current = items.find(i => i.id === focus);
    useEffect(() => { if (active && !doc)
        setActive(''); }, [active, doc]);
    async function status() { try {
        const c = await (await api('/status')).json();
        setConfig(c);
        setSigned(true);
    }
    catch {
        setSigned(false);
    }
    finally {
        setReady(true);
    } }
    useEffect(() => { void status(); }, []);
    useEffect(() => { setPage(0); setFocus(''); setUndo([]); invalidate(); }, [active]);
    useEffect(() => {
        if (!signed) return;
        let stopped = false;
        let timer: ReturnType<typeof setTimeout>;
        async function poll() {
            try {
                const result: { jobs: Job[] } = await (await api('/jobs')).json();
                if (stopped) return;
                setJobs(result.jobs);
                const completed = result.jobs.filter(j => j.status === 'ready');
                const recovered: Doc[] = [];
                for (const job of completed) {
                    if (!docsRef.current.some(d => d.id === job.id)) {
                        recovered.push(await (await api('/documents/' + job.id)).json());
                    }
                }
                if (stopped) return;
                const ids = new Set(completed.map(j => j.id));
                setDocs(old => [...old.filter(d => ids.has(d.id)).map(d => ({ ...d, expires_in: completed.find(j => j.id === d.id)!.expires_in! })), ...recovered.filter(d => !old.some(existing => existing.id === d.id))]);
                setSettings(old => {
                    const next = { ...old };
                    for (const d of recovered) if (!next[d.id] && d.review) next[d.id] = { ...d.review, quality: d.review.pdf_mode };
                    return next;
                });
                setActive(old => ids.has(old) ? old : completed[0]?.id || '');
                setJobsError('');
            } catch {
                if (!stopped) setJobsError('Could not refresh jobs. Reconnecting automatically…');
            } finally {
                if (!stopped) timer = setTimeout(() => void poll(), 2000);
            }
        }
        void poll();
        return () => { stopped = true; clearTimeout(timer); };
    }, [signed, refresh]);
    useEffect(() => {
        if (!signed || !doc) return;
        const id = doc.id;
        const body = JSON.stringify({ selections: items, mode, colour, output, pdf_mode: quality, searchable });
        // Preserve request order so a slower save cannot undo a newer choice.
        const save = (reviewSaves.current[id] || Promise.resolve()).catch(() => {}).then(() => api('/documents/' + id + '/review', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body }));
        reviewSaves.current[id] = save;
        setSaving(n => n + 1);
        void save.catch(() => setError('Could not save review changes. Keep this page open and try your change again.')).finally(() => setSaving(n => n - 1));
    }, [signed, active, doc?.selections, settings[active]]);
    function invalidate() { setPreview(null); setConfirmed(false); }
    function edit(next: Item[]) { if (!doc)
        return; setUndo(u => [...u.slice(-29), items]); setDocs(ds => ds.map(d => d.id === active ? { ...d, selections: next } : d)); invalidate(); }
    function patch(id: string, values: Partial<Item>) { edit(items.map(i => i.id === id ? { ...i, ...values } : i)); }
    async function login(e: React.FormEvent) { e.preventDefault(); setError(''); try {
        await api('/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password }) });
        setPassword('');
        await status();
    }
    catch (e) {
        setError((e as Error).message);
    } }
    async function upload(files: FileList | null) { if (!files?.length)
        return; setError(''); setBusy('Uploading documents…'); try {
        for (const file of Array.from(files)) {
            if (file.size > 50 * 1024 * 1024)
                throw new Error('Each file must be 50 MB or smaller');
            const form = new FormData();
            form.append('file', file);
            form.append('pdf_password', pdfPassword);
            form.append('custom_words', custom);
            const result: Job = await (await api('/jobs', { method: 'POST', body: form })).json();
            setJobs(old => [...old.filter(j => j.id !== result.id), result]);
        }
    }
    catch (e) {
        setError((e as Error).message);
    }
    finally {
        setBusy('');
        setRefresh(n => n + 1);
        setPdfPassword('');
        if (fileInput.current)
            fileInput.current.value = '';
    } }
    async function removeJob(id: string) { try {
        await reviewSaves.current[id]?.catch(() => {});
        await api('/documents/' + id, { method: 'DELETE' });
        setJobs(old => old.filter(j => j.id !== id));
        setDocs(ds => ds.filter(d => d.id !== id));
        setRefresh(n => n + 1);
        if (active === id) { setActive(''); invalidate(); }
    }
    catch (e) {
        setError((e as Error).message);
    } }
    async function makePreview() { if (!doc)
        return; setBusy('Building permanent redaction preview…'); setError(''); try {
        const response = await api('/documents/' + doc.id + '/export', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ selections: items, mode, colour, output, pdf_mode: quality, searchable }) });
        setPreview(await response.blob());
        setConfirmed(false);
    }
    catch (e) {
        setError((e as Error).message);
    }
    finally {
        setBusy('');
    } }
    function download() { if (!preview || !confirmed)
        return; const url = URL.createObjectURL(preview); const a = document.createElement('a'); a.href = url; a.download = 'anonymised.' + output; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
    function point(e: React.PointerEvent) { const r = stage.current!.getBoundingClientRect(); return [Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)), Math.max(0, Math.min(1, (e.clientY - r.top) / r.height))]; }
    function pointerDown(e: React.PointerEvent) { if (!manual || busy)
        return; start.current = point(e); e.currentTarget.setPointerCapture(e.pointerId); setDraft([...start.current, ...start.current]); }
    function pointerMove(e: React.PointerEvent) { if (start.current)
        setDraft([...start.current, ...point(e)]); }
    function pointerUp(e: React.PointerEvent) { if (!start.current)
        return; const end = point(e), s = start.current; start.current = null; setDraft(null); const box = [Math.min(s[0], end[0]), Math.min(s[1], end[1]), Math.max(s[0], end[0]), Math.max(s[1], end[1])]; if (box[2] - box[0] < .003 || box[3] - box[1] < .003)
        return; const id = crypto.randomUUID(); edit([...items, { id, page, box, category: 'MANUAL', text: '', confidence: 1, selected: true, mode: null, replacement: null, retain: 0 }]); setFocus(id); }
    const boxStyle = (b: number[]) => ({ left: Math.min(b[0], b[2]) * 100 + '%', top: Math.min(b[1], b[3]) * 100 + '%', width: Math.abs(b[2] - b[0]) * 100 + '%', height: Math.abs(b[3] - b[1]) * 100 + '%' });
    const [imageUrl, setImageUrl] = useState('');
    useEffect(() => { let canceled = false, url = ''; setImageUrl(''); if (!active || processing)
        return; api(`/documents/${active}/pages/${page}`).then(r => r.blob()).then(blob => { if (!canceled) {
        url = URL.createObjectURL(blob);
        setImageUrl(url);
    } }).catch(e => { if (!canceled)
        setError(e.message); }); return () => { canceled = true; if (url)
        URL.revokeObjectURL(url); }; }, [active, page, processing]);
    const [previewUrl, setPreviewUrl] = useState('');
    useEffect(() => { if (!preview) {
        setPreviewUrl('');
        return;
    } const url = URL.createObjectURL(preview); setPreviewUrl(url); return () => URL.revokeObjectURL(url); }, [preview]);
    if (!ready)
        return <main className="login">Opening private workspace…</main>;
    if (!signed)
        return <main className="login"><div className="brand">P / A</div><h1>Private Anonymiser</h1><p>Keep the document. Remove the details.</p><form onSubmit={login}><label className="field">Username<input autoComplete="username" value={username} onChange={e => setUsername(e.target.value)} required/></label><label className="field">Password<input type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required/></label><button className="primary">Sign in</button></form>{error && <p role="alert" className="error">{error}</p>}<small>Documents are processed on your server.</small></main>;
    return <><header><div><span className="brand">P / A</span><strong>Private Anonymiser</strong><span className="badge">LOCAL PROCESSING</span></div><button onClick={async () => { try {
        await Promise.allSettled(Object.values(reviewSaves.current));
        await api('/logout', { method: 'POST' });
        setSigned(false);
        setDocs([]);
        setJobs([]);
        setSettings({});
        setActive('');
        invalidate();
    }
    catch (e) {
        setError((e as Error).message);
    } }}>Sign out</button></header>
 <main className="workspace"><section className="intro"><div><p className="eyebrow">YOUR DOCUMENTS, YOUR HARDWARE</p><h1>A little less personal.</h1><p>Find sensitive details. Review every selection. Export a clean copy.</p></div><small>{config?.ocr === 'hybrid' ? 'Hybrid OCR' : 'Tesseract OCR'} · {config?.nlp ? 'Local name detection' : 'Rule detection; NLP disabled'}</small></section>
 {error && <div className="error" role="alert">{error}<button onClick={() => setError('')}>Dismiss</button></div>}{busy && <div role="status" className="notice">{busy}</div>}
 <section className="upload" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); if (!busy)
        void upload(e.dataTransfer.files); }}><div><h2>Start with a document</h2><p>Drop PDF, PNG, JPG, TIFF or WebP here. Up to 50 MB and 100 pages.</p></div><label className="button primary">Choose files<input ref={fileInput} type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" disabled={!!busy} onChange={e => void upload(e.target.files)} hidden/></label><details><summary>Upload options</summary><div className="upload-options"><label className="field">PDF password<input type="password" autoComplete="off" value={pdfPassword} onChange={e => setPdfPassword(e.target.value)}/></label><label className="field">Custom words (one per line)<textarea value={custom} onChange={e => setCustom(e.target.value)} maxLength={10000} placeholder="Words or phrases to detect"/></label></div></details></section>
 <section className="panel jobs" aria-label="Current jobs"><h2>Current jobs <span>{jobs.length} / 4</span></h2><p className="hint">Uploads process one at a time. Reloading this page will restore your jobs and saved review choices in this signed-in session. Completed and failed jobs expire after {Math.ceil((config?.retention_seconds || 1800) / 60)} minutes; signing out or restarting the server clears them.</p>{saving > 0 && <p role="status">Saving review changes… Wait for this message to clear before reloading.</p>}{jobsError && <p role="status">{jobsError}</p>}{!jobs.length && <p>No current jobs.</p>}<ul>{jobs.map(job => <li key={job.id}><div><strong>{job.name}</strong><span className={'job-status ' + job.status}>{({ queued: 'Queued', processing: 'Processing…', ready: 'Ready for review', failed: 'Failed' })[job.status]}</span>{job.error && <p role="alert">{job.error}</p>}{job.expires_in !== null && <small>Expires in about {Math.ceil(job.expires_in / 60)} min</small>}</div><div className="job-actions">{job.status === 'ready' && <button disabled={!docs.some(d => d.id === job.id)} aria-pressed={active === job.id} onClick={() => setActive(job.id)}>Open document</button>}{job.status !== 'processing' && <button className="danger" onClick={() => void removeJob(job.id)}>{job.status === 'queued' ? 'Cancel' : 'Delete'}</button>}</div></li>)}</ul></section>
 {docs.length > 0 && <nav className="tabs" aria-label="Documents">{docs.map(d => <button key={d.id} aria-pressed={active === d.id} onClick={() => setActive(d.id)}>{d.name}</button>)}</nav>}
 {doc && <><div className="document-heading"><h2>{doc.name}</h2><span>Expires in about {Math.ceil(doc.expires_in / 60)} min</span><button className="danger" disabled={!!busy} onClick={() => void removeJob(doc.id)}>Delete document</button></div><div className="editor"><section className="viewer"><div className="toolbar"><button disabled={!page || !!busy} onClick={() => setPage(page - 1)}>←</button><span>Page {page + 1} of {doc.pages.length}</span><button disabled={page === doc.pages.length - 1 || !!busy} onClick={() => setPage(page + 1)}>→</button><label>Zoom <select value={zoom} onChange={e => setZoom(+e.target.value)}>{[75, 100, 150, 200].map(z => <option key={z} value={z}>{z}%</option>)}</select></label><button aria-pressed={manual} onClick={() => setManual(!manual)}>{manual ? 'Drawing enabled' : 'Draw region'}</button><button disabled={!undo.length} onClick={() => { const last = undo[undo.length - 1]; setDocs(ds => ds.map(d => d.id === active ? { ...d, selections: last } : d)); setUndo(u => u.slice(0, -1)); invalidate(); }}>Undo</button></div><p className="hint">{processing ? 'Preview will load when document processing finishes.' : manual ? 'Drag over a signature, face, QR code or any detail to remove it.' : 'Select a highlighted region or a finding to change its mode.'}</p><div className="page-scroll"><div ref={stage} className={'page ' + (manual ? 'drawing' : '')} style={{ width: zoom + '%', aspectRatio: `${doc.pages[page].width}/${doc.pages[page].height}` }} onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp} onPointerCancel={() => { start.current = null; setDraft(null); }}>{imageUrl && <img src={imageUrl} alt={`Original page ${page + 1}`} draggable={false}/>}<div className="boxes">{items.filter(i => i.page === page).map(i => <button key={i.id} aria-label={`${i.category}: ${i.text || 'manual region'}`} className={'box ' + (!i.selected ? 'excluded ' : '') + (focus === i.id ? 'focused' : '')} style={boxStyle(i.box)} onClick={() => { if (!manual)
            setFocus(i.id); }}/>)}{draft && <div className="box draft" style={boxStyle(draft)}/>}</div></div></div></section>
 <aside><section className="panel"><h2>Redaction settings</h2><ModeSelect value={mode} onChange={v => { setMode(v as Mode); invalidate(); }} label="Document default"/><label className="field">Solid colour<select value={colour} onChange={e => { setColour(e.target.value); invalidate(); }}><option value="black">Black</option><option value="white">White</option></select></label><p className="hint">Individual choices override the document default. Synthetic values are obvious samples, not valid identifiers.</p></section>
 <section className="panel findings"><div className="findings-heading"><h2>Findings <span>{selected.length} selected</span></h2><div className="inline selection-actions" role="group" aria-label="Select findings"><button disabled={!items.length || selected.length === items.length} onClick={() => edit(items.map(i => ({ ...i, selected: true })))}>Select all</button><button disabled={!selected.length} onClick={() => edit(items.map(i => ({ ...i, selected: false })))}>Deselect all</button></div></div>{[...new Set(items.map(i => i.category))].map(category => <details key={category} open><summary>{category.replaceAll('_', ' ')} <span>{items.filter(i => i.category === category).length}</span></summary><label className="field">Category mode<select value="" onChange={e => { if (e.target.value)
            edit(items.map(i => i.category === category ? { ...i, mode: e.target.value === 'default' ? null : e.target.value as Mode } : i)); }}><option value="">Apply to category…</option><option value="default">Document default</option>{Object.entries(modes).map(([k, v]) => <option value={k} key={k}>{v}</option>)}</select></label>{items.filter(i => i.category === category).map(i => <div className={'finding ' + (focus === i.id ? 'active' : '')} key={i.id}><input aria-label={`Select ${i.text || 'manual region'}`} type="checkbox" checked={i.selected} onChange={e => patch(i.id, { selected: e.target.checked })}/><button onClick={() => { setFocus(i.id); setPage(i.page); }}><strong>{i.text || 'Manual region'}</strong><small>Page {i.page + 1} · {Math.round(i.confidence * 100)}% · {modes[i.mode || mode]}</small></button></div>)}</details>)}{!items.length && <p>No automatic findings. Add manual regions before exporting.</p>}</section>
 {current && <section className="panel selected-item"><h2>Selected region</h2><p>{current.text || 'Manual region'}</p><ModeSelect value={current.mode || ''} onChange={v => patch(current.id, { mode: v || null })}/>{(current.mode || mode) === 'custom' && <label className="field">Replacement<input value={current.replacement || ''} maxLength={500} onChange={e => patch(current.id, { replacement: e.target.value })}/></label>}{(current.mode || mode) === 'mask' && <label className="field">Keep trailing characters<input type="number" min={0} max={8} value={current.retain} onChange={e => patch(current.id, { retain: Math.max(0, Math.min(8, +e.target.value)) })}/></label>}<button className="danger" onClick={() => { edit(items.filter(i => i.id !== current.id)); setFocus(''); }}>Remove selection</button></section>}
 <section className="panel"><h2>Export a clean copy</h2><label className="field">Format<select value={output} onChange={e => { setOutput(e.target.value); if (e.target.value !== 'pdf') {
            setQuality('secure');
            setSearchable(false);
        } invalidate(); }}>{['pdf', 'png', 'jpg', 'tiff', 'webp'].map(f => <option value={f} key={f} disabled={doc.pages.length > 1 && !['pdf', 'tiff'].includes(f)}>{f.toUpperCase()}</option>)}</select></label>{output === 'pdf' && <><label className="field">PDF processing<select value={quality} onChange={e => { setQuality(e.target.value); setSearchable(false); invalidate(); }}><option value="secure">Secure: rebuild from clean pixels</option><option value="native">Preserve quality (advanced)</option></select></label>{quality === 'secure' && <label className="check"><input type="checkbox" checked={searchable} onChange={e => { setSearchable(e.target.checked); invalidate(); }}/>Make clean pages searchable with OCR</label>}{quality === 'native' && <p className="warning">Preserves unselected source content, including hidden text. Use secure mode for untrusted documents. Inspect the exported file carefully.</p>}</>}{doc.warnings.map(w => <p className="hint" key={w}>{w}</p>)}<button className="primary wide" disabled={!!busy || processing} onClick={() => void makePreview()}>Build redacted preview</button></section></aside></div>
 {preview && <section className="export-preview"><div><h2>Review the exported copy</h2><p>This preview uses the exact file that will be downloaded.</p><label className="check"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)}/>I reviewed all pages and selected regions.</label><button className="primary" disabled={!confirmed} onClick={download}>Download {output.toUpperCase()}</button></div><div className="export-canvas">{output === 'pdf' ? <PdfPreview blob={preview}/> : output === 'tiff' ? <p>TIFF preview is unavailable in most browsers. Choose PDF to inspect all pages, or review the original selections before downloading TIFF.</p> : <img src={previewUrl} alt="Permanently redacted output"/>}</div></section>}</>}
 <footer>Temporary workspace · No document history · Delete documents when you finish.</footer></main></>;
}
createRoot(document.getElementById('root')!).render(<App />);

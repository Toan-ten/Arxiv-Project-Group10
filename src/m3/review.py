"""Dựng trang HTML ngoại tuyến để gán nhãn thủ công một gói ``manual_review/``.

Trang đọc ``labels.csv`` và ``source.json`` do ``python -m scripts.m3 review`` tạo,
hiện mỗi BibTeX entry cùng toàn bộ reference có arXiv ID của chính bài đó, và xuất lại
CSV cùng cột (``groundtruth_arxiv_id`` = arXiv ID, ``NO_MATCH`` hoặc ``UNRESOLVED``).

Ứng viên được sắp theo độ giống tiêu đề chỉ để dễ tìm; trang không chọn sẵn đáp án.
Tiến độ lưu trong ``localStorage`` của trình duyệt và có thể nạp lại từ CSV đã xuất.
"""
from __future__ import annotations

import html
import hashlib
import csv
import json
from difflib import SequenceMatcher
from pathlib import Path

from src.m3.rules import match_entry
from src.m3.labels import write_manual_template
from src.m3.data import Publication
from src.m3.artifacts import write_json


def _norm(value) -> str:
    return " ".join(str(value or "").lower().split())


def build_payload(review_dir: Path) -> dict:
    with (review_dir / "labels.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    source = json.loads((review_dir / "source.json").read_text(encoding="utf-8"))
    papers = []
    for aid in dict.fromkeys(r["arxiv_id"] for r in rows):
        entries_by_key = {e["citation_key"]: e for e in source[aid]["entries"]}
        refs = source[aid]["references"]
        entries = []
        for row in (r for r in rows if r["arxiv_id"] == aid):
            entry = entries_by_key[row["citation_key"]]
            title = _norm(entry.get("title"))
            ranked = sorted(
                ({"id": r["ref_arxiv_id"], "title": r.get("ref_title"), "authors": r.get("ref_authors") or [],
                  "date": r.get("ref_submission_date"),
                  "sim": round(SequenceMatcher(None, title, _norm(r.get("ref_title"))).ratio(), 3) if title else 0.0}
                 for r in refs),
                key=lambda c: (-c["sim"], c["id"]),
            )
            entries.append({
                "key": row["citation_key"], "fingerprint": row.get("input_fingerprint", ""),
                "type": entry.get("entry_type"), "title": entry.get("title"),
                "authors": entry.get("authors") or [], "year": entry.get("year"),
                "journal": entry.get("journal"), "doi": entry.get("doi"), "url": entry.get("url"),
                "candidates": ranked,
                "suggestion": {"ref_arxiv_id": match_entry(entry, refs).ref_arxiv_id,
                               "rule": match_entry(entry, refs).rule},
                "prefill": {k: row.get(k, "") for k in ("groundtruth_arxiv_id", "reviewer", "evidence")},
            })
        papers.append({"arxiv_id": aid, "entries": entries, "references": len(refs)})
    return {"papers": papers}


PAGE = r"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gán nhãn M3 — __TITLE__</title>
<style>
:root{--fg:#1d2329;--muted:#5b6670;--line:#d5dbe0;--bg:#fff;--soft:#f3f5f7;--ok:#1f7a4d;--warn:#9a5b00;--accent:#2457a6}
@media (prefers-color-scheme:dark){:root{--fg:#e6e9ec;--muted:#9aa5ae;--line:#3a434b;--bg:#15191d;--soft:#1f252b;--ok:#5cc28f;--warn:#e0a34a;--accent:#7aa7f0}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,sans-serif;color:var(--fg);background:var(--bg)}
header{position:sticky;top:0;z-index:2;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 20px;display:flex;flex-wrap:wrap;gap:12px;align-items:center}
header h1{font-size:17px;margin:0 12px 0 0}header input{font:inherit;padding:5px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
button{font:inherit;padding:6px 12px;border:1px solid var(--line);border-radius:6px;background:var(--soft);color:var(--fg);cursor:pointer}
button.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
#progress{color:var(--muted);font-variant-numeric:tabular-nums}
main{max-width:1150px;margin:0 auto;padding:10px 20px 60px}
.paper>h2{font-size:16px;margin:28px 0 6px}.paper>h2 small{color:var(--muted);font-weight:normal}
.entry{border:1px solid var(--line);border-radius:8px;margin:10px 0;padding:12px 14px}
.entry.done{border-left:4px solid var(--ok)}.entry.pending{border-left:4px solid var(--warn)}
.bib{display:grid;grid-template-columns:110px 1fr;gap:2px 10px;margin-bottom:8px}.bib dt{color:var(--muted)}.bib dd{margin:0}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-top:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:normal}td.num{font-variant-numeric:tabular-nums;color:var(--muted);white-space:nowrap}
tr.hidden{display:none}.choices{display:flex;gap:16px;margin:8px 0;flex-wrap:wrap}
textarea{width:100%;font:inherit;padding:6px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
.more{margin-top:4px}.muted{color:var(--muted)}a{color:var(--accent)}
</style></head><body>
<header><h1>Gán nhãn thủ công M3 — __TITLE__</h1>
<label>Người gán <input id="reviewer" size="18" placeholder="Họ tên"></label>
<span id="progress"></span>
<button id="next">Entry chưa xong tiếp theo</button>
<label><button id="importBtn" type="button">Nạp CSV</button><input id="import" type="file" accept=".csv" hidden></label>
<button id="export" class="primary">Xuất labels.csv</button></header>
<main>
<p class="muted">Mỗi entry: đọc BibTeX, so với các reference có arXiv ID của cùng bài. Chọn đúng một arXiv ID khi chắc chắn cùng tài liệu; chọn
<b>NO_MATCH</b> khi đã xem hết danh sách mà không có; chọn <b>UNRESOLVED</b> khi chưa đủ bằng chứng. Ghi bằng chứng ngắn (ví dụ "tiêu đề + tác giả + năm khớp", "DOI khớp", "không có ứng viên cùng chủ đề").
Cột "giống" chỉ là độ giống tiêu đề để dễ tìm, không phải đáp án.</p>
<div id="papers"></div></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const DATA = JSON.parse(document.getElementById('data').textContent);
const STORE = 'm3-review:' + '__STORE__';
const state = JSON.parse(localStorage.getItem(STORE) || '{}');
const all = [];
const el = (tag, attrs = {}, ...kids) => { const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) { if (k === 'class') n.className = v; else if (k.startsWith('on')) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v); }
  for (const c of kids) n.append(c instanceof Node ? c : document.createTextNode(c ?? '')); return n; };
const id = (aid, key) => aid + '\u0000' + key;
function save() { localStorage.setItem(STORE, JSON.stringify(state)); progress(); }
function progress() {
  let done = 0, nomatch = 0, unres = 0;
  for (const it of all) { const s = state[it.id] || {}; const ok = s.truth && s.evidence && s.truth !== 'UNRESOLVED';
    if (ok) done++; if (s.truth === 'NO_MATCH') nomatch++; if (s.truth === 'UNRESOLVED') unres++;
    it.node.classList.toggle('done', !!ok); it.node.classList.toggle('pending', !ok); }
  document.getElementById('progress').textContent = `Đã quyết ${done}/${all.length} entry · NO_MATCH ${nomatch} · UNRESOLVED ${unres}`;
}
const reviewer = document.getElementById('reviewer');
reviewer.value = state.__reviewer || '';
reviewer.addEventListener('input', () => { state.__reviewer = reviewer.value.trim(); save(); });
for (const paper of DATA.papers) {
  const box = el('section', {class: 'paper'}, el('h2', {}, `${paper.arxiv_id} `,
    el('small', {}, `${paper.entries.length} entry · ${paper.references} reference có arXiv ID · `),
    el('a', {href: `https://arxiv.org/abs/${paper.arxiv_id}`, target: '_blank', rel: 'noopener'}, 'arXiv')));
  for (const e of paper.entries) {
    const key = id(paper.arxiv_id, e.key);
    if (!state[key] && e.prefill.groundtruth_arxiv_id) state[key] = {truth: e.prefill.groundtruth_arxiv_id, evidence: e.prefill.evidence};
    const s = state[key] || (state[key] = {});
    const name = 'c' + all.length;
    const bib = el('dl', {class: 'bib'});
    const add = (k, v) => { if (v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length)) bib.append(el('dt', {}, k), el('dd', {}, Array.isArray(v) ? v.join('; ') : String(v))); };
    add('citation_key', e.key); add('loại', e.type); add('tiêu đề', e.title); add('tác giả', e.authors); add('năm', e.year);
    add('journal', e.journal); add('doi', e.doi); add('url', e.url);
    const radio = (value) => { const r = el('input', {type: 'radio', name, value}); if (s.truth === value) r.checked = true;
      r.addEventListener('change', () => { s.truth = value; save(); }); return r; };
    const table = el('table', {}, el('tr', {}, el('th', {}, ''), el('th', {}, 'arXiv ID'), el('th', {}, 'tiêu đề reference'), el('th', {}, 'tác giả'), el('th', {}, 'ngày'), el('th', {}, 'giống')));
    e.candidates.forEach((c, i) => {
      const tr = el('tr', {class: i >= 8 && s.truth !== c.id ? 'hidden extra' : ''}, el('td', {}, radio(c.id)),
        el('td', {}, el('a', {href: `https://arxiv.org/abs/${c.id}`, target: '_blank', rel: 'noopener'}, c.id)),
        el('td', {}, c.title || ''), el('td', {}, (c.authors || []).slice(0, 4).join('; ') + ((c.authors || []).length > 4 ? '; …' : '')),
        el('td', {class: 'num'}, c.date || ''), el('td', {class: 'num'}, c.sim.toFixed(2)));
      table.append(tr); });
    const more = e.candidates.length > 8 ? el('button', {class: 'more', type: 'button', onclick: (ev) => {
      table.querySelectorAll('tr.extra').forEach(t => t.classList.toggle('hidden')); }}, `Hiện/ẩn ${e.candidates.length - 8} ứng viên còn lại`) : '';
    const choices = el('div', {class: 'choices'}, el('label', {}, radio('NO_MATCH'), ' NO_MATCH (đã xem hết, không có)'),
      el('label', {}, radio('UNRESOLVED'), ' UNRESOLVED (chưa quyết)'));
    const ev = el('textarea', {rows: 2, placeholder: 'Bằng chứng'}); ev.value = s.evidence || '';
    ev.addEventListener('input', () => { s.evidence = ev.value.trim(); save(); });
    const hint = el('p', {class: 'muted'}, `Gợi ý quy tắc: ${e.suggestion.ref_arxiv_id || 'chưa xác định'} (${e.suggestion.rule}). Hãy tự kiểm tra trước khi chọn.`);
    const node = el('article', {class: 'entry'}, bib, hint, table, more, choices, ev);
    box.append(node); all.push({id: key, aid: paper.arxiv_id, entry: e, node});
  }
  document.getElementById('papers').append(box);
}
if (!state.__reviewer) { const r = DATA.papers.flatMap(p => p.entries).map(e => e.prefill.reviewer).find(Boolean); if (r) { state.__reviewer = r; reviewer.value = r; } }
progress();
document.getElementById('next').addEventListener('click', () => {
  const it = all.find(x => { const s = state[x.id] || {}; return !(s.truth && s.evidence && s.truth !== 'UNRESOLVED'); });
  if (it) it.node.scrollIntoView({behavior: 'smooth', block: 'start'}); });
const q = v => /[",\n\r]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
document.getElementById('export').addEventListener('click', () => {
  if (!state.__reviewer) { alert('Nhập tên người gán trước khi xuất.'); return; }
  const lines = ['arxiv_id,citation_key,groundtruth_arxiv_id,reviewer,evidence,input_fingerprint'];
  for (const it of all) { const s = state[it.id] || {};
    lines.push([it.aid, it.entry.key, s.truth || '', s.truth ? state.__reviewer : '', s.evidence || '', it.entry.fingerprint].map(v => q(String(v))).join(',')); }
  const blob = new Blob([lines.join('\n') + '\n'], {type: 'text/csv'});
  const a = el('a', {href: URL.createObjectURL(blob), download: 'labels___STORE__.csv'}); document.body.append(a); a.click(); a.remove(); });
document.getElementById('importBtn').addEventListener('click', () => document.getElementById('import').click());
document.getElementById('import').addEventListener('change', async (ev) => {
  const text = await ev.target.files[0].text(); const rows = []; let row = [], cell = '', inq = false;
  for (let i = 0; i < text.length; i++) { const ch = text[i];
    if (inq) { if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (ch === '"') inq = false; else cell += ch; }
    else if (ch === '"') inq = true; else if (ch === ',') { row.push(cell); cell = ''; }
    else if (ch === '\n' || ch === '\r') { if (ch === '\r' && text[i + 1] === '\n') i++; row.push(cell); rows.push(row); row = []; cell = ''; }
    else cell += ch; }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  const head = rows.shift(); const col = n => head.indexOf(n); let n = 0;
  for (const r of rows) { if (r.length < head.length) continue; const key = id(r[col('arxiv_id')], r[col('citation_key')]);
    if (!all.some(x => x.id === key)) continue; state[key] = {truth: r[col('groundtruth_arxiv_id')], evidence: r[col('evidence')]};
    if (r[col('reviewer')]) state.__reviewer = r[col('reviewer')]; n++; }
  save(); location.reload(); });
</script></body></html>
"""



def write_review(publications: list[Publication], directory: str | Path, *,
                 title: str = "M3") -> Path:
    """Create a complete offline review package without replacing human work."""
    directory = Path(directory)
    if directory.exists() and any(directory.iterdir()):
        raise FileExistsError(f"Review directory is not empty: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    write_manual_template(directory / "labels.csv", publications)
    source = {p.arxiv_id: {"entries": p.entries, "references": p.references}
              for p in sorted(publications, key=lambda p: p.arxiv_id)}
    write_json(directory / "source.json", source)
    payload = build_payload(directory)
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    store = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()[:20]
    page = PAGE.replace("__TITLE__", html.escape(title)).replace(
        "__STORE__", store).replace("__DATA__", data)
    path = directory / "review.html"
    path.write_text(page, encoding="utf-8")
    return path

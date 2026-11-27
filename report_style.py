#!/usr/bin/env python3
"""
Shared Report Style Module
Provides unified dark-theme CSS, sortable-table JS, navigation bar,
and "How This Report Works" helpers for all portfolio report generators.
"""

from datetime import date, datetime


def get_base_css() -> str:
    """Return unified dark-theme CSS used by every report."""
    return """
    * { margin:0; padding:0; box-sizing:border-box; }
    body { font-family:'Segoe UI',Arial,sans-serif; background:#0d1117; color:#c9d1d9; line-height:1.6; padding:0; margin:0; }
    .container { width:100%; padding:20px 24px; }

    /* ── Navigation Bar ── */
    .nav-bar { background:#161b22; border-bottom:1px solid #30363d; padding:10px 24px; display:flex; align-items:center; gap:16px; flex-wrap:wrap; position:sticky; top:0; z-index:100; }
    .nav-bar a { color:#58a6ff; text-decoration:none; font-weight:600; font-size:0.95em; }
    .nav-bar a:hover { text-decoration:underline; }
    .nav-bar .sep { color:#30363d; }
    .nav-bar .current { color:#c9d1d9; font-weight:400; }

    /* ── Headers ── */
    h1 { color:#58a6ff; text-align:center; margin:20px 0 5px; font-size:2em; }
    h2 { color:#58a6ff; margin:0 0 15px; padding-bottom:8px; border-bottom:1px solid #30363d; font-size:1.4em; }
    h3 { color:#c9d1d9; margin:0 0 10px; font-size:1.15em; }
    .subtitle { text-align:center; color:#8b949e; margin-bottom:25px; font-size:1.05em; }

    /* ── Cards & Sections ── */
    .section { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:20px; margin-bottom:20px; }
    .cards { display:flex; flex-wrap:wrap; gap:15px; margin-bottom:20px; justify-content:center; }
    .card { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:16px 20px; min-width:160px; text-align:center; flex:1 1 160px; }
    .card .label { color:#8b949e; font-size:0.85em; margin-bottom:4px; }
    .card .value { font-size:1.7em; font-weight:bold; }
    .card .sub { color:#8b949e; font-size:0.8em; margin-top:3px; }

    /* ── Grids ── */
    .summary-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:15px; margin-bottom:20px; }
    .reports-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(280px,1fr)); gap:12px; }

    /* ── How-It-Works / Methodology ── */
    .how-it-works { background:#1c2128; border-left:4px solid #58a6ff; padding:16px 20px; margin:15px 0; border-radius:0 8px 8px 0; }
    .how-it-works h3 { color:#58a6ff; margin-bottom:8px; }
    .how-it-works p, .how-it-works li { color:#8b949e; font-size:0.9em; line-height:1.7; }
    .how-it-works ul { padding-left:20px; margin:6px 0; }
    .methodology { background:#1c2128; border-left:4px solid #58a6ff; padding:12px 16px; margin:15px 0; font-size:0.9em; color:#8b949e; border-radius:0 6px 6px 0; }

    /* ── Table Wrapper (scrollable, frozen header + 1st col) ── */
    .table-wrapper { overflow:auto; max-height:80vh; border:1px solid #30363d; border-radius:8px; margin:10px 0; position:relative; }
    table { width:100%; border-collapse:separate; border-spacing:0; font-size:0.85em; }
    thead th { background:#21262d; color:#58a6ff; padding:10px 8px; text-align:left; position:sticky; top:0; z-index:10; cursor:pointer; white-space:nowrap; border-bottom:2px solid #30363d; user-select:none; }
    thead th:first-child { position:sticky; left:0; z-index:15; }
    tbody td { padding:8px; border-bottom:1px solid #21262d; white-space:nowrap; }
    tbody td:first-child { position:sticky; left:0; z-index:5; background:#161b22; font-weight:600; border-right:1px solid #30363d; }
    tbody tr:hover { background:#1c2128; }
    tbody tr:hover td:first-child { background:#1c2128; }
    th .sort-arrow { font-size:0.7em; margin-left:3px; opacity:0.5; }
    th.sort-asc .sort-arrow::after { content:'▲'; }
    th.sort-desc .sort-arrow::after { content:'▼'; }

    /* ── Conditional Colors ── */
    .positive { color:#3fb950; }
    .negative { color:#f85149; }
    .neutral  { color:#d29922; }
    .profit   { color:#3fb950; font-weight:bold; }
    .loss     { color:#f85149; font-weight:bold; }
    .overbought { color:#f0883e; font-weight:bold; }
    .oversold   { color:#a371f7; font-weight:bold; }

    /* ── Report Link Buttons (for master/index) ── */
    .report-link { display:block; background:#21262d; color:#c9d1d9; text-decoration:none; padding:14px 18px; border-radius:8px; border:1px solid #30363d; transition:all 0.2s ease; font-weight:500; }
    .report-link:hover { background:#30363d; border-color:#58a6ff; transform:translateY(-2px); }
    .dataset-link { border-left:4px solid #3fb950; }
    .portfolio-link { border-left:4px solid #f0883e; }
    .analytics-link { border-left:4px solid #a371f7; }
    .filter-link { border-left:4px solid #58a6ff; }

    /* ── Misc ── */
    .bar { display:inline-block; height:18px; border-radius:3px; }
    .footer { text-align:center; color:#484f58; margin-top:30px; padding:20px; font-size:0.85em; border-top:1px solid #21262d; }
    .config-info { background:#1c2128; border-left:4px solid #58a6ff; padding:15px; border-radius:0 6px 6px 0; margin:15px 0; }
    .config-info .config-label { font-weight:600; color:#58a6ff; }
    .sort-hint { color:#484f58; font-size:0.8em; margin:4px 0 8px; }

    /* ── Quick Actions ── */
    .quick-actions { display:flex; gap:12px; flex-wrap:wrap; margin:15px 0; }
    .action-btn { background:#21262d; color:#58a6ff; padding:10px 20px; border-radius:20px; text-decoration:none; font-weight:500; border:1px solid #30363d; transition:all 0.2s; font-size:0.9em; }
    .action-btn:hover { background:#30363d; border-color:#58a6ff; }

    /* ── Guide Section (What / How / Actions) ── */
    .report-guide { background:#1c2128; border-radius:8px; padding:18px; margin:15px 0; }
    .guide-section { margin:12px 0; }
    .guide-section h3 { color:#58a6ff; font-size:1em; margin-bottom:4px; }
    .guide-section p { color:#8b949e; font-size:0.9em; line-height:1.6; }

    /* ── Filter Sidebar ── */
    .filter-selector { margin:15px 0; }
    .filter-selector h3 { color:#58a6ff; margin-bottom:8px; }
    .filter-selector ul { list-style:none; padding:0; display:grid; grid-template-columns:repeat(auto-fill,minmax(250px,1fr)); gap:4px; }
    .filter-selector li { padding:4px 0; }
    .filter-selector li a { color:#58a6ff; text-decoration:none; font-size:0.85em; }
    .filter-selector li a:hover { text-decoration:underline; }

    /* ── Chart Sections ── */
    .chart-section { margin:15px 0; }
    .chart-container { margin:10px 0; }

    /* ── Animations ── */
    @keyframes pulse { 0%,100%{box-shadow:0 0 15px rgba(88,166,255,0.2);} 50%{box-shadow:0 0 25px rgba(88,166,255,0.4);} }
    .highlight { animation:pulse 2.5s infinite; border-color:#58a6ff !important; }


    /* ── Modern UI: tabs, chips, filter bar, tags ── */
    .ui-tabs { display:flex; flex-wrap:wrap; gap:6px; margin:10px 0 12px; border-bottom:1px solid #30363d; padding-bottom:8px; }
    .ui-tab { --c:#58a6ff; background:transparent; color:#8b949e; border:1px solid transparent; border-radius:8px 8px 0 0;
              padding:7px 14px; font-size:0.9em; cursor:pointer; font-weight:600; transition:all .15s; }
    .ui-tab:hover { color:#e6edf3; background:#161b22; }
    .ui-tab.active { color:#e6edf3; background:#161b22; border-color:#30363d; border-bottom:2px solid var(--c); }
    .ui-tab .cnt, .ui-chip .cnt { background:#30363d; color:#c9d1d9; border-radius:999px; padding:0 7px; margin-left:6px; font-size:0.8em; }
    .ui-panel { display:none; } .ui-panel.active { display:block; animation:fadeIn .15s ease; }
    @keyframes fadeIn { from{opacity:.4} to{opacity:1} }
    .ui-filter { position:sticky; top:42px; z-index:60; display:flex; flex-wrap:wrap; gap:8px 18px; align-items:center;
                 background:rgba(13,17,23,0.93); backdrop-filter:blur(8px); border:1px solid #30363d; border-radius:12px;
                 padding:8px 12px; margin:10px 0; }
    .ui-filter .grp { display:flex; flex-wrap:wrap; gap:5px; align-items:center; }
    .ui-filter .lbl { color:#8b949e; font-size:0.72em; text-transform:uppercase; letter-spacing:.06em; margin-right:2px; }
    .ui-chip { --c:#58a6ff; background:#161b22; color:#8b949e; border:1px solid #30363d; border-radius:999px;
               padding:3px 11px; font-size:0.82em; cursor:pointer; transition:all .15s; }
    .ui-chip:hover { border-color:var(--c); color:#e6edf3; }
    .ui-chip.active { background:color-mix(in srgb, var(--c) 18%, #161b22); border-color:var(--c); color:#e6edf3; }
    .ui-search { background:#0d1117; color:#e6edf3; border:1px solid #30363d; border-radius:999px; padding:4px 12px; min-width:170px; font-size:0.85em; }
    .ui-search:focus { outline:none; border-color:#58a6ff; }
    .ui-count { color:#8b949e; font-size:0.8em; }
    .tag { display:inline-block; border-radius:999px; padding:0 8px; margin:1px 2px; font-size:0.78em; font-weight:600;
           border:1px solid color-mix(in srgb, var(--c,#8b949e) 55%, transparent); color:var(--c,#8b949e);
           background:color-mix(in srgb, var(--c,#8b949e) 12%, transparent); white-space:nowrap; }
    .kpi-row { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin:12px 0; }
    .kpi { background:#161b22; border:1px solid #30363d; border-left:4px solid var(--c,#58a6ff); border-radius:10px; padding:10px 12px; text-decoration:none; display:block; }
    a.kpi:hover { border-color:var(--c,#58a6ff); transform:translateY(-1px); }
    .kpi .k-label { color:#8b949e; font-size:0.75em; text-transform:uppercase; letter-spacing:.05em; }
    .kpi .k-value { color:var(--c,#e6edf3); font-size:1.5em; font-weight:700; line-height:1.2; }
    .kpi .k-sub { color:#8b949e; font-size:0.78em; }
    a.sym { color:#e6edf3; text-decoration:none; border-bottom:1px dotted #484f58; }
    a.sym:hover { color:#58a6ff; border-bottom-color:#58a6ff; }
    details.compact > summary { cursor:pointer; color:#58a6ff; font-weight:600; padding:6px 0; }

    /* ── Responsive ── */
    @media (max-width:768px) {
        .container { padding:10px 12px; }
        h1 { font-size:1.5em; }
        h2 { font-size:1.15em; }
        .nav-bar { padding:8px 12px; font-size:0.85em; }
        .cards { gap:8px; }
        .card { min-width:120px; padding:10px; }
        .card .value { font-size:1.3em; }
        .summary-grid { grid-template-columns:1fr 1fr; gap:8px; }
        .reports-grid { grid-template-columns:1fr; }
        table { font-size:0.75em; }
        thead th, tbody td { padding:6px 4px; }
        .report-guide { padding:12px; }
        .quick-actions { justify-content:center; }
        .filter-selector ul { grid-template-columns:1fr; }
    }
    @media (max-width:480px) {
        .summary-grid { grid-template-columns:1fr; }
        .card { min-width:100%; }
    }
"""


def get_sortable_table_js() -> str:
    """Return JS that sorts any table when a <th> is clicked."""
    return """
    function sortTable(header) {
        const table = header.closest('table');
        const tbody = table.querySelector('tbody');
        const rows = Array.from(tbody.querySelectorAll('tr'));
        const idx = Array.from(header.parentNode.children).indexOf(header);
        const asc = !header.classList.contains('sort-asc');

        // Reset all headers
        header.parentNode.querySelectorAll('th').forEach(th => {
            th.classList.remove('sort-asc','sort-desc');
        });
        header.classList.add(asc ? 'sort-asc' : 'sort-desc');

        rows.sort((a,b) => {
            let va = a.children[idx]?.textContent.trim() || '';
            let vb = b.children[idx]?.textContent.trim() || '';
            // Strip currency/percent symbols for numeric sort
            let na = parseFloat(va.replace(/[₹,%★☆x]/g,'').replace(/,/g,''));
            let nb = parseFloat(vb.replace(/[₹,%★☆x]/g,'').replace(/,/g,''));
            if (!isNaN(na) && !isNaN(nb)) return asc ? na-nb : nb-na;
            return asc ? va.localeCompare(vb) : vb.localeCompare(va);
        });
        rows.forEach(r => tbody.appendChild(r));
    }

    /* ── Tabs: buttons [data-tab-group][data-tab], panels [data-tab-panel="group:tab"] ── */
    function uiTab(group, tab) {
        document.querySelectorAll('[data-tab-group="'+group+'"]').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
        document.querySelectorAll('[data-tab-panel^="'+group+':"]').forEach(p => p.classList.toggle('active', p.dataset.tabPanel === group+':'+tab));
        if (window.Plotly) document.querySelectorAll('[data-tab-panel="'+group+':'+tab+'"] .js-plotly-plot').forEach(g => Plotly.Plots.resize(g));
    }
    /* ── Chip filters: rows carry data-tags="a b c"; chips [data-filter-for][data-group][data-tag].
          OR within a group, AND across groups; search box [data-search-for] matches row text. ── */
    function uiFilter(target) {
        const root = document.getElementById(target); if (!root) return;
        const groups = {};
        document.querySelectorAll('.ui-chip[data-filter-for="'+target+'"].active[data-tag]').forEach(c => {
            (groups[c.dataset.group] = groups[c.dataset.group] || []).push(c.dataset.tag);
        });
        const sb = document.querySelector('[data-search-for="'+target+'"]');
        const qs = sb ? sb.value.split(',').map(x => x.trim().toUpperCase()).filter(Boolean) : [];
        let shown = 0;
        root.querySelectorAll('tbody tr, .ui-item').forEach(tr => {
            const tags = (' ' + (tr.dataset.tags || '') + ' ');
            let ok = Object.values(groups).every(list => list.some(t => tags.includes(' '+t+' ')));
            if (ok && qs.length) { const txt = (tr.dataset.sym || tr.textContent).toUpperCase(); ok = qs.some(q => txt.includes(q)); }
            tr.style.display = ok ? '' : 'none'; if (ok) shown++;
        });
        const cnt = document.querySelector('[data-count-for="'+target+'"]'); if (cnt) cnt.textContent = shown + ' shown';
        document.querySelectorAll('.ui-chip[data-filter-for="'+target+'"][data-all]').forEach(a => {
            const g = a.dataset.group; a.classList.toggle('active', !groups[g]);
        });
    }
    function uiChip(btn) {
        const t = btn.dataset.filterFor, g = btn.dataset.group;
        if (btn.hasAttribute('data-all')) {
            document.querySelectorAll('.ui-chip[data-filter-for="'+t+'"][data-group="'+g+'"][data-tag]').forEach(c => c.classList.remove('active'));
        } else { btn.classList.toggle('active'); }
        uiFilter(t);
    }
    document.addEventListener('DOMContentLoaded', () => {
        const q = new URLSearchParams(location.search).get('s');
        document.querySelectorAll('[data-search-for]').forEach(sb => { if (q) sb.value = q; uiFilter(sb.dataset.searchFor); });
        const tab = new URLSearchParams(location.search).get('tab');
        if (tab && tab.includes(':')) { const [g, t] = tab.split(':'); uiTab(g, t); }
    });
"""


def get_nav_bar(current_title: str) -> str:
    """Return a sticky navigation bar linking back to index.html."""
    return f"""
    <nav class="nav-bar">
        <a href="index.html">&#127968; Home</a>
        <span class="sep">&#8250;</span>
        <span class="current">{current_title}</span>
    </nav>
"""


def get_how_it_works(title: str, items: list) -> str:
    """Return a 'How This Report Works' section.

    Args:
        title: Section heading (e.g. "How This Report Works")
        items: List of (label, description) tuples.
    """
    rows = ""
    for label, desc in items:
        rows += f"            <li><strong>{label}:</strong> {desc}</li>\n"
    return f"""
    <div class="how-it-works">
        <h3>&#128214; {title}</h3>
        <ul>
{rows}        </ul>
    </div>
"""


def get_report_header(title: str, subtitle: str = "", nav_title: str = "") -> str:
    """Return standard dark-theme HTML head + opening body/container + nav bar.

    Args:
        title: Page <title> and <h1>
        subtitle: Optional subtitle below h1
        nav_title: Nav bar current page label (defaults to title)
    """
    nav = get_nav_bar(nav_title or title)
    sub_html = f'    <p class="subtitle">{subtitle}</p>' if subtitle else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>{get_base_css()}</style>
<script>{get_sortable_table_js()}</script>
</head>
<body>
{nav}
<div class="container">
    <h1>{title}</h1>
{sub_html}
"""


def get_report_footer() -> str:
    """Return standard footer + closing tags."""
    return f"""
    <div class="footer">
        Generated on {datetime.now().strftime('%B %d, %Y at %I:%M %p')} &bull; Portfolio Analysis System v2.0
    </div>
</div>
</body>
</html>
"""


def html_escape(value) -> str:
    """Escape a value for safe insertion into HTML (prevents injection/XSS).

    Any value type is accepted and converted to ``str`` first.
    """
    import html as _html
    return _html.escape(str(value), quote=True)


def render_table(columns, rows, sortable: bool = True, sort_hint: bool = True,
                 table_id: str = None, row_attrs=None) -> str:
    """Render a sortable, frozen-header HTML table from data.

    Centralizes table generation that was previously duplicated (and
    inconsistently escaped) across report modules.

    Args:
        columns: List of header labels (str). Headers are NOT escaped so callers
            may pass small HTML snippets (e.g. arrows); pass plain text normally.
        rows: List of rows. Each row is a list of cells. A cell may be:
            - a scalar (str/number) -> escaped and rendered as text, or
            - a dict with keys:
                'text'  : cell content (escaped unless 'html' is True),
                'class' : optional CSS class for the <td>,
                'html'  : if True, 'text' is treated as raw HTML (caller-safe),
                'align' : optional text alignment ('left'/'center'/'right').
        sortable: If True, headers get the onclick sort handler.
        sort_hint: If True, prepend a "Click any column header to sort" hint.
        table_id: Optional id for the wrapper (target for ``render_filter_bar``).
        row_attrs: Optional list (parallel to ``rows``) of dicts of extra <tr>
            attributes, e.g. ``{'data-tags': 'stage4 exit', 'data-sym': 'BEL'}``.

    Returns:
        HTML string containing an optional hint plus a ``.table-wrapper`` table.
    """
    # Header
    th_parts = []
    for col in columns:
        onclick = ' onclick="sortTable(this)"' if sortable else ''
        th_parts.append(f'<th{onclick}>{col}</th>')
    header_html = '<thead><tr>' + ''.join(th_parts) + '</tr></thead>'

    # Body (build as list then join — avoids string concatenation in loops)
    body_parts = []
    for ri, row in enumerate(rows):
        cell_parts = []
        for cell in row:
            if isinstance(cell, dict):
                raw = cell.get('text', '')
                content = str(raw) if cell.get('html') else html_escape(raw)
                attrs = ''
                css = cell.get('class')
                if css:
                    attrs += f' class="{css}"'
                align = cell.get('align')
                if align:
                    attrs += f' style="text-align:{align}"'
                cell_parts.append(f'<td{attrs}>{content}</td>')
            else:
                cell_parts.append(f'<td>{html_escape(cell)}</td>')
        tr_attr = ''
        if row_attrs and ri < len(row_attrs) and row_attrs[ri]:
            tr_attr = ''.join(f' {k}="{html_escape(v)}"' for k, v in row_attrs[ri].items())
        body_parts.append(f'<tr{tr_attr}>' + ''.join(cell_parts) + '</tr>')
    body_html = '<tbody>' + ''.join(body_parts) + '</tbody>'

    hint = '<p class="sort-hint">Click any column header to sort</p>' if (sortable and sort_hint) else ''
    return f"""{hint}
<div class="table-wrapper"{f' id="{table_id}"' if table_id else ''}>
<table>
{header_html}
{body_html}
</table>
</div>"""



# ──────────────────────────────────────────────────────────────────────
# Modern UI helpers (tabs, chip filters, tags, KPIs, cross-links)
# ──────────────────────────────────────────────────────────────────────
def _slug(text) -> str:
    import re as _re
    return _re.sub(r'[^a-z0-9]+', '-', str(text).lower()).strip('-') or 'x'


def render_tabs(group: str, tabs, default: int = 0) -> str:
    """Render tab buttons + panels. ``tabs`` = list of (label, html[, count[, color]])."""
    btns, panels = [], []
    for i, t in enumerate(tabs):
        label, body = t[0], t[1]
        count = t[2] if len(t) > 2 else None
        color = t[3] if len(t) > 3 else '#58a6ff'
        key = _slug(label)
        act = ' active' if i == default else ''
        cnt = f"<span class='cnt'>{count}</span>" if count is not None else ''
        btns.append(f"<button class='ui-tab{act}' style='--c:{color}' data-tab-group='{group}' data-tab='{key}' "
                    f"onclick=\"uiTab('{group}','{key}')\">{label}{cnt}</button>")
        panels.append(f"<div class='ui-panel{act}' data-tab-panel='{group}:{key}'>{body}</div>")
    return f"<div class='ui-tabs'>{''.join(btns)}</div>{''.join(panels)}"


def render_filter_bar(target_id: str, groups, search: bool = True, placeholder: str = 'Symbols e.g. BSE, BEL') -> str:
    """Chip filter bar for a table/list rendered with ``row_attrs={'data-tags': ...}``.

    ``groups`` = list of (group_label, [(tag, label, count, color), ...]).
    OR within a group, AND across groups. Each group gets an 'All' reset chip.
    """
    parts = []
    for glabel, chips in groups:
        g = _slug(glabel)
        html = (f"<span class='lbl'>{html_escape(glabel)}</span>"
                f"<button class='ui-chip active' data-all data-filter-for='{target_id}' data-group='{g}' "
                f"onclick='uiChip(this)'>All</button>")
        for chip in chips:
            tag, label = chip[0], chip[1]
            count = chip[2] if len(chip) > 2 else None
            color = chip[3] if len(chip) > 3 else '#58a6ff'
            cnt = f"<span class='cnt'>{count}</span>" if count is not None else ''
            html += (f"<button class='ui-chip' style='--c:{color}' data-filter-for='{target_id}' data-group='{g}' "
                     f"data-tag='{html_escape(tag)}' onclick='uiChip(this)'>{label}{cnt}</button>")
        parts.append(f"<div class='grp'>{html}</div>")
    if search:
        parts.append(f"<div class='grp'><input class='ui-search' type='search' data-search-for='{target_id}' "
                     f"placeholder='{html_escape(placeholder)}' oninput=\"uiFilter('{target_id}')\">"
                     f"<span class='ui-count' data-count-for='{target_id}'></span></div>")
    return f"<div class='ui-filter'>{''.join(parts)}</div>"


def tag_pill(text, color: str = '#8b949e', title: str = '') -> str:
    t = f" title='{html_escape(title)}'" if title else ''
    return f"<span class='tag' style='--c:{color}'{t}>{html_escape(text)}</span>"


def render_kpis(items) -> str:
    """``items`` = list of (label, value, sub, color[, href])."""
    out = []
    for it in items:
        label, value, sub, color = it[0], it[1], it[2], it[3]
        href = it[4] if len(it) > 4 else None
        inner = (f"<div class='k-label'>{html_escape(label)}</div><div class='k-value'>{value}</div>"
                 f"<div class='k-sub'>{sub}</div>")
        out.append(f"<a class='kpi' style='--c:{color}' href='{href}'>{inner}</a>" if href
                   else f"<div class='kpi' style='--c:{color}'>{inner}</div>")
    return f"<div class='kpi-row'>{''.join(out)}</div>"


def base_symbol(symbol) -> str:
    s = str(symbol).upper()
    for suf in ('.NS', '.BO'):
        if s.endswith(suf):
            return s[:-len(suf)]
    return s


def action_center_file() -> str:
    return f"action_center_{date.today().strftime('%Y%m%d')}.html"


def symbol_link(symbol) -> str:
    """Bold symbol linking to its row in the Action Center (cross-report drill-down)."""
    b = base_symbol(symbol)
    return f"<a class='sym' href='{action_center_file()}?s={html_escape(b)}' title='Open {html_escape(b)} in Action Center'><b>{html_escape(b)}</b></a>"

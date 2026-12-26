"""Self-contained offline HTML for a sanitized system-card snapshot."""
from __future__ import annotations

import base64
import hashlib
import html
import math
import unicodedata


_STYLE = """
:root{color-scheme:light dark;--bg:#f4f6fa;--surface:#fff;--ink:#172335;--muted:#58667a;--line:#dce2eb;--soft:#edf1f7;--blue:#245ba6;--purple:#6b4cb3;--green:#216d4e;--amber:#8b5a0a;--red:#a42d3c}
@media(prefers-color-scheme:dark){:root{--bg:#121820;--surface:#1a222e;--ink:#e7edf5;--muted:#a9b5c6;--line:#354050;--soft:#232f3f;--blue:#98bdf5;--purple:#c3a9ff;--green:#8ad5b0;--amber:#edc078;--red:#f1a0a9}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:1060px;margin:auto;padding:38px 28px 30px}h1,h2,h3,p{margin:0}h1{font-size:clamp(1.7rem,4vw,2.4rem);font-weight:650;letter-spacing:-.04em}h2{font-size:1.1rem;font-weight:650}h3{font-size:1.08rem;font-weight:600;line-height:1.4;overflow-wrap:anywhere}button,summary{font:inherit}button{border:1px solid var(--line);border-radius:8px;background:var(--surface);color:var(--ink);padding:8px 13px;cursor:pointer}button:hover{background:var(--soft)}button:focus-visible,summary:focus-visible{outline:3px solid var(--blue);outline-offset:4px}summary{cursor:pointer;min-height:44px;padding:12px 0}summary::marker{color:var(--muted)}code{font:inherit;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.86em;overflow-wrap:anywhere}dl,dd{margin:0}dt{font-size:.77rem;color:var(--muted);margin-bottom:3px}dd{overflow-wrap:anywhere}ul{margin:8px 0 0;padding-left:22px}li+li{margin-top:7px}[hidden]{display:none!important}.eyebrow{font-size:.73rem;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);font-weight:650}.subtle{font-size:.83rem;color:var(--muted)}.header{display:flex;align-items:flex-start;justify-content:space-between;gap:20px;margin-bottom:22px}.header p{margin-top:7px}.header-state{padding-top:8px;text-align:right}.status{display:inline-flex;align-items:center;gap:7px;border-radius:20px;padding:5px 10px;background:var(--soft);font-size:.78rem;font-weight:600;max-width:100%;overflow-wrap:anywhere}.status::before{content:"";width:7px;height:7px;border-radius:100%;background:var(--muted);flex-shrink:0}.status.ready{color:var(--green)}.status.ready::before{background:var(--green)}.status.blocked{color:var(--amber)}.status.blocked::before{background:var(--amber)}.status.unknown{color:var(--muted)}.status.unavailable{color:var(--red)}.status.unavailable::before{background:var(--red)}.surface{background:var(--surface);border:1px solid var(--line);border-radius:14px}.hardware,.project{padding:20px 22px}.hardware-top{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}.hardware-name{font-weight:600}.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:16px 24px;margin-top:16px}.path{grid-column:1/-1}.section{margin-top:28px}.section-top{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:13px}.section-top p{margin-top:3px}.model-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.model{padding:20px;min-width:0;border-top:3px solid var(--blue)}.engine-omlx{border-top-color:var(--purple)}.engine-unsloth{border-top-color:var(--green)}.model .eyebrow{margin-bottom:4px}.model-status{margin:13px 0}.model-identity{font-size:.83rem;color:var(--muted);overflow-wrap:anywhere;margin-top:8px}.model .facts{gap:12px 20px;grid-template-columns:repeat(2,minmax(0,1fr))}.model-details{border-top:1px solid var(--line);margin-top:15px}.model-details summary{font-size:.83rem}.model-details .facts{margin-top:3px;margin-bottom:10px}.problems{font-size:.83rem;padding:12px 14px;background:var(--soft);border-radius:8px;margin-top:12px;overflow-wrap:anywhere}.problems h3{font-size:.83rem}.note{font-size:.81rem;color:var(--muted);margin-top:10px;overflow-wrap:anywhere}.project .facts{grid-template-columns:1fr}.check{padding:10px 0}.check+.check{border-top:1px solid var(--line)}.check code{display:block;margin-bottom:3px}.inventory{padding:4px 22px 10px}.inventory>summary{font-weight:600}.inventory-item{border-top:1px solid var(--line);padding:16px 0}.inventory-item .facts{gap:12px}.inventory-path{margin-top:10px}.sources{font-size:.82rem;border-top:1px solid var(--line);margin-top:25px;padding-top:5px}.sources .facts{margin-top:4px}.footer{margin-top:24px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;font-size:.77rem;color:var(--muted)}.empty{padding:20px 0;color:var(--muted)}.validation{padding:4px 22px 16px}.validation>summary{font-weight:600}.validation ul{font-size:.88rem}
@media(max-width:680px){main{padding:24px 16px}.model-grid{grid-template-columns:1fr}.header{flex-direction:column;gap:10px}.header-state{text-align:left;padding-top:0}.hardware,.project,.model{padding:17px}.hardware .facts{grid-template-columns:repeat(2,minmax(0,1fr))}.facts{gap:14px}.inventory{padding-left:17px;padding-right:17px}}
@media(max-width:380px){main{padding:20px 12px}.hardware .facts,.model .facts{grid-template-columns:1fr}.status{font-size:.76rem}}
@media print{body{background:#fff;color:#111}.surface{border-color:#aaa}main{max-width:none;padding:0}.model-grid{grid-template-columns:1fr}.script-control{display:none!important}.model{break-inside:avoid}.subtle,.note,dt,.footer{color:#444}.status{background:none}.header{margin-bottom:15px}}
""".strip()

_SCRIPT = """
(() => {
  const control = document.getElementById('toggle-profile-details');
  const details = Array.from(document.querySelectorAll('details.model-details'));
  if (!control || !details.length) return;
  control.hidden = false;
  const sync = () => {
    const expanded = details.every(item => item.open);
    control.textContent = expanded ? 'Collapse model details' : 'Expand model details';
    control.setAttribute('aria-expanded', String(expanded));
  };
  control.addEventListener('click', () => {
    const expand = !details.every(item => item.open);
    details.forEach(item => { item.open = expand; });
    sync();
  });
  details.forEach(item => item.addEventListener('toggle', sync));
  sync();
})();
""".strip()


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    return value if isinstance(value, list) else []


def _text(value, default="Not reported"):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    try:
        value = str(value)
    except ValueError:  # Python may reject extremely long integer conversions.
        return default
    value = "".join(" " if unicodedata.category(char).startswith("C") else char for char in value)
    return value if value.strip() else default


def _e(value, default="Not reported"):
    return html.escape(_text(value, default), quote=True)


def _size(value):
    if type(value) not in (int, float) or value < 0:
        return "Not reported"
    try:
        return f"{value / 1024 ** 3:.1f} GiB" if math.isfinite(value) else "Not reported"
    except OverflowError:
        return "Not reported"


def _number(value):
    return _text(value) if type(value) is int and value > 0 else "Not reported"


def _facts(pairs):
    return '<dl class="facts">' + "".join(
        f'<div><dt>{_e(label)}</dt><dd>{_e(value)}</dd></div>' for label, value in pairs) + "</dl>"


def _path(label, value):
    return f'<div class="path"><dt>{_e(label)}</dt><dd><code>{_e(value)}</code></dd></div>'


def _source(weights):
    return {"current_validation": "Current validation", "saved_report": "Saved discovery report",
            "unavailable": "Unavailable"}.get(_text(weights.get("source")), "Not reported")


def _complete(value):
    return "Complete" if value is True else "Incomplete" if value is False else "Not verified"


def _available(value):
    return "Available" if value is True else "Unavailable" if value is False else "Not verified"


def _status(state, label):
    state = _text(state)
    style = state if state in {"ready", "blocked", "unknown", "unavailable"} else "unknown"
    return f'<span class="status {style}">{_e(label)}</span>'


def _findings(rows):
    items = []
    for row in _rows(rows):
        row = _mapping(row)
        if row.get("action"):
            items.append(f'<li><code>{_e(row.get("field"))}</code> — {_e(row["action"])}</li>')
    return "<ul>" + "".join(items) + "</ul>" if items else ""


def _warnings(rows):
    return "".join(f'<p class="note">{_e(row)}</p>' for row in _rows(rows) if isinstance(row, str) and row)


def _roles(value):
    value = _mapping(value)
    assignments = ", ".join(_text(item) for item in _rows(value.get("assignments")))
    if value.get("state") == "saved":
        return "Saved assignments" + (": " + assignments if assignments else "")
    return "Unassigned · calibration needed"


def _hash(value):
    return base64.b64encode(hashlib.sha256(value.encode("utf-8")).digest()).decode("ascii")


def _profile(profile, index):
    profile = _mapping(profile)
    weights = _mapping(profile.get("weights"))
    executable = _mapping(profile.get("executable"))
    route = _mapping(profile.get("route"))
    engine = _text(profile.get("engine"))
    engine_class = engine if engine in {"omlx", "unsloth", "dwarfstar"} else "unknown"
    context = _number(profile.get("context_tokens"))
    if context != "Not reported":
        context += " tokens"
    facts = _facts([
        ("Model architecture", weights.get("architecture")),
        ("Quantization", weights.get("quantization_label")),
        ("Weights on disk", _size(weights.get("bytes"))),
        ("Configured context", context),
    ])
    problems = _findings(profile.get("findings"))
    problem_block = ('<div class="problems"><h3>Needs attention</h3>' + problems + "</div>") if problems else ""
    required = executable.get("requires_mount")
    mount = "Required" if required is True else "Not required" if required is False else "Not reported"
    paths = "".join(_path(label, value) for label, value in [
        ("Selected weights", weights.get("path")), ("Server executable", executable.get("path")),
        ("OpenCode executable", profile.get("opencode_path")), ("Provider / model route", route.get("id")),
    ])
    if executable.get("target_path"):
        paths += _path("Executable target", executable["target_path"])
    if executable.get("mount_point"):
        paths += _path("Required mount point", executable["mount_point"])
    details = _facts([
        ("Weight completeness", _complete(weights.get("complete"))), ("Weight evidence", _source(weights)),
        ("Metadata status", weights.get("metadata_status")), ("Server executable", _available(executable.get("available"))),
        ("Provider route", _available(route.get("available"))), ("Configured port", route.get("port")),
        ("Mounted volume", mount), ("Roles", _roles(profile.get("roles"))),
    ])
    if weights.get("metadata_source"):
        paths += _path("Metadata source", weights["metadata_source"])
    display_name = weights.get("name") or profile.get("model")
    if display_name != profile.get("model"):
        paths += _path("Server model ID", profile.get("model"))
    if executable.get("reason"):
        details += '<p class="note">Executable finding: ' + _e(executable["reason"]) + "</p>"
    identity = _e(profile.get("engine")) + " · " + _e(weights.get("format"))
    return f'''<article class="surface model engine-{engine_class}" aria-labelledby="model-heading-{index}">
<div class="eyebrow">{_e(profile.get("alias"))}</div><h3 id="model-heading-{index}">{_e(display_name)}</h3>
<div class="model-identity">{identity}</div>
<div class="model-status">{_status(profile.get("state"), profile.get("status_label"))}</div>
{facts}{problem_block}{_warnings(profile.get("warnings"))}
<details class="model-details" id="model-details-{index}"><summary>Paths, evidence and roles</summary>
{details}<dl class="facts">{paths}</dl>
<p class="note">Weights on disk are not a runtime memory estimate. Saved roles do not establish measured model quality.</p>
</details></article>'''


def _inventory_item(weights):
    weights = _mapping(weights)
    name = weights.get("name") or weights.get("path")
    facts = _facts([
        ("Format", weights.get("format")), ("Model architecture", weights.get("architecture")),
        ("Quantization", weights.get("quantization_label")), ("Weights on disk", _size(weights.get("bytes"))),
        ("File completeness", _complete(weights.get("complete"))), ("Evidence", _source(weights)),
        ("Metadata status", weights.get("metadata_status")),
    ])
    return ('<article class="inventory-item"><h3>' + _e(name) + "</h3>" + facts
            + '<div class="inventory-path"><code>' + _e(weights.get("path")) + "</code></div></article>")


def render_html(snapshot):
    """Render without collecting data, reading files, or starting services.

    Only explicitly selected fields become text. Static CSS/JS are hash-authorized;
    no snapshot text is inserted into JavaScript, URLs, classes or CSS.
    """
    snapshot = _mapping(snapshot)
    status = _mapping(snapshot.get("status"))
    hardware = _mapping(snapshot.get("hardware"))
    project = _mapping(snapshot.get("project"))
    source = _mapping(snapshot.get("source"))
    profiles = _rows(snapshot.get("profiles"))
    inventory = _rows(snapshot.get("inventory"))
    total = _mapping(snapshot.get("totals"))
    general_findings = [row for row in _rows(status.get("findings"))
                        if isinstance(row, dict) and row.get("profile") is None]
    validation = _findings(general_findings)
    warnings = _warnings(status.get("warnings"))
    if validation or warnings:
        validation = ('<details class="surface validation section" open><summary>Setup findings</summary>'
                      + validation + warnings + "</details>")
    profile_markup = "".join(_profile(row, index) for index, row in enumerate(profiles, 1))
    if not profile_markup:
        profile_markup = '<p class="empty">No readable configured profiles are available.</p>'
    inventory_markup = "".join(_inventory_item(row) for row in inventory)
    if not inventory_markup:
        inventory_markup = '<p class="empty">No unselected weight entries are recorded.</p>'
    checks = "".join('<div class="check"><code>' + _e(_mapping(row).get("command"))
                     + '</code><span class="subtle">Configured · not executed by this check</span></div>'
                     for row in _rows(project.get("checks")))
    if not checks:
        checks = '<p class="note">No project checks are configured.</p>'
    system = " ".join(_text(hardware.get(key), "") for key in ("system", "release")).strip()
    hardware_markup = _facts([
        ("System", system), ("CPU architecture", hardware.get("architecture")),
        ("System memory", _size(hardware.get("memory_bytes"))),
        ("Physical CPU cores", _number(hardware.get("cpu_cores"))), ("GPU cores", _number(hardware.get("gpu_cores"))),
    ])
    state_class = {"ready": "ready", "needs_attention": "blocked", "unavailable": "unavailable"}.get(_text(status.get("state")), "unknown")
    diagnostic = status.get("diagnostic_code")
    diagnostic_line = '<p class="subtle">Diagnostic code ' + _e(diagnostic) + "</p>" if type(diagnostic) is int and diagnostic else ""
    subtitle = f'{len(profiles)} configured profiles · {len(inventory)} other local weight entries'
    if type(total.get("ready_profiles")) is int:
        subtitle += f' · {total["ready_profiles"]} profiles pass static checks'
    csp = ("default-src 'none'; script-src 'sha256-" + _hash(_SCRIPT)
           + "'; style-src 'sha256-" + _hash(_STYLE)
           + "'; img-src 'none'; connect-src 'none'; font-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{html.escape(csp, quote=True)}">
<meta name="color-scheme" content="light dark"><title>SMoA — machine and model card</title><style>{_STYLE}</style></head>
<body><main id="smoa-system-card">
<header class="header"><div><div class="eyebrow">SMoA · local system snapshot</div><h1>Machine &amp; models</h1><p class="subtle">{_e(subtitle)}</p></div>
<div class="header-state">{_status(state_class, status.get("label"))}{diagnostic_line}</div></header>
<section class="surface hardware" aria-labelledby="hardware-heading"><div class="hardware-top"><h2 id="hardware-heading">{_e(hardware.get("model"), "Hardware")}</h2><span class="hardware-name">{_e(hardware.get("processor"))}</span></div>{hardware_markup}</section>
{validation}
<section class="section" aria-labelledby="profiles-heading"><div class="section-top"><div><h2 id="profiles-heading">Configured profiles</h2><p class="subtle">Static availability and configuration · runtime inference not verified</p></div><button id="toggle-profile-details" class="script-control" type="button" aria-expanded="false" hidden>Expand model details</button></div><div class="model-grid">{profile_markup}</div></section>
<section class="surface project section" aria-labelledby="project-heading"><h2 id="project-heading">Project checks</h2><dl class="facts">{_path("Repository", project.get("path"))}</dl>{checks}</section>
<details class="surface inventory section"><summary>Other local weights <span class="subtle">· {len(inventory)} entries from the inventory</span></summary><p class="note">Unselected entries may include auxiliary components. Their presence does not establish engine compatibility or a role assignment.</p><div class="inventory-list">{inventory_markup}</div></details>
<details class="sources"><summary>Snapshot sources</summary><dl class="facts">{_path("Configuration", source.get("config"))}{_path("Discovery report", source.get("report"))}</dl><p class="note">Current validation rechecks selected paths. Unselected inventory entries retain their saved-report evidence.</p></details>
<footer class="footer"><span>Snapshot: {_e(snapshot.get("captured_at"))}</span><span>Offline report · no services or project checks started</span></footer>
</main><script>{_SCRIPT}</script></body></html>
'''

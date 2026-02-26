"""
HTML Report Generator

Generates comprehensive HTML coverage reports with:
  - Index page with overall summary and per-file table
  - Per-file source view with line-by-line coverage coloring
  - Decision coverage annotations
  - Function coverage table
  - Summary charts

Uses Jinja2 templates for rendering.
"""

import os
import html as html_module
from typing import Optional

from jinja2 import Environment, BaseLoader

from .coverage import CoverageReport, FileCoverage


def generate_html_report(
    report: CoverageReport,
    output_dir: str,
    title: str = "Code Coverage Report",
    source_root: Optional[str] = None,
):
    """
    Generate complete HTML coverage report.

    Args:
        report: The CoverageReport to render
        output_dir: Directory to write HTML files to
        title: Report title
        source_root: Root path for resolving source files
    """
    os.makedirs(output_dir, exist_ok=True)

    env = Environment(loader=BaseLoader(), autoescape=False)

    # Generate index page
    index_html = _render_index(env, report, title)
    with open(os.path.join(output_dir, 'index.html'), 'w') as f:
        f.write(index_html)

    # Generate per-file pages
    for file_path, fc in report.files.items():
        safe_name = _safe_filename(file_path)
        file_html = _render_file_page(env, fc, title, source_root)
        with open(os.path.join(output_dir, f'{safe_name}.html'), 'w') as f:
            f.write(file_html)

    # Write CSS
    with open(os.path.join(output_dir, 'style.css'), 'w') as f:
        f.write(_CSS)

    print(f"Coverage report generated in: {output_dir}/index.html")


def _safe_filename(path: str) -> str:
    """Convert a file path to a safe filename for HTML."""
    return path.replace('/', '_').replace('\\', '_').replace('.', '_').replace(':', '_')


def _coverage_class(pct: float) -> str:
    """Return CSS class based on coverage percentage."""
    if pct >= 90:
        return "cov-high"
    elif pct >= 70:
        return "cov-medium"
    else:
        return "cov-low"


def _render_index(env: Environment, report: CoverageReport, title: str) -> str:
    """Render the index/summary page."""
    template = env.from_string(_INDEX_TEMPLATE)
    return template.render(
        title=title,
        report=report,
        coverage_class=_coverage_class,
        safe_filename=_safe_filename,
        sorted=sorted,
    )


def _render_file_page(
    env: Environment,
    fc: FileCoverage,
    title: str,
    source_root: Optional[str],
) -> str:
    """Render a per-file source coverage page."""
    # Try to load source
    source_lines = fc.source_text
    if source_lines is None:
        source_lines = _try_load_source(fc.file, source_root)

    # Build annotated lines
    annotated = []
    if source_lines:
        for i, line_text in enumerate(source_lines, start=1):
            line_text = line_text.rstrip('\n\r')
            lc = fc.lines.get(i)
            if lc and lc.is_executable:
                if lc.is_covered:
                    css_class = "line-covered"
                    count = lc.hit_count
                else:
                    css_class = "line-uncovered"
                    count = 0
            else:
                css_class = "line-none"
                count = ""
            annotated.append({
                "num": i,
                "text": html_module.escape(line_text),
                "css_class": css_class,
                "count": count,
            })
    else:
        # No source available, show executable lines only
        for line_num in sorted(fc.lines.keys()):
            lc = fc.lines[line_num]
            css_class = "line-covered" if lc.is_covered else "line-uncovered"
            annotated.append({
                "num": line_num,
                "text": f"(source not available for line {line_num})",
                "css_class": css_class,
                "count": lc.hit_count,
            })

    # Branch annotations per line
    branch_annotations = {}
    for bc in fc.branches:
        line_num = bc.source.line
        if line_num not in branch_annotations:
            branch_annotations[line_num] = []
        if bc.branch_type == "conditional":
            status_parts = []
            status_parts.append(f"T:{'✓' if bc.taken else '✗'}")
            status_parts.append(f"F:{'✓' if bc.not_taken else '✗'}")
            status = " ".join(status_parts)
            css = "branch-full" if bc.is_fully_covered else "branch-partial" if (bc.taken or bc.not_taken) else "branch-none"
        else:
            status = "✓" if bc.taken else "✗"
            css = "branch-full" if bc.taken else "branch-none"
        branch_annotations[line_num].append({"status": status, "css": css})

    template = env.from_string(_FILE_TEMPLATE)
    return template.render(
        title=title,
        fc=fc,
        annotated=annotated,
        branch_annotations=branch_annotations,
        coverage_class=_coverage_class,
    )


def _try_load_source(file_path: str, source_root: Optional[str]) -> Optional[list]:
    """Try to load source file."""
    paths = [file_path]
    if source_root:
        paths.insert(0, os.path.join(source_root, file_path))
        paths.append(os.path.join(source_root, os.path.basename(file_path)))
    for p in paths:
        if os.path.isfile(p):
            try:
                with open(p, 'r') as f:
                    return f.readlines()
            except Exception:
                pass
    return None


# ─── CSS ─────────────────────────────────────────────────────────────────────

_CSS = """\
:root {
    --bg: #1e1e2e;
    --bg-alt: #181825;
    --surface: #313244;
    --text: #cdd6f4;
    --text-dim: #a6adc8;
    --green: #a6e3a1;
    --green-bg: rgba(166, 227, 161, 0.12);
    --red: #f38ba8;
    --red-bg: rgba(243, 139, 168, 0.12);
    --yellow: #f9e2af;
    --yellow-bg: rgba(249, 226, 175, 0.12);
    --blue: #89b4fa;
    --mauve: #cba6f7;
    --border: #45475a;
}

* { margin: 0; padding: 0; box-sizing: border-box; }

body {
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.6;
}

a { color: var(--blue); text-decoration: none; }
a:hover { text-decoration: underline; }

.container {
    max-width: 1400px;
    margin: 0 auto;
    padding: 24px;
}

header {
    background: var(--bg-alt);
    border-bottom: 1px solid var(--border);
    padding: 16px 24px;
    margin-bottom: 24px;
}

header h1 { font-size: 1.4em; font-weight: 600; }
header .subtitle { color: var(--text-dim); font-size: 0.9em; margin-top: 4px; }

/* Summary cards */
.summary-cards {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 16px;
    margin-bottom: 24px;
}

.card {
    background: var(--surface);
    border-radius: 8px;
    padding: 16px 20px;
    border: 1px solid var(--border);
}

.card .label { color: var(--text-dim); font-size: 0.85em; text-transform: uppercase; letter-spacing: 0.5px; }
.card .value { font-size: 2em; font-weight: 700; margin: 4px 0; }
.card .detail { font-size: 0.85em; color: var(--text-dim); }

.cov-high .value { color: var(--green); }
.cov-medium .value { color: var(--yellow); }
.cov-low .value { color: var(--red); }

/* Progress bar */
.progress-bar {
    width: 100%;
    height: 6px;
    background: var(--bg);
    border-radius: 3px;
    overflow: hidden;
    margin-top: 8px;
}

.progress-fill {
    height: 100%;
    border-radius: 3px;
    transition: width 0.3s;
}

.cov-high .progress-fill { background: var(--green); }
.cov-medium .progress-fill { background: var(--yellow); }
.cov-low .progress-fill { background: var(--red); }

/* File table */
table {
    width: 100%;
    border-collapse: collapse;
    background: var(--surface);
    border-radius: 8px;
    overflow: hidden;
    border: 1px solid var(--border);
}

th {
    background: var(--bg-alt);
    padding: 10px 16px;
    text-align: left;
    font-weight: 600;
    font-size: 0.85em;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: var(--text-dim);
    border-bottom: 1px solid var(--border);
}

td {
    padding: 8px 16px;
    border-bottom: 1px solid var(--border);
    font-size: 0.9em;
}

tr:last-child td { border-bottom: none; }
tr:hover td { background: rgba(255,255,255,0.02); }

.pct { font-weight: 600; }
.pct-high { color: var(--green); }
.pct-medium { color: var(--yellow); }
.pct-low { color: var(--red); }

/* Source code view */
.source-view {
    font-family: 'JetBrains Mono', 'Fira Code', 'Consolas', monospace;
    font-size: 13px;
    line-height: 1.5;
    overflow-x: auto;
    background: var(--bg-alt);
    border: 1px solid var(--border);
    border-radius: 8px;
}

.source-line {
    display: flex;
    padding: 0;
    border-bottom: 1px solid rgba(255,255,255,0.02);
}

.source-line:hover { background: rgba(255,255,255,0.04); }

.line-num {
    min-width: 50px;
    padding: 2px 12px 2px 8px;
    text-align: right;
    color: var(--text-dim);
    user-select: none;
    border-right: 1px solid var(--border);
    flex-shrink: 0;
}

.line-count {
    min-width: 60px;
    padding: 2px 8px;
    text-align: right;
    color: var(--text-dim);
    font-size: 0.85em;
    border-right: 1px solid var(--border);
    flex-shrink: 0;
}

.line-branch {
    min-width: 70px;
    padding: 2px 8px;
    font-size: 0.8em;
    border-right: 1px solid var(--border);
    flex-shrink: 0;
    text-align: center;
}

.line-code {
    padding: 2px 12px;
    white-space: pre;
    flex-grow: 1;
}

.line-covered { background: var(--green-bg); }
.line-covered .line-count { color: var(--green); }

.line-uncovered { background: var(--red-bg); }
.line-uncovered .line-count { color: var(--red); font-weight: 600; }

.line-none { }

.branch-full { color: var(--green); }
.branch-partial { color: var(--yellow); }
.branch-none { color: var(--red); }

/* Function table */
.func-table { margin-top: 24px; }
.func-called { color: var(--green); }
.func-not-called { color: var(--red); }

/* Footer */
footer {
    margin-top: 32px;
    padding: 16px 0;
    border-top: 1px solid var(--border);
    color: var(--text-dim);
    font-size: 0.8em;
    text-align: center;
}
"""

# ─── Templates ───────────────────────────────────────────────────────────────

_INDEX_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{ title }}</title>
    <link rel="stylesheet" href="style.css">
</head>
<body>
<header>
    <h1>{{ title }}</h1>
    <div class="subtitle">Generated by rvcov &mdash; RISC-V Embedded Code Coverage</div>
</header>
<div class="container">

    <!-- Summary Cards -->
    <div class="summary-cards">
        <div class="card {{ coverage_class(report.overall_statement_coverage_pct) }}">
            <div class="label">Statement Coverage</div>
            <div class="value">{{ "%.1f"|format(report.overall_statement_coverage_pct) }}%</div>
            <div class="detail">{{ report.total_covered_lines }} / {{ report.total_executable_lines }} lines</div>
            <div class="progress-bar">
                <div class="progress-fill" style="width: {{ report.overall_statement_coverage_pct }}%"></div>
            </div>
        </div>

        {% if report.total_branches > 0 %}
        <div class="card {{ coverage_class(report.overall_decision_coverage_pct) }}">
            <div class="label">Decision Coverage</div>
            <div class="value">{{ "%.1f"|format(report.overall_decision_coverage_pct) }}%</div>
            <div class="detail">{{ report.total_branches_covered }} / {{ report.total_branches }} branches</div>
            <div class="progress-bar">
                <div class="progress-fill" style="width: {{ report.overall_decision_coverage_pct }}%"></div>
            </div>
        </div>
        {% endif %}

        <div class="card {{ coverage_class(report.overall_function_coverage_pct) }}">
            <div class="label">Function Coverage</div>
            <div class="value">{{ "%.1f"|format(report.overall_function_coverage_pct) }}%</div>
            <div class="detail">{{ report.total_functions_called }} / {{ report.total_functions }} functions</div>
            <div class="progress-bar">
                <div class="progress-fill" style="width: {{ report.overall_function_coverage_pct }}%"></div>
            </div>
        </div>
    </div>

    <!-- File Table -->
    <table>
        <thead>
            <tr>
                <th>File</th>
                <th>Lines</th>
                <th>Statement %</th>
                <th>Branches</th>
                <th>Decision %</th>
                <th>Functions</th>
            </tr>
        </thead>
        <tbody>
        {% for file_path in sorted(report.files.keys()) %}
        {% set fc = report.files[file_path] %}
            <tr>
                <td><a href="{{ safe_filename(file_path) }}.html">{{ file_path }}</a></td>
                <td>{{ fc.covered_line_count }} / {{ fc.executable_line_count }}</td>
                <td>
                    <span class="pct {% if fc.statement_coverage_pct >= 90 %}pct-high{% elif fc.statement_coverage_pct >= 70 %}pct-medium{% else %}pct-low{% endif %}">
                        {{ "%.1f"|format(fc.statement_coverage_pct) }}%
                    </span>
                </td>
                <td>{{ fc.branches_fully_covered }} / {{ fc.branch_count }}</td>
                <td>
                    <span class="pct {% if fc.decision_coverage_pct >= 90 %}pct-high{% elif fc.decision_coverage_pct >= 70 %}pct-medium{% else %}pct-low{% endif %}">
                        {{ "%.1f"|format(fc.decision_coverage_pct) }}%
                    </span>
                </td>
                <td>{{ fc.functions_called }} / {{ fc.function_count }}</td>
            </tr>
        {% endfor %}
        </tbody>
    </table>
</div>

<footer>
    rvcov v0.1.0 &mdash; RISC-V Embedded C Code Coverage via PC Trace
</footer>
</body>
</html>
"""


_FILE_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{ fc.file }} &mdash; {{ title }}</title>
    <link rel="stylesheet" href="style.css">
</head>
<body>
<header>
    <h1>{{ fc.file }}</h1>
    <div class="subtitle">
        Statement: {{ "%.1f"|format(fc.statement_coverage_pct) }}%
        ({{ fc.covered_line_count }}/{{ fc.executable_line_count }})
        {% if fc.branch_count > 0 %}
        &nbsp;|&nbsp; Decision: {{ "%.1f"|format(fc.decision_coverage_pct) }}%
        ({{ fc.branches_fully_covered }}/{{ fc.branch_count }})
        {% endif %}
        &nbsp;|&nbsp; <a href="index.html">&larr; Back to summary</a>
    </div>
</header>
<div class="container">

    <!-- Source Code View -->
    <div class="source-view">
    {% for line in annotated %}
        <div class="source-line {{ line.css_class }}" id="L{{ line.num }}">
            <div class="line-num">{{ line.num }}</div>
            <div class="line-count">{{ line.count }}</div>
            <div class="line-branch">
                {% if line.num in branch_annotations %}
                    {% for ba in branch_annotations[line.num] %}
                        <span class="{{ ba.css }}">{{ ba.status }}</span>
                    {% endfor %}
                {% endif %}
            </div>
            <div class="line-code">{{ line.text }}</div>
        </div>
    {% endfor %}
    </div>

    {% if fc.functions %}
    <!-- Function Coverage Table -->
    <table class="func-table">
        <thead>
            <tr>
                <th>Function</th>
                <th>Lines</th>
                <th>Called</th>
                <th>Coverage</th>
            </tr>
        </thead>
        <tbody>
        {% for func in fc.functions %}
            <tr>
                <td>{{ func.name }} (line {{ func.start_line }})</td>
                <td>{{ func.start_line }}-{{ func.end_line }}</td>
                <td class="{% if func.is_called %}func-called{% else %}func-not-called{% endif %}">
                    {{ "Yes" if func.is_called else "No" }}
                </td>
                <td>
                    <span class="pct {% if func.line_coverage_pct >= 90 %}pct-high{% elif func.line_coverage_pct >= 70 %}pct-medium{% else %}pct-low{% endif %}">
                        {{ "%.1f"|format(func.line_coverage_pct) }}%
                    </span>
                    ({{ func.covered_lines }}/{{ func.executable_lines }})
                </td>
            </tr>
        {% endfor %}
        </tbody>
    </table>
    {% endif %}
</div>

<footer>
    rvcov v0.1.0 &mdash; RISC-V Embedded C Code Coverage via PC Trace
</footer>
</body>
</html>
"""

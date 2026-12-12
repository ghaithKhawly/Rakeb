"""Build the Rakeb audit summary PDF.  Usage: python research/make_audit_pdf.py out.pdf (needs reportlab + DejaVu fonts)."""
import sys

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    CondPageBreak, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate,
    Spacer, Table, TableStyle,
)

OUT = sys.argv[1]
FD = "/usr/share/fonts/truetype/dejavu/"
pdfmetrics.registerFont(TTFont("Sans", FD + "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("Sans-Bold", FD + "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(TTFont("Mono", FD + "DejaVuSansMono.ttf"))
pdfmetrics.registerFontFamily("Sans", normal="Sans", bold="Sans-Bold",
                              italic="Sans", boldItalic="Sans-Bold")

NAVY = colors.HexColor("#1F2A44")
INK = colors.HexColor("#1F2937")
MUTED = colors.HexColor("#6B7280")
RULE = colors.HexColor("#D1D5DB")
HEAD_BG = colors.HexColor("#E8ECF4")
ZEBRA = colors.HexColor("#F7F8FA")
ACCENT = colors.HexColor("#0F766E")
LINK = "#1D4ED8"

STATUS = {
    "DONE": (colors.HexColor("#166534"), colors.HexColor("#DCFCE7")),
    "PARTIAL": (colors.HexColor("#92400E"), colors.HexColor("#FEF3C7")),
    "MISSING": (colors.HexColor("#991B1B"), colors.HexColor("#FEE2E2")),
    "WRONG": (colors.HexColor("#991B1B"), colors.HexColor("#FEE2E2")),
    "UNVERIFIED": (colors.HexColor("#374151"), colors.HexColor("#E5E7EB")),
}

PAGE_W, PAGE_H = A4
LM = RM = 18 * mm
CONTENT_W = PAGE_W - LM - RM

ss = {
    "body": ParagraphStyle("body", fontName="Sans", fontSize=9.2, leading=13,
                           textColor=INK, spaceAfter=4),
    "h1": ParagraphStyle("h1", fontName="Sans-Bold", fontSize=15, leading=19,
                         textColor=NAVY, spaceBefore=6, spaceAfter=8),
    "h2": ParagraphStyle("h2", fontName="Sans-Bold", fontSize=11.5, leading=15,
                         textColor=NAVY, spaceBefore=10, spaceAfter=5),
    "cell": ParagraphStyle("cell", fontName="Sans", fontSize=7.9, leading=10.4,
                           textColor=INK),
    "cellb": ParagraphStyle("cellb", fontName="Sans-Bold", fontSize=7.9,
                            leading=10.4, textColor=INK),
    "head": ParagraphStyle("head", fontName="Sans-Bold", fontSize=8, leading=10.4,
                           textColor=NAVY),
    "bullet": ParagraphStyle("bullet", fontName="Sans", fontSize=9.2, leading=13,
                             textColor=INK, leftIndent=12, bulletIndent=2,
                             spaceAfter=2.5),
    "mono": ParagraphStyle("mono", fontName="Mono", fontSize=7.6, leading=10.4,
                           textColor=INK),
    "small": ParagraphStyle("small", fontName="Sans", fontSize=8, leading=11,
                            textColor=MUTED),
    "callout": ParagraphStyle("callout", fontName="Sans", fontSize=9.4,
                              leading=13.5, textColor=INK),
}


def P(text, style="body"):
    return Paragraph(text, ss[style])


def bullets(items, style="bullet"):
    return [Paragraph(t, ss[style], bulletText="•") for t in items]


def link(url, label=None):
    return f'<a href="{url}" color="{LINK}">{label or url}</a>'


def code(t):
    return f'<font name="Mono" size="7.8">{t}</font>'


def table(rows, widths, header=True, zebra=True, extra=None, font="cell"):
    data = []
    for r_i, row in enumerate(rows):
        cells = []
        for c in row:
            if isinstance(c, str):
                st = "head" if (header and r_i == 0) else font
                cells.append(Paragraph(c, ss[st]))
            else:
                cells.append(c)
        data.append(cells)
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), HEAD_BG),
                  ("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY)]
    if zebra:
        start = 1 if header else 0
        for i in range(start, len(rows)):
            if (i - start) % 2 == 1:
                style.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
    if extra:
        style += extra
    t.setStyle(TableStyle(style))
    return t


def status_cell(s):
    fg, _ = STATUS[s]
    return Paragraph(f'<font color="{fg.hexval().replace("0x", "#")}"><b>{s}</b></font>',
                     ss["cell"])


def callout(text, color=ACCENT, bg=colors.HexColor("#F0FDFA")):
    t = Table([[Paragraph(text, ss["callout"])]], colWidths=[CONTENT_W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("LINEBEFORE", (0, 0), (0, -1), 3, color),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def mono_block(lines):
    t = Table([[Paragraph("<br/>".join(l.replace(" ", "&nbsp;") for l in lines), ss["mono"])]],
              colWidths=[CONTENT_W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F3F4F6")),
        ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


# --------------------------------------------------------------------------
# page decorations

BAND_H = 62 * mm


def first_page(c, doc):
    c.saveState()
    c.setFillColor(NAVY)
    c.rect(0, PAGE_H - BAND_H, PAGE_W, BAND_H, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#93C5FD"))
    c.setFont("Sans-Bold", 9)
    c.drawString(LM, PAGE_H - 20 * mm, "AUDIT SUMMARY")
    c.setFillColor(colors.white)
    c.setFont("Sans-Bold", 22)
    c.drawString(LM, PAGE_H - 31 * mm, "Rakeb: Report vs. App")
    c.setFont("Sans", 13)
    c.drawString(LM, PAGE_H - 39.5 * mm,
                 "What is missing, what is wrong, and how to turn it into research")
    c.setFont("Sans", 8.5)
    c.setFillColor(colors.HexColor("#CBD5E1"))
    c.drawString(LM, PAGE_H - 50 * mm,
                 "Report: FINAL_Adaptive_Public_Transport_System_Report_final_3.docx")
    c.drawString(LM, PAGE_H - 55 * mm,
                 "Code: ghaithkhawly/rakeb @ c2582a1  ·  Audit date: 2026-12-11")
    footer(c, doc)
    c.restoreState()


def later_pages(c, doc):
    c.saveState()
    c.setStrokeColor(RULE)
    c.setLineWidth(0.5)
    c.line(LM, PAGE_H - 12 * mm, PAGE_W - RM, PAGE_H - 12 * mm)
    c.setFont("Sans", 7.5)
    c.setFillColor(MUTED)
    c.drawString(LM, PAGE_H - 10.5 * mm, "Rakeb · Report vs. App Audit")
    footer(c, doc)
    c.restoreState()


def footer(c, doc):
    c.setFont("Sans", 7.5)
    c.setFillColor(MUTED)
    c.drawRightString(PAGE_W - RM, 10 * mm, f"Page {doc.page}")
    c.drawString(LM, 10 * mm, "Full detail: research/REPORT_VS_APP_ANALYSIS.md")


# --------------------------------------------------------------------------
story = []
story.append(Spacer(1, BAND_H - 8 * mm))

# ---- verdict
story.append(P("Verdict", "h1"))
story.append(callout(
    "<b>Of 37 checkable claims in the report: 10 are implemented, 11 are partial or work "
    "differently, 15 are missing or wrong, and 1 cannot be verified from the repo.</b> "
    "The report also contains claims a reviewer can disprove by cloning the repository, so it "
    "should not be submitted as research in its current form."))
story.append(Spacer(1, 8))

summary_rows = [
    ["Status", "Count", "Meaning"],
    [status_cell("DONE"), "10", "Implemented as the report describes"],
    [status_cell("PARTIAL"), "11", "Exists, but incomplete or different from the report"],
    [status_cell("MISSING"), "15", "Not in the app at all, or contradicted by the code (shown as MISSING or WRONG)"],
    [status_cell("UNVERIFIED"), "1", "Cannot be checked from the repository (deployment)"],
]
story.append(table(summary_rows, [70, 40, CONTENT_W - 110], zebra=False))
story.append(Spacer(1, 6))

story.append(P("Top findings", "h2"))
story += bullets([
    "<b>Offline on-device routing does not exist.</b> It is the report's headline claim "
    "(Abstract, 1.3, 2.5, 3.4, 7.4, Arabic abstract), but every route is a server call, and the "
    "report's own Table 3.4 says “Offline routing: No”.",
    "<b>The cost model in the report is not the one in the code.</b> The transfer penalty goes "
    "<b>negative</b> and makes routing fail; the confidence blend and the slowness multiplier "
    "are never applied.",
    "<b>The graph numbers (685 nodes, 1,948 edges) cannot be reproduced.</b> The current code "
    "gives 1,584 nodes and 4,852 edges; 685 is the point count of the hand-made legacy "
    f"{code('nodes.kmz')}.",
    "<b>Rebuilding the graph erases data:</b> all feedback, live metrics and driver sessions, "
    "and it renumbers routes so travel history points to the wrong routes.",
    "<b>Chapter 6 has no real evaluation.</b> It shows build/lint passes and hand-computed "
    "formula values. The team's own route audit (48 of 60 routes flagged, 34 high-severity) "
    "is left out.",
    "<b>Research potential is real but narrower than claimed:</b> building a routable graph "
    "from raw route lines, preference-aware routing on hail-and-ride networks, and Arabic "
    "trip parsing, evaluated in Damascus.",
])

story.append(PageBreak())
story.append(P("How this was checked", "h2"))
story.append(table([
    ["Area", "Method"],
    ["Report", "Read every chapter, table and the Arabic abstract; listed each claim with its section"],
    ["Backend", f"Read the DB schema, all handlers, the routing worker and helpers, metrics and graph cache ({code('back/src')})"],
    ["Frontend", f"Read the Expo screens, API client and dependencies ({code('front/')})"],
    ["Graph numbers", f"Re-ran the canonical builder logic offline on {code('script/busses.kmz')} ({code('research/repro_graph_stats.py')})"],
    ["Cost model", f"Ran the real {code('routingWorker.ts')} on a 5-node test network ({code('research/negative_cost_repro.mjs')})"],
    ["Literature", "Checked four key citations with web search (sources on the last page)"],
    ["Not done", "No PostgreSQL instance, no app run on a device, no live latency measurement"],
], [80, CONTENT_W - 80]))

# ---- feature matrix
story.append(Spacer(1, 6))
story.append(P("1. Report vs. App: every claim checked", "h1"))
story.append(P("Section numbers refer to the report. Evidence paths are relative to the repository root.", "small"))
story.append(Spacer(1, 4))

groups = [
    ("Routing core", [
        ("1", "Weighted A* with 5 user weights + an availability term (2.2, 5.7)", "DONE", f"{code('routingWorker.ts')}; {code('computeCost')} in {code('routingWorkerHelpers.ts')}"),
        ("2", "Admissible heuristic that “guarantees optimality” (2.2, 5.7)", "PARTIAL", "Heuristic coded as described; the optimality guarantee is false (negative and per-segment costs, §2)"),
        ("3", "Tracks the current bus line to apply transfer penalties (5.7)", "DONE", "Search state = node, route, transfers, long-walk flag, distance bucket"),
        ("4", "Transfer penalty is zero up to 2 transfers, exponential after (6.2.3)", "WRONG", "Not clamped: negative at 0–1 transfers and charged on every bus segment"),
        ("5", "Travel time adjusted by reported slowness (2.6, 5.7)", "WRONG", "Slowness multiplier is computed and stored, never read by the worker"),
        ("6", "Price/crowding blended by confidence: (1−c)·base + c·reported (2.6)", "WRONG", "Confidence stored but unused; effective price = raw average; base price unused in routing"),
        ("7", "Availability = active drivers / max buses; strict vs fail-open (2.6, 6.2.5)", "DONE", f"{code('services/routingMetrics.ts')}; strict check in the worker"),
        ("8", "Grid spatial index for walking neighbours (2.3)", "DONE", "Grid buckets for neighbours; the start point does a full O(N) scan"),
        ("9", "Walking edges within 500 m (2.8)", "PARTIAL", "Uses the user cap: default 1000 m (UI presets 300/800/1500 m), max 12 neighbours"),
        ("10", "Route alternatives: fastest / fewer transfers / less walking (4.4.2)", "PARTIAL", "5 profiles exist; “Fewer Transfers” always fails and the error is swallowed"),
        ("11", "Search budget of 80,000 states (6.2.2)", "PARTIAL", "Default is 220,000; 80,000 is only the minimum"),
        ("12", "Routing runs on a separate thread (4.3)", "DONE", "One worker thread, no pool: all routing requests queue behind each other"),
    ]),
    ("Graph pipeline and admin", [
        ("13", "KMZ → simplify → endpoints / intersections / parallels → densify → DBSCAN → edges (2.7, 6.1)", "DONE", f"{code('script/build_graph_from_kmz.py')}"),
        ("14", "Built with PostGIS ST_Intersection, ST_ClosestPoint, ST_LineSubstring (2.4, 2.7, 2.8)", "WRONG", "The builder uses Shapely; PostGIS only stores and indexes the result"),
        ("15", "46 routes → 1,650 candidates → 685 nodes, 1,948 edges (Abstract, 6.3.3)", "WRONG", "Not reproducible; current code gives 2,001 → 1,584 nodes, 4,852 edges"),
        ("16", "Admin uploads KMZ files (1.4, 1.5, 4.4.4, 4.5)", "MISSING", f"No upload endpoint or screen; rebuild reads a server file path ({code('GRAPH_KMZ_FILES')})"),
        ("17", "Admin triggers rebuilds and sees status / error logs (4.4.2, 4.5, 5.5.2)", "PARTIAL", "The API exists; the admin screen has no rebuild button and shows no status"),
        ("18", "The old graph keeps serving during a rebuild (4.3; README)", "WRONG", "The cache is cleared before the tables are emptied, so requests read an empty or partial graph"),
        ("19", "Edit / join routes (4.1, 4.2)", "MISSING", "Admins can only add (draw + road snapping) and delete"),
        ("20", "Admin edits route prices (4.4.2)", "PARTIAL", "A single “+10% to all routes” button"),
    ]),
    ("Mobile and offline", [
        ("21", "Offline routing: graph in SQLite, A* on the phone, under 100 ms (Abstract, 1.3, 2.5, 3.4, 7.4)", "MISSING", "No SQLite, no client-side router; every request hits the server, which also calls public OSRM servers per leg"),
        ("22", "Clients download the graph (2.5)", "PARTIAL", f"{code('GET /api/busses/graph')} exists; the app never stores it"),
    ]),
    ("Feedback and data", [
        ("23", "Riders submit price, crowding, slowness and a comment (2.6, 4.4.2)", "DONE", "Also a speed level; comments are write-only and never shown"),
        ("24", "Time-dependent ratings (4.1)", "MISSING", "One row per user and route, overwritten; all-time average, no decay"),
        ("25", "Admin views feedback per route (4.2)", "PARTIAL", "Aggregates only; individual reports and comments can't be listed"),
        ("26", "Crowding and slowness warnings in route results (4.4.4, A3)", "MISSING", "No warnings field in the route response"),
        ("27", "Reduce overcrowding by spreading passenger load (Intro, 1.3)", "MISSING", "No load-spreading mechanism and no measurement"),
        ("28", "Collect anonymous usage data for planning (1.3)", "PARTIAL", "Travel history is stored per user ID (not anonymous); no export"),
    ]),
    ("Users and roles", [
        ("29", "JWT, password hashing, role-based access (4.3)", "DONE", "bcrypt; sign-up forced to rider; admin handlers check the role"),
        ("30", "Manage users: create / update / enable / disable / block (4.1, 4.2)", "MISSING", "Only promote/demote driver, API only; no blocked flag in the users table"),
        ("31", "Driver check-in / check-out (4.2, 5.4.3)", "PARTIAL", "Solid backend; there is no driver screen in the app"),
        ("32", "Driver incident reports (4.4.4, 4.5)", "MISSING", "Not implemented"),
        ("33", "Admin sees checked-in / checked-out buses (4.2)", "PARTIAL", "Active counts per route only; sessions can't be listed"),
        ("34", "Arabic text trip resolution with conversation context (1.5, 5.4.2)", "DONE", f"{code('back/src/nlp/')}"),
        ("35", "Travel history: view and delete (4.4.2)", "DONE", "Plus result reuse keyed by graph version"),
        ("36", "Any city or transport authority can register routes (1.4, 1.6)", "MISSING", "Single tenant; Damascus landmarks and NLP are hard-coded"),
        ("37", "Deployed on Supabase / Railway, APK / TestFlight (1.6, 1.7)", "UNVERIFIED", "No deployment configuration in the repo"),
    ]),
]

widths = [22, 184, 70, CONTENT_W - 276]
for title, rows in groups:
    story.append(CondPageBreak(60))
    story.append(P(title, "h2"))
    data = [["#", "Report claim (section)", "Status", "What the code shows"]]
    extra = []
    for i, (n, claim, st, ev) in enumerate(rows, start=1):
        data.append([n, claim, status_cell(st), ev])
        extra.append(("BACKGROUND", (2, i), (2, i), STATUS[st][1]))
    story.append(table(data, widths, extra=extra))

story.append(CondPageBreak(120))
story.append(P("Built but missing from the report", "h2"))
story.append(P("These are real assets the report undersells. Several are directly useful for a research paper.", "small"))
story.append(table([
    ["Asset", "Where", "Value for research"],
    ["Route-quality audit: 60 test trips, issue types, severity scores", f"{code('front/scripts/route_logical_audit.mjs')}", "<b>A ready-made evaluation harness</b>"],
    ["H3 graph builder + model benchmark", f"{code('script/')}", "<b>A ready-made baseline</b>"],
    ["Fallback chain with a “best effort” flag", f"{code('routingHandlers.ts')}", "Method detail (the precomputed-walking step is dead code)"],
    ["Long-walk spacing rule; multi-part search state", f"{code('routingWorker.ts')}", "Method detail"],
    ["OSRM walking routes; road snapping for drawn routes", f"{code('workers/*Api.ts')}", "Method detail"],
    ["Travel history with day/hour and origin/destination geometry", f"{code('db/setup.ts')}", "Demand dataset (with consent)"],
    ["11 automated tests for the Arabic resolver", f"{code('back/src/nlp/__tests__/')}", "The report says no tests exist"],
    ["Bilingual Arabic/English UI with RTL; shareable route links", f"{code('front/')}", "Usability"],
], [190, 150, CONTENT_W - 340]))

# ---- defects
story.append(CondPageBreak(260))
story.append(P("2. Defects that break the report's claims", "h1"))

story.append(P("2.1 The transfer penalty goes negative, so routing fails (reproduced)", "h2"))
story.append(P(f"In {code('buildBusEdge')} ({code('routingWorkerHelpers.ts')}), the penalty "
               f"{code('0.5 × (exp(0.8 × (transfersAfter − 2)) − 1)')} has no lower bound and is "
               "added on <b>every</b> bus segment, not once per transfer:"))
story.append(table([
    ["Transfers so far", "0", "1", "2", "3"],
    ["Penalty per bus segment", "<b>−0.399</b>", "<b>−0.275</b>", "0", "+0.613"],
], [120] + [(CONTENT_W - 120) / 4] * 4, zebra=False))
story.append(Spacer(1, 5))
story.append(P("Bus segments are stored in both directions, so riding A→B→A on the same route "
               "becomes a loop with negative cost. The search keeps going round it until it hits "
               "its 220,000-state limit. Two ordinary situations trigger this:"))
story += bullets([
    "The built-in <b>“Fewer Transfers”</b> option, even with no feedback at all (cost per segment −0.120).",
    "The default option on <b>any route riders rated fast (5) and uncrowded (1)</b> (cost per segment −0.080).",
])
story.append(P("Output of the real routing worker on a 5-node test network:"))
story.append(mono_block([
    "balanced profile, no feedback:           OK      transfer cost = -1.596 on a trip with 0 transfers",
    "'Fewer Transfers' profile, no feedback:  FAILED  search budget exceeded (220,001 states)",
    "balanced, route rated fast + uncrowded:  FAILED  search budget exceeded (220,001 states)",
]))
story.append(Spacer(1, 4))
story += bullets([
    "<b>Consequences:</b> good feedback makes a route unusable; the “Fewer Transfers” alternative "
    "never appears; the A* optimality claim is invalid; the API returns negative transfer costs. "
    "Report Table 6.3.2 lists only 2+ transfers, which hides the problem.",
    "<b>Fix:</b> charge the penalty once per transfer, as max(0, f(k) − f(k−1)), and add a test "
    "that every segment cost is above zero.",
])

story.append(P("2.2 The bus “speed” cost is not travel time", "h2"))
story += bullets([
    "Each bus segment costs (5 − speed rating) / 4, which is 0.5 with no feedback, whatever its "
    "length or duration. Crowding and availability work the same way.",
    "So a bus ride's cost grows with the <b>number of graph segments</b>, not minutes or "
    "kilometres. Adding nodes (densification) makes buses look more expensive than walking. "
    "Travel time is used only for the displayed ETA.",
    "The heuristic is in time units while bus costs are in rating units, so it is not admissible.",
    "<b>Fix:</b> cost = travel time × slowness multiplier; crowding × time in vehicle; waiting "
    "time from availability. Then prove the heuristic never overestimates.",
])

story.append(CondPageBreak(170))
story.append(P("2.3 The graph statistics can't be reproduced", "h2"))
story.append(table([
    ["", "Report", "Current code (400 m densify)", "No densification", "Legacy nodes.kmz", "H3 builder (repo doc)"],
    ["Routes", "46", "46", "46", "—", "46"],
    ["Candidate nodes", "1,650", "2,001", "1,012", "—", "—"],
    ["Final nodes", "<b>685</b>", "<b>1,584</b>", "664", "<b>685 points</b>", "515"],
    ["Directed edges", "<b>1,948</b>", "<b>4,852</b>", "2,874", "—", "2,504"],
], [72, 58, 100, 78, 82, CONTENT_W - 390]))
story.append(Spacer(1, 4))
story.append(P("The repo holds three different graphs, and the report cites a fourth set of "
               "numbers that matches the hand-drawn legacy node file. A reviewer who clones the "
               "repo will spot this within minutes."))

story.append(P("2.4 Rebuilding the graph destroys collected data", "h2"))
story += bullets([
    f"Both the server and the Python builder run {code('TRUNCATE … RESTART IDENTITY CASCADE')} on the graph tables.",
    "<b>CASCADE</b> also empties every table linked to routes: rider feedback, live metrics, "
    "driver availability and driver sessions.",
    "<b>RESTART IDENTITY</b> renumbers routes, so saved travel history now points to different routes.",
    "Admin-drawn routes are not in the KMZ, so a rebuild deletes them too.",
    "This defeats objective 4 (“collect usage data to inform planning”) and rules out any long-term study.",
])

story.append(P("2.5 Distances are computed as degrees × 111,000", "h2"))
story += bullets([
    "At Damascus (33.5° N) a degree of longitude is about 92.8 km, so east-west lengths are overstated.",
    "Measured over all 4,852 edges against true distance: <b>+9.8% on average, up to +19.8%</b>. "
    "Bus distances and ETAs are biased upward.",
    "<b>Fix:</b> use a metric projection (UTM zone 37N, EPSG:32637) or PostGIS geography.",
])

story.append(CondPageBreak(150))
story.append(P("2.6 Smaller defects", "h2"))
story += bullets([
    "Admin-drawn routes get no transfer points with existing routes; they connect only through walking.",
    "The “precomputed walking” fallback step is dead code: the builder never writes walking edges.",
    "When two routes overlap along a stretch of road, the builder adds no transfer node (1 route pair today).",
    "The builder saves routes with no base price; it is only patched when the server restarts.",
    "The bus-only graph has 4 disconnected pieces (1,581 nodes + 3 isolated nodes).",
    "No trip is needed to rate a route, so one person with several accounts can stuff ratings.",
    "One worker runs up to 5 route profiles in a row per request, each calling third-party demo "
    "OSRM servers, so speed and uptime depend on servers you don't control.",
    "The README is out of date: it describes RBAC hardening as still open (it's done) and promises "
    "a 90-day history expiry, a Groq LLM step and a docs folder (none exist).",
])

# ---- report critique
story.append(CondPageBreak(200))
story.append(P("3. Analysis of the report itself", "h1"))
story.append(P("3.1 Scorecard", "h2"))
grade_col = {"Weak": "#991B1B", "Overstated": "#991B1B", "Missing": "#991B1B", "Poor": "#991B1B",
             "Mixed": "#92400E", "Needs edit": "#92400E"}
score = [
    ("Problem definition", "Weak", "One-sentence problem statement; objectives can't be measured; no research questions"),
    ("Novelty claim", "Overstated", "“First to allow boarding anywhere”, but the GTFS standard already supports hail-and-ride (continuous pickup/drop-off). Your own model uses virtual stops at most 400 m apart."),
    ("Literature review", "Weak", "10 references, about 4 on topic; 4 paragraphs on a thesis-writing framework; core routing work missing; at least 2 wrong citations"),
    ("Method", "Mixed", "Graph pipeline described well; the cost model described is not the one implemented"),
    ("Evaluation", "Missing", "Build/lint and hand-computed formulas are not testing. No baselines, no measured speed, no ground truth, no users"),
    ("Internal consistency", "Poor", "See 3.2"),
    ("Writing", "Needs edit", "Paraphrasing-tool residue, typos, broken table of contents"),
    ("Reproducibility", "Poor", "No code version, no dataset release, numbers can't be reproduced"),
]
rows = [["Dimension", "Grade", "Main issue"]]
for d, g, m in score:
    rows.append([d, f'<font color="{grade_col[g]}"><b>{g}</b></font>', m])
story.append(table(rows, [95, 65, CONTENT_W - 160]))

story.append(P("3.2 Internal contradictions", "h2"))
story += bullets([
    "<b>Offline:</b> claimed in the Abstract, 1.3, 2.5, 3.4 advantages, 7.4 and the Arabic abstract; Table 3.4 says “No”.",
    "<b>ULTRA:</b> section 2.9 says it inspired on-the-fly queries; 3.2 says you borrowed its precomputation. These are opposites.",
    "<b>Cost components:</b> the Arabic abstract says five; 6.2.3 lists six.",
    "<b>Parameters:</b> 2.8 says walking within 500 m (code: 1000 m default); 6.2.2 says 80,000 states (code: 220,000).",
    "<b>Literature presented as results:</b> the abstract's “results from related studies show…”.",
    "<b>Unmeasured:</b> “reduces unnecessary transfers and walking” is never measured anywhere.",
    "<b>“100% success” (Arabic abstract):</b> only the omitted audit supports it, and there 48 of 60 routes had quality problems.",
    "<b>Tests:</b> 6.2 says there is no test suite; the repo has 11 automated NLP tests.",
    "<b>Front matter:</b> June vs. April 2026 dates, a stray “no” on the cover, two spellings of the supervisors' names, two different titles, and two sections numbered 2.9.",
])

story.append(CondPageBreak(200))
story.append(P("3.3 Citations to fix", "h2"))
story.append(table([
    ["Problem", "Fix"],
    ["SETF [10] takes 4 paragraphs of Related Works; it is a thesis-writing framework, not transit work", "One sentence in a “development methodology” paragraph"],
    [f"[4] Weicker is cited as Journal of Transport Geography vol. 98; the paper appeared in Geoforum ({link('https://www.ssoar.info/ssoar/handle/document/77732', 'SSOAR record')})", "Correct the journal, year and pages"],
    [f"[6] “ULTRA (Bast et al., 2016)”: ULTRA is by Baum, Buchhold, Sauer, Wagner and Zündorf, ESA 2019 ({link('https://arxiv.org/abs/1906.04832', 'arXiv')}), and it is about <i>unlimited</i> transfers", "Cite it correctly; cite Bast et al. 2016 separately as the survey it is"],
    [f"[7] Digital Matatus has no URL and isn't peer-reviewed", f"Cite Williams et al., J. Transport Geography 49 (2015) 39–51 ({link('https://ideas.repec.org/a/eee/jotrge/v49y2015icp39-51.html', 'RePEc')})"],
    ["[1] Cervero (2000) backs present-day claims about NYC, Miami, Ukraine and others", "Use current sources or cut the country list"],
    ["NAVER Labs, OpenTripPlanner, Trufi, Wa-ka, 2GIS and Transit App have no citations", "Cite them or remove the comparison cells"],
    ["Missing core work: RAPTOR, Connection Scan, multi-criteria search, informal transit mapping, crowd-sourced transit apps", "Add them (see the full analysis for the list)"],
], [CONTENT_W * 0.6, CONTENT_W * 0.4]))

story.append(P("3.4 The evaluation chapter", "h2"))
story.append(P("Chapter 6 shows build passes, constants copied from the code and formula values "
               "worked out by hand. That checks the arithmetic, not the system. None of these "
               "claims is measured: “fewer than 500 states”, “sub-second response”, “under 10 s "
               "for 200 routes”, “1–2 extra nodes per long segment”, “under 100 ms on phones”."))

# ---- research plan
story.append(CondPageBreak(300))
story.append(P("4. Turning it into research", "h1"))
story.append(P("4.1 Choose one contribution", "h2"))
opt_rows = [
    ["Option", "Contribution", "Publishability"],
    ["<b>A. Algorithmic / GIS</b>", "Routable graph from raw route lines + preference-aware routing on hail-and-ride networks, with sensitivity analysis and baselines", '<font color="#166534"><b>Highest</b>: uses what you built</font>'],
    ["B. Crowdsourcing", "Reliable crowd estimates of crowding, price and speed", "Medium; needs real reports"],
    ["C. Arabic NLP", "Extracting origin/destination from dialect transit queries", "Medium; short paper"],
    ["D. Dataset", "Open Damascus informal network (46 routes) + derived graph", "Good companion to A"],
    ["E. System paper", "“We built an app”", '<font color="#991B1B">Low: rejected without evaluation</font>'],
]
story.append(table(opt_rows, [100, CONTENT_W - 230, 130]))
story.append(Spacer(1, 6))
story.append(callout("<b>Pick A as the main paper and release D with it</b> (with a citable DOI). "
                     "Fold B in as one simulation section. Write C separately if someone owns it.<br/>"
                     "<i>Working title: “Journey Planning on Stop-Free Hail-and-Ride Networks: Graph "
                     "Construction from Route Polylines and Preference-Aware Search. A Damascus Case Study.”</i>"))

story.append(P("4.2 Research questions", "h2"))
story.append(table([
    ["RQ", "Question", "Main metric"],
    ["RQ1", "How do the transfer, merge, densification and simplification settings trade graph size against walking and route quality?", "Graph size vs. walking distance vs. audit issue rate"],
    ["RQ2", "Does true “board anywhere” (snapping the rider onto the route line) beat nearest-node or fixed-stop boarding?", "Walking, total time, share of trips with a route"],
    ["RQ3", "Are the route alternatives genuinely different and efficient?", "Share of results on the exact best-trade-off (Pareto) set"],
    ["RQ4", "How fast and how reliably do crowd ratings become accurate under noisy or fake reports?", "Error vs. number of reports"],
    ["RQ5", "How accurate are ETAs compared with real GPS-logged trips?", "Average error in minutes"],
], [32, CONTENT_W - 192, 160]))

story.append(CondPageBreak(160))
story.append(P("4.3 Fix first (before any experiment)", "h2"))
story += bullets([
    "Transfer penalty: once per transfer, never below zero, with a test.",
    "Time-based costs; prove the heuristic never overestimates.",
    "Use the confidence blend (or a Bayesian prior) and the slowness multiplier.",
    "Distances in metres (UTM 37N).",
    "A rebuild that keeps feedback and route IDs, and serves the old graph meanwhile.",
    "Log latency, search size and success per request; fix random seeds.",
    "Drop the offline claim (move it to future work) unless you build and measure it.",
    "Implement true line-snapping boarding: this is the treatment for RQ2.",
])

story.append(P("4.4 Experiments", "h2"))
story.append(table([
    ["ID", "Experiment", "Compared against", "Measures"],
    ["E1", "Parameter sweep of the graph builder", "Current defaults; H3 builder", "Size, walking, success, audit issues, speed"],
    ["E2", "Boarding model", "Nearest node; fixed stops every 300/500 m", "Walking, time, coverage"],
    ["E3", "Remove one cost term at a time; best-trade-off check", "Fastest-only routing; exact multi-criteria search", "Distinctness and efficiency of alternatives"],
    ["E4", "Crowd-rating simulation (noise, fake reports, drift)", "Raw average vs. confidence blend vs. Bayesian", "Error vs. number of reports"],
    ["E5", "40–60 real trips in Damascus with GPS logging", "Local riders' choices", "ETA error, rider ratings"],
    ["E6", "Scaling: 46 → 200 → 500 routes (+ Nairobi data)", "—", "Build time, memory, response time"],
    ["E7", "(Optional) Arabic trip parsing on ~300 labelled queries", "Simple fuzzy match; an LLM", "Accuracy"],
], [26, 150, 150, CONTENT_W - 326]))
story.append(Spacer(1, 4))
story.append(P("<b>Statistics:</b> paired comparisons over the same trips (Wilcoxon signed-rank with "
               "effect size), medians with bootstrap 95% confidence intervals, and parameter grids "
               "fixed before running. Re-run the existing route audit on the fixed code as a "
               "quality metric."))

story.append(CondPageBreak(190))
story.append(P("4.5 Data, venues and timeline", "h2"))
story.append(table([
    ["Need", "Source"],
    ["Network", f"{code('script/busses.kmz')}: record who traced it, when, how it was checked, and the licence"],
    ["Second city", f"Digital Matatus Nairobi data ({link('https://dusp.mit.edu/projects/digital-matatus', 'project page')}); check the licence"],
    ["Trip sample", "500+ random trips stratified by length, plus consented real trips from travel history"],
    ["Ground truth", "40–60 GPS-logged field trips across routes and times of day; 5–10 daily riders rating routes"],
], [80, CONTENT_W - 80]))
story.append(Spacer(1, 6))
story.append(table([
    ["Venue (check current calls for papers)", "Fit"],
    ["IEEE ITSC (conference)", "Applied intelligent transport; a good first target"],
    ["ATMOS (algorithms workshop)", "Only if the algorithm and proofs are strong"],
    ["ACM SIGSPATIAL", "Graph construction from geometry"],
    ["J. Transport Geography / Transport Reviews", "Informal-transit angle; needs strong field data"],
    ["IEEE Access", "Faster, open access; a fallback"],
], [190, CONTENT_W - 190]))
story.append(Spacer(1, 6))
story.append(table([
    ["Weeks", "Work"],
    ["1–2", "Fixes, tests, logging; tag a research version of the code"],
    ["3–4", "Experiments E1–E4"],
    ["5–6", "Field trips (E5), after ethics approval"],
    ["7", "Scaling (E6) and optional NLP (E7)"],
    ["8–9", "Writing (arXiv preprint first)"],
    ["10", "Supervisor review, then submit"],
], [60, CONTENT_W - 60]))
story.append(Spacer(1, 4))
story.append(P("<b>Ethics:</b> GPS traces and travel history are personal data. Get consent, blur "
               "locations to at least 100–200 m, strip user IDs from exports, and get university "
               "ethics approval before the field study."))

# ---- fix list + tldr
story.append(CondPageBreak(300))
story.append(P("5. Priority fix list", "h1"))
prio = [
    ("P0", "Clamp the transfer penalty and charge it once per transfer", "2.1"),
    ("P0", "Time-based bus costs; admissible heuristic", "2.2"),
    ("P0", "Rebuild that keeps data and stable route IDs", "2.4"),
    ("P0", "Regenerate the graph statistics from the code; correct the report", "2.3"),
    ("P0", "Implement offline routing or remove the claim", "1 (#21)"),
    ("P1", "Confidence blending; slowness multiplier in the ETA", "1 (#5–6)"),
    ("P1", "Metric distances in the builder", "2.5"),
    ("P1", "Driver screen; admin KMZ upload; rebuild button with status", "1 (#16, 17, 31)"),
    ("P1", "Crowding/slowness warnings in route results", "1 (#26)"),
    ("P2", "User management and blocking; route editing; incident reports", "1 (#19, 30, 32)"),
    ("P2", "Show feedback comments to admins; time-windowed ratings", "1 (#24, 25)"),
    ("P2", "Update the README", "2.6"),
]
pc = {"P0": "#991B1B", "P1": "#92400E", "P2": "#374151"}
rows = [["Priority", "Item", "See section"]]
for p, item, ref in prio:
    rows.append([f'<font color="{pc[p]}"><b>{p}</b></font>', item, ref])
story.append(table(rows, [55, CONTENT_W - 140, 85]))

story.append(Spacer(1, 10))
story.append(P("TL;DR", "h1"))
story.append(callout(
    "• <b>15 of 37 claims are missing or wrong, 11 are partial.</b> Biggest gaps: no offline "
    "routing, no driver screen, no KMZ upload, no user management or blocking.<br/>"
    "• <b>The cost model in the code is not the one in the report.</b> The transfer penalty goes "
    "negative; “Fewer Transfers” and good feedback both make routing fail (reproduced).<br/>"
    "• <b>The graph numbers and the testing chapter can't support publication.</b> Regenerate "
    "the numbers from the code and run a real evaluation against baselines.<br/>"
    "• <b>Research path:</b> fix the P0 items, then write paper A (graph construction + "
    "preference-aware hail-and-ride routing, Damascus + Nairobi) with an open dataset. "
    "About 10 weeks."))

story.append(P("Sources", "h2"))
story += bullets([
    link("https://gtfs.org/schedule/examples/continuous-stops/", "GTFS: continuous stops (hail-and-ride) examples"),
    link("https://gtfs.org/getting-started/features/flexible_services/", "GTFS: flexible services"),
    link("https://arxiv.org/abs/1906.04832", "Baum et al., ULTRA: Unlimited Transfers (ESA 2019), arXiv 1906.04832"),
    link("https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ESA.2019.14", "ULTRA, LIPIcs ESA 2019 record"),
    link("https://ideas.repec.org/a/eee/jotrge/v49y2015icp39-51.html", "Williams et al., The Digital Matatu Project, J. Transport Geography 49 (2015)"),
    link("https://dusp.mit.edu/projects/digital-matatus", "Digital Matatus project page (MIT)"),
    link("https://www.ssoar.info/ssoar/handle/document/77732", "Weicker, Marshrutka (in)formality in southern Russian cities (Geoforum), SSOAR record"),
    link("https://svn.vsp.tu-berlin.de/repos/public-svn/publications/vspwp/2013/13-11/Roeder2013Minibus.pdf", "TU Berlin VSP, minibus routing report (Röder 2013)"),
], style="bullet")
story.append(Spacer(1, 6))
story.append(P("Evidence scripts in the repository: research/repro_graph_stats.py (graph numbers) "
               "and research/negative_cost_repro.mjs (negative transfer cost). Full write-up: "
               "research/REPORT_VS_APP_ANALYSIS.md.", "small"))

# keep headings off the bottom of a page without making tables unsplittable
fixed = []
for f in story:
    if isinstance(f, Paragraph) and f.style.name in ("h1", "h2") and not (
            fixed and isinstance(fixed[-1], (CondPageBreak, PageBreak))):
        fixed.append(CondPageBreak(95 if f.style.name == "h2" else 120))
    fixed.append(f)
story = fixed

doc = SimpleDocTemplate(
    OUT, pagesize=A4, leftMargin=LM, rightMargin=RM, topMargin=17 * mm,
    bottomMargin=17 * mm, title="Rakeb: Report vs. App Audit",
    author="Rakeb project audit", subject="Report vs. codebase audit and research plan",
)
doc.build(story, onFirstPage=first_page, onLaterPages=later_pages)
print("wrote", OUT)

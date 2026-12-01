"""Images in the composer, in the sent message and in a run's reply (RCHENLAB/AiScientist issue 115), under node:
attach, paste and drop with thumbnails that can be removed, the limits, the notice for a model that cannot
read images, a message's thumbnails (escaped, opening full size) and a run's figures inline. Then the page's
CSS: every chat image is shown whole at a size that fits the message, the chat stays at the bottom as one
loads, and the preview's Download is a styled button.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from test_console_data_menu_js import _function

APP = Path(__file__).resolve().parents[1] / "frontend" / "console" / "app.js"
CSS = APP.with_name("styles.css")
INDEX = APP.with_name("index.html")


def _run_verbose(body: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = APP.read_text(encoding="utf-8")
    consts = source[source.index("const IMAGE_TYPES"):source.index("function figuresHtml(")]   # the limits as shipped
    block = (consts + _function(source, "figuresHtml") + _function(source, "userImagesHtml")
             + _function(source, "forgetSessionVision") + _function(source, "sessionVision")
             + _function(source, "renderImageChips") + _function(source, "paintImageNote")
             + _function(source, "addComposerImages") + _function(source, "discardUploadedImage")
             + _function(source, "clearComposerImages")
             + _function(source, "imageFilesOf") + _function(source, "wireComposerImages") + _function(source, "onDataDrop"))
    run = subprocess.run([node, "-e", _HARNESS + block + "\n(async () => {\n" + body + '\nconsole.log("ok");\n})().catch((e) => { console.error(e); process.exit(1); });'],
                         capture_output=True, text=True, timeout=60)
    return run.stdout.strip() if run.returncode == 0 else run.stderr[-1500:]


_HARNESS = r'''
const assert = require("assert");
const escapeHtml = (v) => String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[c]));
const fmtSize = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : n + " B");
const els = {};
const mk = (id) => els[id] ||= { id, innerHTML: "", value: "", hidden: false, listeners: {}, className: "", textContent: "",
  classList: { toggle(c, on) { els[id].hidden = c === "hidden" ? !!on : els[id].hidden; }, add() {}, remove() {} },
  addEventListener(t, f) { this.listeners[t] = f; }, click() { this.clicked = true; } };
const $ = (id) => mk(id);
const state = { connectionId: "conn1" };
const chat = { sid: "7", images: [] };
const activeChat = () => chat, activeSession = () => ({ cid: 9 }), authed = () => true, chatVisible = () => true;
let seq = 0; const rid = () => "k" + (++seq);
const toasts = []; const toast = (t) => toasts.push(t);
const isUnreachable = () => false;
const revoked = []; globalThis.URL = { createObjectURL: (f) => "blob:" + f.name, revokeObjectURL: (u) => revoked.push(u) };
let uploads = [], deletes = [], vision = { accepts_images: true, model: "gpt-4o" }, failUpload = null, visionAsked = 0;
let holdUpload = null;
globalThis.fetch = async (url, opt) => {
  if (opt && opt.method === "DELETE") { deletes.push(url); return { ok: true, status: 200, json: async () => ({}) }; }
  uploads.push({ url, opt });
  if (holdUpload) await holdUpload;
  if (failUpload) return { ok: false, status: failUpload, json: async () => ({ detail: "Only PNG, JPEG, WebP and GIF images can be attached." }) };
  const name = decodeURIComponent(/name=([^&]*)/.exec(url)[1]);
  const id = "i" + uploads.length;
  return { ok: true, status: 200, json: async () => ({ image: { id, name, mime: opt.headers["Content-Type"], size: opt.body.size, url: `/api/chat-images/9/${id}.png` } }) };
};
const api = async () => { visionAsked++; return vision; };
const file = (name, type, size = 100) => ({ name, type, size });
let dropped = { files: [], folders: [] }; const droppedUploads = async () => dropped;
const uploadedDatasets = [], uploadedFolders = [];
const uploadDataset = (f) => uploadedDatasets.push(f.name), uploadFolder = (fl) => uploadedFolders.push(fl.length);
'''


def test_attach_shows_a_thumbnail_uploads_without_hpc3_and_can_be_removed():
    assert _run_verbose(r'''
await addComposerImages([file("error.png", "image/png"), file("fig.jpg", "image/jpeg")]);
assert.equal(uploads.length, 2);
assert.ok(uploads[0].url.startsWith("/api/conversations/9/images?name=error.png"));       // no HPC3 connection involved
assert.equal(uploads[0].opt.headers["Content-Type"], "image/png");
assert.deepEqual(chat.images.map((i) => i.id), ["i1", "i2"]);
const html = els.imageChips.innerHTML;
assert.ok(html.includes('class="image-chip"') && (html.match(/<img /g) || []).length === 2);
assert.ok(html.includes('data-remove-image="') && html.includes("blob:error.png"));
assert.equal(els.imageChips.hidden, false);
// removing one before sending drops it and frees its thumbnail
wireComposerImages();
const key = chat.images[0].key;
els.imageChips.listeners.click({ target: { closest: (sel) => sel === "[data-remove-image]" ? { dataset: { removeImage: key } } : null } });
assert.deepEqual(chat.images.map((i) => i.id), ["i2"]);
assert.ok(revoked.includes("blob:error.png"));
assert.deepEqual(deletes, ["/api/conversations/9/images/i1"]);                     // and the server deletes it
clearComposerImages(chat);
assert.deepEqual(chat.images, []) ; assert.equal(els.imageChips.hidden, true);
''') == "ok"


def test_paste_takes_a_screenshot_but_leaves_text_pasting_alone():
    assert _run_verbose(r'''
wireComposerImages();
let prevented = 0;
const paste = (files) => els.chatInput.listeners.paste({ clipboardData: { files }, preventDefault: () => prevented++ });
paste([]);                                            // text: not intercepted
assert.equal(prevented, 0); assert.equal(uploads.length, 0);
paste([file("", "image/png")]);                       // a screenshot has no name
await new Promise((r) => setTimeout(r, 10));
assert.equal(prevented, 1);
assert.equal(chat.images.length, 1);
assert.equal(chat.images[0].name, "pasted image");
paste([file("notes.pdf", "application/pdf")]);        // not an image: left to the browser
assert.equal(prevented, 1);
''') == "ok"


def test_the_picture_button_and_the_file_chooser_attach_images():
    assert _run_verbose(r'''
wireComposerImages();
els.imageBtn.listeners.click();
assert.equal(els.imageFile.clicked, true);
els.imageFile.files = [file("a.webp", "image/webp"), file("b.csv", "text/csv"), file("c.gif", "image/gif")];
els.imageFile.listeners.change();
await new Promise((r) => setTimeout(r, 10));
assert.deepEqual(chat.images.map((i) => i.name), ["a.webp", "c.gif"]);
assert.equal(els.imageFile.value, "");
''') == "ok"


def test_the_limits_five_images_seven_and_a_half_megabytes_and_only_four_types():
    assert _run_verbose(r'''
// 7.5 MB: the Claude API's 10 MB per image counts the base64 text
assert.equal(IMAGE_MAX_BYTES, 7500000);
assert.ok(Math.ceil(IMAGE_MAX_BYTES / 3) * 4 <= 10000000);
await addComposerImages([file("big.png", "image/png", 8000000)]);
assert.equal(chat.images.length, 0); assert.equal(uploads.length, 0);
assert.equal(toasts.at(-1), "big.png is 8.0 MB; the limit is 7.5 MB each.");
await addComposerImages([file("ok.png", "image/png", 7500000)]);
assert.equal(chat.images.length, 1); chat.images = []; uploads = [];
await addComposerImages([file("v.svg", "image/svg+xml"), file("p.pdf", "application/pdf"), file("t.tiff", "image/tiff")]);
assert.equal(chat.images.length, 0); assert.equal(uploads.length, 0);
assert.ok(toasts.slice(-3).every((t) => t.includes("not a PNG, JPEG, WebP or GIF")));
await addComposerImages(Array.from({ length: 7 }, (_, i) => file(`s${i}.png`, "image/png")));
assert.equal(chat.images.length, 5); assert.equal(uploads.length, 5);
assert.ok(toasts.at(-1).includes("At most 5 images per message"));
''') == "ok"


def test_an_image_removed_while_it_uploads_is_deleted_on_the_server_once_it_arrives():
    assert _run_verbose(r'''
wireComposerImages();
let release; holdUpload = new Promise((r) => { release = r; });
const pending = addComposerImages([file("slow.png", "image/png")]);
await new Promise((r) => setTimeout(r, 5));
const key = chat.images[0].key;
els.imageChips.listeners.click({ target: { closest: (sel) => sel === "[data-remove-image]" ? { dataset: { removeImage: key } } : null } });
assert.equal(chat.images.length, 0); assert.deepEqual(deletes, []);            // no id yet: nothing to delete
release(); await pending;
assert.deepEqual(chat.images, []);
assert.deepEqual(deletes, ["/api/conversations/9/images/i1"]);
''') == "ok"


def test_an_upload_the_server_refuses_leaves_no_thumbnail_and_says_why():
    assert _run_verbose(r'''
failUpload = 400;
await addComposerImages([file("fake.png", "image/png")]);
assert.equal(chat.images.length, 0);
assert.ok(toasts.at(-1).includes("Image not attached") && toasts.at(-1).includes("PNG, JPEG, WebP and GIF"));
assert.ok(revoked.includes("blob:fake.png"));
''') == "ok"


def test_the_composer_says_when_the_model_cannot_read_images():
    assert _run_verbose(r'''
await addComposerImages([file("a.png", "image/png")]);
await paintImageNote();
assert.ok(els.imageNote.textContent.includes("Sent to the model") && !els.imageNote.className.includes("bad"));
forgetSessionVision();
vision = { accepts_images: false, model: "deepseek-v4.1-flash" };
await paintImageNote();
assert.ok(els.imageNote.className.includes("bad"));
assert.ok(els.imageNote.textContent.includes("deepseek-v4.1-flash") && els.imageNote.textContent.includes("cannot read images") && els.imageNote.textContent.includes("will not be sent"));
''') == "ok"


def test_a_model_switch_on_the_same_connection_asks_again_whether_it_reads_images():
    switch = _function(APP.read_text(encoding="utf-8"), "selectLlmEndpoint")
    assert _run_verbose(r'''
const CLUSTER_PREFIX = "cluster:", isClusterValue = (v) => String(v || "").startsWith(CLUSTER_PREFIX);
const clusterValue = (id) => CLUSTER_PREFIX + id, apiKeys = { activeId: null }, clusterModels = { models: [] };
const syncEndpointActions = () => {}, snapEndpointSelect = () => {}, openEgressDialog = () => {};
const baseFetch = globalThis.fetch;
globalThis.fetch = async (url, opt) => url === "/api/llm-endpoint"
  ? { ok: true, status: 200, json: async () => ({ credential: { label: "Claude key" } }) } : baseFetch(url, opt);
''' + switch + r'''
vision = { accepts_images: false, model: "deepseek-v4.1-flash" };
await addComposerImages([file("a.png", "image/png")]);
await paintImageNote();
assert.ok(els.imageNote.className.includes("bad"));
await paintImageNote();
assert.equal(visionAsked, 1);                                   // asked once for this model
// the same connection, another model: the old answer is not kept
vision = { accepts_images: true, model: "claude-sonnet-5-5" };
await selectLlmEndpoint("cred-1");
await new Promise((r) => setTimeout(r, 5));
assert.equal(visionAsked, 2);
assert.ok(!els.imageNote.className.includes("bad") && els.imageNote.textContent.includes("Sent to the model"));
''') == "ok"


def test_a_sent_message_shows_its_thumbnails_escaped_and_opening_full_size():
    assert _run_verbose(r'''
assert.equal(userImagesHtml([]), ""); assert.equal(userImagesHtml(undefined), "");
const html = userImagesHtml([{ id: "i1", name: 'a"><script>alert(1)</script>.png', url: "/api/chat-images/9/i1.png" }]);
assert.ok(html.includes('class="msg-images"') && html.includes('src="/api/chat-images/9/i1.png"'));
assert.ok(html.includes('data-fv-open="/api/chat-images/9/i1.png"'));               // a click opens it full size
assert.ok(!/<script/i.test(html) && html.includes("&lt;script&gt;"));
''') == "ok"


def test_a_runs_figures_appear_in_its_reply_a_few_at_a_time_with_the_rest_one_click_away():
    assert _run_verbose(r'''
const item = (path, kind = "image") => ({ name: path.split("/").pop(), kind, url: "/api/file/alice/run1/" + path });
assert.equal(figuresHtml([item("report/report.pdf", "pdf"), item("tables/de.csv", "table")]), "");
const items = [item("data/preview.png"), item("figures/umap.png"), item("figures/dotplot.png"), item("figures/volcano.png"),
               item("figures/heatmap.png"), item("figures/qc.png"), item("figures/pca.png"), item("figures/violin.png"),
               item("figures/rank_genes.png"), item("figures/umap_clusters.png"), item("figures/volcano_2.png"),
               item("tables/de.csv", "table")];
const html = figuresHtml(items);
assert.equal((html.match(/<figure /g) || []).length, 9);                           // a few thumbnails
assert.ok(!html.includes("data/preview.png"));                                     // figures/ first, data/ not shown
assert.ok(html.includes('data-fv-open="/api/file/alice/run1/figures/umap.png"') && html.includes("<figcaption>umap.png</figcaption>"));
assert.ok(html.includes("data-open-results") && html.includes("2 more figures in Results"));
assert.ok(!figuresHtml(items.slice(1, 3)).includes("data-open-results"));          // nothing left over: no link
// Staging, 2026-11-30: an Atlas run's reply showed the workflow schematic and three of its four plots, and
// the violin sat behind "1 more figure in Results". The schematic is not a result, and a server's plots
// (gene_expression/<query>/, under extra/ once filed) are the run's plots, ahead of data/.
const atlas = ["figures/workflow.png", "data/preview.png",
  ...["dotplot_celltype", "dotplot_majorclass", "featureplot", "violin_majorclass"].map(
    (n) => `extra/gene_expression/HRCA__LRAT/${n}.png`)].map((p) => item(p));
const shown = figuresHtml(atlas);
assert.equal((shown.match(/<figure /g) || []).length, 5);
assert.ok(!shown.includes("workflow.png") && shown.includes("violin_majorclass.png"));
assert.ok(shown.indexOf("violin_majorclass.png") < shown.indexOf("data/preview.png"));
assert.ok(!shown.includes("data-open-results"));
assert.ok(figuresHtml(atlas.slice(2).map((i) => ({ ...i, url: i.url.replace("extra/", "") }))).includes("featureplot.png"));
assert.equal(figuresHtml([item("figures/workflow.png")]), "");                    // a run with no plot shows none
// Production, 2026-11-30: a CellQC reply showed its QC violin only; a library's eight diagnostic plots
// were inside report.html. Handed on under figures/ (cellqc 0.0.7), one library's whole set fits.
const cellqc = ["violin_cellqc_after_qc", ...["barcoderank", "ambient", "violin_before", "violin_after", "nf_umi",
  "pANN", "umap", "score"].map((n, i) => `Sample2_Ddx41_${i + 1}_${n}`)].map((n) => item(`figures/${n}.png`));
const qc = figuresHtml([item("figures/workflow.png"), ...cellqc]);
assert.equal((qc.match(/<figure /g) || []).length, 9);
assert.ok(qc.includes("Sample2_Ddx41_8_score.png") && !qc.includes("data-open-results"));
// only the run's own files: an image URL of another kind never becomes a thumbnail
const hostile = figuresHtml([{ name: 'x"><script>', kind: "image", url: "https://evil.example/p.png" },
                             { name: 'y"><img src=x onerror=alert(1)>', kind: "image", url: "/api/file/a/r/figures/y.png" }]);
assert.ok(!hostile.includes("evil.example") && !/<img src=x/i.test(hostile) && !/<script/i.test(hostile));
''') == "ok"


def test_dropping_pictures_on_the_chat_attaches_images_and_other_files_still_upload_as_data():
    assert _run_verbose(r'''
// With no HPC3 connection a dropped picture still attaches; the data file waits for a connection.
state.connectionId = null;
dropped = { files: [file("plot.png", "image/png"), file("cells.h5ad", "application/octet-stream")], folders: [] };
await onDataDrop({});
await new Promise((r) => setTimeout(r, 10));
assert.deepEqual(chat.images.map((i) => i.name), ["plot.png"]);
assert.deepEqual(uploadedDatasets, []);
assert.ok(toasts.at(-1).includes("Connect to HPC3 first"));
// Connected: the picture is an image, the rest is an upload, a folder stays a folder upload.
state.connectionId = "conn1"; chat.images = [];
dropped = { files: [file("a.jpg", "image/jpeg"), file("b.csv", "text/csv")], folders: [[file("x", "text/plain")]] };
await onDataDrop({});
await new Promise((r) => setTimeout(r, 10));
assert.deepEqual(chat.images.map((i) => i.name), ["a.jpg"]);
assert.deepEqual(uploadedDatasets, ["b.csv"]); assert.deepEqual(uploadedFolders, [1]);
// Only pictures dropped: nothing else is asked for, and no "nothing to upload" complaint.
chat.images = []; uploadedDatasets.length = 0; toasts.length = 0;
dropped = { files: [file("only.png", "image/png")], folders: [] };
await onDataDrop({});
await new Promise((r) => setTimeout(r, 10));
assert.deepEqual(chat.images.map((i) => i.name), ["only.png"]); assert.deepEqual(toasts, []);
''') == "ok"


def _css_rules() -> dict[str, dict[str, str]]:
    """Each selector of ``styles.css`` outside @media, with its declarations merged in file order (a later
    rule wins, as in the browser for selectors of equal weight)."""
    text = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
    text = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*\s*\}", "", text)
    rules: dict[str, dict[str, str]] = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
        decls = {k.strip(): v.strip() for k, v in (d.split(":", 1) for d in body.split(";") if ":" in d)}
        for sel in selectors.split(","):
            rules.setdefault(" ".join(sel.split()), {}).update(decls)
    return rules


def test_every_chat_image_is_shown_whole_and_fits_the_message():
    rules = _css_rules()
    # A reply's Markdown image, a run's figure and a picture in a sent message: shown at their own size
    # or narrowed to the bubble, height in proportion, never cropped and never a fixed thumbnail box.
    for sel in (".md-img", ".msg-img", ".msg-figure img"):
        r = rules[sel]
        assert r["max-width"] == "100%", sel
        assert r["width"] == "auto" and r["height"] == "auto", sel
        assert r["display"] == "block", sel
        assert "100vh" in r["max-height"], sel                         # a tall figure is seen whole in the chat
        assert "object-fit" not in r, sel                              # cover cropped them to 96 / 160 px boxes
        assert r["cursor"] == "zoom-in", sel                           # a click still opens the preview
    # The figures stack, each as wide as the message allows, with its whole name under it.
    assert rules[".msg-figures"]["flex-direction"] == "column"
    assert "width" not in rules[".msg-figure"] and rules[".msg-figure"]["max-width"] == "100%"
    assert "nowrap" not in rules[".msg-figure figcaption"].get("white-space", "")
    # Pictures side by side are not stretched to the tallest one's height.
    assert rules[".msg-images"]["align-items"] == "flex-start"
    assert rules[".msg-img"]["min-width"] == "0"


def test_the_preview_download_is_a_styled_button_like_its_neighbours():
    html = INDEX.read_text(encoding="utf-8")
    link = re.search(r'<a id="filePreviewDownload"[^>]*>(.*?)</a>', html).group(0)
    assert 'class="ghost small"' in link and "download" in link
    assert "⬇" not in link and 'class="material-symbols-outlined msym"' in link   # the console's icon set
    rules = _css_rules()
    ghost = rules["a.ghost"]
    # Before, only button.ghost had a rule: the link was the browser's underlined text.
    assert ghost["text-decoration"] == "none" and ghost["color"] == "var(--accent)"
    assert ghost["display"] == "inline-flex" and ghost["border-radius"] == "980px"
    assert ghost["background"] == "transparent"
    assert rules["a.ghost:hover"]["background"].startswith("rgba(var(--accent-rgb)")
    assert "outline" in rules["a.ghost:focus-visible"]
    assert rules["a.ghost.small"] == {"padding": rules["button.small"]["padding"], "font-size": rules["button.small"]["font-size"]}
    # Colours come from the palette's tokens only, so the button follows the page's palette.
    for sel in ("a.ghost", "a.ghost:hover", "a.ghost:active", "a.ghost:focus-visible"):
        assert not re.search(r"#[0-9a-f]{3,8}\b", " ".join(rules[sel].values()), re.I), sel


def test_the_chat_stays_at_the_bottom_while_an_image_loads_unless_the_reader_scrolled_up():
    source = APP.read_text(encoding="utf-8")
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = r"""
const assert = require("assert");
const listeners = {};
const cs = { scrollTop: 0, scrollHeight: 1000, clientHeight: 400,
  addEventListener(t, f, opt) { listeners[t] = { f, capture: opt === true || (opt && opt.capture) }; } };
const $ = (id) => (id === "chatStream" ? cs : null);
const state = {};
""" + _function(source, "nearBottom") + _function(source, "stickToBottom") + _function(source, "wireChatScroll") + r"""
wireChatScroll();
assert.equal(listeners.load.capture, true);            // load does not bubble: caught on the way down
cs.scrollTop = 600; listeners.scroll.f();               // at the bottom
cs.scrollHeight = 1700;                                 // a figure loaded and grew the chat
listeners.load.f({ target: { tagName: "IMG" } });
assert.equal(cs.scrollTop, 1700);
cs.scrollTop = 100; listeners.scroll.f();               // the reader scrolled up to read
cs.scrollHeight = 2400;
listeners.load.f({ target: { tagName: "IMG" } });
assert.equal(cs.scrollTop, 100);                        // left where they are
cs.scrollTop = 2000; listeners.scroll.f();
cs.scrollHeight = 2600;
listeners.load.f({ target: { tagName: "IFRAME" } });   // only images
assert.equal(cs.scrollTop, 2000);
console.log("ok");
"""
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=60)
    assert (run.stdout.strip() if run.returncode == 0 else run.stderr[-1500:]) == "ok"

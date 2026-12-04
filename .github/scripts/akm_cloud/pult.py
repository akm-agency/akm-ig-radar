"""Small additive patch for the production pult and an encrypted cloud supplement."""
import json
import sys

from transport import BRANCH, RAW, seal, unseal


MARKER = "/* akm-cloud-publisher-v1 */"
LOADER = """/* akm-cloud-publisher-v1 */
/* pinned-cloud-ref */
let cloudLoadError = false;
let cloudRevision = "pulse-cloud";
const cloudRawBase = "https://raw.githubusercontent.com/akm-agency/akm-ig-radar/";
try {
  const ref = await fetch("https://api.github.com/repos/akm-agency/akm-ig-radar/git/ref/heads/pulse-cloud?t=" + Date.now(), {cache:"no-store"});
  if (ref.ok) {
    const sha = (await ref.json())?.object?.sha;
    if (/^[a-f0-9]{40}$/.test(sha || "")) cloudRevision = sha;
  }
} catch (error) { /* The ordinary branch URL remains available offline from the ref API. */ }
try {
  const cloudResponse = await fetch(cloudRawBase + cloudRevision + "/cards.enc?t=" + Date.now(), {cache:"no-store"});
  if (!cloudResponse.ok) throw new Error("HTTP " + cloudResponse.status);
  const cloudData = JSON.parse(new TextDecoder().decode(await window.akmOpen(new Uint8Array(await cloudResponse.arrayBuffer()))));
  const oldKeys = new Set((D.posts || []).map(p => p.key));
  for (const card of cloudData.posts) {
    if (card.cloud && !oldKeys.has(card.key) && card.key.startsWith(card.account + "__cloud-")) {
      card.slides = card.slides.map(p => p.replace(cloudRawBase + "pulse-cloud/", cloudRawBase + cloudRevision + "/"));
      D.posts.push(card);
    }
  }
} catch (error) { cloudLoadError = true; }
"""


def patch_ui(text):
    if 'id="cloud-review-index"' not in text:
        anchor = '<main id="view"'
        if text.count(anchor) != 1:
            raise ValueError("Cannot locate the pult's main view for the cloud review link")
        link = ('<div style="margin:8px 0 12px"><a class="btn go" id="cloud-review-index" '
                'href="https://github.com/akm-agency/akm-ig-cloud-ops/blob/main/review/index.md" '
                'target="_blank" rel="noopener">Новые карусели в облаке ↗</a></div>\n  ')
        text = text.replace(anchor,link + anchor,1)
    if MARKER in text:
        if "/* pinned-cloud-ref */" not in text:
            start = text.index(MARKER)
            stop = text.index("const knownAccounts = new Set",start)
            text = text[:start] + LOADER + text[stop:]
            text = text.replace("/pulse-cloud/${p.slice(6)}", "/${cloudRevision}/${p.slice(6)}")
        return text
    edits = [
        ("const knownAccounts = new Set", LOADER + "const knownAccounts = new Set"),
        ("const tags = [];\n  if (p.live)", """const tags = [];
  if (!p.building && ["ready","approved"].includes(p.status)) tags.push('<span>' + (p.cloud ? (p.manual ? "Облако · вручную" : "Облако · API") : (p.manual ? "Вручную" : "Домашний издатель")) + '</span>');
  if (p.cloud_error) tags.push('<span class="wtag">' + esc(p.cloud_error) + '</span>');
  if (p.live)"""),
        ("async function decide(p, decision, comment, extra) {", """async function decide(p, decision, comment, extra) {
  if (p.cloud && decision === "approved") {
    if (!extra?.slot) throw new Error("Выберите свободный слот публикации");
    if (!me) throw new Error("Подождите проверки учётной записи GitHub");
    extra = {...extra, cloud_version:p.version, cloud_edit_at:edits[p.key]?.at || null};
  }"""),
        ("const FILES_RAW = p => `https://raw.githubusercontent.com/${REPO}/pulse-files/${p}`;",
         "const FILES_RAW = p => p.startsWith('cloud:') ? `https://raw.githubusercontent.com/${REPO}/${cloudRevision}/${p.slice(6)}` : `https://raw.githubusercontent.com/${REPO}/pulse-files/${p}`;"),
        ("Данные обновлены ${D.updated} ·", "Данные обновлены ${D.updated}${cloudLoadError ? ' · ошибка чтения облачной очереди' : ''} ·"),
    ]
    for anchor, new in edits:
        if text.count(anchor) != 1:
            raise ValueError("Pult structure changed. Keeping existing deployed frontend.")
        text = text.replace(anchor, new, 1)
    return text


def install_ui(radar):
    sha = radar.ref("main")
    page = radar.blob(sha, "pulse/index.html")
    new = patch_ui(page.decode().replace("\r\n", "\n")).encode()
    fallback = "pulse/cloud.html"
    # Normal home build writes index.html. cloud.html uses the same gate and base directory.
    changes = {"pulse/index.html": new} if page != new else {}
    if fallback not in radar.files(sha) or radar.blob(sha, fallback) != new:
        changes[fallback] = new
    return radar.update("main", sha, changes)


def serialized(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def supplement(radar, jobs, accounts):
    sha = radar.ref(BRANCH, optional=True)
    existing = radar.files(sha)
    changes = {}
    cards = []
    for job in jobs:
        doc, state = job.doc, job.state
        assets = []
        for slide, digest in zip(job.slides, job.hashes):
            path = f"frames/{job.key}/{digest}.enc"
            if path not in existing and path not in changes:
                changes[path] = seal(slide.read_bytes(), radar.key)
            assets.append(path)
        paths = [f"{RAW}/{BRANCH}/{path}" for path in assets]
        status = state.get("status", "ready")
        card = {
            "key": job.key, "account": doc["account"], "cloud": True, "manual": doc["account"] not in accounts,
            "headline": doc.get("cover") or doc.get("title") or doc.get("headline") or doc["caption"].splitlines()[0],
            "caption": state.get("caption") or doc["caption"], "slides": paths,
            "full": ["cloud:" + path for path in assets], "version": job.version,
            "status": status, "critic": {**job.critic, "score": doc["score"]}, "created_at": doc["created_at"],
            "updated": state.get("updated") or doc["created_at"], "slot": state.get("slot"),
            "decision_at": state.get("decision_at"), "published_at": state.get("published_at"),
            "permalink": state.get("permalink"), "cloud_error": state.get("notice"),
            "sources": doc.get("sources") if isinstance(doc.get("sources"), list) else [],
            "publication_single": len(paths) == 1, "editor_comment": state.get("comment"),
        }
        cards.append(card)
    payload = serialized({"posts": cards})
    if "cards.enc" not in existing or unseal(radar.blob(sha, "cards.enc"), radar.key) != payload:
        changes["cards.enc"] = seal(payload, radar.key)
    return radar.update(BRANCH, sha, changes)


if __name__ == "__main__":
    from transport import Radar
    if len(sys.argv) != 3 or sys.argv[1] != "--install-ui":
        raise SystemExit("Usage: python pult.py --install-ui <Radar checkout>")
    print("Pult frontend", install_ui(Radar(sys.argv[2], key=None)))

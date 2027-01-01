// How often GromaCAD was downloaded to install it, from the counts GitHub keeps per release file. No tracking, no cookies.
// Counted: the Windows Setup and the Mac and Linux packages (the install command fetches those too).
// Left out: what an installed GromaCAD fetches to update itself (app zip, runtime), source archives, and releases
// before 0.30, which are older than the website and whose files the release tests fetch.
const gromaDownloads = (releases) => {
  const kinds = { windows: /^GromaCAD-Setup-.*\.exe$/, macos: /^GromaCAD-v.*-macos-(arm64|x64)\.tar\.gz$/, linux: /^GromaCAD-v.*-linux-x64\.tar\.gz$/ };
  const out = { total: 0, windows: 0, macos: 0, linux: 0, versions: [] };
  for (const r of releases) {
    const m = /^v(\d+)\.(\d+)/.exec(r.tag_name);
    if (r.draft || !m || +m[1] * 1000 + +m[2] < 30) continue;
    const v = { name: r.tag_name.replace(/^v/, '').replace(/-dev$/, ' Experimental'), date: r.published_at, total: 0, windows: 0, macos: 0, linux: 0 };
    for (const a of r.assets) for (const k in kinds) if (kinds[k].test(a.name)) { v[k] += a.download_count; v.total += a.download_count; }
    for (const k of ['total', ...Object.keys(kinds)]) out[k] += v[k];
    out.versions.push(v);
  }
  out.versions.sort((a, b) => Date.parse(b.date) - Date.parse(a.date));
  return out;
};

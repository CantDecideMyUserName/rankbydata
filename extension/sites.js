const bare = (host) => host.toLowerCase().replace(/\.$/, "").replace(/^www\./, "");

export function pageOf(raw) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (!/^https?:$/.test(url.protocol)) return null;
  url.hash = url.username = url.password = "";
  return url;
}

export function siteOf(url, sites) {
  const host = bare(url.hostname);
  const fits = sites.filter((s) => host === bare(s.domain) || (s.subdomains && host.endsWith(`.${bare(s.domain)}`)));
  // closest site wins
  return fits.sort((a, b) => b.domain.length - a.domain.length)[0] || null;
}

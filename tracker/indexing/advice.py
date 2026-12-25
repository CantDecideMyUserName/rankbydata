from .status import _norm

# first match wins, start of Google's own words
# (starts with, title, what it means, what to do, often on purpose)
REASONS = (
    ("crawled - currently not indexed", "Read, not listed", "Google read the page and chose not to list it.",
     "Compare it with the pages that rank for the same query and add what is missing, or merge it into a stronger "
     "page. Then request indexing.", False),
    ("discovered - currently not indexed", "Found, not read yet", "Google knows the address and has not opened it.",
     "Link to it from pages that get visits. If there are many, take weak pages out of the sitemap and check that the "
     "site answers fast.", False),
    ("url is unknown to google", "Unknown to Google", "Google has never seen this address.",
     "Check that it is in a sitemap Google reads, link to it from another page, then request indexing.", False),
    ("soft 404", "Looks empty", "The page loads, but looks empty or says nothing was found.",
     "Add real content. If the page is gone, answer with a 404 and take it out of the sitemap.", False),
    ("submitted url seems to be a soft 404", "Looks empty",
     "The page loads, but looks empty or says nothing was found.",
     "Add real content. If the page is gone, answer with a 404 and take it out of the sitemap.", False),
    ("not found (404)", "Page not found", "The address answers with a 404 error.",
     "Bring the page back, or redirect it to the closest page and take it out of the sitemap.", False),
    ("submitted url not found (404)", "Page not found", "The address answers with a 404 error.",
     "Bring the page back, or redirect it to the closest page and take it out of the sitemap.", False),
    ("server error (5xx)", "Server error", "The site failed when Google opened the page.",
     "Open the page yourself, look at the hosting logs for that day, fix the error and check again.", False),
    ("redirect error", "Broken redirect", "The redirect loops, is too long or leads nowhere.",
     "Point the address straight at the final page.", False),
    ("blocked due to unauthorized request (401)", "Needs a login",
     "The page asks for a login, so Google cannot read it.",
     "Remove the login if you want the page on Google. If not, take it out of the sitemap.", False),
    ("blocked due to access forbidden (403)", "Google is refused", "The site refuses Google with a 403 error.",
     "Let Googlebot in. Look at the firewall, bot protection and hosting rules for this page.", False),
    ("blocked due to other 4xx issue", "Google is refused", "The site refuses Google with an error.",
     "Open the page yourself, fix the error and check again.", False),
    ("duplicate, google chose different canonical", "Google lists another page",
     "Google sees a very similar page and lists that one.",
     "Open a page to see which one Google chose. Make the two clearly different, or merge them.", False),
    ("duplicate, submitted url not selected as canonical", "Google lists another page",
     "Google sees a very similar page and lists that one.",
     "Open a page to see which one Google chose. Make the two clearly different, or merge them.", False),
    ("duplicate without user-selected canonical", "Copy of another page",
     "Google sees a copy of another page, and this page does not say which one is the main one.",
     "Add a canonical tag that names the main page, or merge the two.", False),
    ("alternate page with proper canonical tag", "Another version is the main one",
     "The page names another page as the main one, and Google agrees.",
     "If that is right, list only the main page in the sitemap.", True),
    ("page with redirect", "Redirects", "The address sends people to another page.",
     "If that is right, list the final address in the sitemap instead.", True),
    ("excluded by 'noindex' tag", "Set to stay off Google", "The page has a noindex tag.",
     "Remove the tag if you want the page on Google. If not, take it out of the sitemap.", True),
    ("submitted url marked 'noindex'", "Set to stay off Google", "The page has a noindex tag.",
     "Remove the tag if you want the page on Google. If not, take it out of the sitemap.", True),
    ("blocked by robots.txt", "Blocked by robots.txt", "The robots.txt file tells Google not to read the page.",
     "Remove that rule if you want the page on Google. If not, take it out of the sitemap.", True),
    ("submitted url blocked by robots.txt", "Blocked by robots.txt",
     "The robots.txt file tells Google not to read the page.",
     "Remove that rule if you want the page on Google. If not, take it out of the sitemap.", True),
    ("blocked by page removal tool", "Hidden in Search Console", "Somebody asked Google to hide this page.",
     "Cancel it under Removals in Search Console if you want the page back.", True),
)
OTHER = {
    "error": ("Error", "Google could not open the page.", "Open the page yourself, fix the error and check again.",
              False),
    "excluded": ("Left out", "Google left this page out.",
                 "Open a page and use Request indexing to read Google's full report.", False),
}


def advice(status, coverage_state):
    text = _norm(coverage_state).replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", "'")
    text = text.replace("\u201d", "'").replace('"', "'")
    found = next((r[1:] for r in REASONS if text.startswith(r[0])), None)
    if found is None:
        by_status = {"crawled": 0, "discovered": 1, "unknown": 2}
        found = REASONS[by_status[status]][1:] if status in by_status else OTHER.get(status)
    if found is None:
        return None
    title, means, todo, planned = found
    return {"title": title, "means": means, "todo": todo, "planned": planned}

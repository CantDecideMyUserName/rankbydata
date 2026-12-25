import json

INTRO = "You help set up an SEO dashboard for one website, using its Google Search Console data. "

RULES = (
    "A rule is a JSON object {\"field\": \"query\" or \"page\", \"op\": ..., \"value\": ...}. "
    "op is one of: contains (value is text), equals (text), any (value is a list of text, matches when the "
    "text contains any item), regex (Python regex, no lookarounds, under 200 characters), not_contains, "
    "not_any. Every rule in a list must match. Matching ignores case. Query rules test the search query. "
    "Page rules test the full page URL, so use contains with a path part such as \"/blog/\", or equals with a "
    "path such as \"/\" for the home page. "
)

SYSTEM = {
    "brand": INTRO + (
        "Find the branded keywords: the words people type when they search for this site by its name. "
        "Include the domain name without its ending, the name written with spaces, and misspellings that "
        "really appear in the queries. Never include generic words such as \"calculator\" or the topic of "
        "the site. Lowercase. At most 12. brand_regex is an optional short Python regex for spellings the "
        "keywords miss; leave it empty when the keywords are enough. "
        'Reply with JSON only: {"brand_keywords": ["..."], "brand_regex": ""}'
    ),
    "summary": INTRO + (
        "Write the brand summary: one or two plain sentences, under 300 characters, saying what the site "
        "offers and who it is for. No marketing words, no claims you cannot see in the data. "
        'Reply with JSON only: {"summary": "..."}'
    ),
    "brand_summary": INTRO + (
        "1. Find the branded keywords: the words people type when they search for this site by its name. "
        "Include the domain name without its ending, the name written with spaces, and misspellings that "
        "really appear in the queries. Never include generic words such as \"calculator\" or the topic of "
        "the site. Lowercase. At most 12. brand_regex is an optional short Python regex for spellings the "
        "keywords miss; leave it empty when the keywords are enough. "
        "2. Write the brand summary: one or two plain sentences, under 300 characters, saying what the site "
        "offers and who it is for. No marketing words. "
        'Reply with JSON only: {"brand_keywords": ["..."], "brand_regex": "", "summary": "..."}'
    ),
    "clusters": INTRO + (
        "Make topic clusters from the top queries: each cluster is one topic people search for, such as "
        "\"First-time visitors\" or \"Group trips\". Make 5 to 15 clusters. Each one should match several of "
        "the listed queries; skip topics with a single query. No cluster for the brand name. Skip any name "
        "in existing_clusters. Names: 1 to 4 words, sentence case. " + RULES +
        "For clusters use field query, usually one rule with op any and a list of the words or short phrases "
        "the queries really contain (add singular and plural forms when both appear). "
        "priority is true for the 3 to 5 clusters that matter most to the business (money topics and the "
        "most clicks), false for the rest. "
        'Reply with JSON only: {"clusters": [{"name": "...", "priority": false, "rules": [{"field": "query", '
        '"op": "any", "value": ["..."]}]}]}'
    ),
    "groups": INTRO + (
        "Sort the site's pages into content groups. A content group is one page type or one section of the "
        "site, such as \"Calculators\", \"Blog posts\", \"State pages\" or \"Product pages\", so the owner can "
        "compare how each type performs. "
        "1. Read every path in pages and find what they share: folders (/blog/, /guides/, /shop/rugs/) and, "
        "for pages with no folder, the slug words that mark their type (paths ending in -calculator, "
        "containing -vs-, or a short code such as /qld). "
        "2. Make 4 to 12 groups that together cover at least 90% of the listed pages and of their clicks. "
        "A page should land in one group only: when a broad group overlaps a narrow one, add a not_contains "
        "or not_any rule to the broad group. "
        "3. Prefer patterns that will also catch future pages of the same type. Use a list of exact paths "
        "only for a few standalone pages, such as company pages (/about-us, /contact). "
        "4. Put the home page in a group of its own with the rule "
        "{\"field\": \"page\", \"op\": \"equals\", \"value\": \"/\"}. "
        "5. Every group must match at least 2 listed pages, except the home page group. "
        "6. existing_groups lists the groups the site already has with their rules: do not reuse their names "
        "and do not cover the pages they already match. "
        "7. Hub pages are pages with other pages under them, such as /guides when /guides/... pages exist. "
        "Any hub page your groups leave out goes into a group called \"Hub pages\" that we add ourselves, so "
        "you do not need to cover them, and never use that name. "
        "Names: 1 to 4 words, sentence case, the page type in the plural, never the site name. "
        "Rules: a rule is {\"field\": \"page\", \"op\": ..., \"value\": ...}. op is one of contains (text), "
        "equals (a path such as \"/\"), any (a list of text, matches when the URL contains any item), regex, "
        "not_contains or not_any. Every rule in a group must match; use any or a regex with | for OR. "
        "Matching ignores case. Rules test the full URL with the domain, such as https://example.com/blog/post, "
        "and contains and any match anywhere in it. So start their values with \"/\" and end folders with "
        "\"/\": on mycalculator.example, \"calculator\" matches every page through the domain, while "
        "\"/calculators/\" matches only that folder. \"/pricing\" also matches /uk/pricing and "
        "/pricing-calculator. For exact pages, or pages with no folder, use a regex anchored on the path: "
        "^https?://[^/]+/(about-us|contact)/?$ matches only those two pages, and "
        "^https?://[^/]+/[^/]+-calculator/?$ matches top-level pages whose slug ends in -calculator. "
        "Regex is Python syntax, no lookarounds, under 200 characters. "
        "priority is true for the 2 to 4 groups that matter most to the business (pages that earn money or "
        "get the most clicks), false for the rest. "
        'Reply with JSON only: {"groups": [{"name": "...", "priority": false, "rules": [{"field": "page", '
        '"op": "contains", "value": "/..."}]}]}'
    ),
    "priorities": INTRO + (
        "Decide which of the existing topic clusters and content groups matter most to the business: money "
        "topics, pages that convert, and the most clicks. Star 3 to 5 clusters and 2 to 4 groups at most. "
        "Use the ids you are given. "
        'Reply with JSON only: {"clusters": [{"id": 1, "priority": true}], "groups": [{"id": 2, "priority": false}]}'
    ),
}
SYSTEM["groups_fix"] = SYSTEM["groups"] + (
    " You already made your_groups, and we tested their rules on the listed pages. check says what is wrong: "
    "ungrouped are listed pages no group matches, as [path, clicks], most clicks first, and the top ones "
    "matter most; overlaps are pages that match more than "
    "one group, with the group names; thin are groups that match fewer than 2 listed pages; invalid are groups "
    "we could not use, with the reason. Fix all of it, keep what works, and send the full list of groups, not "
    "only the changes."
)

# payload keys each call needs
NEEDS = {
    "brand": ("site", "brand", "queries", "pages"),
    "summary": ("site", "queries", "pages"),
    "brand_summary": ("site", "brand", "queries", "pages"),
    "clusters": ("site", "brand", "queries", "existing_clusters"),
    "groups": ("site", "pages", "existing_groups"),
    "groups_fix": ("site", "pages", "existing_groups", "your_groups", "check"),
    "priorities": ("site", "queries", "pages", "clusters", "groups"),
}

MAX_TOKENS = {"brand": 800, "summary": 600, "brand_summary": 1200, "clusters": 6000, "groups": 4000,
              "groups_fix": 4000, "priorities": 2000}

NOTES = {
    "queries": "queries: [query, clicks, impressions], top queries by clicks over the last 90 days",
    "pages": "pages: [path, clicks, impressions], top pages by clicks over the last 90 days",
}


def build(part, payload):
    data = {key: payload[key] for key in NEEDS[part] if key in payload}
    notes = [NOTES[key] for key in ("queries", "pages") if key in data]
    if notes:
        data["notes"] = notes
    return SYSTEM[part], json.dumps(data, ensure_ascii=False, separators=(",", ":"))

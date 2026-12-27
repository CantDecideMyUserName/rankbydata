from dataclasses import dataclass


@dataclass(frozen=True)
class Page:
    path: str
    title: str
    nav: str = ""
    tabs: bool = False
    sections: tuple = ()
    # site switcher goes here
    switch: str = ""


# key names template and script
SITE = {
    "today": Page("today/", "Today"),
    "performance": Page("google/", "Performance", "performance", tabs=True),
    "bing": Page("bing/", "Performance", "performance", tabs=True),
    "analytics": Page("analytics/", "Performance", "performance", tabs=True),
    "clarity": Page("clarity/", "Performance", "performance", tabs=True),
    "ai_traffic": Page("ai-traffic/", "AI traffic"),
    "bots": Page("bots/", "AI bots"),
    "ai_answers": Page("ai-mentions/", "AI mentions"),
    "forecast": Page("forecast/", "Forecast"),
    "opportunities": Page("opportunities/", "Opportunities", sections=(
        "close", "competing", "losing", "ctr", "noclicks", "gems")),
    "topics": Page("topics/", "Topics"),
    "keywords": Page("keywords/", "Tracked keywords"),
    "keyword": Page("keyword/", "Keyword", "keywords", switch="keywords"),
    "competitors": Page("competitors/", "Competitors"),
    "editor": Page("editor/", "Content editor"),
    "research": Page("research/", "Keyword research"),
    "backlinks": Page("backlinks/", "Backlinks"),
    "tasks": Page("tasks/", "Tasks"),
    "indexing": Page("indexing/", "Indexing"),
    "links": Page("links/", "Broken links"),
    "audit": Page("audit/", "Site audit"),
    "speed": Page("speed/", "Speed"),
    "alerts": Page("alerts/", "Alerts"),
    "notes": Page("notes/", "Updates and effects"),
    "settings": Page("settings/", "Settings", sections=(
        "general", "brand", "data", "indexing", "redirects", "filters", "sharing")),
}

ALL = {
    "today_all": Page("today/", "Today"),
    "sites": Page("sites/", "Sites"),
    "portfolios": Page("portfolios/", "Portfolios"),
    "alerts_all": Page("alerts/", "Alerts"),
    "tasks_all": Page("tasks/", "Tasks"),
    "account": Page("account/", "Account", sections=(
        "profile", "team", "connections", "data", "ai", "keys", "emails", "channels", "branding", "users", "trash")),
    "setup": Page("setup/", "Add sites", "sites"),
}

# (heading, ((icon, label, page), ...))
SITE_NAV = (
    (("today", "Today", "today"), ("analytics", "Performance", "performance"), ("bot", "AI traffic", "ai_traffic"),
     ("layers", "AI bots", "bots"),
     ("chat", "AI mentions", "ai_answers"), ("trendUp", "Forecast", "forecast")),
    (("idea", "Opportunities", "opportunities"), ("topics", "Topics", "topics"),
     ("target", "Tracked keywords", "keywords"), ("query", "Keyword research", "research"),
     ("competitors", "Competitors", "competitors"), ("external", "Backlinks", "backlinks"),
     ("edit", "Content editor", "editor"), ("check", "Tasks", "tasks")),
    (("indexing", "Indexing", "indexing"), ("link", "Broken links", "links"), ("search", "Site audit", "audit"),
     ("day", "Speed", "speed"), ("alert", "Alerts", "alerts"), ("note", "Updates and effects", "notes")),
    (("share", "Share with client", "settings/sharing"), ("settings", "Settings", "settings")),
)
ALL_NAV = (
    (("today", "Today", "today_all"), ("sites", "Sites", "sites"), ("alert", "Alerts", "alerts_all"),
     ("check", "Tasks", "tasks_all"), ("folder", "Portfolios", "portfolios")),
    (("settings", "Account", "account"),),
)
# side bar headings, the last group sits below
HEADS = ("Overview", "Improve", "Health")
# names under the bar's icons
SHORT = {"keywords": "Keywords", "research": "Research", "links": "Links", "notes": "Updates", "settings/sharing": "Share"}
# phones: the rest is under More
PHONE = {"today", "performance", "opportunities", "keywords", "today_all", "sites", "alerts_all", "portfolios", "account"}
TABS = (("search", "Google", "performance"), ("bing", "Bing", "bing"), ("analytics", "Analytics", "analytics"),
        ("clarity", "Clarity", "clarity"))
# sections with their own menu entry
TITLES = {"settings/sharing": "Share with client"}
ADMIN_ONLY = ("account/users",)
# full admins, as in tracker/trash
OWNER_ONLY = ("account/trash",)

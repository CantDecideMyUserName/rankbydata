REPORTS = (
    {"id": "decay", "title": "Content Decay Map", "intro": "Find content that needs to be updated.",
     "url": "rt:opps_decay", "icon": "decay", "date": False},
    {"id": "cannibal", "title": "Keyword Cannibalization", "intro": "Find pages that are competing against each other.",
     "url": "rt:opps_cannibal", "icon": "cannibal", "date": True},
    {"id": "striking", "title": "Striking Distance Keywords", "intro": "Find keywords you can easily rank for.",
     "url": "rt:opps_striking", "icon": "striking", "date": True},
    {"id": "ctr", "title": "CTR Benchmark", "intro": "See if your titles are performing well.",
     "url": "rt:opps_ctr", "icon": "ctrbench", "date": True},
    {"id": "action", "title": "Action Report", "intro": "Quick wins, decaying pages and cannibalization, ranked by impact.",
     "url": "rt:opps_action", "icon": "action", "date": True},
)
BY_ID = {r["id"]: r for r in REPORTS}

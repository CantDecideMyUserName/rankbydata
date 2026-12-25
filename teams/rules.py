from .models import CONTRIBUTOR, MEMBER, VIEWER

NOTES = ("notes/", "notes/batch/", "notes/<int:pk>/")
TOPICS = tuple(f"settings/{kind}/{rest}" for kind in ("clusters", "groups") for rest in ("", "<int:pk>/", "order/"))
KEYWORDS = ("tracked-keywords/", "tracked-keywords/<int:pk>/", "keyword-groups/", "keyword-groups/<int:pk>/",
            "keyword-ideas/")
TASKS = ("tasks/", "tasks/<int:pk>/", "opps/action/items/", "opps/action/items/<int:pk>/")
# saves nothing, or only their own choices
READING = ("settings/preview/", "ask/", "fresh/", "alerts/", "alerts/settings/", "alerts/check/")

ADDRESSES = {
    **{f"api/s/<str:domain>/{path}": CONTRIBUTOR for path in (*NOTES, *TOPICS, *KEYWORDS, *TASKS)},
    **{f"api/s/<str:domain>/{path}": VIEWER for path in READING},
    "api/prefs/<str:domain>/": VIEWER,
    "api/portfolios/<int:pk>/sites/<str:domain>/": VIEWER,
}

TOOLS = {
    **dict.fromkeys("""
        create_note create_notes update_note delete_note
        create_topic update_topic delete_topic reorder_topics
        create_section update_section delete_section reorder_sections
        add_tracked_keywords move_tracked_keywords delete_tracked_keywords set_keyword_volume
        create_keyword_group update_keyword_group delete_keyword_group
        accept_keyword_suggestions dismiss_keyword_suggestions
        create_task update_task delete_task add_action_item update_action_item delete_action_item
    """.split(), CONTRIBUTOR),
    **dict.fromkeys("set_site_preferences update_alert_settings run_alert_check create_saved_filter "
                    "update_saved_filter".split(), VIEWER),
}
READS = ("GET", "HEAD", "OPTIONS")
TOO_LOW = "You can see this site but not change this. Ask the owner of the team to change your role."


def for_address(route, method):
    return VIEWER if method in READS else ADDRESSES.get(route, MEMBER)


def for_tool(name, write):
    return TOOLS.get(name, MEMBER) if write else VIEWER

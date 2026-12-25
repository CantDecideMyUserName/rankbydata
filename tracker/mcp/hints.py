# add or start only, by first word
ADDS = ("accept", "add", "attach", "create", "find", "inspect", "monitor", "prioritize", "refresh", "run", "send",
        "setup", "start", "test", "validate")
# also replace something already there
REPLACES = frozenset("add_action_item add_bing_key add_google_bot add_tracked_keywords create_share_link".split())
# read or reach the public web
OUTSIDE = frozenset("""
add_competitor monitor_own_site start_competitor_check add_sitemap validate_sitemap refresh_sitemaps
create_share_link send_test_email start_ai_setup rank_groups_with_ai set_up_all_sites run_job
create_client_report update_client_report send_client_report
start_site_audit update_uptime_settings
run_ai_questions start_position_check
""".split())


def hints(name, tool):
    verb = name.split("_")[0]
    reads = tool["level"] == "read" or (tool["level"] == "full" and verb in ("get", "list"))
    loses = not reads and (tool["destructive"] or name in REPLACES or verb not in ADDS)
    return {"readOnlyHint": reads, "destructiveHint": loses, "openWorldHint": name in OUTSIDE}
